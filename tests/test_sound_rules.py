"""v7 sound rules on the server: bump, rattle and stairs noises, and who hears footsteps.

The client only plays sounds; *what* can be heard is decided here (PROTOCOL.md "Noise").
"""
from __future__ import annotations

import math

from common import config
from common.props import PROP_MATERIAL, haunts, sounding_props, spot_material
from server.game_state import GameState, Player
from tests.test_horror_rules import noises, walk
from tests.test_rules import RELEASED, make_round, put, tile

T = config.TILE_SIZE


def bumps(game: GameState) -> list:
    return [n for n in game.noises if n.kind == "bump"]


def facing_spot(game: GameState, kind: str = "wardrobe") -> tuple:
    """A free tile next to a hiding spot of ``kind`` and the (dx, dy) that walks into the spot."""
    for spot in game.house.spots:
        if spot.kind != kind:
            continue
        for ax, ay in game.house.approach_points(spot):
            sx, sy = spot.center
            if abs(sx - ax) > abs(sy - ay):
                d = (math.copysign(1, sx - ax), 0)
            else:
                d = (0, math.copysign(1, sy - ay))
            return spot, (ax, ay), d
    raise AssertionError(kind)


def onto_prop(game: GameState) -> tuple:
    """A sounding 1x1 prop with a free, silent floor tile on its left: (prop, start position)."""
    props = sounding_props()
    for prop in haunts():
        if prop.tw != 1 or prop.th != 1 or prop.kind not in PROP_MATERIAL:
            continue
        left = (prop.tx - 1, prop.ty)
        if game.house.is_solid_tile(prop.floor, *left) or (prop.floor, *left) in props:
            continue
        if game.house.room_ids[prop.floor][left[1]][left[0]] != prop.room_id:
            continue
        return prop, tile(*left)
    raise AssertionError("no prop to step on")


# --- bumps ----------------------------------------------------------------------------------------
def test_walking_into_furniture_bumps_with_its_material() -> None:
    game, hunter, (s, *_) = make_round()
    spot, start, (dx, dy) = facing_spot(game, "wardrobe")
    s.floor = spot.floor
    put(s, start)
    walk(game, s, dx, dy, RELEASED, 0.3)
    found = bumps(game)
    assert len(found) == 1                                   # pushing on for 0.3 s: one bump (cooldown 1 s)
    assert found[0].material == spot_material("wardrobe") == "wood" and found[0].loud
    assert found[0].range == config.BUMP_RANGE
    assert math.dist((found[0].x, found[0].y), spot.center) <= config.NOISE_JITTER * 1.5


def test_bump_cooldown_and_sneaking_is_quieter() -> None:
    game, hunter, (s, *_) = make_round()
    spot, start, (dx, dy) = facing_spot(game, "sofa")
    s.floor = spot.floor
    put(s, start)
    walk(game, s, dx, dy, RELEASED, 0.55, sneak=True)      # keep pushing: v22 one bump every 1.0 s
    assert len(bumps(game)) == 1                           # (noises live 0.6 s: count before they expire)
    walk(game, s, dx, dy, RELEASED + 0.55, 0.8, sneak=True)
    found = bumps(game)
    assert len(found) == 1 and found[0].created >= RELEASED + 1.0
    assert all(n.material == "soft" and n.loud is False and n.range == config.BUMP_SNEAK_RANGE for n in found)


def test_walking_in_the_open_never_bumps() -> None:
    game, hunter, (s, *_) = make_round()
    put(s, tile(10, 13.5))                                    # entrance hall, plenty of room
    walk(game, s, 1, 0, RELEASED, 0.6)
    assert not bumps(game)
    assert any(n.kind == "step" for n in game.noises)        # but footsteps, yes


def test_stepping_onto_a_prop_bumps_it() -> None:
    game, hunter, (s, *_) = make_round()
    prop, start = onto_prop(game)
    s.floor = prop.floor
    put(s, start)
    walk(game, s, 1, 0, RELEASED, 0.45)
    found = bumps(game)
    assert found and found[0].material == PROP_MATERIAL[prop.kind]


def test_hidden_survivors_never_bump_or_step() -> None:
    game, hunter, (s, *_) = make_round()
    spot, start, _ = facing_spot(game, "wardrobe")
    s.floor = spot.floor
    put(s, start)
    assert game.handle_action(s.id, {"kind": "hide", "target": spot.id}, RELEASED)[0]
    walk(game, s, 1, 0, RELEASED, 1.0)                        # INPUT while hidden is ignored
    assert not [n for n in game.noises if n.source_id == s.id]


def test_no_bump_right_after_leaving_a_spot() -> None:
    game, hunter, (s, *_) = make_round()
    spot, start, (dx, dy) = facing_spot(game, "wardrobe")
    s.floor = spot.floor
    put(s, start)
    assert game.handle_action(s.id, {"kind": "hide", "target": spot.id}, RELEASED)[0]
    assert game.handle_action(s.id, {"kind": "unhide"}, RELEASED + 1)[0]
    walk(game, s, dx, dy, RELEASED + 1, 0.3)                  # straight back into the wardrobe: grace period
    assert not bumps(game)
    walk(game, s, dx, dy, RELEASED + 1.6, 0.2)                # later it bumps again
    assert bumps(game)


def test_bump_cooldown_holds_back_any_object() -> None:
    game, hunter, (s, *_) = make_round()
    spot, start, (dx, dy) = facing_spot(game, "wardrobe")
    s.floor = spot.floor
    put(s, start)
    now = RELEASED
    s.bump_ready_at = now + 0.5                              # v22: just bumped something else
    walk(game, s, dx, dy, now, 0.1)
    assert not bumps(game)


# --- who hears what --------------------------------------------------------------------------------
def heard(game: GameState, p: Player, now: float, kind: str) -> list[dict]:
    return [n for n in noises(game, p, now) if n["kind"] == kind]


def test_hunter_hears_bumps_in_range_other_survivors_dont_but_the_maker_does() -> None:
    game, hunter, (s, other) = make_round()
    spot, start, (dx, dy) = facing_spot(game, "wardrobe")
    s.floor = other.floor = hunter.floor = spot.floor
    put(s, start)
    put(other, (start[0] + 40, start[1]))
    put(hunter, (start[0], start[1] + 300))                   # within 420 px, through walls
    now = walk(game, s, dx, dy, RELEASED, 0.15)
    mine, theirs, hunters = heard(game, s, now, "bump"), heard(game, other, now, "bump"), heard(game, hunter, now, "bump")
    assert mine and mine[0]["strength"] == config.OWN_BUMP_STRENGTH and mine[0]["material"] == "wood" and mine[0]["loud"] is True
    assert not theirs
    assert hunters and 0.15 <= hunters[0]["strength"] < 1.0
    assert set(hunters[0]) == {"id", "x", "y", "floor", "strength", "kind", "via_stairs", "material", "loud"}


def test_hunter_does_not_hear_bumps_out_of_range() -> None:
    game, hunter, (s, *_) = make_round()
    spot, start, (dx, dy) = facing_spot(game, "wardrobe")
    s.floor = hunter.floor = spot.floor
    put(s, start)
    put(hunter, (start[0] + config.BUMP_RANGE + 80, start[1]))
    now = walk(game, s, dx, dy, RELEASED, 0.15)
    assert bumps(game) and not heard(game, hunter, now, "bump")


def test_hunter_gets_footsteps_only_while_sensing_and_on_the_same_floor() -> None:
    game, hunter, (s, *_) = make_round()
    put(s, tile(10, 13.5))
    s.floor = hunter.floor = 0
    put(hunter, (s.x + 60, s.y))
    now = walk(game, s, 0, 1, RELEASED, 0.4)
    assert not heard(game, hunter, now, "step")               # v22: right next to him, no Sense: nothing
    hunter.sense_until = now + 10
    assert heard(game, hunter, now, "step")                   # Sense: heard
    hunter.floor = 1                                          # right above, but on the other floor,
    put(hunter, tile(38, 3.5))                                # and far from both staircases
    now = walk(game, s, 0, 1, now + 1, 0.4)
    assert not heard(game, hunter, now, "step")
    hunter.sense_until = 0.0
    put(s, tile(30, 13.5))                                    # sneaking, no Sense: nothing close by
    hunter.floor = 0
    put(hunter, (s.x + 60, s.y))
    now = walk(game, s, 1, 0, now + 1, 0.4, sneak=True)
    assert not heard(game, hunter, now, "step")


def test_survivors_never_hear_each_others_steps() -> None:
    game, hunter, (s, other) = make_round()
    put(s, tile(10, 13.5))
    put(other, (s.x + 60, s.y))
    s.floor = other.floor = 0
    now = walk(game, s, 0, 1, RELEASED, 0.4)
    assert not heard(game, other, now, "step") and not heard(game, s, now, "step")


def test_locked_door_rattles_for_everyone_in_range() -> None:
    game, hunter, (s, other) = make_round()
    door = game.house.doors["door_entrance_hall_kitchen"]
    game.house.set_locked([door.id])
    game.locks[door.id] = RELEASED + 5
    cx, cy = door.center
    hunter.floor = s.floor = 0
    put(hunter, (cx, cy + 60))                                # just below the door, in the hall
    put(s, (cx + 150, cy + 100))
    now = walk(game, hunter, 0, -1, RELEASED, 0.5)            # push against it
    assert heard(game, s, now, "rattle") and heard(game, hunter, now, "rattle")
    assert len([n for n in game.noises if n.kind == "rattle"]) == 1   # once per second


def test_stairs_creak_when_a_climb_starts() -> None:
    game, hunter, (s, other) = make_round()
    stairs = game.house.stairs["stairs_0_west"]
    s.floor = other.floor = 0
    put(s, stairs.landing_point)
    put(other, (s.x + 200, s.y))
    assert game.handle_action(s.id, {"kind": "stairs", "target": stairs.id}, RELEASED)[0]
    n = [n for n in game.noises if n.kind == "stairs"]
    assert n and n[0].floor == 0
    assert heard(game, other, RELEASED, "stairs")             # Survivors hear the stairs too
