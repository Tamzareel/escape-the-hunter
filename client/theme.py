"""One look for every screen: fonts, colours, buttons, panels, torn paper, the dripping title.

Client only (no networking, no rules). Fonts live in client/assets/fonts/ (SIL OFL, see the CREDITS.md
there): Creepster for the title and big headings, IM FELL English for all other text. If a font file is
missing or broken, pygame's built-in font is used instead (logged once), so the game always starts.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Callable

import pygame

from client import display
from common.logger import get_logger
from common.resources import resource_path

log = get_logger("CLIENT")

FONT_DIR = resource_path("client", "assets", "fonts")   # bundled in the .exe build too
DISPLAY_FONT = "Creepster-Regular.ttf"   # title, big headings, countdown
TEXT_FONT = "IMFeENrm28P.ttf"            # everything else (menus, HUD)

Color = tuple[int, int, int]
BG: Color = (9, 7, 10)              # near-black background
BONE: Color = (232, 224, 206)       # main text
BONE_DIM: Color = (160, 150, 134)   # secondary text
ASH: Color = (96, 88, 82)           # disabled text, faint lines
BLOOD: Color = (176, 20, 24)        # accents, borders
BLOOD_BRIGHT: Color = (232, 46, 40) # hover glow, warnings
BLOOD_DARK: Color = (70, 6, 10)     # drips, shadows
INK: Color = (44, 30, 24)           # text on paper
PAPER: Color = (199, 181, 143)      # journal page
GOOD: Color = (150, 205, 140)       # ready tick
PANEL_FILL = (14, 9, 12, 228)

_fonts: dict[tuple[int, bool], pygame.font.Font] = {}
_missing: set[str] = set()


def font(size: int, display: bool = False) -> pygame.font.Font:
    """The theme font at ``size`` px (cached). ``display`` = Creepster, else IM FELL English.
    Falls back to pygame's default font if the file is missing or unreadable."""
    key = (size, display)
    if key not in _fonts:
        name = DISPLAY_FONT if display else TEXT_FONT
        try:
            _fonts[key] = pygame.font.Font(str(FONT_DIR / name), size)
        except (OSError, pygame.error, FileNotFoundError) as exc:
            if name not in _missing:
                _missing.add(name)
                log.warning("FONT %s not usable (%s): using the default font", name, exc)
            _fonts[key] = pygame.font.Font(None, round(size * 1.25))  # the default font draws smaller
    return _fonts[key]


def text(surface: pygame.Surface, words: str, pos: tuple[int, int], size: int = 20, color: Color = BONE,
         anchor: str = "topleft", display: bool = False, shadow: bool = True) -> pygame.Rect:
    """Draw one line of text with a soft dark shadow; returns its rect."""
    f = font(size, display)
    img = f.render(words, True, color)
    rect = img.get_rect(**{anchor: pos})
    if shadow:
        shade = f.render(words, True, (0, 0, 0))
        shade.set_alpha(170)
        surface.blit(shade, rect.move(2, 2))
    surface.blit(img, rect)
    return rect


def wrap(words: str, size: int, width: int, display: bool = False) -> list[str]:
    """Split a paragraph into lines that fit ``width`` px."""
    f = font(size, display)
    lines, line = [], ""
    for word in words.split():
        trial = f"{line} {word}".strip()
        if f.size(trial)[0] <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    if line:
        lines.append(line)
    return lines


def lerp(a: Color, b: Color, t: float) -> Color:
    """Colour between ``a`` (t=0) and ``b`` (t=1)."""
    t = max(0.0, min(1.0, t))
    return (round(a[0] + (b[0] - a[0]) * t), round(a[1] + (b[1] - a[1]) * t), round(a[2] + (b[2] - a[2]) * t))


def flicker(now: float, seed: float = 0.0) -> float:
    """0..1 brightness of a failing light: mostly on, with short irregular dips."""
    t = now + seed
    base = 0.92 + 0.08 * math.sin(t * 7.3) * math.sin(t * 2.9)
    dip = math.sin(t * 0.83) * math.sin(t * 1.71 + 1.3)   # a dip only when both waves peak together
    if dip > 0.82:
        base *= 0.25 + 0.5 * abs(math.sin(t * 40))
    return max(0.0, min(1.0, base))


# --- panels and glow -----------------------------------------------------------------------
def panel(surface: pygame.Surface, rect: pygame.Rect, border: Color = BLOOD, alpha: int = 228) -> None:
    """Dark translucent panel with a thin blood-red frame and a darker inner line."""
    bg = pygame.Surface(rect.size, pygame.SRCALPHA)
    bg.fill((*PANEL_FILL[:3], alpha))
    surface.blit(bg, rect)
    pygame.draw.rect(surface, border, rect, 2, border_radius=4)
    pygame.draw.rect(surface, (40, 8, 10), rect.inflate(-8, -8), 1, border_radius=3)


def glow(surface: pygame.Surface, rect: pygame.Rect, color: Color = BLOOD_BRIGHT, strength: float = 1.0,
         spread: int = 10) -> None:
    """Soft red halo around ``rect`` (a few widening translucent outlines)."""
    halo = pygame.Surface((rect.width + spread * 2, rect.height + spread * 2), pygame.SRCALPHA)
    for i in range(spread, 0, -2):
        a = int(70 * strength * (1 - i / (spread + 1)))
        pygame.draw.rect(halo, (*color, a), halo.get_rect().inflate(-(spread - i) * 2, -(spread - i) * 2),
                         2, border_radius=8)
    surface.blit(halo, (rect.x - spread, rect.y - spread))


# --- buttons ----------------------------------------------------------------------------------
@dataclass
class Button:
    """A clickable label. ``enabled`` False = drawn grey and never activated."""

    label: str
    action: str
    rect: pygame.Rect = field(default_factory=lambda: pygame.Rect(0, 0, 260, 50))
    enabled: bool = True
    size: int = 28

    def draw(self, surface: pygame.Surface, focused: bool, now: float) -> None:
        """Dark plate; a pulsing red glow and bright text when focused (mouse or keyboard)."""
        hot = focused and self.enabled
        if hot:
            glow(surface, self.rect, BLOOD_BRIGHT, 0.75 + 0.25 * math.sin(now * 5))
        plate = pygame.Surface(self.rect.size, pygame.SRCALPHA)
        plate.fill((40, 6, 10, 235) if hot else (16, 11, 14, 215))
        surface.blit(plate, self.rect)
        edge = BLOOD_BRIGHT if hot else (BLOOD if self.enabled else (55, 45, 45))
        pygame.draw.rect(surface, edge, self.rect, 2, border_radius=4)
        color = BONE if hot else (BONE_DIM if self.enabled else ASH)
        text(surface, self.label, self.rect.center, self.size, color, "center")


BACK_ACTIONS = frozenset({"back", "cancel", "leave", "quit"})   # these buttons sound darker (v10)


def press_sound(action: str) -> str:
    """The UI sound for pressing a button: "ui_back" for Back / Cancel / Leave / Quit, else "ui_click"."""
    return "ui_back" if action in BACK_ACTIONS else "ui_click"


class ButtonGroup:
    """Buttons with one focus: arrows / Tab move it, Enter / Space press, the mouse hovers and clicks.

    ``sound(name)`` is called with "ui_hover" when the focus moves and ``press_sound(action)`` on a press.
    """

    def __init__(self, buttons: list[Button], sound: Callable[[str], None] | None = None,
                 horizontal: bool = False) -> None:
        self.buttons = buttons
        self.focus = next((i for i, b in enumerate(buttons) if b.enabled), 0)
        self.sound = sound or (lambda name: None)
        self.horizontal = horizontal

    def _move(self, step: int) -> None:
        n = len(self.buttons)
        for k in range(1, n + 1):
            i = (self.focus + step * k) % n
            if self.buttons[i].enabled:
                if i != self.focus:
                    self.focus = i
                    self.sound("ui_hover")
                return

    def handle(self, event: pygame.event.Event) -> str | None:
        """Feed one event; returns the pressed button's action, or None."""
        prev_keys = (pygame.K_LEFT, pygame.K_a) if self.horizontal else (pygame.K_UP, pygame.K_w)
        next_keys = (pygame.K_RIGHT, pygame.K_d) if self.horizontal else (pygame.K_DOWN, pygame.K_s)
        if event.type == pygame.KEYDOWN:
            if event.key in prev_keys:
                self._move(-1)
            elif event.key in next_keys or event.key == pygame.K_TAB:
                self._move(1)
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                return self.press(self.focus)
        elif event.type == pygame.MOUSEMOTION:
            for i, b in enumerate(self.buttons):
                if b.enabled and b.rect.collidepoint(event.pos) and i != self.focus:
                    self.focus = i
                    self.sound("ui_hover")
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for i, b in enumerate(self.buttons):
                if b.rect.collidepoint(event.pos):
                    return self.press(i)
        return None

    def press(self, i: int) -> str | None:
        """Activate button ``i`` if it is enabled (click sound; a darker one for Back / Cancel)."""
        if not 0 <= i < len(self.buttons) or not self.buttons[i].enabled:
            return None
        self.focus = i
        self.sound(press_sound(self.buttons[i].action))
        return self.buttons[i].action

    def draw(self, surface: pygame.Surface, now: float) -> None:
        mouse = display.mouse_pos()
        for i, b in enumerate(self.buttons):
            b.draw(surface, i == self.focus or (b.enabled and b.rect.collidepoint(mouse)), now)

    def stack(self, center_x: int, top: int, width: int = 280, height: int = 52, gap: int = 16) -> None:
        """Place the buttons in a centred column."""
        for i, b in enumerate(self.buttons):
            b.rect = pygame.Rect(0, 0, width, height)
            b.rect.midtop = (center_x, top + i * (height + gap))

    def row(self, center_x: int, top: int, width: int = 220, height: int = 50, gap: int = 18) -> None:
        """Place the buttons side by side, centred."""
        total = len(self.buttons) * width + (len(self.buttons) - 1) * gap
        for i, b in enumerate(self.buttons):
            b.rect = pygame.Rect(center_x - total // 2 + i * (width + gap), top, width, height)


# --- title, paper, backdrop (built once, cached) ------------------------------------------------
_cache: dict[Any, pygame.Surface] = {}


def dripping_title(words: str, size: int = 120, seed: int = 7) -> pygame.Surface:
    """Blood-red Creepster text with drips running down from the letters and a few scratches."""
    key = ("title", words, size, seed)
    if key in _cache:
        return _cache[key]
    rng = random.Random(seed)
    f = font(size, display=True)
    letters = f.render(words, True, BLOOD)
    w, h = letters.get_size()
    drip_room = size // 2
    surf = pygame.Surface((w + 8, h + drip_room), pygame.SRCALPHA)
    dark = f.render(words, True, BLOOD_DARK)
    surf.blit(dark, (5, 5))                          # deep shadow
    surf.blit(letters, (0, 0))
    mask = pygame.mask.from_surface(letters)
    bottoms: list[tuple[int, int]] = []               # lowest ink pixel of every few columns
    for x in range(2, w - 2, 3):
        y = next((yy for yy in range(h - 1, -1, -1) if mask.get_at((x, yy))), None)
        if y is not None:
            bottoms.append((x, y))
    for x, y in rng.sample(bottoms, min(len(bottoms), max(6, len(words) * 2))):
        length = rng.randint(size // 10, drip_room - 4)
        width = rng.choice((2, 3, 3, 4))
        pygame.draw.line(surf, BLOOD, (x, y - 2), (x, y + length), width)
        pygame.draw.circle(surf, BLOOD, (x, y + length), width)          # the drop at the end
        pygame.draw.circle(surf, (210, 60, 55), (x - 1, y + length - 1), 1)  # a wet highlight
    for _ in range(4):                                # scratches cut through the letters
        x0, y0 = rng.randint(0, w), rng.randint(h // 4, h * 3 // 4)
        x1, y1 = x0 + rng.randint(60, 160), y0 + rng.randint(-20, 20)
        pygame.draw.line(surf, (0, 0, 0, 0), (x0, y0), (x1, y1), 2)
    shine = f.render(words, True, (255, 120, 100))   # a faint lit edge on top
    shine.set_alpha(40)
    surf.blit(shine, (-1, -2))
    _cache[key] = surf
    return surf


def torn_paper(w: int, h: int, seed: int = 3) -> pygame.Surface:
    """An old journal page: yellowed paper, ragged edges, stains, faint ruled lines."""
    key = ("paper", w, h, seed)
    if key in _cache:
        return _cache[key]
    rng = random.Random(seed)
    surf = pygame.Surface((w, h), pygame.SRCALPHA)
    pts: list[tuple[int, int]] = []
    step = 14
    for x in range(0, w, step):
        pts.append((x, rng.randint(0, 9)))
    for y in range(0, h, step):
        pts.append((w - rng.randint(0, 9), y))
    for x in range(w, 0, -step):
        pts.append((x, h - rng.randint(0, 12)))
    for y in range(h, 0, -step):
        pts.append((rng.randint(0, 9), y))
    pygame.draw.polygon(surf, PAPER, pts)
    paper = pygame.Surface((w, h), pygame.SRCALPHA)
    for y in range(36, h - 10, 30):                   # faint ruled lines
        pygame.draw.line(paper, (150, 130, 100, 60), (24, y), (w - 24, y))
    for _ in range(w * h // 900):                      # grain
        x, y = rng.randrange(w), rng.randrange(h)
        c = rng.randint(120, 175)
        paper.fill((c, c - 15, c - 45, rng.randint(20, 60)), (x, y, 2, 2))
    for _ in range(3):                                 # faint water stains (broken rings)
        r = rng.randint(40, 90)
        cx, cy = rng.randrange(w), rng.randrange(h)
        start = rng.uniform(0, 6.28)
        pygame.draw.arc(paper, (130, 95, 55, 40), (cx - r, cy - r, 2 * r, 2 * r), start, start + 4.2, 2)
    for _ in range(2):                                 # dried blood, near the edges
        cx = rng.choice((rng.randint(10, 70), rng.randint(w - 70, w - 10)))
        cy = rng.randrange(h)
        for _ in range(7):
            pygame.draw.circle(paper, (110, 20, 18, 80), (cx + rng.randint(-16, 16), cy + rng.randint(-12, 12)),
                               rng.randint(2, 6))
    for i in range(18):                                # burnt, darker edges
        a = 70 - i * 4
        pygame.draw.rect(paper, (60, 40, 20, max(0, a)), paper.get_rect().inflate(-i * 2, -i * 2), 1)
    surf.blit(paper, (0, 0))
    clip = pygame.Surface((w, h), pygame.SRCALPHA)    # keep only what lies inside the torn outline
    pygame.draw.polygon(clip, (255, 255, 255, 255), pts)
    surf.blit(clip, (0, 0), special_flags=pygame.BLEND_RGBA_MIN)
    _cache[key] = surf
    return surf


def backdrop(w: int, h: int, seed: int = 11) -> pygame.Surface:
    """Night sky, a haunted house silhouette with a few dim windows, dead trees and graves (no fog)."""
    key = ("backdrop", w, h, seed)
    if key in _cache:
        return _cache[key]
    rng = random.Random(seed)
    surf = pygame.Surface((w, h))
    for y in range(h):                                 # sky: almost black at the top, bruised red low
        t = y / h
        surf.fill(lerp((6, 5, 9), (28, 10, 14), t ** 1.6), (0, y, w, 1))
    moon = (int(w * 0.90), int(h * 0.12))
    halo = pygame.Surface((240, 240), pygame.SRCALPHA)
    for r in range(120, 40, -4):
        pygame.draw.circle(halo, (120, 110, 120, int(14 * (1 - r / 120) ** 1.2 * 6)), (120, 120), r)
    surf.blit(halo, (moon[0] - 120, moon[1] - 120))
    pygame.draw.circle(surf, (150, 140, 135), moon, 38)
    pygame.draw.circle(surf, (120, 110, 108), (moon[0] + 10, moon[1] - 6), 9)
    pygame.draw.circle(surf, (128, 118, 112), (moon[0] - 12, moon[1] + 12), 6)
    for _ in range(90):                                # a few stars
        surf.set_at((rng.randrange(w), rng.randrange(h // 2)), lerp((40, 36, 44), (120, 115, 125), rng.random()))
    ground = int(h * 0.80)
    sil = (3, 2, 4)
    pygame.draw.polygon(surf, sil, [(0, ground + 10)] + [(x, ground + int(8 * math.sin(x / 90)))
                                                         for x in range(0, w + 40, 40)] + [(w, h), (0, h)])
    # the house: main block, gables, a tower with a pointed roof, a chimney, a porch
    hx, hw = int(w * 0.30), int(w * 0.40)
    top = int(h * 0.44)
    pygame.draw.rect(surf, sil, (hx, top, hw, ground - top + 6))
    pygame.draw.polygon(surf, sil, [(hx - 20, top + 4), (hx + hw // 2, top - 120), (hx + hw + 20, top + 4)])
    pygame.draw.polygon(surf, sil, [(hx + 30, top - 30), (hx + 110, top - 150), (hx + 190, top - 30)])
    tx = hx + hw - 120
    pygame.draw.rect(surf, sil, (tx, top - 170, 80, 180))
    pygame.draw.polygon(surf, sil, [(tx - 14, top - 168), (tx + 40, top - 290), (tx + 94, top - 168)])
    pygame.draw.rect(surf, sil, (hx + 70, top - 210, 22, 80))   # chimney
    pygame.draw.polygon(surf, sil, [(hx - 40, ground - 70), (hx + hw + 40, ground - 70),
                                    (hx + hw + 30, ground - 60), (hx - 30, ground - 60)])  # porch roof
    for px in range(hx - 30, hx + hw + 40, 46):
        pygame.draw.rect(surf, sil, (px, ground - 62, 6, 64))
    windows = [(hx + 40, top + 40), (hx + 130, top + 40), (hx + hw - 210, top + 40), (hx + hw - 100, top + 42),
               (hx + 90, top + 140), (hx + hw - 160, top + 140), (tx + 26, top - 120), (hx + 96, top - 80)]
    for i, (wx, wy) in enumerate(windows):
        lit = i in (1, 6)                              # only two windows glow
        color = (90, 30, 14) if lit else (14, 10, 14)
        pygame.draw.rect(surf, color, (wx, wy, 30, 42))
        if lit:
            pygame.draw.rect(surf, (150, 60, 24), (wx + 4, wy + 4, 22, 34))
        pygame.draw.line(surf, sil, (wx + 15, wy), (wx + 15, wy + 42), 3)
        pygame.draw.line(surf, sil, (wx, wy + 21), (wx + 30, wy + 21), 3)
    pygame.draw.rect(surf, (10, 6, 8), (hx + hw // 2 - 22, ground - 56, 44, 60))   # the door
    for tree_x, scale in ((int(w * 0.10), 1.0), (int(w * 0.88), 0.8), (int(w * 0.22), 0.55)):
        _dead_tree(surf, rng, tree_x, ground + 8, 140 * scale, sil)
    for gx in (int(w * 0.06), int(w * 0.15), int(w * 0.76), int(w * 0.93)):         # graves
        gy = ground + rng.randint(14, 40)
        pygame.draw.rect(surf, (12, 10, 12), (gx, gy - 34, 26, 40), border_top_left_radius=12,
                         border_top_right_radius=12)
        pygame.draw.line(surf, (24, 20, 22), (gx + 13, gy - 26), (gx + 13, gy - 10), 2)
        pygame.draw.line(surf, (24, 20, 22), (gx + 7, gy - 20), (gx + 19, gy - 20), 2)
    vignette = pygame.Surface((w, h), pygame.SRCALPHA)
    for i in range(60):
        pygame.draw.rect(vignette, (0, 0, 0, int(4.0 * (60 - i) / 6)), (i * 4, i * 3, w - i * 8, h - i * 6), 4)
    surf.blit(vignette, (0, 0))
    _cache[key] = surf
    return surf


def _dead_tree(surf: pygame.Surface, rng: random.Random, x: int, y: int, height: float, color: Color) -> None:
    """A bare tree: trunk plus recursive crooked branches."""
    def branch(x0: float, y0: float, ang: float, length: float, width: int) -> None:
        x1, y1 = x0 + math.cos(ang) * length, y0 + math.sin(ang) * length
        pygame.draw.line(surf, color, (x0, y0), (x1, y1), max(1, width))
        if length > 10:
            for _ in range(2):
                branch(x1, y1, ang + rng.uniform(-0.7, 0.7), length * rng.uniform(0.55, 0.75), width - 2)
    branch(x, y, -math.pi / 2 + rng.uniform(-0.1, 0.1), height * 0.45, 10)


def hunter_silhouette(height: int) -> pygame.Surface:
    """The Hunter seen from the side as a dark shape: hooded, hunched, a long axe hanging from one hand,
    two dim red eyes. Drawn on a 100 x 200 grid and scaled (title screen)."""
    key = ("hunter", height)
    if key in _cache:
        return _cache[key]
    k = height / 200

    def P(x: float, y: float) -> tuple[float, float]:
        return x * k, y * k

    surf = pygame.Surface((round(130 * k), height), pygame.SRCALPHA)
    body = (16, 3, 6, 255)
    pygame.draw.polygon(surf, body, [P(38, 22), P(52, 10), P(66, 16), P(72, 34), P(70, 46),       # hood
                                     P(84, 62), P(90, 110), P(94, 170), P(100, 198), P(22, 198),   # cloak
                                     P(28, 150), P(26, 100), P(30, 60), P(36, 44)])
    for x in range(30, 100, 9):                                   # ragged hem
        pygame.draw.polygon(surf, body, [P(x, 196), P(x + 4, 200), P(x + 8, 196)])
    pygame.draw.polygon(surf, body, [P(80, 66), P(98, 100), P(102, 132), P(94, 134), P(88, 104)])  # arm
    pygame.draw.line(surf, (34, 16, 10, 255), P(98, 128), P(110, 196), max(2, round(4 * k)))      # axe handle
    pygame.draw.polygon(surf, (40, 28, 30, 255), [P(104, 176), P(124, 166), P(128, 190), P(110, 196)])  # head
    pygame.draw.line(surf, (110, 20, 20, 255), P(124, 168), P(128, 189), max(1, round(2 * k)))   # bloody edge
    rim = pygame.mask.from_surface(surf).outline(2)               # a dim red rim light on the edge
    if len(rim) > 2:
        pygame.draw.lines(surf, (120, 20, 24, 255), True, rim, max(1, round(1.2 * k)))
    for ex in (56, 63):                                           # eyes under the hood
        pygame.draw.circle(surf, (220, 40, 30, 255), P(ex, 30), max(1, round(1.8 * k)))
    _cache[key] = surf
    return surf


# --- small icons (HUD and lobby) ------------------------------------------------------------------
def crown(size: int = 18) -> pygame.Surface:
    """Host crown."""
    key = ("crown", size)
    if key not in _cache:
        s = pygame.Surface((size, size), pygame.SRCALPHA)
        pts = [(1, size - 4), (2, size // 3), (size * 0.3, size * 0.6), (size / 2, 2), (size * 0.7, size * 0.6),
               (size - 2, size // 3), (size - 1, size - 4)]
        pygame.draw.polygon(s, (214, 170, 70), pts)
        pygame.draw.polygon(s, (120, 80, 20), pts, 1)
        pygame.draw.circle(s, BLOOD_BRIGHT, (size // 2, size - 7), 2)
        _cache[key] = s
    return _cache[key]


def tick(surface: pygame.Surface, center: tuple[int, int], ok: bool, size: int = 18) -> None:
    """Ready tick (green check in a circle) or an empty circle."""
    cx, cy = center
    pygame.draw.circle(surface, GOOD if ok else ASH, center, size // 2, 2)
    if ok:
        pygame.draw.lines(surface, GOOD, False, [(cx - size // 4, cy), (cx - 1, cy + size // 4),
                                                 (cx + size // 3, cy - size // 4)], 3)
