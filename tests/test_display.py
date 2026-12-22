"""The scalable window (client/display.py): letterbox maths, mouse conversion, F11 / Alt+Enter, saved choice."""
from __future__ import annotations

import json
import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame
import pytest

from client import display
from client.display import CANVAS_SIZE, Display, convert_mouse_event, is_fullscreen_key, letterbox, to_canvas


@pytest.fixture(autouse=True)
def _pygame():
    pygame.init()
    yield
    if display.active() is not None:
        display.active().close()


# --- letterbox ---------------------------------------------------------------------------------------
@pytest.mark.parametrize("window,expected", [
    ((1280, 720), (0, 0, 1280, 720)),          # same size: 1:1
    ((1920, 1080), (0, 0, 1920, 1080)),        # same shape, bigger: fills it
    ((1920, 1200), (0, 60, 1920, 1080)),       # taller: bars top and bottom
    ((2560, 1080), (320, 0, 1920, 1080)),      # wider: bars left and right
    ((640, 360), (0, 0, 640, 360)),            # small window
    ((1000, 1000), (0, 219, 1000, 562)),       # square
])
def test_letterbox_keeps_the_aspect_ratio_and_centres(window, expected) -> None:
    box = letterbox(window)
    assert tuple(box) == expected
    assert abs(box.w / box.h - 16 / 9) < 0.01


def test_window_pixels_map_back_to_canvas_pixels() -> None:
    assert to_canvas((960, 540), (1920, 1080)) == (640, 360)        # centre stays centre
    assert to_canvas((0, 0), (1920, 1080)) == (0, 0)
    assert to_canvas((1919, 1079), (1920, 1080)) == (1279, 719)
    assert to_canvas((320 + 960, 540), (2560, 1080)) == (640, 360)  # bars on the sides are skipped
    assert to_canvas((10, 540), (2560, 1080)) == (0, 360)           # a click on a bar clamps to the edge
    assert to_canvas((320, 180), (640, 360)) == (640, 360)          # small window: scaled up


def test_round_trip_lands_on_the_same_canvas_pixel() -> None:
    window = (1700, 1000)
    box = letterbox(window)
    for cx, cy in ((0, 0), (640, 360), (1279, 719), (100, 650), (1100, 30)):
        wx = box.x + (cx + 0.5) * box.w / CANVAS_SIZE[0]
        wy = box.y + (cy + 0.5) * box.h / CANVAS_SIZE[1]
        assert to_canvas((wx, wy), window) == (cx, cy)


def test_mouse_events_are_converted_other_events_are_not() -> None:
    click = pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(960, 540), button=1)
    out = convert_mouse_event(click, (1920, 1080))
    assert out.pos == (640, 360) and out.button == 1 and out.type == pygame.MOUSEBUTTONDOWN
    move = pygame.event.Event(pygame.MOUSEMOTION, pos=(1920 - 1, 0), rel=(30, -15), buttons=(0, 0, 0))
    out = convert_mouse_event(move, (1920, 1080))
    assert out.pos == (1279, 0) and out.rel == (20, -10)
    key = pygame.event.Event(pygame.KEYDOWN, key=pygame.K_e, mod=0)
    assert convert_mouse_event(key, (1920, 1080)) is key
    wheel = pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=1)
    assert convert_mouse_event(wheel, (1920, 1080)) is wheel


def test_f11_and_alt_enter_toggle_fullscreen_but_plain_enter_does_not() -> None:
    key = lambda k, mod=0: pygame.event.Event(pygame.KEYDOWN, key=k, mod=mod)   # noqa: E731
    assert is_fullscreen_key(key(pygame.K_F11))
    assert is_fullscreen_key(key(pygame.K_RETURN, pygame.KMOD_LALT))
    assert is_fullscreen_key(key(pygame.K_KP_ENTER, pygame.KMOD_RALT))
    assert not is_fullscreen_key(key(pygame.K_RETURN))                  # Enter alone = start / confirm
    assert not is_fullscreen_key(pygame.event.Event(pygame.KEYUP, key=pygame.K_F11, mod=0))


# --- the saved choice --------------------------------------------------------------------------------
def test_fullscreen_choice_is_saved_without_touching_other_sections(tmp_path) -> None:
    path = tmp_path / "client_settings.json"
    assert display.load_fullscreen(path) is False                       # no file: windowed
    path.write_text(json.dumps({"name": "Sam", "video": {"brightness": 1.2}}), encoding="utf-8")
    display.save_fullscreen(True, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data == {"name": "Sam", "video": {"brightness": 1.2}, "window": {"fullscreen": True}}
    assert display.load_fullscreen(path) is True
    display.save_fullscreen(False, path)
    assert display.load_fullscreen(path) is False
    path.write_text("not json", encoding="utf-8")
    assert display.load_fullscreen(path) is False                       # broken file: windowed, no crash


# --- a real (dummy) window -----------------------------------------------------------------------------
def test_canvas_is_scaled_into_a_resized_window_with_black_bars(tmp_path) -> None:
    d = Display(tmp_path / "s.json")
    canvas = d.open(fullscreen=False)
    assert canvas.get_size() == CANVAS_SIZE and display.active() is d
    canvas.fill((200, 0, 0))
    pygame.display.set_mode((1000, 1000), pygame.RESIZABLE)             # what a resize does to the window
    d.present()
    window = pygame.display.get_surface()
    assert window.get_at((500, 100))[:3] == (0, 0, 0)                   # bar above
    assert window.get_at((500, 500)).r > 190                          # the game, scaled (smoothed)
    assert window.get_at((500, 900))[:3] == (0, 0, 0)                   # bar below
    assert d.size == (1000, 1000)


def test_events_convert_clicks_and_swallow_the_fullscreen_key(tmp_path) -> None:
    d = Display(tmp_path / "s.json")
    d.open(fullscreen=False)
    pygame.display.set_mode((1920, 1080), pygame.RESIZABLE)
    pygame.event.clear()
    toggled = []
    d.toggle_fullscreen = lambda: toggled.append(True)                  # no real mode switch in the test
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_F11, mod=0, unicode="", scancode=0))
    pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(960, 540), button=1))
    got = [e for e in display.events() if e.type in (pygame.KEYDOWN, pygame.MOUSEBUTTONDOWN)]
    assert toggled == [True]
    assert [(e.type, e.pos) for e in got] == [(pygame.MOUSEBUTTONDOWN, (640, 360))]


def test_without_a_display_the_module_falls_back_to_plain_pygame() -> None:
    assert display.active() is None
    pygame.event.clear()
    pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(5, 6), button=1))
    assert [e.pos for e in display.events() if e.type == pygame.MOUSEBUTTONDOWN] == [(5, 6)]


def test_low_quality_uses_the_fast_pixel_scale(tmp_path) -> None:
    d = Display(tmp_path / "s.json")
    canvas = d.open(fullscreen=False)
    display.set_smooth(False)
    assert d.smooth is False
    canvas.fill((200, 0, 0))
    pygame.display.set_mode((1920, 1200), pygame.RESIZABLE)
    d.present()
    window = pygame.display.get_surface()
    assert window.get_at((960, 30))[:3] == (0, 0, 0)                    # 60 px bar on top
    assert window.get_at((960, 600))[:3] == (200, 0, 0)                 # nearest-neighbour: exact colour
