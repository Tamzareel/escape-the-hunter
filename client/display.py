"""The game window (client only): a fixed 1280x720 canvas scaled into a resizable window.

The whole game keeps drawing to one fixed-size surface (the *canvas*, ``config.SCREEN_WIDTH`` x
``config.SCREEN_HEIGHT``); nothing about the world or the game logic depends on the window. Each frame
``present()`` scales the canvas into the real window, keeping the aspect ratio with black bars
(letterbox). The window can be resized and maximized (``pygame.RESIZABLE``) and toggled to borderless
desktop fullscreen with F11 or Alt+Enter; the choice is saved in client_settings.json ("window").

``events()`` replaces ``pygame.event.get()``: it handles resize / fullscreen keys itself and converts
every mouse position from window pixels back to canvas pixels, so buttons and torch aiming work at any
size. ``mouse_pos()`` replaces ``pygame.mouse.get_pos()`` the same way.

Without an open Display (unit tests drawing to a plain Surface) the module functions fall back to
plain pygame, so nothing else has to know about scaling.
"""
from __future__ import annotations

import json
from pathlib import Path

import pygame

from client.audio import SETTINGS_FILE
from common import config
from common.logger import get_logger

log = get_logger("CLIENT")

CANVAS_SIZE = (config.SCREEN_WIDTH, config.SCREEN_HEIGHT)
MOUSE_TYPES = (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION)

_active: "Display | None" = None


# --- pure helpers (tested without a window) ---------------------------------------------------------
def letterbox(window: tuple[int, int], canvas: tuple[int, int] = CANVAS_SIZE) -> pygame.Rect:
    """Where the scaled canvas goes in a window of this size: as big as fits, same aspect ratio, centred."""
    ww, wh = max(1, window[0]), max(1, window[1])
    scale = min(ww / canvas[0], wh / canvas[1])
    w, h = max(1, round(canvas[0] * scale)), max(1, round(canvas[1] * scale))
    return pygame.Rect((ww - w) // 2, (wh - h) // 2, w, h)


def to_canvas(pos: tuple[float, float], window: tuple[int, int],
              canvas: tuple[int, int] = CANVAS_SIZE) -> tuple[int, int]:
    """A window pixel -> the canvas pixel under it. Points on the black bars clamp to the canvas edge."""
    box = letterbox(window, canvas)
    x = (pos[0] - box.x) * canvas[0] / box.w
    y = (pos[1] - box.y) * canvas[1] / box.h
    return (min(canvas[0] - 1, max(0, int(x))), min(canvas[1] - 1, max(0, int(y))))


def convert_mouse_event(event: pygame.event.Event, window: tuple[int, int]) -> pygame.event.Event:
    """A copy of a mouse event with ``pos`` (and ``rel``) in canvas pixels; other events unchanged."""
    if event.type not in MOUSE_TYPES or not hasattr(event, "pos"):
        return event
    fields = dict(event.dict)
    fields["pos"] = to_canvas(event.pos, window)
    if "rel" in fields:
        box = letterbox(window)
        fields["rel"] = (round(event.rel[0] * CANVAS_SIZE[0] / box.w), round(event.rel[1] * CANVAS_SIZE[1] / box.h))
    return pygame.event.Event(event.type, fields)


def is_fullscreen_key(event: pygame.event.Event) -> bool:
    """F11, or Alt+Enter (either Enter key)."""
    if event.type != pygame.KEYDOWN:
        return False
    if event.key == pygame.K_F11:
        return True
    return event.key in (pygame.K_RETURN, pygame.K_KP_ENTER) and bool(event.mod & pygame.KMOD_ALT)


def load_fullscreen(path: Path = SETTINGS_FILE) -> bool:
    """The saved choice (False when there is none or the file is unreadable)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).is_file() else {}
        return bool(data.get("window", {}).get("fullscreen", False))
    except (OSError, ValueError, AttributeError):
        return False


def save_fullscreen(on: bool, path: Path = SETTINGS_FILE) -> None:
    """Write the "window" section, keeping every other section of client_settings.json."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).is_file() else {}
        if not isinstance(data, dict):
            data = {}
        data["window"] = {"fullscreen": bool(on)}
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
    except (OSError, ValueError) as exc:
        log.warning("could not save the window setting to %s: %s", path, exc)


# --- the window -----------------------------------------------------------------------------------
class Display:
    """The real window plus the fixed-size canvas everything is drawn on."""

    def __init__(self, settings_path: Path = SETTINGS_FILE) -> None:
        self.settings_path = settings_path
        self.canvas = pygame.Surface(CANVAS_SIZE)
        self.window: pygame.Surface | None = None
        self.fullscreen = False
        self.smooth = True                 # smoothscale (Effects quality High) or the fast pixel scale (Low)

    def open(self, fullscreen: bool | None = None) -> pygame.Surface:
        """Open the resizable window (and go fullscreen if saved); returns the canvas to draw on."""
        global _active
        self.window = pygame.display.set_mode(CANVAS_SIZE, pygame.RESIZABLE)
        self.canvas = pygame.Surface(CANVAS_SIZE).convert()
        _active = self
        if fullscreen if fullscreen is not None else load_fullscreen(self.settings_path):
            self.set_fullscreen(True, save=False)
        log.info("WINDOW opened %dx%d, canvas %dx%d, fullscreen=%s", *self.size, *CANVAS_SIZE, self.fullscreen)
        return self.canvas

    def close(self) -> None:
        global _active
        if _active is self:
            _active = None

    @property
    def size(self) -> tuple[int, int]:
        surface = pygame.display.get_surface()
        return surface.get_size() if surface is not None else CANVAS_SIZE

    def set_fullscreen(self, on: bool, save: bool = True) -> None:
        """Borderless fullscreen at the desktop resolution, or back to a resizable 1280x720 window.

        Size (0, 0) + FULLSCREEN = the desktop size; at the desktop size pygame-ce (SDL2) uses
        borderless "desktop" fullscreen, so the screen mode is never changed. The canvas is a separate
        surface, so nothing drawn on it is lost."""
        try:
            if on:
                pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
            else:
                pygame.display.set_mode(CANVAS_SIZE, pygame.RESIZABLE)
        except pygame.error as exc:
            log.warning("WINDOW could not switch fullscreen=%s: %s", on, exc)
            return
        self.fullscreen = on
        self.window = pygame.display.get_surface()
        log.info("WINDOW fullscreen=%s, window %dx%d", on, *self.size)
        if save:
            save_fullscreen(on, self.settings_path)

    def toggle_fullscreen(self) -> None:
        self.set_fullscreen(not self.fullscreen)

    def present(self) -> None:
        """Scale the canvas into the window (black bars around it) and show it."""
        window = pygame.display.get_surface()
        if window is None:
            return
        if window.get_size() == CANVAS_SIZE:
            window.blit(self.canvas, (0, 0))                       # 1:1, nothing to scale
        else:
            box = letterbox(window.get_size())
            window.fill((0, 0, 0))
            scale = pygame.transform.smoothscale if self.smooth else pygame.transform.scale  # ~5 ms vs ~1 ms
            scale(self.canvas, box.size, window.subsurface(box))
        pygame.display.flip()

    def events(self) -> list[pygame.event.Event]:
        """``pygame.event.get()`` with the window's own keys handled and mouse positions converted."""
        out = []
        for event in pygame.event.get():
            if is_fullscreen_key(event):
                self.toggle_fullscreen()
                continue                                           # not a game key (Enter = start, ...)
            if event.type == pygame.VIDEORESIZE:
                self.window = pygame.display.get_surface()         # SDL2 resizes the surface itself
                log.info("WINDOW resized to %dx%d", *self.size)
                continue
            out.append(convert_mouse_event(event, self.size))
        return out

    def mouse_pos(self) -> tuple[int, int]:
        return to_canvas(pygame.mouse.get_pos(), self.size)


# --- what the rest of the client calls ---------------------------------------------------------------
def active() -> Display | None:
    return _active


def events() -> list[pygame.event.Event]:
    """Use instead of ``pygame.event.get()``."""
    return _active.events() if _active is not None else pygame.event.get()


def set_smooth(on: bool) -> None:
    """Smooth scaling for Effects quality High, the cheaper pixel scale for Low."""
    if _active is not None:
        _active.smooth = on


def present() -> None:
    """Use instead of ``pygame.display.flip()``."""
    if _active is not None:
        _active.present()
    else:
        pygame.display.flip()


def mouse_pos() -> tuple[int, int]:
    """Use instead of ``pygame.mouse.get_pos()``: the mouse in canvas pixels."""
    return _active.mouse_pos() if _active is not None else pygame.mouse.get_pos()
