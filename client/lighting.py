"""Darkness and lighting (client only, visual polish). The server's visibility rules decide who is
*seen* (server/visibility.py); this module only decides how dark the picture is.

Per frame: a dark overlay (about 92% black, slightly blue) is filled into one reused surface, lights
are cut out of it (``BLEND_RGBA_MIN`` with cached gradient sprites), the overlay is blitted over the
world, then coloured light is added on top (``BLEND_RGB_ADD``). Nothing big is rebuilt per frame:
gradients, wall-clipped light shapes, glows and the vignette are built once and cached.

The timers (flashlight jitter and blackouts, hallway bulbs, broken strobes, lightning) are small
seeded classes without pygame, so tests can check them.
"""
from __future__ import annotations

import json
import math
import random
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pygame

from common import config
from common.house_map import HALLWAYS as _HALLWAYS, HouseMap
from common.logger import get_logger
from client import decor

log = get_logger("CLIENT")
T = config.TILE_SIZE

DARK_COLOR = (6, 8, 18)           # the darkness is not pure black: a slight night blue
HUNTER_DARK_COLOR = (20, 0, 2)    # the Hunter's world is deep red
DARK_ALPHA = 250                  # v14: ~98% at brightness 100% (was 235, ~92%)
MAZE_DARK_ALPHA = 252             # v15: The Maze is near-black (~99%): no lamps, windows or moon; you see by your torch
MAZE_BRIGHTEST_ALPHA = 246        # v15: the Brightness setting can lighten The Maze only this far (~96%)
PLAYER_LIGHT_RADIUS = 54          # v12 maze: (no longer drawn since v15: other players carry no light)
POTION_LIGHT_RADIUS = 18          # maze: potions glow faintly green in the dark (v15: smaller and dimmer)
MAZE_EDGE_ALPHA = 190             # maze: a boundary wall tile right next to you keeps only this much darkness...
MAZE_EDGE_NEAR = 4 * T            # ...fading back to full dark (246) this far from you: an outline of the edge
HIDDEN_ALPHA = 251                # hiding: almost black, only the peek slit
BRIGHTNESS_STEP = 90              # alpha change per 100% brightness
SURVIVOR_CONE_ANGLE = config.SURVIVOR_TORCH_ANGLE   # v17: the server's Survivor torch (degrees)
SURVIVOR_CONE_RANGE = int(config.TORCH_TILES_MAZE * T)    # v17: the beam lengths are the server's
HOUSE_CONE_RANGE = int(config.TORCH_TILES_HOUSE * T)      # (HouseMap.torch_range); the house beam is short...
HOUSE_CONE_CUT = 140              # ...and dim: its brightest part still keeps this much darkness
HOUSE_LIGHT_RADIUS = 92           # v14: your own circle of light on the house (Survivor and Hunter)
HOUSE_LIGHT_FLOOR = 45            # ...how dark its centre stays (0 = fully lit)
MAZE_GLOW_RADIUS = HOUSE_LIGHT_RADIUS   # maze: the same small round light around you as on the house
MAZE_GLOW_FLOOR = HOUSE_LIGHT_FLOOR     # (Survivor and Hunter); walls clip it (Lighting.cut_own_light)
WALL_LIP = 6                      # px the own light reaches past a wall's face, so the wall edge shows
HOUSE_LAMP_FLOOR = 195            # v14: lamps, candles, bulbs, fire and strobes only faintly light the room
HOUSE_GLOW = 0.4                  # v14: their coloured glow, this much of before
SOFT_EDGE = 16.0                  # degrees of soft edge on each side of a cone
CONE_BANDS = 4                    # steps across that soft edge
CUT = (255, 255, 255, 255)        # cut sprites are white: BLEND_RGBA_MIN then lowers only the alpha
FOOT_RADIUS = 58                  # dim circle around a Survivor's feet
FOOT_RADIUS_OFF = 44              # ...with the flashlight off
GLOW_LEVELS = 4                   # additive glows are cached at this many brightness steps
LIGHT_SEED = 4242                 # where bulbs, strobes and windows go (same on every machine)
LIGHTNING_GAP = (30.0, 90.0)      # s between lightning strikes
THUNDER_DELAY = (0.4, 1.5)        # s from the flash to the thunder
SLOW_FPS = 55.0                   # below this for 2 s on High: fewer rays per cone


# ====================================================================== settings
@dataclass
class VideoSettings:
    """Brightness (0.5-1.5) and effects quality ("high"/"low"), saved in client_settings.json."""

    brightness: float = 1.0
    quality: str = "high"

    @classmethod
    def load(cls, path: Path) -> "VideoSettings":
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8")).get("video", {})
            v = cls()
            if isinstance(data.get("brightness"), (int, float)):
                v.brightness = max(0.5, min(1.5, round(float(data["brightness"]), 2)))
            if data.get("quality") in ("high", "low"):
                v.quality = data["quality"]
            return v
        except (OSError, ValueError, AttributeError):
            return cls()

    def save(self, path: Path) -> None:
        """Write the "video" section (keeps the sound and player sections)."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).is_file() else {}
            data = data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            data = {}
        data["video"] = asdict(self)
        try:
            Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
        except OSError as exc:
            log.warning("could not save video settings to %s: %s", path, exc)

    @property
    def high(self) -> bool:
        return self.quality == "high"

    def dark_alpha(self, base: int = DARK_ALPHA) -> int:
        """Overlay alpha for this brightness: 100% -> base, 150% -> lighter, 50% -> darker."""
        return max(120, min(253, round(base - (self.brightness - 1.0) * BRIGHTNESS_STEP)))


# ====================================================================== timers (no pygame)
class FlashlightFlicker:
    """The Survivor's torch: a small jitter all the time, and short blackouts (0.1-0.4 s) every
    15-40 s, sooner when the Hunter is near (``danger`` 0..1 from the server)."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self.rng = rng or random.Random()
        self.next_blackout: float | None = None
        self.blackout_until = 0.0

    def gap(self, danger: float) -> float:
        """Seconds to the next blackout: 15-40 s, down to about a third of that with the Hunter close."""
        return self.rng.uniform(15.0, 40.0) * (1.0 - 0.65 * max(0.0, min(1.0, danger)))

    def level(self, now: float, danger: float = 0.0) -> float:
        """Brightness 0..1 right now (0 = blackout)."""
        if self.next_blackout is None:
            self.next_blackout = now + self.gap(danger)
        if self.next_blackout - now > self.gap_cap(danger):   # the Hunter came close: don't wait as long
            self.next_blackout = now + self.gap(danger)
        if now >= self.next_blackout:
            self.blackout_until = now + self.rng.uniform(0.1, 0.4)
            self.next_blackout = self.blackout_until + self.gap(danger)
        if now < self.blackout_until:
            return 0.0
        return 0.9 + 0.1 * self.rng.random()

    @staticmethod
    def gap_cap(danger: float) -> float:
        return 40.0 * (1.0 - 0.65 * max(0.0, min(1.0, danger)))


class BulbFlicker:
    """A hallway bulb: steady, but every 6-20 s it flickers for 0.4-1.4 s (and buzzes)."""

    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.next_burst = self.rng.uniform(2.0, 20.0)
        self.burst_until = -1.0
        self.started = -1.0

    def level(self, now: float) -> float:
        if now >= self.next_burst:
            self.started = now
            self.burst_until = now + self.rng.uniform(0.4, 1.4)
            self.next_burst = self.burst_until + self.rng.uniform(6.0, 20.0)
        if now < self.burst_until:
            return self.rng.choice((0.0, 0.15, 0.4, 0.8, 1.0))
        return 0.97 + 0.03 * math.sin(now * 11.0)

    def flickering(self, now: float) -> bool:
        return now < self.burst_until


def strobe_level(now: float, phase: float = 0.0) -> float:
    """A broken light: off most of the time, then a burst of strobing (8 Hz for ~1.5 s) every 5 s."""
    t = (now + phase) % 5.0
    if t < 1.5:
        return 1.0 if int(t * 16) % 2 == 0 else 0.0
    return 0.0


class Lightning:
    """A strike every 30-90 s: a double white flash (0.2 s), then thunder 0.4-1.5 s later."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self.rng = rng or random.Random()
        self.next_strike: float | None = None
        self.struck_at = -100.0
        self.thunder_at: float | None = None

    def update(self, now: float) -> bool:
        """Advance; True once when the thunder should play."""
        if self.next_strike is None:
            self.next_strike = now + self.rng.uniform(*LIGHTNING_GAP)
        if now >= self.next_strike:
            self.struck_at = now
            self.thunder_at = now + self.rng.uniform(*THUNDER_DELAY)
            self.next_strike = now + self.rng.uniform(*LIGHTNING_GAP)
        if self.thunder_at is not None and now >= self.thunder_at:
            self.thunder_at = None
            return True
        return False

    def flash(self, now: float) -> float:
        """0..1: two quick flashes within 0.2 s of the strike."""
        t = now - self.struck_at
        if 0.0 <= t < 0.07:
            return 1.0 - t / 0.07 * 0.4
        if 0.11 <= t < 0.2:
            return 0.8 * (1.0 - (t - 0.11) / 0.09)
        return 0.0


# ====================================================================== where the lights are
@dataclass(frozen=True)
class StaticLight:
    """A light that never moves: lamp, candle, fireplace, hallway bulb or broken strobe."""

    kind: str
    floor: int
    x: float
    y: float
    radius: int
    color: tuple[float, float, float]      # glow colour (multipliers 0..1)
    seed: int = 0


@dataclass(frozen=True)
class Window:
    """A window in an outside wall: moonlight falls ``inward`` (+1 down / -1 up) into the room."""

    floor: int
    tx: int
    ty: int
    inward: int


HALLWAYS = _HALLWAYS                                   # one per floor (bulbs along it)
FIREPLACE_ROOMS = ("living_room", "study", "library")              # index = floor


@dataclass
class LightPlan:
    """Every static light and window, per floor (placed once with a fixed seed)."""

    lights: dict[int, list[StaticLight]] = field(default_factory=dict)
    windows: dict[int, list[Window]] = field(default_factory=dict)
    fireplaces: dict[int, list[tuple[int, int]]] = field(default_factory=dict)   # floor -> left wall tile

    @classmethod
    def build(cls, house: HouseMap) -> "LightPlan":
        """The house's lights and windows; v12: none on The Maze (outdoors, pitch dark)."""
        plan = cls()
        if house.map_id == config.MAP_MAZE:
            return plan
        rng = random.Random(LIGHT_SEED)
        used_wall = {(p.floor, p.tx, p.ty) for p in decor.haunts() if p.kind in decor.WALL_KINDS}
        for f in range(house.floors):
            lights: list[StaticLight] = []
            for i, lamp in enumerate(decor.lamps_on(f)):
                lights.append(StaticLight("lamp", f, *lamp.center, decor.LAMP_LIGHT_RADIUS, (1.0, 0.8, 0.45), i))
            for i, c in enumerate(decor.candles_on(f)):
                lights.append(StaticLight("candle", f, *c.center, decor.CANDLE_LIGHT_RADIUS, (1.0, 0.6, 0.28), i))
            fire = cls._fireplace(house, f, used_wall)
            plan.fireplaces[f] = [fire] if fire else []
            if fire:
                used_wall |= {(f, fire[0], fire[1]), (f, fire[0] + 1, fire[1])}
                lights.append(StaticLight("fire", f, (fire[0] + 1) * T, (fire[1] + 1.4) * T, 160, (1.0, 0.5, 0.18)))
            hall = next(r for r in house.rooms.values() if r.floor == f and r.id in HALLWAYS)
            lamp_x = [lamp.center[0] for lamp in decor.lamps_on(f) if house.room_at(f, *lamp.center) == hall.id]
            for k, x in enumerate(range((hall.x + 4) * T, (hall.x + hall.w - 2) * T, 8 * T)):
                if all(abs(x - lx) > 3 * T for lx in lamp_x):
                    lights.append(StaticLight("bulb", f, x + T / 2, (hall.y + hall.h / 2) * T, 125,
                                              (1.0, 0.92, 0.7), f * 100 + k))
            rooms = sorted(r.id for r in house.rooms.values() if r.floor == f and r is not hall)
            for k, rid in enumerate(rng.sample(rooms, rng.choice((1, 2)))):
                r = house.rooms[rid]
                cx, cy = (r.x + r.w / 2) * T, (r.y + r.h / 2) * T
                lights.append(StaticLight("strobe", f, cx, cy, 190, (0.8, 0.88, 1.0), f * 10 + k))
            plan.lights[f] = lights
            plan.windows[f] = cls._windows(house, f, used_wall, rng)
        return plan

    @staticmethod
    def _fireplace(house: HouseMap, floor: int, used_wall: set) -> tuple[int, int] | None:
        """Two free wall tiles above the living room (ground floor), the study (first) or the library (second)."""
        room = house.rooms.get(FIREPLACE_ROOMS[floor] if floor < len(FIREPLACE_ROOMS) else "")
        if room is None:
            return None
        cands = [c for c in decor_wall_tiles(house, room) if (floor, c[0], c[1]) not in used_wall]
        xs = {c[0] for c in cands}
        middle = room.x + room.w // 2
        pairs = sorted((x for x in xs if x + 1 in xs), key=lambda x: abs(x - middle))
        return (pairs[0], room.y - 1) if pairs else None

    @staticmethod
    def _windows(house: HouseMap, floor: int, used_wall: set, rng: random.Random) -> list[Window]:
        """Up to 3 windows in each room's outside north or south wall, at least 4 tiles apart."""
        W, H = house.pixel_size[0] // T, house.pixel_size[1] // T
        out: list[Window] = []
        for room in sorted((r for r in house.rooms.values() if r.floor == floor), key=lambda r: r.id):
            for wall_y, inward, outside in ((room.y - 1, 1, room.y - 1 == 0), (room.y + room.h, -1, room.y + room.h == H - 1)):
                if not outside:
                    continue
                inner_y = room.y if inward == 1 else room.y + room.h - 1
                free = [x for x in range(room.x + 1, room.x + room.w - 1)
                        if house.is_wall_tile(floor, x, wall_y) and (floor, x, wall_y) not in used_wall
                        and not any(house.is_door_tile(floor, x + dx, wall_y + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1))
                        and (floor, x, inner_y) not in house.stair_tiles
                        and (floor, x, inner_y) not in house.spot_tiles]
                rng.shuffle(free)
                chosen: list[int] = []
                for x in free:
                    if len(chosen) < 3 and all(abs(x - c) >= 4 for c in chosen):
                        chosen.append(x)
                out += [Window(floor, x, wall_y, inward) for x in sorted(chosen)]
        return out


def decor_wall_tiles(house: HouseMap, room) -> list[tuple[int, int]]:
    """Wall tiles directly above a room's top row, away from doors and stairs (like the haunted wall pieces)."""
    f, y = room.floor, room.y - 1
    return [(x, y) for x in range(room.x, room.x + room.w)
            if house.is_wall_tile(f, x, y) and (f, x, room.y) not in house.stair_tiles
            and not any(house.is_door_tile(f, x + dx, y + dy) for dx in (-1, 0, 1) for dy in (0, 1))]


# ====================================================================== drawing
class Lighting:
    """Builds the light mask every frame from cached pieces, and the screen effects."""

    def __init__(self, screen: pygame.Surface, house: HouseMap, settings: VideoSettings,
                 rng: random.Random | None = None) -> None:
        self.screen = screen
        self.house = house
        self.settings = settings
        self.rng = rng or random.Random()
        self.plan = LightPlan.build(house)
        self.bulbs = {(l.floor, l.seed): BulbFlicker(LIGHT_SEED + l.seed) for f in self.plan.lights
                      for l in self.plan.lights[f] if l.kind == "bulb"}
        self.flashlight = FlashlightFlicker(self.rng)
        self.lightning = Lightning(self.rng)
        self.rays = 36                          # rays per cone (24 on slow laptops)
        self._slow_since: float | None = None
        size = screen.get_size()
        self.mask = pygame.Surface(size, pygame.SRCALPHA)       # reused every frame
        self.wash = pygame.Surface(size, pygame.SRCALPHA)
        self._holes: dict = {}       # cached MIN-blend gradients (by radius) and clipped shapes (by light)
        self._glows: dict = {}       # cached additive glows per (shape, level)
        self._clip_polys: dict = {}  # static light -> wall-clipped polygon (local coordinates)
        self._windows: dict = {}     # window -> (hole, glow) sprites
        house_fog = house.room_fog
        self.lamp_floor = HOUSE_LAMP_FLOOR if house_fog else 0     # v14: static lights only half-light the house
        self._window_cut = 70 if house_fog else 120                # v14: fainter moonlight
        self._light_regions: dict = {}                             # light / window -> regions it lights
        self._edge_patch: pygame.Surface | None = None             # maze: reused boundary outline patch
        self._vignette: pygame.Surface | None = None

    # --- cached pieces --------------------------------------------------------------------------
    def hole(self, radius: int, floor_alpha: int = 0) -> pygame.Surface:
        """Radial gradient for MIN-blending: ``floor_alpha`` at the centre (0 = fully lit) -> 255 at the edge."""
        radius = max(4, radius // 4 * 4)
        key = ("r", radius, floor_alpha)
        if key not in self._holes:
            surf = pygame.Surface((radius * 2, radius * 2), pygame.SRCALPHA)
            surf.fill(CUT)
            for i in range(24, 0, -1):
                frac = i / 24
                a = floor_alpha + (255 - floor_alpha) * frac ** 1.7
                pygame.draw.circle(surf, (255, 255, 255, int(a)), (radius, radius), max(1, int(radius * frac)))
            self._holes[key] = surf
        return self._holes[key]

    def _glow_base(self, radius: int, color: tuple[float, float, float]) -> pygame.Surface:
        key = ("g", radius, color)
        if key not in self._glows:
            surf = pygame.Surface((radius * 2, radius * 2))
            for i in range(20, 0, -1):
                f = i / 20
                c = 60 * (1 - f) ** 1.5
                pygame.draw.circle(surf, tuple(int(c * k) for k in color), (radius, radius), max(1, int(radius * f)))
            self._glows[key] = surf
        return self._glows[key]

    def glow(self, base_key: tuple, base: pygame.Surface, level: float) -> pygame.Surface | None:
        """``base`` at a cached brightness step (additive blits ignore set_alpha, so levels are baked)."""
        q = round(max(0.0, min(1.0, level)) * GLOW_LEVELS)
        if q == 0:
            return None
        key = (base_key, q)
        if key not in self._glows:
            surf = base.copy()
            k = int(255 * q / GLOW_LEVELS)
            surf.fill((k, k, k), special_flags=pygame.BLEND_RGB_MULT)
            self._glows[key] = surf
        return self._glows[key]

    def _clipped(self, light: StaticLight) -> tuple[pygame.Surface, pygame.Surface]:
        """(hole, glow) for a static light, cut off where walls block it (High quality)."""
        key = ("clip", light)
        if key not in self._holes:
            r = light.radius
            pts = [(r, r)]
            for i in range(49):
                a = 2 * math.pi * i / 48
                d = self.house.cast_ray(light.floor, light.x, light.y, a, r)
                pts.append((r + math.cos(a) * (d + 10), r + math.sin(a) * (d + 10)))  # +10: light the wall face
            outside = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
            outside.fill(CUT)
            pygame.draw.polygon(outside, (255, 255, 255, 0), pts)
            hole = self.hole(r, self.lamp_floor).copy()
            hole.blit(outside, (0, 0), special_flags=pygame.BLEND_RGBA_MAX)
            inside = pygame.Surface((2 * r, 2 * r))
            inside.fill((0, 0, 0))
            pygame.draw.polygon(inside, (255, 255, 255), pts)
            glow = self._glow_base(r, light.color).copy()
            glow.blit(inside, (0, 0), special_flags=pygame.BLEND_RGB_MULT)
            self._holes[key] = (hole, glow)
        return self._holes[key]

    def _window_sprites(self, w: Window) -> tuple[pygame.Surface, pygame.Surface, tuple[int, int]]:
        """Moonlight falling through a window: a soft slanted patch (hole + cold glow) and its world origin."""
        if w not in self._windows:
            length, near, far, slant = int(3.6 * T), T * 0.9, T * 1.9, T * 0.8
            pw, ph = int(far + slant + 2 * T), length + T
            cx = pw // 2 - int(slant / 2)
            if w.inward == 1:
                poly = [(cx - near / 2, 0), (cx + near / 2, 0), (cx + slant + far / 2, length), (cx + slant - far / 2, length)]
            else:
                poly = [(cx - near / 2, ph), (cx + near / 2, ph), (cx + slant + far / 2, ph - length), (cx + slant - far / 2, ph - length)]
            hole = pygame.Surface((pw, ph), pygame.SRCALPHA)
            hole.fill(CUT)
            glow = pygame.Surface((pw, ph))
            glow.fill((0, 0, 0))
            mx, my = sum(p[0] for p in poly) / 4, sum(p[1] for p in poly) / 4
            for k in range(6):            # soft edges: smaller, brighter copies of the patch on top
                s, v = 1.0 - 0.09 * k, (k + 1) / 6
                layer = [(mx + (x - mx) * s, my + (y - my) * s) for x, y in poly]
                pygame.draw.polygon(hole, (255, 255, 255, int(255 - self._window_cut * v)), layer)
                pygame.draw.polygon(glow, (int(14 * v), int(20 * v), int(38 * v)), layer)
            wx = w.tx * T + T // 2 - cx
            wy = (w.ty + 1) * T if w.inward == 1 else w.ty * T - ph
            self._windows[w] = (hole, glow, (wx, wy))
        return self._windows[w]

    def light_regions(self, light: StaticLight) -> frozenset[str]:
        """v14: the room(s) a static light stands in (a fireplace sits in a wall: the room below it)."""
        if light not in self._light_regions:
            regions = self.house.regions_at(light.floor, light.x, light.y)
            if not regions:
                regions = self.house.regions_at(light.floor, light.x, light.y + T)
            self._light_regions[light] = regions
        return self._light_regions[light]

    def window_regions(self, w: Window) -> frozenset[str]:
        """v14: the room a window's moonlight falls into (the tile inward of the window)."""
        if w not in self._light_regions:
            self._light_regions[w] = self.house.regions_at(w.floor, (w.tx + 0.5) * T, (w.ty + w.inward + 0.5) * T)
        return self._light_regions[w]

    def _edge_falloff(self) -> pygame.Surface:
        """Radial MAX-blend fade for the boundary outline: MAZE_EDGE_ALPHA next to the player -> 255
        (no light) at MAZE_EDGE_NEAR."""
        key = ("edge_falloff",)
        if key not in self._holes:
            r = MAZE_EDGE_NEAR
            surf = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
            surf.fill(CUT)
            for i in range(32, 0, -1):
                frac = i / 32
                a = MAZE_EDGE_ALPHA + (255 - MAZE_EDGE_ALPHA) * frac ** 2
                pygame.draw.circle(surf, (255, 255, 255, int(a)), (r, r), max(1, int(r * frac)))
            self._holes[key] = surf
        return self._holes[key]

    def cut_maze_edge(self, cam: tuple[int, int], me: tuple[float, float]) -> None:
        """Maze only: the outer boundary wall tiles (the 1-tile ring around the map) within MAZE_EDGE_NEAR
        of the player show faintly, fading out with distance: an outline of the edge near you. Only the
        wall tiles themselves: the ground beside them, rooms and inner walls stay dark."""
        r = MAZE_EDGE_NEAR
        w, h = self.house.width * T, self.house.height * T
        box = pygame.Rect(int(me[0]) - r, int(me[1]) - r, 2 * r, 2 * r)
        walls = (pygame.Rect(0, 0, w, T), pygame.Rect(0, h - T, w, T),
                 pygame.Rect(0, 0, T, h), pygame.Rect(w - T, 0, T, h))
        near = [wall.clip(box) for wall in walls if wall.colliderect(box)]
        if not near:
            return
        if self._edge_patch is None:
            self._edge_patch = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
        patch = self._edge_patch
        patch.fill(CUT)
        for rect in near:
            patch.fill((255, 255, 255, MAZE_EDGE_ALPHA), rect.move(-box.x, -box.y))
        patch.blit(self._edge_falloff(), (0, 0), special_flags=pygame.BLEND_RGBA_MAX)
        self.mask.blit(patch, (box.x - cam[0], box.y - cam[1]), special_flags=pygame.BLEND_RGBA_MIN)

    def slit(self) -> pygame.Surface:
        """Hiding: the thin soft slit you peek through (a wardrobe door left ajar)."""
        key = ("slit",)
        if key not in self._holes:
            w, h = 340, 34
            surf = pygame.Surface((w, h), pygame.SRCALPHA)
            surf.fill(CUT)
            for k in range(8):
                f = 1.0 - k / 8
                pygame.draw.ellipse(surf, (255, 255, 255, int(255 - 150 * (k + 1) / 8)),
                                    pygame.Rect(0, 0, int(w * f), max(2, int(h * f * 0.6))).move(
                                        int(w * (1 - f) / 2), int(h / 2 - h * f * 0.3)))
            self._holes[key] = surf
        return self._holes[key]

    def vignette(self) -> pygame.Surface:
        """Dark screen edges (built small and scaled up once)."""
        if self._vignette is None:
            w, h = 160, 90
            small = pygame.Surface((w, h), pygame.SRCALPHA)
            for y in range(h):
                for x in range(w):
                    d = math.hypot((x - w / 2) / (w / 2), (y - h / 2) / (h / 2)) / math.sqrt(2)
                    small.set_at((x, y), (0, 0, 0, int(230 * max(0.0, min(1.0, (d - 0.45) / 0.55)) ** 1.8)))
            self._vignette = pygame.transform.smoothscale(small, self.screen.get_size())
        return self._vignette

    # --- the mask ---------------------------------------------------------------------------------
    def begin(self, alpha: int, color: tuple[int, int, int] = DARK_COLOR) -> None:
        """Start this frame's darkness."""
        self.mask.fill((*color, alpha))

    def cut(self, sprite: pygame.Surface, center: tuple[int, int]) -> None:
        """Cut a light (a MIN-blend gradient) out of the darkness."""
        self.mask.blit(sprite, sprite.get_rect(center=center), special_flags=pygame.BLEND_RGBA_MIN)

    def cut_at(self, sprite: pygame.Surface, topleft: tuple[int, int]) -> None:
        self.mask.blit(sprite, topleft, special_flags=pygame.BLEND_RGBA_MIN)

    def cut_own_light(self, floor: int, world: tuple[float, float], center: tuple[int, int],
                      radius: int, floor_alpha: int) -> None:
        """The round light around the viewer, clipped by line of sight: rays all the way round stop at
        the first wall, and everything outside that shape stays dark, so the circle never shows what is
        behind a wall (a corridor on the other side of a thin maze wall)."""
        sprite = self.hole(radius, floor_alpha)
        size = sprite.get_width()
        r = size // 2
        n = max(48, self.rays * 2)
        rays = [(2 * math.pi * i / n, min(r, self.house.cast_ray(floor, world[0], world[1], 2 * math.pi * i / n, r)
                                          + WALL_LIP)) for i in range(n)]
        piece = sprite.copy()
        outside = pygame.Surface((size, size), pygame.SRCALPHA)
        outside.fill(CUT)                                          # full darkness...
        pygame.draw.polygon(outside, (255, 255, 255, 0), [(r + math.cos(a) * d, r + math.sin(a) * d) for a, d in rays])
        piece.blit(outside, (0, 0), special_flags=pygame.BLEND_RGBA_MAX)   # ...except where the rays reach
        self.cut(piece, center)

    def cut_cone(self, origin: tuple[int, int], rays: list[tuple[float, float]], inner_half: float,
                 aim: float, inner_alpha: int, outer_alpha: int, reach: float) -> None:
        """A soft cone: ``rays`` = [(angle, distance)] across the outer angle; the part within
        ``inner_half`` of ``aim`` is brighter; light fades out with distance (MAX with a radial falloff).
        Between the outer edge and the inner part, CONE_BANDS narrower and narrower wedges make a soft edge."""
        ox, oy = origin
        outer = [(ox, oy)] + [(ox + math.cos(a) * d, oy + math.sin(a) * d) for a, d in rays]
        off = [abs((a - aim + math.pi) % (2 * math.pi) - math.pi) for a, _ in rays]
        outer_half = max(off)
        wedges = []                                   # (alpha, polygon), outermost first
        for k in range(CONE_BANDS + 1):
            half = outer_half - (outer_half - inner_half) * k / CONE_BANDS
            alpha = round(outer_alpha + (inner_alpha - outer_alpha) * k / CONE_BANDS)
            pts = [(ox, oy)] + [(ox + math.cos(a) * d, oy + math.sin(a) * d)
                                for (a, d), o in zip(rays, off) if o <= half + 1e-6]
            wedges.append((alpha, pts))
        xs, ys = [p[0] for p in outer], [p[1] for p in outer]
        box = pygame.Rect(int(min(xs)) - 2, int(min(ys)) - 2, int(max(xs) - min(xs)) + 5, int(max(ys) - min(ys)) + 5)
        box = box.clip(self.mask.get_rect())
        if box.width <= 0 or box.height <= 0:
            return
        piece = pygame.Surface(box.size, pygame.SRCALPHA)
        piece.fill(CUT)
        for alpha, pts in wedges:
            if len(pts) > 2:
                pygame.draw.polygon(piece, (255, 255, 255, alpha), [(x - box.x, y - box.y) for x, y in pts])
        fall = self._falloff(int(reach))
        piece.blit(fall, (ox - fall.get_width() // 2 - box.x, oy - fall.get_height() // 2 - box.y),
                   special_flags=pygame.BLEND_RGBA_MAX)
        self.mask.blit(piece, box.topleft, special_flags=pygame.BLEND_RGBA_MIN)

    def _falloff(self, reach: int) -> pygame.Surface:
        """Alpha rising with distance: 0 at the middle, 255 at ``reach`` and beyond (MAX-blended into a cone)."""
        reach = max(8, reach // 8 * 8)
        key = ("fall", reach)
        if key not in self._holes:
            surf = pygame.Surface((reach * 2, reach * 2), pygame.SRCALPHA)
            surf.fill(CUT)
            for i in range(32, 0, -1):
                frac = i / 32
                pygame.draw.circle(surf, (255, 255, 255, int(255 * frac ** 2.2)), (reach, reach), max(1, int(reach * frac)))
            self._holes[key] = surf
        return self._holes[key]

    def end(self) -> None:
        """Put the darkness over the world."""
        self.screen.blit(self.mask, (0, 0))

    def add(self, sprite: pygame.Surface | None, center: tuple[int, int]) -> None:
        """Add coloured light on top (additive)."""
        if sprite is not None:
            self.screen.blit(sprite, sprite.get_rect(center=center), special_flags=pygame.BLEND_RGB_ADD)

    # --- the rays ---------------------------------------------------------------------------------
    def cone_rays(self, floor: int, x: float, y: float, aim: float, angle: float, reach: float) -> list[tuple[float, float]]:
        """(angle, distance to the first wall) for ``self.rays`` rays across ``angle`` degrees."""
        half = math.radians(angle / 2)
        n = self.rays
        return [(a, self.house.cast_ray(floor, x, y, a, reach))
                for a in (aim - half + 2 * half * i / n for i in range(n + 1))]

    def watch_fps(self, fps: float, now: float) -> None:
        """On High: if FPS stays below 55 for 2 s, use fewer rays per cone (logged once)."""
        if not self.settings.high or self.rays <= 24 or fps <= 0:
            return
        if fps >= SLOW_FPS:
            self._slow_since = None
        elif self._slow_since is None:
            self._slow_since = now
        elif now - self._slow_since > 2.0:
            self.rays = 24
            log.info("LIGHTING slow frames (%.0f FPS): 24 rays per cone instead of 36", fps)


# ====================================================================== one frame
@dataclass
class View:
    """What the lighting needs to know about this frame (built by client/main.py)."""

    floor: int
    cam: tuple[int, int]
    now: float
    look: str                                   # "survivor", "hidden" or "hunter" (also a ghost riding along)
    me: tuple[float, float]                     # world position of the viewer
    aim: float = 0.0                            # mouse direction (radians)
    flashlight_on: bool = True
    danger: float = 0.0                         # STATE.danger (Survivors)
    house_light: float = 1.0                    # the house wiring's flicker (atmosphere.Flicker)
    hunters: list[tuple[float, float, float, bool, bool]] = field(default_factory=list)
    # visible Hunters on this floor: (world x, y, aim, lantern on, is it me)
    outdoor: bool = False                       # v12: The Maze (darker, no lightning)
    others: list[tuple[float, float]] = field(default_factory=list)    # v12: other visible players (light circle)
    potions: list[tuple[float, float]] = field(default_factory=list)   # v12: potions (green glow)
    regions: frozenset[str] | None = None       # v14 house fog: the rooms we see (None = all, no fog)
    hunter_torch: bool = True                   # v17: the viewing Hunter's own torch is on (L)
    beams: list[tuple[float, float, float]] = field(default_factory=list)
    # v17: other visible Survivors with their torch on, on this floor: (world x, y, aim)


def _screen(cam: tuple[int, int], x: float, y: float) -> tuple[int, int]:
    return int(x - cam[0]), int(y - cam[1])


def draw_scene(lighting: "Lighting", v: View) -> dict:
    """Darkness with every light cut out, coloured light on top, tints and lightning.
    Call after the world and before the players (names stay readable on top)."""
    L, s = lighting, lighting.settings
    sw, sh = L.screen.get_size()
    view = L.screen.get_rect()
    hunter_look = v.look == "hunter"
    events: dict = {"thunder": False, "buzz": []}
    base = HIDDEN_ALPHA if v.look == "hidden" else (MAZE_DARK_ALPHA if v.outdoor else DARK_ALPHA)
    alpha = s.dark_alpha(base)
    if v.outdoor:                                 # v15: Brightness may darken The Maze, but barely lighten it
        alpha = max(alpha, min(base, MAZE_BRIGHTEST_ALPHA))
    L.begin(alpha, HUNTER_DARK_COLOR if hunter_look else DARK_COLOR)
    glows: list[tuple[pygame.Surface | None, tuple[int, int]]] = []
    tints: list[tuple[list, tuple[int, int, int, int]]] = []

    if v.look != "hidden":
        # --- static lights: lamps, candles, fireplace, hallway bulbs, broken strobes
        for light in L.plan.lights.get(v.floor, []):
            x, y = _screen(v.cam, light.x, light.y)
            r = light.radius
            if not (-r < x < sw + r and -r < y < sh + r):
                continue
            if v.regions is not None and not (L.light_regions(light) & v.regions):
                continue                              # v14: a light in a room we can't see
            level = _light_level(L, light, v)
            if light.kind == "bulb" and L.bulbs[(light.floor, light.seed)].started == v.now:  # just began
                events["buzz"].append((light.x, light.y))
            if level < 0.35:
                continue
            if s.high:
                hole, glow_base = L._clipped(light)
                key: tuple = ("clip", light)
            else:
                hole, glow_base = L.hole(r, L.lamp_floor), L._glow_base(r, light.color)
                key = ("g", r, light.color)
            L.cut(hole, (x, y))
            glows.append((L.glow(key, glow_base, level * (1.0 if v.outdoor else HOUSE_GLOW)), (x, y)))
        # --- moonlight through the windows (brighter while lightning flashes)
        flash = L.lightning.flash(v.now) if s.high else 0.0
        for w in L.plan.windows.get(v.floor, []):
            if v.regions is not None and not (L.window_regions(w) & v.regions):
                continue                              # v14: moonlight in a room we can't see
            hole, glow_base, (wx, wy) = L._window_sprites(w)
            x, y = _screen(v.cam, wx, wy)
            if x > sw or y > sh or x + hole.get_width() < 0 or y + hole.get_height() < 0:
                continue
            L.cut_at(hole, (x, y))
            g = L.glow(("win", w), glow_base, (0.5 + 0.5 * flash) * HOUSE_GLOW)
            if g is not None:
                glows.append((g, (x + g.get_width() // 2, y + g.get_height() // 2)))
        # --- portals: a pulsing purple / green glow
        for i, portal in enumerate(L.house.portals.values()):
            if portal.floor != v.floor:
                continue
            x, y = _screen(v.cam, *portal.center)
            if not view.inflate(200, 200).collidepoint(x, y):
                continue
            pulse = 0.5 + 0.5 * math.sin(v.now * 2.4 + i)
            L.cut(L.hole(int(58 + 14 * pulse), 40), (x, y))
            color = (0.7, 0.3, 1.0) if math.sin(v.now * 0.9 + i) > 0 else (0.3, 1.0, 0.6)
            glows.append((L.glow(("g", 80, color), L._glow_base(80, color), 0.5 + 0.5 * pulse), (x, y)))

    # --- maze: the outer boundary wall faintly outlined near the viewer (never rooms or inner walls)
    if v.outdoor and v.look != "hidden":
        L.cut_maze_edge(v.cam, v.me)
    # --- maze: potions glow faintly green (v15: other players no longer carry a light circle)
    if v.look != "hidden":
        green = (0.3, 1.0, 0.5)
        for wx, wy in v.potions:
            x, y = _screen(v.cam, wx, wy)
            if view.inflate(80, 80).collidepoint(x, y):
                L.cut(L.hole(POTION_LIGHT_RADIUS, 200), (x, y))
                glows.append((L.glow(("g", 28, green), L._glow_base(28, green), 0.35), (x, y)))

    # --- the viewer's own light
    mx, my = _screen(v.cam, *v.me)
    if v.look == "hidden":
        L.cut(L.slit(), (mx, my))
    elif v.look == "survivor":
        level = L.flashlight.level(v.now, v.danger) if v.flashlight_on else 0.0
        if v.outdoor:
            L.cut_own_light(v.floor, v.me, (mx, my), MAZE_GLOW_RADIUS, MAZE_GLOW_FLOOR)  # house-sized, wall-clipped
        else:                                         # v14 house: a small soft circle is the main light
            L.cut(L.hole(HOUSE_LIGHT_RADIUS, HOUSE_LIGHT_FLOOR), (mx, my))
        if level > 0:
            reach = L.house.torch_range                # v17: exactly the server's beam
            brightest = 225 if v.outdoor else 255 - HOUSE_CONE_CUT
            angle = SURVIVOR_CONE_ANGLE + 2 * SOFT_EDGE
            rays = L.cone_rays(v.floor, v.me[0], v.me[1], v.aim, angle, reach)
            L.cut_cone((mx, my), [(a, d) for a, d in rays], math.radians(SURVIVOR_CONE_ANGLE / 2), v.aim,
                       int(255 - brightest * level), int(255 - 40 * level), reach)
            inner = [(mx, my)] + [(mx + math.cos(a) * d, my + math.sin(a) * d) for a, d in rays
                                  if abs((a - v.aim + math.pi) % (2 * math.pi) - math.pi) <= math.radians(SURVIVOR_CONE_ANGLE / 2)]
            tints.append((inner, (255, 220, 140, int((22 if v.outdoor else 12) * level))))
    # --- other Survivors' torch beams (v17): faint, only for players the server sent us
    torch = L.house.torch_range
    for bx, by, baim in v.beams:
        rays = L.cone_rays(v.floor, bx, by, baim, SURVIVOR_CONE_ANGLE, torch)
        sx, sy = _screen(v.cam, bx, by)
        L.cut_cone((sx, sy), rays, math.radians(SURVIVOR_CONE_ANGLE / 2 - 6), baim, 215, 236, torch * 1.15)
        tints.append(([(sx, sy)] + [(sx + math.cos(a) * d, sy + math.sin(a) * d) for a, d in rays],
                      (255, 220, 140, 10)))
    # --- Hunters: his own dim red view (exactly the server's beam), or the faint red cone others see
    for hx, hy, haim, lantern, mine in v.hunters:
        angle = config.LANTERN_ANGLE if lantern else config.FLASHLIGHT_ANGLE
        rays = L.cone_rays(v.floor, hx, hy, haim, angle, torch)
        sx, sy = _screen(v.cam, hx, hy)
        poly = [(sx, sy)] + [(sx + math.cos(a) * d, sy + math.sin(a) * d) for a, d in rays]
        lit = v.hunter_torch or not mine              # v17: the viewer's own torch can be switched off (L)
        if mine and not v.outdoor:                    # v14 house: a small circle, the cone dim
            L.cut(L.hole(HOUSE_LIGHT_RADIUS, HOUSE_LIGHT_FLOOR), (sx, sy))
            if lit:
                L.cut_cone((sx, sy), rays, math.radians(angle / 2 - 6), haim, 150, 205, torch * 1.15)
                tints.append((poly, (190, 20, 20, 30)))
        elif mine:                                    # maze: the same round light as a Survivor's (wall-clipped)
            L.cut_own_light(v.floor, (hx, hy), (sx, sy), MAZE_GLOW_RADIUS, MAZE_GLOW_FLOOR)
            if lit:
                L.cut_cone((sx, sy), rays, math.radians(angle / 2 - 6), haim, 70, 140, torch * 1.15)
                tints.append((poly, (190, 20, 20, 40)))
        else:
            L.cut(L.hole(int(config.HUNTER_GLOW_RADIUS * 1.3), 120), (sx, sy))
            L.cut_cone((sx, sy), rays, math.radians(angle / 2 - 6), haim, 195, 222, torch * 1.15)
            tints.append((poly, (200, 20, 20, 26)))

    L.end()
    for sprite, center in glows:
        L.add(sprite, center)
    if v.look != "hidden":
        _fireplace_flames(L, v)
    if tints:
        L.wash.fill((0, 0, 0, 0))
        for poly, color in tints:
            if len(poly) > 2:
                pygame.draw.polygon(L.wash, color, poly)
        L.screen.blit(L.wash, (0, 0))
    if hunter_look:                               # the Hunter's whole world is red
        L.screen.fill((255, 178, 178), special_flags=pygame.BLEND_RGB_MULT)
    if s.high and not v.outdoor:              # v12: no lightning over The Maze
        events["thunder"] = L.lightning.update(v.now)
        flash = L.lightning.flash(v.now)
        if flash > 0:
            L.wash.fill((235, 240, 255, int(150 * flash)))
            L.screen.blit(L.wash, (0, 0))
    return events


def _light_level(L: "Lighting", light: StaticLight, v: View) -> float:
    """How bright a static light is right now (0..1)."""
    now, i = v.now, light.seed
    if light.kind == "lamp":
        return max(0.0, min(1.0, v.house_light * (0.85 + 0.15 * math.sin(now * (5.0 + i) + i * 1.7))))
    if light.kind == "candle":
        return max(0.0, min(1.0, v.house_light * (0.8 + 0.2 * math.sin(now * (9.0 + i) + i * 2.1) * math.sin(now * 6.3 + i))))
    if light.kind == "fire":
        return 0.75 + 0.15 * math.sin(now * 3.1) * math.sin(now * 7.7) + 0.1 * math.sin(now * 13.0)
    if light.kind == "bulb":
        return L.bulbs[(light.floor, light.seed)].level(now)
    return strobe_level(now, light.seed * 1.3)


def _fireplace_flames(L: "Lighting", v: View) -> None:
    """A few flickering flame tongues in each visible fireplace (additive)."""
    for fx, fy in L.plan.fireplaces.get(v.floor, []):
        x, y = _screen(v.cam, (fx + 1) * T, (fy + 1) * T - 6)
        if not L.screen.get_rect().inflate(100, 100).collidepoint(x, y):
            continue
        for k in range(4):
            h = 0.6 + 0.4 * abs(math.sin(v.now * (6 + k) + k * 1.9))
            flame = L.glow(("g", 12, (1.0, 0.55, 0.15)), L._glow_base(12, (1.0, 0.55, 0.15)), h)
            L.add(flame, (x - 15 + k * 10, y - int(6 * h)))


def draw_effects(lighting: "Lighting") -> None:
    """Screen effect on top of the world (under the HUD): a still, dark vignette."""
    lighting.screen.blit(lighting.vignette(), (0, 0))
