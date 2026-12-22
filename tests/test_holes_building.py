"""Protocol v10: building size (1-3 floors, host setting) and holes in the floor (fall, climb out, catch)."""
from __future__ import annotations

import logging
import math
import random
import wave
from pathlib import Path
from types import SimpleNamespace

import pygame
import pytest

from common import config
from common.house_map import HouseMap
from server.admin import AdminConsole
from server.game_state import HUNTER, LOBBY, ROUND, SPECTATOR, GameState, Player
from tests.test_horror_rules import noises, walk
from tests.test_portals_lobby import events, last_lobby
from tests.test_rules import RELEASED, START, make_round, put, tile

HOLE = "hole_living_room"


def hole_center(game: GameState, hole_id: str = HOLE) -> tuple[float, float]:
    return game.house.holes[hole_id].center


def run_into_hole(game: GameState, s: Player, now: float, sneak: bool = False, seconds: float = 1.0) -> float:
    """From 3 tiles west of the living-room hole, hold right (running unless ``sneak``)."""
    hx, hy = hole_center(game)
    s.floor = 0
    put(s, (hx - 3 * config.TILE_SIZE, hy))
    return walk(game, s, 1, 0, now, seconds, sneak=sneak)


def climb(game: GameState, s: Player, now: float, presses: int = config.CLIMB_PRESSES,
          gap: float = 0.2) -> list[tuple[bool, str]]:
    return [game.handle_action(s.id, {"kind": "climb_out"}, now + i * gap) for i in range(presses)]


def lobby_game(n: int = 3) -> tuple[GameState, list[Player]]:
    game = GameState(rng=random.Random(4))
    players = [game.add_player(f"P{i}", now=0) for i in range(n)]
    game.drain_outbox()
    return game, players


def set_floors(game: GameState, p: Player, floors, now: float = 1.0) -> tuple[bool, str]:
    return game.set_lobby_settings(p.id, {"action_id": 1, "hunter": "random", "duration_s": 300,
                                          "floors": floors}, now)


# --- building size -------------------------------------------------------------------------------
@pytest.mark.parametrize("floors", [1, 2, 3])
def test_host_picks_the_building_size_and_everyone_gets_it(floors: int) -> None:
    game, (a, b, c) = lobby_game()
    assert game.settings_view()["floors"] == config.DEFAULT_FLOORS == 2
    ok, detail = set_floors(game, a, floors)
    assert ok and f"{floors} floor" in detail
    assert game.house.floors == floors and len(game.house.stairs) == 2 * (floors - 1)
    assert last_lobby(game)["settings"]["floors"] == floors
    for p in (a, b, c):
        assert p.ready is False and p.floor == 0 and game.house.room_at(0, p.x, p.y) == "entrance_hall"
    for p in (a, b, c):
        game.set_ready(p.id, True, now=1)
    assert game.start_game(a.id, now=1)[0]
    game.step(0.05, 1 + config.COUNTDOWN_SECONDS + 0.01)
    starts = [m for m in game.drain_outbox() if m.msg_type == "ROUND_START"]
    assert len(starts) == 3 and all(m.data["floors"] == floors for m in starts)
    for p in (a, b, c):
        assert game.snapshot_for(p.id, 5.0)["you"]["floor"] == 0


def test_a_size_change_moves_everyone_back_to_the_hall_and_cancels_climbs() -> None:
    game, (a, b, _) = lobby_game()
    assert set_floors(game, a, 3)[0]
    landing = game.house.stairs["stairs_0_west"].landing_point
    put(b, landing)
    assert game.handle_action(b.id, {"kind": "stairs", "target": "stairs_0_west"}, 2.0)[0]
    game.step(0.05, 2.0 + config.STAIRS_TIME)
    put(b, game.house.stairs["stairs_1_west"].landing_point)
    assert game.handle_action(b.id, {"kind": "stairs", "target": "stairs_1_west"}, 3.0)[0]
    game.step(0.05, 3.0 + config.STAIRS_TIME)
    assert b.floor == 2                                  # up on the second floor...
    assert set_floors(game, a, 1, now=4.0)[0]            # ...which is gone now
    assert b.floor == 0 and b.climbing is None and game.house.room_at(0, b.x, b.y) == "entrance_hall"
    assert len({(p.x, p.y) for p in game.players.values()}) == 3   # spread over the spawn points
    assert game.handle_action(b.id, {"kind": "stairs", "target": "stairs_0_west"}, 5.0) == (False, "unknown stairs")


@pytest.mark.parametrize("floors", [0, 4, -1, "2", 2.0, True, None])
def test_bad_building_sizes_are_refused(floors) -> None:
    game, (a, _, _) = lobby_game()
    data = {"action_id": 1, "hunter": "random", "duration_s": 300}
    if floors is not None:
        data["floors"] = floors
    ok, reason = game.set_lobby_settings(a.id, data, 1.0)
    if floors is None:                                   # left out: unchanged, fine
        assert ok and game.house.floors == 2
    else:
        assert (ok, reason) == (False, "bad floors") and game.house.floors == 2


def test_only_the_host_in_the_lobby_changes_the_size() -> None:
    game, (a, b, _) = lobby_game()
    assert set_floors(game, b, 3) == (False, "not host")
    game, hunter, _ = make_round()
    host = game.players[game.host_id]
    assert set_floors(game, host, 3, now=RELEASED) == (False, "round in progress")
    assert game.house.floors == 2


def test_admin_setfloors() -> None:
    game, _ = lobby_game()
    room = SimpleNamespace(code=417, game=game)
    server = SimpleNamespace(room_for=lambda code: (room, None))
    console = AdminConsole(server)
    assert console.execute("/setfloors 3") == ["room 417: building: 3 floors"]
    assert game.house.floors == 3
    assert console.execute("/setfloors 9") == ["room 417: the building has 1-3 floors"]
    assert console.execute("/setfloors") == ["usage: /setfloors [code] <1-3>"]
    game.phase = ROUND
    assert "not during a round" in console.execute("/setfloors 1")[0] and game.house.floors == 3


def test_one_floor_building_has_no_stairs_and_portals_stay_on_the_ground_floor() -> None:
    game, players = lobby_game()
    assert set_floors(game, players[0], 1)[0]
    assert game.house.stairs == {} and len(game.house.portals) == 2
    for p in players:
        game.set_ready(p.id, True, now=1)
    game.start_game(players[0].id, now=1)
    game.step(0.05, 1 + config.COUNTDOWN_SECONDS + 0.01)
    s = next(p for p in players if p.role != HUNTER)
    portal = game.house.portals["portal_entrance_hall_west"]
    for i in range(6):                                   # every landing spot is on floor 0
        s.hidden_spot, s.teleport, s.portal_ready_at = None, None, 0.0
        put(s, portal.center)
        assert game.handle_action(s.id, {"kind": "portal", "target": portal.id}, 10.0 + i)[0]
        assert game.house.spot_by_id(s.teleport.spot_id).floor == 0


def test_three_floors_portals_can_land_on_the_second_floor() -> None:
    game, players = lobby_game()
    assert set_floors(game, players[0], 3)[0]
    for p in players:
        game.set_ready(p.id, True, now=1)
    game.start_game(players[0].id, now=1)
    game.step(0.05, 1 + config.COUNTDOWN_SECONDS + 0.01)
    s = next(p for p in players if p.role != HUNTER)
    portal = game.house.portals["portal_entrance_hall_east"]
    floors = set()
    for i in range(40):
        s.hidden_spot, s.teleport, s.portal_ready_at = None, None, 0.0
        put(s, portal.center)
        assert game.handle_action(s.id, {"kind": "portal", "target": portal.id}, 10.0 + i)[0]
        floors.add(game.house.spot_by_id(s.teleport.spot_id).floor)
    assert 2 in floors


def test_noise_two_floors_away_is_not_heard_and_the_heart_stays_calm() -> None:
    game, hunter, (s1, _) = make_round()
    game.house = HouseMap(3)
    hunter.sense_until = 1e9               # v22: footsteps only reach a Hunter while Sense runs
    put(hunter, tile(23, 13))
    hunter.floor = 0
    s1.floor = 2
    put(s1, tile(22, 13))                                # right above, two floors up
    t = walk(game, s1, 1, 0, RELEASED, 0.5)
    assert noises(game, hunter, t) == []
    s1.floor = 1                                         # one floor up: faintly, through the stairs
    t = walk(game, s1, -1, 0, t, 0.5)
    assert any(n["via_stairs"] for n in noises(game, hunter, t))
    for floor in (2, 1):                                 # v19: another floor is always calm
        s1.floor = floor
        assert game.snapshot_for(s1.id, t)["danger"] == 0.0


# --- holes: falling --------------------------------------------------------------------------------
def test_a_running_survivor_falls_in_and_stops() -> None:
    game, hunter, (s, other) = make_round()
    put(hunter, tile(14, 13))                            # entrance hall, ~480 px away (through a wall)
    put(other, (hole_center(game)[0], hole_center(game)[1] + 100))
    game.drain_outbox()
    t = run_into_hole(game, s, RELEASED)
    assert s.fall is not None and s.fall.hole_id == HOLE
    assert (s.x, s.y) == hole_center(game)               # stopped right in the hole
    fell = [m for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data["kind"] == "fell"]
    assert len(fell) == 1 and fell[0].to == [s.id]       # only the one who fell
    assert fell[0].data == {"kind": "fell", "hole_id": HOLE, "room": "living_room", "floor": 0, "presses": 5}
    assert [n["kind"] for n in noises(game, hunter, t) if n["kind"] == "fall"] == ["fall"]   # loud, the Hunter hears it
    assert not [n for n in noises(game, other, t) if n["kind"] == "fall"]                    # other Survivors don't
    you = game.snapshot_for(s.id, t)["you"]
    assert you["fallen"] == {"hole_id": HOLE, "presses": 0, "needed": 5} and you["floor"] == 0
    view = next(v for v in game.snapshot_for(s.id, t)["visible_players"] if v["id"] == s.id)
    assert view["fallen"] is True
    t = walk(game, s, -1, 0, t, 1.0)                     # INPUT is ignored while in the hole
    assert (s.x, s.y) == hole_center(game) and (s.dx, s.dy) == (0.0, 0.0)


def test_sneaking_survivors_the_hunter_and_the_lobby_never_fall() -> None:
    game, hunter, (s, _) = make_round()
    t = run_into_hole(game, s, RELEASED, sneak=True, seconds=3.0)
    assert s.fall is None and s.x > hole_center(game)[0]          # crossed the hole carefully
    hunter.floor = 0
    put(hunter, (hole_center(game)[0] - 3 * config.TILE_SIZE, hole_center(game)[1]))
    walk(game, hunter, 1, 0, t, 1.0)
    assert hunter.fall is None and hunter.x > hole_center(game)[0]  # the Hunter never falls
    lobby, players = lobby_game(2)
    hx, hy = lobby.house.holes[HOLE].center
    put(players[0], (hx - 3 * config.TILE_SIZE, hy))
    walk(lobby, players[0], 1, 0, 1.0, 1.0)
    assert players[0].fall is None and lobby.phase == LOBBY


def test_falling_also_happens_in_the_head_start() -> None:
    game, _, (s, _) = make_round()
    run_into_hole(game, s, START + 1)                    # head start: Survivors run around, and fall
    assert s.fall is not None


# --- holes: climbing out ---------------------------------------------------------------------------
def test_five_quick_presses_climb_out_back_where_you_were() -> None:
    game, _, (s, _) = make_round()
    t = run_into_hole(game, s, RELEASED)
    back = s.fall.back
    assert math.dist(back, hole_center(game)) > config.HOLE_FALL_RADIUS - 1
    answers = climb(game, s, t)
    assert answers == [(True, "1/5"), (True, "2/5"), (True, "3/5"), (True, "4/5"), (True, "climbed out")]
    assert s.fall is None and (s.x, s.y) == back and s.floor == 0
    assert game.snapshot_for(s.id, t + 1)["you"]["fallen"] is None
    t = walk(game, s, 0, 0, t + 1.0, 0.2)                # standing at the edge: no instant second fall
    assert s.fall is None


def test_slow_presses_start_again_and_other_actions_are_refused() -> None:
    game, hunter, (s, _) = make_round()
    t = run_into_hole(game, s, RELEASED)
    assert climb(game, s, t, presses=3)[-1] == (True, "3/5")
    assert game.handle_action(s.id, {"kind": "climb_out"}, t + 0.4 + 1.0) == (True, "1/5")  # > 0.8 s: again
    assert game.snapshot_for(s.id, t + 1.5)["you"]["fallen"]["presses"] == 1
    for kind in ("trap", "hide", "portal", "stairs", "lock"):
        assert game.handle_action(s.id, {"kind": kind, "target": "x"}, t + 2) == (False, "fallen")
    assert game.handle_action(hunter.id, {"kind": "climb_out"}, t + 2) == (False, "not allowed for your role")
    other = next(p for p in game.players.values() if p.role != HUNTER and p is not s)
    assert game.handle_action(other.id, {"kind": "climb_out"}, t + 2) == (False, "not fallen")


def test_the_hunter_catches_a_fallen_survivor_by_touch() -> None:
    game, hunter, (s, _) = make_round()
    t = run_into_hole(game, s, RELEASED)
    assert climb(game, s, t, presses=2)[-1] == (True, "2/5")
    hx, hy = hole_center(game)
    hunter.floor = 0
    put(hunter, (hx - 24, hy))
    hunter.aim = 0.0
    game.drain_outbox()
    game.step(0.05, t + 1.0)
    assert not s.alive and s.role == SPECTATOR and s.fall is None
    assert any(m.data["kind"] == "caught" and m.data["by"] == "touch" for m in game.drain_outbox()
               if m.msg_type == "EVENT")
    assert game.handle_action(s.id, {"kind": "climb_out"}, t + 1.1) == (False, "not allowed for your role")


def test_a_fall_is_cleared_by_the_round_end_and_kept_over_a_resume() -> None:
    game, _, (s, _) = make_round()
    t = run_into_hole(game, s, RELEASED)
    assert game.disconnect_player(s.id, t)
    assert game.resume_player(s.id, t + 3) is s and s.fall is not None   # still in the hole
    game.step(0.05, game.round_ends + 0.1)
    assert game.phase == LOBBY and s.fall is None


def test_no_trap_on_a_hole_tile() -> None:
    game, _, (s, _) = make_round()
    s.floor = 0
    hx, hy = hole_center(game)
    put(s, (hx + 10, hy))                                 # on the hole tile, but not falling (put, not run)
    assert game.handle_action(s.id, {"kind": "trap"}, RELEASED) == (False, "bad position")


# --- client --------------------------------------------------------------------------------------
def test_lobby_building_row_cycles_and_sends_floors() -> None:
    from client.lobby_menu import LobbyMenu
    from client.lobby_view import LobbyView
    lobby = {"host_id": 1, "players": [{"id": 1, "name": "A", "ready": False}],
             "settings": {"hunter_count": 1, "hunter_mode": "random", "hunters": [], "duration_s": 300, "floors": 2}}
    assert LobbyMenu.floors(lobby) == 2 and LobbyMenu.floors_label(1) == "1 floor"
    assert [LobbyMenu.cycle_floors({"settings": {"floors": f}}) for f in (1, 2, 3)] == [2, 3, 1]
    assert LobbyMenu.cycle_floors(lobby, -1) == 1
    assert LobbyMenu.floors({"settings": {"floors": 7}}) == 2          # nonsense: the default
    sounds = []
    view = LobbyView(sounds.append)
    pygame.init()
    intent = view.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_b), lobby, 1)
    assert intent == ("settings", {"duration_s": 300, "floors": 3}) and sounds == ["ui_click"]
    assert view.handle(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_t), lobby, 1) == ("settings", {"duration_s": 420})


def test_network_sends_floors_only_when_given() -> None:
    from client.network import NetworkClient
    net = NetworkClient("host", 1, "A", logging.getLogger("test"))
    sent = []
    net._send_critical = lambda t, d: sent.append((t, d)) or True
    net.send_lobby_settings(300)
    net.send_lobby_settings(300, 3)
    net.send_lobby_settings(300, hunter_count=2, hunter_mode="host", hunters=["A"])   # v16
    assert "floors" not in sent[0][1] and sent[1][1]["floors"] == 3
    assert all("hunter" not in d and "hunter_count" not in d for _, d in sent[:2])
    assert sent[2][1] == {"action_id": 3, "duration_s": 300, "hunter_count": 2, "hunter_mode": "host", "hunters": ["A"]}


def test_button_sounds_and_crossfade() -> None:
    from client import audio, theme
    assert theme.press_sound("back") == theme.press_sound("cancel") == theme.press_sound("leave") == "ui_back"
    assert theme.press_sound("join") == "ui_click"
    assert audio.crossfade(0.0, 1.0, 1.0) == pytest.approx(0.5)          # 2 s crossfade: half way after 1 s
    assert audio.crossfade(0.5, 1.0, 5.0) == 1.0 and audio.crossfade(0.3, 0.0, 5.0) == 0.0
    assert audio.CROSSFADE == 2.0 and audio.MENU != audio.UI


def _wav(name: str) -> tuple[int, int]:
    with wave.open(str(Path(__file__).resolve().parent.parent / "client" / "assets" / "sounds" / f"{name}.wav")) as w:
        return w.getnframes(), w.getframerate()


@pytest.mark.parametrize("name", ["ui_hover", "ui_click", "ui_back", "ui_error"])
def test_button_sounds_are_short(name: str) -> None:
    frames, rate = _wav(name)
    assert 0 < frames / rate < 0.3


def test_menu_track_and_fall_sounds_exist() -> None:
    frames, rate = _wav("menu_music")
    assert frames / rate >= 20                                         # a long seamless loop
    for name in ("fall_crash", "fall_crash_far", "groan"):
        assert _wav(name)[0] > 0


def test_audio_scene_crossfades_between_menu_and_game(tmp_path) -> None:
    from client.audio import Audio
    a = Audio(settings_path=tmp_path / "s.json")
    if not a.enabled:
        pytest.skip("no mixer on this machine")
    a.music(0.5, now=0.0)
    assert a.mix == 0.0                                                # menus: only the menu track
    a.scene("game")
    for i in range(1, 5):
        a.music(0.5, now=i * 0.25)
    assert a.mix == pytest.approx(0.5)
    for i in range(5, 12):
        a.music(0.5, now=i * 0.25)
    assert a.mix == 1.0
    a.scene("menu")
    a.music(0.5, now=3.1)
    assert a.mix < 1.0


def test_renderer_draws_holes_and_the_climb_bar() -> None:
    from client.renderer import Renderer
    pygame.init()
    screen = pygame.display.set_mode((400, 300))
    house = HouseMap(1)
    r = Renderer(screen, house)
    assert len(r.backgrounds) == 1
    hole = house.holes[HOLE]
    px = r.backgrounds[0].get_at((int(hole.center[0]) + r.margin, int(hole.center[1]) + r.margin))
    assert sum(px[:3]) < 60                                              # a dark pit in the floor
    r.draw_climb_bar(2, 5, 0.1)
    r.draw_players([{"id": 1, "name": "A", "x": 100, "y": 100, "role": "SURVIVOR", "fallen": True}], {}, 1, (0, 0))
