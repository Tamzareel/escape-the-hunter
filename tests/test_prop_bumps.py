"""v13: prop-bump alerts (EVENT prop_bump to the Hunter only) and the Hunter's radar (client).
v22: every obstacle alerts (furniture, stairs, props), one bump per Survivor per second, no Sense reach."""
from __future__ import annotations

import math

import pygame
import pytest

from common import config
from common.props import PROP_MATERIAL
from server.game_state import GameState, Player
from tests.test_horror_rules import walk
from tests.test_maze import maze_round
from tests.test_rules import RELEASED, START, make_round, put
from tests.test_sound_rules import facing_spot

T = config.TILE_SIZE
EVENT_KEYS = {"kind", "x", "y", "floor", "material", "loud"}


def alerts(game: GameState) -> list:
    """The prop_bump EVENTs produced since the last drain."""
    return [m for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data.get("kind") == "prop_bump"]


def bump_noises(game: GameState) -> list:
    return [n for n in game.noises if n.kind == "bump"]


def prop_with_free_left(game: GameState, kinds: tuple[str, ...] | None = None, floor: int | None = None) -> tuple:
    """A sounding 1x1 prop with a free, silent floor tile on its left (same room): (prop, material, start).
    ``start`` is the centre of that left tile, on the prop's row."""
    sounding = game.house.sounding_props()
    seen = set()
    for (f, tx, ty), (prop, material) in sorted(sounding.items(), key=lambda kv: kv[0]):
        if id(prop) in seen or prop.tw != 1 or prop.th != 1:
            continue
        seen.add(id(prop))
        if (kinds and prop.kind not in kinds) or (floor is not None and prop.floor != floor):
            continue
        left = (prop.tx - 1, prop.ty)
        around = [(prop.tx - 1, prop.ty + d) for d in (-1, 0, 1)] + [(prop.tx - 2, prop.ty)]
        if any(game.house.is_solid_tile(prop.floor, *t) or (prop.floor, *t) in sounding for t in around):
            continue
        if (prop.floor, *left) in game.house.spot_tiles:
            continue
        return prop, material, ((left[0] + 0.5) * T, (left[1] + 0.5) * T)
    raise AssertionError(f"no free prop {kinds}")


def setup_bump(game: GameState, hunter: Player, s: Player, hunter_dist: float = 250.0,
               kinds: tuple[str, ...] | None = None) -> tuple:
    """Survivor left of a prop, Hunter ``hunter_dist`` px below the prop on the same floor."""
    prop, material, start = prop_with_free_left(game, kinds)
    s.floor = hunter.floor = prop.floor
    put(s, start)
    put(hunter, (prop.center[0], prop.center[1] + hunter_dist))
    game.drain_outbox()
    return prop, material, start


def touch(game: GameState, s: Player, now: float, sneak: bool = False) -> float:
    """Step right onto the prop (0.2 s) and back off it (0.2 s)."""
    now = walk(game, s, 1, 0, now, 0.2, sneak)
    return walk(game, s, -1, 0, now, 0.2, sneak)


# --- the alert ------------------------------------------------------------------------------------
def test_bumping_a_prop_alerts_the_hunter_only() -> None:
    game, hunter, (s, other) = make_round()
    prop, material, _ = setup_bump(game, hunter, s)
    walk(game, s, 1, 0, RELEASED, 0.2)
    found = alerts(game)
    assert len(found) == 1
    msg = found[0]
    assert msg.to == [hunter.id]                                    # never the Survivors (nor Spectators)
    assert set(msg.data) == EVENT_KEYS                              # where and what, never who
    assert msg.data["material"] == material == PROP_MATERIAL[prop.kind] and msg.data["loud"] is True
    assert msg.data["floor"] == prop.floor
    assert math.dist((msg.data["x"], msg.data["y"]), prop.center) <= config.NOISE_JITTER * 1.5 + 1
    noise = bump_noises(game)[0]                                    # the same spot as the (blurred) noise
    assert (msg.data["x"], msg.data["y"]) == (round(noise.x), round(noise.y))


def test_the_body_touching_a_prop_is_enough() -> None:
    game, hunter, (s, _) = make_round()
    prop, _, start = setup_bump(game, hunter, s)
    put(s, (prop.tx * T - 30, start[1]))
    walk(game, s, 1, 0, RELEASED, 0.15)                             # 3 ticks: x = prop edge - 1.2 px
    assert game.house.tile_of(s.x, s.y)[0] == prop.tx - 1           # the centre is still on the tile before
    assert len(alerts(game)) == 1 and bump_noises(game)


def test_furniture_bumps_alert_too() -> None:
    game, hunter, (s, _) = make_round()
    spot, start, (dx, dy) = facing_spot(game, "wardrobe")
    s.floor = hunter.floor = spot.floor
    put(s, start)
    put(hunter, (start[0], start[1] + 250))
    game.drain_outbox()
    walk(game, s, dx, dy, RELEASED, 0.3)
    assert bump_noises(game) and bump_noises(game)[0].material == "wood"
    found = alerts(game)                                                    # v22: on his radar too
    assert len(found) == 1 and found[0].to == [hunter.id] and found[0].data["material"] == "wood"


def test_stairs_bumps_alert_too() -> None:
    game, hunter, (s, _) = make_round()
    stairs = game.house.stairs_on(0)[0]
    s.floor = hunter.floor = 0
    put(s, (stairs.center[0] - 200, stairs.center[1]))
    put(hunter, (stairs.center[0] - 200, stairs.center[1] + 250))
    game.drain_outbox()
    game._bumped_object = lambda *a: (f"stairs:{stairs.id}", stairs.center, "wood")   # what a push on them gives
    walk(game, s, 1, 0, RELEASED, 0.1)
    assert bump_noises(game) and len(alerts(game)) == 1


def test_one_second_cooldown_per_survivor() -> None:
    game, hunter, (s, _) = make_round()
    setup_bump(game, hunter, s)
    now = touch(game, s, RELEASED)                                  # bump 1 at ~0 s
    now = touch(game, s, now)                                       # touches again at ~0.4 s: cooling down
    assert len(alerts(game)) == 1
    assert len([n for n in game.noises if n.kind == "bump"]) <= 1   # the noise is held back too
    now = walk(game, s, 0, 0, now, config.BUMP_NOISE_COOLDOWN - 0.6)
    touch(game, s, now)                                             # > 1 s after bump 1
    assert len(alerts(game)) == 1


def test_cooldown_is_per_survivor() -> None:
    game, hunter, (s, other) = make_round()
    setup_bump(game, hunter, s)
    now = touch(game, s, RELEASED)
    assert len(alerts(game)) == 1
    put(s, (s.x, s.y - 3 * T))                                      # out of the way
    other.floor = s.floor
    _, _, start = prop_with_free_left(game)
    put(other, start)
    touch(game, other, now)                                         # someone else: own cooldown
    assert len(alerts(game)) == 1


def test_survivors_never_get_the_radar_event() -> None:
    game, hunter, (s, other) = make_round()
    setup_bump(game, hunter, s)
    put(other, (s.x, s.y + 60))
    other.floor = s.floor
    now = RELEASED
    sent = []
    for _ in range(3):
        now = touch(game, s, now)
        sent += [m for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data.get("kind") == "prop_bump"]
        now = walk(game, s, 0, 0, now, config.BUMP_NOISE_COOLDOWN)
    assert len(sent) == 3 and all(m.to == [hunter.id] for m in sent)
    assert "prop_bump" not in str(game.snapshot_for(other.id, now))


# --- who gets it ------------------------------------------------------------------------------------
def test_out_of_range_no_alert() -> None:
    game, hunter, (s, _) = make_round()
    setup_bump(game, hunter, s, hunter_dist=config.BUMP_RANGE + 60)
    walk(game, s, 1, 0, RELEASED, 0.2)
    assert bump_noises(game) and alerts(game) == []


def test_sneaking_carries_less_far() -> None:
    game, hunter, (s, _) = make_round()
    setup_bump(game, hunter, s, hunter_dist=350)                    # > BUMP_SNEAK_RANGE (288)
    walk(game, s, 1, 0, RELEASED, 0.3, sneak=True)
    assert alerts(game) == []
    game2, hunter2, (s2, _) = make_round()
    setup_bump(game2, hunter2, s2, hunter_dist=100)
    walk(game2, s2, 1, 0, RELEASED, 0.3, sneak=True)
    found = alerts(game2)
    assert len(found) == 1 and found[0].data["loud"] is False


def test_sense_does_not_extend_the_bump_range() -> None:
    game, hunter, (s, _) = make_round()
    setup_bump(game, hunter, s, hunter_dist=config.BUMP_RANGE + 60)
    hunter.sense_until = RELEASED + 10
    now = walk(game, s, 1, 0, RELEASED, 0.2)
    assert alerts(game) == []                                       # v22: range only
    assert not [n for n in game.snapshot_for(hunter.id, now)["noises"] if n["kind"] == "bump"]


def test_no_alert_during_the_head_start_or_from_another_floor() -> None:
    game, hunter, (s, _) = make_round()
    setup_bump(game, hunter, s)
    walk(game, s, 1, 0, START + 0.1, 0.2)                           # Hunter not released yet
    assert alerts(game) == []
    game2, hunter2, (s2, _) = make_round()
    setup_bump(game2, hunter2, s2)
    hunter2.floor = (s2.floor + 1) % game2.house.floors
    walk(game2, s2, 1, 0, RELEASED, 0.2)
    assert alerts(game2) == []


def test_the_hunter_never_bumps_props() -> None:
    game, hunter, (s, _) = make_round()
    prop, _, start = prop_with_free_left(game)
    hunter.floor = prop.floor
    put(hunter, start)
    put(s, (start[0], start[1] + 300))
    game.drain_outbox()
    walk(game, hunter, 1, 0, RELEASED, 0.3)
    assert bump_noises(game) == [] and alerts(game) == []


def test_own_bump_is_quieter() -> None:
    game, hunter, (s, _) = make_round()
    setup_bump(game, hunter, s)
    now = walk(game, s, 1, 0, RELEASED, 0.2)
    mine = [n for n in game.snapshot_for(s.id, now)["noises"] if n["kind"] == "bump"]
    assert mine and mine[0]["strength"] == config.OWN_BUMP_STRENGTH == 0.5


# --- The Maze and materials ------------------------------------------------------------------------
@pytest.mark.parametrize("kind,material", [("rubble", "stone"), ("chains", "chain"), ("bones", "bone"),
                                           ("shattered_glass", "glass"), ("barrel", "wood")])
def test_maze_props_alert_with_their_material(kind: str, material: str) -> None:
    game, hunter, (s, *_) = maze_round()
    try:
        setup_bump(game, hunter, s, kinds=(kind,))
    except AssertionError:
        pytest.skip(f"no free {kind} in this maze")
    walk(game, s, 1, 0, RELEASED, 0.2)
    found = alerts(game)
    assert len(found) == 1 and found[0].data["material"] == material and found[0].to == [hunter.id]


def test_house_chains_clink() -> None:
    assert PROP_MATERIAL["chains"] == "chain" and PROP_MATERIAL["shattered_glass"] == "glass"
    assert PROP_MATERIAL["skeleton_lying"] == "bone" and PROP_MATERIAL["broken_table"] == "wood"


# --- the radar (client) --------------------------------------------------------------------------------
def test_radar_size_scales_with_the_window() -> None:
    from client.radar import MAX_SIZE, MIN_SIZE, radar_size
    assert radar_size(1280, 720) == 130
    assert radar_size(800, 500) == MIN_SIZE == 96
    assert radar_size(2560, 1440) == MAX_SIZE == 136


def test_blips_are_relative_to_the_hunter_and_stick_to_the_rim() -> None:
    from client.radar import RADAR_RANGE, blip_offset
    assert blip_offset(1000, 500, 1000, 500, 65) == (0, 0)
    dx, dy = blip_offset(1000 + RADAR_RANGE / 4, 500, 1000, 500, 65)
    assert (round(dx, 3), dy) == (30.0, 0)                          # a quarter of the range: half way out, east
    dx, dy = blip_offset(1000, 500 + RADAR_RANGE, 1000, 500, 65)
    assert dx == 0 and round(dy, 3) == 60                           # the full 30 tiles: on the rim, south
    dx, dy = blip_offset(1000, 500 - 5 * RADAR_RANGE, 1000, 500, 65)
    assert dx == 0 and -61 < dy < -59                               # far north (Sense): on the rim


def test_near_dots_do_not_bunch_in_the_centre_and_keep_their_direction() -> None:
    from client.radar import blip_offset
    for tiles in (2, 3, 5):
        dx, dy = blip_offset(1000 - tiles * T, 500, 1000, 500, 65)  # west
        assert dy == 0 and dx <= -14, tiles                         # well clear of the Hunter's 2 px dot
    far, near = blip_offset(1000 + 25 * T, 500, 1000, 500, 65), blip_offset(1000 + 12 * T, 500, 1000, 500, 65)
    assert far[0] - near[0] >= 10                                   # 12 and 25 tiles are told apart
    dx, dy = blip_offset(1000 + 10 * T, 500 - 10 * T, 1000, 500, 65)
    assert dx > 0 and dy < 0 and abs(dx + dy) < 1e-9                # north-east stays north-east


def test_blips_pulse_and_fade_out_in_three_seconds() -> None:
    from client.radar import BLIP_LIFE, Radar, blip_strength
    assert BLIP_LIFE == 3.0
    assert blip_strength(0) == 1.0 and blip_strength(BLIP_LIFE) == 0.0 and blip_strength(-1) == 0.0
    assert blip_strength(2.5) < blip_strength(0.6)
    radar = Radar()
    radar.add(10, 20, 0, now=100.0)
    radar.add(30, 40, 0, now=101.0)
    assert len(radar.live(102.9)) == 2 and len(radar.live(103.5)) == 1 and radar.live(104.1) == []


def test_radar_draws_only_blips_on_the_hunters_floor() -> None:
    from client.radar import RADAR_RANGE, Radar, radar_size
    screen = pygame.Surface((1280, 720))
    size = radar_size(1280, 720)
    radar = Radar()
    radar.add(1000 + RADAR_RANGE / 4, 500, 0, now=50.0)             # drawn half way out east, this floor
    radar.add(1000, 500 + RADAR_RANGE / 4, 1, now=50.0)             # half way out south, another floor
    rect = radar.draw(screen, (1270, 60), (1000.0, 500.0, 0), now=50.0)
    assert rect.size == (size, size) and rect.topright == (1270, 60)
    cx, cy = rect.center
    east = screen.get_at((cx + size // 4, cy))
    south = screen.get_at((cx, cy + size // 4))
    assert east.r > 150 and east.g < 80                             # a red blip
    assert south.r < 150                                            # nothing from the other floor
