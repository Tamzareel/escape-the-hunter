"""Rules engine tests (server/game_state.py), driven with a fake clock."""
from __future__ import annotations

import random

import pytest

from common import config
from server.game_state import (HUNTER, LOBBY, ROUND, SPECTATOR, SURVIVOR, GameState, Player)

T = config.TILE_SIZE
START = config.COUNTDOWN_SECONDS + 0.01      # when the round starts in these tests
RELEASED = START + config.HEAD_START + 0.01  # just after the head start


def tile(tx: float, ty: float) -> tuple[float, float]:
    """Pixel centre of a tile."""
    return (tx + 0.5) * T, (ty + 0.5) * T


def put(p: Player, pos: tuple[float, float]) -> None:
    p.x, p.y = pos


def make_round(n: int = 3, seed: int = 1) -> tuple[GameState, Player, list[Player]]:
    """n players ready up and a round starts; Survivors are parked far away in the storage room."""
    game = GameState(rng=random.Random(seed))
    players = [game.add_player(f"P{i}", now=0) for i in range(n)]
    for p in players:
        game.set_ready(p.id, True, now=0)
    assert game.start_game(game.host_id, now=0)[0]   # v9: the host starts
    game.step(0.05, now=START)
    assert game.phase == ROUND
    hunter = game.hunter
    survivors = [p for p in players if p.role == SURVIVOR]
    for i, s in enumerate(survivors):
        put(s, tile(31 + 2 * i, 20))
    game.drain_outbox()
    return game, hunter, survivors


def kinds(game: GameState) -> list[str]:
    """Message types / EVENT kinds produced since the last call."""
    out = []
    for m in game.drain_outbox():
        out.append(m.data["kind"] if m.msg_type == "EVENT" else m.msg_type)
    return out


def living_spots(game: GameState):
    return [s for s in game.house.spots if s.room_id == "living_room"]


def go_to(game: GameState, p: Player, spot, now: float) -> None:
    put(p, game.house.approach_points(spot)[0])
    game.step(0.0, now)


def inspect(game: GameState, hunter: Player, spot, now: float) -> tuple[bool, str]:
    return game.handle_action(hunter.id, {"kind": "inspect", "target": spot.id}, now)


# --- lobby / roles --------------------------------------------------------------
def test_round_starts_only_when_the_host_starts_all_ready_and_min_players() -> None:
    game = GameState(rng=random.Random(0))
    a = game.add_player("A", now=0)
    game.set_ready(a.id, True, now=0)
    assert game.start_game(a.id, now=0) == (False, "need 2 players")  # one player is not enough
    b = game.add_player("B", now=10)
    game.set_ready(b.id, True, now=10)
    game.step(0.05, now=20)
    assert game.phase == LOBBY              # v9: everyone ready is not enough, the host must START
    assert game.start_game(a.id, now=20)[0]
    game.set_ready(b.id, False, now=21)     # un-ready cancels the countdown
    game.step(0.05, now=30)
    assert game.phase == LOBBY
    game.set_ready(b.id, True, now=30)
    assert game.start_game(a.id, now=20)[0]
    game.step(0.05, now=21)
    assert game.phase != ROUND              # still counting down
    game.step(0.05, now=20 + config.COUNTDOWN_SECONDS)
    assert game.phase == ROUND
    roles = sorted(p.role for p in game.players.values())
    assert roles == [HUNTER, SURVIVOR]
    assert kinds(game).count("ROUND_START") == 2


def test_role_rotates_between_rounds() -> None:
    game = GameState(rng=random.Random(42))
    players = [game.add_player(f"P{i}", now=0) for i in range(4)]
    now, previous = 0.0, None
    for _ in range(25):
        for p in players:
            game.set_ready(p.id, True, now)
        assert game.start_game(game.host_id, now)[0]
        now += config.COUNTDOWN_SECONDS + 0.01
        game.step(0.05, now)
        assert game.phase == ROUND
        assert sum(p.role == HUNTER for p in players) == 1  # exactly one Hunter
        assert game.hunter_id != previous
        previous = game.hunter_id
        now = game.round_ends + 0.01
        game.step(0.05, now)                                 # timer ends the round
        assert game.phase == LOBBY


# --- inspections ------------------------------------------------------------------
def test_two_inspections_per_visit_then_refused_and_reset_on_reentry() -> None:
    game, hunter, _ = make_round()
    a, b, c = living_spots(game)[:3]
    t = RELEASED
    go_to(game, hunter, a, t)
    assert game.visit.room_id == "living_room" and game.visit.inspections_left == 2
    assert inspect(game, hunter, a, t)[0]
    game.step(0.05, t + config.INSPECT_TIME)
    assert "inspect_empty" in kinds(game)
    t += 2
    go_to(game, hunter, b, t)
    assert inspect(game, hunter, b, t)[0]
    game.step(0.05, t + config.INSPECT_TIME)
    t += 2
    go_to(game, hunter, c, t)
    ok, reason = inspect(game, hunter, c, t)
    assert not ok and "no inspections left" in reason
    assert game.visit.inspections_left == 0
    # standing in the living room doorway is not leaving the room
    put(hunter, tile(7, 10))
    game.step(0.0, t)
    put(hunter, game.house.approach_points(c)[0])
    game.step(0.0, t)
    assert not inspect(game, hunter, c, t)[0]
    # leave to the entrance hall and come back: new visit with 2 inspections
    put(hunter, tile(10, 12))
    game.step(0.0, t)
    assert game.visit.room_id == "entrance_hall"
    go_to(game, hunter, c, t)
    assert game.visit.room_id == "living_room" and game.visit.inspections_left == 2
    assert inspect(game, hunter, c, t)[0]


def test_inspection_freezes_hunter_for_one_second() -> None:
    game, hunter, _ = make_round()
    spot = living_spots(game)[0]
    t = RELEASED
    go_to(game, hunter, spot, t)
    inspect(game, hunter, spot, t)
    start = (hunter.x, hunter.y)
    game.set_input(hunter.id, {"dx": 1, "dy": 0})
    game.step(0.05, t + 0.5)
    assert (hunter.x, hunter.y) == start
    assert not inspect(game, hunter, spot, t + 0.5)[0]  # already inspecting
    game.step(0.05, t + config.INSPECT_TIME)            # resolves
    game.step(0.05, t + config.INSPECT_TIME + 0.05)
    assert (hunter.x, hunter.y) != start


def test_inspecting_an_occupied_spot_catches_the_survivor() -> None:
    game, hunter, survivors = make_round()
    s = survivors[0]
    spot = living_spots(game)[0]
    put(s, game.house.approach_points(spot)[0])
    assert game.handle_action(s.id, {"kind": "hide", "target": spot.id}, START + 1)[0]
    put(hunter, game.house.approach_points(spot)[1])
    game.step(0.0, RELEASED)
    assert inspect(game, hunter, spot, RELEASED)[0]
    game.step(0.05, RELEASED + config.INSPECT_TIME)
    events = kinds(game)
    assert "inspect_found" in events and "caught" in events
    assert not s.alive and s.role == SPECTATOR and not s.hidden


def test_inspect_refused_during_head_start_and_out_of_room() -> None:
    game, hunter, _ = make_round()
    spot = living_spots(game)[0]
    put(hunter, game.house.approach_points(spot)[0])
    assert not inspect(game, hunter, spot, START + 1)[0]           # head start
    game.step(0.0, RELEASED)
    kitchen_spot = next(s for s in game.house.spots if s.room_id == "kitchen")
    ok, reason = inspect(game, hunter, kitchen_spot, RELEASED)
    assert not ok and reason == "wrong room"


# --- hiding ------------------------------------------------------------------------
def test_hidden_survivor_cannot_move_and_spot_is_exclusive() -> None:
    game, hunter, survivors = make_round()
    s1, s2 = survivors
    spot = living_spots(game)[1]
    put(s1, game.house.approach_points(spot)[0])
    put(s2, game.house.approach_points(spot)[-1])
    assert game.handle_action(s1.id, {"kind": "hide", "target": spot.id}, START)[0]
    ok, reason = game.handle_action(s2.id, {"kind": "hide", "target": spot.id}, START)
    assert not ok and reason == "spot occupied"
    pos = (s1.x, s1.y)
    game.set_input(s1.id, {"dx": 1, "dy": 1})
    for i in range(10):
        game.step(0.05, START + i * 0.05)
    assert (s1.x, s1.y) == pos
    assert not game.handle_action(s1.id, {"kind": "trap"}, START)[0]
    assert game.handle_action(s1.id, {"kind": "unhide"}, START)[0]
    assert (s1.x, s1.y) == game.house.approach_points(spot)[0]


def test_hide_refused_when_too_far() -> None:
    game, _, survivors = make_round()
    ok, reason = game.handle_action(survivors[0].id, {"kind": "hide", "target": "living_room_sofa_1"}, START)
    assert not ok and reason == "out of range"


# --- traps -------------------------------------------------------------------------
def test_trap_freezes_hunter_exactly_15_seconds() -> None:
    game, hunter, survivors = make_round()
    s = survivors[0]
    spot_pos = tile(30, 12)
    put(s, spot_pos)
    assert game.handle_action(s.id, {"kind": "trap"}, START + 1)[0]
    put(s, tile(33, 22))                 # walk away so the Hunter can't touch-catch
    t = RELEASED
    put(hunter, spot_pos)
    game.step(0.0, t)
    assert hunter.frozen_until == pytest.approx(t + 15.0)
    assert "trap_triggered" in kinds(game)
    assert game.traps == {}              # used up
    game.set_input(hunter.id, {"dx": -1, "dy": 0})
    game.step(0.05, t + 14.95)
    assert (hunter.x, hunter.y) == spot_pos
    assert "hunter_unfrozen" not in kinds(game)
    game.set_input(hunter.id, {"dx": -1, "dy": 0})
    game.step(0.05, t + 15.0)
    assert "hunter_unfrozen" in kinds(game)
    assert hunter.x < spot_pos[0]        # moving again
    assert game.stats.traps_triggered == 1


def test_max_two_traps_and_not_on_spots_or_doors() -> None:
    game, _, survivors = make_round()
    s = survivors[0]
    for i in range(2):
        put(s, tile(30 + i, 20))
        assert game.handle_action(s.id, {"kind": "trap"}, START)[0]
    put(s, tile(34, 20))
    ok, reason = game.handle_action(s.id, {"kind": "trap"}, START)
    assert not ok and "no traps left" in reason
    s2 = survivors[1]
    put(s2, game.house.spots[0].center)   # standing "inside" furniture
    assert not game.handle_action(s2.id, {"kind": "trap"}, START)[0]
    put(s2, tile(7, 10))                  # door tile
    assert not game.handle_action(s2.id, {"kind": "trap"}, START)[0]


# --- catching and winning ------------------------------------------------------------
def test_touch_catches_visible_survivor_and_hunter_wins_when_all_caught() -> None:
    game, hunter, survivors = make_round()
    put(hunter, tile(10, 13))
    hunter.aim = 0.0                      # facing +x
    t = RELEASED
    for s in survivors:
        put(s, (hunter.x + 20, hunter.y))
        game.step(0.0, t)
        t += 0.05
    out = game.drain_outbox()
    ends = [m for m in out if m.msg_type == "ROUND_END"]
    assert [m.data["kind"] for m in out if m.msg_type == "EVENT"].count("caught") == 2
    assert len(ends) == 1 and ends[0].data["winner"] == "HUNTER"
    assert ends[0].data["stats"]["catches"] == 2
    assert game.phase == LOBBY


def test_no_touch_catch_from_behind() -> None:
    game, hunter, survivors = make_round()
    put(hunter, tile(10, 13))
    hunter.aim = 0.0
    put(survivors[0], (hunter.x - 20, hunter.y))   # behind the Hunter: outside the cone
    game.step(0.0, RELEASED)
    assert survivors[0].alive


def test_survivors_win_when_timer_ends() -> None:
    game, _, survivors = make_round()
    game.step(0.05, game.round_ends + 0.01)
    end = next(m for m in game.drain_outbox() if m.msg_type == "ROUND_END")
    assert end.data["winner"] == "SURVIVORS" and end.data["reason"] == "time up"
    assert sorted(end.data["stats"]["survivors_left"]) == sorted(s.name for s in survivors)
    assert all(p.role == "NONE" and not p.ready for p in game.players.values())


def test_hunter_leaving_ends_round_and_last_survivor_leaving_gives_hunter_win() -> None:
    game, hunter, _ = make_round()
    game.remove_player(hunter.id, RELEASED)
    end = next(m for m in game.drain_outbox() if m.msg_type == "ROUND_END")
    assert end.data["winner"] == "SURVIVORS" and end.data["reason"] == "hunter left"

    game, hunter, survivors = make_round(seed=3)
    game.remove_player(survivors[0].id, RELEASED, reason="bye")
    assert game.phase == ROUND
    game.remove_player(survivors[1].id, RELEASED, reason="bye")
    end = next(m for m in game.drain_outbox() if m.msg_type == "ROUND_END")
    assert end.data["winner"] == "HUNTER" and end.data["reason"] == "survivors left"   # nobody was caught
    assert game.phase == LOBBY


@pytest.mark.parametrize("reason", ["bye", "left room", "kicked"])
def test_last_survivor_leaving_one_on_one_gives_hunter_win_survivors_left(reason: str) -> None:
    game, hunter, (survivor,) = make_round(n=2)
    token = survivor.session_token
    game.remove_player(survivor.id, RELEASED, reason=reason)
    ends = [m for m in game.drain_outbox() if m.msg_type == "ROUND_END"]
    assert len(ends) == 1
    assert ends[0].data["winner"] == "HUNTER" and ends[0].data["reason"] == "survivors left"
    assert ends[0].data["stats"]["catches"] == 0
    assert game.phase == LOBBY and survivor.id not in game.players
    assert game.find_by_token(token) is None                    # a player who quit can't come back as themselves


def test_caught_survivor_leaving_does_not_end_the_round() -> None:
    game, hunter, (caught, free) = make_round(n=3)
    assert not game._catch(caught, "touch", RELEASED, hunter)  # one Survivor still free
    assert caught.role == SPECTATOR and not caught.alive
    game.drain_outbox()
    game.remove_player(caught.id, RELEASED + 1, reason="bye")
    assert game.phase == ROUND
    assert "ROUND_END" not in kinds(game)
    game.remove_player(free.id, RELEASED + 2, reason="bye")    # then the last free one quits
    end = next(m for m in game.drain_outbox() if m.msg_type == "ROUND_END")
    assert end.data["winner"] == "HUNTER" and end.data["reason"] == "survivors left"


def test_last_survivor_slot_expiring_keeps_the_old_reason() -> None:
    game, hunter, (survivor,) = make_round(n=2)
    assert game.disconnect_player(survivor.id, RELEASED)        # lost connection: slot held, round goes on
    game.step(0.05, RELEASED + 1)
    assert game.phase == ROUND
    game.drain_outbox()
    game.step(0.05, RELEASED + config.RESUME_WINDOW + 0.5)
    end = next(m for m in game.drain_outbox() if m.msg_type == "ROUND_END")
    assert end.data["winner"] == "HUNTER" and end.data["reason"] == "all survivors caught"


def test_hunter_frozen_during_head_start() -> None:
    game, hunter, _ = make_round()
    pos = (hunter.x, hunter.y)
    game.set_input(hunter.id, {"dx": 1, "dy": 0})
    game.step(0.05, START + 5)
    assert (hunter.x, hunter.y) == pos
    game.step(0.05, RELEASED)
    assert (hunter.x, hunter.y) != pos


def test_player_joining_mid_round_is_spectator() -> None:
    game, _, _ = make_round()
    late = game.add_player("Late", now=RELEASED)
    assert late.role == SPECTATOR and not late.alive
