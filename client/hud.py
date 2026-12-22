"""In-game HUD (client only): timer, who you are, survivors left, cooldown icons, floor label.

No controls are shown here (they are in Help and the Esc pause overlay). Everything is drawn
from the server's STATE; icons are drawn procedurally and cached, like client/sprites.py.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any

import pygame

from client import theme
from client.sprites import skull_icon
from common import config

ICON = 44            # cooldown / badge icon diameter (px)
LAST_MINUTE = 60.0   # the timer pulses red below this many seconds


@dataclass
class Slot:
    """One cooldown icon: ``ready`` 0..1 (1 = usable), ``wait`` seconds left, ``count`` uses left."""

    icon: str
    key: str
    ready: float = 1.0
    wait: float = 0.0
    count: int | None = None
    active: bool = False      # burning right now (Sense, Lantern, sneaking, flashlight on)
    usable: bool = True       # False = none left (drawn faded)


def heartbeat_word(danger: float) -> str:
    """v19: the heart's word for STATE.danger: only "calm" (0.0) or "pounding" (1.0)."""
    return "pounding" if danger >= 0.5 else "calm"


def hunter_slots(st: dict[str, Any], flashlight_on: bool = True) -> list[Slot]:
    """Inspections left in this room, Q Sense, R Lantern (from STATE), v17: L torch (local toggle)."""
    room = st.get("room") or {}
    left, most = room.get("inspections_left"), room.get("max", config.INSPECTIONS_PER_VISIT)
    slots = [Slot("search", "E", count=left if left is not None else most, usable=left != 0)]
    for name, key, cooldown in (("sense", "Q", config.SENSE_COOLDOWN), ("lantern", "R", config.LANTERN_COOLDOWN)):
        a = (st.get("abilities") or {}).get(name)
        if a is None:
            continue
        wait = a["ready_in"]
        slots.append(Slot("eye" if name == "sense" else "lantern", key, ready=1 - wait / cooldown, wait=wait,
                          active=a["active_left"] > 0))
    slots.append(Slot("flashlight", "L", active=flashlight_on, usable=flashlight_on))   # v17: off = blind
    return slots


def survivor_slots(me: dict[str, Any], flashlight_on: bool, sneaking: bool) -> list[Slot]:
    """Portal recharge (v12 The Maze: potions held instead, Q), traps, door lock, flashlight, sneaking
    (from STATE you + local toggles)."""
    wait = me.get("portal_ready_in") or 0.0
    traps, locks = me.get("traps_left", 0), me.get("locks_left", 0)
    potions = me.get("potions")
    if potions is not None:
        held = potions.get("held", 0)
        first = Slot("potion", "Q", count=held, usable=held > 0)
    else:
        first = Slot("portal", "E", ready=1 - wait / config.PORTAL_COOLDOWN, wait=wait)
    return [first,
            Slot("trap", "F", count=traps, usable=traps > 0),
            Slot("lock", "E", count=locks, usable=locks > 0),
            Slot("flashlight", "L", active=flashlight_on, usable=flashlight_on),
            Slot("sneak", "Shift", active=sneaking, usable=sneaking)]


class Hud:
    """Draws the round HUD onto ``screen``."""

    def __init__(self, screen: pygame.Surface) -> None:
        self.screen = screen
        self._icons: dict[tuple[str, int], pygame.Surface] = {}
        self._frame: pygame.Surface | None = None
        self._skulls = (skull_icon(9), _faded_skull(9))

    # --- timer (top centre) --------------------------------------------------------------------------
    def timer(self, seconds: float, now: float, note: str | None = None) -> None:
        """mm:ss in a cracked, blood-stained frame; pulses red during the last minute."""
        frame = self._timer_frame()
        rect = frame.get_rect(midtop=(self.screen.get_width() // 2, 8))
        urgent = seconds <= LAST_MINUTE
        pulse = 0.5 + 0.5 * math.sin(now * (6.0 if seconds <= 10 else 3.5)) if urgent else 0.0
        if urgent:
            theme.glow(self.screen, rect.inflate(-6, -6), theme.BLOOD_BRIGHT, 0.4 + 0.6 * pulse, 14)
        self.screen.blit(frame, rect)
        if urgent:
            pygame.draw.rect(self.screen, theme.lerp(theme.BLOOD, theme.BLOOD_BRIGHT, pulse), rect, 2, border_radius=6)
        s = max(0, int(math.ceil(seconds)))
        color = theme.lerp(theme.BONE, theme.BLOOD_BRIGHT, 0.35 + 0.65 * pulse) if urgent else theme.BONE
        theme.text(self.screen, f"{s // 60}:{s % 60:02d}", (rect.centerx, rect.centery + 1), 40, color, "center",
                   display=True)          # Creepster: clear lining digits (IM FELL's are old-style)
        if note:
            theme.text(self.screen, note, (rect.centerx, rect.bottom + 6), 18, theme.BONE_DIM, "midtop")

    def _timer_frame(self) -> pygame.Surface:
        if self._frame is None:
            w, h = 176, 62
            rng = random.Random(5)
            f = pygame.Surface((w, h), pygame.SRCALPHA)
            pygame.draw.rect(f, (12, 8, 10, 225), f.get_rect(), border_radius=6)
            pygame.draw.rect(f, theme.BLOOD, f.get_rect(), 2, border_radius=6)
            pygame.draw.rect(f, (50, 10, 12), f.get_rect().inflate(-8, -8), 1, border_radius=4)
            for cx, cy in ((22, 14), (w - 30, h - 16)):          # two cracks in the glass
                for _ in range(5):
                    ang, x, y = rng.uniform(0, 2 * math.pi), float(cx), float(cy)
                    for _ in range(3):
                        nx, ny = x + math.cos(ang) * rng.uniform(6, 14), y + math.sin(ang) * rng.uniform(6, 14)
                        pygame.draw.line(f, (190, 190, 200, 70), (x, y), (nx, ny), 1)
                        x, y, ang = nx, ny, ang + rng.uniform(-0.6, 0.6)
            for x in (14, 38, 120, 150):                          # blood running down from the top edge
                length = rng.randint(6, 18)
                pygame.draw.line(f, theme.BLOOD, (x, 2), (x, length), 3)
                pygame.draw.circle(f, theme.BLOOD, (x, length), 2)
            self._frame = f
        return self._frame

    # --- who you are (top left) --------------------------------------------------------------------
    def identity(self, name: str, role: str, survivors: dict[str, int] | None, status: str | None = None,
                 danger: float | None = None, beat_age: float = 9.0) -> pygame.Rect:
        """Role badge (axe / lantern / skull), name, role, the survivors left as skulls. Returns its rect."""
        rect = pygame.Rect(10, 10, 300, 78)
        theme.panel(self.screen, rect, alpha=200)
        badge = {"HUNTER": "axe", "SURVIVOR": "lantern"}.get(role, "ghost")
        tint = {"HUNTER": theme.BLOOD_BRIGHT, "SURVIVOR": (226, 180, 90)}.get(role, (170, 190, 220))
        self._plate(self.icon(badge), (rect.x + 10 + ICON // 2, rect.y + 10 + ICON // 2), tint, True)
        x = rect.x + 20 + ICON
        theme.text(self.screen, name, (x, rect.y + 6), 22, theme.BONE)
        label = {"HUNTER": "The Hunter", "SURVIVOR": "Survivor", "SPECTATOR": "Ghost"}.get(role, role.title())
        theme.text(self.screen, label, (x, rect.y + 32), 17, tint)
        if survivors and survivors.get("total"):
            left, total = survivors["left"], survivors["total"]
            sx = x
            for i in range(total):
                self.screen.blit(self._skulls[0 if i < left else 1], (sx, rect.y + 54))
                sx += 22
            theme.text(self.screen, f"{left} left", (sx + 4, rect.y + 54), 15, theme.BONE_DIM, display=True)
        if danger is not None:                          # Survivor: a heart that beats with the heartbeat sound
            beat = max(0.0, 1.0 - beat_age / 0.25)
            heart = self.icon("heart")
            size = int(26 + 8 * beat)
            img = pygame.transform.smoothscale(heart, (size, size))
            self.screen.blit(img, img.get_rect(center=(rect.right - 26, rect.y + 26)))
            word = heartbeat_word(danger)               # v19: only two states
            theme.text(self.screen, word, (rect.right - 26, rect.y + 46), 14,
                       theme.BLOOD_BRIGHT if word == "pounding" else theme.BONE_DIM, "midtop")
        if status:
            theme.text(self.screen, status, (rect.x + 6, rect.bottom + 4), 17, (170, 190, 220))
        return rect

    # --- cooldown icons (under the identity panel) ---------------------------------------------------
    def slots(self, slots: list[Slot], top: int, now: float) -> None:
        """A row of round icons: dark pie for the time left, a count badge, the key in small letters."""
        x = 10 + ICON // 2 + 4
        for s in slots:
            center = (x, top + ICON // 2)
            self._plate(self.icon(s.icon), center, theme.BLOOD_BRIGHT if s.active else (200, 190, 170),
                        s.usable and s.ready >= 1, active=s.active, now=now)
            if s.ready < 1:
                self._pie(center, 1 - max(0.0, s.ready))
                theme.text(self.screen, f"{math.ceil(s.wait)}", center, 20, theme.BONE, "center", display=True)
            if not s.usable:
                faded = pygame.Surface((ICON, ICON), pygame.SRCALPHA)
                pygame.draw.circle(faded, (0, 0, 0, 140), (ICON // 2, ICON // 2), ICON // 2)
                self.screen.blit(faded, (center[0] - ICON // 2, center[1] - ICON // 2))
            if s.count is not None:
                badge = (center[0] + ICON // 2 - 6, center[1] + ICON // 2 - 6)
                pygame.draw.circle(self.screen, theme.BLOOD if s.count else (60, 50, 50), badge, 9)
                theme.text(self.screen, str(s.count), badge, 14, theme.BONE, "center", display=True, shadow=False)
            theme.text(self.screen, s.key, (center[0], center[1] + ICON // 2 + 2), 15, theme.BONE_DIM, "midtop")
            x += ICON + 14

    def _plate(self, icon: pygame.Surface, center: tuple[int, int], tint: theme.Color, lit: bool,
               active: bool = False, now: float = 0.0) -> None:
        r = ICON // 2
        if active:
            pygame.draw.circle(self.screen, theme.BLOOD_BRIGHT, center, r + 3 + int(2 * math.sin(now * 8)), 2)
        pygame.draw.circle(self.screen, (22, 14, 16), center, r)
        pygame.draw.circle(self.screen, tint if lit else (90, 70, 66), center, r, 2)
        self.screen.blit(icon, icon.get_rect(center=center))

    def _pie(self, center: tuple[int, int], fraction: float) -> None:
        """Darken ``fraction`` of the circle, clockwise from 12 o'clock (the part still recharging)."""
        r = ICON // 2 - 2
        pts = [center]
        steps = max(2, int(40 * fraction))
        for i in range(steps + 1):
            a = -math.pi / 2 + 2 * math.pi * fraction * i / steps
            pts.append((center[0] + math.cos(a) * r, center[1] + math.sin(a) * r))
        layer = pygame.Surface((ICON, ICON), pygame.SRCALPHA)
        off = (center[0] - ICON // 2, center[1] - ICON // 2)
        pygame.draw.polygon(layer, (0, 0, 0, 175), [(x - off[0], y - off[1]) for x, y in pts])
        self.screen.blit(layer, off)

    # --- where you are (top right) ---------------------------------------------------------------------
    def place(self, floor: int, room: str | None, area: str | None = None) -> pygame.Rect:
        """Stairs icon + floor name (+ room). Returns its rect (the event list starts under it).
        v12: ``area`` replaces the floor name ("The Maze", which has one level and no stairs)."""
        floor_name = area or (config.FLOOR_NAMES[floor] if 0 <= floor < len(config.FLOOR_NAMES) else f"Floor {floor}")
        right = self.screen.get_width() - 10
        w = max(theme.font(20).size(floor_name)[0], theme.font(16).size(room or "")[0]) + 60
        rect = pygame.Rect(right - w, 10, w, 50 if room else 34)
        theme.panel(self.screen, rect, alpha=190)
        icon = self.icon("maze" if area else "stairs")
        self.screen.blit(icon, icon.get_rect(midleft=(rect.x + 6, rect.y + 17)))
        theme.text(self.screen, floor_name, (rect.x + 46, rect.y + 5), 20, theme.BONE)
        if room:
            theme.text(self.screen, room, (rect.x + 46, rect.y + 27), 16, theme.BONE_DIM)
        return rect

    # --- icons -------------------------------------------------------------------------------------------
    def icon(self, name: str, size: int = 30) -> pygame.Surface:
        """A small procedural icon (cached)."""
        key = (name, size)
        if key not in self._icons:
            self._icons[key] = draw_icon(name, size)
        return self._icons[key]


def _faded_skull(r: int) -> pygame.Surface:
    """A caught Survivor: a dark red skull with a cross."""
    s = skull_icon(r)
    red = pygame.Surface(s.get_size(), pygame.SRCALPHA)
    red.fill((120, 30, 30, 255))
    s.blit(red, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
    s.set_alpha(150)
    w, h = s.get_size()
    pygame.draw.line(s, theme.BLOOD_BRIGHT, (1, 1), (w - 2, h - 2), 2)
    pygame.draw.line(s, theme.BLOOD_BRIGHT, (w - 2, 1), (1, h - 2), 2)
    return s


def draw_icon(name: str, n: int) -> pygame.Surface:
    """Icons for the HUD: axe, lantern, ghost, heart, portal, trap, lock, eye, search, stairs,
    flashlight, sneak, potion, maze. Unknown names get a plain dot."""
    s = pygame.Surface((n, n), pygame.SRCALPHA)
    c, k = n / 2, n / 30          # centre, scale (designed on a 30 px grid)
    bone, red, gold, steel = theme.BONE, theme.BLOOD_BRIGHT, (226, 180, 90), (180, 184, 192)

    def P(x: float, y: float) -> tuple[float, float]:
        return x * k, y * k

    if name == "axe":
        pygame.draw.line(s, (130, 90, 50), P(8, 26), P(21, 5), max(2, int(3 * k)))
        pygame.draw.polygon(s, steel, [P(16, 4), P(27, 6), P(27, 15), P(20, 12)])
        pygame.draw.line(s, red, P(27, 7), P(27, 15), 2)
    elif name == "lantern":
        pygame.draw.circle(s, (gold[0], gold[1], gold[2], 70), (c, c + 2 * k), 11 * k)
        pygame.draw.rect(s, (60, 50, 40), (*P(10, 9), 10 * k, 15 * k), 2, border_radius=2)
        pygame.draw.rect(s, gold, (*P(12, 11), 6 * k, 11 * k), border_radius=2)
        pygame.draw.arc(s, (120, 110, 100), (*P(10, 2), 10 * k, 10 * k), 0, math.pi, 2)
    elif name == "ghost":
        pygame.draw.circle(s, (200, 210, 230), P(15, 12), 8 * k)
        pygame.draw.rect(s, (200, 210, 230), (*P(7, 12), 16 * k, 11 * k))
        for i in range(3):
            pygame.draw.circle(s, (200, 210, 230), P(10 + i * 5, 23), 2.6 * k)
        pygame.draw.circle(s, (20, 20, 30), P(12, 12), 2 * k)
        pygame.draw.circle(s, (20, 20, 30), P(18, 12), 2 * k)
    elif name == "heart":
        pygame.draw.circle(s, red, P(10.5, 11), 6 * k)
        pygame.draw.circle(s, red, P(19.5, 11), 6 * k)
        pygame.draw.polygon(s, red, [P(4.6, 13), P(25.4, 13), P(15, 26)])
    elif name == "portal":
        for i, col in enumerate(((120, 60, 200), (170, 110, 255), (220, 190, 255))):
            pygame.draw.circle(s, col, (c, c), (12 - i * 4) * k, 2)
        pygame.draw.circle(s, (240, 230, 255), (c, c), 2 * k)
    elif name == "trap":
        pygame.draw.circle(s, steel, (c, c), 9 * k, 2)
        for i in range(8):
            a = i * math.pi / 4
            pygame.draw.line(s, steel, (c + math.cos(a) * 9 * k, c + math.sin(a) * 9 * k),
                             (c + math.cos(a) * 13 * k, c + math.sin(a) * 13 * k), 2)
        pygame.draw.circle(s, red, (c, c), 3 * k)
    elif name == "lock":
        pygame.draw.arc(s, steel, (*P(9, 4), 12 * k, 14 * k), 0, math.pi, max(2, int(3 * k)))
        pygame.draw.rect(s, gold, (*P(7, 12), 16 * k, 13 * k), border_radius=2)
        pygame.draw.circle(s, (40, 30, 20), P(15, 17), 2 * k)
        pygame.draw.line(s, (40, 30, 20), P(15, 18), P(15, 22), 2)
    elif name == "eye":
        pygame.draw.ellipse(s, (200, 170, 240), (*P(3, 9), 24 * k, 12 * k), 2)
        pygame.draw.circle(s, (170, 110, 255), (c, c), 4.5 * k)
        pygame.draw.circle(s, (20, 10, 30), (c, c), 2 * k)
    elif name == "search":
        pygame.draw.circle(s, bone, P(13, 13), 7 * k, 2)
        pygame.draw.line(s, (150, 110, 70), P(18, 18), P(26, 26), max(2, int(3 * k)))
    elif name == "stairs":
        pts = [P(3, 26), P(3, 21), P(9, 21), P(9, 15), P(15, 15), P(15, 9), P(21, 9), P(21, 3), P(27, 3), P(27, 26)]
        pygame.draw.polygon(s, (120, 100, 90), pts)
        pygame.draw.lines(s, bone, False, pts[:-1], 2)
    elif name == "flashlight":
        pygame.draw.polygon(s, (255, 240, 180, 90), [P(16, 9), P(29, 3), P(29, 27), P(16, 21)])
        pygame.draw.rect(s, steel, (*P(3, 11), 14 * k, 8 * k), border_radius=2)
    elif name == "sneak":
        for x, y in ((9, 18), (19, 10)):
            pygame.draw.ellipse(s, bone, (*P(x - 3, y - 5), 6 * k, 10 * k))
            pygame.draw.circle(s, bone, P(x, y + 7), 2 * k)
    elif name == "potion":                       # v12: a round green flask with a cork
        pygame.draw.circle(s, (60, 255, 120, 60), P(15, 19), 11 * k)
        pygame.draw.circle(s, (150, 190, 180), P(15, 19), 8 * k)
        pygame.draw.circle(s, (70, 230, 120), P(15, 20), 6 * k)
        pygame.draw.rect(s, (150, 190, 180), (*P(13, 6), 4 * k, 6 * k))
        pygame.draw.rect(s, (120, 80, 50), (*P(12, 3), 6 * k, 4 * k), border_radius=1)
        pygame.draw.circle(s, (200, 255, 210), P(12, 16), 1.5 * k)
    elif name == "maze":                         # v12: a little maze glyph
        pygame.draw.rect(s, bone, (*P(3, 3), 24 * k, 24 * k), 2)
        for a, b in (((9, 3), (9, 20)), ((15, 9), (15, 27)), ((21, 3), (21, 20)), ((9, 20), (15, 20))):
            pygame.draw.line(s, bone, P(*a), P(*b), 2)
    else:
        pygame.draw.circle(s, bone, (c, c), 4 * k)
    return s
