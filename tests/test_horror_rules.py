"""M3 horror rules (server-side): noise, danger, hold your breath, Hunter abilities, doors, ghosts."""
from __future__ import annotations

import math

import pytest

from common import config
from server.game_state import SPECTATOR, GameState, Player
from tests.test_rules import RELEASED, START, living_spots, make_round, put, tile

NOISE_KEYS = {"id", "x", "y", "floor", "strength", "kind", "via_stairs"}


def walk(game: GameState, p: Player, dx: float, dy: float, now: float, seconds: float,
         sneak: bool = False) -> float:
    """Hold a direction for ``seconds`` of 20 Hz ticks; returns the clock afterwards."""
    game.set_input(p.id, {"dx": dx, "dy": dy, "sneak": sneak})
    t = now
    while t < now + seconds - 1e-9:
        game.step(0.05, t)
        t += 0.05
    game.set_input(p.id, {"dx": 0, "dy": 0})
    return t


def noises(game: GameState, p: Player, now: float) -> list[dict]:
    return game.snapshot_for(p.id, now)["noises"]


# --- 1. noise ----------------------------------------------------------------------------
def test_sensed_footsteps_reach_the_hunter_through_walls_without_ids() -> None:
    game, hunter, (s1, s2) = make_round()
    put(hunter, tile(33, 13))                 # entrance hall, wall between it and the storage room
    put(s1, tile(32, 20))                     # storage room, ~340 px away
    t = walk(game, s1, 1, 0, RELEASED, 1.0)
    assert noises(game, hunter, t) == []      # v22: no footstep positions without Sense
    hunter.sense_until = t + 2
    heard = noises(game, hunter, t)
    assert heard and all(n["kind"] == "step" for n in heard)
    assert all(set(n) == NOISE_KEYS for n in heard)                       # never who made it
    assert all(config.MIN_NOISE_STRENGTH <= n["strength"] <= 1 for n in heard)
    assert all(math.dist((n["x"], n["y"]), (s1.x, s1.y)) < config.SURVIVOR_SPEED + 2 * config.NOISE_JITTER for n in heard)
    assert noises(game, s2, t) == []                                      # Survivors don't hear steps


def test_sneaking_is_silent_and_half_speed() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(33, 13))
    put(s1, tile(31, 20))
    x0 = s1.x
    t = walk(game, s1, 1, 0, RELEASED, 1.0, sneak=True)
    assert abs((s1.x - x0) - config.SNEAK_SPEED) < 10
    assert noises(game, hunter, t) == []
    x0 = s1.x
    walk(game, s1, -1, 0, t, 0.5)                          # (0.5 s: a full second reaches the wall)
    assert abs((x0 - s1.x) - config.SURVIVOR_SPEED * 0.5) < 10


def test_hunter_is_faster_than_survivors_in_every_mode() -> None:
    assert (config.SURVIVOR_SNEAK_TPS, config.SURVIVOR_WALK_TPS, config.SURVIVOR_RUN_TPS) == (1.5, 3.0, 4.0)
    assert (config.HUNTER_WALK_TPS, config.HUNTER_RUN_TPS) == (3.8, 5.0)
    assert config.HUNTER_WALK_TPS > config.SURVIVOR_WALK_TPS and config.HUNTER_RUN_TPS > config.SURVIVOR_RUN_TPS
    assert config.HUNTER_WALK_TPS > config.SURVIVOR_SNEAK_TPS
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(31, 20))                 # storage room: room to move 5 tiles
    x0 = hunter.x
    walk(game, hunter, 1, 0, RELEASED, 1.0, sneak=True)   # the Hunter can't sneak: always full speed
    assert abs((hunter.x - x0) - 5.0 * config.TILE_SIZE) < 10
    put(s1, tile(31, 21))
    x0 = s1.x
    walk(game, s1, 1, 0, RELEASED + 2, 1.0)
    assert abs((s1.x - x0) - 4.0 * config.TILE_SIZE) < 10


def test_footsteps_are_only_sent_while_sensing_and_noises_expire() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(33, 13))                 # close by
    put(s1, tile(31, 20))
    t = walk(game, s1, 1, 0, RELEASED, 1.0)
    assert noises(game, hunter, t) == []      # v22: in range, but no Sense: no footstep marks
    hunter.sense_until = t + 2
    assert noises(game, hunter, t)            # same noises, now sensed
    game.step(0.05, t + config.NOISE_TTL + 0.01)
    assert noises(game, hunter, t + config.NOISE_TTL + 0.01) == []


def test_hunter_hears_nothing_during_head_start_and_spectators_hear_like_the_hunter() -> None:
    game, hunter, (s1, s2) = make_round()
    hunter.sense_until = 1e9                  # v22: footsteps need Sense
    put(hunter, tile(33, 13))
    put(s1, tile(31, 20))
    t = walk(game, s1, 1, 0, START + 1, 1.0)
    assert noises(game, hunter, t) == []      # head start: blind and deaf
    t = walk(game, s1, -1, 0, RELEASED, 1.0)
    s2.role, s2.alive = SPECTATOR, False
    assert noises(game, s2, t) == noises(game, hunter, t) != []


# --- 2. heartbeat danger -----------------------------------------------------------------------
def test_heart_is_calm_until_the_hunter_is_within_pounding_range() -> None:
    """v19: only calm (0.0) or pounding (1.0): pounding within POUNDING_RANGE = 160 px on the same floor."""
    game, hunter, (s1, s2) = make_round()
    put(s1, tile(10, 13))

    def danger(p: Player = s1) -> float | None:
        return game.snapshot_for(p.id, RELEASED)["danger"]

    assert config.POUNDING_RANGE == 160
    for px, expected in ((960, 0.0), (600, 0.0), (170, 0.0), (161, 0.0), (160, 1.0), (150, 1.0), (40, 1.0)):
        hunter.x, hunter.y = s1.x + px, s1.y   # along the hall
        assert danger() == expected, px
    put(hunter, tile(10, 5))                  # living room, 384 px behind the wall (not the wall rule): calm
    snap = game.snapshot_for(s1.id, RELEASED)
    assert hunter.id not in {p["id"] for p in snap["visible_players"]}
    assert snap["danger"] == 0.0
    s1.y = hunter.y + 150                     # 150 px, straight through the wall: pounding (walls ignored)
    assert danger() == 1.0
    s1.hidden_spot = "entrance_hall_coat_closet_1"     # hidden Survivors feel it too
    assert danger() == 1.0
    assert danger(hunter) is None              # Hunter and spectators get null
    s2.role, s2.alive = SPECTATOR, False
    assert danger(s2) is None


def test_danger_is_only_calm_or_pounding() -> None:
    game, hunter, (s1, _) = make_round()
    put(s1, tile(10, 13))
    for px in range(0, 700, 7):
        hunter.x = s1.x + px
        d = game.snapshot_for(s1.id, RELEASED)["danger"]
        assert d == (1.0 if px <= config.POUNDING_RANGE else 0.0)


# --- 3. hold your breath -------------------------------------------------------------------------
def hidden_with_hunter_next_to_it(now: float = RELEASED):
    """s1 hides in a living room spot, the Hunter stands next to it; one tick starts the check."""
    game, hunter, (s1, s2) = make_round()
    spot = living_spots(game)[0]
    put(s1, game.house.approach_points(spot)[0])
    assert game.handle_action(s1.id, {"kind": "hide", "target": spot.id}, now)[0]
    put(hunter, game.house.approach_points(spot)[-1])
    game.step(0.05, now)
    return game, hunter, s1, s2, spot


def breath(game: GameState, s: Player, t: float, now: float, target: str | None = None) -> tuple[bool, str]:
    check = s.breath
    return game.handle_action(s.id, {"kind": "breath", "target": target or str(check.id), "t": t}, now)


def results(game: GameState) -> list[dict]:
    return [m.data for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data["kind"] == "breath_result"]


def test_breath_check_starts_next_to_the_spot_and_only_that_survivor_sees_it() -> None:
    game, hunter, s1, s2, spot = hidden_with_hunter_next_to_it()
    assert s1.breath is not None
    mine = game.snapshot_for(s1.id, RELEASED)["you"]["breath"]
    assert mine["id"] == s1.breath.id and mine["sweep"] == config.BREATH_SWEEP
    lo, hi = mine["window"]
    assert config.BREATH_WINDOW_START[0] <= lo <= config.BREATH_WINDOW_START[1]
    assert hi - lo == pytest.approx(config.BREATH_WINDOW, abs=0.002)
    assert game.snapshot_for(hunter.id, RELEASED)["you"]["breath"] is None   # only that Survivor gets it


def test_no_breath_check_when_far_during_head_start_or_offline() -> None:
    game, hunter, s1, _, spot = hidden_with_hunter_next_to_it(START + 1)  # head start
    assert s1.breath is None
    put(hunter, tile(30, 13))
    game.step(0.05, RELEASED)
    assert s1.breath is None                                   # Hunter far away
    game.disconnect_player(s1.id, RELEASED)
    put(hunter, game.house.approach_points(spot)[-1])
    game.step(0.05, RELEASED + 0.1)
    assert s1.breath is None                                   # offline Survivors are never tested


def test_pressing_in_the_green_zone_holds_the_breath_quietly() -> None:
    game, hunter, s1, _, _ = hidden_with_hunter_next_to_it()
    lo, hi = s1.breath.window
    game.drain_outbox()
    t = (lo + hi) / 2
    ok, detail = breath(game, s1, t, RELEASED + t + 0.05)      # 50 ms of network delay
    assert ok and "held" in detail
    assert results(game) == [{"kind": "breath_result", "success": True, "reason": "held"}]
    assert s1.breath is None and s1.hidden
    assert noises(game, hunter, RELEASED + t + 0.1) == []


def test_missing_the_green_zone_makes_a_noise_the_hunter_hears() -> None:
    game, hunter, s1, _, spot = hidden_with_hunter_next_to_it()
    lo, _ = s1.breath.window
    game.drain_outbox()
    ok, _ = breath(game, s1, lo - 0.2, RELEASED + lo)
    assert ok                                                  # valid answer, bad result
    assert results(game)[0]["success"] is False
    heard = noises(game, hunter, RELEASED + lo)
    assert [n["kind"] for n in heard] == ["breath"] and set(heard[0]) == NOISE_KEYS
    assert math.dist((heard[0]["x"], heard[0]["y"]), spot.center) <= config.NOISE_JITTER * 1.5
    assert s1.hidden and s1.alive                              # still hidden: the noise is the penalty


def test_no_answer_fails_after_the_deadline() -> None:
    game, hunter, s1, _, _ = hidden_with_hunter_next_to_it()
    game.drain_outbox()
    game.step(0.05, RELEASED + config.BREATH_SWEEP + config.BREATH_MAX_LAG - 0.05)
    assert s1.breath is not None
    game.step(0.05, RELEASED + config.BREATH_SWEEP + config.BREATH_MAX_LAG + 0.05)
    assert s1.breath is None
    assert results(game) == [{"kind": "breath_result", "success": False, "reason": "too slow"}]


def test_implausible_timing_and_wrong_check_are_refused() -> None:
    game, hunter, s1, s2, _ = hidden_with_hunter_next_to_it()
    lo, _ = s1.breath.window
    assert breath(game, s1, lo, RELEASED + lo - 0.3) == (False, "bad timing")          # from the future
    assert breath(game, s1, lo, RELEASED + lo + config.BREATH_MAX_LAG + 0.1) == (False, "bad timing")
    assert breath(game, s1, lo, RELEASED + lo, target="999") == (False, "no breath check")
    assert game.handle_action(s1.id, {"kind": "breath", "target": str(s1.breath.id), "t": "soon"},
                              RELEASED + lo) == (False, "invalid action")
    assert game.handle_action(s2.id, {"kind": "breath", "target": "1", "t": 1.0}, RELEASED + 1) == \
        (False, "not hidden")
    assert s1.breath is not None                               # refused answers don't end the check


def test_next_breath_check_waits_for_the_cooldown() -> None:
    game, hunter, s1, _, _ = hidden_with_hunter_next_to_it()
    lo, _ = s1.breath.window
    now = RELEASED + lo
    assert breath(game, s1, lo, now)[0]
    game.step(0.05, now + config.BREATH_COOLDOWN - 0.1)
    assert s1.breath is None
    game.step(0.05, now + config.BREATH_COOLDOWN + 0.1)
    assert s1.breath is not None


# --- 4. Hunter abilities ------------------------------------------------------------------------
def ability(game: GameState, p: Player, kind: str, now: float) -> tuple[bool, str]:
    return game.handle_action(p.id, {"kind": kind}, now)


def test_abilities_are_hunter_only_not_in_head_start_and_have_cooldowns() -> None:
    game, hunter, (s1, _) = make_round()
    for kind, cooldown in (("sense", config.SENSE_COOLDOWN), ("lantern", config.LANTERN_COOLDOWN)):
        assert ability(game, s1, kind, RELEASED) == (False, "not allowed for your role")
        assert ability(game, hunter, kind, START + 1) == (False, "head start")
        assert ability(game, hunter, kind, RELEASED)[0]
        assert ability(game, hunter, kind, RELEASED + cooldown - 0.1) == (False, "cooldown")
        assert ability(game, hunter, kind, RELEASED + cooldown + 0.1)[0]
    events = [m for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data["kind"] == "hunter_ability"]
    assert [e.data["ability"] for e in events] == ["sense", "sense", "lantern", "lantern"]
    assert all(e.to is None for e in events)                 # everyone is warned


def test_sense_reveals_every_survivor_noise_for_two_seconds() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(2, 13))                                  # far from the storage room
    put(s1, tile(31, 20))
    assert ability(game, hunter, "sense", RELEASED)[0]
    t = walk(game, s1, 1, 0, RELEASED, 0.5, sneak=True)       # silent AND out of range...
    heard = noises(game, hunter, t)
    assert heard and all(n["strength"] >= config.SENSE_STRENGTH for n in heard)  # ...but sensed
    assert all(set(n) == NOISE_KEYS for n in heard)
    t = walk(game, s1, -1, 0, RELEASED + config.SENSE_DURATION + 0.1, 0.5, sneak=True)
    assert noises(game, hunter, t) == []                      # Sense is over
    abilities = game.snapshot_for(hunter.id, t)["abilities"]
    assert abilities["sense"]["active_left"] == 0 and abilities["sense"]["ready_in"] > 50
    assert game.snapshot_for(s1.id, t)["abilities"] is None   # Survivors don't get cooldowns


def test_lantern_widens_the_cone_for_five_seconds() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(10, 13))
    hunter.aim = 0.0
    angle = math.radians(50)                                  # outside 35 deg, inside 60 deg
    s1.x, s1.y = hunter.x + 120 * math.cos(angle), hunter.y + 120 * math.sin(angle)

    def sees(now: float) -> bool:
        return s1.id in {p["id"] for p in game.snapshot_for(hunter.id, now)["visible_players"]}

    assert not sees(RELEASED)
    assert ability(game, hunter, "lantern", RELEASED)[0]
    assert sees(RELEASED + 1)
    s1.aim = math.atan2(hunter.y - s1.y, hunter.x - s1.x)    # v17: the Survivor sees him in their own torch
    me = game.snapshot_for(s1.id, RELEASED + 1)["visible_players"]
    assert next(p for p in me if p["id"] == hunter.id)["lantern"] is True  # Survivors draw the wide beam
    assert not sees(RELEASED + config.LANTERN_DURATION + 0.01)


# --- 5. doors -----------------------------------------------------------------------------
BATH_DOOR = "door_bathroom_entrance_hall"  # tiles (24, 16) and (25, 16)


def lock(game: GameState, p: Player, now: float, door: str = BATH_DOOR) -> tuple[bool, str]:
    return game.handle_action(p.id, {"kind": "lock", "target": door}, now)


def test_stepping_into_a_doorway_creaks_for_everyone_in_range() -> None:
    game, hunter, (s1, s2) = make_round()
    put(hunter, tile(14, 13))                  # ~524 px from the door
    put(s2, tile(31, 13))
    put(s1, tile(24.5, 15))                    # just above the bathroom door
    t = walk(game, s1, 0, 1, RELEASED, 0.4)    # into the doorway
    for listener in (hunter, s2, s1):          # the Hunter, another Survivor and the opener
        doors = [n for n in noises(game, listener, t) if n["kind"] == "door"]
        assert len(doors) == 1 and set(doors[0]) == NOISE_KEYS
    first = next(n.created for n in game.noises if n.kind == "door")
    t = walk(game, s1, 0, -1, t, 0.4)          # out and straight back in: no second creak yet
    t = walk(game, s1, 0, 1, t, 0.3)
    assert all(n.created == first for n in game.noises if n.kind == "door")
    t = walk(game, s1, 0, -1, t, 0.4)          # after the 1.5 s cooldown it creaks again
    t = walk(game, s1, 0, 1, first + config.DOOR_CREAK_COOLDOWN + 0.1, 0.3)
    assert any(n.created > first for n in game.noises if n.kind == "door")


def test_sneaking_through_a_door_creaks_only_half_as_far() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(16, 13))                  # ~433 px: inside 600, outside 300
    put(s1, tile(24.5, 15))
    t = walk(game, s1, 0, 1, RELEASED, 0.6, sneak=True)
    assert [m.kind for m in game.noises if m.kind == "door"] == ["door"]
    assert [n for n in noises(game, hunter, t) if n["kind"] == "door"] == []


def test_lock_rules_and_reasons() -> None:
    game, hunter, (s1, s2) = make_round()
    put(s1, tile(24.5, 15))
    put(s2, tile(23, 15))
    assert lock(game, hunter, RELEASED) == (False, "not allowed for your role")
    assert lock(game, s1, RELEASED, "door_nowhere") == (False, "unknown door")
    assert lock(game, s1, RELEASED, "door_entrance_hall_storage_room") == (False, "out of range")
    put(s2, tile(24.5, 16))                    # standing in the doorway
    assert lock(game, s1, RELEASED) == (False, "door blocked")
    put(s2, tile(23, 15))
    assert lock(game, s1, RELEASED)[0]
    assert lock(game, s2, RELEASED) == (False, "door locked")
    assert lock(game, s1, RELEASED + 10) == (False, "no locks left")   # once per round
    events = [m.data for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data["kind"] == "door_locked"]
    assert events == [{"kind": "door_locked", "door_id": BATH_DOOR, "seconds": config.DOOR_LOCK_TIME}]


def test_locked_door_blocks_movement_and_sight_then_unlocks() -> None:
    game, hunter, (s1, s2) = make_round()
    put(hunter, tile(24.5, 13))
    hunter.aim = math.pi / 2                   # looking down through the bathroom door
    put(s1, tile(24.5, 18))                    # in the bathroom, in the beam
    put(s2, tile(23, 15))

    def hunter_sees_s1(now: float) -> bool:
        return s1.id in {p["id"] for p in game.snapshot_for(hunter.id, now)["visible_players"]}

    def beam_reaches_s1() -> bool:
        return game.house.line_of_sight(0, hunter.x, hunter.y, s1.x, s1.y)

    assert beam_reaches_s1()
    assert not hunter_sees_s1(RELEASED)        # v14: from the hallway nobody inside a room is sent
    assert lock(game, s2, RELEASED)[0]
    assert not beam_reaches_s1()               # the shut door blocks the beam
    assert not hunter_sees_s1(RELEASED + 0.1)
    snap = game.snapshot_for(s1.id, RELEASED + 1)
    assert snap["locked_doors"] == [{"id": BATH_DOOR, "left": 4.0}]
    t = walk(game, hunter, 0, 1, RELEASED, 2.0)
    assert hunter.y < 16 * config.TILE_SIZE - config.PLAYER_RADIUS + 0.01   # stopped at the door
    game.drain_outbox()
    game.step(0.05, RELEASED + config.DOOR_LOCK_TIME + 0.01)
    assert [m.data["kind"] for m in game.drain_outbox() if m.msg_type == "EVENT"] == ["door_unlocked"]
    assert game.locks == {} and not game.house.locked_tiles
    t = walk(game, hunter, 0, 1, RELEASED + config.DOOR_LOCK_TIME + 0.05, 1.0)
    assert hunter.y > 16 * config.TILE_SIZE                                  # walks through now


# --- 7. spectator ghosts ---------------------------------------------------------------------
def test_ghosts_see_everyone_marked_with_what_the_hunter_sees() -> None:
    game, hunter, (ghost, seen, unseen) = make_round(4)
    ghost.role, ghost.alive = SPECTATOR, False
    put(hunter, tile(10, 13))
    hunter.aim = 0.0
    put(seen, tile(13, 13))                    # in the beam
    put(unseen, tile(10, 5))                   # behind the living room wall
    view = {p["id"]: p for p in game.snapshot_for(ghost.id, RELEASED)["visible_players"]}
    assert set(view) == {p.id for p in game.players.values()}          # ghosts see everyone...
    assert view[seen.id]["seen_by_hunter"] is True                     # ...and what the Hunter sees
    assert view[unseen.id]["seen_by_hunter"] is False
    assert view[hunter.id]["seen_by_hunter"] is True
    hunter_ids = {p["id"] for p in game.snapshot_for(hunter.id, RELEASED)["visible_players"]}
    assert hunter_ids == {i for i, p in view.items() if p["seen_by_hunter"]}
    for p in (hunter, seen):                                           # living players: no flag, no ghosts
        others = game.snapshot_for(p.id, RELEASED)["visible_players"]
        assert all("seen_by_hunter" not in o for o in others)
        assert ghost.id not in {o["id"] for o in others}
