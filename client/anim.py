"""Client-only animation state: which way characters face, their walk frame, which doors look open,
and the room-name label. Nothing here is sent anywhere or changes the rules: it only turns the
positions we already receive in STATE into nicer pictures.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from client.sprites import SWING_FRAMES, WALK_FRAMES

STEP_PX = 10.0          # pixels walked per animation frame
HEAVY_STEP_PX = 22.0    # the Hunter's slow, heavy stride (same speed, fewer and longer steps)
SWING_TIME = 0.45       # seconds the Hunter's axe swing lasts after a catch
STILL_AFTER = 0.15      # seconds without movement before a character stands still
DOOR_OPEN_DIST = 60.0   # a door looks open while somebody is this close to it
DOOR_NOISE_OPEN = 1.0   # ... or for this long after a door creak ripple
ROOM_LABEL_TIME = 2.2   # seconds the room name stays on screen


@dataclass
class _Walker:
    last: tuple[float, float]
    angle: float = 0.0
    walked: float = 0.0
    moved_at: float = -1e9


@dataclass
class Animator:
    """Facing angle + walk frame per player id, derived from successive display positions."""

    walkers: dict[int, _Walker] = field(default_factory=dict)

    def update(self, positions: dict[int, tuple[float, float]], now: float,
               heavy: frozenset[int] | set[int] = frozenset()) -> dict[int, tuple[float, int]]:
        """Feed this frame's positions; returns id -> (angle in radians, frame 0..WALK_FRAMES).
        Ids in ``heavy`` (the Hunter) walk with longer, slower steps."""
        out: dict[int, tuple[float, int]] = {}
        for pid, (x, y) in positions.items():
            w = self.walkers.get(pid)
            if w is None:
                w = self.walkers[pid] = _Walker((x, y))
            dx, dy = x - w.last[0], y - w.last[1]
            dist = math.hypot(dx, dy)
            if dist > 60:          # a jump (stairs, respawn): don't animate it
                w.last = (x, y)
            elif dist > 0.3:
                w.angle = math.atan2(dy, dx)
                w.walked += dist
                w.moved_at = now
                w.last = (x, y)
            moving = now - w.moved_at < STILL_AFTER
            step = HEAVY_STEP_PX if pid in heavy else STEP_PX
            frame = int(w.walked / step) % WALK_FRAMES + 1 if moving else 0
            out[pid] = (w.angle, frame)
        for pid in list(self.walkers):  # forget players we no longer see
            if pid not in positions:
                del self.walkers[pid]
        return out


def swing_frame(started: float | None, now: float) -> int | None:
    """The Hunter's axe-swing frame (one of SWING_FRAMES) ``now``, or None when not swinging."""
    if started is None or not 0 <= now - started < SWING_TIME:
        return None
    return SWING_FRAMES[min(len(SWING_FRAMES) - 1, int((now - started) / SWING_TIME * len(SWING_FRAMES)))]


def open_doors(doors, floor: int, people: list[tuple[float, float]],
               door_noises: list[tuple[float, float]]) -> set[str]:
    """Ids of doors on ``floor`` that should *look* open: someone near them, or a recent creak there."""
    result = set()
    for door in doors:
        if door.floor != floor:
            continue
        cx, cy = door.center
        near = any(math.hypot(px - cx, py - cy) < DOOR_OPEN_DIST for px, py in people)
        creak = any(math.hypot(nx - cx, ny - cy) < DOOR_OPEN_DIST for nx, ny in door_noises)
        if near or creak:
            result.add(door.id)
    return result


@dataclass
class RoomLabel:
    """Shows a room's name for a moment when the local player walks into it."""

    room: str | None = None
    since: float = -100.0

    def update(self, room: str | None, now: float) -> None:
        """Call every frame with the room we're in (None in a doorway keeps the last one)."""
        if room and room != self.room:
            self.room, self.since = room, now

    def alpha(self, now: float) -> float:
        """0..1: fade in for 0.3 s, hold, fade out over the last 0.6 s."""
        age = now - self.since
        if age < 0 or age > ROOM_LABEL_TIME:
            return 0.0
        return min(1.0, age / 0.3, (ROOM_LABEL_TIME - age) / 0.6)
