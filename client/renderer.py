"""Drawing only: house, players, darkness/lighting, HUD, panels (pygame-ce).

No networking and no rules here. main.py passes plain data taken from STATE /
LOBBY / ROUND_END messages. Darkness is a client-only visual: *what* is visible
was already decided by the server (server/visibility.py).

Two floors (v5): each floor is pre-rendered once; main.py says which floor to draw
and only passes players, traps and ripples on that floor.
"""
from __future__ import annotations

import math

import pygame

from common import config
from common.house_map import DOOR, WALL, HouseMap
from client import decor, theme
from client.barriers import countdown_text
from client.lighting import LightPlan
from client.sprites import PORTRAIT_EYES, WALLPAPER, BASEBOARD, Sprites, grade, shade, skull_icon

ME_COLOR = (90, 200, 120)
SURVIVOR_COLOR = (210, 190, 120)
HUNTER_COLOR = (200, 50, 50)
NEUTRAL_COLOR = (170, 170, 190)
TEXT = theme.BONE              # one colour theme everywhere (client/theme.py)
WARN = theme.BLOOD_BRIGHT
GOLD = (236, 196, 120)
RIPPLE_SECONDS = 0.9   # how long a noise ripple animates
RIPPLE_COLORS: dict[str, tuple[int, int, int]] = {
    "step": (210, 210, 230), "door": (210, 150, 90), "breath": (240, 80, 80),
    "portal": (190, 120, 255),
}
PORTAL_SIZE = 56       # portal sprite (px), a little larger than its tile so it glows over the edges
STAIRS_RIPPLE_COLOR = (170, 150, 220)  # muffled noise from the other floor
FACE_HEIGHT = 16       # visible front face of a wall (px) above a room: gives walls thickness
SIDE_ROTATION = {"N": 0, "W": 90, "S": 180, "E": -90}  # canonical sprites have their back at the top
SHORT_SIDE_KINDS = ("bed", "under_bed")  # stand with a short side against the wall
YARD_TILES = 6         # the yard around the house (dead grass, graves, trees) is this many tiles wide
SPOT_LOOKS = {"bathroom_bathtub_1": "bloody_bathtub"}  # hiding spots drawn differently (picture only)
TURN_FREELY = ("skull", "blood_pool", "shattered_glass", "cracked_floor", "handprints", "broken_table")
BLOOD_AFTER_GRADE = ("blood_pool", "blood_smear", "handprints", "wall_blood")  # stays vivid red
FAINT_KINDS = ("blood_pool", "blood_smear", "handprints", "wall_blood", "portrait", "broken_mirror")
SHADOWED_HAUNTS = ("old_coffin", "broken_chair", "broken_table", "skeleton_sitting", "creepy_doll")
PORTAL_PARTICLES = 16
FRONT_DOOR_ROW = 12    # the front door is in the west wall of the entrance hall, rows 12-13
# Outside, in pixels from the house's top-left corner (the yard has negative coordinates):
GRAVES = [(-250, 470, 0), (-190, 452, 1), (-122, 474, 2), (-60, 448, 3), (-236, 782, 1), (-172, 800, 3),
          (-106, 786, 0), (-48, 812, 2), (-204, 930, 2), (-112, 952, 1), (-250, 1080, 3)]
TREES = [((-3.0, 4.0), 300, 0), ((47.0, 25.0), 260, 1), ((14.0, -3.2), 240, 2)]  # (tile x, y), size, seed


class Renderer:
    """Draws the world through a camera that follows the local player.
    v12: ``client.maze_art.MazeRenderer`` is a subclass with its own bake for The Maze."""

    yard_tiles = YARD_TILES        # backgrounds include this many tiles around the map
    sprite_class = Sprites

    def __init__(self, screen: pygame.Surface, house: HouseMap) -> None:
        self.screen = screen
        self.house = house
        self.font = theme.font(19)          # IM FELL English (theme fonts, with a safe fallback)
        self.small = theme.font(16)
        self.mid = theme.font(26)
        self.big = theme.font(54, display=True)   # Creepster: banners and big headings
        self.sprites = self.sprite_class(house.tile_size)
        self.margin = self.yard_tiles * house.tile_size   # backgrounds include the yard around the house
        self.light_plan = LightPlan.build(house)      # windows and fireplaces are baked into the floors
        self.faint: dict[int, list[tuple[pygame.Surface, tuple[int, int]]]] = {}  # blood/portraits seen in the dark
        self.backgrounds = [self._render_house(f) for f in range(house.floors)]
        self._label_cache: dict[str, pygame.Surface] = {}
        self._vignette: pygame.Surface | None = None
        self._wash: pygame.Surface | None = None   # reused by draw_tint
        self._dots: dict[tuple, pygame.Surface] = {}  # small additive glows (particles, eyes)

    # --- static house (baked once per floor) -------------------------------------------------
    def _new_surface(self, size: tuple[int, int]) -> pygame.Surface:
        return pygame.Surface(size).convert() if pygame.display.get_surface() else pygame.Surface(size)

    def _render_house(self, floor: int) -> pygame.Surface:
        """Bake one floor: textured floors, thick walls, shadows, rugs, furniture, props and the haunted
        decoration; colour-grade it; then put it in the middle of the yard."""
        surf = self._new_surface(self.house.pixel_size)
        self._bake_tiles(surf, floor)
        self._bake_wall_edges(surf, floor)
        for stairs in self.house.stairs_on(floor):
            side = self._landing_side(stairs)
            along, depth = self._along_depth(stairs.tw, stairs.th, side)
            img = self.sprites.stairs(along, depth, going_up=floor == stairs.floors[0])
            self._place(surf, img, pygame.Rect(stairs.pixel_rect), side)
        props = decor.props_on(floor)
        haunts = decor.haunts_on(floor)
        for prop in props:  # rugs lie flat under everything
            if prop.kind == "rug":
                self._place_object(surf, floor, prop.kind, prop, shadow=False)
        for prop in haunts:  # cracks and glass lie on the floor too
            if prop.kind in decor.FLAT_KINDS and prop.kind not in BLOOD_AFTER_GRADE:
                self._place_haunt(surf, floor, prop)
        t = self.house.tile_size
        for i, hole in enumerate(h for h in self.house.holes.values() if h.floor == floor):  # v10 broken floor
            img = self.sprites.hole(t + 14, i)
            surf.blit(img, (hole.tx * t - 7, hole.ty * t - 7))
        things = [s for s in self.house.spots if s.floor == floor] + [p for p in props if p.kind != "rug"]
        objects = [p for p in haunts if p.kind in decor.OBJECT_KINDS]
        for thing in things + [p for p in objects if p.kind in SHADOWED_HAUNTS]:  # soft shadows first
            if thing.kind not in ("curtain",):
                x, y, w, h = thing.pixel_rect
                surf.blit(self.sprites.soft_shadow(w - 8, h - 8), (x + 4 - 10 + 5, y + 4 - 10 + 7))
        for thing in things:
            self._place_object(surf, floor, SPOT_LOOKS.get(getattr(thing, "id", ""), thing.kind), thing, shadow=False)
        for prop in objects:
            self._place_haunt(surf, floor, prop)
        for prop in haunts:  # portraits and mirrors on the walls, cobwebs in the corners
            if prop.kind in decor.WALL_KINDS and prop.kind not in BLOOD_AFTER_GRADE:
                self._place_haunt(surf, floor, prop)
            elif prop.kind in decor.CORNER_KINDS:
                self._place_haunt(surf, floor, prop)
        t = self.house.tile_size
        for w in self.light_plan.windows.get(floor, []):  # client-only windows (moonlight: lighting.py)
            surf.blit(self.sprites.furniture("window_n" if w.inward == 1 else "window_s", t, t, w.tx), (w.tx * t, w.ty * t))
        for fx, fy in self.light_plan.fireplaces.get(floor, []):
            surf.blit(self.sprites.furniture("fireplace", 2 * t, t, fx), (fx * t, fy * t))
        grade(surf)  # cold blue-grey look
        for prop in haunts:  # blood after grading, so it stays red
            if prop.kind in BLOOD_AFTER_GRADE:
                self._place_haunt(surf, floor, prop)
        self.faint[floor] = self._faint_layer(floor, [p for p in haunts if p.kind in FAINT_KINDS], surf.get_size())
        return self._with_yard(surf, floor)

    def _faint_layer(self, floor: int, props: list, size: tuple[int, int]) -> list[tuple[pygame.Surface, tuple[int, int]]]:
        """Blood and pictures drawn alone on a see-through layer, cut into one small image each
        (only the prop, not the floor under it)."""
        layer = pygame.Surface(size, pygame.SRCALPHA)
        for p in props:
            self._place_haunt(layer, floor, p)
        out = []
        for p in props:
            rect = pygame.Rect(p.pixel_rect).inflate(8, 8).clip(layer.get_rect())
            out.append((layer.subsurface(rect).copy(), rect.topleft))
        return out

    def draw_faint(self, cam: tuple[int, int], floor: int, alpha: int) -> None:
        """Blood and haunted pictures stay faintly visible in the dark (drawn over the darkness)."""
        view = self.screen.get_rect()
        for img, (x, y) in self.faint.get(floor, []):
            rect = img.get_rect(topleft=(x - cam[0], y - cam[1]))
            if rect.colliderect(view):
                img.set_alpha(alpha)
                self.screen.blit(img, rect)

    def _place_haunt(self, surf: pygame.Surface, floor: int, prop) -> None:
        """Haunted decoration: wall pieces fill their wall tile, cobwebs turn into their corner,
        loose things on the floor get a fixed random turn, the rest stands against its wall."""
        t = self.house.tile_size
        seed = prop.tx * 3 + prop.ty
        if prop.kind in decor.WALL_KINDS:
            surf.blit(self.sprites.furniture(prop.kind, t, t, seed), (prop.tx * t, prop.ty * t))
        elif prop.kind in decor.CORNER_KINDS:
            w = self.house.is_wall_tile
            left, up = w(floor, prop.tx - 1, prop.ty), w(floor, prop.tx, prop.ty - 1)
            angle = 0 if left and up else (-90 if up else (90 if left else 180))
            img = pygame.transform.rotate(self.sprites.furniture(prop.kind, t, t, seed), angle)
            surf.blit(img, (prop.tx * t, prop.ty * t))
        elif prop.kind in TURN_FREELY:
            rect = pygame.Rect(prop.pixel_rect)
            img = self.sprites.furniture(prop.kind, rect.width - 4, rect.height - 4, seed)
            img = pygame.transform.rotate(img, (seed % 4) * 90)
            surf.blit(img, img.get_rect(center=rect.center))
        else:
            self._place_object(surf, floor, prop.kind, prop, shadow=False)

    # --- the yard around the house -------------------------------------------------------------
    def _with_yard(self, house_surf: pygame.Surface, floor: int) -> pygame.Surface:
        """The baked floor in the middle of a dead garden: grass, a path to the front door, graves,
        dead trees and an iron fence. Upstairs the garden is far below: darker."""
        m, t = self.margin, self.house.tile_size
        w, h = self.house.pixel_size
        big = self._new_surface((w + 2 * m, h + 2 * m))
        for ty in range(-YARD_TILES, self.house.height + YARD_TILES):
            for tx in range(-YARD_TILES, self.house.width + YARD_TILES):
                if not (0 <= tx < self.house.width and 0 <= ty < self.house.height):
                    big.blit(self.sprites.grass_tile((tx * 7 + ty * 13) % 4), (m + tx * t, m + ty * t))
        door_y = m + FRONT_DOOR_ROW * t
        pygame.draw.rect(big, (78, 68, 56), (0, door_y + 6, m, t * 2 - 12))              # the path...
        for x in range(8, m, 30):                                                         # ...of flagstones
            pygame.draw.rect(big, (98, 92, 86), (x, door_y + 12 + (x // 30 % 2) * 6, 24, t * 2 - 30), border_radius=4)
        for gx, gy, v in GRAVES:
            img = self.sprites.gravestone(v)
            big.blit(img, img.get_rect(center=(m + gx, m + gy)))
        for (tx, ty), size, seed in TREES:
            img = self.sprites.dead_tree(size, seed)
            big.blit(img, img.get_rect(center=(m + int(tx * t), m + int(ty * t))))
        self._bake_fence(big)
        grade(big)
        if floor > 0:  # seen from upstairs: the garden is far below
            big.fill((120, 124, 140), special_flags=pygame.BLEND_MULT)
            pygame.draw.rect(big, (30, 26, 28), (m - 10, m - 10, w + 20, h + 20), 10)      # roof eaves
        big.blit(house_surf, (m, m))
        if floor == 0:
            self._bake_front_door(big)
        return big

    def _bake_fence(self, surf: pygame.Surface) -> None:
        """Rusty spiked iron fence around the garden."""
        w, h = surf.get_size()
        inset = 14
        pygame.draw.rect(surf, (40, 36, 38), (inset, inset, w - 2 * inset, h - 2 * inset), 3)
        for x in range(inset, w - inset, 22):
            for y in (inset, h - inset):
                pygame.draw.circle(surf, (58, 50, 50), (x, y), 3)
        for y in range(inset, h - inset, 22):
            for x in (inset, w - inset):
                pygame.draw.circle(surf, (58, 50, 50), (x, y), 3)

    def _bake_front_door(self, surf: pygame.Surface) -> None:
        """A heavy double front door in the west wall of the entrance hall, with steps outside."""
        m, t = self.margin, self.house.tile_size
        y = m + (FRONT_DOOR_ROW) * t
        pygame.draw.rect(surf, (90, 86, 80), (m - 22, y - 2, 22, 2 * t + 4))           # stone steps
        pygame.draw.rect(surf, (70, 66, 62), (m - 12, y + 4, 12, 2 * t - 8))
        door = pygame.Rect(m + 4, y + 2, 26, 2 * t - 4)
        pygame.draw.rect(surf, (58, 36, 26), door)
        for k in range(1, 4):                                                              # planks
            pygame.draw.line(surf, (36, 22, 16), (door.x + k * 6, door.y + 2), (door.x + k * 6, door.bottom - 2), 1)
        pygame.draw.line(surf, (20, 12, 10), (door.x, door.centery), (door.right, door.centery), 2)
        pygame.draw.rect(surf, (24, 16, 12), door, 2)
        for dy in (-12, 12):                                                               # iron rings
            pygame.draw.circle(surf, (150, 130, 80), (door.x + 6, door.centery + dy), 4, 1)

    def _bake_tiles(self, surf: pygame.Surface, floor: int) -> None:
        t = self.house.tile_size
        for ty in range(self.house.height):
            for tx in range(self.house.width):
                pos = (tx * t, ty * t)
                tile = self.house.tiles[floor][ty][tx]
                if tile == WALL:
                    surf.blit(self.sprites.wall_top(tx * 7 + ty * 3), pos)
                elif tile == DOOR:
                    room = self._door_room(floor, tx, ty)
                    surf.blit(self.sprites.floor_tile(room, tx + ty), pos)
                    pygame.draw.rect(surf, (58, 42, 30), (*pos, t, t), 3)  # door frame / threshold
                else:
                    room = self.house.room_ids[floor][ty][tx] or "hallway"
                    surf.blit(self.sprites.floor_tile(room, (tx * 31 + ty * 17) % 4), pos)

    def _bake_wall_edges(self, surf: pygame.Surface, floor: int) -> None:
        """Walls get a lit front face + baseboard above rooms; floors get soft shadows along walls."""
        h, t = self.house, self.house.tile_size
        for ty in range(h.height):
            for tx in range(h.width):
                x, y = tx * t, ty * t
                if h.tiles[floor][ty][tx] == WALL:
                    below = ty + 1 < h.height and h.tiles[floor][ty + 1][tx] != WALL
                    if below:  # the wall's front face, seen from the room below
                        room = h.room_ids[floor][ty + 1][tx] or self._door_room(floor, tx, ty + 1)
                        paper = WALLPAPER.get(room, (90, 84, 78))
                        face = pygame.Rect(x, y + t - FACE_HEIGHT, t, FACE_HEIGHT)
                        for i in range(FACE_HEIGHT):  # light from above: darker toward the floor
                            pygame.draw.line(surf, shade(paper, 0.95 - 0.35 * i / FACE_HEIGHT),
                                             (face.x, face.y + i), (face.right - 1, face.y + i))
                        pygame.draw.rect(surf, BASEBOARD, (x, y + t - 4, t, 4))
                        pygame.draw.line(surf, (12, 10, 12), (x, face.y), (face.right, face.y), 2)  # dark top edge
                    for nx, ny, line in ((tx - 1, ty, ((x, y), (x, y + t))), (tx + 1, ty, ((x + t - 1, y), (x + t - 1, y + t))),
                                         (tx, ty - 1, ((x, y), (x + t, y)))):
                        if 0 <= nx < h.width and 0 <= ny < h.height and h.tiles[floor][ny][nx] != WALL:
                            pygame.draw.line(surf, (54, 50, 56), *line, 2)  # rim where the wall top ends
                    continue
                if h.is_wall_tile(floor, tx, ty - 1):
                    surf.blit(self.sprites.edge_shadow(t, 12), (x, y))
                if h.is_wall_tile(floor, tx - 1, ty):
                    surf.blit(pygame.transform.rotate(self.sprites.edge_shadow(t, 10), 90), (x, y))
                    pygame.draw.rect(surf, BASEBOARD, (x, y, 3, t))
                if h.is_wall_tile(floor, tx + 1, ty):
                    surf.blit(pygame.transform.rotate(self.sprites.edge_shadow(t, 10), -90), (x + t - 10, y))
                    pygame.draw.rect(surf, BASEBOARD, (x + t - 3, y, 3, t))
                if h.is_wall_tile(floor, tx, ty + 1):
                    pygame.draw.line(surf, (20, 18, 20), (x, y + t - 1), (x + t, y + t - 1), 2)

    def _door_room(self, floor: int, tx: int, ty: int) -> str:
        door = self.house.door_of_tile.get((floor, tx, ty))
        return door.rooms[0] if door else "hallway"

    def _wall_side(self, floor: int, kind: str, tx: int, ty: int, tw: int, th: int) -> str:
        """The side of a tile rectangle that stands against a wall (N/S/W/E); N if free-standing."""
        w = self.house.is_wall_tile
        counts = {"N": sum(w(floor, x, ty - 1) for x in range(tx, tx + tw)),
                  "S": sum(w(floor, x, ty + th) for x in range(tx, tx + tw)),
                  "W": sum(w(floor, tx - 1, y) for y in range(ty, ty + th)),
                  "E": sum(w(floor, tx + tw, y) for y in range(ty, ty + th))}
        if kind in SHORT_SIDE_KINDS and tw != th:  # a bed's head goes against a short wall
            counts = {k: v for k, v in counts.items() if (k in "NS") == (tw < th)}
        best = max(counts, key=lambda k: counts[k])
        return best if counts[best] > 0 else "N"

    def _landing_side(self, stairs) -> str:
        lx, ly = stairs.landing
        if ly < stairs.ty:
            return "N"
        if ly >= stairs.ty + stairs.th:
            return "S"
        return "W" if lx < stairs.tx else "E"

    @staticmethod
    def _along_depth(tw: int, th: int, side: str, tile: int = config.TILE_SIZE) -> tuple[int, int]:
        """Canonical sprite size: along the wall x away from it."""
        return (tw * tile, th * tile) if side in "NS" else (th * tile, tw * tile)

    @staticmethod
    def _place(surf: pygame.Surface, sprite: pygame.Surface, rect: pygame.Rect, side: str) -> None:
        """Blit a canonical sprite rotated so its back is against ``side``, centred in ``rect``."""
        angle = SIDE_ROTATION[side]
        img = pygame.transform.rotate(sprite, angle) if angle else sprite
        surf.blit(img, img.get_rect(center=rect.center))

    def _place_object(self, surf: pygame.Surface, floor: int, kind: str, thing, shadow: bool) -> None:
        side = self._wall_side(floor, kind, thing.tx, thing.ty, thing.tw, thing.th)
        rect = pygame.Rect(thing.pixel_rect)
        inset = 0 if kind in ("rug", "curtain") else 4
        along, depth = self._along_depth(thing.tw, thing.th, side)
        img = self.sprites.furniture(kind, along - inset, depth - inset, seed=thing.tx * 3 + thing.ty)
        self._place(surf, img, rect, side)

    def camera_offset(self, focus: tuple[float, float]) -> tuple[int, int]:
        """Top-left world coordinate of the screen, centred on ``focus`` and clamped to the map plus its yard."""
        w, h = self.house.pixel_size
        sw, sh = self.screen.get_size()
        m = self.margin
        x = min(max(focus[0] - sw / 2, -m), max(w + m - sw, -m))
        y = min(max(focus[1] - sh / 2, -m), max(h + m - sh, -m))
        return int(x), int(y)

    # --- world ------------------------------------------------------------------------
    def draw_house(self, cam: tuple[int, int], inspected: list[str], floor: int = 0) -> None:
        """One floor's background plus red crosses on spots the Hunter already inspected this visit."""
        bg = self.backgrounds[floor]
        pos = (-cam[0] - self.margin, -cam[1] - self.margin)
        if not bg.get_rect(topleft=pos).contains(self.screen.get_rect()):
            self.screen.fill((0, 0, 0))  # only when the picture doesn't cover the whole window
        self.screen.blit(bg, pos)
        for spot_id in inspected:
            spot = self.house.spot_by_id(spot_id)
            if spot and spot.floor == floor:
                r = pygame.Rect(spot.pixel_rect).move(-cam[0], -cam[1]).inflate(-14, -14)
                pygame.draw.line(self.screen, WARN, r.topleft, r.bottomright, 3)
                pygame.draw.line(self.screen, WARN, r.topright, r.bottomleft, 3)

    def door_rect(self, door) -> pygame.Rect:
        """Pixel rectangle covering all tiles of a door."""
        t = self.house.tile_size
        xs, ys = [tx for tx, _ in door.tiles], [ty for _, ty in door.tiles]
        return pygame.Rect(min(xs) * t, min(ys) * t, (max(xs) - min(xs) + 1) * t, (max(ys) - min(ys) + 1) * t)

    def draw_doors(self, open_ids: set[str], locked: list[dict], cam: tuple[int, int], floor: int = 0) -> None:
        """Wooden doors on ``floor``: open (``open_ids``), closed, or locked (iron bars).

        Open/closed is only a picture (doors never block movement in the rules); locked comes
        from STATE.locked_doors.
        """
        locked_left = {e["id"]: e.get("left", 0) for e in locked}
        view = self.screen.get_rect().move(cam)
        for door in self.house.doors.values():
            if door.floor != floor:
                continue
            rect = self.door_rect(door)
            if not rect.colliderect(view):
                continue
            state = "locked" if door.id in locked_left else ("open" if door.id in open_ids else "closed")
            vertical = rect.height > rect.width
            img = self.sprites.door(max(rect.size), min(rect.size), state)
            if vertical:
                img = self.sprites.rotated(img, ("door", max(rect.size), state), 90)
            self.screen.blit(img, img.get_rect(center=rect.move(-cam[0], -cam[1]).center))

    def draw_locked_labels(self, locked: list[dict], cam: tuple[int, int], floor: int = 0) -> None:
        """"LOCKED Ns" above locked doors on ``floor`` (drawn above the darkness so it stays readable)."""
        for entry in locked:
            door = self.house.doors.get(entry["id"])
            if door is None or door.floor != floor:
                continue
            cx, cy = door.center
            self._text_box(f"LOCKED {entry.get('left', 0):.0f}s", (int(cx - cam[0]), int(cy - cam[1]) - 30),
                           self.small, WARN, "center")

    def draw_room_barriers(self, doors: list[tuple], cam: tuple[int, int], now: float) -> None:
        """v11, Hunter only: a faint pulsing red barrier with crossed chains on each door of a room
        that is shut to him. ``doors`` = (door, seconds left); the numbers: ``draw_barrier_countdowns``."""
        view = self.screen.get_rect().move(cam)
        pulse = 0.5 + 0.5 * math.sin(now * 4.0)
        for door, left in doors:
            rect = self.door_rect(door)
            if not rect.colliderect(view.inflate(80, 80)):
                continue
            screen_rect = rect.move(-cam[0], -cam[1])
            glow = self._barrier_glow(rect.size)
            glow.set_alpha(int(110 + 80 * pulse))
            self.screen.blit(glow, glow.get_rect(center=screen_rect.center))
            self._draw_chains(screen_rect)

    def draw_barrier_countdowns(self, doors: list[tuple], cam: tuple[int, int]) -> None:
        """v11: the countdown (10, 9, 8 ...) over each shut door, drawn last so the room-name
        banner that appears when the Hunter steps out never hides it."""
        font = self.__dict__.setdefault("_count_font", theme.font(24, display=True))
        for door, left in doors:
            screen_rect = self.door_rect(door).move(-cam[0], -cam[1])
            cx, cy = screen_rect.center
            y = screen_rect.top - 24 if screen_rect.width >= screen_rect.height else cy - 44
            badge = pygame.Surface((38, 38), pygame.SRCALPHA)
            pygame.draw.circle(badge, (14, 6, 8, 215), (19, 19), 18)
            pygame.draw.circle(badge, (*theme.BLOOD_BRIGHT, 255), (19, 19), 18, 2)
            self.screen.blit(badge, badge.get_rect(center=(cx, y)))
            text = font.render(countdown_text(left), True, (255, 120, 105))
            self.screen.blit(text, text.get_rect(center=(cx, y + 1)))

    def _barrier_glow(self, size: tuple[int, int]) -> pygame.Surface:
        """Soft red glow a little larger than the doorway (cached per door size)."""
        cache = self.__dict__.setdefault("_glows", {})
        if size not in cache:
            pad = 14
            surf = pygame.Surface((size[0] + 2 * pad, size[1] + 2 * pad), pygame.SRCALPHA)
            for i in range(pad, 0, -2):                     # outer rings fainter
                a = int(70 * (1 - i / pad)) + 10
                pygame.draw.rect(surf, (200, 20, 25, a), surf.get_rect().inflate(-2 * (pad - i), -2 * (pad - i)),
                                 border_radius=8)
            pygame.draw.rect(surf, (230, 40, 40, 120), pygame.Rect(pad, pad, *size), border_radius=4)
            cache[size] = surf
        return cache[size]

    def _draw_chains(self, rect: pygame.Rect) -> None:
        """Two crossed chains of small dark iron links across the doorway."""
        inner = rect.inflate(-6, -6)
        for (x0, y0), (x1, y1) in ((inner.topleft, inner.bottomright), (inner.bottomleft, inner.topright)):
            length = math.hypot(x1 - x0, y1 - y0)
            links = max(4, int(length / 9))
            for i in range(links + 1):
                f = i / links
                x, y = x0 + (x1 - x0) * f, y0 + (y1 - y0) * f
                link = pygame.Rect(0, 0, 9, 6) if i % 2 == 0 else pygame.Rect(0, 0, 6, 9)
                link.center = (int(x), int(y))
                pygame.draw.ellipse(self.screen, (25, 18, 18), link.inflate(2, 2), 0)
                pygame.draw.ellipse(self.screen, (150, 120, 115), link, 2)

    def draw_traps(self, traps: list[dict], cam: tuple[int, int]) -> None:
        """Own traps (or all traps for spectators) as small spiked circles."""
        for trap in traps:
            x, y = int(trap["x"] - cam[0]), int(trap["y"] - cam[1])
            pygame.draw.circle(self.screen, (150, 30, 30), (x, y), 9, 2)
            for a in range(0, 360, 60):
                dx, dy = math.cos(math.radians(a)) * 12, math.sin(math.radians(a)) * 12
                pygame.draw.line(self.screen, (150, 30, 30), (x, y), (x + dx, y + dy), 2)

    def draw_players(self, players: list[dict], positions: dict[int, tuple[float, float]],
                     my_id: int | None, cam: tuple[int, int],
                     anim: dict[int, tuple[float, int]] | None = None) -> None:
        """Top-down characters with names. ``anim`` = id -> (facing angle, walk frame 0..4).

        Hidden players (only sent to themselves and spectators) are drawn see-through.
        """
        r = int(config.PLAYER_RADIUS)
        anim = anim or {}
        for p in players:
            x, y = positions.get(p["id"], (p["x"], p["y"]))
            sx, sy = int(x - cam[0]), int(y - cam[1])
            if p.get("role") == "SPECTATOR":  # a ghost: pale, see-through, with a wavy tail
                self._draw_ghost(sx, sy, r)
            else:
                look = "hunter" if p.get("role") == "HUNTER" else ("me" if p["id"] == my_id else "survivor")
                angle, frame = anim.get(p["id"], (p.get("aim", 0.0), 0))
                if p.get("role") == "HUNTER" and "aim" in p:
                    angle = p["aim"]  # the Hunter always faces where the flashlight points
                img = self.sprites.character(look, 0 if p.get("hidden") else frame, angle)
                if p.get("teleporting"):  # v6: being pulled into a portal: swirl around them, fading
                    swirl = self.sprites.portal(PORTAL_SIZE + 16, int(pygame.time.get_ticks() / 60))
                    self.screen.blit(swirl, swirl.get_rect(center=(sx, sy)))
                if p.get("hidden") or p.get("teleporting"):
                    img = img.copy()
                    img.set_alpha(110)
                if p.get("fallen"):  # v10: sunk into the hole up to the chest: smaller, darker, below the edge
                    img = self._sunk(img)
                    self.screen.blit(img, img.get_rect(center=(sx, sy + 4)))
                else:
                    self.screen.blit(img, img.get_rect(center=(sx, sy)))
                if look == "hunter":  # the eyes glow red in the dark
                    ex, ey = sx + int(math.cos(angle) * 9), sy + int(math.sin(angle) * 9)
                    glow = self._dot((255, 30, 20), 10, 2)
                    self.screen.blit(glow, (ex - 10, ey - 10), special_flags=pygame.BLEND_RGB_ADD)
            label = p["name"] + (" (you)" if p["id"] == my_id else "") + (" (hidden)" if p.get("hidden") else "") + \
                ("" if p.get("connected", True) else " (offline)")
            name = self.font.render(label, True, TEXT)
            self.screen.blit(name, name.get_rect(midbottom=(sx, sy - r - 4)))

    @staticmethod
    def _sunk(img: pygame.Surface) -> pygame.Surface:
        """A character lying in a hole (v10): 70 % size, darkened, the lower part cut off by the edge."""
        w, h = img.get_size()
        small = pygame.transform.smoothscale(img, (int(w * 0.7), int(h * 0.7)))
        small.fill((120, 110, 110, 255), special_flags=pygame.BLEND_RGBA_MULT)
        cut = small.get_height() * 2 // 3
        return small.subsurface((0, 0, small.get_width(), cut)).copy()

    def draw_climb_bar(self, presses: int, needed: int, since_press: float) -> None:
        """v10: 'Press SPACE to climb out' with one pip per press (they fade if you wait too long)."""
        cx, y = self.screen.get_width() // 2, self.screen.get_height() - 150
        self._text_box("You fell through the floor!  Press SPACE to climb out", (cx, y - 30), self.font,
                       WARN, "center")
        gap, size = 14, 34
        x0 = cx - (needed * size + (needed - 1) * gap) // 2
        stale = since_press > config.CLIMB_PRESS_GAP          # too slow: the server starts again at 1
        for i in range(needed):
            rect = pygame.Rect(x0 + i * (size + gap), y, size, size)
            filled = i < presses and not stale
            pygame.draw.rect(self.screen, theme.BLOOD_BRIGHT if filled else (30, 14, 16), rect, border_radius=6)
            pygame.draw.rect(self.screen, theme.BONE if filled else theme.BLOOD, rect, 2, border_radius=6)

    def draw_portals(self, cam: tuple[int, int], floor: int, now: float) -> None:
        """The portals on ``floor`` (part of the map: everyone, the Hunter too, sees them), slowly turning."""
        view = self.screen.get_rect().inflate(PORTAL_SIZE, PORTAL_SIZE)
        for i, portal in enumerate(self.house.portals.values()):
            if portal.floor != floor:
                continue
            x, y = int(portal.center[0] - cam[0]), int(portal.center[1] - cam[1])
            if view.collidepoint(x, y):
                img = self.sprites.portal(PORTAL_SIZE, int(now * 8) + i * 3)
                self.screen.blit(img, img.get_rect(center=(x, y)))
                self._portal_particles(x, y, now + i * 0.37)

    def _portal_particles(self, x: int, y: int, now: float) -> None:
        """Purple and green sparks spiralling into the portal (positions follow from the time: no state)."""
        reach = PORTAL_SIZE * 0.75
        for k in range(PORTAL_PARTICLES):
            t = (now * 0.45 + k / PORTAL_PARTICLES) % 1.0        # 0 = just appeared outside, 1 = swallowed
            ang = k * 2.399 + t * 5.0 + now * 0.3
            r = reach * (1.0 - t)
            level = math.sin(math.pi * t)                       # fade in, then out
            color = (170, 80, 255) if k % 2 else (80, 255, 150)
            dot = self._dot(color, 5, round(level * 3))
            self.screen.blit(dot, dot.get_rect(center=(int(x + math.cos(ang) * r), int(y + math.sin(ang) * r))),
                             special_flags=pygame.BLEND_RGB_ADD)

    def _dot(self, color: tuple[int, int, int], radius: int, level: int) -> pygame.Surface:
        """Small soft glow for additive blending (black = no change); ``level`` 0..3 = brightness."""
        key = (color, radius, level)
        if key not in self._dots:
            surf = pygame.Surface((radius * 2, radius * 2))
            for i in range(radius, 0, -1):
                f = (1 - i / radius) ** 0.8 * level / 3
                pygame.draw.circle(surf, tuple(int(c * f) for c in color), (radius, radius), i)
            self._dots[key] = surf
        return self._dots[key]

    # --- haunted extras drawn every frame ----------------------------------------------------
    def draw_portrait_eyes(self, cam: tuple[int, int], floor: int, target: tuple[float, float], now: float,
                           rooms: frozenset[str] | None = None) -> None:
        """The portraits' eyes turn toward ``target`` (you) and glow faintly red, stronger when you are close.
        Drawn above the darkness: you see them watching you from the dark. v14: with ``rooms`` (house fog),
        only the portraits of those rooms."""
        t = self.house.tile_size
        view = self.screen.get_rect().inflate(40, 40)
        for i, prop in enumerate(decor.portraits_on(floor)):
            if rooms is not None and prop.room_id not in rooms:
                continue
            ox, oy = prop.tx * t - cam[0], prop.ty * t - cam[1]
            if not view.collidepoint(ox + t // 2, oy + t // 2):
                continue
            for ex, ey in PORTRAIT_EYES:
                wx, wy = prop.tx * t + ex, prop.ty * t + ey
                dx, dy = target[0] - wx, target[1] - wy
                dist = math.hypot(dx, dy) or 1.0
                px, py = int(ox + ex + dx / dist * 1.6), int(oy + ey + dy / dist * 1.6)
                close = max(0.0, 1.0 - dist / 700)
                pulse = 0.75 + 0.25 * math.sin(now * 2.3 + i)
                self.screen.blit(self._dot((255, 40, 30), 6, max(1, round(3 * close * pulse))),
                                 (px - 6, py - 6), special_flags=pygame.BLEND_RGB_ADD)
                pygame.draw.circle(self.screen, (170, 20, 20), (px, py), 1)

    def draw_blood(self, decals: list[tuple[float, float, int]], cam: tuple[int, int]) -> None:
        """Blood where someone was caught this round (world x, y, variant), on the floor under the darkness."""
        for x, y, v in decals:
            img = self.sprites.blood_splat(84, v)
            self.screen.blit(img, img.get_rect(center=(int(x - cam[0]), int(y - cam[1]))))

    def draw_screen_blood(self, strength: float) -> None:
        """Blood sprayed over the screen (victim and Hunter at a catch), fading out."""
        if strength <= 0.01:
            return
        img = self.sprites.screen_blood(*self.screen.get_size())
        img.set_alpha(int(255 * min(1.0, strength)))
        self.screen.blit(img, (0, 0))

    def draw_ripples(self, ripples: list[tuple[float, dict]], cam: tuple[int, int]) -> None:
        """Noise ripples (drawn on top of the darkness: sound goes through walls).

        ``ripples`` = (age in seconds, noise dict from STATE.noises).
        """
        for age, n in ripples:
            frac = min(1.0, age / RIPPLE_SECONDS)
            color = STAIRS_RIPPLE_COLOR if n.get("via_stairs") else \
                RIPPLE_COLORS.get(n.get("kind", "step"), RIPPLE_COLORS["step"])
            max_r = 18 + 70 * n.get("strength", 0.5)
            sx, sy = int(n["x"] - cam[0]), int(n["y"] - cam[1])
            for ring in (0.0, 0.35):  # two rings, the second one a little behind
                f = frac - ring
                if f <= 0:
                    continue
                r = int(4 + max_r * f)
                alpha = int(220 * (1 - f) * (0.4 + 0.6 * n.get("strength", 0.5)))
                surf = pygame.Surface((r * 2 + 4, r * 2 + 4), pygame.SRCALPHA)
                pygame.draw.circle(surf, (*color, max(0, alpha)), (r + 2, r + 2), r, 2)
                self.screen.blit(surf, (sx - r - 2, sy - r - 2))

    def _vignette_sprite(self) -> pygame.Surface:
        """Red screen-edge vignette (alpha grows toward the edges), built small and scaled up once."""
        if self._vignette is None:
            w, h = 160, 90
            small = pygame.Surface((w, h), pygame.SRCALPHA)
            for y in range(h):
                for x in range(w):
                    d = math.hypot((x - w / 2) / (w / 2), (y - h / 2) / (h / 2)) / math.sqrt(2)
                    a = max(0.0, min(1.0, (d - 0.3) / 0.7)) ** 1.6
                    small.set_at((x, y), (150, 0, 0, int(255 * a)))
            self._vignette = pygame.transform.smoothscale(small, self.screen.get_size())
        return self._vignette

    def draw_vignette(self, strength: float) -> None:
        """Danger vignette: 0 = invisible, 1 = thick pulsing red edges."""
        if strength <= 0.01:
            return
        sprite = self._vignette_sprite()
        sprite.set_alpha(int(255 * min(1.0, strength)))
        self.screen.blit(sprite, (0, 0))

    def _draw_ghost(self, sx: int, sy: int, r: int) -> None:
        """Translucent ghost body (eliminated players, visible only to other ghosts)."""
        w, h = r * 2 + 4, r * 3 + 4
        surf = pygame.Surface((w, h), pygame.SRCALPHA)
        body = (190, 215, 255, 120)
        pygame.draw.circle(surf, body, (w // 2, r + 2), r)
        pygame.draw.rect(surf, body, (2, r + 2, r * 2, r))
        for i in range(3):  # wavy bottom edge
            pygame.draw.circle(surf, body, (2 + r // 3 + i * (2 * r // 3), 2 * r + 2), r // 3)
        pygame.draw.circle(surf, (20, 20, 40, 200), (w // 2 - r // 3, r), 2)
        pygame.draw.circle(surf, (20, 20, 40, 200), (w // 2 + r // 3, r), 2)
        self.screen.blit(surf, (sx - w // 2, sy - r - 2))

    def draw_room_label(self, title: str, subtitle: str, alpha: float) -> None:
        """Room name shown for a moment after entering a room (fades in and out)."""
        if alpha <= 0.01:
            return
        key = f"room:{title}:{subtitle}"
        if key not in self._label_cache:
            big = self.mid.render(title.upper(), True, (225, 228, 236))
            small = self.small.render(subtitle, True, (160, 168, 186))
            w, h = max(big.get_width(), small.get_width()) + 40, big.get_height() + small.get_height() + 18
            surf = pygame.Surface((w, h), pygame.SRCALPHA)
            surf.fill((6, 8, 14, 150))
            pygame.draw.line(surf, (140, 150, 175, 200), (14, h - 6), (w - 14, h - 6))
            surf.blit(big, big.get_rect(midtop=(w // 2, 6)))
            surf.blit(small, small.get_rect(midtop=(w // 2, 8 + big.get_height())))
            self._label_cache[key] = surf
        surf = self._label_cache[key]
        surf.set_alpha(int(255 * min(1.0, alpha)))
        self.screen.blit(surf, surf.get_rect(midtop=(self.screen.get_width() // 2, 140)))

    # --- HUD (styled by client/theme.py; the round HUD itself is client/hud.py) ---------------------
    def _text_box(self, text: str, pos: tuple[int, int], font: pygame.font.Font,
                  color: tuple[int, int, int] = TEXT, anchor: str = "topleft") -> pygame.Rect:
        """Text on a small dark plate with a blood-red accent on the left."""
        surf = font.render(text, True, color)
        rect = surf.get_rect(**{anchor: pos})
        bg = pygame.Surface((rect.width + 16, rect.height + 8), pygame.SRCALPHA)
        bg.fill((12, 8, 10, 200))
        pygame.draw.rect(bg, (*theme.BLOOD, 255), (0, 0, 3, bg.get_height()))
        self.screen.blit(bg, (rect.x - 8, rect.y - 4))
        self.screen.blit(surf, rect)
        return rect

    def draw_events(self, events: list[tuple[str, tuple[int, int, int]]], top: int) -> None:
        """Recent events / notices in the top-right corner, from ``top`` down."""
        y = top
        for text, color in events:
            rect = self._text_box(text, (self.screen.get_width() - 18, y), self.font, color, "topright")
            y = rect.bottom + 10

    def draw_caught_toasts(self, toasts: list[tuple[str, float]], y: int = 190) -> None:
        """Big "Sam was caught!" toasts, top centre, stacked downwards. ``toasts`` = (text, opacity 0..1)."""
        if not hasattr(self, "_skull_big"):
            self._skull_big, self._skull_small = skull_icon(16), skull_icon(8)
        icon = self._skull_big
        for text, alpha in toasts:
            surf = theme.font(30).render(text, True, theme.BONE)
            w, h = icon.get_width() * 2 + 40 + surf.get_width() + 28, max(icon.get_height(), surf.get_height()) + 18
            box = pygame.Surface((w, h), pygame.SRCALPHA)
            box.fill((30, 2, 4, 215))
            pygame.draw.rect(box, (*theme.BLOOD_BRIGHT, 255), box.get_rect(), 2, border_radius=4)
            for x in (w // 5, w // 2, w * 4 // 5):                       # blood running from the top edge
                pygame.draw.line(box, (*theme.BLOOD, 255), (x, 2), (x, 9), 3)
            box.blit(icon, (14, (h - icon.get_height()) // 2))
            box.blit(icon, (w - 14 - icon.get_width(), (h - icon.get_height()) // 2))
            box.blit(surf, ((w - surf.get_width()) // 2, (h - surf.get_height()) // 2))
            box.set_alpha(int(255 * max(0.0, min(1.0, alpha))))
            self.screen.blit(box, box.get_rect(midtop=(self.screen.get_width() // 2, y)))
            y += h + 6

    def draw_kill_feed(self, rows: list[str]) -> None:
        """The last catches, oldest on top, in the bottom-right corner."""
        if not hasattr(self, "_skull_big"):
            self._skull_big, self._skull_small = skull_icon(16), skull_icon(8)
        y = self.screen.get_height() - 70 - len(rows) * 28
        right = self.screen.get_width() - 14
        for text in rows:
            rect = self._text_box(text, (right, y), self.small, theme.BONE_DIM, "topright")
            self.screen.blit(self._skull_small, (rect.x - 8 - self._skull_small.get_width() - 4, rect.y - 2))
            y += 28

    def draw_net_panel(self, lines: list[str]) -> None:
        """F3 network HUD in the bottom-left corner."""
        y = self.screen.get_height() - 12 - len(lines) * 26
        for text in lines:
            rect = self._text_box(text, (14, y), self.small, (150, 220, 170))
            y = rect.bottom + 9

    def draw_banner(self, text: str, color: tuple[int, int, int], y: int = 70) -> None:
        """Large centred text (role banner, FROZEN, climbing...)."""
        surf = self.big.render(text, True, color)
        rect = surf.get_rect(center=(self.screen.get_width() // 2, y))
        shade = pygame.Surface((rect.width + 60, rect.height + 10), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 150))
        self.screen.blit(shade, (rect.x - 30, rect.y - 5))
        dark = self.big.render(text, True, (0, 0, 0))
        self.screen.blit(dark, rect.move(3, 3))
        self.screen.blit(surf, rect)

    def draw_breath_bar(self, marker: float, window: tuple[float, float], answered: bool) -> None:
        """Hold-your-breath mini-game: a marker sweeping over a bar with a green zone (fractions 0..1)."""
        w, h = 460, 26
        x = self.screen.get_width() // 2 - w // 2
        y = self.screen.get_height() - 150
        self._text_box("HOLD YOUR BREATH - press SPACE in the green" if not answered else "...",
                       (x + w // 2, y - 28), self.font, WARN if not answered else TEXT, "center")
        pygame.draw.rect(self.screen, (25, 12, 12), (x, y, w, h), border_radius=5)
        gx0, gx1 = x + int(w * window[0]), x + int(w * window[1])
        pygame.draw.rect(self.screen, (60, 170, 80), (gx0, y + 3, max(4, gx1 - gx0), h - 6), border_radius=3)
        mx = x + int(w * max(0.0, min(1.0, marker)))
        pygame.draw.rect(self.screen, theme.BONE, (mx - 3, y - 6, 6, h + 12), border_radius=2)
        pygame.draw.rect(self.screen, theme.BLOOD, (x, y, w, h), 2, border_radius=5)

    def draw_tint(self, color: tuple[int, int, int], alpha: int) -> None:
        """Full-screen colour wash (e.g. purple while the Hunter senses)."""
        if self._wash is None or self._wash.get_size() != self.screen.get_size():
            self._wash = pygame.Surface(self.screen.get_size(), pygame.SRCALPHA)  # reused: no allocation per frame
        self._wash.fill((*color, max(0, min(255, alpha))))
        self.screen.blit(self._wash, (0, 0))

    def draw_prompt(self, text: str, center_x: int | None = None) -> None:
        """Interaction hint near the bottom of the screen ("[E] Hide in the wardrobe")."""
        x = self.screen.get_width() // 2 if center_x is None else center_x
        self._text_box(text, (x, self.screen.get_height() - 44), self.mid, TEXT, "center")

    def draw_panel(self, title: str, lines: list[tuple[str, tuple[int, int, int]]], footer: str,
                   center: tuple[int, int] | None = None) -> None:
        """Centred themed panel (round results)."""
        f = theme.font(20)
        w = max(560, max((f.size(t)[0] for t, _ in lines), default=0) + 60)
        rect = pygame.Rect(0, 0, w, 130 + 32 * len(lines))
        rect.center = center or (self.screen.get_width() // 2, self.screen.get_height() // 2)
        theme.panel(self.screen, rect, alpha=235)
        theme.text(self.screen, title, (rect.centerx, rect.y + 16), 44, theme.BLOOD, "midtop", display=True)
        y = rect.y + 76
        for text, color in lines:
            theme.text(self.screen, text, (rect.centerx, y), 20, color, "midtop")
            y += 32
        theme.text(self.screen, footer, (rect.centerx, rect.bottom - 34), 17, theme.BONE_DIM, "midtop")

    def draw_blackout(self, title: str, subtitle: str) -> None:
        """Full black screen (Hunter during the head start)."""
        self.screen.fill((0, 0, 0))
        cx, cy = self.screen.get_width() // 2, self.screen.get_height() // 2
        theme.text(self.screen, title, (cx, cy - 30), 72, theme.BLOOD, "center", display=True)
        theme.text(self.screen, subtitle, (cx, cy + 34), 24, TEXT, "center")

    def draw_message(self, title: str, subtitle: str, hint: str = "") -> None:
        """Dimmed full-screen message (e.g. reconnecting, disconnected)."""
        shade = pygame.Surface(self.screen.get_size(), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 190))
        self.screen.blit(shade, (0, 0))
        cx, cy = self.screen.get_width() // 2, self.screen.get_height() // 2
        theme.text(self.screen, title, (cx, cy - 30), 60, theme.BLOOD, "center", display=True)
        theme.text(self.screen, subtitle, (cx, cy + 28), 20, TEXT, "center")
        if hint:
            theme.text(self.screen, hint, (cx, cy + 62), 17, theme.BONE_DIM, "center")
