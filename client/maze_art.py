"""The Maze's look (client only, v12): ground, broken walls, fences, dead trees, props, potions, dust.

Pure visuals, no rules and no networking: the layout comes from ``common.maze_map.MazeMap`` (the same
seed the server used, so every machine builds the same picture) and the server's STATE says where
the potions are. ``MazeRenderer`` is a ``Renderer`` with its own bake; everything else it draws
(players, doors, ripples, barriers, banners) is the house renderer's.

Like client/sprites.py, every sprite is drawn once with pygame.draw calls and cached; a PNG in
client/assets/ with the same name replaces it (barrel, broken_wardrobe, overturned_table,
rusty_locker, rubble_pile, stacked_boxes, bones, rubble, potion).
"""
from __future__ import annotations

import math
import random
from functools import lru_cache

import pygame

from client.renderer import Renderer
from client.sprites import Sprites, _bone, _box, _noise, _skull, _surf, grade, mix, shade
from common import config
from common.house_map import DOOR, WALL, HouseMap
from common.maze_map import CLEARING, PATHS, WOODEN_ROOMS, MazeMap

Color = tuple[int, int, int]
T = config.TILE_SIZE
MAZE_YARD_TILES = 3                    # dark wasteland around the maze (the camera clamps into it)
FLAT_DECOR = ("blood_pool", "blood_smear", "shattered_glass", "bones", "rubble")
BLOOD_DECOR = ("blood_pool", "blood_smear")
AGAINST_WALL = ("skeleton_sitting", "chains")
POTION_SIZE = 30
DUST_COUNT = 70

GROUND = {"dirt": (74, 60, 46), "rock": (78, 76, 72), "planks": (92, 70, 48), "gravel": (80, 70, 58)}
WALLS = {"stone": (88, 84, 78), "rock": (70, 66, 60), "boards": (78, 56, 38), "bramble": (34, 30, 24),
         "fence": (60, 50, 40)}
FACE = {"stone": (96, 90, 82), "rock": (80, 74, 66), "boards": (84, 60, 40)}   # front faces (others: none)


# ====================================================================== sprites
class MazeSprites(Sprites):
    """The house sprites plus the maze's ground, walls, hiding spots, props and the potion."""

    # --- ground and walls ----------------------------------------------------------------------
    def ground(self, style: str, variant: int) -> pygame.Surface:
        """One 48x48 ground tile: dirt, rock, gravel or rotten planks (4 variants each)."""
        return self._get(("maze_ground", style, variant % 4), f"maze_{style}", (self.tile, self.tile),
                         lambda: self._draw_ground(style, variant % 4))

    def _draw_ground(self, style: str, v: int) -> pygame.Surface:
        t = self.tile
        base = GROUND[style]
        rng = random.Random(7000 + v * 31 + len(style))
        s = pygame.Surface((t, t))
        s.fill(base)
        if style == "planks":                                     # rotten boards with gaps and moss
            plank = t // 3
            for i in range(3):
                c = shade(base, rng.uniform(0.78, 1.05))
                r = pygame.Rect(0, i * plank + 1, t, plank - 3)
                s.fill(c, r)
                for _ in range(3):
                    y = r.y + rng.randrange(1, r.height)
                    x0 = rng.randrange(0, t // 2)
                    pygame.draw.line(s, shade(c, 0.8), (x0, y), (x0 + rng.randrange(8, 24), y))
                pygame.draw.line(s, (20, 16, 12), (0, r.bottom), (t, r.bottom), 2)    # dark gap
                if rng.random() < 0.35:                                               # a rotten hole
                    hx = rng.randrange(4, t - 14)
                    pygame.draw.ellipse(s, (24, 18, 14), (hx, r.y + 2, rng.randrange(8, 14), r.height - 4))
                pygame.draw.circle(s, (40, 34, 30), (rng.randrange(3, 8), r.centery), 1)   # nails
                pygame.draw.circle(s, (40, 34, 30), (t - rng.randrange(3, 8), r.centery), 1)
            if rng.random() < 0.5:
                pygame.draw.circle(s, (58, 70, 42), (rng.randrange(t), rng.randrange(t)), rng.randrange(3, 7))
            _noise(s, rng, base, 50, 0.15)
        elif style == "rock":                                     # cracked flat rock with pebbles
            _noise(s, rng, base, 300, 0.14)
            if v in (1, 3):                                       # the odd faint crack
                x, y = rng.randrange(t), rng.randrange(t)
                for _ in range(rng.randrange(3, 6)):
                    nx, ny = x + rng.randrange(-12, 13), y + rng.randrange(-12, 13)
                    pygame.draw.line(s, shade(base, 0.8), (x, y), (nx, ny))
                    x, y = nx, ny
            for _ in range(5):
                c = shade(base, rng.uniform(0.75, 1.2))
                pygame.draw.circle(s, c, (rng.randrange(t), rng.randrange(t)), rng.randrange(1, 4))
        elif style == "gravel":
            _noise(s, rng, base, 380, 0.25)
            for _ in range(14):
                c = shade(base, rng.uniform(0.7, 1.25))
                pygame.draw.circle(s, c, (rng.randrange(t), rng.randrange(t)), rng.randrange(1, 3))
        else:                                                     # dirt: blotches, specks, a root
            stains = _surf(t, t)
            for _ in range(5):
                pygame.draw.circle(stains, (*shade(base, rng.uniform(0.8, 1.1)), 90),
                                   (rng.randrange(t), rng.randrange(t)), rng.randrange(5, 13))
            s.blit(stains, (0, 0))
            _noise(s, rng, base, 240, 0.2)
            if v == 2:
                x, y = rng.randrange(t), 0
                for _ in range(5):
                    nx, ny = x + rng.randrange(-6, 7), y + rng.randrange(6, 12)
                    pygame.draw.line(s, (52, 40, 30), (x, y), (nx, ny), 2)
                    x, y = nx, ny
        return s

    def maze_wall(self, style: str, variant: int) -> pygame.Surface:
        """One 48x48 wall tile seen from above: broken stone, rock, boards, dead brambles or a fence."""
        return self._get(("maze_wall", style, variant % 4), f"maze_wall_{style}", (self.tile, self.tile),
                         lambda: self._draw_wall(style, variant % 4))

    def _draw_wall(self, style: str, v: int) -> pygame.Surface:
        t = self.tile
        base = WALLS[style]
        rng = random.Random(8000 + v * 17 + len(style) * 3)
        s = pygame.Surface((t, t))
        if style == "stone":                                      # broken masonry: bricks, missing chunks
            s.fill((30, 28, 28))
            rows = 4
            h = t // rows
            for r in range(rows):
                off = (r % 2) * (t // 4)
                for x in range(-t // 4, t, t // 2):
                    if rng.random() < 0.12:
                        continue                                  # a missing stone
                    c = shade(base, rng.uniform(0.75, 1.1))
                    rect = pygame.Rect(x + off + 1, r * h + 1, t // 2 - 2, h - 2)
                    pygame.draw.rect(s, c, rect, border_radius=2)
                    pygame.draw.line(s, shade(c, 1.2), rect.topleft, (rect.right - 2, rect.y))
            _noise(s, rng, base, 40, 0.3)
        elif style == "rock":                                     # piled boulders
            s.fill((26, 24, 22))
            for _ in range(7):
                c = shade(base, rng.uniform(0.75, 1.2))
                cx, cy, r = rng.randrange(t), rng.randrange(t), rng.randrange(9, 17)
                pygame.draw.circle(s, shade(c, 0.6), (cx + 2, cy + 2), r)
                pygame.draw.circle(s, c, (cx, cy), r)
                pygame.draw.circle(s, shade(c, 1.25), (cx - r // 3, cy - r // 3), max(2, r // 3))
        elif style == "boards":                                   # a shack's plank wall from above
            s.fill((24, 18, 14))
            for i in range(4):
                c = shade(base, rng.uniform(0.75, 1.1))
                pygame.draw.rect(s, c, (i * t // 4 + 1, 0, t // 4 - 2, t))
                pygame.draw.line(s, shade(c, 0.7), (i * t // 4 + t // 8, 0), (i * t // 4 + t // 8, t))
            if v == 1:
                pygame.draw.polygon(s, (14, 10, 8), [(t // 2, 0), (t // 2 + 8, 0), (t // 2 + 2, t // 3)])  # split
        elif style == "bramble":                                  # dead thorny brush: dark tangled twigs
            s.fill((20, 18, 14))
            for _ in range(22):
                x, y = rng.randrange(t), rng.randrange(t)
                ang = rng.uniform(0, 2 * math.pi)
                for _ in range(3):
                    nx, ny = x + math.cos(ang) * rng.uniform(5, 12), y + math.sin(ang) * rng.uniform(5, 12)
                    pygame.draw.line(s, shade(base, rng.uniform(0.8, 1.8)), (x, y), (nx, ny), rng.choice((1, 2)))
                    x, y, ang = nx, ny, ang + rng.uniform(-1.0, 1.0)
        else:                                                     # fence: dark ground, posts and rails
            s.fill((34, 28, 22))
            _noise(s, rng, (34, 28, 22), 120, 0.3)
            for y in (t // 3, 2 * t // 3):
                pygame.draw.line(s, (16, 12, 10), (0, y + 3), (t, y + 3), 6)              # shadow
                pygame.draw.line(s, shade(base, rng.uniform(0.85, 1.15)), (0, y), (t, y), 6)
                if rng.random() < 0.3:                                                    # a broken rail
                    bx = rng.randrange(8, t - 8)
                    pygame.draw.line(s, (34, 28, 22), (bx, y - 4), (bx + 6, y + 4), 5)
            for x in (6, t - 7):
                pygame.draw.circle(s, (14, 10, 8), (x + 2, t // 2 + 2), 7)
                pygame.draw.circle(s, shade(base, 0.9), (x, t // 2), 7)
                pygame.draw.circle(s, shade(base, 1.3), (x - 2, t // 2 - 2), 2)
            for x in range(0, t, 3):                                                     # barbs / crossed laths
                pygame.draw.line(s, (52, 42, 34), (x, t // 2 - 3), (x + 3, t // 2 + 3), 1)
        return s

    # --- hiding spots (canonical: back at the top) ------------------------------------------------
    def _draw_stacked_boxes(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = self._draw_boxes(a, d, rng, kind)
        s.fill((150, 140, 130, 255), special_flags=pygame.BLEND_RGBA_MULT)          # old, dirty cardboard
        return s

    def _draw_barrel(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        r = min(a, d) // 2 - 2
        c = (a // 2, d // 2)
        wood = (110, 72, 42)
        pygame.draw.circle(s, shade(wood, 0.55), (c[0] + 2, c[1] + 2), r)
        pygame.draw.circle(s, wood, c, r)
        for k in range(-2, 3):                                                       # staves
            x = c[0] + k * r // 3
            pygame.draw.line(s, shade(wood, 0.7), (x, c[1] - r + 3), (x, c[1] + r - 3))
        for rr, w in ((r, 3), (r * 2 // 3, 2)):                                       # iron hoops
            pygame.draw.circle(s, (70, 62, 58), c, rr, w)
        pygame.draw.circle(s, (130, 90, 60), (c[0] - r // 3, c[1] - r // 3), 3)       # bung
        if rng.random() < 0.6:
            pygame.draw.arc(s, (140, 70, 40), (c[0] - r, c[1] - r, 2 * r, 2 * r), 0.3, 1.4, 3)   # rust
        return s

    def _draw_broken_wardrobe(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = (78, 54, 36)
        body = pygame.Rect(2, 2, a - 4, d - 6)
        _box(s, body, wood, 3)
        pygame.draw.line(s, shade(wood, 0.5), (body.centerx, body.y + 3), (body.centerx, body.bottom - 3), 2)
        door = [(body.centerx + 2, body.bottom - 2), (body.right + 2, body.bottom + 3),       # a door hangs open
                (body.right - 2, body.bottom + 3 - 8), (body.centerx + 4, body.bottom - 8)]
        pygame.draw.polygon(s, shade(wood, 1.15), door)
        pygame.draw.polygon(s, shade(wood, 0.6), door, 1)
        for _ in range(5):                                                            # splinters
            x = rng.randrange(body.x + 4, body.centerx)
            pygame.draw.line(s, (150, 120, 80), (x, body.bottom - 3), (x + rng.randrange(-4, 5), body.bottom + 2), 1)
        pygame.draw.line(s, (20, 14, 10), (body.x + 6, body.y + 6), (body.centerx - 6, body.bottom - 8), 2)   # crack
        return s

    def _draw_overturned_table(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        wood = (104, 72, 46)
        top = pygame.Rect(2, 2, a - 4, d // 3)                                        # the top, on its edge
        _box(s, top, wood, 2)
        for i in range(1, 4):
            pygame.draw.line(s, shade(wood, 0.75), (top.x + i * top.width // 4, top.y + 2),
                             (top.x + i * top.width // 4, top.bottom - 2))
        for x in (top.x + 6, top.right - 10):                                         # legs sticking out
            pygame.draw.rect(s, shade(wood, 0.85), (x, top.bottom, 5, d - top.height - 6), border_radius=2)
        if rng.random() < 0.5:                                                         # one leg snapped
            pygame.draw.rect(s, (0, 0, 0, 0), (top.right - 12, top.bottom + 8, 9, d))
        return s

    def _draw_rusty_locker(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        metal = (96, 100, 98)
        body = pygame.Rect(3, 2, a - 6, d - 5)
        _box(s, body, metal, 2)
        for i in range(3):                                                             # vents
            y = body.y + 6 + i * 5
            pygame.draw.line(s, (40, 42, 44), (body.x + 6, y), (body.centerx - 4, y), 2)
        pygame.draw.line(s, (50, 52, 54), (body.centerx, body.y + 2), (body.centerx, body.bottom - 2), 1)
        for _ in range(9):                                                             # rust
            pygame.draw.circle(s, rng.choice([(130, 66, 34), (150, 84, 40), (110, 56, 30)]),
                               (rng.randrange(body.x + 2, body.right - 2), rng.randrange(body.y + 2, body.bottom - 2)),
                               rng.randrange(1, 4))
        pygame.draw.rect(s, (190, 170, 90), (body.right - 9, body.centery - 3, 4, 6))   # handle
        return s

    def _draw_rubble_pile(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        return self._rubble(a, d, rng, 14)

    def _draw_rubble(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        return self._rubble(a, d, rng, 6, small=True)

    def _rubble(self, a: int, d: int, rng: random.Random, count: int, small: bool = False) -> pygame.Surface:
        s = _surf(a, d)
        for i in range(count):
            r = rng.randrange(3, 7) if small else rng.randrange(5, 11) - i // 4
            cx = rng.randrange(r + 1, a - r - 1)
            cy = rng.randrange(r + 1, d - r - 1)
            c = rng.choice([(96, 92, 86), (80, 76, 70), (110, 100, 88), (70, 64, 58)])
            pts = [(cx + math.cos(k * 1.3 + i) * r * rng.uniform(0.7, 1.1),
                    cy + math.sin(k * 1.3 + i) * r * rng.uniform(0.7, 1.1)) for k in range(5)]
            pygame.draw.polygon(s, shade(c, 0.5), [(x + 2, y + 2) for x, y in pts])
            pygame.draw.polygon(s, c, pts)
            pygame.draw.line(s, shade(c, 1.3), pts[0], pts[1])
        if not small:                                                                  # a broken plank
            x = rng.randrange(4, a // 2)
            pygame.draw.line(s, (90, 64, 40), (x, d - 8), (x + a // 2, d // 3), 4)
        return s

    def _draw_bones(self, a: int, d: int, rng: random.Random, kind: str) -> pygame.Surface:
        s = _surf(a, d)
        for _ in range(4):
            x, y = rng.randrange(8, a - 8), rng.randrange(8, d - 8)
            ang, length = rng.uniform(0, math.pi), rng.uniform(8, 15)
            _bone(s, (x - math.cos(ang) * length / 2, y - math.sin(ang) * length / 2),
                  (x + math.cos(ang) * length / 2, y + math.sin(ang) * length / 2), 2)
        if rng.random() < 0.5:
            _skull(s, a // 2, d // 2, 5)
        return s

    # --- the potion -------------------------------------------------------------------------------
    def potion(self, size: int = POTION_SIZE) -> pygame.Surface:
        """A small glowing green bottle (round flask, neck, cork), seen slightly from the side."""
        def draw() -> pygame.Surface:
            s = _surf(size, size)
            body_r = size * 5 // 14
            cx, cy = size // 2, size - body_r - 2
            pygame.draw.circle(s, (20, 40, 30, 200), (cx + 2, cy + 2), body_r)          # shadow
            pygame.draw.circle(s, (150, 190, 180), (cx, cy), body_r)                  # glass
            pygame.draw.circle(s, (70, 230, 120), (cx, cy + 2), body_r - 3)           # liquid
            pygame.draw.circle(s, (170, 255, 190), (cx - body_r // 3, cy - body_r // 3 + 2), 2)  # shine
            neck = pygame.Rect(cx - 3, cy - body_r - size // 5, 6, size // 5 + 2)
            pygame.draw.rect(s, (150, 190, 180), neck)
            pygame.draw.rect(s, (120, 80, 50), (cx - 4, neck.y - 4, 8, 5), border_radius=2)   # cork
            return s
        return self._get(("potion", size), "potion", (size, size), draw)


# ====================================================================== the baked maze
class MazeRenderer(Renderer):
    """Renderer for The Maze: its own bake (ground, walls, trees, props) and potions; no portraits,
    windows or lamps. Every other draw call comes from ``Renderer`` unchanged."""

    yard_tiles = MAZE_YARD_TILES
    sprite_class = MazeSprites

    def __init__(self, screen: pygame.Surface, house: HouseMap) -> None:
        assert isinstance(house, MazeMap)
        self.maze = house
        self.rng = random.Random(house.seed * 13 + 5)
        super().__init__(screen, house)

    # --- bake -----------------------------------------------------------------------------------
    def _render_house(self, floor: int) -> pygame.Surface:
        """Ground, walls with their front faces, shadows, holes, spots, props and trees; graded; in the wasteland."""
        surf = self._new_surface(self.maze.pixel_size)
        self._bake_ground(surf)
        self._bake_walls(surf)
        for i, hole in enumerate(self.maze.holes.values()):
            surf.blit(self.sprites.hole(T + 14, i), (hole.tx * T - 7, hole.ty * T - 7))
        self._bake_campfire(surf)
        for prop in self.maze.decor:                                   # flat things lie under everything
            if prop.kind in FLAT_DECOR and prop.kind not in BLOOD_DECOR:
                self._place_haunt(surf, 0, prop)
        objects = [p for p in self.maze.decor if p.kind not in FLAT_DECOR]
        for thing in list(self.maze.spots) + [p for p in objects if p.kind in ("barrel", "skeleton_sitting")]:
            x, y, w, h = thing.pixel_rect
            surf.blit(self.sprites.soft_shadow(w - 8, h - 8), (x - 1, y + 1))
        for spot in self.maze.spots:
            self._place_object(surf, 0, spot.kind, spot, shadow=False)
        for prop in objects:
            self._place_haunt(surf, 0, prop)
        self._bake_trees(surf)
        grade(surf, 70, (180, 190, 205))
        for prop in self.maze.decor:                                   # blood after grading: stays red
            if prop.kind in BLOOD_DECOR:
                self._place_haunt(surf, 0, prop)
        self.faint[floor] = self._faint_layer(floor, [p for p in self.maze.decor if p.kind in BLOOD_DECOR],
                                              surf.get_size())
        return self._with_yard(surf, floor)

    def _ground_style(self, tx: int, ty: int) -> str:
        """Rooms: planks (shacks) or rock (caves); paths: dirt, with gravel and boardwalk patches."""
        room = self.maze.room_ids[0][ty][tx]
        if self.maze.tiles[0][ty][tx] == DOOR:
            return "planks"
        if room and room != PATHS:
            return "planks" if room in WOODEN_ROOMS else "rock"
        if _hash(tx // 3, ty // 3, self.maze.seed) % 25 == 0:
            return "planks"                                       # a rotten boardwalk
        return "gravel" if _smooth(tx, ty, self.maze.seed) > 0.62 else "dirt"

    def _wall_style(self, tx: int, ty: int) -> str:
        """A room's own walls are stone (boards for shacks); the maze walls are rock, brambles or fences."""
        h = self.maze
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                x, y = tx + dx, ty + dy
                if 0 <= x < h.width and 0 <= y < h.height:
                    room = h.room_ids[0][y][x]
                    if room and room != PATHS and h.tiles[0][y][x] != WALL:
                        return "boards" if room in WOODEN_ROOMS else "stone"
        pick = _hash(tx // 4, ty // 4, h.seed + 1) % 10
        return "rock" if pick < 5 else ("bramble" if pick < 8 else "fence")

    def _bake_ground(self, surf: pygame.Surface) -> None:
        h = self.maze
        for ty in range(h.height):
            for tx in range(h.width):
                if h.tiles[0][ty][tx] != WALL:
                    surf.blit(self.sprites.ground(self._ground_style(tx, ty), _hash(tx, ty, 3)), (tx * T, ty * T))

    def _bake_walls(self, surf: pygame.Surface) -> None:
        """Wall tops, their front face above open ground, and soft shadows on the ground beside them."""
        h = self.maze
        wall = h.is_wall_tile
        for ty in range(h.height):
            for tx in range(h.width):
                x, y = tx * T, ty * T
                if h.tiles[0][ty][tx] == WALL:
                    style = self._wall_style(tx, ty)
                    img = self.sprites.maze_wall(style, _hash(tx, ty, 5))
                    if style == "fence" and wall(0, tx, ty - 1) and wall(0, tx, ty + 1) and \
                            not (wall(0, tx - 1, ty) and wall(0, tx + 1, ty)):
                        img = self.sprites.rotated(img, ("maze_wall", style, _hash(tx, ty, 5) % 4), 90)
                    surf.blit(img, (x, y))
                    if style in FACE and ty + 1 < h.height and not wall(0, tx, ty + 1):
                        face = FACE[style]
                        for i in range(12):                                         # lit from above
                            pygame.draw.line(surf, shade(face, 0.95 - 0.4 * i / 12), (x, y + T - 12 + i),
                                             (x + T - 1, y + T - 12 + i))
                        pygame.draw.line(surf, (14, 12, 12), (x, y + T - 12), (x + T, y + T - 12), 2)
                    continue
                if wall(0, tx, ty - 1):
                    surf.blit(self.sprites.edge_shadow(T, 14), (x, y))
                if wall(0, tx - 1, ty):
                    surf.blit(pygame.transform.rotate(self.sprites.edge_shadow(T, 10), 90), (x, y))
                if wall(0, tx + 1, ty):
                    surf.blit(pygame.transform.rotate(self.sprites.edge_shadow(T, 10), -90), (x + T - 10, y))

    def _bake_campfire(self, surf: pygame.Surface) -> None:
        """A long-dead campfire in the middle of the clearing where everyone starts."""
        cx, cy, cw, ch = CLEARING
        c = (int((cx + cw / 2) * T), int((cy + ch / 2) * T))
        pygame.draw.circle(surf, (84, 80, 76), c, 24)                          # grey ash
        pygame.draw.circle(surf, (64, 58, 54), c, 14)
        for k in range(9):                                                          # ring of stones
            a = k * 2 * math.pi / 9
            p = (int(c[0] + math.cos(a) * 24), int(c[1] + math.sin(a) * 24))
            pygame.draw.circle(surf, (96, 92, 88), p, 6)
            pygame.draw.circle(surf, (60, 58, 56), p, 6, 1)
        for k in range(4):                                                          # charred logs
            a = k * math.pi / 4 + 0.3
            pygame.draw.line(surf, (40, 30, 24), (c[0] - math.cos(a) * 15, c[1] - math.sin(a) * 15),
                             (c[0] + math.cos(a) * 15, c[1] + math.sin(a) * 15), 6)
            pygame.draw.line(surf, (70, 56, 44), (c[0] - math.cos(a) * 13, c[1] - math.sin(a) * 13 - 1),
                             (c[0] + math.cos(a) * 13, c[1] + math.sin(a) * 13 - 1), 2)

    def _bake_trees(self, surf: pygame.Surface) -> None:
        """Dead trees grow out of the maze's rock and bramble walls (never a room's own walls), in the
        middle of a wall run so the trunk stands on the wall; bigger where the wall is thick."""
        h = self.maze
        wall = h.is_wall_tile
        for ty in range(1, h.height - 1):
            for tx in range(1, h.width - 1):
                if not wall(0, tx, ty) or self._wall_style(tx, ty) not in ("rock", "bramble"):
                    continue
                run = (wall(0, tx - 1, ty) and wall(0, tx + 1, ty)) or (wall(0, tx, ty - 1) and wall(0, tx, ty + 1))
                if not run or _hash(tx, ty, h.seed + 9) % 9:
                    continue
                thick = all(wall(0, tx + dx, ty + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                size = (100 if thick else 70) + _hash(tx, ty, 11) % 30
                img = self.sprites.dead_tree(size, _hash(tx, ty, 13) % 3)
                surf.blit(img, img.get_rect(center=((tx + 0.5) * T, (ty + 0.5) * T)))

    def _place_haunt(self, surf: pygame.Surface, floor: int, prop) -> None:
        """Maze decoration: skeletons and chains lean on a wall if there is one, the rest lies at a turn."""
        seed = prop.tx * 3 + prop.ty
        rect = pygame.Rect(prop.pixel_rect)
        wall = self.maze.is_wall_tile
        if prop.kind in AGAINST_WALL and any(wall(0, prop.tx + dx, prop.ty + dy)
                                             for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0))):
            self._place_object(surf, 0, prop.kind, prop, shadow=False)
            return
        size = rect.width - (12 if prop.kind == "barrel" else 4)
        img = self.sprites.furniture(prop.kind, size, size, seed)
        if prop.kind != "barrel":
            img = pygame.transform.rotate(img, (seed % 4) * 90)
        surf.blit(img, img.get_rect(center=rect.center))

    # --- the wasteland around the maze ------------------------------------------------------------
    def _with_yard(self, maze_surf: pygame.Surface, floor: int) -> pygame.Surface:
        """Dark rocky ground, scattered boulders and dead trees, a broken fence around it all."""
        m = self.margin
        w, h = self.maze.pixel_size
        big = self._new_surface((w + 2 * m, h + 2 * m))
        for ty in range(-self.yard_tiles, self.maze.height + self.yard_tiles):
            for tx in range(-self.yard_tiles, self.maze.width + self.yard_tiles):
                if not (0 <= tx < self.maze.width and 0 <= ty < self.maze.height):
                    style = "dirt" if _smooth(tx, ty, 21) > 0.6 else "rock"
                    big.blit(self.sprites.ground(style, _hash(tx, ty, 7)), (m + tx * T, m + ty * T))
        rng = random.Random(self.maze.seed + 77)
        for _ in range(26):
            side = rng.randrange(4)
            along = rng.uniform(0, 1)
            depth = rng.uniform(0.25, 0.75) * m
            x = along * big.get_width() if side < 2 else (depth if side == 2 else big.get_width() - depth)
            y = (depth if side == 0 else big.get_height() - depth) if side < 2 else along * big.get_height()
            if rng.random() < 0.4:
                img = self.sprites.dead_tree(rng.randrange(100, 150), rng.randrange(3))
            else:
                img = self.sprites.furniture("rubble_pile", 40, 40, rng.randrange(8))
            big.blit(img, img.get_rect(center=(int(x), int(y))))
        inset, post = 16, (58, 46, 36)                                    # a broken wooden fence
        W, H = big.get_size()
        for x in range(inset, W - inset, 26):
            for y in (inset, H - inset):
                if rng.random() < 0.85:
                    pygame.draw.circle(big, post, (x, y), 4)
                    if rng.random() < 0.8:
                        pygame.draw.line(big, (74, 58, 42), (x, y), (x + 26, y + rng.randint(-2, 2)), 3)
        for y in range(inset, H - inset, 26):
            for x in (inset, W - inset):
                if rng.random() < 0.85:
                    pygame.draw.circle(big, post, (x, y), 4)
                    if rng.random() < 0.8:
                        pygame.draw.line(big, (74, 58, 42), (x, y), (x + rng.randint(-2, 2), y + 26), 3)
        grade(big)
        big.fill((150, 150, 160), special_flags=pygame.BLEND_MULT)          # darker than the maze itself
        big.blit(maze_surf, (m, m))
        return big

    # --- live drawing -----------------------------------------------------------------------------
    def draw_portrait_eyes(self, cam: tuple[int, int], floor: int, target: tuple[float, float], now: float,
                           rooms: frozenset[str] | None = None) -> None:
        """No portraits out here."""

    def draw_potions(self, potions: list[dict], cam: tuple[int, int], now: float) -> None:
        """STATE.potions: glowing bottles that bob a little (drawn under the darkness; the lighting
        cuts a small green glow around each so they can be spotted from afar)."""
        img = self.sprites.potion()
        view = self.screen.get_rect().inflate(60, 60)
        for p in potions:
            x, y = int(p["x"] - cam[0]), int(p["y"] - cam[1])
            if not view.collidepoint(x, y):
                continue
            bob = int(3 * math.sin(now * 2.2 + p["id"]))
            self.screen.blit(self._dot((60, 255, 120), 22, 2), (x - 22, y - 22 + bob),
                             special_flags=pygame.BLEND_RGB_ADD)
            self.screen.blit(img, img.get_rect(center=(x, y + bob)))


def potion_glow_points(potions: list[dict]) -> list[tuple[float, float]]:
    """World positions of the potions (the lighting cuts a small glow around each)."""
    return [(p["x"], p["y"]) for p in potions]


def _smooth(tx: int, ty: int, salt: int, cell: int = 5) -> float:
    """Smooth value noise 0..1 over the tiles (bilinear between random corners every ``cell`` tiles):
    soft-edged patches of gravel instead of hard squares."""
    gx, gy = tx / cell, ty / cell
    x0, y0 = math.floor(gx), math.floor(gy)
    fx, fy = gx - x0, gy - y0

    def corner(x: int, y: int) -> float:
        return (_hash(x, y, salt) % 1000) / 999

    top = corner(x0, y0) * (1 - fx) + corner(x0 + 1, y0) * fx
    bottom = corner(x0, y0 + 1) * (1 - fx) + corner(x0 + 1, y0 + 1) * fx
    return top * (1 - fy) + bottom * fy


def _hash(x: int, y: int, salt: int) -> int:
    """A small stable integer hash (the same picture on every machine for the same seed)."""
    h = (x * 73856093) ^ (y * 19349663) ^ (salt * 83492791)
    return (h ^ (h >> 13)) & 0x7FFFFFFF


# ====================================================================== drifting dust
class Dust:
    """Dust motes drifting through the air (client only). Drawn under the darkness, so they only
    show where a light falls: in your flashlight cone and around the players."""

    def __init__(self, rng: random.Random | None = None, count: int = DUST_COUNT) -> None:
        self.rng = rng or random.Random()
        self.motes = [[self.rng.uniform(0, 1), self.rng.uniform(0, 1), self.rng.uniform(0.4, 1.0),
                       self.rng.uniform(0, 2 * math.pi)] for _ in range(count)]   # (u, v, depth, phase)
        self._img = {k: _dust_mote(k) for k in (1, 2)}

    def draw(self, screen: pygame.Surface, cam: tuple[int, int], now: float) -> None:
        w, h = screen.get_size()
        for u, v, depth, phase in self.motes:
            # world-anchored with a little parallax, slowly drifting with the wind and swirling
            x = (u * (w + 200) - cam[0] * depth + now * 14 * depth + 10 * math.sin(now * 0.7 + phase)) % (w + 200) - 100
            y = (v * (h + 200) - cam[1] * depth + now * 5 * depth + 8 * math.sin(now * 0.5 + phase * 2)) % (h + 200) - 100
            screen.blit(self._img[2 if depth > 0.75 else 1], (int(x), int(y)))


def _dust_mote(r: int) -> pygame.Surface:
    s = pygame.Surface((2 * r + 2, 2 * r + 2), pygame.SRCALPHA)
    pygame.draw.circle(s, (200, 196, 180, 110 if r == 1 else 80), (r + 1, r + 1), r)
    return s


# ====================================================================== lobby previews
@lru_cache(maxsize=8)
def _layout_picture(map_name: str, seed: int) -> pygame.Surface:
    """One pixel per tile of the map's ground floor: walls dark, rooms in muted colours, paths brown."""
    house = MazeMap(seed) if map_name == config.MAP_MAZE else HouseMap(1)
    img = pygame.Surface((house.width, house.height))
    img.fill((14, 12, 12))
    rooms = sorted(r for r in house.rooms if r not in house.hallways)
    for ty in range(house.height):
        for tx in range(house.width):
            tile = house.tiles[0][ty][tx]
            if tile == WALL:
                continue
            room = house.room_ids[0][ty][tx]
            if tile == DOOR or room is None or room in house.hallways:
                color: Color = (112, 92, 66) if map_name == config.MAP_MAZE else (96, 86, 80)
            else:
                k = rooms.index(room) if room in rooms else 0
                color = mix((120, 60, 58), (70, 96, 110), (k * 37 % len(rooms or [1])) / max(1, len(rooms) - 1))
            img.set_at((tx, ty), color)
    return img


def map_preview(map_name: str, seed: int, size: tuple[int, int]) -> pygame.Surface:
    """A small picture of a map for the lobby's Map row (the maze picture is the very maze the
    server will use next: same seed, same generator)."""
    pic = _layout_picture(map_name, seed if map_name == config.MAP_MAZE else 0)
    w, h = size
    scale = min(w / pic.get_width(), h / pic.get_height())
    out = pygame.Surface(size, pygame.SRCALPHA)
    img = pygame.transform.scale(pic, (int(pic.get_width() * scale), int(pic.get_height() * scale)))
    out.blit(img, img.get_rect(center=(w // 2, h // 2)))
    return out

