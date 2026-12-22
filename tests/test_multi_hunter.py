"""v16: 1-3 Hunters per round, chosen at random (rotating) or picked by the host.

Every Hunter has their own torch, inspections, Sense / Lantern cooldowns, room cooldowns and freeze;
Hunters always see each other but never hidden Survivors or traps; the Hunters win only when every
Survivor is caught.
"""
from __future__ import annotations

import random

import pytest

from common import config
from server import visibility
from server.game_state import COUNTDOWN, HUNTER, HUNTER_WINS, LOBBY, ROUND, SURVIVOR, SURVIVORS_WIN, GameState, Player
from tests.test_horror_rules import walk
from tests.test_room_cooldown import leave_kitchen
from tests.test_rules import RELEASED, START, go_to, inspect, living_spots, put, tile


# --- helpers --------------------------------------------------------------------------------------
def lobby(n: int, seed: int = 1) -> tuple[GameState, list[Player]]:
    game = GameState(rng=random.Random(seed))
    players = [game.add_player(f"P{i}", now=0) for i in range(n)]
    game.drain_outbox()
    return game, players


def settings(game: GameState, p: Player, now: float = 0.0, **fields) -> tuple[bool, str]:
    return game.set_lobby_settings(p.id, {"action_id": 1, "duration_s": 300, **fields}, now)


def ready_all(game: GameState, now: float = 0.0) -> None:
    for p in game.players.values():
        game.set_ready(p.id, True, now=now)


def start(game: GameState, now: float = 0.0) -> None:
    ready_all(game, now)
    assert game.start_game(game.host_id, now=now)[0]
    game.step(0.05, now + START)
    assert game.phase == ROUND


def make_round(n: int = 4, hunters: int = 2, seed: int = 1, **fields) -> tuple[GameState, list[Player], list[Player]]:
    """n players, ``hunters`` Hunters; Survivors parked far away in the storage room."""
    game, players = lobby(n, seed)
    assert settings(game, players[0], hunter_count=hunters, **fields)[0]
    start(game)
    hs = game.hunters
    survivors = [p for p in players if p.role == SURVIVOR]
    for i, s in enumerate(survivors):
        put(s, tile(31 + 2 * i, 20))
    game.drain_outbox()
    return game, hs, survivors


def last(game: GameState, msg_type: str) -> list:
    return [m for m in game.drain_outbox() if m.msg_type == msg_type]


def lobby_data(game: GameState) -> dict:
    """The newest LOBBY message's data."""
    return last(game, "LOBBY")[-1].data


def events(game: GameState, kind: str) -> list:
    return [m for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data["kind"] == kind]


# --- lobby: count, mode, picks ----------------------------------------------------------------------
def test_defaults_are_one_random_hunter() -> None:
    game, _ = lobby(3)
    view = game.settings_view()
    assert (view["hunter_count"], view["hunter_mode"], view["hunters"]) == (1, "random", [])


def test_random_mode_picks_that_many_hunters_and_everyone_else_survives() -> None:
    game, hunters, survivors = make_round(n=5, hunters=3)
    assert len(hunters) == 3 and all(h.role == HUNTER for h in hunters)
    assert len(survivors) == 2 and game.survivors_total == 2
    assert len({(h.x, h.y) for h in hunters}) == 3                      # side by side, not on top of each other


def test_round_start_and_end_list_every_hunter() -> None:
    game, players = lobby(4)
    assert settings(game, players[0], hunter_count=2)[0]
    ready_all(game)
    game.start_game(players[0].id, now=0)
    game.step(0.05, START)
    starts = last(game, "ROUND_START")
    assert len(starts) == 4                                             # one per player (roles differ)
    names = [h["name"] for h in starts[0].data["hunters"]]
    assert names == [h.name for h in game.hunters] and len(names) == 2
    assert starts[0].data["hunter_name"] == names[0]
    roles = {m.to[0]: m.data["your_role"] for m in starts}
    assert sorted(roles.values()) == ["HUNTER", "HUNTER", "SURVIVOR", "SURVIVOR"]
    game.force_end(START + 1)
    end = last(game, "ROUND_END")[0].data
    assert [h["name"] for h in end["hunters"]] == names


@pytest.mark.parametrize("seed", range(10))
def test_random_hunters_rotate_between_rounds(seed: int) -> None:
    game, players = lobby(4, seed)
    assert settings(game, players[0], hunter_count=2)[0]
    rounds = []
    for r in range(4):
        game.force_start(now=10.0 * r)
        rounds.append({h.name for h in game.hunters})
        game.force_end(now=10.0 * r + 1)
    for before, after in zip(rounds, rounds[1:]):
        assert not before & after                   # 4 players, 2 Hunters: the other two take over
    counts = {p.name: sum(p.name in r for r in rounds) for p in players}
    assert set(counts.values()) == {2}              # everyone was Hunter twice in 4 rounds


def test_host_picks_become_the_hunters_and_everyone_sees_them() -> None:
    game, (a, b, c, d) = lobby(4)
    ok, detail = settings(game, a, hunter_count=2, hunter_mode="host", hunters=["p3", "P1"])
    assert ok and "P3, P1" in detail
    data = lobby_data(game)
    assert data["settings"]["hunters"] == ["P3", "P1"]   # LOBBY goes to everyone in the room
    start(game)
    assert game.hunters == [d, b]


def test_start_is_refused_until_the_host_picked_the_right_number() -> None:
    game, (a, b, c, d) = lobby(4)
    assert settings(game, a, hunter_count=2, hunter_mode="host", hunters=["P1"])[0]
    ready_all(game)
    assert game.start_game(a.id, now=0) == (False, "pick hunters")
    data = lobby_data(game)
    assert not data["can_start"] and data["start_blocker"] == "Host: pick 2 Hunters (1 picked)"
    assert settings(game, a, hunters=["P1", "P2"])[0]
    data = lobby_data(game)
    assert data["can_start"] and data["start_blocker"] is None
    assert game.start_game(a.id, now=0)[0]


def test_lowering_the_count_keeps_the_first_picks() -> None:
    game, (a, *_) = lobby(4)
    assert settings(game, a, hunter_count=3, hunter_mode="host", hunters=["P1", "P2", "P3"])[0]
    assert settings(game, a, hunter_count=1)[0]
    assert game.settings_view()["hunters"] == ["P1"]


def test_a_count_that_leaves_no_survivor_is_refused_with_a_clear_message() -> None:
    game, (a, b) = lobby(2)
    assert settings(game, a, hunter_count=2) == (False, "not enough players")
    assert game.hunter_count == 1
    game, (a, b, c) = lobby(3)
    assert settings(game, a, hunter_count=2)[0]                  # 3 players: 2 Hunters + 1 Survivor
    game.remove_player(c.id, now=1)                              # now nobody would be left
    ready_all(game, 1)
    assert game.start_game(a.id, now=1) == (False, "not enough players")
    data = lobby_data(game)
    assert data["start_blocker"] == "2 Hunters need at least 3 players"
    assert settings(game, a, hunter_count=2)[0]                  # keeping it is fine, raising it is not
    assert settings(game, a, hunter_count=3) == (False, "not enough players")
    assert settings(game, a, hunter_count=1)[0]                  # lowering always works
    assert game.start_game(a.id, now=1)[0]


def test_host_picking_everyone_cannot_start() -> None:
    game, (a, b, c) = lobby(3)
    assert settings(game, a, hunter_count=2, hunter_mode="host", hunters=["P0", "P1"])[0]
    game.remove_player(c.id, now=1)
    ready_all(game, 1)
    assert game.start_game(a.id, now=1) == (False, "not enough players")


def test_only_the_host_changes_the_hunter_settings() -> None:
    game, (a, b, c) = lobby(3)
    assert settings(game, b, hunter_count=2) == (False, "not host")
    assert settings(game, b, hunter_mode="host", hunters=["P1"]) == (False, "not host")
    assert game.settings_view()["hunter_count"] == 1 and game.settings_view()["hunter_mode"] == "random"


def test_breaking_the_picks_during_the_countdown_cancels_it() -> None:
    game, (a, b, c) = lobby(3)
    assert settings(game, a, hunter_mode="host", hunters=["P1"])[0]
    ready_all(game)
    assert game.start_game(a.id, now=0)[0] and game.phase == COUNTDOWN
    assert settings(game, a, now=1, hunters=[])[0]
    assert game.phase == LOBBY


def test_picked_player_leaving_during_the_countdown_stops_the_round() -> None:
    game, (a, b, c) = lobby(3)
    assert settings(game, a, hunter_mode="host", hunters=["P2"])[0]
    ready_all(game)
    assert game.start_game(a.id, now=0)[0]
    game.remove_player(c.id, now=1)
    game.step(0.05, START + 1)
    assert game.phase == LOBBY


# --- each Hunter on their own ----------------------------------------------------------------------
def test_each_hunter_has_their_own_two_inspections_per_room() -> None:
    game, (h1, h2), _ = make_round()
    a, b, c = living_spots(game)[:3]
    t = RELEASED
    for spot in (a, b):
        go_to(game, h1, spot, t)
        assert inspect(game, h1, spot, t)[0]
        game.step(0.05, t + config.INSPECT_TIME)
        t += 2
    go_to(game, h1, c, t)
    assert inspect(game, h1, c, t) == (False, "no inspections left")
    go_to(game, h2, c, t)
    assert h2.visit.room_id == "living_room" and h2.visit.inspections_left == 2
    assert inspect(game, h2, c, t)[0]                                   # the other Hunter still has 2
    assert game.snapshot_for(h2.id, t)["room"]["inspections_left"] == 1
    assert game.snapshot_for(h1.id, t)["room"]["inspections_left"] == 0


def test_a_trap_freezes_only_the_hunter_who_stepped_on_it() -> None:
    game, (h1, h2), (s, *_) = make_round()
    trap_at = tile(30, 12)
    put(s, trap_at)
    assert game.handle_action(s.id, {"kind": "trap"}, START + 1)[0]
    put(s, tile(33, 22))
    put(h1, trap_at)
    put(h2, tile(10, 13))
    game.step(0.0, RELEASED)
    trap = events(game, "trap_triggered")
    assert len(trap) == 1 and trap[0].data["hunter_id"] == h1.id and trap[0].data["hunter_name"] == h1.name
    assert h1.frozen_until == pytest.approx(RELEASED + config.TRAP_FREEZE) and h2.frozen_until == 0.0
    x2 = h2.x
    t = walk(game, h2, 1, 0, RELEASED, 1.0)                              # the other one keeps hunting
    assert h2.x > x2 and (h1.x, h1.y) == trap_at
    assert game.snapshot_for(h2.id, t)["frozen_left"] == 0 and game.snapshot_for(h1.id, t)["frozen_left"] > 0
    game.step(0.05, RELEASED + config.TRAP_FREEZE)
    unfrozen = events(game, "hunter_unfrozen")
    assert [m.data["hunter_id"] for m in unfrozen] == [h1.id]


def test_each_hunter_has_their_own_sense_and_lantern_cooldowns() -> None:
    game, (h1, h2), _ = make_round()
    assert game.handle_action(h1.id, {"kind": "lantern"}, RELEASED)[0]
    assert game.handle_action(h1.id, {"kind": "lantern"}, RELEASED + 1) == (False, "cooldown")
    assert game.handle_action(h2.id, {"kind": "lantern"}, RELEASED + 1)[0]      # not shared
    assert game.handle_action(h2.id, {"kind": "sense"}, RELEASED + 1)[0]
    assert game.handle_action(h1.id, {"kind": "sense"}, RELEASED + 2)[0]
    assert [m.data["hunter_id"] for m in events(game, "hunter_ability")] == [h1.id, h2.id, h2.id, h1.id]
    snap1, snap2 = game.snapshot_for(h1.id, RELEASED + 2), game.snapshot_for(h2.id, RELEASED + 2)
    assert snap1["abilities"]["lantern"]["ready_in"] < snap2["abilities"]["lantern"]["ready_in"]   # h1 used it first
    assert game.hunter_cone(RELEASED + 2, h1) == game.hunter_cone(RELEASED + 2, h2)  # both still lit at +2
    assert game.hunter_cone(RELEASED + 5.5, h1) < game.hunter_cone(RELEASED + 5.5, h2)  # h1's ran out first


def test_room_cooldowns_are_per_hunter() -> None:
    game, (h1, h2), _ = make_round()
    put(h2, tile(10, 13))
    game.step(0.05, RELEASED - 0.05)
    game.drain_outbox()
    leave_kitchen(game, h1)
    assert set(h1.room_cooldowns) == {"kitchen"} and h2.room_cooldowns == {}
    sent = [m for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data["kind"] == "room_cooldowns"]
    assert sent and all(m.to == [h1.id] for m in sent)                   # only the Hunter who left it
    assert not game.hunter_may_be_at(0, *tile(35.5, 8), h1) and game.hunter_may_be_at(0, *tile(35.5, 8), h2)


def test_any_hunter_catches_by_touch_and_the_event_names_them() -> None:
    game, (h1, h2), (s1, s2) = make_round()
    put(h1, tile(40, 20))
    put(h2, tile(10, 13))
    h2.aim = 0.0
    put(s1, (h2.x + 20, h2.y))
    game.step(0.0, RELEASED)
    caught = events(game, "caught")
    assert len(caught) == 1 and caught[0].data["hunter_id"] == h2.id and caught[0].data["hunter_name"] == h2.name
    assert game.phase == ROUND                                           # one Survivor is still free


def test_hunters_win_only_when_every_survivor_is_caught() -> None:
    game, (h1, h2), (s1, s2) = make_round()
    put(h1, tile(10, 13))
    h1.aim = 0.0
    put(h2, tile(10, 22))
    h2.aim = 0.0
    put(s1, (h1.x + 20, h1.y))
    game.step(0.0, RELEASED)
    assert game.phase == ROUND
    put(s2, (h2.x + 20, h2.y))
    game.step(0.0, RELEASED + 0.05)
    end = last(game, "ROUND_END")
    assert end and end[0].data["winner"] == HUNTER_WINS and end[0].data["reason"] == "all survivors caught"
    assert len(end[0].data["hunters"]) == 2


def test_survivors_win_at_time_up_with_one_left() -> None:
    game, hunters, (s1, s2) = make_round()
    game._catch(s1, "touch", RELEASED, hunters[0])
    game.step(0.05, game.round_ends + 0.01)
    end = last(game, "ROUND_END")[0].data
    assert end["winner"] == SURVIVORS_WIN and end["reason"] == "time up"


# --- visibility -------------------------------------------------------------------------------------
def test_hunters_always_see_each_other_but_never_hidden_survivors_or_traps() -> None:
    game, (h1, h2), (s1, s2) = make_round()
    put(h1, tile(10, 13))                                     # entrance hall
    put(h2, tile(35.5, 6))                                    # the kitchen: another room
    h2.aim = h1.aim = 0.0
    spot = living_spots(game)[0]
    go_to(game, s1, spot, START + 1)
    assert game.handle_action(s1.id, {"kind": "hide", "target": spot.id}, START + 1)[0]
    put(s2, tile(31, 20))
    assert game.handle_action(s2.id, {"kind": "trap"}, START + 1)[0]
    for now in (START + 2, RELEASED):                         # during the head start too
        snap = game.snapshot_for(h1.id, now)
        ids = {p["id"] for p in snap["visible_players"]}
        assert h2.id in ids and s1.id not in ids
        assert snap["my_traps"] == []
    mate = next(p for p in game.snapshot_for(h1.id, RELEASED)["visible_players"] if p["id"] == h2.id)
    assert mate["role"] == HUNTER and "aim" in mate and "lantern" in mate


def test_a_hunter_only_sees_survivors_in_their_own_torch() -> None:
    game, (h1, h2), (s1, s2) = make_round()
    put(h1, tile(10, 13))
    h1.aim = 0.0
    put(h2, tile(13, 13))
    h2.aim = 3.14159                                          # looking back west
    put(s1, (h1.x - 60, h1.y))                                # behind h1, in h2's torch
    seen1 = {p.id for p in visibility.visible_players(game, h1, RELEASED)}
    seen2 = {p.id for p in visibility.visible_players(game, h2, RELEASED)}
    assert s1.id not in seen1 and s1.id in seen2


def test_danger_comes_from_the_nearest_hunter() -> None:
    game, (h1, h2), (s1, _) = make_round()
    put(s1, tile(10, 20))
    put(h1, tile(40, 20))
    put(h2, tile(12, 20))
    near = visibility.danger_level(s1, h2, game.house)
    assert game.snapshot_for(s1.id, RELEASED)["danger"] == near and near > 0.5


def test_ghosts_see_who_any_hunter_sees() -> None:
    game, (h1, h2), (s1, s2, ghost) = make_round(n=5)
    game._catch(ghost, "touch", RELEASED, h1)
    put(h2, tile(10, 13))
    h2.aim = 0.0
    put(s1, (h2.x + 60, h2.y))
    put(h1, tile(40, 20))
    view = {p["id"]: p for p in game.snapshot_for(ghost.id, RELEASED)["visible_players"]}
    assert view[s1.id]["seen_by_hunter"] and not view[s2.id]["seen_by_hunter"]


# --- leaving and timeouts ---------------------------------------------------------------------------
def test_a_hunter_leaving_does_not_end_the_round_while_another_is_left() -> None:
    game, (h1, h2), _ = make_round()
    game.remove_player(h1.id, now=RELEASED)
    assert game.phase == ROUND and game.hunters == [h2]
    game.remove_player(h2.id, now=RELEASED + 1)
    end = last(game, "ROUND_END")[0].data
    assert end["winner"] == SURVIVORS_WIN and end["reason"] == "hunter left"


def test_an_expired_hunter_slot_drops_them_when_no_survivor_can_take_over() -> None:
    game, (h1, h2), (s1, s2) = make_round()
    game._catch(s1, "touch", RELEASED, h2)               # one free Survivor left: nobody takes over
    game.disconnect_player(h1.id, now=RELEASED)
    game.step(0.05, RELEASED + config.RESUME_WINDOW + 0.1)
    assert game.phase == ROUND and game.hunters == [h2] and h1.id not in game.players


def test_an_expired_hunter_is_replaced_by_a_survivor_when_enough_are_left() -> None:
    game, (h1, h2), survivors = make_round(n=6)
    assert len(survivors) == 4
    game.disconnect_player(h1.id, now=RELEASED)
    game.step(0.05, RELEASED + config.RESUME_WINDOW + 0.1)
    replaced = events(game, "hunter_replaced")
    assert replaced and replaced[0].data["old_hunter_id"] == h1.id
    new = game.players[replaced[0].data["hunter_id"]]
    assert new.role == HUNTER and new in game.hunters and len(game.hunters) == 2
    assert game.survivors_total == 3 and new.visit is not None and new.room_cooldowns == {}


# --- admin ------------------------------------------------------------------------------------------
def test_admin_picks_several_hunters_and_force_start_fills_missing_picks() -> None:
    game, (a, b, c, d) = lobby(4)
    assert "P1, P2 will be the next Hunters" in game.set_next_hunter("P1, p2")
    assert game.hunter_count == 2 and game.hunter_mode == "host"
    game.remove_player(b.id, now=1)                      # a pick left: START would say "pick hunters"
    assert "started" in game.force_start(now=2)          # the admin starts anyway: one random filler
    assert c in game.hunters and len(game.hunters) == 2
