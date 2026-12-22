"""House layout and collision tests."""
from __future__ import annotations

from collections import Counter, deque

import pytest

from common import config
from common.house_map import HouseMap
from common.send_queue import SendQueue
from server.game_state import GameState


ROOMS_BY_FLOOR = {
    0: {"entrance_hall", "living_room", "kitchen", "dining_room", "bathroom", "storage_room", "garage"},
    1: {"hallway", "master_bedroom", "kids_bedroom", "guest_bedroom", "upstairs_bathroom", "study",
        "attic_access"},
    2: {"upper_hallway", "library", "top_bathroom", "nursery", "old_chapel", "dusty_bedroom", "storeroom"},
}
SIZES = (1, 2, 3)


@pytest.mark.parametrize("floors", SIZES)
def test_seven_rooms_per_floor_and_five_to_six_spots_per_room(floors: int) -> None:
    house = HouseMap(floors)
    assert house.floors == floors and len(house.tiles) == floors
    for floor in range(floors):
        assert {r.id for r in house.rooms.values() if r.floor == floor} == ROOMS_BY_FLOOR[floor]
    per_room = Counter(s.room_id for s in house.spots)
    assert set(per_room) == set(house.rooms)
    assert all(5 <= n <= 6 for n in per_room.values()) and len(house.spots) == 40 * floors
    assert len({s.id for s in house.spots}) == len(house.spots)
    for spot in house.spots:                  # a spot is on its room's floor and usable from it
        assert spot.floor == house.rooms[spot.room_id].floor
        assert house.approach_points(spot)
    assert Counter(d.floor for d in house.doors.values()) == {f: 10 for f in range(floors)}
    assert len(house.portals) == 2 * floors


def test_a_smaller_building_is_the_bigger_one_without_its_top_floors() -> None:
    big, small = HouseMap(3), HouseMap(2)
    assert big.tiles[:2] == small.tiles and big.room_ids[:2] == small.room_ids
    assert [s for s in big.spots if s.floor < 2] == small.spots
    assert {h for h in big.holes if big.holes[h].floor < 2} == set(small.holes)
    assert HouseMap().floors == config.DEFAULT_FLOORS == 2
    with pytest.raises(ValueError):
        HouseMap(4)


def test_spots_fit_their_rooms() -> None:
    house = HouseMap()
    kinds = {room: {s.kind for s in house.spots if s.room_id == room} for room in house.rooms}
    assert {"under_bed", "wardrobe"} <= kinds["master_bedroom"]
    assert {"bed", "under_bed"} <= kinds["kids_bedroom"] and {"bed", "under_bed"} <= kinds["guest_bedroom"]
    assert {"coffin", "broken_closet"} <= kinds["attic_access"]
    for bath in ("bathroom", "upstairs_bathroom"):
        assert {"bathtub", "shower_curtain"} <= kinds[bath]
    assert {"cupboard", "fridge_side"} <= kinds["kitchen"]
    assert {"sofa", "curtain"} <= kinds["living_room"]
    assert {"desk", "bookshelf"} <= kinds["study"]
    assert {"boxes", "shelves"} <= kinds["storage_room"] and {"boxes", "shelves"} <= kinds["garage"]


HALLWAYS = ("entrance_hall", "hallway", "upper_hallway")


@pytest.mark.parametrize("floors", SIZES)
def test_two_staircases_per_pair_of_floors_with_free_landings(floors: int) -> None:
    house = HouseMap(floors)
    assert len(house.stairs) == 2 * (floors - 1)                 # a 1-floor building has no stairs
    for low in range(floors - 1):
        assert len(house.stairs_between(low, low + 1)) == 2
    for stairs in house.stairs.values():
        lx, ly = stairs.landing
        assert stairs.floors[1] == stairs.floors[0] + 1 < floors
        for floor in range(floors):
            on = floor in stairs.floors                          # only on its own two floors
            assert house.is_solid_tile(floor, stairs.tx, stairs.ty) == on
            assert not house.is_wall_tile(floor, stairs.tx, stairs.ty)   # never blocks sight
        for floor in stairs.floors:
            assert not house.is_solid_tile(floor, lx, ly)
            assert house.room_ids[floor][ly][lx] in HALLWAYS
        assert house.stairs_distance(stairs, *stairs.landing_point) <= config.INTERACT_RANGE
        assert stairs.other_floor(stairs.floors[0]) == stairs.floors[1]


def _corner_rooms(house: HouseMap) -> set[str]:
    """Rooms that touch an outer x-edge and an outer y-edge of the house."""
    out = set()
    for r in house.rooms.values():
        if r.x == 1 or r.x + r.w == house.width - 1:
            if r.y == 1 or r.y + r.h == house.height - 1:
                out.add(r.id)
    return out


def test_stairs_only_in_hallways_and_never_next_to_a_corner_room() -> None:
    house = HouseMap(3)
    corners = _corner_rooms(house)
    assert {"living_room", "kitchen", "garage", "storage_room", "library", "storeroom"} <= corners
    for stairs in house.stairs.values():
        for floor in stairs.floors:
            for tx in range(stairs.tx, stairs.tx + stairs.tw):
                for ty in range(stairs.ty, stairs.ty + stairs.th):
                    assert house.room_ids[floor][ty][tx] in HALLWAYS, (stairs.id, tx, ty)   # never in a room
                    for x in (tx - 1, tx, tx + 1):          # the rooms across the hallway walls
                        for y in (9, 17):
                            assert house.room_ids[floor][y][x] not in corners, (stairs.id, floor, x, y)
            for door in house.doors.values():               # never in a doorway's way
                if door.floor == floor:
                    for dx, dy in door.tiles:
                        assert max(abs(dx - x) for x in range(stairs.tx, stairs.tx + stairs.tw)) > 0 or \
                            min(abs(dy - y) for y in range(stairs.ty, stairs.ty + stairs.th)) > 1


@pytest.mark.parametrize("floors", SIZES)
def test_every_floor_tile_reachable_from_spawn_using_the_stairs(floors: int) -> None:
    """Flood fill over (floor, tx, ty); the only way between floors is a staircase landing."""
    house = HouseMap(floors)
    sx, sy = house.spawn_points()[0]
    start = (0, *house.tile_of(sx, sy))
    seen, todo = {start}, deque([start])
    while todo:
        f, x, y = todo.popleft()
        nexts = [(f, x + 1, y), (f, x - 1, y), (f, x, y + 1), (f, x, y - 1)]
        for s in house.stairs_on(f):
            if (x, y) == s.landing:
                nexts.append((s.other_floor(f), x, y))
        for n in nexts:
            if n not in seen and not house.is_solid_tile(*n):
                seen.add(n)
                todo.append(n)
    free = {(f, x, y) for f in range(floors) for y in range(house.height) for x in range(house.width)
            if not house.is_solid_tile(f, x, y)}
    assert free == seen
    assert {t[0] for t in seen} == set(range(floors))   # every floor is really there


def test_holes_in_about_half_the_rooms_never_bathrooms_or_doorways() -> None:
    house = HouseMap(3)
    rooms = [r for r in house.rooms.values() if r.id not in HALLWAYS]
    assert len(house.holes) == 8 and len(rooms) // 3 <= len(house.holes) <= 2 * len(rooms) // 3
    for hole in house.holes.values():
        assert hole.id == f"hole_{hole.room_id}" and "bathroom" not in hole.room_id
        assert house.room_ids[hole.floor][hole.ty][hole.tx] == hole.room_id
        assert not house.is_solid_tile(hole.floor, hole.tx, hole.ty)        # walkable for everyone else
        room = house.rooms[hole.room_id]
        assert abs(hole.tx - (room.x + room.w / 2)) <= 3 and abs(hole.ty - (room.y + room.h / 2)) <= 3
        for door in house.doors.values():
            if door.floor == hole.floor:
                assert all(max(abs(x - hole.tx), abs(y - hole.ty)) >= 2 for x, y in door.tiles), door.id
        assert not any((hole.floor, hole.tx + dx, hole.ty + dy) in house.spot_tiles
                       for dx in (-1, 0, 1) for dy in (-1, 0, 1))
        assert house.hole_at(hole.floor, *hole.center, 1) is hole
        assert house.hole_at(hole.floor, hole.center[0] + 19, hole.center[1], 18) is None


def test_distance_between_floors_goes_through_the_stairs() -> None:
    house = HouseMap(3)
    t = house.tile_size
    a, b = (10 * t, 13 * t), (30 * t, 13 * t)
    one, s1 = house.via_stairs_distance(0, *a, 1, *b)
    assert s1 is not None and s1.floors == (0, 1)
    two, s2 = house.via_stairs_distance(0, *a, 2, *b)
    assert s2 is not None and s2.floors == (1, 2) and two >= one        # through one staircase of each pair
    assert house.via_stairs_distance(2, *b, 0, *a)[0] == pytest.approx(two)
    assert HouseMap(1).via_stairs_distance(0, *a, 0, *b)[0] == pytest.approx(20 * t)


def test_walls_block_movement() -> None:
    house = HouseMap()
    x, y = house.spawn_points()[0]
    for _ in range(200):  # walk up into the entrance hall's top wall
        x, y = house.move_circle(0, x, y, 0, -8, config.PLAYER_RADIUS)
    assert not house.circle_collides(0, x, y, config.PLAYER_RADIUS)
    assert y > house.rooms["entrance_hall"].y * house.tile_size  # still inside the hall


def test_fast_steps_stop_flush_against_walls() -> None:
    house = HouseMap()
    step = config.MAX_SPEED * config.TICK_INTERVAL     # 12 px: the Hunter's step per tick
    assert step < config.PLAYER_RADIUS                 # small enough never to tunnel through a wall
    x, y = house.spawn_points()[0]
    for _ in range(200):
        x, y = house.move_circle(0, x, y, 0, -step, config.PLAYER_RADIUS)
    assert not house.circle_collides(0, x, y, config.PLAYER_RADIUS)
    assert house.circle_collides(0, x, y - step / 16, config.PLAYER_RADIUS)   # touching the wall, no gap
    x2, y2 = house.move_circle(0, x, y, step, -step, config.PLAYER_RADIUS)
    assert y2 == y and x2 == x + step                  # pushing diagonally into it still slides along


def test_side_doors_join_neighbours_on_the_same_side_of_the_hallway() -> None:
    house = HouseMap()
    side = {"door_bathroom_garage", "door_bathroom_storage_room", "door_kids_bedroom_upstairs_bathroom",
            "door_attic_access_study", "door_dining_room_living_room", "door_dining_room_kitchen",
            "door_master_bedroom_upstairs_bathroom", "door_guest_bedroom_study"}
    assert side <= set(house.doors)
    for door_id in side:  # walkable, between exactly the two rooms named in the id
        door = house.doors[door_id]
        assert len(door.rooms) == 2 and not any(r in ("entrance_hall", "hallway") for r in door.rooms)
        for tx, ty in door.tiles:
            assert not house.is_solid_tile(door.floor, tx, ty)
        a, b = (house.rooms[r] for r in door.rooms)
        assert a.floor == b.floor == door.floor and a.y == b.y  # same row = same side of the hallway


def test_spots_keep_doors_landings_and_portals_free() -> None:
    house = HouseMap()
    keep_free = {(p.floor, p.tx, p.ty) for p in house.portals.values()}
    keep_free |= {(f, *s.landing) for s in house.stairs.values() for f in s.floors}
    for door in house.doors.values():
        for tx, ty in door.tiles:
            for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if house.room_ids[door.floor][ty + dy][tx + dx]:
                    keep_free.add((door.floor, tx + dx, ty + dy))
    for spot in house.spots:
        for tx in range(spot.tx, spot.tx + spot.tw):
            for ty in range(spot.ty, spot.ty + spot.th):
                assert (spot.floor, tx, ty) not in keep_free, spot.id
                assert house.room_ids[spot.floor][ty][tx] == spot.room_id, spot.id


def test_two_portals_per_hallway_at_its_ends() -> None:
    house = HouseMap(3)
    assert len(house.portals) == 6
    for hall in HALLWAYS:
        room = house.rooms[hall]
        ends = sorted(p.tx for p in house.portals.values() if p.room_id == hall)
        assert ends == [room.x, room.x + room.w - 1]
    for p in house.portals.values():
        assert house.room_ids[p.floor][p.ty][p.tx] == p.room_id
        assert not house.is_solid_tile(p.floor, p.tx, p.ty) and not house.is_wall_tile(p.floor, p.tx, p.ty)
        assert house.portal_distance(p, p.floor, *p.center) == 0
        assert house.portal_distance(p, 1 - p.floor, *p.center) == float("inf")
        assert house.nearest_portal(p.floor, p.center[0] + 30, p.center[1], config.INTERACT_RANGE) is p


def test_floors_have_their_own_walls_and_rooms() -> None:
    house = HouseMap()
    t = house.tile_size
    assert house.room_at(0, 10 * t, 5 * t) == "living_room"
    assert house.room_at(1, 10 * t, 5 * t) == "master_bedroom"
    assert house.is_door_tile(0, 21, 10) and house.is_wall_tile(1, 21, 10)  # dining/hall door, downstairs only
    assert house.line_of_sight(0, 21.5 * t, 8.5 * t, 21.5 * t, 12.5 * t)    # through that door...
    assert not house.line_of_sight(1, 21.5 * t, 8.5 * t, 21.5 * t, 12.5 * t)  # ...a wall upstairs


def test_input_is_clamped_and_normalised() -> None:
    game = GameState()
    p = game.add_player("A")
    assert game.set_input(p.id, {"dx": 5, "dy": 5})
    assert abs((p.dx ** 2 + p.dy ** 2) ** 0.5 - 1.0) < 1e-9
    assert not game.set_input(p.id, {"dx": "x", "dy": 0})
    assert not game.set_input(p.id, {"dx": True, "dy": 0})
    assert not game.set_input(999, {"dx": 0, "dy": 0})


def test_send_queue_drops_state_but_keeps_critical() -> None:
    q = SendQueue(maxsize=5, droppable_limit=2)
    assert q.put_droppable("s1") and q.put_droppable("s2")
    assert not q.put_droppable("s3")          # backlog reached: STATE dropped
    assert q.put_critical("c1") and q.put_critical("c2") and q.put_critical("c3")
    assert not q.put_critical("c4")           # completely full: caller disconnects
    assert [q.get(0.01) for _ in range(5)] == ["s1", "s2", "c1", "c2", "c3"]
