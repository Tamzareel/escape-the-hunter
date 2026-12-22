"""v14: room visibility on the Haunted House (server) and the fog of war (client)."""
from __future__ import annotations

import math

import pygame
import pytest

from common import config
from common.maze_map import MazeMap
from server import visibility
from server.game_state import SPECTATOR, GameState, Player
from tests.test_horror_rules import walk
from tests.test_maze import maze_round
from tests.test_rules import RELEASED, make_round, put

T = config.TILE_SIZE
HALL_ABOVE_BATH = (24.5 * T, 13.5 * T)     # entrance hall, right above the bathroom door (tiles 24-25, 16)
IN_BATH_BELOW_DOOR = (24.5 * T, 17.5 * T)  # bathroom, seen straight through that door (4 tiles: in the beam)
BATH_DOORWAY = (24.5 * T, 16.5 * T)        # standing on the doorway tile
BATH_WEST = (20.5 * T, 22.0 * T)           # bathroom, by the side door to the garage (tiles 18, 21-22)
GARAGE_EAST = (16.5 * T, 22.0 * T)         # garage, on the other side of that side door
GARAGE_DOORWAY = (18.5 * T, 21.5 * T)      # in the side door between bathroom and garage


def sees(game: GameState, viewer: Player, target: Player, now: float = RELEASED) -> bool:
    return target.id in {p["id"] for p in game.snapshot_for(viewer.id, now)["visible_players"]}


def aim_at(p: Player, target: tuple[float, float]) -> None:
    p.aim = math.atan2(target[1] - p.y, target[0] - p.x)


def place(p: Player, pos: tuple[float, float], floor: int = 0) -> None:
    p.floor = floor
    put(p, pos)


# --- the regions -------------------------------------------------------------------------------------
def test_regions_rooms_hallways_and_doorways() -> None:
    game, *_ = make_round()
    house = game.house
    assert house.room_fog
    assert house.regions_at(0, *HALL_ABOVE_BATH) == {"entrance_hall"}
    assert house.regions_at(0, *IN_BATH_BELOW_DOOR) == {"bathroom"}
    assert house.regions_at(0, *BATH_DOORWAY) == {"bathroom", "entrance_hall"}
    assert house.regions_at(0, *GARAGE_DOORWAY) == {"bathroom", "garage"}
    assert house.regions_at(0, 0.5 * T, 0.5 * T) == frozenset()           # a wall


# --- from the hallway -----------------------------------------------------------------------------------
def test_from_the_hallway_nobody_inside_a_room_is_sent() -> None:
    game, hunter, (in_room, in_hall) = make_round()
    place(hunter, HALL_ABOVE_BATH)
    place(in_room, IN_BATH_BELOW_DOOR)
    place(in_hall, (24.5 * T, 15.3 * T))                        # also in the beam, in the hallway
    aim_at(hunter, IN_BATH_BELOW_DOOR)
    assert game.house.line_of_sight(0, hunter.x, hunter.y, in_room.x, in_room.y)   # the beam reaches...
    assert visibility.hunter_can_see(game.house, hunter, in_room)                   # ...the old rule: seen
    assert not sees(game, hunter, in_room)                      # v14: but never sent
    assert sees(game, hunter, in_hall)


def test_a_survivor_in_the_hallway_does_not_see_into_rooms_either() -> None:
    game, hunter, (s, other) = make_round()
    place(s, HALL_ABOVE_BATH)
    place(hunter, IN_BATH_BELOW_DOOR)                           # in s's torch beam, in line of sight
    place(other, (24.5 * T, 17.4 * T))                          # just inside the bathroom
    aim_at(s, IN_BATH_BELOW_DOOR)
    assert visibility.survivor_can_see(game.house, s, hunter) is True
    assert not sees(game, s, hunter) and not sees(game, s, other)
    place(hunter, (28.5 * T, 13.5 * T))                         # now in the hallway too
    aim_at(s, (hunter.x, hunter.y))
    assert sees(game, s, hunter)


# --- from inside a room -----------------------------------------------------------------------------------
def test_inside_a_room_you_see_that_room() -> None:
    game, hunter, (s, _) = make_round()
    place(hunter, (21.5 * T, 20.5 * T))
    place(s, (24.5 * T, 22.5 * T))
    aim_at(hunter, (s.x, s.y))
    aim_at(s, (hunter.x, hunter.y))                             # v17: each sees the other in their own torch
    assert sees(game, hunter, s) and sees(game, s, hunter)


def test_from_inside_a_room_the_neighbouring_room_stays_hidden() -> None:
    game, hunter, (in_garage, _) = make_round()
    place(hunter, BATH_WEST)
    place(in_garage, GARAGE_EAST)                               # 4 tiles away, through the open side door
    aim_at(hunter, GARAGE_EAST)
    assert game.house.line_of_sight(0, hunter.x, hunter.y, in_garage.x, in_garage.y)
    assert not sees(game, hunter, in_garage)                    # Hunter in the bathroom
    assert not sees(game, in_garage, hunter)                    # Survivor in the garage
    place(hunter, (24.5 * T, 18.0 * T))                         # bathroom, under its main door
    hall = (24.5 * T, 14.0 * T)
    place(in_garage, hall)                                      # now in the hallway, through the main door
    aim_at(hunter, hall)
    assert not sees(game, hunter, in_garage) and not sees(game, in_garage, hunter)


def test_from_a_neighbouring_room_survivors_dont_see_each_other() -> None:
    game, hunter, (a, b) = make_round()
    place(hunter, (40.5 * T, 13.5 * T))                         # far away in the hallway
    place(a, BATH_WEST)
    place(b, (BATH_WEST[0] - 2.8 * T, BATH_WEST[1]))            # 134 px: within the 150 px light
    assert visibility.survivor_can_see(game.house, a, b)        # the old rule
    assert not sees(game, a, b) and not sees(game, b, a)


def test_a_doorway_sees_both_sides() -> None:
    game, hunter, (s, other) = make_round()
    place(hunter, GARAGE_DOORWAY)
    place(s, BATH_WEST)
    place(other, GARAGE_EAST)
    aim_at(hunter, BATH_WEST)
    assert sees(game, hunter, s)                                # bathroom side
    aim_at(hunter, GARAGE_EAST)
    assert sees(game, hunter, other)                            # garage side
    place(s, BATH_DOORWAY)                                      # someone in a doorway is seen from both sides
    place(hunter, HALL_ABOVE_BATH)
    aim_at(hunter, BATH_DOORWAY)
    assert sees(game, hunter, s)
    place(hunter, IN_BATH_BELOW_DOOR)
    aim_at(hunter, BATH_DOORWAY)
    assert sees(game, hunter, s)


def test_walking_into_the_room_reveals_it() -> None:
    game, hunter, (s, _) = make_round()
    place(hunter, HALL_ABOVE_BATH)
    place(s, (24.5 * T, 20.5 * T))
    aim_at(hunter, (s.x, s.y))
    assert not sees(game, hunter, s)
    now = walk(game, hunter, 0, 1, RELEASED, 1.0)               # down through the door into the bathroom
    assert game.house.room_at(0, hunter.x, hunter.y) == "bathroom"
    aim_at(hunter, (s.x, s.y))                                  # (moving resets the aim)
    assert sees(game, hunter, s, now)


def test_other_floors_stay_hidden_as_before() -> None:
    game, hunter, (s, _) = make_round(seed=3)
    game.house = type(game.house)(2)
    place(hunter, HALL_ABOVE_BATH, 0)
    place(s, HALL_ABOVE_BATH, 1)
    assert not sees(game, hunter, s)


# --- not affected ------------------------------------------------------------------------------------------
def test_lobby_spectators_and_seen_by_hunter() -> None:
    game, hunter, (ghost, s) = make_round()
    ghost.role, ghost.alive = SPECTATOR, False
    place(hunter, HALL_ABOVE_BATH)
    place(s, IN_BATH_BELOW_DOOR)
    aim_at(hunter, IN_BATH_BELOW_DOOR)
    ghost_view = {p["id"]: p for p in game.snapshot_for(ghost.id, RELEASED)["visible_players"]}
    assert s.id in ghost_view and ghost_view[s.id]["seen_by_hunter"] is False   # ghosts get all; the
    game.phase = "LOBBY"                                                         # Hunter's view is filtered
    assert {p.id for p in visibility.visible_players(game, hunter, RELEASED)} == set(game.players)


def test_noises_and_danger_still_cross_rooms() -> None:
    game, hunter, (s, _) = make_round()
    place(hunter, HALL_ABOVE_BATH)
    place(s, (21.5 * T, 21.5 * T))                              # in the bathroom, out of sight
    hunter.sense_until = 1e9                                    # v22: footsteps reach him only while sensing
    now = walk(game, s, 1, 0, RELEASED, 1.0)
    snap = game.snapshot_for(hunter.id, now)
    assert s.id not in {p["id"] for p in snap["visible_players"]}
    assert any(n["kind"] == "step" for n in snap["noises"])     # he still hears the footsteps
    place(s, (21.5 * T, 17.5 * T))                              # v19: right behind the hall wall: the heart
    assert game.snapshot_for(s.id, now)["danger"] == 1.0        # still pounds through it (wall rule)


def test_the_maze_rooms_are_hidden_from_the_paths_and_back() -> None:
    """v15: on The Maze the rooms and The Paths are regions too (a doorway counts as both)."""
    game, hunter, (s, other, *_) = maze_round()
    maze = game.house
    assert isinstance(maze, MazeMap) and maze.room_fog
    door = next(d for d in maze.doors.values()
                if (lambda o: abs(d.tiles[0][0] - o[0]) + abs(d.tiles[0][1] - o[1]) == 1)(maze.door_outside(d.id)[0]))
    ox, oy = maze.door_outside(door.id)[0]
    dx, dy = door.tiles[0][0] - ox, door.tiles[0][1] - oy
    outside = ((ox + 0.5) * T, (oy + 0.5) * T)
    doorway = ((door.tiles[0][0] + 0.5) * T, (door.tiles[0][1] + 0.5) * T)
    inside = ((door.tiles[0][0] + dx + 0.5) * T, (door.tiles[0][1] + dy + 0.5) * T)
    room = next(r for r in door.rooms if r not in maze.hallways)
    assert maze.regions_at(0, *inside) == {room} and maze.regions_at(0, *outside) == {"maze_paths"}
    assert maze.regions_at(0, *doorway) == {room, "maze_paths"}
    place(hunter, outside)
    place(s, inside)
    place(other, ((outside[0] - dx * T), (outside[1] - dy * T)))   # behind the Hunter, on the paths
    aim_at(hunter, inside)
    assert visibility.hunter_can_see(maze, hunter, s)            # in the beam through the doorway...
    assert not sees(game, hunter, s)                              # ...but inside a room: never sent
    assert not sees(game, s, hunter) and not sees(game, s, other)  # and from the room, the paths are hidden
    place(s, doorway)                                             # a doorway sees (and is seen from) both sides
    assert sees(game, hunter, s)
    place(hunter, inside)
    place(s, (inside[0] + dx * T * 0.6, inside[1] + dy * T * 0.6))
    aim_at(hunter, (s.x, s.y))
    assert sees(game, hunter, s)                                  # both inside the same room


# --- the client fog ------------------------------------------------------------------------------------------
def covered(fog, house, floor: int = 0) -> set[str]:
    return {rid for rid, level in fog.levels.items() if level >= 1.0 and house.rooms[rid].floor == floor}


def test_fog_covers_every_room_but_yours() -> None:
    from client.fog import RoomFog
    game, *_ = make_round()
    house = game.house
    fog = RoomFog()
    floor0 = {r.id for r in house.rooms.values() if r.floor == 0}
    assert fog.update(house, 0, HALL_ABOVE_BATH, 1.0) == {"entrance_hall"}
    assert covered(fog, house) == floor0 - {"entrance_hall"}    # from the hallway: all 6 rooms
    fog.reset()
    fog.update(house, 0, IN_BATH_BELOW_DOOR, 1.0)
    assert covered(fog, house) == floor0 - {"bathroom"}         # from a room: the hallway too
    fog.reset()
    fog.update(house, 0, GARAGE_DOORWAY, 1.0)
    assert covered(fog, house) == floor0 - {"bathroom", "garage"}


def test_fog_fades_in_and_out() -> None:
    from client.fog import FADE_SECONDS, RoomFog
    game, *_ = make_round()
    house = game.house
    fog = RoomFog()
    fog.update(house, 0, HALL_ABOVE_BATH, 1.0)
    assert fog.levels["bathroom"] == 1.0 and fog.levels["entrance_hall"] == 0.0   # snaps at first
    fog.update(house, 0, IN_BATH_BELOW_DOOR, 1.0 + FADE_SECONDS / 2)
    assert fog.levels["bathroom"] == pytest.approx(0.5) and fog.levels["entrance_hall"] == pytest.approx(0.5)
    fog.update(house, 0, IN_BATH_BELOW_DOOR, 1.0 + FADE_SECONDS + 0.01)
    assert fog.levels["bathroom"] == 0.0 and fog.levels["entrance_hall"] == 1.0
    fog.update(house, 0, (0.5 * T, 0.5 * T), 2.0)               # a wall tile: keep the last regions
    assert fog.regions == {"bathroom"}


def test_fog_draws_dark_over_hidden_rooms_only() -> None:
    from client.fog import FOG_COLOR, RoomFog
    game, *_ = make_round()
    house = game.house
    screen = pygame.Surface((1280, 720))
    screen.fill((200, 200, 200))
    fog = RoomFog()
    fog.update(house, 0, HALL_ABOVE_BATH, 1.0)
    cam = (int(HALL_ABOVE_BATH[0] - 640), int(HALL_ABOVE_BATH[1] - 360))
    fog.draw(screen, house, 0, cam)

    def px(wx: float, wy: float) -> tuple:
        return tuple(screen.get_at((int(wx - cam[0]), int(wy - cam[1]))))[:3]

    assert px(*IN_BATH_BELOW_DOOR) == FOG_COLOR                 # the bathroom floor: hidden
    assert px(*HALL_ABOVE_BATH) == (200, 200, 200)              # our hallway: untouched
    assert px(*BATH_DOORWAY) == (200, 200, 200)                 # the doorway stays visible
    assert px(20 * T, 16.5 * T) == (200, 200, 200)              # and the wall between


def test_lights_in_other_rooms_are_not_drawn_and_the_house_is_darker() -> None:
    from client import lighting as lt
    game, *_ = make_round()
    screen = pygame.Surface((640, 480))
    light = lt.Lighting(screen, game.house, lt.VideoSettings())
    assert light.lamp_floor == lt.HOUSE_LAMP_FLOOR and lt.DARK_ALPHA >= 248
    lamps = [l for l in light.plan.lights[0] if l.kind == "lamp"]
    assert lamps and all(light.light_regions(l) for l in lamps)
    lamp = lamps[0]
    room = next(iter(light.light_regions(lamp)))
    me = (lamp.x + 30, lamp.y)
    cam = (int(me[0] - 320), int(me[1] - 240))

    def lit(regions) -> int:
        screen.fill((200, 200, 200))
        light.plan.lights = {0: [lamp]}
        lt.draw_scene(light, lt.View(floor=0, cam=cam, now=1.0, look="survivor", me=(me[0] - 5000, me[1]),
                                     flashlight_on=False, regions=regions))
        return screen.get_at((320 - 30, 240))[0]               # at the lamp

    other = frozenset({"some_other_room"})
    assert lit(None) == lit(frozenset({room}))
    assert lit(other) < lit(frozenset({room}))                  # not lit from another room


def test_maze_fog_covers_exactly_the_room_tiles() -> None:
    """v15: maze rooms are irregular, so each is covered by one rectangle per row run of its tiles;
    from the paths every room is covered, from a room The Paths are covered too."""
    from client.fog import RoomFog
    game, *_ = maze_round()
    maze = game.house
    fog = RoomFog()
    for room in maze.rooms.values():
        rects = fog.room_rects(maze, room)
        covered_tiles = {(x // T, y // T) for r in rects for x in range(r.x, r.right, T) for y in range(r.y, r.bottom, T)}
        assert covered_tiles == set(room.tile_set), room.id           # every floor tile, nothing else
    door = next(iter(maze.doors.values()))
    room = next(r for r in door.rooms if r not in maze.hallways)
    ox, oy = maze.door_outside(door.id)[0]
    assert fog.update(maze, 0, ((ox + 0.5) * T, (oy + 0.5) * T), 1.0) == {"maze_paths"}
    assert covered(fog, maze) == set(maze.rooms) - {"maze_paths"}     # from the paths: every room dark
    fog.reset()
    inside = next(iter(maze.rooms[room].tile_set))
    fog.update(maze, 0, ((inside[0] + 0.5) * T, (inside[1] + 0.5) * T), 1.0)
    assert covered(fog, maze) == set(maze.rooms) - {room}              # from a room: the paths too
