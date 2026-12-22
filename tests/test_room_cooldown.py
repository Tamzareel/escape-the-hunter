"""v11 Hunter room cooldown: a room the Hunter leaves is shut to him (only him) for 10 s."""
from __future__ import annotations

import dataclasses

import pytest

from common import config
from server.game_state import HUNTER_WINS, GameState, Player
from tests.test_horror_rules import walk
from tests.test_rules import RELEASED, make_round, put, tile

T = config.TILE_SIZE
KITCHEN_INSIDE = tile(35.5, 8)      # just north of door_entrance_hall_kitchen (tiles 35-36, row 10)
KITCHEN_OUTSIDE = tile(35.5, 12.5)  # the entrance hall right below that door
DINING_OUTSIDE = tile(21.5, 12.5)   # the entrance hall below door_dining_room_entrance_hall (21-22, row 10)


def room(game: GameState, p: Player) -> str | None:
    return game.house.room_at(p.floor, p.x, p.y)


def cooldown_events(game: GameState) -> list:
    return [m for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data["kind"] == "room_cooldowns"]


def leave_kitchen(game: GameState, hunter: Player, now: float = RELEASED) -> float:
    """The Hunter stands in the kitchen, then walks south out into the entrance hall."""
    put(hunter, KITCHEN_INSIDE)
    game.step(0.05, now)
    assert room(game, hunter) == "kitchen"
    now = walk(game, hunter, 0, 1, now + 0.05, 1.0)
    assert room(game, hunter) == "entrance_hall"
    return now


def test_leaving_a_room_shuts_it_for_10_s_and_tells_only_the_hunter() -> None:
    game, hunter, _ = make_round()
    game.drain_outbox()
    t_left = leave_kitchen(game, hunter)
    assert set(game.room_cooldowns) == {"kitchen"}
    ends = game.room_cooldowns["kitchen"]
    assert t_left - 1.0 < ends - config.HUNTER_ROOM_COOLDOWN < t_left
    sent = cooldown_events(game)
    assert len(sent) == 1 and sent[0].to == [hunter.id]       # Survivors and Spectators never get it
    data = sent[0].data
    assert [r["room"] for r in data["rooms"]] == ["kitchen"]
    assert data["rooms"][0]["ends_at"] == pytest.approx(ends, abs=1e-3)
    assert data["rooms"][0]["floor"] == 0
    assert "door_entrance_hall_kitchen" in data["rooms"][0]["doors"]
    assert "door_dining_room_kitchen" in data["rooms"][0]["doors"]      # its side door too
    assert data["server_time"] <= data["rooms"][0]["ends_at"]


def test_the_hunter_stops_at_the_doorway_until_the_10_s_are_over() -> None:
    game, hunter, _ = make_round()
    now = leave_kitchen(game, hunter)
    ends = game.room_cooldowns["kitchen"]
    now = walk(game, hunter, 0, -1, now, ends - now - 0.1)     # push north for the rest of the 10 s
    assert room(game, hunter) == "entrance_hall"
    assert hunter.y - config.PLAYER_RADIUS >= 11 * T - 1.0   # stopped at the doorway, like at a wall
    assert hunter.y - config.PLAYER_RADIUS <= 11 * T + 2.0   # ...right up against it, not further back
    assert "kitchen" in game.room_cooldowns
    now = walk(game, hunter, 0, -1, ends + 0.05, 1.0)          # now it is open again
    assert room(game, hunter) == "kitchen"
    assert "kitchen" not in game.room_cooldowns


def test_stepping_out_by_a_hair_and_back_does_not_get_him_in() -> None:
    game, hunter, _ = make_round()
    put(hunter, KITCHEN_INSIDE)
    now = RELEASED
    game.step(0.05, now)
    game.set_input(hunter.id, {"dx": 0, "dy": 1})
    while room(game, hunter) != "entrance_hall":                # the first tick his centre is outside
        now += 0.05
        game.step(0.05, now)
    assert "kitchen" in game.room_cooldowns
    assert game.house.tiles_touching(hunter.x, hunter.y, config.PLAYER_RADIUS,
                                     game.house.door_tiles_of_rooms(["kitchen"], 0))  # still overlaps the door
    walk(game, hunter, 0, -1, now + 0.05, 3.0)
    assert room(game, hunter) == "entrance_hall"
    assert hunter.y >= 11 * T                                   # his centre never got onto the door tile


def test_other_rooms_stay_open_and_each_room_has_its_own_timer() -> None:
    game, hunter, _ = make_round()
    now = leave_kitchen(game, hunter)
    kitchen_ends = game.room_cooldowns["kitchen"]
    put(hunter, DINING_OUTSIDE)
    now = walk(game, hunter, 0, -1, now, 1.5)                   # into the dining room meanwhile
    assert room(game, hunter) == "dining_room"
    now = walk(game, hunter, 0, 1, now, 1.5)                    # and out again: its own 10 s
    assert room(game, hunter) == "entrance_hall"
    dining_ends = game.room_cooldowns["dining_room"]
    assert dining_ends > kitchen_ends + 1
    game.step(0.05, kitchen_ends + 0.01)
    assert set(game.room_cooldowns) == {"dining_room"}          # the kitchen opened, the dining room not yet
    game.step(0.05, dining_ends + 0.01)
    assert game.room_cooldowns == {}


def test_hallways_never_get_a_cooldown() -> None:
    game, hunter, _ = make_round()
    put(hunter, DINING_OUTSIDE)
    game.step(0.05, RELEASED)
    walk(game, hunter, 0, -1, RELEASED + 0.05, 1.5)            # entrance hall -> dining room
    assert room(game, hunter) == "dining_room"
    assert game.room_cooldowns == {}


def test_survivors_are_never_blocked() -> None:
    game, hunter, (s, *_) = make_round()
    now = leave_kitchen(game, hunter)
    put(hunter, tile(5, 13))                                    # out of the way
    put(s, KITCHEN_OUTSIDE)
    s.floor = 0
    walk(game, s, 0, -1, now, 1.5)
    assert room(game, s) == "kitchen" and "kitchen" in game.room_cooldowns


def test_a_side_door_into_a_shut_room_blocks_the_hunter_too() -> None:
    game, hunter, _ = make_round()
    put(hunter, tile(29.5, 4.5))                                # kitchen, next to the dining-room door
    game.step(0.05, RELEASED)
    now = walk(game, hunter, -1, 0, RELEASED + 0.05, 1.0)       # west into the dining room
    assert room(game, hunter) == "dining_room" and "kitchen" in game.room_cooldowns
    walk(game, hunter, 1, 0, now, 3.0)                          # push back east
    assert room(game, hunter) == "dining_room"
    assert hunter.x < 28 * T


def test_no_cooldown_in_the_lobby() -> None:
    game = GameState()
    p = game.add_player("Alone", now=0)
    put(p, KITCHEN_INSIDE)
    game.step(0.05, 0.1)
    walk(game, p, 0, 1, 0.15, 1.0)
    assert room(game, p) == "entrance_hall" and game.room_cooldowns == {}


def test_the_10_s_come_from_one_config_value(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(config, "HUNTER_ROOM_COOLDOWN", 3)
    game, hunter, _ = make_round()
    now = leave_kitchen(game, hunter)
    assert now - 1.0 < game.room_cooldowns["kitchen"] - 3 < now


# --- no way around it ---------------------------------------------------------------------------
def test_the_hunter_cannot_use_a_portal() -> None:
    game, hunter, _ = make_round()
    portal = game.house.portals["portal_entrance_hall_east"]
    put(hunter, portal.center)
    ok, reason = game.handle_action(hunter.id, {"kind": "portal", "target": portal.id}, RELEASED)
    assert (ok, reason) == (False, "not allowed for your role")


def test_stairs_cannot_put_the_hunter_into_a_shut_room() -> None:
    game, hunter, _ = make_round()
    stairs = game.house.stairs["stairs_0_west"]
    kids = (36, 8)                                              # a tile inside a room on the first floor
    game.house.stairs[stairs.id] = dataclasses.replace(stairs, landing=kids)  # a made-up landing in a room
    target_room = game.house.room_at(1, (kids[0] + 0.5) * T, (kids[1] + 0.5) * T)
    assert target_room is not None
    game.room_cooldowns[target_room] = RELEASED + 5
    put(hunter, game.house.stairs[stairs.id].center)
    hunter.x += T                                                # stand next to the stairs
    ok, reason = game.handle_action(hunter.id, {"kind": "stairs", "target": stairs.id}, RELEASED)
    assert (ok, reason) == (False, "room locked")
    assert not game.hunter_may_be_at(1, (kids[0] + 0.5) * T, (kids[1] + 0.5) * T)
    del game.room_cooldowns[target_room]
    ok, _ = game.handle_action(hunter.id, {"kind": "stairs", "target": stairs.id}, RELEASED)
    assert ok


def test_survivor_portals_still_land_in_shut_rooms() -> None:
    """The lock only limits the Hunter: Survivor teleport destinations are not changed."""
    game, hunter, (s, *_) = make_round()
    for room_id in game.house.rooms:
        game.room_cooldowns[room_id] = RELEASED + 9
    portal = game.house.portals["portal_entrance_hall_east"]
    put(s, portal.center)
    s.floor = 0
    put(hunter, tile(5, 13))
    assert game.handle_action(s.id, {"kind": "portal", "target": portal.id}, RELEASED)[0]


# --- clearing -----------------------------------------------------------------------------------
def test_round_end_and_a_new_round_clear_everything() -> None:
    game, hunter, _ = make_round()
    now = leave_kitchen(game, hunter)
    game.drain_outbox()
    game._end_round(HUNTER_WINS, "test", now)
    assert game.room_cooldowns == {}
    sent = cooldown_events(game)
    assert len(sent) == 1 and sent[0].to == [hunter.id] and sent[0].data["rooms"] == []


def test_a_new_round_starts_with_every_room_open() -> None:
    game, hunter, _ = make_round()
    game.room_cooldowns["kitchen"] = RELEASED + 100
    game._start_round(RELEASED)
    assert game.room_cooldowns == {}
    new_hunter = game.hunter
    sent = cooldown_events(game)
    assert sent and sent[-1].to == [new_hunter.id] and sent[-1].data["rooms"] == []


def test_a_replaced_hunter_starts_with_every_room_open() -> None:
    game, hunter, _ = make_round(n=5)
    leave_kitchen(game, hunter)
    assert game.disconnect_player(hunter.id, RELEASED + 2)
    game.drain_outbox()
    game.step(0.05, RELEASED + 2 + config.RESUME_WINDOW + 0.1)
    new = game.hunter
    assert new is not None and new.id != hunter.id
    assert game.room_cooldowns == {}
    sent = cooldown_events(game)
    assert sent and sent[-1].to == [new.id] and sent[-1].data["rooms"] == []


def test_resume_sends_the_list_again() -> None:
    game, hunter, _ = make_round()
    now = leave_kitchen(game, hunter)
    assert game.disconnect_player(hunter.id, now)
    game.drain_outbox()
    game.resume_player(hunter.id, now + 1)
    sent = cooldown_events(game)
    assert len(sent) == 1 and sent[0].to == [hunter.id]
    assert [r["room"] for r in sent[0].data["rooms"]] == ["kitchen"]


# --- client (looks and sound only) --------------------------------------------------------------
def test_client_barriers_count_down_on_the_local_clock() -> None:
    from client.barriers import RoomBarriers, countdown_text
    game, hunter, _ = make_round()
    game.drain_outbox()
    leave_kitchen(game, hunter)
    event = cooldown_events(game)[-1].data
    b = RoomBarriers()
    b.update(event, now=5000.0)                     # our clock is nothing like the server's
    left = event["rooms"][0]["ends_at"] - event["server_time"]
    doors = dict((d.id, t) for d, t in b.doors_on(game.house, 0, 5000.0))
    assert set(doors) == {"door_entrance_hall_kitchen", "door_dining_room_kitchen"}
    assert doors["door_entrance_hall_kitchen"] == pytest.approx(left)
    assert b.doors_on(game.house, 1, 5000.0) == []                       # other floor: nothing
    assert b.doors_on(game.house, 0, 5000.0 + left + 0.01) == []          # over
    assert [countdown_text(x) for x in (10.0, 9.2, 8.0, 0.3)] == ["10", "10", "8", "1"]
    b.update({"server_time": 1.0, "rooms": []}, 5001.0)
    assert b.active(5001.0) == []


def test_client_thud_only_when_pushing_into_a_shut_door() -> None:
    from client.barriers import BUMP_GAP, RoomBarriers
    game, _, _ = make_round()
    b = RoomBarriers()
    b.update({"server_time": 0.0, "rooms": [{"room": "kitchen", "floor": 0, "ends_at": 10.0,
                                             "doors": ["door_entrance_hall_kitchen"]}]}, now=0.0)
    at_door = (36 * T, 11 * T + config.PLAYER_RADIUS)            # right under the doorway
    assert not b.bumped(game.house, 0, at_door, (0, -1), 1.0)     # first sample: nothing to compare yet
    assert b.bumped(game.house, 0, at_door, (0, -1), 1.05)        # pushing north, not moving: thud
    assert not b.bumped(game.house, 0, at_door, (0, -1), 1.1)     # not again right away
    assert b.bumped(game.house, 0, at_door, (0, -1), 1.1 + BUMP_GAP)
    assert not b.bumped(game.house, 0, at_door, (0, 1), 3.0)      # walking away
    assert not b.bumped(game.house, 0, at_door, (0, 0), 4.0)      # standing still
    far = (5 * T, 13 * T)
    b.bumped(game.house, 0, far, (0, -1), 5.0)
    assert not b.bumped(game.house, 0, far, (0, -1), 6.0)         # stuck somewhere else: no thud
    b.clear()
    assert b.doors_on(game.house, 0, 1.0) == []


def test_renderer_draws_the_barrier_and_the_thud_exists() -> None:
    import wave
    from pathlib import Path

    import pygame

    from client.renderer import Renderer
    pygame.init()
    screen = pygame.display.set_mode((400, 300))
    game, _, _ = make_round()
    r = Renderer(screen, game.house)
    door = game.house.doors["door_entrance_hall_kitchen"]
    cam = (int(door.center[0]) - 200, int(door.center[1]) - 150)
    screen.fill((0, 0, 0))
    r.draw_room_barriers([(door, 7.4)], cam, 0.0)
    px = screen.get_at((200, 150))
    assert px.r > 60 and px.r > px.g                              # red glow on the doorway
    before = pygame.Surface.copy(screen)
    r.draw_barrier_countdowns([(door, 7.4)], cam)                 # "8" over the door
    above = pygame.Rect(170, 90, 60, 50)
    assert any(screen.get_at((x, y)) != before.get_at((x, y))
               for x in range(above.left, above.right, 2) for y in range(above.top, above.bottom, 2))
    with wave.open(str(Path("client/assets/sounds/barrier_thud.wav"))) as w:
        assert 0 < w.getnframes() / w.getframerate() < 0.3        # short and dull


def test_help_explains_the_room_cooldown() -> None:
    from client.menus import HELP_SECTIONS
    text = dict(HELP_SECTIONS)["Room cooldown"]
    assert "10 s" in text and "Survivors" in text
