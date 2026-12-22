"""v12 The Maze: the map setting, the generated layout, the room exit warp, potions, and the old rules on it."""
from __future__ import annotations

import math
import random
from collections import deque
from types import SimpleNamespace

import pytest

from common import config
from common.house_map import HouseMap
from common.maps import build_map
from common.maze_map import CLEARING, MAX_ROOMS, MIN_ROOMS, PATHS, SPOT_KINDS, MazeMap
from server.admin import AdminConsole
from server.game_state import ROUND, GameState, Player, Potion
from tests.test_horror_rules import walk
from tests.test_portals_lobby import events, last_lobby
from tests.test_rules import START

T = config.TILE_SIZE
SEED = 7
RELEASED = START + config.HEAD_START + 0.01


def lobby(n: int = 3, maze_seed: int | None = None) -> tuple[GameState, list[Player]]:
    house = MazeMap(maze_seed) if maze_seed is not None else None
    game = GameState(house=house, rng=random.Random(1))
    return game, [game.add_player(f"P{i}", now=0) for i in range(n)]


def maze_round(n: int = 3, seed: int = SEED) -> tuple[GameState, Player, list[Player]]:
    """A round on The Maze; P0 is the Hunter."""
    game, players = lobby(n, seed)
    game.set_next_hunter(players[0].name)
    for p in players:
        game.set_ready(p.id, True, now=0)
    assert game.start_game(game.host_id, now=0)[0]
    game.step(0.05, now=START)
    assert game.phase == ROUND and game.hunter is players[0]
    return game, players[0], players[1:]


def tile_center(tx: float, ty: float) -> tuple[float, float]:
    return (tx + 0.5) * T, (ty + 0.5) * T


def put(p: Player, pos: tuple[float, float]) -> None:
    p.floor = 0
    p.x, p.y = pos


def settings(game: GameState, p: Player, now: float = 1.0, **extra) -> tuple[bool, str]:
    return game.set_lobby_settings(p.id, {"hunter": "random", "duration_s": 300, **extra}, now)


def door_way(maze: MazeMap, door_id: str) -> tuple[tuple[float, float], tuple[int, int]]:
    """(a point inside the room just behind the doorway, the direction out of the room)."""
    door = maze.doors[door_id]
    (ax, ay), (ox, oy) = door.tiles[0], maze.door_outside(door_id)[0]
    d = (ox - ax, oy - ay)
    mid = ((door.tiles[0][0] + door.tiles[1][0]) / 2, (door.tiles[0][1] + door.tiles[1][1]) / 2)
    return tile_center(mid[0] - d[0], mid[1] - d[1]), d


def walk_out(game: GameState, p: Player, door_id: str, now: float, seconds: float = 0.6) -> float:
    inside, (dx, dy) = door_way(game.house, door_id)
    put(p, inside)
    p.warp_room = game.house.room_at(0, *inside)
    return walk(game, p, dx, dy, now, seconds)


def reachable(maze: MazeMap) -> set[tuple[int, int]]:
    start = maze.tile_of(*maze.spawn_points()[0])
    seen, todo = {start}, deque([start])
    while todo:
        x, y = todo.popleft()
        for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if n not in seen and not maze.is_solid_tile(0, *n):
                seen.add(n)
                todo.append(n)
    return seen


# --- the map setting --------------------------------------------------------------------------
def test_the_host_changes_the_map_and_everyone_gets_it() -> None:
    game, (host, guest, _) = lobby()
    assert game.settings_view()["map"] == "house" and isinstance(game.settings_view()["map_seed"], int)
    game.drain_outbox()
    ok, detail = settings(game, host, map="maze")
    assert ok and "The Maze" in detail
    assert isinstance(game.house, MazeMap) and game.house.seed == game.map_seed
    data = last_lobby(game)
    assert data["settings"]["map"] == "maze" and data["settings"]["map_seed"] == game.map_seed
    cx, cy, cw, ch = CLEARING
    for p in game.players.values():                             # everyone back in the clearing
        tx, ty = game.house.tile_of(p.x, p.y)
        assert cx <= tx < cx + cw and cy <= ty < cy + ch and p.floor == 0
    assert settings(game, guest, map="house") == (False, "not host")
    assert settings(game, host, map="castle") == (False, "bad map")
    assert settings(game, host, map=5) == (False, "bad map")
    ok, _ = settings(game, host, floors=3)                      # stored for the house, the maze stays
    assert ok and isinstance(game.house, MazeMap) and game.floors == 3
    assert settings(game, host, map="house")[0]
    assert type(game.house) is HouseMap and game.house.floors == 3


def test_admin_setmap() -> None:
    game, _ = lobby()

    class FakeServer:
        def room_for(self, code):
            return (SimpleNamespace(code=417, game=game), "") if code in (None, "417") else (None, "no room")
    console = AdminConsole(FakeServer())
    assert console.execute("/setmap 417 maze") == ["room 417: map: The Maze"]
    assert game.map_name == "maze" and isinstance(game.house, MazeMap)
    assert "usage" in console.execute("/setmap 417 castle")[0]
    game.phase = ROUND
    assert "not during a round" in console.execute("/setmap house")[0]


def test_round_start_carries_the_map_and_a_new_maze_comes_after_the_round() -> None:
    game, hunter, _ = maze_round()
    starts = [m for m in game.drain_outbox() if m.msg_type == "ROUND_START"]
    assert starts and all(m.data["map"] == "maze" and m.data["map_seed"] == SEED and m.data["floors"] == 1
                          for m in starts)
    game._end_round("HUNTER", "test", RELEASED)
    assert game.map_seed != SEED and game.house.seed == game.map_seed     # built for the next round
    assert last_lobby(game)["settings"]["map_seed"] == game.map_seed


def test_build_map_is_the_same_everywhere() -> None:
    a, b = build_map("maze", 2, 1234), build_map("maze", 2, 1234)
    assert a.tiles == b.tiles and sorted(a.rooms) == sorted(b.rooms) and [s.id for s in a.spots] == [s.id for s in b.spots]
    assert [p.kind for p in a.decor] == [p.kind for p in b.decor]
    assert type(build_map("house", 3, 1234)) is HouseMap and build_map("house", 3, 1234).floors == 3


# --- the layout -------------------------------------------------------------------------------
@pytest.mark.parametrize("seed", range(0, 400, 10))
def test_every_room_path_and_spot_can_be_reached(seed: int) -> None:
    maze = MazeMap(seed)
    assert maze.floors == 1 and maze.portals == {} and maze.stairs == {}
    assert PATHS in maze.rooms and maze.hallways == (PATHS,)   # every id room_at returns is a room
    rooms = [r for r in maze.rooms.values() if r.id != PATHS]
    assert MIN_ROOMS <= len(rooms) <= MAX_ROOMS
    reach = reachable(maze)
    open_tiles = {(x, y) for y in range(maze.height) for x in range(maze.width) if not maze.is_solid_tile(0, x, y)}
    assert open_tiles == reach                                  # every room tile, doorway and path tile
    for room in rooms:
        assert len(room.tile_set) < room.w * room.h             # an irregular shape, never a rectangle
        assert any(room.id in d.rooms for d in maze.doors.values())
        spots = [s for s in maze.spots if s.room_id == room.id]
        assert 2 <= len(spots) <= 4
    assert sum(s.room_id == PATHS for s in maze.spots) >= 3     # a few along the paths too
    for spot in maze.spots:
        assert spot.kind in SPOT_KINDS
        assert any(maze.tile_of(*pt) in reach for pt in maze.approach_points(spot)), spot.id
    assert 1 <= len(maze.holes) <= len(rooms) // 2
    for door in maze.doors.values():                            # a doorway always opens onto the paths
        assert PATHS in door.rooms and all(maze.room_ids[0][y][x] == PATHS for x, y in maze.door_outside(door.id))


def test_a_free_spawn_point_for_every_player_in_the_clearing() -> None:
    maze = MazeMap(SEED)
    points = maze.spawn_points()
    assert len(points) >= config.MAX_PLAYERS
    assert min(math.dist(a, b) for i, a in enumerate(points) for b in points[i + 1:]) > T
    cx, cy, cw, ch = CLEARING
    for x, y in points:
        tx, ty = maze.tile_of(x, y)
        assert cx <= tx < cx + cw and cy <= ty < cy + ch
        assert not maze.circle_collides(0, x, y, config.PLAYER_RADIUS)
    assert not any(cx <= p.tx < cx + cw and cy <= p.ty < cy + ch for p in maze.decor)


def test_rooms_are_scattered_not_in_a_row() -> None:
    for seed in (1, 2, 3):
        rooms = [r for r in MazeMap(seed).rooms.values() if r.id != PATHS]
        assert len({r.y for r in rooms}) >= 5 and len({r.x for r in rooms}) >= 5


# --- room exit warp ---------------------------------------------------------------------------
def a_door(game: GameState, far_from: Player) -> str:
    """A doorway at least 600 px from ``far_from`` (so many warp targets stay far from the Hunter)."""
    return next(d.id for d in game.house.doors.values()
                if math.dist(d.center, (far_from.x, far_from.y)) > 600)


def test_walking_out_of_a_room_warps_a_survivor_to_another_rooms_doorway() -> None:
    game, hunter, (s, *_) = maze_round()
    door_id = a_door(game, hunter)
    left_room = next(r for r in game.house.doors[door_id].rooms if r != PATHS)
    game.drain_outbox()
    walk_out(game, s, door_id, RELEASED)
    warped = events(game, "warped")
    assert len(warped) == 1 and warped[0].to == [s.id]          # only that Survivor learns of it
    data = warped[0].data
    assert data["from_room"] == left_room and data["to_room"] != left_room
    target = game.house.doors[data["door_id"]]
    assert left_room not in target.rooms and data["to_room"] in target.rooms
    tx, ty = game.house.tile_of(s.x, s.y)
    assert not game.house.is_solid_tile(0, tx, ty) and game.house.room_at(0, s.x, s.y) == PATHS
    assert math.dist((s.x, s.y), target.center) < 2 * T         # right outside that doorway
    assert math.dist((s.x, s.y), (hunter.x, hunter.y)) >= config.WARP_MIN_HUNTER_DISTANCE
    assert not game.house.circle_collides(0, s.x, s.y, config.PLAYER_RADIUS)


def test_warps_keep_away_from_the_hunter_and_never_back_to_the_same_room() -> None:
    game, hunter, (s, *_) = maze_round()
    rng = random.Random(3)
    for _ in range(30):
        left = rng.choice([r for r in game.house.rooms if r != PATHS])
        put(hunter, game.house.door_outside(rng.choice(list(game.house.doors)))[0])
        hunter.x, hunter.y = tile_center(*game.house.tile_of(hunter.x, hunter.y))
        door, point = game._warp_target(left)
        assert left not in door.rooms
        assert math.dist(point, (hunter.x, hunter.y)) >= config.WARP_MIN_HUNTER_DISTANCE


def walked_out_normally(game: GameState, p: Player, door_id: str) -> bool:
    """On the paths, a few steps from the doorway they used."""
    return game.house.room_at(0, p.x, p.y) == PATHS and \
        math.dist((p.x, p.y), game.house.doors[door_id].center) < 4 * T


def test_the_hunter_and_bots_leave_rooms_normally() -> None:
    game, hunter, (s, bot) = maze_round()
    bot.is_bot = True
    door_id = a_door(game, s)
    game.drain_outbox()
    walk_out(game, hunter, door_id, RELEASED)
    assert walked_out_normally(game, hunter, door_id)
    bot_door = a_door(game, hunter)
    walk_out(game, bot, bot_door, RELEASED + 2)
    assert walked_out_normally(game, bot, bot_door) and events(game, "warped") == []


def test_no_warp_in_the_lobby_or_on_the_house() -> None:
    game, (p, *_) = lobby(maze_seed=SEED)
    door_id = next(iter(game.house.doors))
    walk_out(game, p, door_id, 1.0)
    assert walked_out_normally(game, p, door_id)


# --- potions ----------------------------------------------------------------------------------
def test_potions_are_placed_at_round_start_on_free_tiles() -> None:
    game, _, survivors = maze_round(n=4)
    assert len(game.potions) == max(config.POTIONS_MIN, config.POTIONS_PER_SURVIVOR * len(survivors))
    allowed = set(game.house.potion_tiles())
    for potion in game.potions.values():
        assert game.house.tile_of(potion.x, potion.y) in allowed
    snap = game.snapshot_for(game.hunter.id, RELEASED)
    assert len(snap["potions"]) == len(game.potions) and snap["you"]["potions"] is None   # the Hunter sees them
    assert game.snapshot_for(survivors[0].id, RELEASED)["you"]["potions"] == {"held": 0, "collected": 0, "max": 2}


def line_up_potions(game: GameState, n: int) -> list[tuple[float, float]]:
    """n potions on one straight stretch of path; returns their positions."""
    maze = game.house
    for y in range(maze.height):
        for x in range(1, maze.width - 3 * n):
            run = [(x + 2 * i, y) for i in range(n)]
            if all(t in set(maze.potion_tiles()) and all(not maze.is_solid_tile(0, tx, y) for tx in range(x - 1, x + 2 * n))
                   for t in run):
                game.potions = {i: Potion(i, *tile_center(tx, ty)) for i, (tx, ty) in enumerate(run, 1)}
                return [tile_center(tx, ty) for tx, ty in run]
    raise AssertionError("no straight stretch")


def test_two_potions_at_most_and_never_the_hunter() -> None:
    game, hunter, (s, *_) = maze_round()
    spots = line_up_potions(game, 3)
    put(hunter, (spots[0][0] - T, spots[0][1]))
    walk(game, hunter, 1, 0, RELEASED, 1.4)
    assert len(game.potions) == 3                                # the Hunter walked over all of them
    put(hunter, tile_center(*game.house.tile_of(*game.house.spawn_points()[0])))
    game.drain_outbox()
    put(s, (spots[0][0] - T, spots[0][1]))
    s.warp_room = PATHS
    walk(game, s, 1, 0, RELEASED + 2, 1.6)
    picked = events(game, "potion_picked")
    assert [m.data["collected"] for m in picked] == [1, 2] and all(m.to == [s.id] for m in picked)
    assert s.potions_held == 2 and s.potions_collected == 2 and len(game.potions) == 1   # the 3rd stays
    s.potions_held = 0                                           # drunk: still no third pick-up
    put(s, (spots[2][0] - T, spots[2][1]))
    walk(game, s, 1, 0, RELEASED + 4, 0.6)
    assert len(game.potions) == 1 and s.potions_collected == 2


def test_drinking_a_potion_lands_in_a_valid_room() -> None:
    game, hunter, (s, *_) = maze_round()
    assert game.handle_action(s.id, {"kind": "potion"}, RELEASED) == (False, "no potions")
    rng = random.Random(5)
    for i in range(20):
        put(s, tile_center(*rng.choice(game.house.potion_tiles())))
        put(hunter, tile_center(*rng.choice(game.house.potion_tiles())))
        here = game.house.room_at(0, s.x, s.y)
        hunter_room = game.house.room_at(0, hunter.x, hunter.y)
        s.potions_held = 1
        game.drain_outbox()
        ok, _ = game.handle_action(s.id, {"kind": "potion"}, RELEASED + i)
        assert ok and s.potions_held == 0
        room = game.house.room_at(0, s.x, s.y)
        assert room in game.house.rooms and room != PATHS and room not in (here, hunter_room)
        assert math.dist((s.x, s.y), (hunter.x, hunter.y)) >= config.POTION_MIN_HUNTER_DISTANCE
        tile = game.house.tile_of(s.x, s.y)
        assert not game.house.is_solid_tile(0, *tile) and (0, *tile) not in game.house.hole_tiles
        sent = events(game, "potion_teleport")
        assert len(sent) == 1 and sent[0].to == [s.id] and sent[0].data["to_room"] == room


def test_the_hunter_cannot_drink_and_hidden_survivors_cannot_either() -> None:
    game, hunter, (s, *_) = maze_round()
    hunter.potions_held = 1
    assert game.handle_action(hunter.id, {"kind": "potion"}, RELEASED) == (False, "not allowed for your role")
    s.potions_held = 1
    s.hidden_spot = game.house.spots[0].id
    assert game.handle_action(s.id, {"kind": "potion"}, RELEASED) == (False, "hidden")


def test_no_potions_on_the_house() -> None:
    from tests.test_rules import make_round
    game, _, (s, *_) = make_round()
    assert game.potions == {} and game.snapshot_for(s.id, RELEASED)["potions"] == []
    assert game.snapshot_for(s.id, RELEASED)["you"]["potions"] is None
    s.potions_held = 1
    assert game.handle_action(s.id, {"kind": "potion"}, RELEASED) == (False, "no potions")


# --- the other rules on The Maze ----------------------------------------------------------------
def test_no_portals_and_no_stairs_on_the_maze() -> None:
    game, _, (s, *_) = maze_round()
    assert game.house.portals == {}
    assert game.handle_action(s.id, {"kind": "portal", "target": "portal_entrance_hall_east"}, RELEASED) == \
        (False, "unknown portal")
    assert game.handle_action(s.id, {"kind": "stairs", "target": "stairs_0_west"}, RELEASED) == \
        (False, "unknown stairs")


def test_room_cooldown_works_on_maze_rooms_but_never_on_the_paths() -> None:
    game, hunter, (s, *_) = maze_round()
    door_id = a_door(game, s)
    room = next(r for r in game.house.doors[door_id].rooms if r != PATHS)
    inside, _ = door_way(game.house, door_id)
    put(hunter, inside)
    game.step(0.05, RELEASED)
    walk_out(game, hunter, door_id, RELEASED + 0.05)
    assert set(game.room_cooldowns) == {room}


def test_falling_and_catching_work_on_the_maze() -> None:
    game, hunter, (s, *_) = maze_round()
    hole = next(iter(game.house.holes.values()))
    put(s, (hole.center[0] - T, hole.center[1]))
    s.warp_room = hole.room_id
    walk(game, s, 1, 0, RELEASED, 0.5)
    assert s.fall is not None and s.fall.hole_id == hole.id
    put(hunter, (s.x - 20, s.y))
    hunter.aim = 0.0
    game.step(0.05, RELEASED + 1)
    assert not s.alive


def test_bumps_on_the_maze_come_from_the_maze_props_only() -> None:
    from common.props import sounding_props
    game, _, (s, *_) = maze_round()
    maze = game.house
    mine = maze.sounding_props()
    # a tile with a sounding house prop that is open, silent ground on the maze: no bump there
    tx, ty = next((x, y) for (f, x, y) in sounding_props() if f == 0 and (0, x, y) not in mine
                  and not maze.is_solid_tile(0, x, y) and not maze.is_solid_tile(0, x - 1, y))
    s.x, s.y = tile_center(tx, ty)
    assert game._bumped_object(s, tile_center(tx - 1, ty), []) is None
    # a maze prop that sounds (bones, a skull, glass, chains, a barrel): stepping onto it bumps
    prop, material = next(v for v in mine.values())
    s.x, s.y = tile_center(prop.tx, prop.ty)
    found = game._bumped_object(s, tile_center(prop.tx - 1, prop.ty), [])
    assert found is not None and found[2] == material


def test_bot_flag_reaches_the_server(server) -> None:   # noqa: F811 (pytest fixture)
    from client.network import NetworkClient
    from tests.test_reliability import HOST, game_of, log, wait_for
    net = NetworkClient(HOST, server.port, "Botty", log, bot=True)
    net.connect()
    net.create_room()
    net.wait_for_room()
    game = game_of(server, net)
    wait_for(lambda: any(p.is_bot for p in game.players.values()))
    human = NetworkClient(HOST, server.port, "Human", log)
    human.connect()
    human.join_room(net.room_code)
    human.wait_for_room()
    assert not game.find_by_name("Human").is_bot
    net.close()
    human.close()


from tests.test_reliability import server  # noqa: E402,F401  (pytest fixture)
