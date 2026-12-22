"""Client-only horror atmosphere: flickering lights, screen shake, scratch marks.

Pure visuals driven by what STATE/EVENT already tell the client (no rules, no
networking): the server never knows about any of this.
"""
from __future__ import annotations

import math
import random

import pygame

SCRATCH_SECONDS = 10.0      # scratch marks fade out over this long
SCRATCH_SPACING = 26.0      # px the Hunter must move between two sets of marks
MAX_SCRATCHES = 120


class Flicker:
    """Light level 0..1: a slight shimmer, and every 4-12 s a short burst of flickering."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self.rng = rng or random.Random()
        self.next_burst = 0.0
        self.burst_until = 0.0

    def level(self, now: float) -> float:
        """Multiply light radii by this."""
        if self.next_burst == 0.0:
            self.next_burst = now + self.rng.uniform(4, 12)
        if now >= self.next_burst:
            self.burst_until = now + self.rng.uniform(0.25, 0.6)
            self.next_burst = now + self.rng.uniform(4, 12)
        if now < self.burst_until:
            return self.rng.choice((0.35, 0.55, 0.8, 1.0))  # the bulb is dying
        return 0.95 + 0.05 * math.sin(now * 13.0) * math.sin(now * 7.3)


class Shake:
    """Camera shake that decays over its duration (jump scare on a catch)."""

    def __init__(self, rng: random.Random | None = None) -> None:
        self.rng = rng or random.Random()
        self.until = 0.0
        self.duration = 1.0
        self.strength = 0.0

    def start(self, now: float, strength: float, duration: float) -> None:
        """Begin a shake (a stronger running one is kept)."""
        if now < self.until and self.strength >= strength:
            return
        self.until, self.duration, self.strength = now + duration, duration, strength

    def offset(self, now: float) -> tuple[int, int]:
        """Pixel offset to add to the camera this frame."""
        if now >= self.until:
            return 0, 0
        amp = self.strength * (self.until - now) / self.duration
        return int(self.rng.uniform(-amp, amp)), int(self.rng.uniform(-amp, amp))


class ScratchMarks:
    """Claw marks the Hunter leaves on the floor wherever the client has seen them walk."""

    def __init__(self) -> None:
        self.marks: list[tuple[float, float, float, float]] = []  # (time, x, y, angle)
        self._last: tuple[float, float] | None = None

    def track(self, now: float, pos: tuple[float, float] | None) -> None:
        """Feed the Hunter's displayed position (None when not visible)."""
        self.marks = [m for m in self.marks if now - m[0] < SCRATCH_SECONDS][-MAX_SCRATCHES:]
        if pos is None:
            self._last = None
            return
        if self._last is None:
            self._last = pos
            return
        dx, dy = pos[0] - self._last[0], pos[1] - self._last[1]
        if math.hypot(dx, dy) >= SCRATCH_SPACING:
            self.marks.append((now, pos[0], pos[1], math.atan2(dy, dx)))
            self._last = pos

    def draw(self, screen: pygame.Surface, now: float, cam: tuple[int, int]) -> None:
        """Three parallel gouges per mark, fading with age."""
        for t, x, y, angle in self.marks:
            fade = max(0.0, 1.0 - (now - t) / SCRATCH_SECONDS)
            color = (int(70 + 60 * fade), int(20 + 10 * fade), int(18 + 8 * fade))
            ca, sa = math.cos(angle), math.sin(angle)
            for k in (-1, 0, 1):  # offset sideways (perpendicular to the walking direction)
                ox, oy = -sa * 5 * k, ca * 5 * k
                x0, y0 = x + ox - ca * 7, y + oy - sa * 7
                x1, y1 = x + ox + ca * 7, y + oy + sa * 7
                pygame.draw.line(screen, color, (x0 - cam[0], y0 - cam[1]), (x1 - cam[0], y1 - cam[1]), 2)


SPLATTER_SECONDS = 1.6           # blood on the screen fades out over this long


class Haunting:
    """Haunted-house visuals driven by what the client already receives (client only, no rules):
    blood left where someone was caught, the Hunter's axe swing and blood sprayed over the screen of
    the victim and the Hunter. (Their sounds: client/sound_director.py.)"""

    def __init__(self, rng: random.Random | None = None) -> None:
        self.rng = rng or random.Random()
        self.blood: list[tuple[int, float, float, int]] = []   # (floor, x, y, variant), kept for the round
        self.swings: dict[int, float] = {}                     # Hunter id -> when the swing started
        self.splatter_at = -100.0

    def new_round(self) -> None:
        """Clean house for a new round."""
        self.blood.clear()
        self.swings.clear()

    def catch(self, now: float, hunter_id: int | None, where: tuple[int, float, float] | None,
              involved: bool) -> None:
        """EVENT caught: swing the axe, leave blood at ``where`` (floor, x, y) and splatter the screen
        if we are the victim or the Hunter (``involved``)."""
        if hunter_id is not None:
            self.swings[hunter_id] = now
        if where is not None:
            floor, x, y = where
            self.blood.append((floor, x, y, len(self.blood)))
        if involved:
            self.splatter_at = now

    def splatter(self, now: float) -> float:
        """Screen-blood strength 0..1 (1 right after the catch)."""
        return max(0.0, 1.0 - (now - self.splatter_at) / SPLATTER_SECONDS)

    def blood_on(self, floor: int) -> list[tuple[float, float, int]]:
        """Blood decals (x, y, variant) on ``floor``."""
        return [(x, y, v) for f, x, y, v in self.blood if f == floor]
