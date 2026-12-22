"""Reconnect, slot holding, Hunter disconnect, NACK reasons and admin hooks in the rules engine."""
from __future__ import annotations

import random

import pytest

from common import config
from server.game_state import HUNTER, LOBBY, ROUND, SURVIVOR, GameState
from tests.test_rules import RELEASED, START, living_spots, make_round, put, tile

W = config.RESUME_WINDOW


def outbox(game: GameState) -> list:
    return game.drain_outbox()


def events(msgs: list, kind: str) -> list:
    return [m for m in msgs if m.msg_type == "EVENT" and m.data["kind"] == kind]


def hide(game: GameState, s, spot, now: float) -> None:
    put(s, game.house.approach_points(spot)[0])
    assert game.handle_action(s.id, {"kind": "hide", "target": spot.id}, now)[0]


def test_hidden_survivor_stays_hidden_while_disconnected_and_resumes() -> None:
    game, hunter, (s1, s2) = make_round()
    spot = living_spots(game)[0]
    hide(game, s1, spot, START + 1)
    assert game.disconnect_player(s1.id, RELEASED)
    assert not s1.connected and s1.hidden_spot == spot.id
    assert events(outbox(game), "player_disconnected")
    # the Hunter stands right at the spot, looking at it: still not in its STATE
    put(hunter, game.house.approach_points(spot)[1])
    hunter.aim = 0.0
    game.step(0.05, RELEASED + 5)
    assert s1.id not in {p["id"] for p in game.snapshot_for(hunter.id, RELEASED + 5)["visible_players"]}
    assert game.resume_player(s1.id, RELEASED + 5) is s1
    assert s1.connected and s1.hidden_spot == spot.id and s1.role == SURVIVOR
    assert events(outbox(game), "reconnect")


def test_disconnected_player_cannot_move_and_slot_expires() -> None:
    game, _, (s1, s2) = make_round()
    game.set_input(s2.id, {"dx": 1, "dy": 0})
    assert game.disconnect_player(s2.id, RELEASED)
    pos = (s2.x, s2.y)
    game.step(0.05, RELEASED + 1)
    assert (s2.x, s2.y) == pos
    game.step(0.05, RELEASED + W - 0.1)
    assert s2.id in game.players                       # still held
    game.step(0.05, RELEASED + W + 0.1)
    assert s2.id not in game.players                   # expired
    leave = events(outbox(game), "leave")
    assert leave and leave[-1].data["reason"] == "slot expired"
    assert game.find_by_token(s2.session_token) is None
    assert game.phase == ROUND                          # s1 is still free


def test_last_survivor_slot_expiring_gives_hunter_the_win() -> None:
    game, _, (s1, s2) = make_round()
    game.remove_player(s1.id, RELEASED)
    game.disconnect_player(s2.id, RELEASED)
    game.step(0.05, RELEASED + W + 0.1)
    end = next(m for m in outbox(game) if m.msg_type == "ROUND_END")
    assert end.data["winner"] == "HUNTER"


def test_lobby_disconnect_removes_player_at_once() -> None:
    game = GameState()
    a = game.add_player("A", now=0)
    assert not game.disconnect_player(a.id, 1.0)
    assert a.id not in game.players


def test_hunter_gone_30s_with_two_survivors_ends_round() -> None:
    game, hunter, _ = make_round(n=3)
    game.disconnect_player(hunter.id, RELEASED)
    game.step(0.05, RELEASED + W - 1)
    assert game.phase == ROUND
    game.step(0.05, RELEASED + W + 0.1)
    msgs = outbox(game)
    end = next(m for m in msgs if m.msg_type == "ROUND_END")
    assert end.data["winner"] == "SURVIVORS" and end.data["reason"] == "hunter disconnected"
    assert game.phase == LOBBY and hunter.id not in game.players


def test_hunter_gone_30s_with_four_players_left_picks_new_hunter() -> None:
    game, hunter, survivors = make_round(n=5)
    new_owner_trap = survivors[0]
    put(new_owner_trap, tile(30, 12))
    game.handle_action(new_owner_trap.id, {"kind": "trap"}, START + 1)
    game.disconnect_player(hunter.id, RELEASED)
    game.step(0.05, RELEASED + W + 0.1)
    msgs = outbox(game)
    replaced = events(msgs, "hunter_replaced")
    assert replaced and replaced[0].data["old_hunter_id"] == hunter.id
    new = game.hunter
    assert new is not None and new.id != hunter.id and new.role == HUNTER
    assert game.phase == ROUND and hunter.id not in game.players
    assert all(t.owner_id != new.id for t in game.traps.values())  # Hunter never owns/knows traps
    assert game.snapshot_for(new.id, RELEASED + W + 0.2)["my_traps"] == []


def test_disconnected_hunter_cannot_catch_or_trigger_traps() -> None:
    game, hunter, (s1, s2) = make_round()
    put(s2, tile(30, 12))
    game.handle_action(s2.id, {"kind": "trap"}, START + 1)
    put(s2, tile(33, 22))
    game.disconnect_player(hunter.id, RELEASED)
    put(hunter, tile(30, 12))                    # standing on the trap
    hunter.aim = 0.0
    put(s1, (hunter.x + 20, hunter.y))            # and touching a visible Survivor
    game.step(0.05, RELEASED + 1)
    assert s1.alive and game.traps


@pytest.mark.parametrize("setup,action,reason", [
    ("survivor", {"kind": "inspect", "target": "living_room_sofa_1"}, "not allowed for your role"),
    ("survivor", {"kind": "unhide"}, "not hidden"),
    ("survivor", {"kind": "dance"}, "unknown action"),
    ("survivor", {"kind": "hide", "target": 5}, "invalid action"),
    ("survivor", {"kind": "hide", "target": "nope"}, "unknown spot"),
    ("hunter", {"kind": "hide", "target": "living_room_sofa_1"}, "not allowed for your role"),
    ("hunter", {"kind": "trap"}, "not allowed for your role"),
])
def test_nack_reasons(setup: str, action: dict, reason: str) -> None:
    game, hunter, (s1, _) = make_round()
    who = s1 if setup == "survivor" else hunter
    ok, got = game.handle_action(who.id, action, RELEASED)
    assert not ok and got == reason


def test_nack_frozen_busy_head_start_and_lobby() -> None:
    game, hunter, _ = make_round()
    spot = living_spots(game)[0]
    put(hunter, game.house.approach_points(spot)[0])
    assert game.handle_action(hunter.id, {"kind": "inspect", "target": spot.id}, START + 1) == (False, "head start")
    game.step(0.0, RELEASED)
    assert game.handle_action(hunter.id, {"kind": "inspect", "target": spot.id}, RELEASED)[0]
    assert game.handle_action(hunter.id, {"kind": "inspect", "target": spot.id}, RELEASED) == (False, "busy inspecting")
    game.step(0.0, RELEASED + 1.1)
    hunter.frozen_until = RELEASED + 20
    assert game.handle_action(hunter.id, {"kind": "inspect", "target": spot.id}, RELEASED + 2) == (False, "frozen")
    lobby = GameState()
    a = lobby.add_player("A", now=0)
    assert lobby.handle_action(a.id, {"kind": "trap"}, 0) == (False, "no round running")


def test_speed_violation_is_normalised() -> None:
    game, _, (s1, _) = make_round()
    assert game.set_input(s1.id, {"dx": 50, "dy": 50})
    assert (s1.dx ** 2 + s1.dy ** 2) ** 0.5 == pytest.approx(1.0)
    x0 = s1.x
    game.step(0.05, RELEASED)
    assert abs(s1.x - x0) <= config.SURVIVOR_SPEED * 0.05 + 1e-6


def test_admin_force_start_end_and_sethunter() -> None:
    game = GameState(rng=random.Random(0))
    a, b, c = (game.add_player(n, now=0) for n in "ABC")
    assert "B will be the next Hunter" in game.set_next_hunter("b")
    assert "started" in game.force_start(now=1)          # nobody pressed READY
    assert game.phase == ROUND and game.hunter is b
    assert game.force_start(now=2) == "a round is already running"
    assert game.force_end(now=3) == "round ended"
    end = next(m for m in game.drain_outbox() if m.msg_type == "ROUND_END")
    assert end.data["winner"] == "NONE" and end.data["reason"] == "ended by admin"
    assert game.force_end(now=4) == "no round running"


@pytest.mark.parametrize("seed", range(20))
def test_hunter_rotates_even_after_rejoining_with_a_new_id(seed: int) -> None:
    game = GameState(rng=random.Random(seed))
    a, b, c = (game.add_player(n, now=0) for n in "ABC")
    game.set_next_hunter("A")
    game.force_start(now=1)
    game.force_end(now=2)
    game.remove_player(a.id, now=3, reason="connection lost")   # the old Hunter drops in the lobby...
    a2 = game.add_player("A", now=4)                              # ...and comes back with a new id
    assert a2.id != a.id
    game.force_start(now=5)
    assert game.hunter is not a2
