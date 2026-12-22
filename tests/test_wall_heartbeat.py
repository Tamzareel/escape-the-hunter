"""v18: the heartbeat pounds at once when the Hunter is right behind the wall (v19: calm or pounding only).

Ground floor: the entrance hall (hallway, rows 11-15) is above the bathroom (x 19-27, rows 17-28); the wall
between them is row 16 with the bathroom door at (24, 16)-(25, 16). The living room (rows 1-9) is above
the hall, behind the wall on row 10.
"""
from __future__ import annotations

import random

from client.hud import heartbeat_word
from client.sound_director import CALM_VOLUME, POUNDING_VOLUME, SoundDirector
from common import config
from common.house_map import HouseMap
from server import visibility
from server.game_state import GameState, Player
from tests.test_client_audio import FakeAudio, state
from tests.test_rules import RELEASED, make_round, put, tile


def danger(game: GameState, p: Player) -> float | None:
    return game.snapshot_for(p.id, RELEASED)["danger"]


def usual(s: Player, h: Player) -> float:
    """Without the wall rule (v19): pounding within POUNDING_RANGE on the same floor, else calm."""
    near = s.floor == h.floor and ((h.x - s.x) ** 2 + (h.y - s.y) ** 2) ** 0.5 <= config.POUNDING_RANGE
    return 1.0 if near else 0.0


def test_hud_shows_only_calm_or_pounding() -> None:
    assert [heartbeat_word(d) for d in (0.0, 0.25, 0.49, 0.5, 0.75, 1.0)] == ["calm"] * 3 + ["pounding"] * 3
    import inspect
    from client import hud, main, sound_director
    for module in (hud, main, sound_director):  # the old middle words are gone everywhere
        src = inspect.getsource(module)
        assert '"fast"' not in src and '"racing"' not in src


def test_spec_distances() -> None:
    game, hunter, (s1, _) = make_round()
    put(s1, tile(10, 13))
    for px, expected in ((150, 1.0), (170, 0.0), (600, 0.0)):
        hunter.x, hunter.y = s1.x + px, s1.y
        assert danger(game, s1) == expected, px
    hunter.x, hunter.floor = s1.x + 150, 1       # other floor
    game.house = HouseMap(2)
    assert danger(game, s1) == 0.0


def test_constants() -> None:
    assert config.PROTOCOL_VERSION >= 19
    assert config.WALL_DANGER_REACH == 4.0 * config.TILE_SIZE


def test_both_near_the_bathroom_hall_wall_is_pounding_at_once() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(20, 18))                  # bathroom, 1.5 tiles below the wall on row 16
    put(s1, tile(26, 14))                      # entrance hall, 1.5 tiles above it, 6 tiles along it
    assert usual(s1, hunter) == 0.0            # too far for the distance rule: calm without the wall
    assert visibility.behind_the_wall(game.house, s1, hunter)
    assert danger(game, s1) == 1.0
    put(hunter, tile(20, 17))                  # 1 tile from the wall
    put(s1, tile(26, 15))
    assert danger(game, s1) == 1.0


def test_at_the_bathroom_door() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(24, 17))                  # bathroom, just inside the door
    put(s1, tile(25, 15))                      # hall, just outside it
    assert visibility.behind_the_wall(game.house, s1, hunter)
    assert danger(game, s1) == 1.0


def test_hunter_far_from_the_wall_gets_the_usual_value() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(23, 27))                  # bottom of the bathroom, 10 tiles from the wall
    put(s1, tile(26, 14))
    assert not visibility.behind_the_wall(game.house, s1, hunter)
    assert danger(game, s1) == usual(s1, hunter)


def test_survivor_far_from_the_wall_gets_the_usual_value() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(20, 17))
    put(s1, tile(5, 13))                       # far west in the hall: more than 4 tiles from any bathroom tile
    assert not visibility.behind_the_wall(game.house, s1, hunter)
    assert danger(game, s1) == usual(s1, hunter)


def test_same_room_is_the_usual_value() -> None:
    game, hunter, (s1, _) = make_round()
    put(hunter, tile(20, 15))                  # both in the hall, both right next to the bathroom wall
    put(s1, tile(26, 15))
    assert not visibility.behind_the_wall(game.house, s1, hunter)
    assert danger(game, s1) == usual(s1, hunter)
    put(hunter, tile(24, 16))                  # Hunter in the doorway: his regions include the hall = same room
    assert not visibility.behind_the_wall(game.house, s1, hunter)


def test_other_floor_is_false() -> None:
    game, hunter, (s1, _) = make_round()
    game.house = HouseMap(2)
    put(hunter, tile(20, 17))
    put(s1, tile(26, 15))
    assert visibility.behind_the_wall(game.house, s1, hunter)
    hunter.floor = 1
    assert not visibility.behind_the_wall(game.house, s1, hunter)


def test_living_room_wall_example() -> None:
    game, hunter, (s1, _) = make_round()
    put(s1, tile(10, 13))                      # hall
    put(hunter, tile(10, 6))                   # living room, 5 tiles from the hall
    assert danger(game, s1) == 0.0             # v19: calm (was 0.45 = "fast" before)
    put(hunter, tile(10, 8))                   # walks up to the wall
    assert danger(game, s1) == 1.0


def test_near_region_ignores_walls() -> None:
    house = HouseMap(1)
    x, y = tile(10, 13)
    living = frozenset({"living_room"})
    assert near_ok(house, x, y, living, 4.0)    # living-room tile (10, 9): 4 tiles away, behind the wall
    assert near_ok(house, x, y, living, 3.7)    # the doorway tile (8, 10) counts as the living room too (3.6)
    assert not near_ok(house, x, y, living, 3.5)


def near_ok(house: HouseMap, x: float, y: float, regions: frozenset[str], tiles: float) -> bool:
    return visibility.near_region(house, 0, x, y, regions, tiles * config.TILE_SIZE)


def test_server_logs_wall_heartbeat_on_and_off(caplog) -> None:
    game, hunter, (s1, _) = make_round()
    put(s1, tile(10, 13))
    put(hunter, tile(10, 6))
    with caplog.at_level("INFO", logger="eth.GAME"):
        danger(game, s1)
        assert "WALL HEARTBEAT" not in caplog.text
        put(hunter, tile(10, 8))
        danger(game, s1)
        danger(game, s1)                        # logged once, not every snapshot
        assert caplog.text.count(f"WALL HEARTBEAT ON {s1.name}") == 1 and s1.wall_scare
        put(hunter, tile(10, 4))
        danger(game, s1)
        assert f"WALL HEARTBEAT off {s1.name}" in caplog.text and not s1.wall_scare


def test_client_beats_at_once_when_danger_jumps() -> None:
    fake = FakeAudio()
    d = SoundDirector(fake, HouseMap(), random.Random(3))

    def beats() -> int:
        return sum(1 for p in fake.played if p[1] == "heartbeat")

    st = state()
    st["danger"] = 0.0
    d._heartbeat(st, 10.0)                      # v19: a soft calm beat, the next one 1.2 s later
    assert beats() == 1 and fake.played[-1][2] == CALM_VOLUME
    d._heartbeat(st, 10.1)
    assert beats() == 1
    st["danger"] = 1.0
    d._heartbeat(st, 10.2)                      # calm -> pounding: beat NOW, loud
    assert beats() == 2 and fake.played[-1][2] == POUNDING_VOLUME
    d._heartbeat(st, 10.2 + 0.6)                # then the usual schedule (0.65 s when pounding)
    assert beats() == 2
    d._heartbeat(st, 10.2 + 0.66)
    assert beats() == 3
