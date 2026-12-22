"""The Hunter's radar (v13, client only): a small round scope in the top-right corner.

It shows nothing but ``EVENT prop_bump`` blips: a red dot where a Survivor bumped something (v22: furniture,
stairs or a prop), placed
relative to the Hunter (north up), pulsing and fading out over BLIP_LIFE seconds. The blip stays at
the spot of the bump: it never follows anyone. The server sends ``prop_bump`` only to the Hunter and
only for bumps he could hear (PROTOCOL.md "Noise"), so the radar shows exactly what he already heard.
Survivors and Spectators never get the event and never see a radar.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import pygame

from common import config

RADAR_RANGE = config.BUMP_RANGE   # v22: world px from the Hunter to the rim = BUMP_HEARING_TILES (30 tiles)
RIM_GAP = 5                       # px between the rim and the farthest dot
BLIP_LIFE = 3.0            # s a blip pulses and fades
SWEEP_PERIOD = 2.4         # s per turn of the sweep line
MIN_SIZE, MAX_SIZE = 96, 136
SIZE_FRACTION = 0.18       # of the smaller screen side (720 px tall -> 130 px)
MAX_BLIPS = 12

BACK = (8, 6, 10, 170)
RIM = (120, 26, 26, 200)
RING = (120, 30, 30, 60)
SWEEP = (200, 40, 40)
BLIP = (255, 46, 46)


@dataclass
class Blip:
    """Where a bump happened (world px) and when we heard of it (monotonic s)."""

    x: float
    y: float
    floor: int
    born: float


def radar_size(screen_w: int, screen_h: int) -> int:
    """Diameter in px for this window: ~18% of the smaller side, 96-136 px."""
    return max(MIN_SIZE, min(MAX_SIZE, round(min(screen_w, screen_h) * SIZE_FRACTION)))


def blip_offset(bx: float, by: float, hx: float, hy: float, radius: float) -> tuple[float, float]:
    """Screen offset from the radar centre for a blip at (bx, by) seen from the Hunter at (hx, hy).

    Same direction as in the world (north up); the distance is drawn on a square-root scale so the
    30-tile range fits the small scope without near bumps bunching in the centre: 1/4 of the range is
    drawn at 1/2 of the radius, the whole range at the rim. Anything farther sticks to the rim."""
    wx, wy = bx - hx, by - hy
    d = math.hypot(wx, wy)
    if d == 0:
        return 0.0, 0.0
    edge = radius - RIM_GAP
    r = edge * math.sqrt(min(1.0, d / RADAR_RANGE))
    return wx / d * r, wy / d * r


def blip_strength(age: float) -> float:
    """0..1 brightness: a fast pulse on top of a fade from 1 to 0 over BLIP_LIFE."""
    if age < 0 or age >= BLIP_LIFE:
        return 0.0
    fade = 1.0 - age / BLIP_LIFE
    pulse = 0.65 + 0.35 * math.cos(age * 2 * math.pi * 1.6)
    return fade * pulse


class Radar:
    """Blips from EVENT prop_bump and the scope that draws them."""

    def __init__(self) -> None:
        self.blips: list[Blip] = []
        self._back: dict[int, pygame.Surface] = {}

    def add(self, x: float, y: float, floor: int, now: float) -> None:
        """A prop_bump event arrived."""
        self.blips.append(Blip(x, y, floor, now))
        del self.blips[:-MAX_BLIPS]

    def clear(self) -> None:
        """New round / round over."""
        self.blips.clear()

    def live(self, now: float) -> list[Blip]:
        """Blips still showing (old ones are dropped)."""
        self.blips = [b for b in self.blips if now - b.born < BLIP_LIFE]
        return self.blips

    def draw(self, screen: pygame.Surface, topright: tuple[int, int], hunter: tuple[float, float, int],
             now: float) -> pygame.Rect:
        """Draw the scope with its top-right corner at ``topright``; ``hunter`` = (x, y, floor)."""
        size = radar_size(*screen.get_size())
        r = size / 2
        surf = self._background(size).copy()
        c = (r, r)
        angle = (now / SWEEP_PERIOD) * 2 * math.pi
        for k in range(8):                                   # the sweep line and its fading trail
            a = angle - k * 0.07
            end = (r + math.cos(a) * (r - 3), r + math.sin(a) * (r - 3))
            pygame.draw.line(surf, (*SWEEP, max(0, 90 - k * 12)), c, end, 2 if k == 0 else 1)
        hx, hy, floor = hunter
        for b in self.live(now):
            if b.floor != floor:
                continue                                     # bumps on another floor are not drawn
            s = blip_strength(now - b.born)
            dx, dy = blip_offset(b.x, b.y, hx, hy, r)
            p = (round(r + dx), round(r + dy))
            pygame.draw.circle(surf, (*BLIP, round(70 * s)), p, 7)       # glow
            pygame.draw.circle(surf, (*BLIP, round(255 * s)), p, 3)
        pygame.draw.circle(surf, (230, 210, 200, 200), (round(r), round(r)), 2)  # the Hunter
        rect = surf.get_rect(topright=topright)
        screen.blit(surf, rect)
        return rect

    def _background(self, size: int) -> pygame.Surface:
        """The dark disc, range rings and cross hairs (cached per size)."""
        if size not in self._back:
            r = size / 2
            s = pygame.Surface((size, size), pygame.SRCALPHA)
            pygame.draw.circle(s, BACK, (r, r), r)
            for f in (0.33, 0.66):
                pygame.draw.circle(s, RING, (r, r), r * f, 1)
            pygame.draw.line(s, RING, (r, 4), (r, size - 4))
            pygame.draw.line(s, RING, (4, r), (size - 4, r))
            pygame.draw.circle(s, RIM, (r, r), r, 2)
            self._back[size] = s
        return self._back[size]
