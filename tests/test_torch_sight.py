"""v17: torch-based sight, decided on the server.

1. A Hunter sees a Survivor only inside their own torch beam with no wall in between (torch off: nobody).
2. A Survivor who is not hiding sees a Hunter only inside their own torch beam with no wall in between
   (torch off: never).
3. A hiding Survivor sees a Hunter in the same room, or within 2.5 tiles of the spot even through a wall.
Beam length: 4.5 tiles on the Haunted House, 7 tiles on The Maze.
"""
from __future__ import annotations

import logging
import math
import random

import pygame
import pytest

from common import config
from common.house_map import HouseMap
from server import visibility
from server.game_state import GameState, Player
from tests.test_maze import maze_round
from tests.test_rules import RELEASED, START, go_to, living_spots, make_round, put, tile

T = config.TILE_SIZE


def sees(game: GameState, viewer: Player, target: Player, now: float = RELEASED) -> bool:
    """Is ``target`` in the STATE the server would send ``viewer`` right now?"""
    return target.id in {p["id"] for p in game.snapshot_for(viewer.id, now)["visible_players"]}


def aim_at(p: Player, target: Player) -> None:
    p.aim = math.atan2(target.y - p.y, target.x - p.x)


def torch(game: GameState, p: Player, on: bool) -> None:
    """Switch a torch the way the client does: through INPUT."""
    assert game.set_input(p.id, {"dx": 0, "dy": 0, "aim_angle": p.aim, "torch": on})


def hide(game: GameState, s: Player, spot) -> None:
    go_to(game, s, spot, START + 1)
    assert game.handle_action(s.id, {"kind": "hide", "target": spot.id}, START + 1)[0]


def open_run(house: HouseMap, tiles: int) -> tuple[int, int]:
    """A tile from which ``tiles`` more tiles to the east are open floor in one region (for range tests)."""
    for ty in range(house.height):
        for tx in range(house.width - tiles):
            run = [(tx + k, ty) for k in range(tiles + 1)]
            if any(house.is_solid_tile(0, x, y) for x, y in run):
                continue
            regions = {frozenset(house.regions_at(0, (x + 0.5) * T, (y + 0.5) * T)) for x, y in run}
            if len(regions) == 1:
                return tx, ty
    raise AssertionError("no straight open run")


def test_torch_lengths_per_map() -> None:
    assert HouseMap().torch_range == pytest.approx(4.5 * T)
    game, *_ = maze_round()
    assert game.house.torch_range == pytest.approx(7 * T)


# --- rule 1: the Hunter ----------------------------------------------------------------------------------
def test_hunter_sees_a_survivor_only_in_the_beam() -> None:
    game, hunter, (s, _) = make_round()
    put(hunter, tile(10, 13))                                 # the long open entrance hall
    hunter.aim = 0.0                                          # facing east
    put(s, tile(14, 13))                                      # 4 tiles ahead: in the 4.5-tile beam
    assert sees(game, hunter, s)
    put(s, tile(15, 13))                                      # 5 tiles: past the house beam
    assert not sees(game, hunter, s)
    put(s, tile(12, 15))                                      # close, but 45 deg off the aim (beam is 70 deg wide)
    assert not sees(game, hunter, s)
    put(s, tile(8, 13))                                       # right behind him
    assert not sees(game, hunter, s)


def test_a_wall_blocks_the_hunters_beam() -> None:
    game, hunter, (s, _) = make_round()
    put(hunter, tile(4, 12))                                  # entrance hall, facing north
    hunter.aim = -math.pi / 2
    put(s, tile(4, 9))                                        # living room, 3 tiles away behind the wall
    assert visibility.in_cone(hunter.x, hunter.y, hunter.aim, s.x, s.y)
    assert not visibility.hunter_can_see(game.house, hunter, s)
    put(hunter, tile(7, 12))                                  # through the doorway (doors don't block)
    put(s, tile(7, 9))
    assert visibility.hunter_can_see(game.house, hunter, s)


def test_without_the_torch_the_hunter_sees_no_survivor_and_catches_nobody_by_touch() -> None:
    game, hunter, (s, _) = make_round()
    put(hunter, tile(10, 13))
    hunter.aim = 0.0
    put(s, (hunter.x + 20, hunter.y))                         # touching distance
    torch(game, hunter, False)
    assert not hunter.torch and not sees(game, hunter, s)
    assert game.snapshot_for(hunter.id, RELEASED)["you"]["torch"] is False
    game.step(0.0, RELEASED)
    assert s.alive                                            # touching in the dark is not a catch
    torch(game, hunter, True)
    assert sees(game, hunter, s)
    game.step(0.0, RELEASED + 0.05)
    assert not s.alive


def test_the_hunter_beam_is_7_tiles_on_the_maze() -> None:
    game, hunter, (s, _) = maze_round()
    tx, ty = open_run(game.house, 8)
    put(hunter, tile(tx, ty))
    hunter.aim = 0.0
    put(s, tile(tx + 6.5, ty))                                # 6.5 tiles: in the maze beam
    assert visibility.hunter_can_see(game.house, hunter, s)
    put(s, tile(tx + 7.5, ty))                                # 7.5 tiles: out
    assert not visibility.hunter_can_see(game.house, hunter, s)


# --- rule 2: a Survivor who is not hiding ------------------------------------------------------------------
def test_a_survivor_sees_the_hunter_only_in_their_own_beam() -> None:
    game, hunter, (s, _) = make_round()
    put(s, tile(10, 13))
    put(hunter, tile(14, 13))
    hunter.aim = math.pi                                      # he looks away: his beam doesn't matter
    s.aim = 0.0                                               # she looks at him
    assert sees(game, s, hunter)
    s.aim = math.pi                                           # she looks away: clear line of sight, but not seen
    assert game.house.line_of_sight(0, s.x, s.y, hunter.x, hunter.y)
    assert not sees(game, s, hunter)
    s.aim = 0.0
    put(hunter, tile(15, 13))                                 # 5 tiles: past her 4.5-tile beam
    assert not sees(game, s, hunter)
    put(hunter, tile(11, 14))                                 # right next to her, 45 deg off (beam is 60 deg)
    assert not sees(game, s, hunter)


def test_a_wall_blocks_the_survivors_beam() -> None:
    game, hunter, (s, _) = make_round()
    put(s, tile(4, 12))
    s.aim = -math.pi / 2
    put(hunter, tile(4, 9))                                   # behind the living room wall
    assert not visibility.survivor_sees_hunter(game.house, s, hunter)
    put(s, tile(7, 12))                                       # through the doorway
    put(hunter, tile(7, 9))
    assert visibility.survivor_sees_hunter(game.house, s, hunter)


def test_with_the_torch_off_a_survivor_never_sees_the_hunter() -> None:
    game, hunter, (s, _) = make_round()
    put(s, tile(10, 13))
    put(hunter, tile(11, 13))                                 # one tile ahead, in the aim
    s.aim = 0.0
    torch(game, s, False)
    assert not sees(game, s, hunter)
    assert game.snapshot_for(s.id, RELEASED)["danger"] >= 0.9  # the heartbeat still warns her
    torch(game, s, True)
    assert sees(game, s, hunter)


def test_the_survivor_beam_is_7_tiles_on_the_maze() -> None:
    game, hunter, (s, _) = maze_round()
    tx, ty = open_run(game.house, 8)
    put(s, tile(tx, ty))
    s.aim = 0.0
    put(hunter, tile(tx + 6.5, ty))
    assert sees(game, s, hunter)
    put(hunter, tile(tx + 7.5, ty))
    assert not sees(game, s, hunter)


# --- rule 3: a hiding Survivor ------------------------------------------------------------------------------
def _hall_tiles(house: HouseMap, spot, lo: float, hi: float) -> list[tuple[float, float]]:
    """Entrance-hall floor points whose distance to ``spot`` is in [lo, hi] tiles."""
    found = []
    for ty in range(house.height):
        for tx in range(house.width):
            x, y = (tx + 0.5) * T, (ty + 0.5) * T
            if house.room_at(0, x, y) == "entrance_hall" and not house.is_solid_tile(0, tx, ty) and \
                    lo * T <= house.spot_distance(spot, 0, x, y) <= hi * T:
                found.append((x, y))
    return found


def _spot_by_the_hall(house: HouseMap):
    """A living-room spot with entrance-hall floor within 2.5 tiles (on the other side of the wall)."""
    return next(s for s in living_spots_of(house) if _hall_tiles(house, s, 0, 2.5))


def living_spots_of(house: HouseMap):
    return [s for s in house.spots if s.room_id == "living_room"]


def test_a_hiding_survivor_sees_the_hunter_anywhere_in_the_same_room_without_a_torch() -> None:
    game, hunter, (s, _) = make_round()
    spot = max(living_spots(game), key=lambda sp: sp.center[0])
    hide(game, s, spot)
    torch(game, s, False)                                     # no torch needed
    far = min(living_spots(game), key=lambda sp: sp.center[0])
    put(hunter, game.house.approach_points(far)[0])           # the far side of the living room
    assert game.house.room_at(0, hunter.x, hunter.y) == "living_room"
    assert game.house.spot_distance(spot, 0, hunter.x, hunter.y) > 2.5 * T
    assert sees(game, s, hunter)
    put(hunter, tile(10, 13))                                 # out in the entrance hall, far away
    assert not sees(game, s, hunter)


def test_a_hiding_survivor_senses_the_hunter_through_a_wall_within_2_5_tiles() -> None:
    game, hunter, (s, _) = make_round()
    spot = _spot_by_the_hall(game.house)
    hide(game, s, spot)
    near = _hall_tiles(game.house, spot, 0, 2.5)[0]
    put(hunter, near)                                         # the other side of the wall
    assert not game.house.line_of_sight(0, s.x, s.y, hunter.x, hunter.y) or \
        game.house.room_at(0, *near) != spot.room_id
    assert sees(game, s, hunter)
    farther = _hall_tiles(game.house, spot, 3.0, 4.0)
    assert farther
    put(hunter, farther[0])                                   # 3-4 tiles away, another room: not seen
    assert not sees(game, s, hunter)
    put(hunter, near)
    hunter.floor = 1                                          # right above, on the floor up: not seen
    assert not sees(game, s, hunter)


def test_the_hunter_still_never_receives_the_hiding_survivor() -> None:
    game, hunter, (s, _) = make_round()
    spot = living_spots(game)[0]
    hide(game, s, spot)
    put(hunter, game.house.approach_points(spot)[0])
    aim_at(hunter, s)
    assert sees(game, s, hunter) and not sees(game, hunter, s)


def test_hallway_spots_dont_count_as_a_room() -> None:
    game, hunter, (s, _) = maze_round()
    maze = game.house
    spot = next((sp for sp in maze.spots if sp.room_id in maze.hallways), None)
    if spot is None:
        pytest.skip("no path spot in this maze")
    hide(game, s, spot)
    far = next((x, y) for ty in range(maze.height) for tx in range(maze.width)
               for x, y in [((tx + 0.5) * T, (ty + 0.5) * T)]
               if maze.room_at(0, x, y) == spot.room_id and not maze.is_solid_tile(0, tx, ty)
               and maze.spot_distance(spot, 0, x, y) > 6 * T)
    put(hunter, far)                                          # on The Paths too, but far away
    assert not sees(game, s, hunter)


# --- wire fields ------------------------------------------------------------------------------------------
def test_input_torch_flag_and_state_fields() -> None:
    game, hunter, (s, _) = make_round()
    assert game.set_input(s.id, {"dx": 0, "dy": 0}) and s.torch          # missing = on
    assert game.set_input(s.id, {"dx": 0, "dy": 0, "torch": "no"}) and not s.torch   # only true is on
    assert game.set_input(s.id, {"dx": 0, "dy": 0, "torch": True}) and s.torch
    put(s, tile(10, 13))
    put(hunter, tile(12, 13))
    s.aim, hunter.aim = 0.0, math.pi
    view = {p["id"]: p for p in game.snapshot_for(s.id, RELEASED)["visible_players"]}
    assert view[hunter.id]["torch"] is True and view[hunter.id]["aim"] == pytest.approx(math.pi, abs=1e-3)
    assert view[s.id]["torch"] is True and "aim" in view[s.id]          # Survivors carry aim + torch now
    torch(game, s, False)
    game.force_end(RELEASED + 1)
    game.force_start(RELEASED + 2)
    assert all(p.torch for p in game.players.values())                 # a new round starts lit


def test_the_client_sends_the_torch_in_input() -> None:
    from client.network import NetworkClient
    net = NetworkClient("host", 1, "A", logging.getLogger("test"))
    sent = []

    class Out:
        def put_droppable(self, item):
            sent.append(item)
            return True

    class Link:
        out = Out()

        class dead:
            @staticmethod
            def is_set() -> bool:
                return False

    net._link = Link()
    net.send_input(0.0, 0.0, 1.0, False, False)
    net.send_input(0.0, 0.0, 1.0)
    assert sent[0] == ("INPUT", {"dx": 0.0, "dy": 0.0, "aim_angle": 1.0, "sneak": False, "torch": False})
    assert sent[1][1]["torch"] is True


# --- drawing ----------------------------------------------------------------------------------------------
def test_beams_are_drawn_with_the_servers_lengths(monkeypatch) -> None:
    import os
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    pygame.init()
    screen = pygame.Surface((640, 480))
    from client.lighting import SOFT_EDGE, SURVIVOR_CONE_ANGLE, Lighting, VideoSettings, draw_scene
    from tests.test_lighting import _view
    house = HouseMap()
    light = Lighting(screen, house, VideoSettings(), random.Random(0))
    calls = []
    real = light.cone_rays
    monkeypatch.setattr(light, "cone_rays", lambda *a: calls.append(a) or real(*a))
    v = _view(house, "survivor", aim=0.0)
    v.beams = [(v.me[0] + 40, v.me[1], 1.0)]                 # another Survivor's beam
    draw_scene(light, v)
    assert (0.0, SURVIVOR_CONE_ANGLE + 2 * SOFT_EDGE, house.torch_range) in [c[3:] for c in calls]  # mine (soft edge)
    assert (1.0, SURVIVOR_CONE_ANGLE, house.torch_range) in [c[3:] for c in calls]   # hers
    calls.clear()
    v = _view(house, "hunter", hunter_torch=False)
    v.hunters = [(v.me[0], v.me[1], 0.5, False, True)]
    before = screen.copy()
    draw_scene(light, v)
    lit_off = pygame.transform.average_color(screen)
    v.hunter_torch = True
    screen.blit(before, (0, 0))
    draw_scene(light, v)
    assert sum(pygame.transform.average_color(screen)[:3]) > sum(lit_off[:3])   # the beam lights things up
