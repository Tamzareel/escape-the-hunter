"""v22: bump noises reach only Hunters in range on the same floor (+ their radar), and no footstep marks.

A Survivor walking into any non-wall obstacle (here the dining-room table, a hiding spot) makes one `bump`
per second at most; Hunters on that floor within 30 tiles hear it in STATE.noises and get EVENT prop_bump
for the radar. `step` noises only reach a Hunter while their Sense runs (PROTOCOL.md "Noise").
"""
from __future__ import annotations

from common import config
from server import visibility
from server.game_state import SPECTATOR, GameState, Noise, Player
from tests.test_horror_rules import walk
from tests.test_rules import RELEASED, make_round, put, tile
from tests.test_sound_rules import facing_spot

T = config.TILE_SIZE


def radar_events(game: GameState) -> list:
    return [m for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data.get("kind") == "prop_bump"]


def state_bumps(game: GameState, p: Player, now: float) -> list[dict]:
    return [n for n in game.snapshot_for(p.id, now)["noises"] if n["kind"] == "bump"]


def at_table(game: GameState, hunter: Player, s: Player, tiles_away: float) -> tuple:
    """The Survivor next to the dining table facing it; the Hunter ``tiles_away`` tiles below the Survivor."""
    spot, start, push = facing_spot(game, "table")
    s.floor = hunter.floor = spot.floor
    put(s, start)
    put(hunter, (start[0], start[1] + tiles_away * T))
    game.drain_outbox()
    return spot, push


def test_constants_are_named_in_config() -> None:
    assert config.BUMP_NOISE_COOLDOWN == 1.0 and config.BUMP_HEARING_TILES == 30
    assert config.BUMP_SNEAK_HEARING_TILES == 6
    assert config.BUMP_RANGE == 30 * T and config.BUMP_SNEAK_RANGE == 6 * T


def bump_at(game: GameState, x: float, y: float, now: float, loud: bool = True) -> Noise:
    """A Survivor's bump at (x, y) on floor 0, as GameState._bump makes it (without the jitter)."""
    survivor = next(p for p in game.players.values() if p.role == "SURVIVOR")
    noise = Noise(id=500, floor=0, x=x, y=y, kind="bump",
                  range=config.BUMP_RANGE if loud else config.BUMP_SNEAK_RANGE, source_id=survivor.id,
                  source_role="SURVIVOR", created=now, material="wood", loud=loud)
    game.noises.append(noise)
    return noise


def test_29_tiles_is_heard_31_is_not() -> None:
    for tiles, heard in ((29, True), (31, False)):
        game, hunter, _ = make_round()
        hunter.floor = 0
        put(hunter, (1000 + tiles * T, 600))                 # straight east of the bump
        noise = bump_at(game, 1000, 600, RELEASED)
        game.drain_outbox()
        game._alert_hunter(noise, RELEASED)
        in_state = [n for n in visibility.audible_noises(game, hunter, RELEASED) if n["kind"] == "bump"]
        assert bool(in_state) is heard and bool(radar_events(game)) is heard, tiles


def test_sneaking_bumps_carry_6_tiles() -> None:
    game, hunter, _ = make_round()
    hunter.floor = 0
    noise = bump_at(game, 1000, 600, RELEASED, loud=False)
    put(hunter, (1000 + 5.5 * T, 600))
    assert visibility.noise_strength(noise, hunter) > 0
    put(hunter, (1000 + 6.5 * T, 600))
    assert visibility.noise_strength(noise, hunter) == 0


def test_the_thud_gets_quieter_over_the_30_tiles_but_stays_audible() -> None:
    game, hunter, _ = make_round()
    hunter.floor = 0
    noise = bump_at(game, 1000, 600, RELEASED)
    levels = []
    for tiles in (1, 10, 20, 29):
        put(hunter, (1000 + tiles * T, 600))
        levels.append(visibility.noise_strength(noise, hunter))
    assert levels == sorted(levels, reverse=True) and len(set(levels)) == 4      # falls off with distance
    assert abs(levels[1] - (1 - 10 / 30)) < 1e-9                                   # scaled to the 30 tiles
    assert levels[-1] == config.MIN_NOISE_STRENGTH > 0                             # far: quiet but audible


def test_walking_into_a_table_reaches_a_hunter_in_range() -> None:
    game, hunter, (s, _) = make_round()
    spot, push = at_table(game, hunter, s, tiles_away=10)
    now = walk(game, s, *push, RELEASED, 0.3)
    heard = state_bumps(game, hunter, now)
    assert len(heard) == 1 and heard[0]["material"] == "wood"
    assert abs(heard[0]["x"] - spot.center[0]) <= 2 * config.NOISE_JITTER     # at the table, not the Survivor
    events = radar_events(game)
    assert len(events) == 1 and events[0].to == [hunter.id]
    assert (events[0].data["x"], events[0].data["y"]) == (heard[0]["x"], heard[0]["y"])


def test_another_floor_hears_nothing() -> None:
    game, hunter, (s, _) = make_round()
    _, push = at_table(game, hunter, s, tiles_away=3)
    hunter.floor = s.floor + 1                                                  # right above
    now = walk(game, s, *push, RELEASED, 0.3)
    assert state_bumps(game, hunter, now) == [] and radar_events(game) == []


def test_a_bump_never_comes_through_the_stairs() -> None:
    game, hunter, _ = make_round()
    stairs = game.house.stairs_on(0)[0]
    hunter.floor = 1
    put(hunter, stairs.center)
    noise = Noise(id=1, floor=0, x=stairs.center[0], y=stairs.center[1], kind="bump", range=config.BUMP_RANGE,
                  source_id=99, source_role="SURVIVOR", created=RELEASED, material="wood", loud=True)
    assert visibility.heard_via_stairs(game.house, noise, hunter) is None


def test_one_bump_per_second_while_pushing_or_sliding() -> None:
    game, hunter, (s, _) = make_round()
    _, push = at_table(game, hunter, s, tiles_away=5)
    sent = 0
    now = RELEASED
    for _ in range(5):                                       # push into the table for 2.5 s
        now = walk(game, s, *push, now, 0.5)
        sent += len(radar_events(game))
    assert sent == 3                                         # at ~0, 1 and 2 s


def test_hidden_or_standing_survivors_make_no_bump() -> None:
    game, hunter, (s, _) = make_round()
    spot, push = at_table(game, hunter, s, tiles_away=5)
    now = walk(game, s, 0, 0, RELEASED, 1.0)                 # standing right next to the table
    assert [n for n in game.noises if n.kind == "bump"] == [] and radar_events(game) == []
    assert game.handle_action(s.id, {"kind": "hide", "target": spot.id}, now)[0]
    walk(game, s, *push, now, 1.0)                           # input while hidden is ignored
    assert [n for n in game.noises if n.kind == "bump"] == [] and radar_events(game) == []


def test_other_survivors_never_get_the_noise_or_the_radar_event() -> None:
    game, hunter, (s, other) = make_round()
    _, push = at_table(game, hunter, s, tiles_away=5)
    other.floor = s.floor
    put(other, (s.x, s.y + T))                               # right beside the bump
    now = walk(game, s, *push, RELEASED, 0.3)
    assert state_bumps(game, other, now) == []
    assert all(other.id not in m.to for m in radar_events(game))


def test_no_footstep_positions_are_sent_without_sense() -> None:
    game, hunter, (s, ghost) = make_round()
    ghost.role, ghost.alive = SPECTATOR, False               # ghosts hear what the Hunter hears
    put(hunter, tile(4, 13.5))
    put(s, tile(14, 13.5))                                   # 10 tiles away: in footstep range
    s.floor = hunter.floor
    seen = []
    now = RELEASED
    for i in range(6):                                       # pace back and forth in the open for 3 s
        now = walk(game, s, 1 if i % 2 else -1, 0, now, 0.5)
        for p in (hunter, ghost):
            seen += [n for n in game.snapshot_for(p.id, now)["noises"] if n["kind"] == "step"]
    assert seen == []                                        # nothing for the client to draw as a footprint
    hunter.sense_until = now + 2                             # Q Sense still picks the steps up
    now = walk(game, s, 1, 0, now, 0.5)
    assert [n for n in game.snapshot_for(hunter.id, now)["noises"] if n["kind"] == "step"]
