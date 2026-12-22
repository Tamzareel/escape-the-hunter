"""Procedural top-down art for the client (pygame only, nothing to download).

Every sprite is drawn once with pygame.draw calls and cached as a Surface; the
renderer bakes the static house (floors, walls, furniture, props) into one
picture per floor at startup, so drawing a frame stays cheap.

Orientation convention ("canonical" sprites): furniture is drawn with its
**back at the top** (against the wall) and its front facing down, ``along`` px
wide (along the wall) and ``depth`` px deep. The renderer rotates it to the
wall it stands against. Characters are drawn facing right (+x).

Swap in real art later: if ``client/assets/<name>.png`` exists it is used
instead of the procedural sprite, scaled to the same size (and rotated the same
way). Names:
  floors   floor_wood, floor_tile, floor_carpet, floor_concrete   (one 48x48 tile)
  walls    wall_top                                               (one 48x48 tile)
  furniture / props: the spot or prop kind, e.g. bed, wardrobe, curtain, sofa,
           bathtub, shower_curtain, fridge_side, desk, bookshelf, boxes, car,
           counter, stove, sink, toilet, rug, lamp, plant           (canonical, back at top)
  doors    door_closed, door_open, door_locked                    (96x48, doorway along x)
  stairs   stairs_up, stairs_down                                 (canonical, landing at top)
  players  player_me, player_survivor, player_hunter, optionally _1.._4 walk frames
           (facing right); the Hunter is 72x72 and also has _5.._7 (axe swing)
  portal   portal (the swirl; particles are added live)
  haunted  portrait, broken_mirror, wall_blood (one 48x48 wall tile, picture on the
           wall's lower part), cobweb (spun in the top-left corner), bloody_bathtub,
           blood_pool, blood_smear, handprints, shattered_glass, cracked_floor,
           skull, skeleton_sitting, skeleton_lying, broken_chair, broken_table,
           candles, chains, old_coffin, creepy_doll           (canonical, back at top)
  outside  grass_dead (48x48), dead_tree, gravestone_0.._3 (40x60), blood_splat, screen_blood

Pure visuals: no rules and no networking here.
"""
from __future__ import annotations

import math
import random
from pathlib import Path

import pygame

from common.resources import resource_path

ASSET_DIR = resource_path("client", "assets")   # PNG overrides (bundled in the .exe build too)

Color = tuple[int, int, int]

# --- floors per room type ---------------------------------------------------------------------
FLOOR_STYLE: dict[str, tuple[str, Color]] = {
    "living_room": ("wood", (112, 78, 52)), "dining_room": ("wood", (120, 86, 56)),
    "master_bedroom": ("wood", (104, 72, 50)), "kids_bedroom": ("wood", (128, 96, 64)),
    "guest_bedroom": ("wood", (110, 82, 60)), "study": ("wood", (92, 62, 44)),
    "attic_access": ("wood", (78, 66, 54)),          # rough old boards
    "bathroom": ("tile", (150, 168, 172)), "upstairs_bathroom": ("tile", (160, 166, 150)),
    "kitchen": ("tile", (170, 160, 140)),
    "entrance_hall": ("carpet", (96, 44, 44)), "hallway": ("carpet", (64, 52, 84)),
    "garage": ("concrete", (112, 112, 110)), "storage_room": ("concrete", (104, 100, 94)),
    # second floor (v10)
    "library": ("wood", (88, 60, 42)), "nursery": ("wood", (122, 100, 74)), "dusty_bedroom": ("wood", (96, 84, 70)),
    "old_chapel": ("wood", (70, 58, 50)), "top_bathroom": ("tile", (140, 150, 140)),
    "upper_hallway": ("carpet", (60, 70, 62)), "storeroom": ("concrete", (98, 94, 90)),
}

# Wallpaper (the visible face of a wall above a room) per room
WALLPAPER: dict[str, Color] = {
    "living_room": (96, 84, 70), "dining_room": (104, 80, 66), "kitchen": (150, 146, 128),
    "entrance_hall": (92, 78, 66), "bathroom": (130, 150, 150), "storage_room": (90, 90, 86),
    "garage": (96, 96, 94), "hallway": (84, 76, 92), "master_bedroom": (90, 74, 92),
    "kids_bedroom": (120, 110, 80), "guest_bedroom": (96, 90, 104), "upstairs_bathroom": (136, 146, 130),
    "study": (78, 70, 62), "attic_access": (84, 76, 66),
    "library": (70, 62, 54), "top_bathroom": (126, 136, 128), "nursery": (124, 112, 104),
    "upper_hallway": (72, 80, 74), "old_chapel": (74, 70, 78), "dusty_bedroom": (92, 86, 80),
    "storeroom": (86, 84, 80),
}
WALL_TOP: Color = (26, 24, 28)
BASEBOARD: Color = (70, 50, 36)

# Spot kind -> how it is drawn (several kinds share a look)
SPOT_LOOK: dict[str, str] = {
    "bed": "bed", "wardrobe": "wardrobe", "coat_closet": "wardrobe", "linen_closet": "wardrobe",
    "pantry": "wardrobe", "cupboard": "cupboard", "cabinet": "cupboard", "shoe_cabinet": "cupboard",
    "sideboard": "cupboard", "tv_cabinet": "tv_cabinet", "curtain": "curtain",
    "shower_curtain": "shower", "sofa": "sofa", "armchair": "sofa", "bathtub": "bathtub",
    "fridge_side": "fridge", "desk": "desk", "bookshelf": "bookshelf", "shelves": "shelves",
    "boxes": "boxes", "crate": "crate", "chest": "chest", "trunk": "chest", "toy_chest": "toy_chest",
    "table": "table", "car": "car", "workbench": "workbench",
    # v6 kinds
    "under_bed": "bed", "bench_chest": "chest", "china_cabinet": "wardrobe", "tool_cabinet": "wardrobe",
    "linen_cupboard": "cupboard", "under_sink": "kitchen_sink", "freezer": "fridge", "old_fridge": "fridge",
    "filing_cabinet": "dresser", "dresser": "dresser", "grandfather_clock": "clock", "piano": "piano",
    "washing_machine": "washing_machine", "laundry_basket": "laundry_basket", "broken_closet": "broken_closet",
    "coffin": "coffin", "old_mattress": "mattress",
    # v10 kinds (second floor)
    "crib": "bed", "rocking_chair": "sofa", "pew": "sofa", "altar": "table", "confessional": "wardrobe",
    "organ": "piano",
}
PROP_KINDS = ("counter", "stove", "sink", "toilet", "rug", "lamp", "plant")

# Wood / fabric palettes so neighbouring furniture differs a little
WOODS: list[Color] = [(98, 66, 42), (120, 82, 50), (84, 58, 40), (110, 74, 46)]
FABRICS: list[Color] = [(88, 98, 128), (120, 60, 64), (86, 110, 84), (124, 104, 70), (100, 84, 120)]

LOOKS = ("me", "survivor", "hunter")   # character looks
WALK_FRAMES = 4                         # frames 1..4 walk, 0 = standing
ANGLE_STEPS = 32                        # rotations cached per frame
HUNTER_SIZE = 72                        # the monster is bigger than the survivors (46 px)
SWING_FRAMES = (5, 6, 7)                # Hunter only: the axe swing when catching someone
BLOOD: Color = (118, 10, 16)
BLOOD_DARK: Color = (66, 4, 8)
BONE: Color = (214, 206, 182)
BONE_DARK: Color = (150, 140, 116)
FACE = 16                               # height of a wall's front face in a wall tile (renderer.FACE_HEIGHT)
PORTRAIT_FACE = (24, 20)                # where the painted face is in a 48x48 portrait tile...
PORTRAIT_EYES = ((21, 19), (27, 19))    # ...and its eye sockets: the renderer draws eyes there that follow you


# ============================================================================== small helpers
def shade(c: Color, f: float) -> Color:
    """Colour multiplied by ``f`` (darker < 1 < lighter), clamped."""
    return tuple(max(0, min(255, int(v * f))) for v in c)  # type: ignore[return-value]


def mix(a: Color, b: Color, t: float) -> Color:
    """Linear blend from a (t=0) to b (t=1)."""
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))  # type: ignore[return-value]


def _surf(w: int, h: int) -> pygame.Surface:
    return pygame.Surface((max(1, w), max(1, h)), pygame.SRCALPHA)


def _vgrad(surf: pygame.Surface, rect: pygame.Rect, top: Color, bottom: Color) -> None:
    """Vertical gradient inside ``rect``."""
    for i in range(rect.height):
        pygame.draw.line(surf, mix(top, bottom, i / max(1, rect.height - 1)),
                         (rect.x, rect.y + i), (rect.right - 1, rect.y + i))


def _box(surf: pygame.Surface, rect: pygame.Rect, color: Color, radius: int = 4, edge: float = 0.6) -> None:
    """Filled rounded box with a darker outline and a light top rim (reads as a solid object)."""
    pygame.draw.rect(surf, color, rect, border_radius=radius)
    pygame.draw.line(surf, shade(color, 1.25), (rect.x + radius, rect.y + 1), (rect.right - radius, rect.y + 1), 1)
    pygame.draw.rect(surf, shade(color, edge), rect, 2, border_radius=radius)


def _noise(surf: pygame.Surface, rng: random.Random, color: Color, amount: int, spread: float) -> None:
    """Sprinkle lighter/darker pixels (texture)."""
    w, h = surf.get_size()
    for _ in range(amount):
        f = 1 + rng.uniform(-spread, spread)
        surf.set_at((rng.randrange(w), rng.randrange(h)), shade(color, f))


# --- haunted-house helpers (blood, bones) --------------------------------------------------------
def _splat(surf: pygame.Surface, rng: random.Random, cx: int, cy: int, r: int, color: tuple, drops: int = 8) -> None:
    """An irregular blood blob: overlapping circles plus small drops thrown around it."""
    pygame.draw.circle(surf, color, (cx, cy), r)
    for _ in range(7):
        ang, dist = rng.uniform(0, 2 * math.pi), rng.uniform(0.3, 0.8) * r
        pygame.draw.circle(surf, color, (int(cx + math.cos(ang) * dist), int(cy + math.sin(ang) * dist)),
                           max(1, int(r * rng.uniform(0.4, 0.7))))
    for _ in range(drops):
        ang, dist = rng.uniform(0, 2 * math.pi), r * rng.uniform(1.1, 2.0)
        pygame.draw.circle(surf, color, (int(cx + math.cos(ang) * dist), int(cy + math.sin(ang) * dist)),
                           rng.randint(1, 3))


def _hand(surf: pygame.Surface, cx: float, cy: float, ang: float, scale: float, color: tuple) -> None:
    """A handprint: palm plus four fingers pointing along ``ang`` and a thumb."""
    pygame.draw.circle(surf, color, (int(cx), int(cy)), max(2, int(5 * scale)))
    for off, length in ((-0.5, 7), (-0.17, 8.5), (0.17, 8), (0.5, 6.5), (1.3, 5.5)):
        a = ang + off
        tip = (cx + math.cos(a) * length * scale * 1.4, cy + math.sin(a) * length * scale * 1.4)
        pygame.draw.line(surf, color, (cx, cy), tip, max(1, int(3 * scale)))
        pygame.draw.circle(surf, color, (int(tip[0]), int(tip[1])), max(1, int(1.6 * scale)))


def _bone(surf: pygame.Surface, p0: tuple[float, float], p1: tuple[float, float], w: int) -> None:
    """A bone: a shaft with knobbly ends."""
    pygame.draw.line(surf, BONE, p0, p1, w)
    for x, y in (p0, p1):
        pygame.draw.circle(surf, BONE, (int(x), int(y)), w)
        pygame.draw.circle(surf, BONE_DARK, (int(x), int(y)), w, 1)


def _skull(surf: pygame.Surface, cx: int, cy: int, r: int) -> None:
    """A skull from above, face toward the bottom (+y)."""
    pygame.draw.ellipse(surf, BONE, (cx - r, cy - r, 2 * r, 2 * r + 2))
    pygame.draw.ellipse(surf, BONE_DARK, (cx - r, cy - r, 2 * r, 2 * r + 2), 1)
    for side in (-1, 1):                                                      # eye sockets
        pygame.draw.circle(surf, (20, 14, 12), (cx + side * r // 3 + side, cy + r // 3), max(1, r // 3))
    pygame.draw.line(surf, (40, 30, 26), (cx - r // 3, cy + r), (cx + r // 3, cy + r), 2)  # teeth


def skull_icon(r: int) -> pygame.Surface:
    """A small skull facing the viewer (toasts and kill feed; fonts have no emoji)."""
    s = pygame.Surface((2 * r + 4, 2 * r + 6), pygame.SRCALPHA)
    _skull(s, r + 2, r + 2, r)
    return s


def _soft_circle(r: int, color: Color, max_alpha: int) -> pygame.Surface:
    """A round puff whose alpha fades from ``max_alpha`` in the middle to 0 at the edge."""
    s = pygame.Surface((r * 2, r * 2), pygame.SRCALPHA)
    s.fill((*color, 0))
    for i in range(r, 0, -2):
        a = int(max_alpha * (1 - i / r) ** 1.4)
        pygame.draw.circle(s, (*color, a), (r, r), i)
    return s

def _axe(surf: pygame.Surface, hand: tuple[float, float], ang: float) -> None:
    """A bloody axe held at ``hand``, its head pointing along ``ang`` (blade on the left of that direction)."""
    hx, hy = hand
    dx, dy = math.cos(ang), math.sin(ang)
    px, py = -dy, dx
    end, butt = (hx + dx * 17, hy + dy * 17), (hx - dx * 6, hy - dy * 6)
    pygame.draw.line(surf, (40, 26, 16), butt, end, 5)                       # handle
    pygame.draw.line(surf, (104, 70, 40), butt, end, 3)
    a, b = (end[0] - dx * 9, end[1] - dy * 9), (end[0] + dx, end[1] + dy)
    blade = [a, b, (b[0] + px * 11 + dx * 4, b[1] + py * 11 + dy * 4), (a[0] + px * 12 - dx * 5, a[1] + py * 12 - dy * 5)]
    pygame.draw.polygon(surf, (140, 142, 150), blade)
    pygame.draw.line(surf, (225, 228, 235), blade[2], blade[3], 2)           # sharp edge
    for t in (0.2, 0.5, 0.8):                                                 # blood on the edge
        x = blade[3][0] + (blade[2][0] - blade[3][0]) * t - px * 2
        y = blade[3][1] + (blade[2][1] - blade[3][1]) * t - py * 2
        pygame.draw.circle(surf, (*BLOOD, 255), (int(x), int(y)), 3)
    pygame.draw.circle(surf, (*BLOOD_DARK, 255), (int(blade[3][0] + px), int(blade[3][1] + py)), 2)

# ============================================================================== Sprites
class Sprites:
    """Cache of every procedural (or PNG) sprite the renderer needs."""

    def __init__(self, tile: int = 48, asset_dir: Path | str = ASSET_DIR) -> None:
        self.tile = tile
        self.asset_dir = Path(asset_dir)
        self._cache: dict[tuple, pygame.Surface] = {}
        self._png_cache: dict[str, pygame.Surface | None] = {}
        self.png_used: set[str] = set()  # which names came from a PNG (shown in the F3 log)

    # --- PNG override -------------------------------------------------------------------------
    def png(self, name: str, size: tuple[int, int]) -> pygame.Surface | None:
        """``assets/<name>.png`` scaled to ``size``, or None if there is no such file."""
        if name not in self._png_cache:
            path = self.asset_dir / f"{name}.png"
            img = None
            if path.is_file():
                try:
                    img = pygame.image.load(str(path))
                    if pygame.display.get_surface() is not None:
                        img = img.convert_alpha()
                    self.png_used.add(name)
                except pygame.error:
                    img = None  # a broken file is ignored: we fall back to drawing it
            self._png_cache[name] = img
        img = self._png_cache[name]
        if img is None:
            return None
        return img if img.get_size() == size else pygame.transform.smoothscale(img, size)

    def _get(self, key: tuple, png_name: str, size: tuple[int, int], draw) -> pygame.Surface:
        """Cached sprite: the PNG if present, else ``draw()``."""
        if key not in self._cache:
            self._cache[key] = self.png(png_name, size) or draw()
        return self._cache[key]

    def rotated(self, img: pygame.Surface, key: tuple, angle: int) -> pygame.Surface:
        """``img`` rotated by ``angle`` degrees (counter-clockwise), cached under ``key``."""
        full = ("rot", angle) + key
        if full not in self._cache:
            self._cache[full] = pygame.transform.rotate(img, angle)
        return self._cache[full]

    # --- floors and walls ---------------------------------------------------------------------
    def floor_tile(self, room_id: str, variant: int) -> pygame.Surface:
        """One 48x48 floor tile for a room (4 variants so the floor doesn't repeat visibly)."""
        style, base = FLOOR_STYLE.get(room_id, ("wood", (100, 80, 60)))
        t = self.tile
        return self._get(("floor", room_id, variant % 4), f"floor_{style}", (t, t),
                         lambda: getattr(self, f"_floor_{style}")(base, variant % 4))

    def _floor_wood(self, base: Color, v: int) -> pygame.Surface:
        t = self.tile
        s = _surf(t, t)
        rng = random.Random(1000 + v * 7 + sum(base))
        plank = t // 4
        for i in range(4):  # four planks per tile, each its own shade, staggered joints
            c = shade(base, rng.uniform(0.88, 1.1))
            r = pygame.Rect(0, i * plank, t, plank)
            s.fill(c, r)
            for _ in range(3):  # grain
                y = r.y + rng.randrange(2, plank - 1)
                x0 = rng.randrange(0, t // 2)
                pygame.draw.line(s, shade(c, 0.86), (x0, y), (x0 + rng.randrange(10, 30), y))
            pygame.draw.line(s, shade(base, 0.6), (0, r.bottom - 1), (t, r.bottom - 1))
            joint = (rng.randrange(8, t - 8) + i * 17) % t
            pygame.draw.line(s, shade(base, 0.62), (joint, r.y), (joint, r.bottom - 1))
        _noise(s, rng, base, 40, 0.12)
        return s

    def _floor_tile(self, base: Color, v: int) -> pygame.Surface:
        t = self.tile
        s = _surf(t, t)
        rng = random.Random(2000 + v * 11 + sum(base))
        half = t // 2
        s.fill(shade(base, 0.72))  # grout
        for gy in range(2):
            for gx in range(2):
                c = shade(base, rng.uniform(0.93, 1.06))
                r = pygame.Rect(gx * half + 1, gy * half + 1, half - 2, half - 2)
                pygame.draw.rect(s, c, r, border_radius=2)
                pygame.draw.line(s, shade(c, 1.15), (r.x + 2, r.y + 2), (r.x + 7, r.y + 2))  # glaze
        _noise(s, rng, base, 25, 0.08)
        return s

    def _floor_carpet(self, base: Color, v: int) -> pygame.Surface:
        t = self.tile
        s = _surf(t, t)
        rng = random.Random(3000 + v * 13 + sum(base))
        s.fill(base)
        _noise(s, rng, base, 420, 0.18)
        for x in range(0, t, 12):  # faint woven pattern
            pygame.draw.line(s, shade(base, 0.93), (x, 0), (x, t))
        return s

    def _floor_concrete(self, base: Color, v: int) -> pygame.Surface:
        t = self.tile
        s = _surf(t, t)
        rng = random.Random(4000 + v * 17 + sum(base))
        s.fill(base)
        stains = _surf(t, t)  # blotches on their own layer, blended in (no see-through holes)
        for _ in range(4):
            pygame.draw.circle(stains, (*shade(base, rng.uniform(0.88, 1.06)), 70),
                               (rng.randrange(t), rng.randrange(t)), rng.randrange(4, 12))
        s.blit(stains, (0, 0))
        _noise(s, rng, base, 300, 0.15)
        if v == 3:  # the odd crack
            x, y = rng.randrange(8, 20), rng.randrange(8, 40)
            for _ in range(5):
                nx, ny = x + rng.randrange(3, 8), y + rng.randrange(-5, 6)
                pygame.draw.line(s, shade(base, 0.55), (x, y), (nx, ny))
                x, y = nx, ny
        pygame.draw.rect(s, shade(base, 0.8), s.get_rect(), 1)  # slab seams
        return s

    def wall_top(self, variant: int) -> pygame.Surface:
        """The dark top of a wall tile."""
        t = self.tile

        def draw() -> pygame.Surface:
            s = _surf(t, t)
            s.fill(WALL_TOP)
            _noise(s, random.Random(500 + variant), WALL_TOP, 60, 0.35)
            return s
        return self._get(("wall_top", variant % 3), "wall_top", (t, t), draw)

    def edge_shadow(self, length: int, size: int = 12) -> pygame.Surface:
        """Soft shadow strip (dark at the top, fading down): floor next to a wall."""
        def draw() -> pygame.Surface:
            s = _surf(length, size)
            for i in range(size):
                pygame.draw.line(s, (0, 0, 0, int(110 * (1 - i / size) ** 2)), (0, i), (length, i))
            return s
        return self._get(("edge_shadow", length, size), "", (length, size), draw)

    def soft_shadow(self, w: int, h: int) -> pygame.Surface:
        """Blurred shadow blob under furniture (drawn offset down-right)."""
        def draw() -> pygame.Surface:
            pad = 10
            s = _surf(w + pad * 2, h + pad * 2)
            pygame.draw.rect(s, (0, 0, 0, 120), (pad, pad, w, h), border_radius=8)
            return pygame.transform.gaussian_blur(s, 5)
        return self._get(("soft_shadow", w, h), "", (w + 20, h + 20), draw)

    # --- furniture & props (canonical: back at the top) -----------------------------------------
    def furniture(self, kind: str, along: int, depth: int, seed: int = 0) -> pygame.Surface:
        """A hiding spot (``kind`` from house_map) or a decorative prop, ``along`` x ``depth`` px."""
        look = SPOT_LOOK.get(kind, kind)
        drawer = getattr(self, f"_draw_{look}", None) or self._draw_crate
        return self._get(("furn", kind, along, depth, seed % 4), kind, (along, depth),
                         lambda: drawer(along, depth, random.Random(seed * 31 + len(kind)), kind))

    def _draw_bed(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = rng.choice(WOODS)
        _box(s, pygame.Rect(0, 0, a, d), wood, 6)                       # frame + headboard
        pygame.draw.rect(s, shade(wood, 0.7), (0, 0, a, 8), border_radius=4)
        mattress = pygame.Rect(4, 8, a - 8, d - 12)
        pygame.draw.rect(s, (214, 208, 196), mattress, border_radius=5)
        n = 2 if a >= 80 else 1
        pw = (mattress.width - 6 * (n + 1)) // n
        for i in range(n):                                               # pillows at the head
            p = pygame.Rect(mattress.x + 6 + i * (pw + 6), mattress.y + 4, pw, min(22, d // 5))
            pygame.draw.rect(s, (236, 232, 224), p, border_radius=7)
            pygame.draw.rect(s, (180, 174, 164), p, 1, border_radius=7)
        blanket_top = mattress.y + min(22, d // 5) + 10
        blanket = pygame.Rect(mattress.x, blanket_top, mattress.width, mattress.bottom - blanket_top)
        fabric = rng.choice(FABRICS)
        pygame.draw.rect(s, fabric, blanket, border_radius=5)
        pygame.draw.rect(s, shade(fabric, 1.25), (blanket.x, blanket.y, blanket.width, 6),
                         border_radius=3)                                 # folded-over edge
        for i in range(1, 4):                                            # quilt stitching
            y = blanket.y + blanket.height * i // 4
            pygame.draw.line(s, shade(fabric, 0.8), (blanket.x + 3, y), (blanket.right - 4, y))
        pygame.draw.line(s, shade(fabric, 0.75), (blanket.centerx, blanket.y + 8),
                         (blanket.centerx + 6, blanket.bottom - 6), 2)    # crease
        return s

    def _draw_wardrobe(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = {"coat_closet": (92, 70, 54), "linen_closet": (150, 140, 124),
                "pantry": (120, 96, 66)}.get(kind, rng.choice(WOODS))
        _box(s, pygame.Rect(0, 0, a, d), shade(wood, 0.85), 3)
        top = pygame.Rect(3, 3, a - 6, d - 15)
        _vgrad(s, top, shade(wood, 1.05), shade(wood, 0.9))              # the top of the cabinet
        front = pygame.Rect(2, d - 13, a - 4, 11)                        # its front face with doors
        pygame.draw.rect(s, shade(wood, 1.15), front)
        doors = max(2, a // 40)
        for i in range(1, doors):
            x = front.x + front.width * i // doors
            pygame.draw.line(s, shade(wood, 0.55), (x, front.y), (x, front.bottom))
        for i in range(doors):
            x = front.x + front.width * (2 * i + 1) // (2 * doors) + (4 if i % 2 == 0 else -4)
            pygame.draw.circle(s, (210, 190, 120), (x, front.centery), 2)  # handles
        pygame.draw.rect(s, shade(wood, 0.5), (0, 0, a, d), 2, border_radius=3)
        return s

    def _draw_cupboard(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        base = {"cabinet": (196, 196, 190), "shoe_cabinet": (100, 80, 64),
                "sideboard": (88, 60, 40)}.get(kind, rng.choice(WOODS))
        _box(s, pygame.Rect(0, 0, a, d), base, 3)
        pygame.draw.rect(s, shade(base, 1.1), (3, 3, a - 6, d - 14), border_radius=2)  # top
        front = pygame.Rect(2, d - 11, a - 4, 9)
        pygame.draw.rect(s, shade(base, 0.8), front)
        n = max(1, a // 24)
        for i in range(n):
            x0 = front.x + front.width * i // n
            pygame.draw.rect(s, shade(base, 0.6), (x0, front.y, front.width // n, front.height), 1)
            pygame.draw.line(s, (200, 190, 150), (x0 + front.width // (2 * n) - 4, front.centery),
                             (x0 + front.width // (2 * n) + 4, front.centery), 2)  # drawer pulls
        if kind == "sideboard":  # a vase and plates on top
            pygame.draw.circle(s, (70, 100, 120), (a // 4, d // 3), 5)
            pygame.draw.circle(s, (220, 216, 206), (a * 2 // 3, d // 3), 7)
        return s

    def _draw_dresser(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        metal = kind == "filing_cabinet"
        base = (120, 126, 134) if metal else rng.choice(WOODS)
        s = _surf(a, d)
        _box(s, pygame.Rect(0, 0, a, d), base, 3)
        rows = 3
        for i in range(rows):                                            # stacked drawers seen from the front edge
            y = 4 + i * (d - 8) // rows
            pygame.draw.rect(s, shade(base, 0.75), (4, y, a - 8, (d - 8) // rows - 2), 1)
            pygame.draw.line(s, (200, 190, 150), (a // 2 - 5, y + (d - 8) // (2 * rows)),
                             (a // 2 + 5, y + (d - 8) // (2 * rows)), 2)
        if not metal:                                                    # a small mirror on top
            pygame.draw.ellipse(s, (150, 170, 186), (a // 2 - 8, 2, 16, 6))
        return s

    def _draw_clock(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = (70, 44, 28)
        _box(s, pygame.Rect(a // 6, 2, a * 2 // 3, d - 4), wood, 4)       # tall case from above
        c = (a // 2, d // 2)
        pygame.draw.circle(s, (220, 210, 180), c, min(a, d) // 4)         # the face, hands stuck at midnight
        pygame.draw.circle(s, (40, 30, 20), c, min(a, d) // 4, 1)
        pygame.draw.line(s, (30, 20, 16), c, (c[0], c[1] - min(a, d) // 5), 2)
        pygame.draw.line(s, (30, 20, 16), c, (c[0] + 1, c[1] - min(a, d) // 7), 2)
        return s

    def _draw_piano(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        _box(s, pygame.Rect(0, 0, a, d - 10), (24, 20, 22), 3)           # black upright body
        keys = pygame.Rect(2, d - 12, a - 4, 10)
        pygame.draw.rect(s, (226, 222, 210), keys)
        for x in range(keys.x + 4, keys.right, 6):                          # white keys and black keys
            pygame.draw.line(s, (150, 146, 140), (x, keys.y), (x, keys.bottom))
            if (x // 6) % 7 not in (2, 6):
                pygame.draw.rect(s, (20, 18, 20), (x - 1, keys.y, 3, 6))
        pygame.draw.rect(s, (90, 70, 60), (a // 3, 3, a // 3, 4))          # sheet music
        return s

    def _draw_washing_machine(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        body = pygame.Rect(2, 2, a - 4, d - 4)
        _vgrad(s, body, (226, 228, 230), (186, 190, 196))
        pygame.draw.rect(s, (130, 136, 144), body, 2, border_radius=4)
        c = body.center
        pygame.draw.circle(s, (70, 80, 96), c, min(a, d) // 3)              # the porthole
        pygame.draw.circle(s, (120, 150, 180), c, min(a, d) // 3 - 3)
        pygame.draw.circle(s, (160, 160, 170), c, min(a, d) // 3, 2)
        pygame.draw.rect(s, (90, 96, 104), (body.x + 4, body.y + 3, 10, 4))   # dial
        return s

    def _draw_laundry_basket(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        rim = pygame.Rect(4, 4, a - 8, d - 8)
        pygame.draw.ellipse(s, (168, 140, 96), rim)                         # wicker
        for i in range(0, rim.width, 5):
            pygame.draw.line(s, (130, 104, 70), (rim.x + i, rim.y + 3), (rim.x + i, rim.bottom - 3))
        pygame.draw.ellipse(s, (110, 86, 58), rim, 2)
        for color in ((120, 60, 64), (88, 98, 128), (200, 196, 186)):       # clothes spilling out
            pygame.draw.circle(s, color, (rim.x + rng.randrange(6, rim.width - 6),
                                          rim.y + rng.randrange(6, rim.height - 6)), 6)
        return s

    def _draw_broken_closet(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = self._draw_wardrobe(a, d, rng, "broken_closet")
        front_y = d - 13
        pygame.draw.polygon(s, (36, 26, 20), [(a // 2, front_y), (a // 2 + 10, front_y + 3),
                                              (a // 2 + 4, d - 2), (a // 2 - 6, d - 4)])  # a door hanging off
        for _ in range(3):                                                  # cracks and splinters
            x, y = rng.randrange(6, a - 6), rng.randrange(4, d - 16)
            pygame.draw.line(s, (30, 22, 18), (x, y), (x + rng.randrange(-10, 10), y + rng.randrange(4, 12)), 2)
        return s

    def _draw_coffin(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        w, h = max(a, d), min(a, d)            # drawn lying along x (head on the left), turned if needed
        s = _surf(w, h)
        pts = [(2, h // 2 - h // 5), (w // 4, 2), (w - 3, h // 4), (w - 3, h - h // 4), (w // 4, h - 3),
               (2, h // 2 + h // 5)]
        pygame.draw.polygon(s, (58, 34, 26), pts)
        pygame.draw.polygon(s, (28, 16, 12), pts, 2)
        cx, cy, arm = w * 2 // 5, h // 2, h // 3
        pygame.draw.line(s, (150, 130, 96), (cx - arm, cy), (cx + arm, cy), 3)   # a tarnished cross
        pygame.draw.line(s, (150, 130, 96), (cx - arm // 3, cy - arm // 2), (cx - arm // 3, cy + arm // 2), 3)
        return s if a >= d else pygame.transform.rotate(s, 90)

    def _draw_mattress(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        body = pygame.Rect(2, 3, a - 4, d - 6)
        pygame.draw.rect(s, (176, 168, 146), body, border_radius=6)
        for x in range(body.x + 8, body.right - 4, 12):                    # tufted buttons
            for y in range(body.y + 7, body.bottom - 4, 12):
                pygame.draw.circle(s, (140, 130, 110), (x, y), 2)
        pygame.draw.ellipse(s, (110, 92, 60), (body.x + a // 4, body.y + 4, a // 3, d // 3))  # an old stain
        pygame.draw.rect(s, (120, 112, 96), body, 2, border_radius=6)
        return s

    def _draw_tv_cabinet(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = self._draw_cupboard(a, d, rng, "sideboard")
        tv = pygame.Rect(a // 6, 4, a * 2 // 3, 7)
        pygame.draw.rect(s, (18, 18, 22), tv, border_radius=2)
        pygame.draw.line(s, (70, 80, 100), (tv.x + 3, tv.bottom - 2), (tv.right - 3, tv.bottom - 2))
        return s

    def _draw_curtain(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        glass = pygame.Rect(2, 0, a - 4, 8)                              # the window in the wall
        _vgrad(s, glass, (150, 175, 200), (90, 110, 140))
        pygame.draw.rect(s, (60, 54, 48), glass, 2)
        pygame.draw.line(s, (60, 54, 48), (glass.centerx, 0), (glass.centerx, glass.bottom))
        fabric = rng.choice([(130, 38, 44), (96, 30, 36), (80, 70, 110)])
        pygame.draw.line(s, (150, 140, 120), (0, 10), (a, 10), 2)        # curtain rod
        for x in range(1, a - 1, 6):                                     # folds
            c = shade(fabric, 1.18 if (x // 6) % 2 else 0.78)
            pygame.draw.rect(s, c, (x, 11, 6, d - 14))
        for x in range(1, a - 1, 6):                                     # gathered, wavy hem
            pygame.draw.circle(s, shade(fabric, 0.85), (x + 3, d - 4), 3)
        pygame.draw.rect(s, shade(fabric, 0.55), (0, 11, a, d - 12), 1)
        return s

    def _draw_shower(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        tray = pygame.Rect(0, 0, a, d)
        pygame.draw.rect(s, (200, 206, 210), tray, border_radius=4)
        pygame.draw.rect(s, (150, 158, 166), tray.inflate(-8, -8), border_radius=3)
        pygame.draw.circle(s, (90, 96, 104), tray.center, 4)               # drain
        pygame.draw.circle(s, (170, 176, 184), (a // 2, 6), 4)            # shower head
        cx = a - 9                                                       # curtain along one side
        pygame.draw.line(s, (180, 180, 190), (cx, 0), (cx, d), 2)
        for y in range(2, d - 2, 6):
            c = (120, 160, 170) if (y // 6) % 2 else (86, 124, 136)
            pygame.draw.rect(s, c, (cx - 3, y, 8, 6))
        return s

    def _draw_sofa(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        fabric = rng.choice(FABRICS)
        _box(s, pygame.Rect(0, 0, a, d), shade(fabric, 0.85), 8)
        pygame.draw.rect(s, shade(fabric, 0.7), (0, 0, a, max(10, d // 3)), border_radius=8)  # backrest
        arm = 9
        pygame.draw.rect(s, shade(fabric, 0.75), (0, 0, arm, d), border_radius=6)
        pygame.draw.rect(s, shade(fabric, 0.75), (a - arm, 0, arm, d), border_radius=6)
        seat = pygame.Rect(arm, max(10, d // 3), a - 2 * arm, d - max(10, d // 3) - 3)
        n = max(1, seat.width // 40)
        for i in range(n):                                               # cushions
            c = pygame.Rect(seat.x + seat.width * i // n + 1, seat.y, seat.width // n - 2, seat.height)
            pygame.draw.rect(s, fabric, c, border_radius=6)
            pygame.draw.rect(s, shade(fabric, 1.2), c.inflate(-8, -8), 1, border_radius=5)
        if kind == "sofa" and a >= 120:                                  # a throw pillow
            pygame.draw.rect(s, (200, 170, 90), (seat.x + 4, seat.y + 2, 14, 12), border_radius=4)
        return s

    def _draw_bathtub(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        return self._tub(a, d, (110, 150, 176), (60, 100, 130), (170, 205, 225))

    def _tub(self, a: int, d: int, top: Color, bottom: Color, ripple: Color) -> pygame.Surface:
        """A bathtub filled with a ``top`` -> ``bottom`` gradient liquid."""
        s = _surf(a, d)
        outer = pygame.Rect(0, 0, a, d)
        pygame.draw.rect(s, (226, 228, 230), outer, border_radius=14)
        pygame.draw.rect(s, (170, 174, 180), outer, 2, border_radius=14)
        water = outer.inflate(-14, -14)
        w = _surf(water.width, water.height)                             # gradient water...
        _vgrad(w, w.get_rect(), top, bottom)
        mask = _surf(water.width, water.height)                          # ...clipped to a rounded basin
        pygame.draw.rect(mask, (255, 255, 255, 255), mask.get_rect(), border_radius=12)
        w.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
        s.blit(w, water.topleft)
        pygame.draw.rect(s, (200, 204, 210), water, 2, border_radius=12)
        for i in range(3):                                               # ripples / highlights
            pygame.draw.arc(s, ripple, (water.x + 10 + i * 18, water.y + 8 + i * 4, 22, 8), 0.3, 2.8, 1)
        pygame.draw.rect(s, (160, 166, 176), (a // 2 - 6, 2, 12, 6), border_radius=2)  # tap
        pygame.draw.circle(s, (190, 196, 204), (a // 2 - 9, 5), 3)
        pygame.draw.circle(s, (190, 196, 204), (a // 2 + 9, 5), 3)
        return s

    def _draw_fridge(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        body = pygame.Rect(0, 0, a, d)
        _vgrad(s, body, (222, 226, 230), (180, 186, 192))
        pygame.draw.rect(s, (130, 136, 144), body, 2, border_radius=4)
        pygame.draw.line(s, (130, 136, 144), (2, d * 2 // 5), (a - 3, d * 2 // 5))  # freezer split
        pygame.draw.rect(s, (110, 116, 124), (a - 8, 6, 3, d * 2 // 5 - 10))         # handles
        pygame.draw.rect(s, (110, 116, 124), (a - 8, d * 2 // 5 + 6, 3, d * 3 // 5 - 14))
        pygame.draw.circle(s, (200, 60, 50), (8, d - 12), 3)                         # a magnet
        return s

    def _draw_desk(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = rng.choice(WOODS)
        top = pygame.Rect(0, 0, a, int(d * 0.58))
        _box(s, top, wood, 3)
        pygame.draw.rect(s, (230, 226, 214), (8, 6, 22, 16))                          # papers
        pygame.draw.rect(s, (200, 196, 186), (12, 9, 22, 16), 1)
        pygame.draw.rect(s, (40, 42, 48), (a // 2 - 14, 5, 28, 18), border_radius=2)  # laptop
        pygame.draw.rect(s, (70, 90, 120), (a // 2 - 11, 7, 22, 12))
        pygame.draw.circle(s, (230, 210, 140), (a - 12, 12), 6)                       # desk lamp
        chair = pygame.Rect(a // 2 - 14, top.bottom + 4, 28, d - top.bottom - 6)      # the chair
        pygame.draw.rect(s, (52, 52, 60), chair, border_radius=8)
        pygame.draw.rect(s, (36, 36, 42), (chair.x, chair.bottom - 7, chair.width, 7), border_radius=4)
        return s

    def _draw_bookshelf(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = (78, 52, 36)
        _box(s, pygame.Rect(0, 0, a, d), wood, 2)
        inner = pygame.Rect(3, 3, a - 6, d - 6)
        pygame.draw.rect(s, (40, 28, 22), inner)
        x = inner.x
        colors = [(140, 40, 40), (40, 70, 120), (60, 110, 60), (170, 140, 60), (110, 70, 110), (200, 190, 170)]
        while x < inner.right - 2:                                       # book spines
            w = rng.randrange(3, 7)
            h = rng.randrange(inner.height * 6 // 10, inner.height)
            pygame.draw.rect(s, rng.choice(colors), (x, inner.bottom - h, w, h))
            x += w + 1
        for y in range(inner.y + inner.height // 3, inner.bottom, max(8, inner.height // 3)):
            pygame.draw.line(s, wood, (inner.x, y), (inner.right, y), 1)   # shelf boards
        return s

    def _draw_shelves(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        metal = (120, 124, 128)
        pygame.draw.rect(s, (60, 62, 66), (0, 0, a, d), border_radius=2)
        pygame.draw.rect(s, metal, (0, 0, a, d), 2, border_radius=2)
        long_side = max(a, d)
        for i in range(0, long_side - 10, 14):                           # cans and small boxes
            c = rng.choice([(150, 120, 80), (90, 120, 140), (140, 60, 50), (180, 170, 120)])
            if a >= d:
                pygame.draw.rect(s, c, (4 + i, 4, 10, d - 8), border_radius=2)
            else:
                pygame.draw.rect(s, c, (4, 4 + i, a - 8, 10), border_radius=2)
        return s

    def _draw_boxes(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        cards = [(170, 132, 84), (150, 116, 72), (186, 150, 100)]
        boxes = [pygame.Rect(2, 2, a * 3 // 5, d * 3 // 5), pygame.Rect(a * 2 // 5, d // 3, a * 3 // 5 - 2, d * 2 // 3 - 2),
                 pygame.Rect(a // 6, d // 5, a // 2, d // 2)]
        for i, r in enumerate(boxes):                                    # stacked: the last is on top
            c = cards[i % 3]
            pygame.draw.rect(s, (0, 0, 0, 70), r.move(3, 3), border_radius=2)
            pygame.draw.rect(s, c, r, border_radius=2)
            pygame.draw.rect(s, shade(c, 0.6), r, 2, border_radius=2)
            pygame.draw.line(s, (200, 190, 150), (r.centerx, r.y + 2), (r.centerx, r.bottom - 3), 3)  # tape
            pygame.draw.line(s, shade(c, 0.75), (r.x + 3, r.centery), (r.right - 4, r.centery))
        return s

    def _draw_crate(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = (140, 104, 62)
        _box(s, pygame.Rect(0, 0, a, d), wood, 2)
        for i in range(1, 4):
            y = d * i // 4
            pygame.draw.line(s, shade(wood, 0.6), (2, y), (a - 3, y), 2)
        pygame.draw.line(s, shade(wood, 0.7), (2, 2), (a - 3, d - 3), 3)  # diagonal brace
        return s

    def _draw_chest(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = (96, 62, 36) if kind == "trunk" else (110, 76, 46)
        _box(s, pygame.Rect(0, 0, a, d), wood, 5)
        pygame.draw.rect(s, shade(wood, 1.2), (4, 4, a - 8, d - 8), border_radius=4)  # rounded lid
        for x in (a // 5, a * 4 // 5):                                   # metal bands
            pygame.draw.rect(s, (90, 90, 96), (x - 3, 0, 6, d))
        pygame.draw.rect(s, (200, 170, 80), (a // 2 - 4, d - 9, 8, 7), border_radius=2)  # lock
        return s

    def _draw_toy_chest(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        _box(s, pygame.Rect(0, 0, a, d), (70, 120, 170), 5)
        for i, c in enumerate([(220, 80, 70), (240, 200, 70), (90, 180, 100)]):
            pygame.draw.circle(s, c, (a // 4 + i * a // 4, d // 2), min(6, d // 3))   # painted dots
        return s

    def _draw_table(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = (112, 74, 44)
        top = pygame.Rect(14, 12, a - 28, d - 24)
        chair_c = (78, 52, 34)
        for i in range(max(1, top.width // 34)):                         # chairs on the long sides
            x = top.x + 6 + i * 34
            for y in (2, d - 12):
                pygame.draw.rect(s, chair_c, (x, y, 22, 10), border_radius=3)
        for y in (top.y + top.height // 2 - 11,):                        # and at the ends
            pygame.draw.rect(s, chair_c, (2, y, 10, 22), border_radius=3)
            pygame.draw.rect(s, chair_c, (a - 12, y, 10, 22), border_radius=3)
        _box(s, top, wood, 6)
        pygame.draw.rect(s, (220, 216, 204), top.inflate(-top.width // 3, -10), border_radius=4)  # runner
        for i in range(3):                                               # plates
            pygame.draw.circle(s, (236, 234, 228), (top.x + top.width * (i + 1) // 4, top.y + 8), 5)
        pygame.draw.circle(s, (240, 220, 150), top.center, 3)            # a candle
        return s

    def _draw_car(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        paint = (70, 84, 110)
        body = pygame.Rect(4, 2, a - 8, d - 4)
        for wx in (0, a - 7):                                            # tyres
            for wy in (d // 6, d * 4 // 6):
                pygame.draw.rect(s, (20, 20, 22), (wx, wy, 7, d // 6), border_radius=2)
        _box(s, body, paint, 18)
        hood = pygame.Rect(body.x + 6, body.y + 6, body.width - 12, body.height // 4)
        pygame.draw.rect(s, shade(paint, 1.12), hood, border_radius=12)
        wind = pygame.Rect(body.x + 8, hood.bottom + 2, body.width - 16, body.height // 7)
        pygame.draw.rect(s, (40, 56, 72), wind, border_radius=6)        # windscreen
        roof = pygame.Rect(body.x + 9, wind.bottom + 2, body.width - 18, body.height // 3)
        pygame.draw.rect(s, shade(paint, 0.92), roof, border_radius=6)
        rear = pygame.Rect(body.x + 9, roof.bottom + 2, body.width - 18, body.height // 10)
        pygame.draw.rect(s, (40, 56, 72), rear, border_radius=5)
        for x in (body.x + 6, body.right - 14):                          # headlights / tail lights
            pygame.draw.rect(s, (230, 226, 190), (x, body.y + 1, 8, 4), border_radius=2)
            pygame.draw.rect(s, (170, 40, 40), (x, body.bottom - 5, 8, 4), border_radius=2)
        return s

    def _draw_workbench(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        _box(s, pygame.Rect(0, 0, a, d), (124, 96, 62), 2)
        pygame.draw.rect(s, (80, 80, 86), (4, 4, 14, d - 8))             # vice
        pygame.draw.line(s, (60, 60, 66), (40, d // 2), (64, d // 2), 4)  # hammer handle
        pygame.draw.rect(s, (110, 110, 118), (60, d // 2 - 6, 8, 12))
        pygame.draw.polygon(s, (170, 174, 180), [(a - 60, 6), (a - 20, 6), (a - 20, d - 8)])  # saw
        for i in range(4):
            pygame.draw.circle(s, (180, 170, 90), (a // 2 + i * 6, d - 9), 2)  # screws
        return s

    # props ----------------------------------------------------------------------------------
    def _draw_counter(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        top = pygame.Rect(0, 0, a, d - 8)
        _vgrad(s, top, (186, 184, 178), (160, 158, 152))
        _noise(s, rng, (170, 168, 162), a * 2, 0.12)                     # stone grain
        pygame.draw.rect(s, (120, 116, 108), top, 1)
        pygame.draw.rect(s, (104, 82, 58), (0, d - 8, a, 8))             # cabinet fronts below
        for x in range(0, a, 24):
            pygame.draw.line(s, (70, 54, 40), (x, d - 8), (x, d))
        if kind == "counter":
            pygame.draw.rect(s, (90, 90, 96), (a // 3, 8, 16, 10), border_radius=3)  # a kettle
        return s

    def _draw_stove(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = self._draw_counter(a, d, rng, "stove")
        plate = pygame.Rect(4, 4, a - 8, d - 16)
        pygame.draw.rect(s, (30, 30, 34), plate, border_radius=3)
        for cx in (plate.x + plate.width // 4, plate.x + plate.width * 3 // 4):
            for cy in (plate.y + plate.height // 4 + 2, plate.y + plate.height * 3 // 4 - 1):
                pygame.draw.circle(s, (70, 70, 76), (cx, cy), min(9, plate.height // 4))
                pygame.draw.circle(s, (120, 50, 40), (cx, cy), min(9, plate.height // 4), 2)
        return s

    def _draw_sink(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = self._draw_counter(a, d, rng, "sink") if kind == "kitchen_sink" else _surf(a, d)
        if kind != "kitchen_sink":
            pygame.draw.rect(s, (220, 222, 226), (2, 0, a - 4, d - 6), border_radius=8)
        basin = pygame.Rect(8, 8, a - 16, d - 22)
        pygame.draw.ellipse(s, (170, 180, 188), basin)
        pygame.draw.ellipse(s, (130, 140, 150), basin, 2)
        pygame.draw.circle(s, (80, 86, 94), basin.center, 2)
        pygame.draw.rect(s, (160, 166, 176), (a // 2 - 2, 1, 4, 9))       # tap
        return s

    def _draw_kitchen_sink(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        return self._draw_sink(a, d, rng, "kitchen_sink")

    def _draw_toilet(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        tank = pygame.Rect(a // 2 - 14, 1, 28, 11)
        pygame.draw.rect(s, (226, 228, 230), tank, border_radius=3)
        pygame.draw.rect(s, (160, 164, 170), tank, 1, border_radius=3)
        bowl = pygame.Rect(a // 2 - 11, 10, 22, d - 16)
        pygame.draw.ellipse(s, (232, 234, 236), bowl)
        pygame.draw.ellipse(s, (160, 164, 170), bowl, 2)
        pygame.draw.ellipse(s, (170, 196, 210), bowl.inflate(-10, -12))  # water
        return s

    def _draw_rug(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        c = rng.choice([(110, 44, 40), (60, 70, 100), (90, 80, 50), (80, 50, 80)])
        body = pygame.Rect(4, 0, a - 8, d)
        pygame.draw.rect(s, (*c, 230), body, border_radius=3)
        pygame.draw.rect(s, (*shade(c, 1.4), 230), body.inflate(-10, -10), 2, border_radius=3)
        pygame.draw.rect(s, (*shade(c, 0.7), 230), body.inflate(-22, -22), 0, border_radius=3)
        cx, cy = body.center
        r = min(body.width, body.height) // 4
        pygame.draw.polygon(s, (*shade(c, 1.5), 230), [(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], 2)
        for y in range(2, d - 2, 4):                                     # fringe
            pygame.draw.line(s, (200, 190, 160, 200), (0, y), (4, y))
            pygame.draw.line(s, (200, 190, 160, 200), (a - 4, y), (a, y))
        return s

    def _draw_lamp(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        c = (a // 2, d // 2)
        pygame.draw.circle(s, (80, 58, 40), c, min(a, d) // 2 - 4)       # little side table
        pygame.draw.circle(s, (60, 42, 30), c, min(a, d) // 2 - 4, 2)
        pygame.draw.circle(s, (238, 214, 150), c, 10)                    # lampshade
        pygame.draw.circle(s, (190, 160, 100), c, 10, 2)
        pygame.draw.circle(s, (255, 244, 200), c, 3)
        return s

    def _draw_plant(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        c = (a // 2, d // 2)
        pygame.draw.circle(s, (150, 84, 56), c, 11)                      # pot
        pygame.draw.circle(s, (110, 60, 40), c, 11, 2)
        for i in range(9):                                               # leaves
            ang = i * 2 * math.pi / 9 + rng.uniform(-0.2, 0.2)
            r = rng.randrange(12, min(a, d) // 2)
            tip = (c[0] + math.cos(ang) * r, c[1] + math.sin(ang) * r)
            mid = (c[0] + math.cos(ang) * r * 0.55, c[1] + math.sin(ang) * r * 0.55)
            side = (math.cos(ang + math.pi / 2) * 4, math.sin(ang + math.pi / 2) * 4)
            green = rng.choice([(60, 120, 60), (40, 100, 50), (80, 140, 70)])
            pygame.draw.polygon(s, green, [c, (mid[0] + side[0], mid[1] + side[1]), tip,
                                           (mid[0] - side[0], mid[1] - side[1])])
        return s

    # --- haunted house: decorative props (client only, placed by client/decor.py) ----------------
    # Flat things (blood, glass, cracks) and objects (skeletons, candles...) are canonical like
    # furniture; wall pieces (portrait, broken_mirror, wall_blood) are one 48x48 wall tile.
    def _draw_bloody_bathtub(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = self._tub(a, d, (128, 16, 20), (56, 4, 8), (190, 60, 60))
        for _ in range(6):                                                  # blood spilled over the rim
            x = rng.randrange(10, a - 10)
            y = rng.choice((2, d - 6))
            _splat(s, rng, x, y, rng.randint(3, 5), (*BLOOD, 240), drops=3)
        _hand(s, a - 14, d // 2, math.pi, 0.8, (*BLOOD, 230))               # a hand gripped the edge
        return s

    def _draw_blood_pool(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        r = min(a, d) // 3
        _splat(s, rng, a // 2, d // 2, r, (*BLOOD, 235), drops=10)
        _splat(s, rng, a // 2 + 2, d // 2 + 1, r * 2 // 3, (*BLOOD_DARK, 235), drops=0)
        pygame.draw.ellipse(s, (190, 70, 70, 110), (a // 2 - r // 2, d // 2 - r // 2, r // 2, r // 3))  # wet shine
        return s

    def _draw_blood_smear(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        start = 10
        _splat(s, rng, start, d // 2, min(a, d) // 4, (*BLOOD, 235), drops=6)
        for i in range(5):                                                  # something was dragged away
            y = d // 2 + (i - 2) * 4 + rng.randint(-1, 1)
            end = a - rng.randrange(4, 20)
            steps = 12
            for k in range(steps):
                x0 = start + (end - start) * k // steps
                x1 = start + (end - start) * (k + 1) // steps
                alpha = int(220 * (1 - k / steps) ** 0.7)
                pygame.draw.line(s, (*BLOOD, alpha), (x0, y + k % 2), (x1, y + (k + 1) % 2), rng.choice((2, 3)))
        return s

    def _draw_handprints(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        for i in range(3):                                                  # a crawling trail of hands
            x = 8 + i * (a - 16) // 2 + rng.randint(-3, 3)
            y = d // 2 + (8 if i % 2 else -8)
            _hand(s, x, y, -math.pi / 2 + rng.uniform(-0.4, 0.4), 0.75, (*BLOOD, 215 - i * 35))
        return s

    def _draw_wall_blood(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)                                     # on the wall's front face (the bottom 16 px)
        y0 = d - FACE + 2
        pygame.draw.line(s, (*BLOOD, 220), (4, y0 + 3), (a - 6, y0 + 5), 4)  # a smear across the wall
        for _ in range(5):                                                  # running drips
            x = rng.randrange(5, a - 5)
            length = rng.randrange(5, FACE - 2)
            pygame.draw.line(s, (*BLOOD, 225), (x, y0 + 3), (x, y0 + 3 + length), 2)
            pygame.draw.circle(s, (*BLOOD, 225), (x, y0 + 3 + length), 2)
        _hand(s, a // 2 + rng.randint(-8, 8), y0 + 5, -math.pi / 2, 0.6, (*BLOOD_DARK, 230))
        return s

    def _draw_portrait(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        frame = pygame.Rect(7, 3, 34, 41)
        gold = rng.choice([(130, 98, 44), (110, 84, 46), (96, 80, 60)])
        pygame.draw.rect(s, shade(gold, 0.5), frame.inflate(2, 2), border_radius=3)
        pygame.draw.rect(s, gold, frame, border_radius=3)
        for x, y in (frame.topleft, frame.topright, frame.bottomleft, frame.bottomright):  # carved corners
            pygame.draw.circle(s, shade(gold, 1.3), (min(x, frame.right - 3), min(y, frame.bottom - 3)), 3)
        canvas = frame.inflate(-8, -8)
        _vgrad(s, canvas, (44, 34, 40), (18, 14, 18))
        sitter = rng.choice([(46, 30, 34), (30, 34, 46), (34, 40, 30)])
        pygame.draw.ellipse(s, sitter, (canvas.x + 1, canvas.y + 20, canvas.width - 2, 22))      # shoulders
        pygame.draw.ellipse(s, (150, 138, 118), (PORTRAIT_FACE[0] - 7, PORTRAIT_FACE[1] - 9, 14, 18))  # pale face
        pygame.draw.ellipse(s, (40, 26, 22), (PORTRAIT_FACE[0] - 8, PORTRAIT_FACE[1] - 11, 16, 8))     # hair
        for ex, ey in PORTRAIT_EYES:                         # empty sockets: the eyes are drawn live
            pygame.draw.circle(s, (12, 8, 10), (ex, ey), 3)
        pygame.draw.line(s, (60, 20, 22), (PORTRAIT_FACE[0] - 3, PORTRAIT_FACE[1] + 5),
                         (PORTRAIT_FACE[0] + 3, PORTRAIT_FACE[1] + 5), 1)
        if rng.random() < 0.5:                               # torn canvas
            pygame.draw.line(s, (8, 6, 8), (canvas.x + 3, canvas.bottom - 4), (canvas.right - 6, canvas.y + 24), 2)
        return s

    def _draw_window_n(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        """A window in a north wall (seen on its front face): night sky, a cross frame, a sill."""
        s = _surf(a, d)
        glass = pygame.Rect(8, 6, a - 16, d - 14)
        _vgrad(s, glass, (34, 44, 74), (16, 20, 38))
        pygame.draw.circle(s, (120, 130, 150), (glass.right - 8, glass.y + 8), 3)        # the moon
        for _ in range(3):                                                             # stars
            s.set_at((rng.randrange(glass.x + 2, glass.right - 2), rng.randrange(glass.y + 2, glass.centery)),
                     (150, 160, 190))
        pygame.draw.rect(s, (58, 46, 36), glass.inflate(4, 4), 3)
        pygame.draw.line(s, (58, 46, 36), (glass.centerx, glass.y), (glass.centerx, glass.bottom), 2)
        pygame.draw.line(s, (58, 46, 36), (glass.x, glass.centery), (glass.right, glass.centery), 2)
        pygame.draw.rect(s, (84, 70, 56), (glass.x - 4, glass.bottom + 2, glass.width + 8, 4))  # sill
        return s

    def _draw_window_s(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        """A window in a south wall, seen from above: a thin strip of glass along the wall."""
        s = _surf(a, d)
        glass = pygame.Rect(6, d // 2 - 5, a - 12, 10)
        _vgrad(s, glass, (40, 52, 84), (22, 28, 50))
        pygame.draw.rect(s, (58, 46, 36), glass, 2)
        pygame.draw.line(s, (58, 46, 36), (glass.centerx, glass.y), (glass.centerx, glass.bottom), 2)
        return s

    def _draw_fireplace(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        """A stone fireplace in a north wall (2 tiles wide): mantel, dark hearth, glowing embers.
        The flames are added live by the lighting (client/lighting.py)."""
        s = _surf(a, d)
        stone = pygame.Rect(4, 2, a - 8, d - 2)
        pygame.draw.rect(s, (92, 86, 80), stone, border_radius=3)
        for y in range(stone.y + 6, stone.bottom, 8):                                  # stone courses
            off = 0 if (y // 8) % 2 else 6
            pygame.draw.line(s, (70, 64, 60), (stone.x, y), (stone.right, y))
            for x in range(stone.x + off, stone.right, 12):
                pygame.draw.line(s, (70, 64, 60), (x, y - 8), (x, y))
        pygame.draw.rect(s, (70, 48, 32), (0, 0, a, 6), border_radius=2)               # mantel
        hearth = pygame.Rect(a // 2 - 26, 14, 52, d - 14)
        pygame.draw.rect(s, (14, 10, 10), hearth, border_top_left_radius=18, border_top_right_radius=18)
        for i in range(7):                                                             # embers
            x = hearth.x + 8 + i * 6 + rng.randrange(-2, 3)
            pygame.draw.circle(s, rng.choice([(200, 70, 20), (240, 120, 30), (150, 40, 15)]), (x, hearth.bottom - 4), 3)
        return s

    def _draw_broken_mirror(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        frame = pygame.Rect(9, 3, 30, 41)
        pygame.draw.ellipse(s, (54, 38, 28), frame)
        glass = frame.inflate(-7, -7)
        pygame.draw.ellipse(s, (128, 140, 152), glass)
        pygame.draw.ellipse(s, (170, 184, 196), glass.inflate(-12, -16).move(-3, -6))      # reflection
        hit = (glass.centerx + rng.randint(-4, 4), glass.centery + rng.randint(-6, 2))
        for k in range(8):                                                  # cracks from one blow
            ang = k * math.pi / 4 + rng.uniform(-0.3, 0.3)
            r = rng.randrange(8, 16)
            pygame.draw.line(s, (40, 44, 52), hit, (hit[0] + math.cos(ang) * r, hit[1] + math.sin(ang) * r * 1.3), 1)
        pygame.draw.polygon(s, (20, 18, 22), [(hit[0] - 3, hit[1]), (hit[0] + 4, hit[1] - 2), (hit[0] + 2, hit[1] + 6)])
        pygame.draw.ellipse(s, (30, 22, 16), frame, 2)
        return s

    def _draw_cobweb(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)                                         # canonical: spun in the top-left corner
        silk = (222, 222, 232, 150)
        angles = [math.pi / 2 * k / 5 for k in range(6)]
        length = min(a, d) - 6
        for ang in angles:
            pygame.draw.line(s, silk, (0, 0), (math.cos(ang) * length, math.sin(ang) * length), 1)
        for r in range(8, length, 7):                                       # sagging spiral rings
            pts = [(math.cos(ang) * (r - 2 * (i % 2)), math.sin(ang) * (r - 2 * (i % 2))) for i, ang in enumerate(angles)]
            pygame.draw.lines(s, silk, False, pts, 1)
        sx, sy = rng.randrange(10, 20), rng.randrange(10, 20)                # its owner
        pygame.draw.circle(s, (20, 16, 16), (sx, sy), 3)
        for k in range(4):
            pygame.draw.line(s, (20, 16, 16), (sx - 5, sy - 3 + k * 2), (sx + 5, sy - 3 + k * 2), 1)
        return s

    def _draw_candles(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        c = (a // 2, d // 2)
        pygame.draw.circle(s, (70, 64, 60), c, min(a, d) // 2 - 6)          # iron dish
        pygame.draw.circle(s, (40, 36, 34), c, min(a, d) // 2 - 6, 2)
        for k in range(3):
            ang = k * 2 * math.pi / 3 + rng.uniform(-0.3, 0.3)
            x, y = int(c[0] + math.cos(ang) * 7), int(c[1] + math.sin(ang) * 7)
            r = rng.choice((4, 5))
            pygame.draw.circle(s, (210, 200, 170), (x, y), r + 2)            # wax pool
            pygame.draw.circle(s, (236, 228, 200), (x, y), r)
            pygame.draw.circle(s, (255, 170, 60), (x, y), 3)                 # flame from above
            pygame.draw.circle(s, (255, 244, 200), (x, y), 1)
        return s

    def _draw_chains(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        ring = (a // 2, 5)
        pygame.draw.circle(s, (70, 70, 76), ring, 4, 2)                    # ring in the wall
        bend = rng.uniform(-10, 10)
        pts = [(ring[0] + bend * math.sin(math.pi * t), 9 + t * (d - 20)) for t in (i / 7 for i in range(8))]
        for i, (x, y) in enumerate(pts):                                    # links, alternating sideways
            rect = (x - 4, y - 3, 8, 6) if i % 2 else (x - 2, y - 4, 5, 8)
            pygame.draw.ellipse(s, (96, 94, 98), rect, 2)
        sx, sy = pts[-1]
        pygame.draw.circle(s, (88, 80, 76), (int(sx), int(sy) + 8), 7, 3)   # open shackle
        pygame.draw.circle(s, (*BLOOD, 200), (int(sx) + 4, int(sy) + 11), 2)
        return s

    def _draw_skull(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        cx, cy = a // 2, d // 2 - 2
        _bone(s, (cx - 14, cy + 12), (cx + 14, cy + 4), 3)                  # crossed bones under it
        _bone(s, (cx - 12, cy + 2), (cx + 13, cy + 14), 3)
        _skull(s, cx, cy, 8)
        return s

    def _draw_skeleton_sitting(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)                                        # its back against the wall (top)
        cx = a // 2
        pygame.draw.line(s, BONE_DARK, (cx, 10), (cx, 26), 3)               # spine
        for k in range(4):                                                  # ribs
            y = 13 + k * 3
            pygame.draw.arc(s, BONE, (cx - 9 + k, y - 3, 18 - 2 * k, 8), math.pi, 2 * math.pi, 2)
        pygame.draw.ellipse(s, BONE, (cx - 7, 24, 14, 7))                   # pelvis
        for side in (-1, 1):
            _bone(s, (cx + side * 9, 12), (cx + side * 13, 28), 2)         # arms hang down
            _bone(s, (cx + side * 4, 29), (cx + side * 9, d - 9), 3)        # thighs
            _bone(s, (cx + side * 9, d - 9), (cx + side * 7, d - 2), 2)     # shins
        _skull(s, cx + 3, 8, 6)                                              # head slumped to one side
        return s

    def _draw_skeleton_lying(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)                                        # lying along x, head on the left
        cy = d // 2
        spine_end = a // 2
        pygame.draw.line(s, BONE_DARK, (14, cy), (spine_end, cy), 3)
        for k in range(5):                                                  # ribs
            x = 20 + k * 4
            pygame.draw.arc(s, BONE, (x - 3, cy - 10, 7, 20), -math.pi / 2, math.pi / 2, 2)
            pygame.draw.line(s, BONE, (x, cy - 9), (x, cy + 9), 1)
        pygame.draw.ellipse(s, BONE, (spine_end - 2, cy - 7, 8, 14))         # pelvis
        _bone(s, (20, cy - 9), (12, cy - 18), 2)                            # one arm flung up
        _bone(s, (20, cy + 9), (spine_end - 4, cy + 15), 2)                 # one along the side
        for side, spread in ((-1, rng.randint(2, 8)), (1, rng.randint(2, 8))):
            knee = (spine_end + (a - spine_end) // 2, cy + side * (4 + spread))
            _bone(s, (spine_end + 4, cy + side * 4), knee, 3)
            _bone(s, knee, (a - 4, cy + side * (6 + spread)), 2)
        _skull(s, 9, cy, 7)
        return s

    def _draw_broken_chair(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = rng.choice(WOODS)
        seat = [(8, 10), (a - 12, 6), (a - 8, d - 14), (12, d - 10)]        # a tilted, cracked seat
        pygame.draw.polygon(s, wood, seat)
        pygame.draw.polygon(s, shade(wood, 0.55), seat, 2)
        pygame.draw.line(s, shade(wood, 0.4), (14, 14), (a - 16, d - 16), 2)
        pygame.draw.rect(s, shade(wood, 0.85), (4, 2, a - 14, 5), border_radius=2)  # the back rest, snapped off
        for _ in range(2):                                                  # loose legs
            x, y = rng.randrange(6, a - 10), rng.randrange(d - 12, d - 4)
            ang = rng.uniform(0, math.pi)
            pygame.draw.line(s, shade(wood, 0.8), (x, y), (x + math.cos(ang) * 12, y + math.sin(ang) * 5), 3)
        for _ in range(5):                                                  # splinters
            x, y = rng.randrange(a), rng.randrange(d)
            pygame.draw.line(s, shade(wood, 1.2), (x, y), (x + rng.randint(-4, 4), y + rng.randint(-4, 4)), 1)
        return s

    def _draw_broken_table(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = rng.choice(WOODS)
        c = (a // 2, d // 2)
        r = min(a, d) // 2 - 4
        pygame.draw.circle(s, wood, c, r)                                   # round top, split in two
        pygame.draw.circle(s, shade(wood, 0.55), c, r, 2)
        pygame.draw.polygon(s, (0, 0, 0, 0), [(c[0] - 2, c[1] - r), (c[0] + 3, c[1] - r), (c[0] + 6, c[1] + r),
                                               (c[0] + 1, c[1] + r)])
        pygame.draw.line(s, shade(wood, 0.35), (c[0], c[1] - r), (c[0] + 4, c[1] + r), 3)
        pygame.draw.line(s, shade(wood, 0.8), (c[0] + 6, c[1] + 2), (a - 2, d - 3), 4)  # a snapped leg
        return s

    def _draw_shattered_glass(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        for _ in range(12):
            x, y = rng.randrange(6, a - 6), rng.randrange(6, d - 6)
            size = rng.randrange(3, 8)
            ang = rng.uniform(0, 2 * math.pi)
            pts = [(x + math.cos(ang + k * 2.2) * size * rng.uniform(0.6, 1.2),
                    y + math.sin(ang + k * 2.2) * size * rng.uniform(0.6, 1.2)) for k in range(3)]
            pygame.draw.polygon(s, (170, 192, 206, 170), pts)
            pygame.draw.line(s, (240, 248, 255, 220), pts[0], pts[1], 1)    # glint
        return s

    def _draw_cracked_floor(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        cx, cy = a // 2 + rng.randint(-4, 4), d // 2 + rng.randint(-4, 4)
        hole = [(cx + math.cos(k * math.pi / 4) * rng.randrange(5, 11), cy + math.sin(k * math.pi / 4) * rng.randrange(4, 9))
                for k in range(8)]
        pygame.draw.polygon(s, (10, 8, 8, 240), hole)                       # a hole into the dark below
        pygame.draw.polygon(s, (70, 50, 36, 220), hole, 2)
        for x, y in hole[::2]:                                              # cracks run out of it
            ang = math.atan2(y - cy, x - cx)
            pts = [(x, y)]
            for _ in range(3):
                ang += rng.uniform(-0.6, 0.6)
                px, py = pts[-1]
                pts.append((px + math.cos(ang) * rng.randrange(4, 8), py + math.sin(ang) * rng.randrange(4, 8)))
            pygame.draw.lines(s, (20, 14, 12, 220), False, pts, 1)
        return s

    def _draw_old_coffin(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        w, h = max(a, d), min(a, d)                            # like the coffin spot, but the lid slid open
        s = _surf(w, h)
        pts = [(2, h // 2 - h // 5), (w // 4, 2), (w - 3, h // 4), (w - 3, h - h // 4), (w // 4, h - 3),
               (2, h // 2 + h // 5)]
        pygame.draw.polygon(s, (50, 30, 24), pts)
        inner = [(x * 0.86 + w * 0.07, y * 0.7 + h * 0.15) for x, y in pts]
        pygame.draw.polygon(s, (10, 6, 6), inner)
        lid = [(x + w // 3, y + 2) for x, y in pts]
        pygame.draw.polygon(s, (66, 40, 30), lid)
        pygame.draw.polygon(s, (26, 14, 10), lid, 2)
        for k in range(3):                                                  # bony fingers over the edge
            y = h // 2 - 5 + k * 5
            _bone(s, (w // 6, y), (w // 6 + 8, y + 1), 1)
        pygame.draw.polygon(s, (26, 14, 10), pts, 2)
        return s if a >= d else pygame.transform.rotate(s, 90)

    def _draw_creepy_doll(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        cx = a // 2
        dress = rng.choice([(170, 120, 130), (130, 130, 170), (160, 150, 120)])
        pygame.draw.polygon(s, dress, [(cx, 14), (cx + 12, d - 8), (cx - 12, d - 8)])   # dress
        pygame.draw.lines(s, (230, 220, 210), False, [(cx - 12 + k * 4, d - 8 + (k % 2) * 2) for k in range(7)], 1)
        for side in (-1, 1):
            pygame.draw.line(s, (226, 214, 200), (cx + side * 4, 18), (cx + side * 11, 24), 2)  # arms
            pygame.draw.line(s, (226, 214, 200), (cx + side * 4, d - 8), (cx + side * 6, d - 2), 2)  # legs
        pygame.draw.circle(s, (60, 36, 26), (cx, 10), 8)                    # hair
        pygame.draw.circle(s, (226, 214, 200), (cx, 12), 6)                 # porcelain face
        pygame.draw.circle(s, (10, 8, 8), (cx - 2, 11), 1)                  # one eye...
        pygame.draw.line(s, (60, 50, 50), (cx + 1, 9), (cx + 4, 14), 1)     # ...and a crack where the other was
        pygame.draw.circle(s, (150, 20, 24), (cx, 15), 1)                   # tiny red mouth
        return s

    # --- outside the house ---------------------------------------------------------------------
    def grass_tile(self, variant: int) -> pygame.Surface:
        """48x48 dead grass for the yard."""
        def draw() -> pygame.Surface:
            rng = random.Random(variant * 13 + 5)
            s = pygame.Surface((self.tile, self.tile))
            s.fill((50, 48, 34))
            _noise(s, rng, (50, 48, 34), 160, 0.3)
            for _ in range(14):                                             # dry blades
                x, y = rng.randrange(self.tile), rng.randrange(self.tile)
                c = rng.choice([(86, 78, 48), (70, 60, 40), (60, 66, 40)])
                pygame.draw.line(s, c, (x, y), (x + rng.randint(-3, 3), y - rng.randint(3, 7)), 1)
            if rng.random() < 0.3:                                          # bare dirt
                pygame.draw.ellipse(s, (58, 46, 34), (rng.randrange(20), rng.randrange(20), 22, 14))
            return s
        return self._get(("grass", variant % 4), "grass_dead", (self.tile, self.tile), draw)

    def dead_tree(self, size: int, seed: int = 0) -> pygame.Surface:
        """A dead tree seen from above: a twisted trunk with bare, crooked branches."""
        def draw() -> pygame.Surface:
            rng = random.Random(seed * 7 + 3)
            s = _surf(size, size)
            c = size // 2

            def branch(x: float, y: float, ang: float, length: float, width: float, depth: int) -> None:
                pts = [(x, y)]
                for _ in range(3):                                          # each limb kinks twice
                    ang += rng.uniform(-0.5, 0.5)
                    px, py = pts[-1]
                    pts.append((px + math.cos(ang) * length / 3, py + math.sin(ang) * length / 3))
                for p0, p1 in zip(pts, pts[1:]):
                    pygame.draw.line(s, (36, 30, 28), p0, p1, max(1, int(width)))
                    if width > 3:
                        pygame.draw.line(s, (70, 60, 54), p0, p1, 1)        # bark highlight
                if depth > 0:
                    for _ in range(rng.choice((2, 2, 3))):
                        branch(*pts[-1], ang + rng.uniform(-0.8, 0.8), length * 0.66, width * 0.62, depth - 1)

            for k in range(6):                                              # roots
                ang = k * math.pi / 3 + rng.uniform(-0.3, 0.3)
                pygame.draw.line(s, (40, 32, 28), (c, c), (c + math.cos(ang) * 26, c + math.sin(ang) * 26), 5)
            for k in range(5):                                              # main limbs
                branch(c, c, k * 2 * math.pi / 5 + rng.uniform(-0.3, 0.3), size * 0.2, 9, 4)
            pygame.draw.circle(s, (44, 36, 32), (c, c), 16)                 # the trunk
            pygame.draw.circle(s, (24, 20, 18), (c, c), 16, 3)
            pygame.draw.circle(s, (60, 50, 44), (c - 3, c - 3), 7, 2)       # rings of the cut top
            return s
        return self._get(("tree", size, seed), "dead_tree", (size, size), draw)

    def gravestone(self, variant: int) -> pygame.Surface:
        """A gravestone with its grave mound in front (stone at the top), 40x60."""
        w, h = 40, 60
        v = variant % 4

        def draw() -> pygame.Surface:
            rng = random.Random(v + 11)
            s = _surf(w, h)
            pygame.draw.ellipse(s, (84, 70, 50), (8, 22, w - 16, h - 26))   # grave mound (raised earth)
            pygame.draw.ellipse(s, (104, 90, 66), (12, 26, w - 26, h - 38))
            pygame.draw.ellipse(s, (60, 48, 36), (8, 22, w - 16, h - 26), 2)
            stone = (118, 118, 124)
            if v == 1:                                                      # a stone cross
                pygame.draw.rect(s, stone, (w // 2 - 4, 0, 8, 26))
                pygame.draw.rect(s, stone, (w // 2 - 12, 6, 24, 7))
                pygame.draw.rect(s, shade(stone, 0.6), (w // 2 - 4, 0, 8, 26), 1)
            else:
                body = pygame.Rect(6, 4, w - 12, 22)
                pygame.draw.rect(s, stone, body, border_top_left_radius=14 if v != 3 else 2,
                                 border_top_right_radius=14 if v != 3 else 2)
                pygame.draw.rect(s, shade(stone, 0.6), body, 2, border_top_left_radius=14 if v != 3 else 2,
                                 border_top_right_radius=14 if v != 3 else 2)
                pygame.draw.line(s, shade(stone, 0.55), (w // 2, 9), (w // 2, 20), 2)  # engraved cross
                pygame.draw.line(s, shade(stone, 0.55), (w // 2 - 4, 13), (w // 2 + 4, 13), 2)
                if v == 2:                                                  # broken off corner
                    pygame.draw.polygon(s, (0, 0, 0, 0), [(w - 6, 2), (w - 20, 2), (w - 6, 14)])
            for _ in range(6):                                              # moss
                pygame.draw.circle(s, (70, 84, 52), (rng.randrange(8, w - 8), rng.randrange(4, 24)), 1)
            return s
        return self._get(("grave", v), f"gravestone_{v}", (w, h), draw)

    def blood_splat(self, size: int, variant: int) -> pygame.Surface:
        """Blood on the floor where someone was caught."""
        def draw() -> pygame.Surface:
            rng = random.Random(variant * 17 + 1)
            s = _surf(size, size)
            c = size // 2
            for _ in range(7):                                              # spray streaks
                ang = rng.uniform(0, 2 * math.pi)
                r = rng.uniform(0.6, 0.95) * c
                pygame.draw.line(s, (*BLOOD, 200), (c, c), (c + math.cos(ang) * r, c + math.sin(ang) * r), 2)
            _splat(s, rng, c, c, size // 5, (*BLOOD, 235), drops=16)
            _splat(s, rng, c + 2, c + 2, size // 8, (*BLOOD_DARK, 235), drops=0)
            return s
        return self._get(("splat", size, variant % 4), "blood_splat", (size, size), draw)

    def screen_blood(self, w: int, h: int) -> pygame.Surface:
        """Full-screen blood splatter for the victim and the Hunter at a catch (drawn small, scaled up)."""
        def draw() -> pygame.Surface:
            rng = random.Random(99)
            sw, sh = 640, 360
            s = _surf(sw, sh)
            for _ in range(9):                                              # splats near the edges
                x = rng.choice((rng.randrange(0, 140), rng.randrange(sw - 140, sw)))
                y = rng.randrange(0, sh)
                _splat(s, rng, x, y, rng.randrange(20, 52), (*BLOOD, 215), drops=14)
            for _ in range(14):                                             # drips running down from the top
                x = rng.randrange(sw)
                length = rng.randrange(20, 140)
                pygame.draw.line(s, (*BLOOD, 210), (x, 0), (x, length), rng.choice((2, 3)))
                pygame.draw.circle(s, (*BLOOD, 210), (x, length), 4)
            return pygame.transform.smoothscale(s, (w, h))
        return self._get(("screen_blood", w, h), "screen_blood", (w, h), draw)

    # --- doors ----------------------------------------------------------------------------------
    def door(self, length: int, thickness: int, state: str) -> pygame.Surface:
        """A doorway running along x: ``closed`` (two leaves), ``open`` (leaves against the jambs) or ``locked``."""
        def draw() -> pygame.Surface:
            s = _surf(length, thickness)
            wood = (120, 84, 52) if state != "locked" else (84, 56, 36)
            leaf_t = 10
            y = thickness // 2 - leaf_t // 2
            if state == "open":
                for x in (0, length - leaf_t):                             # leaves swung back
                    pygame.draw.rect(s, wood, (x, 0, leaf_t, thickness), border_radius=2)
                    pygame.draw.rect(s, shade(wood, 0.55), (x, 0, leaf_t, thickness), 1, border_radius=2)
                return s
            half = length // 2
            for x in (0, half):                                            # a double door, shut
                leaf = pygame.Rect(x + 1, y, half - 2, leaf_t)
                pygame.draw.rect(s, wood, leaf, border_radius=2)
                pygame.draw.rect(s, shade(wood, 0.55), leaf, 1, border_radius=2)
                pygame.draw.line(s, shade(wood, 0.75), (leaf.x + 6, leaf.centery), (leaf.right - 6, leaf.centery))
            pygame.draw.circle(s, (210, 190, 120), (half - 6, thickness // 2), 2)   # knobs
            pygame.draw.circle(s, (210, 190, 120), (half + 6, thickness // 2), 2)
            if state == "locked":
                for x in range(8, length, 22):                              # iron bars across
                    pygame.draw.rect(s, (130, 130, 140), (x, y - 6, 4, leaf_t + 12), border_radius=1)
                pygame.draw.line(s, (130, 130, 140), (2, thickness // 2), (length - 2, thickness // 2), 3)
            return s
        return self._get(("door", length, thickness, state), f"door_{state}", (length, thickness), draw)

    # --- portals (v6) ------------------------------------------------------------------------
    def portal(self, size: int, frame: int) -> pygame.Surface:
        """A swirling purple/green portal on the floor; ``frame`` 0..7 turns the swirl
        (the renderer adds the particles live)."""
        def draw() -> pygame.Surface:
            s = _surf(size, size)
            c = size // 2
            for i in range(14, 0, -1):                                      # glow: purple rim -> green core
                f = i / 14
                col = mix((84, 24, 130), (110, 255, 170), (1 - f) ** 1.6)
                pygame.draw.circle(s, (*col, int(50 + 170 * (1 - f))), (c, c), max(1, int(c * f)))
            for arm in range(4):                                            # four spiral arms
                pts = []
                for k in range(14):
                    ang = frame * math.pi / 16 + arm * math.pi / 2 + k * 0.34
                    r = c * 0.16 + k * c * 0.057
                    pts.append((c + math.cos(ang) * r, c + math.sin(ang) * r))
                color = (215, 150, 255, 230) if arm % 2 == 0 else (140, 255, 180, 230)
                pygame.draw.lines(s, color, False, pts, 2)
            pygame.draw.circle(s, (12, 4, 20, 230), (c, c), max(2, c // 6))  # the dark eye in the middle
            pygame.draw.circle(s, (70, 20, 110, 255), (c, c), c - 1, 2)
            return s
        return self._get(("portal", size, frame % 8), "portal", (size, size), draw)

    # --- stairs ---------------------------------------------------------------------------------
    def stairs(self, along: int, depth: int, going_up: bool) -> pygame.Surface:
        """Steps with railings; the landing (where you step on) is at the top of the canonical sprite."""
        def draw() -> pygame.Surface:
            s = _surf(along, depth)
            wood = (104, 76, 52)
            n = max(6, depth // 10)
            for i in range(n):                                             # steps, top to bottom
                y0, y1 = depth * i // n, depth * (i + 1) // n
                f = (1.15 - 0.45 * i / n) if not going_up else (0.75 + 0.45 * i / n)
                c = shade(wood, f)
                pygame.draw.rect(s, c, (0, y0, along, y1 - y0))
                pygame.draw.line(s, shade(c, 1.25), (0, y0), (along, y0))   # nosing highlight
                pygame.draw.line(s, shade(c, 0.55), (0, y1 - 1), (along, y1 - 1))
            if not going_up:                                               # going down: into the dark
                fade = _surf(along, depth)
                for y in range(depth):
                    pygame.draw.line(fade, (0, 0, 0, int(150 * y / depth)), (0, y), (along, y))
                s.blit(fade, (0, 0))
            for x in (2, along - 6):                                       # railings with posts
                pygame.draw.rect(s, (54, 36, 24), (x, 0, 4, depth))
                for y in range(4, depth, 18):
                    pygame.draw.circle(s, (84, 58, 38), (x + 2, y), 3)
            cx = along // 2                    # arrow: walk this way from the landing (up = bright, down = into the dark)
            tip, back = (cx, depth - 12), (cx, 12)
            arrow = (230, 214, 180) if going_up else (150, 140, 170)
            pygame.draw.line(s, arrow, back, tip, 3)
            pygame.draw.polygon(s, arrow, [tip, (cx - 7, tip[1] - 7), (cx + 7, tip[1] - 7)])
            pygame.draw.rect(s, (30, 22, 16), s.get_rect(), 2)
            return s
        name = "stairs_up" if going_up else "stairs_down"
        return self._get(("stairs", along, depth, going_up), name, (along, depth), draw)

    def hole(self, size: int, seed: int = 0) -> pygame.Surface:
        """v10: a hole of broken floorboards: a black pit with jagged splintered boards around it."""
        def draw() -> pygame.Surface:
            rng = random.Random(seed * 7 + 3)
            s = _surf(size, size)
            c = size / 2
            pts = []
            for i in range(11):                      # jagged outline of the broken edge
                a = i / 11 * math.tau
                r = size * rng.uniform(0.34, 0.47)
                pts.append((c + math.cos(a) * r, c + math.sin(a) * r))
            pygame.draw.polygon(s, (52, 34, 22), [(c + (x - c) * 1.12, c + (y - c) * 1.12) for x, y in pts])
            pygame.draw.polygon(s, (8, 6, 6), pts)   # the pit
            inner = [(c + (x - c) * 0.7, c + (y - c) * 0.7 + 3) for x, y in pts]
            pygame.draw.polygon(s, (0, 0, 0), inner)
            for i in range(5):                       # splintered boards sticking into the hole
                a = rng.uniform(0, math.tau)
                r0 = size * 0.46
                x0, y0 = c + math.cos(a) * r0, c + math.sin(a) * r0
                r1 = size * rng.uniform(0.18, 0.3)
                x1, y1 = c + math.cos(a) * r1, c + math.sin(a) * r1
                pygame.draw.line(s, (96, 66, 42), (x0, y0), (x1, y1), rng.choice((3, 4)))
                pygame.draw.line(s, (130, 94, 60), (x0, y0), ((x0 + x1) / 2, (y0 + y1) / 2), 1)
            for _ in range(3):                       # cracks running out into the floor
                a = rng.uniform(0, math.tau)
                x, y = c + math.cos(a) * size * 0.42, c + math.sin(a) * size * 0.42
                for _ in range(3):
                    nx, ny = x + math.cos(a) * 4 + rng.uniform(-2, 2), y + math.sin(a) * 4 + rng.uniform(-2, 2)
                    if 0 <= nx < size and 0 <= ny < size:
                        pygame.draw.line(s, (20, 14, 10), (x, y), (nx, ny), 1)
                    x, y = nx, ny
            return s
        return self._get(("hole", size, seed), "hole", (size, size), draw)

    # --- characters -----------------------------------------------------------------------------
    def character(self, look: str, frame: int, angle: float) -> pygame.Surface:
        """Top-down person facing ``angle`` (radians, screen coordinates); frame 0 = standing, 1..4 = walking."""
        bucket = round(angle / (2 * math.pi) * ANGLE_STEPS) % ANGLE_STEPS
        key = ("char_rot", look, frame, bucket)
        if key not in self._cache:
            base = self._character_base(look, frame)
            self._cache[key] = pygame.transform.rotate(base, -bucket * 360 / ANGLE_STEPS)
        return self._cache[key]

    def _character_base(self, look: str, frame: int) -> pygame.Surface:
        size = HUNTER_SIZE if look == "hunter" else 46
        key = ("char", look, frame)
        if key in self._cache:
            return self._cache[key]
        png = self.png(f"player_{look}_{frame}", (size, size)) if frame else None
        img = png or self.png(f"player_{look}", (size, size))
        if img is None:
            img = self._draw_monster(frame, size) if look == "hunter" else self._draw_character(look, frame, size)
        self._cache[key] = img
        return img

    def _draw_character(self, look: str, frame: int, size: int) -> pygame.Surface:
        """A survivor (normal human look): ``me`` in green, others in ochre."""
        s = _surf(size, size)
        c = size // 2
        swing = 0.0 if frame == 0 else math.sin((frame - 1) / WALK_FRAMES * 2 * math.pi) * 6
        if look == "me":
            coat, trousers, head, hair = (60, 130, 84), (44, 50, 64), (222, 186, 150), (70, 46, 30)
        else:
            coat, trousers, head, hair = (168, 140, 82), (50, 52, 66), (214, 176, 140), (46, 36, 28)
        pygame.draw.ellipse(s, (0, 0, 0, 70), (c - 15, c - 12, 32, 28))        # soft shadow
        for side, sw in ((-1, swing), (1, -swing)):                              # legs (one forward)
            pygame.draw.ellipse(s, trousers, (c - 6 + sw, c + side * 6 - 4, 14, 8))
            pygame.draw.ellipse(s, (20, 18, 18), (c + 4 + sw, c + side * 6 - 3, 6, 6))  # shoes
        body = pygame.Rect(c - 9, c - 13, 18, 26)                                # shoulders
        pygame.draw.ellipse(s, coat, body)
        pygame.draw.ellipse(s, shade(coat, 0.6), body, 2)
        for side, sw in ((-1, -swing), (1, swing)):                              # arms swing opposite
            pygame.draw.circle(s, shade(coat, 0.85), (int(c + sw * 0.8), c + side * 12), 4)
        pygame.draw.circle(s, hair, (c - 1, c), 8)                               # head from above
        pygame.draw.circle(s, head, (c + 2, c), 6)                               # face toward +x
        pygame.draw.polygon(s, (235, 240, 245), [(size - 3, c), (size - 9, c - 4), (size - 9, c + 4)])  # facing
        return s

    def _draw_monster(self, frame: int, size: int) -> pygame.Surface:
        """The Hunter as a monster: tall hooded shape in a torn cloak, red eyes, a bloody axe.

        Frames 1..4: slow heavy walk (lurching side to side); 5..7: the axe swing of a catch.
        """
        s = _surf(size, size)
        c = size // 2
        walking = 1 <= frame <= WALK_FRAMES
        phase = (frame - 1) / WALK_FRAMES * 2 * math.pi if walking else 0.0
        sway = math.sin(phase) * 2.5 if walking else 0.0                    # heavy lurch
        step = math.sin(phase) * 5 if walking else 0.0
        rng = random.Random(7)                                              # same rags in every frame
        pygame.draw.ellipse(s, (0, 0, 0, 90), (c - 22, c - 20, 44, 42))     # big shadow
        for side, st in ((-1, step), (1, -step)):                           # boots under the cloak
            pygame.draw.ellipse(s, (20, 16, 16), (c + 6 + st, c + side * 8 - 4 + sway, 12, 8))
        pts = []
        for k in range(24):                                                 # the torn cloak, rags trailing behind
            ang = 2 * math.pi * k / 24
            r = 17.0
            back = -math.cos(ang)
            if back > 0.1:
                r += back * rng.choice((3, 7, 11, 13)) + (math.sin(phase + k) * 2 if walking else 0)
            r += 2 if k % 2 else -1
            pts.append((c - 3 + math.cos(ang) * r, c + sway + math.sin(ang) * r * 1.08))
        pygame.draw.polygon(s, (24, 19, 26), pts)
        pygame.draw.polygon(s, (54, 42, 58), pts, 2)
        for k in range(5):                                                  # folds
            y = c + sway + (k - 2) * 6
            pygame.draw.line(s, (12, 10, 14), (c - 6, y), (c - 20 - rng.randrange(6), y + (k - 2) * 2), 1)
        pygame.draw.ellipse(s, (34, 27, 38), (c - 13, c - 18 + sway, 24, 36))  # hunched shoulders
        if frame in SWING_FRAMES:                                           # right hand (+y side) swings the axe
            hand, ang = {5: ((c - 6, c + 15), math.pi * 0.85),
                         6: ((c + 8, c + 13), math.pi * 0.35),
                         7: ((c + 15, c + 6), -0.55)}[frame]
        else:
            hand, ang = (c + 7 + step * 0.4, c + 12 + sway), 0.3
        if frame == 7:                                                      # motion trail of the blow
            arc = [(c + math.cos(t) * 26, c + 8 + math.sin(t) * 22) for t in
                   (math.pi * 0.5 - i * (math.pi * 0.5 + 0.6) / 8 for i in range(9))]
            pygame.draw.lines(s, (255, 220, 220, 110), False, arc, 3)
            for i in range(5):
                pygame.draw.circle(s, (*BLOOD, 230), (int(c + 20 + i * 2), int(c - 10 + i * 3)), 2)
        pygame.draw.line(s, (30, 24, 34), (c - 2, c + 10 + sway), hand, 6)  # arm
        pygame.draw.line(s, (30, 24, 34), (c - 2, c - 10 + sway), (c + 9 - step * 0.4, c - 13 + sway), 5)
        for k in (-1, 0, 1):                                                # claws of the free hand
            x0, y0 = c + 9 - step * 0.4, c - 13 + sway
            pygame.draw.line(s, (150, 140, 130), (x0, y0), (x0 + 5, y0 + k * 2), 1)
        _axe(s, hand, ang)
        pygame.draw.circle(s, (60, 50, 56), (int(hand[0]), int(hand[1])), 3)  # fist on the handle
        head = (c + 2, int(c + sway))
        pygame.draw.circle(s, (16, 12, 18), head, 12)                        # tall pointed hood
        pygame.draw.polygon(s, (16, 12, 18), [(head[0] - 8, head[1] - 7), (head[0] - 19, head[1]),
                                              (head[0] - 8, head[1] + 7)])
        pygame.draw.circle(s, (58, 44, 64), head, 12, 2)
        pygame.draw.ellipse(s, (4, 2, 6), (head[0] + 2, head[1] - 7, 10, 14))  # the dark inside the hood
        for ey in (-3, 3):                                                  # glowing red eyes
            pygame.draw.circle(s, (255, 40, 30), (head[0] + 7, head[1] + ey), 2)
            pygame.draw.circle(s, (255, 210, 190), (head[0] + 7, head[1] + ey), 1)
        return s


def grade(surf: pygame.Surface, desaturate: int = 80, tint: Color = (190, 204, 228)) -> None:
    """Cold blue-grey colour grading, in place: mix in some greyscale, then multiply by a cool tint."""
    grey = pygame.transform.grayscale(surf)
    grey.set_alpha(desaturate)
    surf.blit(grey, (0, 0))
    surf.fill(tint, special_flags=pygame.BLEND_MULT)
