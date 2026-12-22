"""The Maze (v12): an abandoned outdoor area of winding paths with 10-12 irregular rooms.

One level (floor 0) of ``MAZE_W`` x ``MAZE_H`` tiles, built from a seed by ``_generate``:

1. Everything starts as wall. A maze of paths 2 tiles wide is carved on a grid of 3-tile cells
   (a "recursive backtracker", then a few extra openings so the maze has loops).
2. A clearing in the middle is the spawn area.
3. The area is split into 4 x 3 regions. 10-12 of them get a room: a hand-made shape (L, T, cross,
   crooked polygon, round cave, crooked U), turned or mirrored, at a random place in the region, so the
   rooms are scattered and never stand in a row. Each room is fenced by a 1-tile wall ring.
4. Each room gets 1-2 doorways (2 tiles wide) with a short corridor to the nearest path.
5. Hiding spots (2-4 per room, a few in dead ends of the paths), holes (about half the rooms),
   decoration and potion places.
6. Check: every path tile, room tile, doorway and hiding spot can be reached from the clearing. If not
   (or fewer than 10 rooms fit), the same steps run again with ``seed + 1``, and so on. So one seed
   always gives the same maze, on the server and on every client.

``MazeMap`` has the same queries as ``HouseMap`` (it is a subclass); everything outside the rooms is the
region ``maze_paths``, which counts as a hallway (never a Hunter room cooldown).
"""
from __future__ import annotations

import functools
import random
from collections import deque
from dataclasses import dataclass, field

from common import config
from common.house_map import DOOR, FLOOR, WALL, Door, HidingSpot, Hole, HouseMap, Room
from common.props import PROP_MATERIAL, Prop

W, H = config.MAZE_W, config.MAZE_H
PATHS = "maze_paths"
CELL = 3                               # maze grid: 2 floor tiles + 1 wall tile per cell
CLEARING = (26, 18, 6, 4)              # (x, y, w, h) tiles: the spawn clearing in the middle
REGIONS = (4, 3)                       # rooms are spread over 4 x 3 regions
MIN_ROOMS, MAX_ROOMS = 10, 12
LOOP_CHANCE = 0.12                     # extra openings between maze cells (so it has loops)
SPOT_KINDS = ("crate", "stacked_boxes", "broken_wardrobe", "overturned_table", "barrel", "rusty_locker",
              "rubble_pile")
PATH_SPOTS = 6                         # hiding spots along the paths (in dead ends)
DECOR_KINDS = ("skull", "skeleton_lying", "skeleton_sitting", "bones", "shattered_glass", "chains",
               "blood_pool", "blood_smear", "barrel", "rubble")
DECOR_COUNT = 80
DECOR_MATERIAL = {"bones": "bone", "barrel": "wood", "rubble": "stone"}   # plus the house ones (skull, glass, chains...)

ROOM_NAMES: tuple[tuple[str, str], ...] = (
    ("maze_bone_pit", "Bone Pit"), ("maze_hollow_cave", "Hollow Cave"), ("maze_rotten_shack", "Rotten Shack"),
    ("maze_sunken_chapel", "Sunken Chapel"), ("maze_collapsed_mine", "Collapsed Mine"),
    ("maze_old_well", "Old Well"), ("maze_butchers_hut", "Butcher's Hut"), ("maze_drowned_cellar", "Drowned Cellar"),
    ("maze_hanging_tree", "Hanging Tree"), ("maze_witchs_hut", "Witch's Hut"), ("maze_ruined_mill", "Ruined Mill"),
    ("maze_crows_nest", "Crow's Nest"),
)
WOODEN_ROOMS = ("maze_rotten_shack", "maze_butchers_hut", "maze_witchs_hut", "maze_ruined_mill",
                "maze_crows_nest", "maze_sunken_chapel")   # plank floors; the others are rock

# Hand-made room shapes ('#' = floor). Each is turned and mirrored into up to 8 variants.
TEMPLATES: dict[str, tuple[str, ...]] = {
    "L": ("###....",
          "###....",
          "###....",
          "#######",
          "#######",
          "#######"),
    "T": ("#########",
          "#########",
          "#########",
          "...###...",
          "...###...",
          "...###..."),
    "cross": ("..###..",
              "..###..",
              "#######",
              "#######",
              "#######",
              "..###..",
              "..###.."),
    "crooked": ("####....",
                "#####...",
                "######..",
                ".######.",
                "..######",
                "...#####"),
    "cave": ("..####..",
             ".######.",
             "########",
             "########",
             "########",
             ".######.",
             "..####.."),
    "u": ("###..###",
          "###..###",
          "###..###",
          "########",
          "########"),
}


def _variants(rows: tuple[str, ...]) -> list[frozenset[tuple[int, int]]]:
    """All turns and mirror images of a template, each moved so its top-left is (0, 0)."""
    cells = {(x, y) for y, row in enumerate(rows) for x, c in enumerate(row) if c == "#"}
    out: set[frozenset[tuple[int, int]]] = set()
    for mirror in (False, True):
        shape = {(-x, y) for x, y in cells} if mirror else set(cells)
        for _ in range(4):
            shape = {(-y, x) for x, y in shape}                          # turn 90 degrees
            mx, my = min(x for x, _ in shape), min(y for _, y in shape)
            out.add(frozenset((x - mx, y - my) for x, y in shape))
    return sorted(out, key=sorted)


SHAPES: tuple[frozenset[tuple[int, int]], ...] = tuple(s for t in TEMPLATES.values() for s in _variants(t))
NEIGHBOURS4 = ((1, 0), (-1, 0), (0, 1), (0, -1))
NEIGHBOURS8 = tuple((dx, dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy)


@dataclass
class Layout:
    """What the generator made (plain data; ``MazeMap`` turns it into the HouseMap structures)."""

    seed: int
    tiles: list[list[int]]
    room_ids: list[list[str | None]]
    rooms: list[Room]
    doors: list[tuple[str, tuple[tuple[int, int], ...], tuple[str, ...], tuple[tuple[int, int], ...]]]
    spots: list[HidingSpot]
    hole_rooms: list[str]
    decor: list[Prop] = field(default_factory=list)


class _Failed(Exception):
    """This seed gave an unusable maze: try the next one."""


def _carve_maze(rng: random.Random, tiles: list[list[int]]) -> None:
    """Paths 2 tiles wide on a grid of CELL-tile cells (recursive backtracker + a few loops)."""
    cols, rows = (W - 1) // CELL, (H - 1) // CELL

    def cell_tiles(i: int, j: int) -> list[tuple[int, int]]:
        x, y = 1 + CELL * i, 1 + CELL * j
        return [(x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)]

    def opening(i: int, j: int, di: int, dj: int) -> list[tuple[int, int]]:
        x, y = 1 + CELL * i, 1 + CELL * j
        return [(x + 2, y), (x + 2, y + 1)] if di else [(x, y + 2), (x + 1, y + 2)]

    for i in range(cols):
        for j in range(rows):
            for x, y in cell_tiles(i, j):
                tiles[y][x] = FLOOR
    start = ((CLEARING[0] - 1) // CELL, (CLEARING[1] - 1) // CELL)
    seen, stack = {start}, [start]
    while stack:
        i, j = stack[-1]
        options = [(di, dj) for di, dj in NEIGHBOURS4 if 0 <= i + di < cols and 0 <= j + dj < rows
                   and (i + di, j + dj) not in seen]
        if not options:
            stack.pop()
            continue
        di, dj = rng.choice(options)
        a = (i, j) if di + dj > 0 else (i + di, j + dj)       # the opening belongs to the left/top cell
        for x, y in opening(a[0], a[1], abs(di), abs(dj)):
            tiles[y][x] = FLOOR
        seen.add((i + di, j + dj))
        stack.append((i + di, j + dj))
    for i in range(cols):                                      # extra openings: loops
        for j in range(rows):
            for di, dj in ((1, 0), (0, 1)):
                if i + di < cols and j + dj < rows and rng.random() < LOOP_CHANCE:
                    for x, y in opening(i, j, di, dj):
                        tiles[y][x] = FLOOR


def _dilate(tiles: frozenset[tuple[int, int]] | set[tuple[int, int]]) -> set[tuple[int, int]]:
    return {(x + dx, y + dy) for x, y in tiles for dx in (-1, 0, 1) for dy in (-1, 0, 1)}


def _place_rooms(rng: random.Random, tiles, room_ids) -> tuple[list[Room], set[tuple[int, int]]]:
    """10-12 rooms, one per region (in random regions), each with a wall ring. Returns rooms + reserved tiles."""
    cx, cy, cw, ch = CLEARING
    clearing_zone = {(x, y) for x in range(cx - 2, cx + cw + 2) for y in range(cy - 2, cy + ch + 2)}
    wanted = rng.randint(MIN_ROOMS, MAX_ROOMS)
    regions = [(i, j) for i in range(REGIONS[0]) for j in range(REGIONS[1])]
    rng.shuffle(regions)
    names = list(ROOM_NAMES)
    rng.shuffle(names)
    rooms: list[Room] = []
    reserved: set[tuple[int, int]] = set()     # room tiles + wall rings (+ a 1-tile gap to the next room)
    for i, j in regions:
        if len(rooms) == wanted:
            break
        x0, x1 = round(i * W / REGIONS[0]), round((i + 1) * W / REGIONS[0])
        y0, y1 = round(j * H / REGIONS[1]), round((j + 1) * H / REGIONS[1])
        for _ in range(40):
            shape = rng.choice(SHAPES)
            sw, sh = max(x for x, _ in shape) + 1, max(y for _, y in shape) + 1
            lo_x, hi_x = max(x0 + 2, 2), min(x1 - sw - 2, W - sw - 2)
            lo_y, hi_y = max(y0 + 2, 2), min(y1 - sh - 2, H - sh - 2)
            if lo_x > hi_x or lo_y > hi_y:
                continue
            ox, oy = rng.randint(lo_x, hi_x), rng.randint(lo_y, hi_y)
            cells = frozenset((ox + x, oy + y) for x, y in shape)
            ring = _dilate(cells) - cells
            if (cells | ring) & (clearing_zone | reserved):
                continue
            room_id, name = names[len(rooms)]
            for x, y in ring:
                tiles[y][x] = WALL
            for x, y in cells:
                tiles[y][x] = FLOOR
                room_ids[y][x] = room_id
            reserved |= _dilate(cells | ring)
            rooms.append(Room(room_id, name, 0, ox, oy, sw, sh, cells))
            break
    if len(rooms) < MIN_ROOMS:
        raise _Failed("rooms")
    return rooms, reserved


def _doorways(rng: random.Random, room: Room, tiles, room_ids, reserved_others: set[tuple[int, int]]):
    """1-2 doorways (2 wall-ring tiles side by side) with a straight corridor out to a path.

    Returns [(door tiles, outside tiles)]: outside = the 2 path tiles right outside the doorway."""
    cells = room.tile_set
    own_zone = _dilate(cells)                            # the room and its own wall ring
    options = []
    for x, y in sorted(cells):
        for dx, dy in NEIGHBOURS4:                       # a ring tile on this side of the room...
            a = (x + dx, y + dy)
            if a in cells:
                continue
            side = (abs(dy), abs(dx))                    # ...and its neighbour along the wall
            b = (a[0] + side[0], a[1] + side[1])
            inner_b = (b[0] - dx, b[1] - dy)
            if b in cells or inner_b not in cells:
                continue
            for step in range(1, 5):                     # walk outwards until both tiles are path
                pa = (a[0] + dx * step, a[1] + dy * step)
                pb = (b[0] + dx * step, b[1] + dy * step)
                if not all(1 <= p[0] < W - 1 and 1 <= p[1] < H - 1 for p in (pa, pb)):
                    break
                if pa in reserved_others or pb in reserved_others or pa in own_zone or pb in own_zone:
                    break
                if all(tiles[p[1]][p[0]] == FLOOR and room_ids[p[1]][p[0]] is None for p in (pa, pb)):
                    corridor = [(a[0] + dx * s, a[1] + dy * s) for s in range(1, step)] + \
                               [(b[0] + dx * s, b[1] + dy * s) for s in range(1, step)]
                    outside = ((a[0] + dx, a[1] + dy), (b[0] + dx, b[1] + dy))
                    options.append((step, (a, b), (dx, dy), corridor, outside))
                    break
    if not options:
        raise _Failed(f"no doorway for {room.id}")
    rng.shuffle(options)
    options.sort(key=lambda o: o[0])                     # short corridors first
    count = 2 if len(cells) >= 30 and rng.random() < 0.6 else 1
    chosen = [options[0]]
    for o in options[1:]:
        if len(chosen) == count:
            break
        if o[2] != chosen[0][2] and o[0] <= 3:           # a second doorway on another side of the room
            chosen.append(o)
    out = []
    for _, (a, b), _, corridor, outside in chosen:
        for x, y in corridor:
            tiles[y][x] = FLOOR
        tiles[a[1]][a[0]] = DOOR
        tiles[b[1]][b[0]] = DOOR
        out.append(((a, b), outside))
    return out


def _reachable(tiles, blocked: set[tuple[int, int]], start: tuple[int, int]) -> set[tuple[int, int]]:
    seen, todo = {start}, deque([start])
    while todo:
        x, y = todo.popleft()
        for dx, dy in NEIGHBOURS4:
            n = (x + dx, y + dy)
            if n not in seen and 0 <= n[0] < W and 0 <= n[1] < H and tiles[n[1]][n[0]] != WALL and n not in blocked:
                seen.add(n)
                todo.append(n)
    return seen


def _tunnel(tiles, rings: set[tuple[int, int]], region: set[tuple[int, int]],
            reach: set[tuple[int, int]]) -> set[tuple[int, int]] | None:
    """Dig the shortest tunnel (2 tiles wide where it can be) from a cut-off ``region`` to ``reach``.
    Returns the tiles dug, or None if there is no way (only through a room)."""
    dug: set[tuple[int, int]] = set()
    prev: dict[tuple[int, int], tuple[int, int] | None] = {t: None for t in region}
    todo = deque(sorted(region))
    while todo:
        cur = todo.popleft()
        if cur in reach:
            while cur is not None:
                x, y = cur
                if tiles[y][x] == WALL:
                    tiles[y][x] = FLOOR
                    dug.add((x, y))
                    for wx, wy in ((x + 1, y), (x, y + 1)):    # widen to 2 tiles where it is free
                        if 1 <= wx < W - 1 and 1 <= wy < H - 1 and (wx, wy) not in rings and tiles[wy][wx] == WALL:
                            tiles[wy][wx] = FLOOR
                            dug.add((wx, wy))
                cur = prev[cur]
            return dug
        x, y = cur
        for dx, dy in NEIGHBOURS4:
            n = (x + dx, y + dy)
            if n in prev or not (1 <= n[0] < W - 1 and 1 <= n[1] < H - 1):
                continue
            if tiles[n[1]][n[0]] == WALL and n in rings:
                continue
            prev[n] = cur
            todo.append(n)
    return None


def _all_open(tiles, blocked: set[tuple[int, int]]) -> set[tuple[int, int]]:
    return {(x, y) for y in range(H) for x in range(W) if tiles[y][x] != WALL and (x, y) not in blocked}


def _connected(tiles, blocked: set[tuple[int, int]]) -> bool:
    start = (CLEARING[0] + 1, CLEARING[1] + 1)
    return _reachable(tiles, blocked, start) == _all_open(tiles, blocked)


def _place_spots(rng, rooms, tiles, room_ids, door_tiles) -> list[HidingSpot]:
    """2-4 spots against the wall in each room, PATH_SPOTS in dead ends of the paths. A spot never goes
    within 2 tiles of a doorway and never cuts any floor tile off from the rest."""
    near_door = {(x + dx, y + dy) for x, y in door_tiles for dx in range(-2, 3) for dy in range(-2, 3)}
    cx, cy, cw, ch = CLEARING
    clearing = {(x, y) for x in range(cx - 1, cx + cw + 1) for y in range(cy - 1, cy + ch + 1)}
    taken: set[tuple[int, int]] = set()
    spots: list[HidingSpot] = []
    counts: dict[tuple[str, str], int] = {}

    def try_place(room_id: str, cands: list[tuple[int, int]], want: int) -> int:
        rng.shuffle(cands)
        placed = 0
        for x, y in cands:
            if placed == want:
                break
            if (x, y) in near_door or any((x + dx, y + dy) in taken for dx, dy in NEIGHBOURS8):
                continue
            if not _keeps_connected(tiles, taken, x, y):
                continue
            kind = rng.choice(SPOT_KINDS)
            n = counts.get((room_id, kind), 0) + 1
            counts[(room_id, kind)] = n
            spot_id = f"maze_path_{kind}_{n}" if room_id == PATHS else f"{room_id}_{kind}_{n}"
            spots.append(HidingSpot(spot_id, kind, room_id, 0, x, y))
            taken.add((x, y))
            placed += 1
        return placed

    for room in rooms:
        against_wall = [(x, y) for x, y in sorted(room.tile_set)
                        if any(tiles[y + dy][x + dx] == WALL for dx, dy in NEIGHBOURS4)]
        if try_place(room.id, against_wall, rng.randint(2, 4)) < 2:
            raise _Failed(f"spots in {room.id}")
    dead_ends = [(x, y) for y in range(1, H - 1) for x in range(1, W - 1)
                 if tiles[y][x] == FLOOR and room_ids[y][x] == PATHS and (x, y) not in clearing
                 and sum(tiles[y + dy][x + dx] == WALL for dx, dy in NEIGHBOURS4) >= 2
                 and sum(tiles[y + dy][x + dx] == WALL for dx, dy in NEIGHBOURS8) >= 5]
    try_place(PATHS, dead_ends, PATH_SPOTS)
    if not _connected(tiles, taken):                     # the local test below is enough; this proves it
        raise _Failed("spots cut the maze")
    return spots


RING = ((-1, -1), (0, -1), (1, -1), (1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0))   # the 8 tiles around one, in order


def _keeps_connected(tiles, taken: set[tuple[int, int]], x: int, y: int) -> bool:
    """Does the map stay connected if tile (x, y) becomes solid? True when its open side neighbours are
    still joined to each other around it (through the open tiles of the 3 x 3 ring). That is enough:
    any way that went through (x, y) can go around it instead."""
    is_open = [tiles[y + dy][x + dx] != WALL and (x + dx, y + dy) not in taken for dx, dy in RING]
    sides = [i for i in (1, 3, 5, 7) if is_open[i]]
    if len(sides) <= 1:
        return True
    groups, current = [], -1
    for i in range(8):                       # label runs of open ring tiles (the ring wraps around)
        if is_open[i]:
            if current < 0:
                groups.append([])
                current = len(groups) - 1
            groups[current].append(i)
        else:
            current = -1
    if is_open[0] and is_open[7] and len(groups) > 1:
        groups[0] += groups.pop()            # the run through position 7 -> 0 is one run
    group_of = {i: g for g, run in enumerate(groups) for i in run}
    return len({group_of[i] for i in sides}) == 1


@functools.lru_cache(maxsize=8)
def generate(seed: int) -> Layout:
    """The maze for ``seed`` (tries seed, seed + 1, ... until every check passes). Cached: it is plain data."""
    for attempt in range(200):
        try:
            return _generate(seed + attempt)
        except _Failed:
            continue
    raise RuntimeError(f"no usable maze near seed {seed}")


def _generate(seed: int) -> Layout:
    rng = random.Random(seed)
    tiles = [[WALL] * W for _ in range(H)]
    room_ids: list[list[str | None]] = [[None] * W for _ in range(H)]
    _carve_maze(rng, tiles)
    cx, cy, cw, ch = CLEARING
    for y in range(cy, cy + ch):
        for x in range(cx, cx + cw):
            tiles[y][x] = FLOOR
    rooms, reserved = _place_rooms(rng, tiles, room_ids)
    doors = []
    for room in rooms:
        own = _dilate(_dilate(room.tile_set))
        for (a, b), outside in _doorways(rng, room, tiles, room_ids, reserved - own):
            doors.append((room.id, (a, b), outside))
    # Rings and corridors can cut bits of path off from the rest: dig a tunnel from each cut-off bit to
    # the nearest reachable path, around the rooms (never through a room or its wall ring).
    rings = set()
    for room in rooms:
        rings |= _dilate(room.tile_set)
    reach = _reachable(tiles, set(), (CLEARING[0] + 1, CLEARING[1] + 1))
    cut = _all_open(tiles, set()) - reach
    while cut:
        region = _reachable(tiles, set(), min(cut))      # one cut-off area
        dug = _tunnel(tiles, rings, region, reach)
        if dug is None:
            raise _Failed("room cut off")
        reach |= region | dug
        cut -= region
    for y in range(H):                                     # everything outside the rooms is the paths
        for x in range(W):
            if tiles[y][x] == FLOOR and room_ids[y][x] is None:
                room_ids[y][x] = PATHS
    if not _connected(tiles, set()):
        raise _Failed("not connected")
    door_tiles = {t for _, pair, _ in doors for t in pair}
    spots = _place_spots(rng, rooms, tiles, room_ids, door_tiles)
    hole_rooms = sorted(rng.sample([r.id for r in rooms], len(rooms) // 2))
    named_doors = []
    per_room: dict[str, int] = {}
    for room_id, pair, outside in doors:
        per_room[room_id] = per_room.get(room_id, 0) + 1
        suffix = "" if per_room[room_id] == 1 else f"_{per_room[room_id]}"
        names = tuple(sorted((room_id, PATHS)))
        named_doors.append((f"door_{room_id}_{PATHS}{suffix}", pair, names, outside))
    return Layout(seed, tiles, room_ids, rooms, named_doors, spots, hole_rooms)


class MazeMap(HouseMap):
    """The Maze for one seed: the same structures and queries as the house, on one level."""

    map_id = config.MAP_MAZE
    hallways = (PATHS,)
    room_fog = True           # v15: room visibility here too (rooms + The Paths are the regions)
    torch_tiles = config.TORCH_TILES_MAZE   # v17: a longer beam outdoors

    def __init__(self, seed: int) -> None:  # noqa: D107 (HouseMap.__init__ is not called: other data)
        layout = generate(seed)
        self.seed = seed
        self.layout_seed = layout.seed            # seed + n if the first seeds failed the checks
        self.width, self.height, self.floors = W, H, 1
        self.tile_size = config.TILE_SIZE
        self.tiles = [[list(row) for row in layout.tiles]]
        self.room_ids = [[list(row) for row in layout.room_ids]]
        self.rooms = {r.id: r for r in layout.rooms}
        paths = frozenset((x, y) for y in range(H) for x in range(W) if layout.room_ids[y][x] == PATHS)
        self.rooms[PATHS] = Room(PATHS, "The Paths", 0, 0, 0, W, H, paths)   # a hallway, like the house's
        self.spots = list(layout.spots)
        self._spots_by_id = {s.id: s for s in self.spots}
        self.spot_tiles = {(0, s.tx, s.ty): s for s in self.spots}
        self.stairs = {}
        self.stair_tiles = set()
        self.doors: dict[str, Door] = {}
        self.door_of_tile = {}
        self._outside: dict[str, list[tuple[int, int]]] = {}
        for door_id, pair, names, outside in layout.doors:
            door = Door(door_id, 0, pair, names)
            self.doors[door_id] = door
            self._outside[door_id] = list(outside)
            for tx, ty in pair:
                self.door_of_tile[(0, tx, ty)] = door
        self.locked_tiles = set()
        self.portals = {}
        self.holes = self._place_holes(layout.hole_rooms)
        self.hole_tiles = {(h.floor, h.tx, h.ty): h for h in self.holes.values()}
        self.decor = _decorate(self, layout.seed)
        self._sounding = {(p.floor, p.tx + dx, p.ty + dy): (p, m) for p in self.decor
                          if (m := DECOR_MATERIAL.get(p.kind) or PROP_MATERIAL.get(p.kind))
                          for dx in range(p.tw) for dy in range(p.th)}

    # --- maze-specific answers to the HouseMap queries ---------------------------------
    def spawn_points(self) -> list[tuple[float, float]]:
        """Pixel centres around the edge of the clearing in the middle (everyone starts there; the
        dead campfire is in its centre). One per player (MAX_PLAYERS = 8), staggered so no two are
        closer than ~1.4 tiles."""
        cx, cy, cw, ch = CLEARING
        t = self.tile_size
        tiles = [(x, cy) for x in range(cx, cx + cw, 2)] + [(x, cy + ch - 1) for x in range(cx + 1, cx + cw, 2)]
        tiles += [(cx, cy + ch - 2), (cx + cw - 1, cy + 1)]
        return [((x + 0.5) * t, (y + 0.5) * t) for x, y in tiles]

    def door_outside(self, door_id: str) -> list[tuple[int, int]]:
        """The 2 path tiles right outside a doorway (where a room exit warp puts a Survivor)."""
        return list(self._outside.get(door_id, []))

    def potion_tiles(self) -> list[tuple[int, int]]:
        """Free floor tiles for potions: paths and rooms, not on/next to a doorway or hole, not on a
        hiding spot, not in the clearing."""
        return [t for t in self._free_tiles() if self.room_ids[0][t[1]][t[0]] is not None]

    def room_floor_tiles(self, room_id: str) -> list[tuple[int, int]]:
        """Free tiles inside a room (potion teleport destinations)."""
        return [t for t in self._free_tiles() if self.room_ids[0][t[1]][t[0]] == room_id]

    @functools.cached_property
    def _free_tile_list(self) -> list[tuple[int, int]]:
        cx, cy, cw, ch = CLEARING
        bad = {(x, y) for (_, x, y) in self.spot_tiles}
        bad |= {(x + dx, y + dy) for d in self.doors.values() for x, y in d.tiles for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        bad |= {(h.tx + dx, h.ty + dy) for h in self.holes.values() for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        bad |= {(x, y) for x in range(cx - 1, cx + cw + 1) for y in range(cy - 1, cy + ch + 1)}
        return [(x, y) for y in range(H) for x in range(W) if self.tiles[0][y][x] == FLOOR and (x, y) not in bad]

    def _free_tiles(self) -> list[tuple[int, int]]:
        return self._free_tile_list

    def sounding_props(self) -> dict:
        """Maze decoration that makes a bump sound (bones, glass, chains, barrels, rubble)."""
        return self._sounding


def _decorate(maze: MazeMap, seed: int) -> list[Prop]:
    """Scattered decoration (never on a spot, doorway, hole, spawn tile or where you stand to hide)."""
    rng = random.Random(seed * 7 + 1)
    t = maze.tile_size
    bad = {(x, y) for (_, x, y) in maze.spot_tiles}
    for spot in maze.spots:
        bad |= {(int(px // t), int(py // t)) for px, py in maze.approach_points(spot)}
    bad |= {(x + dx, y + dy) for d in maze.doors.values() for x, y in d.tiles for dx in (-2, -1, 0, 1, 2)
            for dy in (-2, -1, 0, 1, 2)}
    bad |= {(h.tx + dx, h.ty + dy) for h in maze.holes.values() for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    cx, cy, cw, ch = CLEARING                       # the whole clearing stays empty (spawns, campfire)
    bad |= {(x, y) for x in range(cx, cx + cw) for y in range(cy, cy + ch)}
    cands = [(x, y) for y in range(H) for x in range(W) if maze.tiles[0][y][x] == FLOOR and (x, y) not in bad]
    rng.shuffle(cands)
    out: list[Prop] = []
    used: set[tuple[int, int]] = set()
    for x, y in cands:
        if len(out) >= DECOR_COUNT:
            break
        if (x, y) in used:
            continue
        kind = rng.choice(DECOR_KINDS)
        room = maze.room_ids[0][y][x] or PATHS
        out.append(Prop(kind, room, 0, x, y))
        used |= {(x + dx, y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
    return out
