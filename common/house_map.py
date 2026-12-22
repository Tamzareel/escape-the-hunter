"""Tile-based house of 1-3 floors: rooms, walls, doors, stairs, portals, hiding spots, holes, collision.

Each floor is a 44 x 30 tile grid (48 px tiles). The floors are stacked on the same
pixel coordinates, so a position is (floor, x, y) and a staircase has the same x, y on
both floors it joins. On each floor everything starts as wall; rooms are carved out as
rectangles, then doors are punched through the walls between them.

    GROUND FLOOR (0)                     FIRST FLOOR (1)                      SECOND FLOOR (2)
    +----------+--------+---------+      +----------+--------+---------+      +----------+--------+---------+
    | living   = dining = kitchen |      | master   = bath-  = kids    |      | library  = bath-  = nursery |
    |   room o |  room  |    o    |      | bedroom o| room   | bedroom |      |    o     | room   |         |
    +---==-----+--==----+---==----+      +---==-----+--==----+---==----+      +---==-----+--==----+---==----+
    |(P) entrance [A]   [B]    (P)|      |(P) hallway [A]  [B]     (P)|      |(P) upper hallway       (P)|
    |    hall                     |      |           [C]  [D]         |      |           [C]  [D]         |
    +---==-----+--==----+---==----+      +---==-----+--==----+---==----+      +---==-----+--==----+---==----+
    | garage o = bath-  = storage |      | guest    = study o= attic o |      | old      = dusty  = store-  |
    |          |  room  |   room  |      | bedroom  |        | access  |      | chapel o | bedroom| room    |
    +----------+--------+---------+      +----------+--------+---------+      +----------+--------+---------+

[A]/[B] = ``stairs_0_west`` / ``stairs_0_east`` (floor 0 <-> 1), [C]/[D] = ``stairs_1_west`` /
``stairs_1_east`` (floor 1 <-> 2): 2x2 tiles in the middle of the hallways, never in a room
or next to a corner room. (P) = portals (v6), ``=`` = side door, ``o`` = a hole in the floor
(v10: a running Survivor falls in). Room and spot ids are unique across the whole house,
so an id alone says which floor it is on.

Building size (v10): ``HouseMap(floors)`` with 1, 2 or 3 floors is the 3-floor house with the
top floors left out (ids and positions never change). Stairs exist only between two floors
that are both built, so a 1-floor building has no stairs.

Used by the server (authoritative collision) and the client (drawing only).

Doors: every pair of door tiles is one ``Door`` (id ``door_<roomA>_<roomB>``).
``locked_tiles`` is the only mutable part: (floor, tx, ty) of doors that are locked
right now (the server sets it from its rules, the client copies it from STATE).
Locked tiles are solid and block sight like walls.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Set as AbstractSet
from dataclasses import dataclass

from common import config

FLOOR, WALL, DOOR = 0, 1, 2

MAP_W, MAP_H = 44, 30  # tiles per floor
FLOORS = config.DEFAULT_FLOORS   # 0 = ground floor, 1 = first floor, 2 = second floor


@dataclass(frozen=True)
class Room:
    """A room on one floor, in tile coordinates. House rooms are rectangles (x, y = top-left floor tile);
    v12 maze rooms have any shape: ``tiles`` holds their floor tiles and x, y, w, h is the bounding box."""

    id: str
    name: str
    floor: int
    x: int
    y: int
    w: int
    h: int
    tiles: frozenset[tuple[int, int]] = frozenset()

    @property
    def tile_set(self) -> frozenset[tuple[int, int]]:
        """Every floor tile of the room (the rectangle for house rooms)."""
        if self.tiles:
            return self.tiles
        return frozenset((x, y) for y in range(self.y, self.y + self.h) for x in range(self.x, self.x + self.w))

    @property
    def center(self) -> tuple[float, float]:
        """Centre of the bounding box in pixels."""
        t = config.TILE_SIZE
        return (self.x + self.w / 2) * t, (self.y + self.h / 2) * t


@dataclass(frozen=True)
class HidingSpot:
    """A piece of furniture a Survivor can hide in. Solid for collision."""

    id: str
    kind: str
    room_id: str
    floor: int
    tx: int
    ty: int
    tw: int = 1
    th: int = 1

    @property
    def pixel_rect(self) -> tuple[int, int, int, int]:
        """(x, y, w, h) in pixels."""
        t = config.TILE_SIZE
        return self.tx * t, self.ty * t, self.tw * t, self.th * t

    @property
    def center(self) -> tuple[float, float]:
        """Centre in pixels."""
        x, y, w, h = self.pixel_rect
        return x + w / 2, y + h / 2


@dataclass(frozen=True)
class Door:
    """A two-tile doorway between two rooms on one floor (it can creak and be locked)."""

    id: str
    floor: int
    tiles: tuple[tuple[int, int], ...]
    rooms: tuple[str, ...]

    @property
    def center(self) -> tuple[float, float]:
        """Centre of the doorway in pixels."""
        t = config.TILE_SIZE
        xs = [tx for tx, _ in self.tiles]
        ys = [ty for _, ty in self.tiles]
        return (min(xs) + max(xs) + 1) / 2 * t, (min(ys) + max(ys) + 1) / 2 * t


@dataclass(frozen=True)
class Portal:
    """A 1-tile portal on the floor of a hallway (v6). Walkable, doesn't block sight; only Survivors use it."""

    id: str
    name: str
    floor: int
    tx: int
    ty: int
    room_id: str

    @property
    def center(self) -> tuple[float, float]:
        """Centre in pixels."""
        t = config.TILE_SIZE
        return (self.tx + 0.5) * t, (self.ty + 0.5) * t


@dataclass(frozen=True)
class Staircase:
    """Stairs joining two neighbouring floors. Same tiles on both floors: solid, but they don't block sight.

    ``landing`` is the free tile next to the stairs where a climber arrives (same on both floors);
    ``floors`` = (lower, upper): the two floors it joins (v10).
    """

    id: str
    name: str
    tx: int
    ty: int
    tw: int
    th: int
    landing: tuple[int, int]
    floors: tuple[int, int]

    def other_floor(self, floor: int) -> int:
        """Where climbing from ``floor`` takes you (the other floor of the pair)."""
        return self.floors[1] if floor == self.floors[0] else self.floors[0]

    @property
    def pixel_rect(self) -> tuple[int, int, int, int]:
        """(x, y, w, h) in pixels."""
        t = config.TILE_SIZE
        return self.tx * t, self.ty * t, self.tw * t, self.th * t

    @property
    def center(self) -> tuple[float, float]:
        """Centre in pixels (where noises from the other floor come out)."""
        x, y, w, h = self.pixel_rect
        return x + w / 2, y + h / 2

    @property
    def landing_point(self) -> tuple[float, float]:
        """Pixel centre of the landing tile."""
        t = config.TILE_SIZE
        return (self.landing[0] + 0.5) * t, (self.landing[1] + 0.5) * t


ROOMS: list[Room] = [
    # ground floor
    Room("living_room", "Living Room", 0, 1, 1, 15, 9),
    Room("dining_room", "Dining Room", 0, 17, 1, 11, 9),
    Room("kitchen", "Kitchen", 0, 29, 1, 14, 9),
    Room("entrance_hall", "Entrance Hall", 0, 1, 11, 42, 5),
    Room("garage", "Garage", 0, 1, 17, 17, 12),
    Room("bathroom", "Bathroom", 0, 19, 17, 9, 12),
    Room("storage_room", "Storage Room", 0, 29, 17, 14, 12),
    # first floor
    Room("master_bedroom", "Master Bedroom", 1, 1, 1, 17, 9),
    Room("upstairs_bathroom", "Bathroom", 1, 19, 1, 9, 9),
    Room("kids_bedroom", "Kids' Bedroom", 1, 29, 1, 14, 9),
    Room("hallway", "Hallway", 1, 1, 11, 42, 5),
    Room("guest_bedroom", "Guest Bedroom", 1, 1, 17, 15, 12),
    Room("study", "Study", 1, 17, 17, 11, 12),
    Room("attic_access", "Attic Access", 1, 29, 17, 14, 12),
    # second floor (v10)
    Room("library", "Library", 2, 1, 1, 15, 9),
    Room("top_bathroom", "Bathroom", 2, 17, 1, 11, 9),
    Room("nursery", "Nursery", 2, 29, 1, 14, 9),
    Room("upper_hallway", "Upper Hallway", 2, 1, 11, 42, 5),
    Room("old_chapel", "Old Chapel", 2, 1, 17, 17, 12),
    Room("dusty_bedroom", "Dusty Bedroom", 2, 19, 17, 9, 12),
    Room("storeroom", "Storeroom", 2, 29, 17, 14, 12),
]

# Door tiles (floor, tx, ty); each doorway is two consecutive entries.
DOORS: list[tuple[int, int, int]] = [
    (0, 7, 10), (0, 8, 10),      # living room  <-> entrance hall
    (0, 21, 10), (0, 22, 10),    # dining room  <-> entrance hall
    (0, 35, 10), (0, 36, 10),    # kitchen      <-> entrance hall
    (0, 8, 16), (0, 9, 16),      # garage       <-> entrance hall
    (0, 24, 16), (0, 25, 16),    # bathroom     <-> entrance hall
    (0, 34, 16), (0, 35, 16),    # storage room <-> entrance hall
    (0, 16, 4), (0, 16, 5),      # living room  <-> dining room
    (0, 28, 4), (0, 28, 5),      # dining room  <-> kitchen
    (1, 7, 10), (1, 8, 10),      # master bedroom <-> hallway
    (1, 23, 10), (1, 24, 10),    # upstairs bathroom <-> hallway
    (1, 35, 10), (1, 36, 10),    # kids' bedroom <-> hallway
    (1, 7, 16), (1, 8, 16),      # guest bedroom <-> hallway
    (1, 24, 16), (1, 25, 16),    # study        <-> hallway
    (1, 34, 16), (1, 35, 16),    # attic access <-> hallway
    (1, 18, 4), (1, 18, 5),      # master bedroom <-> upstairs bathroom
    (1, 16, 21), (1, 16, 22),    # guest bedroom <-> study
    # side doors added in v6 (neighbours on the same side of the hallway)
    (0, 18, 21), (0, 18, 22),    # garage       <-> bathroom
    (0, 28, 21), (0, 28, 22),    # bathroom     <-> storage room
    (1, 28, 4), (1, 28, 5),      # upstairs bathroom <-> kids' bedroom
    (1, 28, 21), (1, 28, 22),    # study        <-> attic access
    # second floor (v10)
    (2, 7, 10), (2, 8, 10),      # library      <-> upper hallway
    (2, 23, 10), (2, 24, 10),    # top bathroom <-> upper hallway
    (2, 35, 10), (2, 36, 10),    # nursery      <-> upper hallway
    (2, 8, 16), (2, 9, 16),      # old chapel   <-> upper hallway
    (2, 22, 16), (2, 23, 16),    # dusty bedroom <-> upper hallway
    (2, 34, 16), (2, 35, 16),    # storeroom    <-> upper hallway
    (2, 16, 4), (2, 16, 5),      # library      <-> top bathroom
    (2, 28, 4), (2, 28, 5),      # top bathroom <-> nursery
    (2, 18, 21), (2, 18, 22),    # old chapel   <-> dusty bedroom
    (2, 28, 21), (2, 28, 22),    # dusty bedroom <-> storeroom
]

# One portal at each end of each hallway, in opposite corners (v6).
PORTALS: list[Portal] = [
    Portal("portal_entrance_hall_west", "West portal", 0, 1, 15, "entrance_hall"),
    Portal("portal_entrance_hall_east", "East portal", 0, 42, 11, "entrance_hall"),
    Portal("portal_hallway_west", "West portal", 1, 1, 15, "hallway"),
    Portal("portal_hallway_east", "East portal", 1, 42, 11, "hallway"),
    Portal("portal_upper_hallway_west", "West portal", 2, 1, 15, "upper_hallway"),
    Portal("portal_upper_hallway_east", "East portal", 2, 42, 11, "upper_hallway"),
]

# v10: two staircases per pair of neighbouring floors, all in the middle of the hallways
# (columns 19-27, away from the corner rooms). Rows 11-12 join floors 0/1, rows 14-15 join
# floors 1/2, row 13 stays free so the first-floor hallway is never cut in two.
STAIRS: list[Staircase] = [
    Staircase("stairs_0_west", "West stairs", 19, 11, 2, 2, (21, 12), (0, 1)),
    Staircase("stairs_0_east", "East stairs", 26, 11, 2, 2, (25, 12), (0, 1)),
    Staircase("stairs_1_west", "West stairs", 19, 14, 2, 2, (21, 14), (1, 2)),
    Staircase("stairs_1_east", "East stairs", 26, 14, 2, 2, (25, 14), (1, 2)),
]

# One hallway per floor. Hallways are not rooms for the v11 Hunter room cooldown.
HALLWAYS: tuple[str, ...] = ("entrance_hall", "hallway", "upper_hallway")

# v10: rooms that get one hole in the floor (never bathrooms, never hallways). The tile is
# picked by a rule in ``HouseMap._place_holes`` so it is never on a door's way.
HOLE_ROOMS: tuple[str, ...] = ("living_room", "kitchen", "garage", "master_bedroom", "study",
                               "attic_access", "library", "old_chapel")


@dataclass(frozen=True)
class Hole:
    """A 1-tile hole of broken floorboards (v10). Walkable; only a running Survivor falls in."""

    id: str
    room_id: str
    floor: int
    tx: int
    ty: int

    @property
    def center(self) -> tuple[float, float]:
        """Centre in pixels."""
        t = config.TILE_SIZE
        return (self.tx + 0.5) * t, (self.ty + 0.5) * t

# (room_id, kind, tx, ty, tw, th) -- 5 or 6 per room, kinds that fit the room, away from doors,
# stairs and portals. Ids are "<room>_<kind>_<n>" in this order.
_SPOT_LAYOUT: list[tuple[str, str, int, int, int, int]] = [
    # --- ground floor ---
    ("entrance_hall", "coat_closet", 1, 11, 1, 2),
    ("entrance_hall", "curtain", 12, 11, 2, 1),
    ("entrance_hall", "shoe_cabinet", 42, 14, 1, 2),
    ("entrance_hall", "curtain", 28, 15, 2, 1),
    ("entrance_hall", "grandfather_clock", 16, 11, 1, 1),
    ("entrance_hall", "bench_chest", 39, 15, 2, 1),
    ("living_room", "sofa", 5, 1, 4, 1),
    ("living_room", "armchair", 12, 8, 2, 2),
    ("living_room", "curtain", 1, 4, 1, 2),
    ("living_room", "tv_cabinet", 13, 1, 2, 1),
    ("living_room", "bookshelf", 1, 7, 1, 2),
    ("living_room", "piano", 10, 1, 2, 1),
    ("dining_room", "table", 19, 6, 3, 2),
    ("dining_room", "sideboard", 24, 1, 3, 1),
    ("dining_room", "curtain", 27, 8, 1, 2),
    ("dining_room", "china_cabinet", 19, 1, 2, 1),
    ("dining_room", "grandfather_clock", 17, 8, 1, 1),
    ("kitchen", "cupboard", 29, 1, 2, 1),
    ("kitchen", "cupboard", 33, 1, 2, 1),
    ("kitchen", "fridge_side", 42, 1, 1, 2),
    ("kitchen", "pantry", 42, 7, 1, 2),
    ("kitchen", "under_sink", 31, 1, 2, 1),
    ("kitchen", "freezer", 29, 8, 1, 2),
    ("bathroom", "bathtub", 19, 26, 3, 2),
    ("bathroom", "shower_curtain", 27, 25, 1, 2),
    ("bathroom", "cabinet", 19, 17, 2, 1),
    ("bathroom", "washing_machine", 27, 17, 1, 1),
    ("bathroom", "laundry_basket", 24, 28, 1, 1),
    ("garage", "car", 5, 22, 3, 5),
    ("garage", "workbench", 13, 17, 4, 1),
    ("garage", "shelves", 1, 20, 1, 4),
    ("garage", "boxes", 16, 26, 2, 2),
    ("garage", "boxes", 1, 27, 2, 2),
    ("garage", "tool_cabinet", 10, 28, 2, 1),
    ("storage_room", "boxes", 29, 17, 2, 2),
    ("storage_room", "shelves", 38, 17, 3, 1),
    ("storage_room", "boxes", 29, 26, 2, 3),
    ("storage_room", "crate", 35, 28, 2, 1),
    ("storage_room", "broken_closet", 42, 19, 1, 2),
    ("storage_room", "old_fridge", 42, 23, 1, 1),
    # --- first floor ---
    ("hallway", "linen_closet", 1, 11, 1, 2),
    ("hallway", "curtain", 12, 11, 2, 1),
    ("hallway", "chest", 42, 14, 1, 2),
    ("hallway", "curtain", 30, 15, 2, 1),     # v10: moved off the stairs_1_east side
    ("hallway", "dresser", 16, 11, 1, 1),
    ("master_bedroom", "under_bed", 1, 1, 2, 3),
    ("master_bedroom", "wardrobe", 14, 1, 2, 1),
    ("master_bedroom", "wardrobe", 17, 7, 1, 2),
    ("master_bedroom", "curtain", 1, 8, 1, 2),
    ("master_bedroom", "dresser", 9, 1, 2, 1),
    ("master_bedroom", "broken_closet", 11, 9, 2, 1),
    ("upstairs_bathroom", "bathtub", 25, 1, 3, 2),
    ("upstairs_bathroom", "shower_curtain", 19, 1, 1, 2),
    ("upstairs_bathroom", "cabinet", 27, 7, 1, 2),
    ("upstairs_bathroom", "laundry_basket", 19, 7, 1, 1),
    ("upstairs_bathroom", "linen_cupboard", 20, 9, 2, 1),
    ("kids_bedroom", "bed", 29, 1, 2, 3),
    ("kids_bedroom", "under_bed", 33, 1, 2, 3),
    ("kids_bedroom", "toy_chest", 31, 9, 2, 1),
    ("kids_bedroom", "wardrobe", 41, 1, 2, 1),
    ("kids_bedroom", "curtain", 42, 7, 1, 2),
    ("kids_bedroom", "bookshelf", 38, 9, 2, 1),
    ("guest_bedroom", "bed", 1, 26, 3, 2),
    ("guest_bedroom", "under_bed", 1, 22, 3, 2),
    ("guest_bedroom", "wardrobe", 1, 17, 2, 1),
    ("guest_bedroom", "curtain", 15, 26, 1, 2),
    ("guest_bedroom", "dresser", 11, 17, 2, 1),
    ("guest_bedroom", "broken_closet", 8, 28, 2, 1),
    ("study", "desk", 21, 26, 3, 2),
    ("study", "bookshelf", 17, 26, 1, 3),
    ("study", "bookshelf", 27, 17, 1, 3),
    ("study", "curtain", 27, 26, 1, 2),
    ("study", "filing_cabinet", 20, 17, 1, 1),
    ("study", "armchair", 19, 22, 2, 2),
    ("attic_access", "coffin", 33, 22, 1, 2),
    ("attic_access", "broken_closet", 42, 19, 1, 2),
    ("attic_access", "trunk", 38, 17, 3, 1),
    ("attic_access", "shelves", 29, 23, 1, 4),
    ("attic_access", "boxes", 29, 17, 2, 2),
    ("attic_access", "old_mattress", 31, 28, 2, 1),
    # --- second floor (v10) ---
    ("upper_hallway", "linen_closet", 1, 11, 1, 2),
    ("upper_hallway", "curtain", 12, 11, 2, 1),
    ("upper_hallway", "chest", 42, 14, 1, 2),
    ("upper_hallway", "curtain", 30, 15, 2, 1),
    ("upper_hallway", "grandfather_clock", 16, 11, 1, 1),
    ("library", "bookshelf", 1, 1, 1, 3),
    ("library", "bookshelf", 4, 1, 3, 1),
    ("library", "bookshelf", 10, 1, 3, 1),
    ("library", "desk", 11, 6, 3, 2),
    ("library", "armchair", 2, 7, 2, 2),
    ("library", "curtain", 15, 8, 1, 2),
    ("top_bathroom", "bathtub", 24, 1, 3, 2),
    ("top_bathroom", "shower_curtain", 17, 1, 1, 2),
    ("top_bathroom", "cabinet", 27, 7, 1, 2),
    ("top_bathroom", "laundry_basket", 17, 8, 1, 1),
    ("top_bathroom", "linen_cupboard", 19, 1, 2, 1),
    ("nursery", "crib", 31, 1, 2, 2),
    ("nursery", "toy_chest", 38, 1, 2, 1),
    ("nursery", "wardrobe", 42, 1, 1, 2),
    ("nursery", "rocking_chair", 41, 7, 2, 2),
    ("nursery", "curtain", 29, 7, 1, 2),
    ("nursery", "cupboard", 33, 9, 2, 1),
    ("old_chapel", "pew", 2, 20, 4, 1),
    ("old_chapel", "pew", 12, 20, 4, 1),
    ("old_chapel", "altar", 7, 28, 4, 1),
    ("old_chapel", "confessional", 1, 26, 1, 2),
    ("old_chapel", "coffin", 17, 26, 1, 2),
    ("old_chapel", "organ", 13, 28, 2, 1),
    ("dusty_bedroom", "bed", 23, 26, 3, 2),
    ("dusty_bedroom", "wardrobe", 19, 27, 2, 1),
    ("dusty_bedroom", "dresser", 26, 17, 2, 1),
    ("dusty_bedroom", "curtain", 27, 25, 1, 2),
    ("dusty_bedroom", "old_mattress", 19, 17, 2, 1),
    ("dusty_bedroom", "trunk", 19, 24, 1, 2),
    ("storeroom", "boxes", 29, 17, 2, 2),
    ("storeroom", "shelves", 38, 17, 3, 1),
    ("storeroom", "crate", 35, 28, 2, 1),
    ("storeroom", "trunk", 29, 27, 2, 1),
    ("storeroom", "boxes", 40, 26, 2, 2),
    ("storeroom", "broken_closet", 42, 19, 1, 2),
]


class HouseMap:
    """1-3 floors of tiles + rooms + hiding spots + doors + stairs + holes, with circle-vs-wall collision.

    Every query that depends on position takes the ``floor`` first: (floor, x, y).
    ``floors`` (v10) is the building size the host picked; the top floors are simply left out.
    v12: The Maze (``common/maze_map.py``) is a subclass with the same queries; ``map_id`` says which.
    """

    map_id: str = config.MAP_HOUSE
    hallways: tuple[str, ...] = HALLWAYS   # not rooms for the Hunter room cooldown (v11)
    seed: int = 0                          # v12: the maze seed (unused by the house)
    room_fog: bool = True                  # v14: players only see their own room / hallway (v15: The Maze too)
    torch_tiles: float = config.TORCH_TILES_HOUSE   # v17: how far a torch beam reaches here (tiles)

    @property
    def torch_range(self) -> float:
        """v17: torch beam length in px on this map (the server's sight rule and the client's drawing)."""
        return self.torch_tiles * config.TILE_SIZE

    def __init__(self, floors: int = FLOORS) -> None:
        if not config.MIN_FLOORS <= floors <= config.MAX_FLOORS:
            raise ValueError(f"floors must be {config.MIN_FLOORS}-{config.MAX_FLOORS}, not {floors}")
        self.width = MAP_W
        self.height = MAP_H
        self.floors = floors
        self.tile_size = config.TILE_SIZE
        self.rooms: dict[str, Room] = {r.id: r for r in ROOMS if r.floor < floors}
        # tiles[floor][ty][tx] and room_ids[floor][ty][tx]
        self.tiles: list[list[list[int]]] = [[[WALL] * MAP_W for _ in range(MAP_H)] for _ in range(floors)]
        self.room_ids: list[list[list[str | None]]] = [[[None] * MAP_W for _ in range(MAP_H)]
                                                       for _ in range(floors)]
        for room in self.rooms.values():
            for ty in range(room.y, room.y + room.h):
                for tx in range(room.x, room.x + room.w):
                    self.tiles[room.floor][ty][tx] = FLOOR
                    self.room_ids[room.floor][ty][tx] = room.id
        doors = [d for d in DOORS if d[0] < floors]
        for f, tx, ty in doors:
            self.tiles[f][ty][tx] = DOOR
        self.spots: list[HidingSpot] = []
        counts: dict[tuple[str, str], int] = {}
        for room_id, kind, tx, ty, tw, th in _SPOT_LAYOUT:
            if room_id not in self.rooms:
                continue
            n = counts.get((room_id, kind), 0) + 1
            counts[(room_id, kind)] = n
            floor = self.rooms[room_id].floor
            self.spots.append(HidingSpot(f"{room_id}_{kind}_{n}", kind, room_id, floor, tx, ty, tw, th))
        self._spots_by_id: dict[str, HidingSpot] = {s.id: s for s in self.spots}
        self.spot_tiles: dict[tuple[int, int, int], HidingSpot] = {}  # (floor, tx, ty) -> spot
        for spot in self.spots:
            for ty in range(spot.ty, spot.ty + spot.th):
                for tx in range(spot.tx, spot.tx + spot.tw):
                    self.spot_tiles[(spot.floor, tx, ty)] = spot
        # v10: a staircase exists only if both of its floors are built
        self.stairs: dict[str, Staircase] = {s.id: s for s in STAIRS if s.floors[1] < floors}
        self.stair_tiles: set[tuple[int, int, int]] = {  # (floor, tx, ty) on both floors of each staircase
            (f, tx, ty) for s in self.stairs.values() for f in s.floors
            for ty in range(s.ty, s.ty + s.th) for tx in range(s.tx, s.tx + s.tw)}
        self.doors: dict[str, Door] = {}
        self.door_of_tile: dict[tuple[int, int, int], Door] = {}  # (floor, tx, ty) -> door
        for i in range(0, len(doors), 2):  # DOORS lists each doorway as two consecutive tiles
            f = doors[i][0]
            door = self._make_door(f, ((doors[i][1], doors[i][2]), (doors[i + 1][1], doors[i + 1][2])))
            self.doors[door.id] = door
            for tx, ty in door.tiles:
                self.door_of_tile[(f, tx, ty)] = door
        self.locked_tiles: set[tuple[int, int, int]] = set()  # (floor, tx, ty) of locked doors
        self.portals: dict[str, Portal] = {p.id: p for p in PORTALS if p.floor < floors}
        self.holes: dict[str, Hole] = self._place_holes(HOLE_ROOMS)
        self.hole_tiles: dict[tuple[int, int, int], Hole] = {(h.floor, h.tx, h.ty): h for h in self.holes.values()}

    @property
    def display_name(self) -> str:
        """"Haunted House" or "The Maze" (v12)."""
        return config.MAP_NAMES[self.map_id]

    def potion_tiles(self) -> list[tuple[int, int]]:
        """v12: tiles where potions may be placed (none in the house)."""
        return []

    def door_outside(self, door_id: str) -> list[tuple[int, int]]:
        """v12: the free path tiles right outside a maze doorway (none in the house)."""
        return []

    def sounding_props(self) -> dict:
        """(floor, tx, ty) -> (prop, material) for props that make a bump sound (v7)."""
        from common.props import sounding_props  # props imports house_map lazily: no cycle
        return sounding_props()

    def _place_holes(self, hole_rooms: tuple[str, ...] | list[str]) -> dict[str, Hole]:
        """v10: one hole per room in HOLE_ROOMS, on the free tile nearest the room's centre that is
        not on or next to a hiding spot, not on/next to stairs or a portal, and >= 2 tiles from every
        door (so a hole never blocks a doorway). The same rule on server and client = same holes."""
        holes: dict[str, Hole] = {}
        for room_id in hole_rooms:
            room = self.rooms.get(room_id)
            if room is None:
                continue
            f = room.floor
            cx, cy = room.x + (room.w - 1) / 2, room.y + (room.h - 1) / 2
            tiles = room.tile_set
            best = None
            for tx, ty in tiles:   # inner tiles only: all 8 neighbours are the same room (v12: any shape)
                if any((tx + dx, ty + dy) not in tiles for dx in (-1, 0, 1) for dy in (-1, 0, 1)):
                    continue
                if not self._hole_ok(f, tx, ty):
                    continue
                key = ((tx - cx) ** 2 + (ty - cy) ** 2, ty, tx)
                if best is None or key < best:
                    best = key
            if best is not None:
                _, ty, tx = best
                holes[f"hole_{room_id}"] = Hole(f"hole_{room_id}", room_id, f, tx, ty)
        return holes

    def _hole_ok(self, f: int, tx: int, ty: int) -> bool:
        """Can a hole go on tile (f, tx, ty)? (see ``_place_holes``)"""
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                key = (f, tx + dx, ty + dy)
                if key in self.spot_tiles or key in self.stair_tiles:
                    return False
        if any(p.floor == f and abs(p.tx - tx) <= 1 and abs(p.ty - ty) <= 1 for p in self.portals.values()):
            return False
        for door in self.doors.values():
            if door.floor == f and any(max(abs(dx - tx), abs(dy - ty)) < 2 for dx, dy in door.tiles):
                return False
        return self.tiles[f][ty][tx] == FLOOR

    def _make_door(self, floor: int, tiles: tuple[tuple[int, int], ...]) -> Door:
        rooms = set()
        for tx, ty in tiles:
            for nx, ny in ((tx + 1, ty), (tx - 1, ty), (tx, ty + 1), (tx, ty - 1)):
                if self.room_ids[floor][ny][nx]:
                    rooms.add(self.room_ids[floor][ny][nx])
        names = tuple(sorted(rooms))
        return Door("door_" + "_".join(names), floor, tiles, names)

    # --- queries -----------------------------------------------------------
    @property
    def pixel_size(self) -> tuple[int, int]:
        """(width, height) of one floor in pixels."""
        return self.width * self.tile_size, self.height * self.tile_size

    def _inside(self, floor: int, tx: int, ty: int) -> bool:
        return 0 <= floor < self.floors and 0 <= tx < self.width and 0 <= ty < self.height

    def is_solid_tile(self, floor: int, tx: int, ty: int) -> bool:
        """True for walls, furniture, stairs, locked doors and anything outside the map."""
        if not self._inside(floor, tx, ty):
            return True
        return (self.tiles[floor][ty][tx] == WALL or (floor, tx, ty) in self.spot_tiles
                or (floor, tx, ty) in self.stair_tiles or (floor, tx, ty) in self.locked_tiles)

    def is_wall_tile(self, floor: int, tx: int, ty: int) -> bool:
        """True for wall tiles, locked doors and outside the map (these block sight; furniture doesn't)."""
        if not self._inside(floor, tx, ty):
            return True
        return self.tiles[floor][ty][tx] == WALL or (floor, tx, ty) in self.locked_tiles

    def is_door_tile(self, floor: int, tx: int, ty: int) -> bool:
        """True for door tiles."""
        return self._inside(floor, tx, ty) and self.tiles[floor][ty][tx] == DOOR

    def room_at(self, floor: int, x: float, y: float) -> str | None:
        """Room id at pixel (x, y) on ``floor``; None on doors, walls or outside."""
        tx, ty = self.tile_of(x, y)
        return self.room_ids[floor][ty][tx] if self._inside(floor, tx, ty) else None

    def regions_at(self, floor: int, x: float, y: float) -> frozenset[str]:
        """v14 room visibility: the room or hallway at pixel (x, y), or both sides of the door whose
        doorway tile it is (empty on a wall or outside)."""
        room = self.room_at(floor, x, y)
        if room is not None:
            return frozenset((room,))
        door = self.door_of_tile.get((floor, *self.tile_of(x, y)))
        return frozenset(door.rooms) if door is not None else frozenset()

    def spawn_points(self) -> list[tuple[float, float]]:
        """Pixel centres of free entrance-hall tiles (ground floor) used to spawn players."""
        hall = self.rooms["entrance_hall"]
        ty = hall.y + hall.h // 2
        points = []
        for tx in range(hall.x + 3, hall.x + hall.w - 2, 4):
            if not self.is_solid_tile(hall.floor, tx, ty):
                points.append(((tx + 0.5) * self.tile_size, (ty + 0.5) * self.tile_size))
        return points

    def tile_of(self, x: float, y: float) -> tuple[int, int]:
        """Tile coordinates containing pixel (x, y)."""
        return int(x // self.tile_size), int(y // self.tile_size)

    def floor_of_room(self, room_id: str | None) -> int | None:
        """The floor a room is on (None for unknown ids)."""
        room = self.rooms.get(room_id or "")
        return room.floor if room else None

    # --- doors ---------------------------------------------------------------
    def door_distance(self, door: Door, floor: int, x: float, y: float) -> float:
        """Distance from (floor, x, y) to the nearest of the door's tiles; infinite on another floor."""
        if door.floor != floor:
            return math.inf
        t = self.tile_size
        best = math.inf
        for tx, ty in door.tiles:
            cx = min(max(x, tx * t), (tx + 1) * t)
            cy = min(max(y, ty * t), (ty + 1) * t)
            best = min(best, math.hypot(x - cx, y - cy))
        return best

    def nearest_door(self, floor: int, x: float, y: float, max_dist: float) -> Door | None:
        """Closest door on ``floor`` within ``max_dist`` px, or None."""
        best, best_d = None, max_dist
        for door in self.doors.values():
            d = self.door_distance(door, floor, x, y)
            if d <= best_d:
                best, best_d = door, d
        return best

    def doors_of_room(self, room_id: str) -> list[Door]:
        """v11: every door that opens into ``room_id`` (side doors included)."""
        return [d for d in self.doors.values() if room_id in d.rooms]

    def door_tiles_of_rooms(self, room_ids: Iterable[str], floor: int) -> set[tuple[int, int]]:
        """v11: (tx, ty) of the doors on ``floor`` that open into any of ``room_ids``."""
        wanted = set(room_ids)
        return {tile for d in self.doors.values() if d.floor == floor and wanted & set(d.rooms)
                for tile in d.tiles}

    def set_locked(self, door_ids: list[str]) -> None:
        """Replace the set of locked doors (unknown ids are ignored)."""
        self.locked_tiles = {(self.doors[d].floor, tx, ty) for d in door_ids if d in self.doors
                             for tx, ty in self.doors[d].tiles}

    # --- portals (v6) --------------------------------------------------------------
    def portal_distance(self, portal: Portal, floor: int, x: float, y: float) -> float:
        """Distance from (floor, x, y) to the portal's tile (0 on it, infinite on another floor)."""
        if portal.floor != floor:
            return math.inf
        t = self.tile_size
        cx = min(max(x, portal.tx * t), (portal.tx + 1) * t)
        cy = min(max(y, portal.ty * t), (portal.ty + 1) * t)
        return math.hypot(x - cx, y - cy)

    def nearest_portal(self, floor: int, x: float, y: float, max_dist: float) -> Portal | None:
        """Closest portal on ``floor`` within ``max_dist`` px, or None."""
        best, best_d = None, max_dist
        for portal in self.portals.values():
            d = self.portal_distance(portal, floor, x, y)
            if d <= best_d:
                best, best_d = portal, d
        return best

    # --- stairs --------------------------------------------------------------
    @staticmethod
    def stairs_distance(stairs: Staircase, x: float, y: float) -> float:
        """Distance from (x, y) to the stairs' rectangle (the stairs exist on both of their floors)."""
        rx, ry, rw, rh = stairs.pixel_rect
        cx = min(max(x, rx), rx + rw)
        cy = min(max(y, ry), ry + rh)
        return math.hypot(x - cx, y - cy)

    def stairs_on(self, floor: int) -> list[Staircase]:
        """The staircases that stand on ``floor`` (going up or down from it)."""
        return [s for s in self.stairs.values() if floor in s.floors]

    def stairs_between(self, a: int, b: int) -> list[Staircase]:
        """The staircases joining two neighbouring floors (empty if they don't touch)."""
        return [s for s in self.stairs.values() if set(s.floors) == {a, b}]

    def nearest_stairs(self, floor: int, x: float, y: float, max_dist: float) -> Staircase | None:
        """Closest staircase on ``floor`` within ``max_dist`` px, or None."""
        best, best_d = None, max_dist
        for stairs in self.stairs_on(floor):
            d = self.stairs_distance(stairs, x, y)
            if d <= best_d:
                best, best_d = stairs, d
        return best

    def via_stairs_distance(self, from_floor: int, ax: float, ay: float,
                            to_floor: int, bx: float, by: float) -> tuple[float, Staircase | None]:
        """Shortest way from A on ``from_floor`` to B on ``to_floor`` through the stairs, floor by floor
        (A -> stairs centre -> ... -> B, ignoring walls). Also returns the last staircase (the one on
        B's floor, where a sound from A comes out). (inf, None) if there is no way."""
        step = 1 if to_floor > from_floor else -1
        # paths[s] = shortest length from A to the centre of staircase s on the current floor
        paths: dict[str, float] = {"": 0.0}
        last: dict[str, Staircase] = {}
        px: dict[str, tuple[float, float]] = {"": (ax, ay)}
        for f in range(from_floor, to_floor, step):
            nxt: dict[str, float] = {}
            for s in self.stairs_between(f, f + step):
                cx, cy = s.center
                nxt[s.id] = min(d + math.hypot(px[k][0] - cx, px[k][1] - cy) for k, d in paths.items())
                px[s.id], last[s.id] = (cx, cy), s
            if not nxt:
                return math.inf, None
            paths = nxt
        if from_floor == to_floor:
            return math.hypot(ax - bx, ay - by), None
        best = min(paths, key=lambda k: paths[k] + math.hypot(px[k][0] - bx, px[k][1] - by))
        return paths[best] + math.hypot(px[best][0] - bx, px[best][1] - by), last[best]

    # --- holes (v10) -----------------------------------------------------------
    def hole_at(self, floor: int, x: float, y: float, radius: float) -> Hole | None:
        """The hole whose centre is within ``radius`` px of (floor, x, y), or None."""
        tx, ty = self.tile_of(x, y)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                hole = self.hole_tiles.get((floor, tx + dx, ty + dy))
                if hole is not None and math.hypot(x - hole.center[0], y - hole.center[1]) <= radius:
                    return hole
        return None

    # --- spots ---------------------------------------------------------------
    def spot_by_id(self, spot_id: str) -> HidingSpot | None:
        """Look up a hiding spot by id."""
        return self._spots_by_id.get(spot_id)

    def spot_distance(self, spot: HidingSpot, floor: int, x: float, y: float) -> float:
        """Distance from (floor, x, y) to the edge of a spot's rectangle (0 inside, infinite on another floor)."""
        if spot.floor != floor:
            return math.inf
        rx, ry, rw, rh = spot.pixel_rect
        cx = min(max(x, rx), rx + rw)
        cy = min(max(y, ry), ry + rh)
        return math.hypot(x - cx, y - cy)

    def nearest_spot(self, floor: int, x: float, y: float, max_dist: float,
                     room_id: str | None = None) -> HidingSpot | None:
        """Closest spot on ``floor`` within ``max_dist`` (optionally only in ``room_id``)."""
        best, best_d = None, max_dist
        for spot in self.spots:
            if room_id is not None and spot.room_id != room_id:
                continue
            d = self.spot_distance(spot, floor, x, y)
            if d <= best_d:
                best, best_d = spot, d
        return best

    def approach_points(self, spot: HidingSpot) -> list[tuple[float, float]]:
        """Centres of the free floor tiles next to a spot (on its floor) where a player can use it."""
        points = []
        f = spot.floor
        for ty in range(spot.ty - 1, spot.ty + spot.th + 1):
            for tx in range(spot.tx - 1, spot.tx + spot.tw + 1):
                inside = spot.tx <= tx < spot.tx + spot.tw and spot.ty <= ty < spot.ty + spot.th
                diagonal = (tx in (spot.tx - 1, spot.tx + spot.tw)) and (ty in (spot.ty - 1, spot.ty + spot.th))
                if inside or diagonal or self.is_solid_tile(f, tx, ty):
                    continue
                if self.room_ids[f][ty][tx] == spot.room_id:
                    points.append(((tx + 0.5) * self.tile_size, (ty + 0.5) * self.tile_size))
        return points

    # --- sight -----------------------------------------------------------------------
    def line_of_sight(self, floor: int, ax: float, ay: float, bx: float, by: float) -> bool:
        """True if no wall tile on ``floor`` lies on the segment A->B (ray-marched every LOS_STEP px)."""
        dist = math.hypot(bx - ax, by - ay)
        steps = max(1, int(dist / config.LOS_STEP))
        for i in range(1, steps):
            t = i / steps
            if self.is_wall_tile(floor, *self.tile_of(ax + (bx - ax) * t, ay + (by - ay) * t)):
                return False
        return True

    def cast_ray(self, floor: int, x: float, y: float, angle: float, max_dist: float) -> float:
        """Distance a ray on ``floor`` travels from (x, y) along ``angle`` before hitting a wall."""
        cos_a, sin_a = math.cos(angle), math.sin(angle)
        d = 0.0
        while d < max_dist:
            d = min(d + config.LOS_STEP, max_dist)
            if self.is_wall_tile(floor, *self.tile_of(x + cos_a * d, y + sin_a * d)):
                return max(0.0, d - config.LOS_STEP / 2)
        return max_dist

    # --- collision -----------------------------------------------------------
    def circle_collides(self, floor: int, x: float, y: float, radius: float,
                        extra_solid: AbstractSet[tuple[int, int]] = frozenset()) -> bool:
        """True if a circle at (x, y) on ``floor`` overlaps any solid tile (or one of ``extra_solid``)."""
        t = self.tile_size
        for ty in range(int((y - radius) // t), int((y + radius) // t) + 1):
            for tx in range(int((x - radius) // t), int((x + radius) // t) + 1):
                if not self.is_solid_tile(floor, tx, ty) and (tx, ty) not in extra_solid:
                    continue
                # Closest point of the tile rectangle to the circle centre.
                cx = min(max(x, tx * t), (tx + 1) * t)
                cy = min(max(y, ty * t), (ty + 1) * t)
                if (x - cx) ** 2 + (y - cy) ** 2 < radius * radius:
                    return True
        return False

    def solid_tiles_touching(self, floor: int, x: float, y: float, radius: float) -> list[tuple[int, int]]:
        """The solid tiles a circle at (x, y) on ``floor`` overlaps (what stopped a move; v7 bump sounds)."""
        t = self.tile_size
        out = []
        for ty in range(int((y - radius) // t), int((y + radius) // t) + 1):
            for tx in range(int((x - radius) // t), int((x + radius) // t) + 1):
                if not self.is_solid_tile(floor, tx, ty):
                    continue
                cx = min(max(x, tx * t), (tx + 1) * t)
                cy = min(max(y, ty * t), (ty + 1) * t)
                if (x - cx) ** 2 + (y - cy) ** 2 < radius * radius:
                    out.append((tx, ty))
        return out

    def tiles_touching(self, x: float, y: float, radius: float,
                       tiles: AbstractSet[tuple[int, int]]) -> list[tuple[int, int]]:
        """v11: which of ``tiles`` a circle at (x, y) overlaps."""
        t = self.tile_size
        out = []
        for tx, ty in tiles:
            cx = min(max(x, tx * t), (tx + 1) * t)
            cy = min(max(y, ty * t), (ty + 1) * t)
            if (x - cx) ** 2 + (y - cy) ** 2 < radius * radius:
                out.append((tx, ty))
        return out

    def move_circle(self, floor: int, x: float, y: float, dx: float, dy: float,
                    radius: float, extra_solid: AbstractSet[tuple[int, int]] = frozenset()) -> tuple[float, float]:
        """Move by (dx, dy) on ``floor``, sliding along walls (each axis is tried separately).

        If the whole step on an axis would hit a wall, the player moves as far as fits (so fast
        players still walk right up to walls). Steps must be smaller than ``radius`` to avoid
        tunnelling through walls; at 20 Hz the Hunter moves 12 px per tick (radius 14).
        ``extra_solid`` (v11): more (tx, ty) tiles that are solid for this one move (the doors of rooms
        shut to the Hunter).
        """
        x += dx * self._fit(floor, x, y, dx, 0.0, radius, extra_solid)
        y += dy * self._fit(floor, x, y, 0.0, dy, radius, extra_solid)
        return x, y

    def _fit(self, floor: int, x: float, y: float, dx: float, dy: float, radius: float,
             extra_solid: AbstractSet[tuple[int, int]] = frozenset()) -> float:
        """The largest part (0..1) of the step (dx, dy) that doesn't collide, to ~1/32 of the step."""
        if not (dx or dy) or not self.circle_collides(floor, x + dx, y + dy, radius, extra_solid):
            return 1.0
        lo, hi = 0.0, 1.0
        for _ in range(5):                    # binary search: 5 halvings = within 1/32 of the step
            mid = (lo + hi) / 2
            if self.circle_collides(floor, x + dx * mid, y + dy * mid, radius, extra_solid):
                hi = mid
            else:
                lo = mid
        return lo
