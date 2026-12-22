"""Decorative props shared by server and client (v7): counters, rugs, lamps... and the haunted
decoration (skeletons, glass, chains...).

Props are never hiding spots and never block movement or sight (collision stays exactly as in
common/house_map.py). Their only effect on the game: stepping onto one that has a material makes a
``bump`` noise (server/game_state.py). The client draws them (client/decor.py, renderer.py).
The layout is fixed (a list plus a seeded generator), so every machine has the same props.
"""
from __future__ import annotations

import functools
import random
from dataclasses import dataclass

from common import config


@dataclass(frozen=True)
class Prop:
    """A decorative object on one floor, in tile coordinates (like a HidingSpot)."""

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


# (kind, room_id, floor, tx, ty, tw, th). Rugs are flat and may lie under furniture.
PROPS: list[Prop] = [Prop(*p) for p in [
    # --- ground floor ---
    ("counter", "kitchen", 0, 35, 1, 2, 1),
    ("stove", "kitchen", 0, 37, 1, 2, 1), ("counter", "kitchen", 0, 39, 1, 3, 1),
    ("plant", "kitchen", 0, 42, 9),
    ("rug", "dining_room", 0, 18, 5, 5, 4), ("lamp", "dining_room", 0, 17, 1), ("plant", "dining_room", 0, 27, 1),
    ("rug", "living_room", 0, 2, 3, 4, 3), ("lamp", "living_room", 0, 3, 1), ("plant", "living_room", 0, 15, 1),
    ("plant", "entrance_hall", 0, 5, 11), ("lamp", "entrance_hall", 0, 17, 15),
    ("plant", "entrance_hall", 0, 38, 11), ("rug", "entrance_hall", 0, 29, 12, 6, 3),
    ("sink", "bathroom", 0, 22, 17), ("toilet", "bathroom", 0, 27, 28), ("rug", "bathroom", 0, 23, 24, 3, 2),
    ("lamp", "storage_room", 0, 42, 17),
    # --- first floor ---
    ("plant", "hallway", 1, 5, 11), ("lamp", "hallway", 1, 17, 15), ("plant", "hallway", 1, 38, 11),
    ("rug", "hallway", 1, 29, 12, 6, 3),
    ("lamp", "master_bedroom", 1, 3, 1), ("rug", "master_bedroom", 1, 4, 4, 5, 3), ("plant", "master_bedroom", 1, 12, 1),
    ("toilet", "upstairs_bathroom", 1, 21, 1), ("sink", "upstairs_bathroom", 1, 23, 1),
    ("rug", "upstairs_bathroom", 1, 21, 5, 3, 2),
    ("rug", "kids_bedroom", 1, 34, 4, 4, 3), ("lamp", "kids_bedroom", 1, 31, 1), ("plant", "kids_bedroom", 1, 39, 1),
    ("lamp", "guest_bedroom", 1, 4, 28), ("rug", "guest_bedroom", 1, 5, 21, 4, 3), ("plant", "guest_bedroom", 1, 15, 17),
    ("rug", "study", 1, 24, 20, 3, 3), ("lamp", "study", 1, 24, 28), ("plant", "study", 1, 17, 17),
    ("lamp", "attic_access", 1, 42, 17),
    # --- second floor (v10) ---
    ("plant", "upper_hallway", 2, 5, 11), ("lamp", "upper_hallway", 2, 17, 15), ("plant", "upper_hallway", 2, 38, 11),
    ("rug", "upper_hallway", 2, 29, 12, 6, 3),
    ("lamp", "library", 2, 14, 1), ("rug", "library", 2, 3, 3, 3, 3),
    ("toilet", "top_bathroom", 2, 22, 1), ("sink", "top_bathroom", 2, 19, 9), ("rug", "top_bathroom", 2, 21, 5, 3, 2),
    ("rug", "nursery", 2, 36, 4, 4, 3), ("lamp", "nursery", 2, 30, 1),
    ("lamp", "old_chapel", 2, 1, 17), ("rug", "old_chapel", 2, 7, 24, 5, 2),
    ("lamp", "dusty_bedroom", 2, 27, 28), ("rug", "dusty_bedroom", 2, 21, 21, 4, 3),
    ("lamp", "storeroom", 2, 42, 17),
]]

def props_on(floor: int) -> list[Prop]:
    """Props on one floor."""
    return [p for p in PROPS if p.floor == floor]


def lamps_on(floor: int) -> list[Prop]:
    """Lamps on one floor (they light up a little circle in the dark)."""
    return [p for p in PROPS if p.floor == floor and p.kind == "lamp"]


# ================================================================== haunted house
# Spooky decoration in every room: walkable, never blocks movement or sight, drawn under the
# darkness by the client. Placed by a seeded generator (same layout on server and clients) that
# keeps the same rules as the props above: never on a hiding spot, a door (or next to one),
# the stairs, a landing or a portal; objects also leave the tiles you use a hiding spot from free.
WALL_KINDS = ("portrait", "broken_mirror", "wall_blood")          # hang on the wall above a room's top row
FLAT_KINDS = ("blood_pool", "blood_smear", "handprints", "shattered_glass", "cracked_floor")
OBJECT_KINDS = ("skull", "skeleton_sitting", "skeleton_lying", "broken_chair", "broken_table",
                "candles", "chains", "old_coffin", "creepy_doll")
CORNER_KINDS = ("cobweb",)                                         # in room corners, over everything
AGAINST_WALL = ("skeleton_sitting", "chains", "candles", "creepy_doll", "old_coffin", "broken_chair")
WIDE_KINDS = ("blood_smear", "skeleton_lying", "old_coffin")       # 2 tiles long
HAUNT_KINDS = WALL_KINDS + FLAT_KINDS + OBJECT_KINDS + CORNER_KINDS
HAUNT_SEED = 1313

ROOM_HAUNTS: dict[str, tuple[str, ...]] = {
    "living_room": ("portrait", "portrait", "skeleton_sitting", "candles", "broken_chair", "blood_smear", "cracked_floor"),
    "dining_room": ("portrait", "wall_blood", "candles", "skull", "broken_chair", "blood_pool", "shattered_glass"),
    "kitchen": ("wall_blood", "blood_pool", "handprints", "shattered_glass", "skull", "cracked_floor", "broken_table"),
    "entrance_hall": ("portrait", "portrait", "portrait", "broken_mirror", "candles", "candles", "blood_smear",
                      "handprints", "cracked_floor", "creepy_doll", "skull"),
    "garage": ("wall_blood", "chains", "chains", "skeleton_lying", "old_coffin", "blood_pool", "cracked_floor"),
    "bathroom": ("broken_mirror", "wall_blood", "handprints", "blood_smear", "shattered_glass", "blood_pool"),
    "storage_room": ("wall_blood", "chains", "skeleton_sitting", "skull", "cracked_floor", "creepy_doll", "candles", "blood_pool"),
    "master_bedroom": ("portrait", "broken_mirror", "candles", "skeleton_lying", "blood_pool", "creepy_doll"),
    "upstairs_bathroom": ("broken_mirror", "wall_blood", "handprints", "shattered_glass", "blood_smear"),
    "kids_bedroom": ("portrait", "creepy_doll", "creepy_doll", "cracked_floor", "handprints", "broken_chair"),
    "hallway": ("portrait", "portrait", "portrait", "wall_blood", "candles", "candles", "blood_smear",
                "cracked_floor", "skull", "creepy_doll"),
    "guest_bedroom": ("portrait", "broken_mirror", "skeleton_sitting", "candles", "shattered_glass", "blood_pool"),
    "study": ("portrait", "portrait", "skull", "candles", "broken_table", "blood_pool", "cracked_floor"),
    "attic_access": ("portrait", "chains", "chains", "skeleton_lying", "creepy_doll", "cracked_floor", "skull", "candles"),
    # second floor (v10)
    "upper_hallway": ("portrait", "portrait", "wall_blood", "candles", "blood_smear", "cracked_floor", "skull",
                      "creepy_doll", "chains"),
    "library": ("portrait", "portrait", "skeleton_sitting", "candles", "broken_table", "skull", "shattered_glass"),
    "top_bathroom": ("broken_mirror", "wall_blood", "handprints", "blood_pool", "shattered_glass"),
    "nursery": ("portrait", "creepy_doll", "creepy_doll", "creepy_doll", "broken_chair", "handprints", "cracked_floor"),
    "old_chapel": ("portrait", "wall_blood", "candles", "candles", "candles", "old_coffin", "skull", "skeleton_lying",
                   "blood_pool"),
    "dusty_bedroom": ("broken_mirror", "portrait", "skeleton_lying", "blood_smear", "creepy_doll", "cracked_floor"),
    "storeroom": ("wall_blood", "chains", "chains", "skeleton_sitting", "skull", "old_coffin", "cracked_floor", "blood_pool"),
}


def _wall_candidates(house, room) -> list[tuple[int, int, int, int]]:
    """Wall tiles directly above the room's top row (their front face is what you see), away from doors."""
    f, y = room.floor, room.y - 1
    out = []
    for x in range(room.x, room.x + room.w):
        near_door = any(house.is_door_tile(f, x + dx, y + dy) for dx in (-1, 0, 1) for dy in (0, 1))
        if house.is_wall_tile(f, x, y) and not near_door and (f, x, room.y) not in house.stair_tiles:
            out.append((x, y, 1, 1))
    return out


def _blocked(house, floor: int, strict: bool) -> set[tuple[int, int]]:
    """Tiles decoration must stay off (``strict`` for objects: also where you stand to use a hiding spot)."""
    t = house.tile_size
    bad = {(x, y) for (f, x, y) in house.spot_tiles if f == floor}
    bad |= {(x, y) for (f, x, y) in house.stair_tiles if f == floor}
    bad |= {(p.tx, p.ty) for p in house.portals.values() if p.floor == floor}
    bad |= {(h.tx + dx, h.ty + dy) for h in house.holes.values() if h.floor == floor   # v10: holes + a ring
            for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    for door in house.doors.values():
        if door.floor == floor:
            bad |= {(x + dx, y + dy) for x, y in door.tiles for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    for st in house.stairs_on(floor):
        lx, ly = st.landing
        bad |= {(lx + dx, ly + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    if strict:
        for spot in house.spots:
            if spot.floor == floor:
                bad |= {(int(px // t), int(py // t)) for px, py in house.approach_points(spot)}
        bad |= {(int(px // t), int(py // t)) for px, py in house.spawn_points()} if floor == 0 else set()
    return bad


def _floor_candidates(house, room, kind: str, used: set[tuple[int, int, int]]) -> list[tuple[int, int, int, int]]:
    """Free (tx, ty, tw, th) rectangles in ``room`` for a floor decoration of ``kind``."""
    f = room.floor
    obj = kind in OBJECT_KINDS
    bad = _blocked(house, f, strict=obj) | {(x, y) for (fl, x, y) in used if fl == f}
    own = {(p.tx + dx, p.ty + dy) for p in PROPS if p.floor == f and p.kind != "rug"
           for dx in range(p.tw) for dy in range(p.th)}
    bad |= own
    shapes = [(2, 1), (1, 2)] if kind in WIDE_KINDS else [(1, 1)]
    out = []
    for ty in range(room.y, room.y + room.h):
        for tx in range(room.x, room.x + room.w):
            for tw, th in shapes:
                tiles = [(tx + dx, ty + dy) for dx in range(tw) for dy in range(th)]
                if any(house.room_ids[f][y][x] != room.id if 0 <= y < house.height and 0 <= x < house.width
                       else True for x, y in tiles):
                    continue
                if any(t in bad or house.is_solid_tile(f, *t) for t in tiles):
                    continue
                if kind in AGAINST_WALL and not any(house.is_wall_tile(f, x + dx, y + dy) for x, y in tiles
                                                    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0))):
                    continue
                out.append((tx, ty, tw, th))
    return out


def _corner_tiles(house, room) -> list[tuple[int, int, int, int]]:
    """The room's four corner tiles where two walls meet (cobwebs), not doors, stairs or portals."""
    f = room.floor
    portals = {(p.tx, p.ty) for p in house.portals.values() if p.floor == f}
    out = []
    for tx, dx in ((room.x, -1), (room.x + room.w - 1, 1)):
        for ty, dy in ((room.y, -1), (room.y + room.h - 1, 1)):
            walls = house.is_wall_tile(f, tx + dx, ty) and house.is_wall_tile(f, tx, ty + dy)
            if walls and (tx, ty) not in portals and (f, tx, ty) not in house.stair_tiles:
                out.append((tx, ty, 1, 1))
    return out


def _generate_haunts() -> list[Prop]:
    from common.house_map import HouseMap  # imported here: house_map must not depend on props
    house = HouseMap(config.MAX_FLOORS)   # v10: the full building; a smaller one ignores the top floors
    rng = random.Random(HAUNT_SEED)
    out: list[Prop] = []
    used: set[tuple[int, int, int]] = set()   # (floor, tx, ty) taken by a haunted floor prop, plus a ring around objects
    for room in house.rooms.values():
        wall_used: list[int] = []
        for kind in ROOM_HAUNTS.get(room.id, ()):
            if kind in WALL_KINDS:
                cands = [c for c in _wall_candidates(house, room) if all(abs(c[0] - x) >= 3 for x in wall_used)]
            else:
                cands = _floor_candidates(house, room, kind, used)
            if not cands:
                continue
            tx, ty, tw, th = rng.choice(cands)
            out.append(Prop(kind, room.id, room.floor, tx, ty, tw, th))
            if kind in WALL_KINDS:
                wall_used.append(tx)
                continue
            ring = 1 if kind in OBJECT_KINDS else 0   # objects keep a tile of space around them
            used |= {(room.floor, x, y) for x in range(tx - ring, tx + tw + ring) for y in range(ty - ring, ty + th + ring)}
        for tx, ty, tw, th in _corner_tiles(house, room):
            if rng.random() < 0.75:
                out.append(Prop("cobweb", room.id, room.floor, tx, ty, tw, th))
    return out


@functools.lru_cache(maxsize=1)
def haunts() -> tuple[Prop, ...]:
    """All haunted decoration (computed once)."""
    return tuple(_generate_haunts())


def haunts_on(floor: int) -> list[Prop]:
    """Haunted decoration on one floor."""
    return [p for p in haunts() if p.floor == floor]


def candles_on(floor: int) -> list[Prop]:
    """Candle clusters on one floor (small flickering lights)."""
    return [p for p in haunts() if p.floor == floor and p.kind == "candles"]


def portraits_on(floor: int) -> list[Prop]:
    """Haunted portraits on one floor (their eyes follow you)."""
    return [p for p in haunts() if p.floor == floor and p.kind == "portrait"]


# ================================================================== sound materials (v7 bump noises)
PROP_MATERIAL: dict[str, str] = {
    "skull": "bone", "skeleton_sitting": "bone", "skeleton_lying": "bone",
    "shattered_glass": "glass", "lamp": "glass",
    "broken_chair": "wood", "broken_table": "wood", "cracked_floor": "wood", "old_coffin": "wood",
    "counter": "wood",
    "chains": "chain", "candles": "metal", "stove": "metal",   # v13: chains clink (own material)
    "sink": "porcelain", "toilet": "porcelain",
    "creepy_doll": "cloth", "plant": "soft",
}  # anything else (rugs, blood, cobwebs, wall pieces) is silent

SPOT_MATERIAL: dict[str, str] = {
    "bed": "soft", "under_bed": "soft", "sofa": "soft", "armchair": "soft", "curtain": "soft",
    "shower_curtain": "soft", "old_mattress": "soft", "laundry_basket": "soft",
    "boxes": "cardboard", "bathtub": "porcelain", "under_sink": "porcelain",
    "fridge_side": "metal", "freezer": "metal", "old_fridge": "metal", "washing_machine": "metal",
    "car": "metal", "tool_cabinet": "metal", "filing_cabinet": "metal",
    "stacked_boxes": "cardboard", "rusty_locker": "metal",        # v12 maze spots (barrels, crates... wood)
}  # every other hiding spot (wardrobe, table, desk, crate, chest, coffin...) is wood; stairs are wood


def spot_material(kind: str) -> str:
    """What a hiding spot's furniture sounds like when someone bumps into it."""
    return SPOT_MATERIAL.get(kind, "wood")


@functools.lru_cache(maxsize=1)
def sounding_props() -> dict[tuple[int, int, int], tuple[Prop, str]]:
    """(floor, tx, ty) -> (prop, material) for every tile covered by a prop that makes a sound."""
    out: dict[tuple[int, int, int], tuple[Prop, str]] = {}
    for prop in list(PROPS) + list(haunts()):
        material = PROP_MATERIAL.get(prop.kind)
        if material is None:
            continue
        for dx in range(prop.tw):
            for dy in range(prop.th):
                out[(prop.floor, prop.tx + dx, prop.ty + dy)] = (prop, material)
    return out
