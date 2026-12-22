"""Client-only lighting (client/lighting.py): timers, settings, where the lights go, and what
each look cuts out of the darkness. No rule or protocol is involved: the server decides visibility."""

from __future__ import annotations

import os
import random
from types import SimpleNamespace
from unittest.mock import MagicMock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest

from common import config
from common.house_map import HouseMap
from client import lighting as lt
from client.lighting import (BulbFlicker, FlashlightFlicker, Lighting, LightPlan, Lightning, VideoSettings, View,
                             draw_effects, draw_scene, strobe_level)

T = config.TILE_SIZE


@pytest.fixture(scope="module")
def house() -> HouseMap:
    return HouseMap()


@pytest.fixture(scope="module")
def plan(house: HouseMap) -> LightPlan:
    return LightPlan.build(house)


@pytest.fixture
def screen() -> pygame.Surface:
    pygame.init()
    return pygame.Surface((640, 480))


# --- timers --------------------------------------------------------------------------------------
def _blackouts(flicker: FlashlightFlicker, seconds: float, danger: float) -> list[float]:
    """Length of every blackout in ``seconds`` of 60 FPS frames."""
    out, start = [], None
    for i in range(int(seconds * 60)):
        now = i / 60
        level = flicker.level(now, danger)
        if level == 0.0 and start is None:
            start = now
        elif level > 0.0 and start is not None:
            out.append(now - start)
            start = None
        if level > 0.0:
            assert 0.9 <= level <= 1.0   # small jitter only
    return out


def test_flashlight_blackouts_are_short_and_every_15_to_40_s() -> None:
    gaps = _blackouts(FlashlightFlicker(random.Random(1)), 600, 0.0)
    assert 600 / 40 - 2 <= len(gaps) <= 600 / 15 + 1
    assert all(0.08 <= g <= 0.42 for g in gaps)


def test_flashlight_blacks_out_more_often_near_the_hunter() -> None:
    calm = len(_blackouts(FlashlightFlicker(random.Random(2)), 600, 0.0))
    close = len(_blackouts(FlashlightFlicker(random.Random(2)), 600, 1.0))
    assert close > 2 * calm


def test_flashlight_gap_shrinks_when_danger_jumps() -> None:
    f = FlashlightFlicker(random.Random(3))
    f.level(0.0, 0.0)
    f.next_blackout = 39.0                      # far away while calm
    f.level(1.0, 1.0)                           # the Hunter is suddenly close
    assert f.next_blackout - 1.0 <= FlashlightFlicker.gap_cap(1.0)


def test_bulb_is_steady_then_bursts() -> None:
    bulb = BulbFlicker(5)
    levels = [bulb.level(i / 60) for i in range(60 * 60)]
    assert min(levels) == 0.0 and max(levels) >= 0.97
    assert sum(1 for lv in levels if lv >= 0.94) > 0.8 * len(levels)   # mostly on


def test_strobe_pattern() -> None:
    assert strobe_level(0.0) == 1.0
    assert strobe_level(1 / 16 + 0.001) == 0.0      # toggles 16 times a second
    assert strobe_level(2 / 16 + 0.001) == 1.0
    assert strobe_level(3.0) == 0.0                 # quiet for the rest of the 5 s cycle
    assert strobe_level(5.0) == 1.0


def test_lightning_every_30_to_90_s_then_thunder() -> None:
    sky = Lightning(random.Random(4))
    strikes, thunders = [], []
    for i in range(60 * 600):
        now = i / 60
        before = sky.struck_at
        if sky.update(now):
            thunders.append(now)
        if sky.struck_at != before:
            strikes.append(now)
    assert 600 / 90 - 1 <= len(strikes) <= 600 / 30 + 1
    assert all(30 - 0.02 <= b - a <= 90 + 0.02 for a, b in zip(strikes, strikes[1:]))
    for s in strikes[:-1]:
        assert any(0.4 - 0.02 <= t - s <= 1.5 + 0.02 for t in thunders)
    fresh = Lightning(random.Random(0))
    fresh.struck_at = 10.0
    assert fresh.flash(10.0) == 1.0 and fresh.flash(10.15) > 0 and fresh.flash(10.21) == 0.0


# --- settings ------------------------------------------------------------------------------------
def test_video_settings_round_trip_keeps_other_sections(tmp_path) -> None:
    path = tmp_path / "client_settings.json"
    path.write_text('{"sound": {"master": 0.5}, "player": {"name": "Sam"}}', encoding="utf-8")
    VideoSettings(brightness=1.3, quality="low").save(path)
    v = VideoSettings.load(path)
    assert (v.brightness, v.quality, v.high) == (1.3, "low", False)
    assert '"master": 0.5' in path.read_text(encoding="utf-8") and '"Sam"' in path.read_text(encoding="utf-8")


def test_video_settings_bad_file_gives_defaults(tmp_path) -> None:
    path = tmp_path / "client_settings.json"
    path.write_text('{"video": {"brightness": 9, "quality": "ultra"}}', encoding="utf-8")
    v = VideoSettings.load(path)
    assert v.brightness == 1.5 and v.quality == "high"
    path.write_text("not json", encoding="utf-8")
    assert VideoSettings.load(path) == VideoSettings()
    assert VideoSettings.load(tmp_path / "missing.json") == VideoSettings()


def test_brightness_changes_the_darkness() -> None:
    assert VideoSettings().dark_alpha() == lt.DARK_ALPHA
    assert VideoSettings(brightness=1.5).dark_alpha() < lt.DARK_ALPHA < VideoSettings(brightness=0.5).dark_alpha()
    assert VideoSettings(brightness=0.5).dark_alpha(lt.HIDDEN_ALPHA) <= 253


# --- where the lights go -------------------------------------------------------------------------
def test_one_fireplace_per_floor_on_a_room_wall(house: HouseMap, plan: LightPlan) -> None:
    for f in range(house.floors):
        assert len(plan.fireplaces[f]) == 1
        x, y = plan.fireplaces[f][0]
        assert house.is_wall_tile(f, x, y) and house.is_wall_tile(f, x + 1, y)
        assert sum(1 for l in plan.lights[f] if l.kind == "fire") == 1


def test_windows_sit_in_outside_walls(house: HouseMap, plan: LightPlan) -> None:
    rows = house.pixel_size[1] // T
    for f in range(house.floors):
        assert plan.windows[f]
        for w in plan.windows[f]:
            assert house.is_wall_tile(f, w.tx, w.ty)
            assert w.ty in (0, rows - 1)
            assert w.inward == (1 if w.ty == 0 else -1)
            assert not house.is_door_tile(f, w.tx, w.ty)


def test_strobes_and_bulbs(house: HouseMap, plan: LightPlan) -> None:
    for f in range(house.floors):
        kinds = [l.kind for l in plan.lights[f]]
        assert 1 <= kinds.count("strobe") <= 2
        bulbs = [l for l in plan.lights[f] if l.kind == "bulb"]
        assert bulbs
        for b in bulbs:
            assert house.room_at(f, b.x, b.y) in ("entrance_hall", "hallway")


def test_plan_is_the_same_on_every_machine(house: HouseMap, plan: LightPlan) -> None:
    assert LightPlan.build(house) == plan


# --- drawing -------------------------------------------------------------------------------------
def _view(house: HouseMap, look: str, **kw) -> View:
    hall = house.rooms["entrance_hall"]
    me = ((hall.x + 3) * T, (hall.y + hall.h / 2) * T)
    kw.setdefault("now", 1.0)
    return View(floor=0, cam=(int(me[0] - 320), int(me[1] - 240)), look=look, me=me, **kw)


def test_hidden_survivor_sees_only_a_slit(screen: pygame.Surface, house: HouseMap) -> None:
    light = Lighting(screen, house, VideoSettings(), random.Random(0))
    screen.fill((200, 200, 200))
    draw_scene(light, _view(house, "hidden"))
    assert screen.get_at((320, 240))[0] > 60          # the slit in the middle
    assert screen.get_at((320, 300))[0] < 20          # almost black around it
    assert screen.get_at((40, 240))[0] < 20


def test_survivor_cone_lights_where_the_mouse_aims(screen: pygame.Surface, house: HouseMap) -> None:
    light = Lighting(screen, house, VideoSettings(), random.Random(0))
    light.plan = LightPlan()                         # no lamps or bulbs: only the torch
    screen.fill((200, 200, 200))
    draw_scene(light, _view(house, "survivor", aim=0.0))
    ahead, behind = screen.get_at((420, 240))[0], screen.get_at((220, 240))[0]
    assert ahead > behind + 40


def test_flashlight_off_leaves_only_the_feet(screen: pygame.Surface, house: HouseMap) -> None:
    light = Lighting(screen, house, VideoSettings(), random.Random(0))
    light.plan = LightPlan()
    screen.fill((200, 200, 200))
    draw_scene(light, _view(house, "survivor", aim=0.0, flashlight_on=False))
    assert screen.get_at((420, 240))[0] < 30


def test_hunter_cone_matches_the_server(screen: pygame.Surface, house: HouseMap, monkeypatch) -> None:
    light = Lighting(screen, house, VideoSettings(), random.Random(0))
    calls = []
    real = light.cone_rays
    monkeypatch.setattr(light, "cone_rays", lambda *a: calls.append(a) or real(*a))
    v = _view(house, "hunter")
    v.hunters = [(v.me[0], v.me[1], 0.5, False, True), (v.me[0], v.me[1], 1.0, True, False)]
    draw_scene(light, v)
    assert calls[0][3:] == (0.5, config.FLASHLIGHT_ANGLE, house.torch_range)   # v17: the map's beam length
    assert calls[1][3:] == (1.0, config.LANTERN_ANGLE, house.torch_range)


def test_low_quality_skips_clipping_and_lightning(screen: pygame.Surface, house: HouseMap,
                                                        monkeypatch) -> None:
    light = Lighting(screen, house, VideoSettings(quality="low"), random.Random(0))
    monkeypatch.setattr(light, "_clipped", MagicMock(side_effect=AssertionError("clipped on Low")))
    for _ in range(5):
        draw_scene(light, _view(house, "survivor"))
    assert light.lightning.next_strike is None
    high = Lighting(screen, house, VideoSettings(quality="high"), random.Random(0))
    draw_scene(high, _view(house, "survivor"))
    assert high.lightning.next_strike is not None


def test_darkness_is_smooth_and_still(screen: pygame.Surface, house: HouseMap) -> None:
    """No grain, fog or drifting texture: unlit darkness is one flat colour and the same every frame."""
    light = Lighting(screen, house, VideoSettings(), random.Random(0))
    light.plan = LightPlan()                             # nothing lit but the Survivor
    shots = []
    for now in (1.0, 1.37, 2.9):
        screen.fill((200, 200, 200))
        draw_scene(light, _view(house, "survivor", now=now, flashlight_on=False))
        corner = {tuple(screen.get_at((x, y)))[:3] for x in range(200, 260, 3) for y in range(20, 80, 3)}
        assert len(corner) == 1                          # solid: not a single noisy pixel
        draw_effects(light)                              # the vignette: a smooth, still gradient
        shots.append([tuple(screen.get_at((x, y))) for x in range(0, 640, 7) for y in range(0, 120, 7)])
    assert shots[0] == shots[1] == shots[2]              # unlit darkness never moves (portals still pulse)
    assert not hasattr(light, "grain_tiles")


def test_no_fog_layer() -> None:
    from client.renderer import Renderer
    from client.sprites import Sprites
    assert not hasattr(Renderer, "draw_fog") and not hasattr(Sprites, "fog_texture")


def test_slow_frames_use_fewer_rays(screen: pygame.Surface, house: HouseMap) -> None:
    light = Lighting(screen, house, VideoSettings(), random.Random(0))
    light.watch_fps(40, 0.0)
    light.watch_fps(40, 1.0)
    assert light.rays == 36
    light.watch_fps(40, 2.5)
    assert light.rays == 24


def test_hunter_head_start_stays_black(monkeypatch) -> None:
    """The lighting never replaces the head-start blackout screen."""
    from client.main import GameClient
    stub = SimpleNamespace(state={"phase": "ROUND", "role": "HUNTER", "head_start_left": 4.0},
                           renderer=MagicMock(), show_net=False, reconnecting=None, disconnect_reason=None,
                           leaving_since=None, pause_open=False,
                           _draw_world=MagicMock(), _draw_overlays=MagicMock())
    monkeypatch.setattr(pygame.display, "flip", MagicMock())
    GameClient._draw(stub)
    stub.renderer.draw_blackout.assert_called_once()
    stub._draw_world.assert_not_called()
