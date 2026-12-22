"""Client graphics (no window needed): procedural sprites, PNG override, decor placement, animation helpers."""
from __future__ import annotations

import math
import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame
import pytest

from common.house_map import FLOOR, HouseMap
from client import decor
from client.anim import SWING_TIME, Animator, RoomLabel, open_doors, swing_frame
from client.atmosphere import Haunting
from client.sprites import (FLOOR_STYLE, HUNTER_SIZE, LOOKS, PROP_KINDS, SPOT_LOOK, SWING_FRAMES, WALK_FRAMES,
                            Sprites, grade)


@pytest.fixture(scope="module")
def house() -> HouseMap:
    return HouseMap(3)   # v10: the full building (props and haunts cover all three floors)


@pytest.fixture(scope="module")
def sprites() -> Sprites:
    pygame.init()
    return Sprites(48, asset_dir="does-not-exist")


def test_every_room_has_a_floor_style(house: HouseMap) -> None:
    assert set(house.rooms) <= set(FLOOR_STYLE)
    styles = {FLOOR_STYLE[r][0] for r in house.rooms}
    assert styles == {"wood", "tile", "carpet", "concrete"}


def test_every_spot_kind_has_a_look_and_renders(house: HouseMap, sprites: Sprites) -> None:
    for kind in {s.kind for s in house.spots}:
        assert kind in SPOT_LOOK, kind
        assert hasattr(sprites, f"_draw_{SPOT_LOOK[kind]}"), kind
        img = sprites.furniture(kind, 92, 44, seed=3)
        assert img.get_size() == (92, 44)
        assert img.get_bounding_rect().width > 20, f"{kind} drew nothing"


@pytest.mark.parametrize("kind", PROP_KINDS + ("kitchen_sink",))
def test_every_prop_renders(sprites: Sprites, kind: str) -> None:
    img = sprites.furniture(kind, 48, 48)
    assert img.get_size() == (48, 48)
    assert img.get_bounding_rect().width > 10


def test_doors_stairs_floors_and_walls_render(house: HouseMap, sprites: Sprites) -> None:
    for state in ("open", "closed", "locked"):
        assert sprites.door(96, 48, state).get_size() == (96, 48)
    assert sprites.door(96, 48, "open") is not sprites.door(96, 48, "closed")
    for up in (True, False):
        assert sprites.stairs(144, 96, up).get_size() == (144, 96)
    for room in house.rooms:
        assert sprites.floor_tile(room, 2).get_size() == (48, 48)
    assert sprites.wall_top(1).get_size() == (48, 48)


def test_portal_sprite_animates(sprites: Sprites) -> None:
    a, b = sprites.portal(48, 0), sprites.portal(48, 1)
    assert a.get_size() == (48, 48) and a is not b and a is sprites.portal(48, 8)  # 8 frames, cached
    assert a.get_at((24, 24)).a > 0


def test_sprites_are_cached(sprites: Sprites) -> None:
    assert sprites.furniture("bed", 96, 144, 1) is sprites.furniture("bed", 96, 144, 1)
    assert sprites.floor_tile("kitchen", 1) is sprites.floor_tile("kitchen", 5)  # 4 variants


def test_character_rotation_cache(sprites: Sprites) -> None:
    for look in LOOKS:
        for frame in range(WALK_FRAMES + 1):
            assert sprites.character(look, frame, 0.0).get_width() >= 40
    a = sprites.character("hunter", 2, 0.01)
    assert a is sprites.character("hunter", 2, 0.02)             # same 1/32 turn bucket
    assert a is sprites.character("hunter", 2, 2 * math.pi)       # full circle
    assert a is not sprites.character("hunter", 2, math.pi)
    # the direction triangle points along +x at angle 0 and along +y (down) at pi/2
    right = sprites.character("survivor", 0, 0.0)
    down = sprites.character("survivor", 0, math.pi / 2)
    w, h = right.get_size()
    assert right.get_at((w - 5, h // 2)).a > 0
    w, h = down.get_size()
    assert down.get_at((w // 2, h - 5)).a > 0


def test_png_override(tmp_path) -> None:
    pygame.init()
    art = pygame.Surface((10, 10))
    art.fill((255, 0, 255))
    pygame.image.save(art, str(tmp_path / "bed.png"))
    pygame.image.save(art, str(tmp_path / "floor_wood.png"))
    s = Sprites(48, asset_dir=tmp_path)
    bed = s.furniture("bed", 96, 144)
    assert bed.get_size() == (96, 144) and bed.get_at((48, 72))[:3] == (255, 0, 255)
    assert s.floor_tile("study", 0).get_at((24, 24))[:3] == (255, 0, 255)
    assert s.furniture("sofa", 96, 48).get_at((48, 24))[:3] != (255, 0, 255)  # no sofa.png: drawn
    assert s.png_used == {"bed", "floor_wood"}


def test_broken_png_falls_back_to_drawing(tmp_path) -> None:
    (tmp_path / "car.png").write_bytes(b"not a png")
    s = Sprites(48, asset_dir=tmp_path)
    assert s.furniture("car", 144, 240).get_size() == (144, 240)


def test_grade_makes_it_colder() -> None:
    surf = pygame.Surface((4, 4))
    surf.fill((200, 120, 60))   # warm
    grade(surf)
    r, g, b, _ = surf.get_at((0, 0))
    assert b > 60 and r < 200   # bluer, darker


# --- decor placement: props stay out of the way --------------------------------------------------
def _tiles(thing) -> set[tuple[int, int]]:
    return {(x, y) for x in range(thing.tx, thing.tx + thing.tw) for y in range(thing.ty, thing.ty + thing.th)}


def test_props_are_inside_their_room_on_free_floor(house: HouseMap) -> None:
    for prop in decor.PROPS:
        assert house.rooms[prop.room_id].floor == prop.floor, prop
        for tx, ty in _tiles(prop):
            assert house.room_ids[prop.floor][ty][tx] == prop.room_id, prop
            assert house.tiles[prop.floor][ty][tx] == FLOOR and (prop.floor, tx, ty) not in house.stair_tiles, prop
            assert (prop.floor, tx, ty) not in house.hole_tiles, prop
            if prop.kind != "rug":  # a rug may lie under a (solid) table
                assert not house.is_solid_tile(prop.floor, tx, ty), prop


def test_props_keep_clear_of_spots_doors_and_stairs(house: HouseMap) -> None:
    for prop in decor.PROPS:
        if prop.kind == "rug":
            continue  # flat: may lie under a table
        f, tiles = prop.floor, _tiles(prop)
        for spot in house.spots:
            if spot.floor == f:
                assert not tiles & _tiles(spot), (prop, spot.id)
        for door in house.doors.values():
            if door.floor != f:
                continue
            around = {(x + dx, y + dy) for x, y in door.tiles for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
            assert not tiles & around, (prop, door.id)
        for portal in house.portals.values():  # v6: portals stay walkable and visible
            if portal.floor == f:
                assert (portal.tx, portal.ty) not in tiles, (prop, portal.id)
        for st in house.stairs.values():
            lx, ly = st.landing
            near = {(lx + dx, ly + dy) for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
            assert not tiles & near, (prop, st.id)


def test_every_lamp_room_and_floor(house: HouseMap) -> None:
    assert decor.lamps_on(0) and decor.lamps_on(1)
    assert all(p.kind == "lamp" and p.floor == 1 for p in decor.lamps_on(1))
    assert {p.floor for p in decor.props_on(0)} == {0}


def test_renderer_bakes_both_floors(house: HouseMap) -> None:
    from client.renderer import Renderer
    pygame.init()
    screen = pygame.display.set_mode((320, 200))
    r = Renderer(screen, house)
    assert len(r.backgrounds) == 3
    m = r.margin  # the yard around the house
    assert r.backgrounds[0].get_size() == (house.pixel_size[0] + 2 * m, house.pixel_size[1] + 2 * m)
    assert r.camera_offset((-5000, -5000)) == (-m, -m)          # the camera may look into the yard...
    w, h = house.pixel_size
    assert r.camera_offset((w + 5000, h + 5000)) == (w + m - 320, h + m - 200)  # ...but never past it
    assert r._wall_side(1, "bed", 1, 1, 2, 3) == "N"          # master bed: head against the north wall
    assert r._wall_side(0, "curtain", 1, 4, 1, 2) == "W"      # living room window curtain
    assert r._landing_side(house.stairs["stairs_0_west"]) == "E"
    assert r._landing_side(house.stairs["stairs_0_east"]) == "W"


# --- animation helpers -----------------------------------------------------------------------------
def test_animator_faces_movement_and_cycles_frames() -> None:
    a = Animator()
    assert a.update({1: (0.0, 0.0)}, 0.0)[1] == (0.0, 0)
    frames = set()
    for i in range(1, 12):
        angle, frame = a.update({1: (0.0, i * 4.0)}, i / 60)[1]   # walking down
        frames.add(frame)
    assert angle == pytest.approx(math.pi / 2)
    assert frames <= set(range(1, WALK_FRAMES + 1)) and len(frames) > 1
    assert a.update({1: (0.0, 44.0)}, 2.0)[1][1] == 0           # stood still: standing frame
    a.update({}, 2.1)
    assert 1 not in a.walkers                                    # forgotten when out of view


def test_animator_ignores_teleports() -> None:
    a = Animator()
    a.update({1: (0.0, 0.0)}, 0.0)
    angle, frame = a.update({1: (500.0, 0.0)}, 0.02)[1]
    assert frame == 0 and angle == 0.0


def test_open_doors_near_people_or_creaks(house: HouseMap) -> None:
    door = house.doors["door_bathroom_entrance_hall"]
    cx, cy = door.center
    assert open_doors(house.doors.values(), door.floor, [(cx + 20, cy)], []) == {door.id}
    assert open_doors(house.doors.values(), door.floor, [], [(cx, cy)]) == {door.id}
    assert open_doors(house.doors.values(), door.floor, [(cx + 300, cy)], []) == set()
    assert open_doors(house.doors.values(), 1 - door.floor, [(cx, cy)], []) & {door.id} == set()


def test_room_label_fades() -> None:
    label = RoomLabel()
    label.update("kitchen", 10.0)
    assert label.alpha(10.0) == 0.0 and label.alpha(10.5) == 1.0 and label.alpha(20.0) == 0.0
    label.update(None, 10.6)          # doorway: keep the kitchen
    assert label.room == "kitchen"
    label.update("kitchen", 10.7)     # same room: don't restart
    assert label.since == 10.0


# --- haunted house (client-only decoration and effects) ----------------------------------------
@pytest.mark.parametrize("kind", decor.HAUNT_KINDS + ("bloody_bathtub",))
def test_every_haunted_kind_renders(sprites: Sprites, kind: str) -> None:
    w = 92 if kind in decor.WIDE_KINDS + ("bloody_bathtub",) else 44
    img = sprites.furniture(kind, w, 44, seed=2)
    assert img.get_size() == (w, 44)
    assert img.get_bounding_rect().width > 10, f"{kind} drew nothing"


def test_every_room_is_haunted(house: HouseMap) -> None:
    assert set(decor.ROOM_HAUNTS) == set(house.rooms)
    for room in house.rooms:
        kinds = [p.kind for p in decor.haunts() if p.room_id == room]
        assert len(kinds) >= 5, (room, kinds)
        assert any(k in decor.WALL_KINDS for k in kinds), room
    assert decor.haunts() == tuple(decor._generate_haunts())   # the same layout on every client


def test_haunts_keep_clear_of_spots_doors_stairs_and_portals(house: HouseMap) -> None:
    for prop in decor.haunts():
        f, tiles = prop.floor, _tiles(prop)
        if prop.kind in decor.WALL_KINDS:  # hung on the wall right above its room
            assert all(house.is_wall_tile(f, x, y) and house.room_ids[f][y + 1][x] == prop.room_id
                       for x, y in tiles), prop
            continue
        for x, y in tiles:
            assert house.room_ids[f][y][x] == prop.room_id and house.tiles[f][y][x] == FLOOR, prop
            assert (f, x, y) not in house.stair_tiles and (f, x, y) not in house.hole_tiles, prop
        assert all((p.tx, p.ty) not in tiles for p in house.portals.values() if p.floor == f), prop
        if prop.kind in decor.CORNER_KINDS:
            continue  # cobwebs hang in the air above corners
        assert not any((f, x, y) in house.spot_tiles for x, y in tiles), prop
        for door in house.doors.values():
            if door.floor == f:
                around = {(x + dx, y + dy) for x, y in door.tiles for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
                assert not tiles & around, (prop, door.id)
        if prop.kind in decor.OBJECT_KINDS:  # objects leave the hiding-spot access tiles free
            t = house.tile_size
            for spot in house.spots:
                if spot.floor == f:
                    access = {(int(px // t), int(py // t)) for px, py in house.approach_points(spot)}
                    assert not tiles & access, (prop, spot.id)


def test_candles_and_portraits_on_both_floors() -> None:
    for floor in (0, 1):
        assert decor.candles_on(floor) and decor.portraits_on(floor)


def test_monster_hunter_is_bigger_and_swings(sprites: Sprites) -> None:
    hunter = sprites._character_base("hunter", 0)
    assert hunter.get_size() == (HUNTER_SIZE, HUNTER_SIZE)
    assert sprites._character_base("survivor", 0).get_width() < HUNTER_SIZE  # survivors stay human-sized
    frames = [sprites._character_base("hunter", f) for f in SWING_FRAMES]
    assert len({id(f) for f in frames}) == 3
    c = HUNTER_SIZE // 2
    eye = {tuple(hunter.get_at((c + 9 + dx, c - 3 + dy)))[:3] for dx in (-2, -1, 0, 1, 2) for dy in (-2, -1, 0, 1, 2)}
    assert (255, 40, 30) in eye  # a glowing red eye


def test_swing_frames_play_once() -> None:
    assert swing_frame(None, 5.0) is None
    assert swing_frame(5.0, 5.0) == SWING_FRAMES[0]
    assert swing_frame(5.0, 5.0 + SWING_TIME * 0.5) == SWING_FRAMES[1]
    assert swing_frame(5.0, 5.0 + SWING_TIME * 0.99) == SWING_FRAMES[2]
    assert swing_frame(5.0, 5.0 + SWING_TIME) is None


def test_hunter_walks_with_heavy_steps() -> None:
    light, heavy = Animator(), Animator()
    for i in range(6):  # both walk 25 px
        f_light = light.update({1: (i * 5.0, 0.0)}, i * 0.05)[1][1]
        f_heavy = heavy.update({1: (i * 5.0, 0.0)}, i * 0.05, heavy={1})[1][1]
    assert (f_light, f_heavy) == (3, 2)  # 2 light steps taken, but only 1 heavy stride


def test_haunting_blood_and_swing() -> None:
    import random
    h = Haunting(random.Random(1))
    h.catch(10.0, hunter_id=3, where=(1, 100.0, 200.0), involved=True)
    assert h.swings[3] == 10.0 and h.blood_on(1) == [(100.0, 200.0, 0)] and h.blood_on(0) == []
    assert h.splatter(10.0) == 1.0 and h.splatter(20.0) == 0.0
    h.new_round()
    assert h.blood == [] and h.swings == {}


def test_outside_and_effect_sprites(sprites: Sprites) -> None:
    assert sprites.grass_tile(1).get_size() == (48, 48)
    assert sprites.dead_tree(200).get_bounding_rect().width > 100
    assert all(sprites.gravestone(v).get_size() == (40, 60) for v in range(4))
    assert sprites.blood_splat(84, 1).get_bounding_rect().width > 40
    assert sprites.screen_blood(320, 180).get_size() == (320, 180)
