"""Visibility tests (server/visibility.py): cone, range, walls, per-player filtering."""
from __future__ import annotations

import json
import math

from common import config
from server import visibility
from server.game_state import SPECTATOR
from tests.test_rules import RELEASED, START, make_round, put, tile


def test_cone_angle_and_range() -> None:
    assert visibility.in_cone(0, 0, 0.0, 100, 0)
    a30, a40 = math.radians(30), math.radians(40)
    assert visibility.in_cone(0, 0, 0.0, 100 * math.cos(a30), 100 * math.sin(a30))      # inside 35 deg
    assert not visibility.in_cone(0, 0, 0.0, 100 * math.cos(a40), 100 * math.sin(a40))  # outside
    assert not visibility.in_cone(0, 0, 0.0, config.TORCH_TILES_HOUSE * config.TILE_SIZE + 1, 0)  # too far
    assert not visibility.in_cone(0, 0, 0.0, -100, 0)                                   # behind
    assert visibility.in_cone(0, 0, 2 * math.pi - 0.1, 100 * math.cos(0.1), 100 * math.sin(0.1))  # wraps


def test_walls_block_line_of_sight_but_doors_do_not() -> None:
    game, hunter, survivors = make_round()
    s = survivors[0]
    hunter.aim = -math.pi / 2  # facing up (north)
    put(hunter, tile(4, 12))   # entrance hall, below the living room wall (door is at x = 7-8)
    put(s, tile(4, 8))         # living room, 4 tiles up: in the cone but behind the wall
    assert visibility.in_cone(hunter.x, hunter.y, hunter.aim, s.x, s.y)
    assert not visibility.hunter_can_see(game.house, hunter, s)
    put(hunter, tile(7, 12))   # same, but looking through the doorway
    put(s, tile(7, 8))
    assert visibility.hunter_can_see(game.house, hunter, s)


def _ids(snapshot) -> set[int]:
    return {p["id"] for p in snapshot["visible_players"]}


def test_hunter_state_excludes_hidden_and_out_of_cone_survivors() -> None:
    game, hunter, (s1, s2) = make_round()
    put(hunter, tile(16, 13))
    hunter.aim = 0.0
    put(s1, tile(19, 13))      # in front of the Hunter
    put(s2, tile(13, 13))      # behind
    game.step(0.0, RELEASED)
    snap = game.snapshot_for(hunter.id, RELEASED)
    assert _ids(snap) == {hunter.id, s1.id}
    # s1 hides: gone from the Hunter's STATE even though the spot is in the cone
    spot = next(sp for sp in game.house.spots if sp.id == "entrance_hall_curtain_1")
    put(s1, game.house.approach_points(spot)[0])
    assert game.handle_action(s1.id, {"kind": "hide", "target": spot.id}, RELEASED)[0]
    hunter.aim = math.atan2(s1.y - hunter.y, s1.x - hunter.x)
    snap = game.snapshot_for(hunter.id, RELEASED)
    assert s1.id not in _ids(snap)
    assert "entrance_hall_curtain_1" not in json.dumps(snap)  # not even the spot id leaks


def test_hunter_sees_nothing_during_head_start() -> None:
    game, hunter, (s1, _) = make_round()
    hunter.aim = 0.0
    put(s1, (hunter.x + 60, hunter.y))
    assert _ids(game.snapshot_for(hunter.id, START + 1)) == {hunter.id}


def test_hunter_never_receives_traps() -> None:
    game, hunter, (s1, s2) = make_round()
    put(s1, tile(30, 12))
    assert game.handle_action(s1.id, {"kind": "trap"}, START)[0]
    put(s1, tile(33, 12))
    assert game.handle_action(s1.id, {"kind": "trap"}, START)[0]
    put(s2, tile(34, 20))
    assert game.handle_action(s2.id, {"kind": "trap"}, START)[0]
    hunter_snap = game.snapshot_for(hunter.id, RELEASED)
    assert hunter_snap["my_traps"] == []
    s1_snap = game.snapshot_for(s1.id, RELEASED)
    assert len(s1_snap["my_traps"]) == 2 and all(t["owner_id"] == s1.id for t in s1_snap["my_traps"])
    s2.role, s2.alive = SPECTATOR, False
    assert len(game.snapshot_for(s2.id, RELEASED)["my_traps"]) == 3


def test_survivor_view_light_radius_hunter_los_and_spectator_sees_all() -> None:
    game, hunter, (s1, s2) = make_round()
    put(s1, tile(10, 13))
    put(s2, tile(12, 13))                 # 96 px: inside the light radius
    put(hunter, tile(14, 13))             # 192 px, in s1's torch beam (aim 0 = east), clear line of sight
    snap = game.snapshot_for(s1.id, RELEASED)
    assert _ids(snap) == {s1.id, s2.id, hunter.id}
    assert snap["danger"] == 0.0          # v19: 192 px > POUNDING_RANGE (160): calm
    put(s2, tile(15, 13))                 # 240 px: outside the light radius
    put(hunter, tile(10, 5))              # living room, behind a wall
    assert _ids(game.snapshot_for(s1.id, RELEASED)) == {s1.id}
    s2.role, s2.alive = SPECTATOR, False  # caught -> spectator sees everyone, hidden or not
    assert _ids(game.snapshot_for(s2.id, RELEASED)) == {p.id for p in game.players.values()}


def test_lobby_everyone_sees_everyone() -> None:
    from server.game_state import GameState
    game = GameState()
    a, b = game.add_player("A", now=0), game.add_player("B", now=0)
    assert _ids(game.snapshot_for(a.id, 0)) == {a.id, b.id}
