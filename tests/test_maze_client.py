"""v12 The Maze on the client: the lobby's Map row, the potion HUD slot, maze sounds, maze lighting
and the maze renderer. Client only: the rules are tested in tests/test_maze.py."""
from __future__ import annotations

import math
import os
import random

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame
import pytest

from common import config
from common.house_map import HouseMap
from common.maze_map import PATHS, MazeMap
from client.hud import survivor_slots
from client.lighting import Lighting, LightPlan, VideoSettings, View, draw_scene
from client.lobby_menu import LobbyMenu
from client.lobby_view import LobbyView
from client.sound_director import MAZE_SOUNDS, SoundDirector
from tests.test_client_audio import FakeAudio, state

T = config.TILE_SIZE
SEED = 7


def lobby(map_name: str = "house", host: int = 1, seed: int = 42) -> dict:
    return {"players": [{"id": 1, "name": "Ann", "ready": False}, {"id": 2, "name": "Bob", "ready": True}],
            "host_id": host, "settings": {"hunter_count": 1, "hunter_mode": "random", "hunters": [], "duration_s": 300, "floors": 2, "map": map_name,
                                          "map_seed": seed}}


def key(k: int) -> pygame.event.Event:
    return pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode="")


@pytest.fixture(scope="module")
def maze() -> MazeMap:
    return MazeMap(SEED)


@pytest.fixture(scope="module")
def screen() -> pygame.Surface:
    pygame.init()
    return pygame.display.set_mode((640, 480))


# --- lobby: the Map row ---------------------------------------------------------------------------
def test_map_helpers_read_the_lobby_and_cycle() -> None:
    assert LobbyMenu.map_name(lobby("maze")) == "maze" and LobbyMenu.map_name(None) == config.DEFAULT_MAP
    assert LobbyMenu.map_name({"settings": {"map": "castle"}}) == config.DEFAULT_MAP   # unknown: the default
    assert LobbyMenu.map_seed(lobby(seed=99)) == 99 and LobbyMenu.map_seed({"settings": {"map_seed": True}}) == 0
    assert LobbyMenu.cycle_map(lobby("house")) == "maze" and LobbyMenu.cycle_map(lobby("maze")) == "house"
    assert LobbyMenu.map_label("maze") == "The Maze" and LobbyMenu.map_label("house") == "Haunted House"


def test_p_cycles_the_map_and_b_is_ignored_on_the_maze() -> None:
    view = LobbyView()
    assert view.handle(key(pygame.K_p), lobby("house"), 1) == ("settings", {"duration_s": 300, "map_name": "maze"})
    assert view.handle(key(pygame.K_p), lobby("maze"), 2) == ("settings", {"duration_s": 300, "map_name": "house"})  # guest: NACK
    assert view.handle(key(pygame.K_b), lobby("house"), 1) == ("settings", {"duration_s": 300, "floors": 3})
    assert view.handle(key(pygame.K_b), lobby("maze"), 1) is None      # no Building row on The Maze


def test_map_pictures_show_and_a_click_picks_one(screen: pygame.Surface) -> None:
    view = LobbyView()
    view.draw(screen, lobby("house", seed=SEED), 1, 0.0)
    assert set(view.previews) == set(config.MAPS) and "floors" in view.arrows
    click = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=view.previews["maze"].center)
    assert view.handle(click, lobby("house"), 1) == ("settings", {"duration_s": 300, "map_name": "maze"})
    assert view.handle(click, lobby("house"), 2) == ("swallow",)       # a guest's click does nothing
    view.draw(screen, lobby("maze", seed=SEED), 1, 0.0)
    assert "floors" not in view.arrows and set(view.arrows) == {"time", "hunters", "mode"}


# --- HUD --------------------------------------------------------------------------------------------
def test_potion_slot_replaces_the_portal_on_the_maze() -> None:
    me = {"traps_left": 2, "locks_left": 1, "portal_ready_in": 0.0}
    assert survivor_slots(me, True, False)[0].icon == "portal"
    slot = survivor_slots({**me, "potions": {"held": 1, "collected": 2, "max": 2}}, True, False)[0]
    assert (slot.icon, slot.key, slot.count, slot.usable) == ("potion", "Q", 1, True)
    empty = survivor_slots({**me, "potions": {"held": 0, "collected": 0, "max": 2}}, True, False)[0]
    assert empty.count == 0 and not empty.usable


# --- sounds ---------------------------------------------------------------------------------------
def test_maze_has_no_ambience_loop_but_outdoor_sounds(maze: MazeMap) -> None:
    fake = FakeAudio()
    fake.loop(1, "ambient", 0.3)                         # coming from a house round: the loop must stop
    director = SoundDirector(fake, maze, random.Random(1))
    st = state(room="maze_bone_pit")
    for k in range(40):                                  # 20 minutes of frames: plenty of ambience
        director.frame(st, 1.0 + k * 30.0, {})
    assert 1 not in fake.loops                           # no wind hiss (or room tone) on The Maze
    ambience = [p[1] for p in fake.played if p[0] == "at"]
    assert ambience and set(ambience) <= set(MAZE_SOUNDS) and "howl" in ambience
    house = FakeAudio()
    SoundDirector(house, HouseMap(), random.Random(1)).frame(st, 1.0, {})
    assert house.loops[1][0] == "ambient"


def test_warp_and_potion_events_have_sounds(maze: MazeMap) -> None:
    fake = FakeAudio()
    director = SoundDirector(fake, maze, random.Random(1))
    for kind in ("warped", "potion_picked", "potion_teleport"):
        director.event({"kind": kind}, 1, None, (0.0, 0.0), 0, 10.0)
    director.frame(None, 10.5, {})                       # the queued whoosh after the drink
    assert fake.names() == ["warp_whoosh", "potion_pickup", "potion_drink", "warp_whoosh"]


# --- lighting ---------------------------------------------------------------------------------------
def test_no_lamps_windows_or_fireplaces_on_the_maze(maze: MazeMap) -> None:
    assert LightPlan.build(maze) == LightPlan()
    assert LightPlan.build(HouseMap()).lights                # the house keeps its lights


def test_maze_is_near_black_you_see_by_your_torch(screen: pygame.Surface, maze: MazeMap) -> None:
    """v15: The Maze is near-black; you see by your torch and the small round light around you (the same
    as on the house). Other players carry no light; potions glow only faintly."""
    from client.lighting import HOUSE_LIGHT_FLOOR, HOUSE_LIGHT_RADIUS, MAZE_GLOW_FLOOR, MAZE_GLOW_RADIUS
    light = Lighting(screen, maze, VideoSettings(), random.Random(0))
    me = maze.spawn_points()[0]
    cam = (int(me[0] - 320), int(me[1] - 240))
    other = (me[0] + 200, me[1])

    def lit(view: View, point: tuple[int, int]) -> int:
        screen.fill((200, 200, 200))
        draw_scene(light, view)
        return screen.get_at(point)[0]

    base = dict(floor=0, cam=cam, now=1.0, look="survivor", me=me, aim=0.0, flashlight_on=False)
    dark_house = lit(View(**base), (600, 400))
    dark_maze = lit(View(**base, outdoor=True), (600, 400))
    assert dark_maze < dark_house and dark_maze < 10                # near-black (~99%)
    assert lit(View(**base, outdoor=True, others=[other]), (520, 240)) == dark_maze   # no light around others
    assert (MAZE_GLOW_RADIUS, MAZE_GLOW_FLOOR) == (HOUSE_LIGHT_RADIUS, HOUSE_LIGHT_FLOOR)  # the house's light
    centre_maze = lit(View(**base, outdoor=True), (320, 240))
    centre_house = lit(View(**base), (320, 240))
    assert centre_maze > 150 and abs(centre_maze - centre_house) < 25                  # as bright as the house
    open_dir = next(a for a in range(0, 360, 15)                                       # a way with no wall close
                    if maze.cast_ray(0, me[0], me[1], math.radians(a), 100) >= 100)
    near = (round(320 + 70 * math.cos(math.radians(open_dir))), round(240 + 70 * math.sin(math.radians(open_dir))))
    assert lit(View(**base, outdoor=True), near) > dark_maze + 20                      # 70 px away: still lit
    far = (round(320 + (MAZE_GLOW_RADIUS + 8) * math.cos(math.radians(open_dir))),
           round(240 + (MAZE_GLOW_RADIUS + 8) * math.sin(math.radians(open_dir))))
    assert lit(View(**base, outdoor=True), far) == dark_maze                           # past the circle: dark
    hunter = dict(base, look="hunter", hunters=[(me[0], me[1], 0.0, False, True)])
    assert lit(View(**hunter, outdoor=True, hunter_torch=False), (320, 240)) > 150     # the Hunter has it too
    potion = (me[0] - 200, me[1])
    assert dark_maze + 8 < lit(View(**base, outdoor=True, potions=[potion]), (120, 240)) < 120
    torch = dict(base, flashlight_on=True)
    light.flashlight.level = lambda now, danger=0.0: 1.0             # no flicker in the test
    ahead, behind = lit(View(**torch, outdoor=True), (390, 240)), lit(View(**torch, outdoor=True), (250, 240))
    assert ahead > behind + 60                                       # the torch is the light


def test_maze_own_light_never_shows_what_is_behind_a_wall(screen: pygame.Surface, maze: MazeMap) -> None:
    """The round light is cut by walls: a path on the other side of a thin wall, inside the circle's
    radius, stays as dark as the rest of The Maze."""
    from client.lighting import MAZE_GLOW_RADIUS
    light = Lighting(screen, maze, VideoSettings(), random.Random(0))
    case = None
    for ty in range(1, 39):                          # a free tile with a wall 1 tile away and open ground beyond
        for tx in range(1, 57):
            if maze.is_solid_tile(0, tx, ty) or not maze.is_solid_tile(0, tx + 1, ty) \
                    or maze.is_solid_tile(0, tx + 2, ty):
                continue
            case = ((tx + 0.5) * T, (ty + 0.5) * T)
            break
        if case:
            break
    assert case, "no thin wall in this maze"
    cam = (int(case[0] - 320), int(case[1] - 240))
    view = View(floor=0, cam=cam, now=1.0, look="survivor", me=case, flashlight_on=False, outdoor=True)
    screen.fill((200, 200, 200))
    draw_scene(light, view)
    behind = screen.get_at((320 + int(1.5 * T) + 8, 240))[0]       # 80 px east: the far side of the wall
    corner = screen.get_at((320 + 2 * T, 240 + 2 * T))[0]           # well outside the light
    assert 1.5 * T + 8 < MAZE_GLOW_RADIUS                           # inside the circle's radius...
    assert behind == corner                                        # ...but as dark as anywhere far away
    assert screen.get_at((320 - 20, 240))[0] > corner + 40         # while your own side is lit


# --- renderer -------------------------------------------------------------------------------------
def test_maze_renderer_bakes_the_whole_maze(screen: pygame.Surface, maze: MazeMap) -> None:
    from client.maze_art import MAZE_YARD_TILES, MazeRenderer, map_preview
    r = MazeRenderer(screen, maze)
    w, h = maze.pixel_size
    assert r.backgrounds[0].get_size() == (w + 2 * MAZE_YARD_TILES * T, h + 2 * MAZE_YARD_TILES * T)
    assert r.light_plan == LightPlan() and len(r.backgrounds) == 1
    r.draw_house(r.camera_offset(maze.spawn_points()[0]), [], 0)
    r.draw_potions([{"id": 1, "x": maze.spawn_points()[0][0], "y": maze.spawn_points()[0][1]}], (0, 0), 1.0)
    r.draw_portrait_eyes((0, 0), 0, (0.0, 0.0), 1.0)                   # no portraits: draws nothing
    assert map_preview("maze", SEED, (100, 60)).get_size() == (100, 60)
    assert PATHS in maze.rooms                                          # the room label can name the paths


def test_shared_keeps_one_drawing_per_map(screen: pygame.Surface) -> None:
    from client.main import Shared
    assert Shared.key("house", 3, 99) == ("house", 3, 0) and Shared.key("maze", 3, 99) == ("maze", 1, 99)
    shared = Shared(screen)
    house = shared.house
    m1 = shared.building("maze", 2, 11)[0]
    assert isinstance(m1, MazeMap) and m1.seed == 11 and shared.building("maze", 1, 11)[0] is m1
    shared.building("maze", 2, 12)
    shared.building("maze", 2, 13)                                      # older mazes are dropped
    assert sum(1 for k in shared._buildings if k[0] == "maze") <= Shared.MAZES_KEPT
    assert shared.building("house", 2, 0)[0] is house                   # the house stays baked


def test_boundary_wall_is_outlined_only_near_the_player(screen: pygame.Surface, maze: MazeMap) -> None:
    """Only the outer boundary wall tiles within MAZE_EDGE_NEAR of the viewer show faintly; the ground
    beside them, far walls, inner walls, rooms and the Haunted House stay as dark as before."""
    from client.lighting import FOOT_RADIUS, MAZE_EDGE_NEAR
    T = config.TILE_SIZE
    cam = (20 * T, -4 * T)                          # world (x, y) -> screen (x - 960, y + 192)
    free = [x for x in range(24, 30) if not maze.is_solid_tile(0, x, 2)]
    assert free
    me = ((free[0] + 0.5) * T, 2.5 * T)             # two tiles below the top boundary wall
    sx, sy = int(me[0] - cam[0]), int(me[1] - cam[1])
    far = (-5000.0, -5000.0)

    def px(m, look: str, point: tuple[int, int], where=me, outdoor: bool = True, hunters=()) -> int:
        light = Lighting(screen, m, VideoSettings(), random.Random(0))
        light.plan = LightPlan()
        screen.fill((200, 200, 200))
        draw_scene(light, View(floor=0, cam=cam, now=1.0, look=look, me=where, aim=math.pi / 2,
                               flashlight_on=False, outdoor=outdoor, hunters=list(hunters)))
        return screen.get_at(point)[0]

    wall = (sx, T // 2 + 4 * T)                     # the boundary wall right above the player
    for look in ("survivor", "hunter"):
        base = px(maze, look, wall, where=far)      # (the Hunter's darkness is red: its own baseline)
        lit = px(maze, look, wall)
        assert base + 15 < lit < 80, look           # a faint outline near you...
        far_wall = (sx + MAZE_EDGE_NEAR + 2 * T, wall[1])
        assert px(maze, look, far_wall) == base, look   # ...but not along the whole edge
    dark = px(maze, "survivor", wall, where=far)
    beside = [(sx + dx, T + T // 2 + 4 * T) for dx in (-3 * T, 3 * T, -2 * T, 2 * T)
              if not maze.is_solid_tile(0, int((sx + dx + cam[0]) // T), 1)]
    assert beside
    assert px(maze, "survivor", beside[0]) == dark  # the ground beside the wall stays dark
    assert px(maze, "hidden", wall) < 20            # hiding: only the peek slit, as before
    inner_walls = [(tx, ty) for ty in range(4, 6) for tx in range(21, 33) if maze.is_solid_tile(0, tx, ty)]
    for tx, ty in inner_walls[:3]:                  # inner walls are never outlined
        point = (int((tx + 0.5) * T - cam[0]), int((ty + 0.5) * T - cam[1]))
        assert px(maze, "survivor", point) == px(maze, "survivor", point, where=far)
    behind = (sx, sy - FOOT_RADIUS - 12)            # the maze Hunter's own circle is the house's round light
    mine = [(me[0], me[1], math.pi / 2, False, True)]
    assert px(maze, "hunter", behind, hunters=mine) > px(maze, "hunter", behind, where=far) + 20
    house = HouseMap()                              # the house is unchanged: no outline there
    assert px(house, "survivor", wall, outdoor=False) == px(house, "survivor", wall, where=far, outdoor=False)


def test_brightness_cannot_light_up_the_maze(screen: pygame.Surface, maze: MazeMap) -> None:
    """v15: 150% Brightness (the max) still leaves The Maze ~96% dark; 50% makes it darker. The house
    keeps the full Brightness range."""
    me = maze.spawn_points()[0]
    cam = (int(me[0] - 320), int(me[1] - 240))

    def lit(m, brightness: float, outdoor: bool) -> int:
        light = Lighting(screen, m, VideoSettings(brightness=brightness), random.Random(0))
        light.plan = LightPlan()
        screen.fill((200, 200, 200))
        draw_scene(light, View(floor=0, cam=cam, now=1.0, look="survivor", me=(-5000.0, -5000.0),
                               flashlight_on=False, outdoor=outdoor))
        return screen.get_at((600, 400))[0]

    normal, bright, dim = lit(maze, 1.0, True), lit(maze, 1.5, True), lit(maze, 0.5, True)
    assert dim <= normal <= bright < 15                              # still near-black at 150%
    house = HouseMap()
    assert lit(house, 1.5, False) > lit(house, 1.0, False) + 20      # the house: unchanged
