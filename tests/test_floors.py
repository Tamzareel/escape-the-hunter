"""Floors (protocol v5, v10 stairs in the hallway): floor-aware sight, catches, actions, traps, noise,
danger and stairs."""
from __future__ import annotations


import pytest

from common import config
from common.house_map import HouseMap
from server.game_state import SPECTATOR, GameState, Player
from tests.test_horror_rules import noises, walk
from tests.test_rules import RELEASED, START, make_round, put, tile

LANDING_MAIN = tile(21, 12)     # stairs_0_west landing (entrance hall / hallway)
LANDING_BACK = tile(25, 12)     # stairs_0_east landing (entrance hall / hallway)


def ids(game: GameState, p: Player, now: float) -> set[int]:
    return {v["id"] for v in game.snapshot_for(p.id, now)["visible_players"]}


def stairs(game: GameState, p: Player, now: float, target: str = "stairs_0_west") -> tuple[bool, str]:
    return game.handle_action(p.id, {"kind": "stairs", "target": target}, now)


def climb(game: GameState, p: Player, now: float, target: str = "stairs_0_west") -> float:
    """Take the stairs and let the climb finish; returns the clock afterwards."""
    ok, reason = stairs(game, p, now, target)
    assert ok, reason
    game.step(0.05, now + config.STAIRS_TIME)
    return now + config.STAIRS_TIME


# --- sight and catching ----------------------------------------------------------------------
def test_same_position_on_the_other_floor_is_invisible_both_ways() -> None:
    game, hunter, (s1, s2) = make_round()
    put(hunter, tile(10, 13))
    hunter.aim = 0.0
    put(s1, tile(12, 13))                 # right in the beam...
    assert s1.id in ids(game, hunter, RELEASED)
    s1.floor = 1                          # ...but upstairs: gone, and the Hunter is gone for s1 too
    assert s1.id not in ids(game, hunter, RELEASED)
    assert hunter.id not in ids(game, s1, RELEASED)
    put(s2, tile(13, 13))
    s2.floor = 1                          # Survivors see each other only on the same floor
    assert s2.id in ids(game, s1, RELEASED)
    s2.role, s2.alive = SPECTATOR, False  # ghosts see both floors, each player with its floor
    view = {v["id"]: v for v in game.snapshot_for(s2.id, RELEASED)["visible_players"]}
    assert view[s1.id]["floor"] == 1 and view[hunter.id]["floor"] == 0
    assert view[s1.id]["seen_by_hunter"] is False
    assert game.snapshot_for(s1.id, RELEASED)["you"]["floor"] == 1


def test_no_touch_catch_across_floors() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(10, 13))
    hunter.aim = 0.0
    put(s1, (hunter.x + 20, hunter.y))
    s1.floor = 1
    game.step(0.0, RELEASED)
    assert s1.alive
    s1.floor = 0
    game.step(0.0, RELEASED + 0.05)
    assert not s1.alive


def test_hide_inspect_and_lock_on_the_other_floor_are_out_of_range() -> None:
    game, hunter, (s1, _) = make_round()
    spot = game.house.spot_by_id("entrance_hall_curtain_1")
    put(s1, game.house.approach_points(spot)[0])
    s1.floor = 1                          # same x, y but upstairs (the hallway has its own curtain)
    assert game.handle_action(s1.id, {"kind": "hide", "target": spot.id}, RELEASED) == (False, "out of range")
    assert game.handle_action(s1.id, {"kind": "hide", "target": "hallway_curtain_1"}, RELEASED)[0]
    put(s1, tile(24.5, 15))
    s1.hidden_spot = None
    assert game.handle_action(s1.id, {"kind": "lock", "target": "door_bathroom_entrance_hall"},
                              RELEASED) == (False, "out of range")
    assert game.handle_action(s1.id, {"kind": "lock", "target": "door_hallway_study"}, RELEASED)[0]
    put(hunter, game.house.approach_points(spot)[0])
    hunter.floor = 1
    game.step(0.0, RELEASED)
    assert game.visit.room_id == "hallway"
    assert game.handle_action(hunter.id, {"kind": "inspect", "target": spot.id}, RELEASED) == (False, "wrong room")


def test_no_breath_check_from_the_other_floor() -> None:
    game, hunter, (s1, _) = make_round()
    spot = game.house.spot_by_id("entrance_hall_curtain_1")
    put(s1, game.house.approach_points(spot)[0])
    assert game.handle_action(s1.id, {"kind": "hide", "target": spot.id}, RELEASED)[0]
    put(hunter, game.house.approach_points(spot)[-1])
    hunter.floor = 1                      # standing right above the spot
    game.step(0.05, RELEASED)
    assert s1.breath is None
    hunter.floor = 0
    game.step(0.05, RELEASED + 0.05)
    assert s1.breath is not None


# --- traps -----------------------------------------------------------------------------------
def test_traps_belong_to_a_floor() -> None:
    game, hunter, (s1, s2) = make_round()
    put(s1, tile(30, 12))
    assert game.handle_action(s1.id, {"kind": "trap"}, START + 1)[0]
    s2.floor = 1
    put(s2, tile(30, 12))                 # same spot upstairs: not "too close to another trap"
    assert game.handle_action(s2.id, {"kind": "trap"}, START + 1)[0]
    assert sorted(t.floor for t in game.traps.values()) == [0, 1]
    assert game.snapshot_for(s2.id, RELEASED)["my_traps"][0]["floor"] == 1
    put(hunter, tile(30, 13))             # the Hunter downstairs is 48 px away from s2 upstairs: fine
    put(s2, tile(30.5, 13))
    assert game.handle_action(s2.id, {"kind": "trap"}, START + 1)[0]
    put(s1, tile(33, 22))
    put(s2, tile(33, 22))
    hunter.floor = 1                      # upstairs, on top of the ground-floor trap: nothing happens...
    put(hunter, tile(30, 12))
    del game.traps[2]                     # (remove s2's upstairs traps for this check)
    del game.traps[3]
    game.step(0.0, RELEASED)
    assert hunter.frozen_until == 0.0 and len(game.traps) == 1
    hunter.floor = 0                      # ...on the ground floor it springs
    game.step(0.0, RELEASED + 0.05)
    assert hunter.frozen_until == pytest.approx(RELEASED + 0.05 + config.TRAP_FREEZE)


# --- noise and danger ------------------------------------------------------------------------
def test_other_floor_noise_reaches_the_hunter_only_faintly_at_the_stairs() -> None:
    game, hunter, (s1, s2) = make_round()
    hunter.sense_until = 1e9               # v22: footsteps only reach a Hunter while Sense runs
    put(hunter, tile(24, 13))             # entrance hall, ~160 px from the main stairs
    s1.floor = 1
    put(s1, tile(14, 13))                 # upstairs hallway, ~340 px from the main stairs
    t = walk(game, s1, 0, -1, RELEASED, 1.0)  # running: 420 px is not enough for ~500 px via the stairs
    assert noises(game, hunter, t) == []
    put(s1, tile(19, 13))                 # close to the stairs upstairs (v22: really walking, not bumping)
    t = walk(game, s1, -1, 0, t, 0.5)     # (short: at 192 px/s a whole second walks out of range)
    heard = noises(game, hunter, t)
    assert heard and all(n["via_stairs"] and n["floor"] == 0 for n in heard)
    assert all(n["strength"] == config.STAIRS_NOISE_STRENGTH for n in heard)
    sx, sy = game.house.stairs["stairs_0_west"].center
    assert all((n["x"], n["y"]) == (round(sx), round(sy)) for n in heard)  # at the stairs, not at s1
    s2.floor = 0
    put(s2, tile(26, 13))                 # Survivors never hear the other floor
    assert noises(game, s2, t) == []
    t = walk(game, s1, 1, 0, t, 1.0, sneak=True)
    assert noises(game, hunter, t + config.NOISE_TTL) == []  # sneaking is silent on both floors


def test_sense_covers_only_the_hunters_floor_and_door_creaks_stay_on_their_floor() -> None:
    game, hunter, (s1, s2) = make_round()
    put(hunter, tile(2, 13))
    s1.floor = 1
    put(s1, tile(35, 20))                 # attic access, far from the stairs
    assert game.handle_action(hunter.id, {"kind": "sense"}, RELEASED)[0]
    t = walk(game, s1, 0, 1, RELEASED, 0.5, sneak=True)
    assert noises(game, hunter, t) == []
    s2.floor = 1                          # a door creak upstairs is heard upstairs only
    put(s2, tile(24.5, 15))
    put(s1, tile(24.5, 18))
    t = walk(game, s2, 0, 1, t, 0.4)
    assert [n["kind"] for n in noises(game, s1, t)] == ["door"]
    s1.floor = 0
    assert noises(game, s1, t) == []


def test_danger_on_the_other_floor_is_calm() -> None:
    """v19: the heartbeat pounds only on the same floor (no more distance through the stairs)."""
    game, hunter, (s1, _) = make_round()
    put(s1, tile(21, 11))
    put(hunter, tile(21, 11))
    assert game.snapshot_for(s1.id, RELEASED)["danger"] == 1.0
    hunter.floor = 1                      # straight above
    assert game.snapshot_for(s1.id, RELEASED)["danger"] == 0.0


# --- stairs ----------------------------------------------------------------------------------
def test_stairs_take_half_a_second_and_land_on_the_other_floor() -> None:
    game, hunter, (s1, _) = make_round()
    put(s1, LANDING_MAIN)
    ok, detail = stairs(game, s1, START + 1)
    assert ok and "First floor" in detail
    game.set_input(s1.id, {"dx": 1, "dy": 0})
    game.step(0.05, START + 1.2)
    assert (s1.floor, (s1.x, s1.y)) == (0, LANDING_MAIN)          # still downstairs, can't move
    game.set_input(s1.id, {"dx": 0, "dy": 0})
    you = game.snapshot_for(s1.id, START + 1.2)["you"]
    assert you["climbing"] == {"to": 1, "left": pytest.approx(0.3)}
    game.step(0.05, START + 1 + config.STAIRS_TIME)
    assert s1.floor == 1 and (s1.x, s1.y) == LANDING_MAIN
    assert game.house.room_at(1, s1.x, s1.y) == "hallway"
    snap = game.snapshot_for(s1.id, START + 2)
    assert snap["you"]["climbing"] is None and snap["you"]["floor"] == 1 and snap["room"]["id"] == "hallway"
    game.set_input(s1.id, {"dx": 1, "dy": 0})
    game.step(0.05, START + 2)
    assert s1.x > LANDING_MAIN[0]                                 # moving again, upstairs
    put(s1, LANDING_BACK)                                         # and the east stairs go down
    climb(game, s1, START + 3, "stairs_0_east")
    assert s1.floor == 0 and game.house.room_at(0, s1.x, s1.y) == "entrance_hall"


def test_climber_stays_visible_and_catchable_on_the_old_floor() -> None:
    game, hunter, (s1, _) = make_round()
    put(s1, LANDING_MAIN)
    put(hunter, tile(17, 13))
    hunter.aim = 0.0
    assert stairs(game, s1, RELEASED)[0]
    assert s1.id in ids(game, hunter, RELEASED + 0.1)
    put(hunter, (s1.x - 20, s1.y))
    game.step(0.05, RELEASED + 0.2)
    assert not s1.alive and s1.climbing is None and s1.floor == 0  # caught on the stairs: no arrival
    game.step(0.05, RELEASED + 1)
    assert s1.floor == 0


@pytest.mark.parametrize("case,reason", [
    ("far", "out of range"), ("unknown", "unknown stairs"), ("hidden", "hidden"),
    ("spectator", "not allowed for your role"), ("climbing", "busy climbing"),
    ("hide_while_climbing", "busy climbing"), ("other_floor_far", "out of range"),
])
def test_stairs_refusals(case: str, reason: str) -> None:
    game, _, (s1, s2) = make_round()
    put(s1, LANDING_MAIN)
    action = {"kind": "stairs", "target": "stairs_0_west"}
    if case == "far":
        put(s1, tile(30, 13))
    elif case == "unknown":
        action["target"] = "ladder"
    elif case == "hidden":
        s1.hidden_spot = "entrance_hall_curtain_1"
    elif case == "spectator":
        s1.role, s1.alive = SPECTATOR, False
    elif case == "climbing":
        assert stairs(game, s1, RELEASED)[0]
    elif case == "hide_while_climbing":          # nothing else happens on the stairs
        assert stairs(game, s1, RELEASED)[0]
        action = {"kind": "hide", "target": "entrance_hall_curtain_1"}
    elif case == "other_floor_far":              # v10: a staircase that doesn't stand on your floor
        game.house = HouseMap(3)
        put(s1, tile(21, 14))                    # right next to it, but on the ground floor
        action["target"] = "stairs_1_west"
    assert game.handle_action(s1.id, action, RELEASED + 0.1) == (False, reason)


def test_hunter_stairs_refused_in_head_start_frozen_or_inspecting() -> None:
    game, hunter, _ = make_round()
    put(hunter, LANDING_MAIN)
    assert stairs(game, hunter, START + 1) == (False, "head start")
    hunter.frozen_until = RELEASED + 5
    assert stairs(game, hunter, RELEASED) == (False, "frozen")
    hunter.frozen_until = 0.0
    spot = game.house.spot_by_id("entrance_hall_curtain_1")
    put(hunter, game.house.approach_points(spot)[0])
    game.step(0.0, RELEASED)
    assert game.handle_action(hunter.id, {"kind": "inspect", "target": spot.id}, RELEASED)[0]
    put(hunter, LANDING_MAIN)
    assert stairs(game, hunter, RELEASED + 0.1) == (False, "busy inspecting")


def test_stairs_work_in_the_lobby() -> None:
    game = GameState()
    a = game.add_player("A", now=0)
    put(a, LANDING_MAIN)
    assert stairs(game, a, 0.0)[0]
    game.step(0.05, config.STAIRS_TIME)
    assert a.floor == 1
    assert game.handle_action(a.id, {"kind": "trap"}, 1.0) == (False, "no round running")


def test_taking_the_stairs_starts_a_new_visit() -> None:
    game, hunter, _ = make_round()
    spot = game.house.spot_by_id("entrance_hall_curtain_1")
    put(hunter, game.house.approach_points(spot)[0])
    game.step(0.0, RELEASED)
    assert game.visit.room_id == "entrance_hall"
    assert game.handle_action(hunter.id, {"kind": "inspect", "target": spot.id}, RELEASED)[0]
    game.step(0.05, RELEASED + config.INSPECT_TIME)
    assert game.visit.inspections_left == 1
    put(hunter, LANDING_MAIN)
    t = climb(game, hunter, RELEASED + 2)
    assert hunter.floor == 1 and game.visit.room_id == "hallway" and game.visit.inspections_left == 2
    t = climb(game, hunter, t + 0.1)                       # back down: a new visit, 2 inspections again
    assert game.visit.room_id == "entrance_hall" and game.visit.inspections_left == 2


def test_disconnected_climber_still_arrives_and_resumes_upstairs() -> None:
    game, _, (s1, _) = make_round()
    put(s1, LANDING_MAIN)
    assert stairs(game, s1, RELEASED)[0]
    assert game.disconnect_player(s1.id, RELEASED + 0.1)
    game.step(0.05, RELEASED + config.STAIRS_TIME)
    assert s1.floor == 1 and s1.climbing is None
    assert game.resume_player(s1.id, RELEASED + 3) is s1 and s1.floor == 1
