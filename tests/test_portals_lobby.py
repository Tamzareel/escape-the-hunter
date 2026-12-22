"""v6 rules: side doors, portals (teleport, cooldown, reservation) and host-controlled lobby settings."""
from __future__ import annotations

import math
import random
from types import SimpleNamespace

import pytest

from common import config
from server.admin import AdminConsole
from server.game_state import COUNTDOWN, HUNTER, LOBBY, ROUND, SURVIVOR, GameState, Player
from tests.test_horror_rules import walk
from tests.test_rules import RELEASED, START, kinds, make_round, put, tile

T = config.TILE_SIZE
EAST = "portal_entrance_hall_east"
WEST = "portal_entrance_hall_west"


def at_portal(game: GameState, p: Player, portal_id: str = EAST) -> None:
    portal = game.house.portals[portal_id]
    p.floor = portal.floor
    put(p, portal.center)


def use(game: GameState, p: Player, now: float, portal_id: str = EAST) -> tuple[bool, str]:
    return game.handle_action(p.id, {"kind": "portal", "target": portal_id}, now)


def arrive(game: GameState, now: float) -> float:
    """Let a teleport started at ``now`` finish; returns the clock afterwards."""
    game.step(0.05, now + config.PORTAL_TIME)
    return now + config.PORTAL_TIME


def no_seed(settings: dict) -> dict:
    """LOBBY.settings without the random v12 map_seed (always present, random per room)."""
    assert isinstance(settings.get("map_seed"), int)
    return {k: v for k, v in settings.items() if k != "map_seed"}


def events(game: GameState, kind: str) -> list:
    return [m for m in game.drain_outbox() if m.msg_type == "EVENT" and m.data["kind"] == kind]


# --- side doors ---------------------------------------------------------------------------------
def test_side_door_lets_you_walk_into_the_neighbouring_room_and_creaks() -> None:
    game, hunter, (s, *_) = make_round()
    put(s, tile(16, 21.5))                                  # garage, next to the garage/bathroom door
    now = walk(game, s, 1, 0, RELEASED, 0.6)
    assert any(n.kind == "door" for n in game.noises)     # the side door creaked
    now = walk(game, s, 1, 0, now, 0.9)
    assert game.house.room_at(s.floor, s.x, s.y) == "bathroom"
    now = walk(game, s, 1, 0, now, 3.0)                    # and on through the bathroom/storage door
    assert game.house.room_at(s.floor, s.x, s.y) == "storage_room"


def test_side_door_starts_a_new_visit_without_the_hallway() -> None:
    game, hunter, _ = make_round()
    put(hunter, tile(16, 21.5))
    game.step(0.05, RELEASED)
    assert game.visit.room_id == "garage"
    garage_spot = next(sp for sp in game.house.spots if sp.room_id == "garage" and sp.kind == "boxes")
    put(hunter, game.house.approach_points(garage_spot)[0])
    assert game.handle_action(hunter.id, {"kind": "inspect", "target": garage_spot.id}, RELEASED)[0]
    game.step(0.05, RELEASED + config.INSPECT_TIME)
    assert game.visit.inspections_left == 1
    put(hunter, tile(16, 21.5))
    now = walk(game, hunter, 1, 0, RELEASED + 2, 1.5)
    assert game.visit.room_id == "bathroom" and game.visit.inspections_left == 2
    now += config.HUNTER_ROOM_COOLDOWN                     # v11: the garage is shut to him for 10 s
    walk(game, hunter, -1, 0, now, 1.5)                    # back through the same side door
    assert game.visit.room_id == "garage" and game.visit.inspections_left == 2


def test_side_doors_can_be_locked() -> None:
    game, hunter, (s, *_) = make_round()
    put(s, tile(27, 4.5))
    s.floor = 1                                            # upstairs bathroom, next to the kids' room door
    ok, reason = game.handle_action(s.id, {"kind": "lock", "target": "door_kids_bedroom_upstairs_bathroom"},
                                    RELEASED)
    assert ok, reason
    assert game.house.is_solid_tile(1, 28, 4) and game.house.is_wall_tile(1, 28, 5)


# --- portals --------------------------------------------------------------------------------------
def test_portal_teleports_a_survivor_hidden_into_a_far_free_spot() -> None:
    game, hunter, (s, *_) = make_round()
    at_portal(game, s)
    ok, detail = use(game, s, RELEASED)
    assert ok and "teleporting" in detail and "spot" not in detail   # the ACK doesn't say where
    assert s.teleport is not None and not s.hidden
    noise = next(n for n in game.noises if n.kind == "portal")
    assert math.dist((noise.x, noise.y), game.house.portals[EAST].center) <= config.NOISE_JITTER * 1.5
    game.drain_outbox()
    arrive(game, RELEASED)
    assert s.teleport is None and s.hidden
    spot = game.house.spot_by_id(s.hidden_spot)
    assert spot.room_id not in ("entrance_hall", game.house.room_at(hunter.floor, hunter.x, hunter.y))
    assert s.floor == spot.floor and (s.x, s.y) == spot.center
    if spot.floor == hunter.floor:
        assert math.dist((hunter.x, hunter.y), spot.center) > config.PORTAL_MIN_HUNTER_DISTANCE
    (event,) = events(game, "teleported")
    assert event.to == [s.id]                              # only that Survivor learns where they went
    assert event.data == {"kind": "teleported", "portal_id": EAST, "spot_id": spot.id, "room": spot.room_id,
                          "floor": spot.floor, "cooldown": config.PORTAL_COOLDOWN}


def test_teleport_takes_one_second_and_blocks_moving_and_acting() -> None:
    game, hunter, (s, *_) = make_round()
    at_portal(game, s)
    assert use(game, s, RELEASED)[0]
    start = (s.x, s.y)
    walk(game, s, -1, 0, RELEASED, 0.5)
    assert (s.x, s.y) == start                             # INPUT is ignored at the portal
    me = game.snapshot_for(s.id, RELEASED + 0.5)
    assert me["you"]["teleporting"]["portal_id"] == EAST and 0 < me["you"]["teleporting"]["left"] <= 0.5
    assert next(v for v in me["visible_players"] if v["id"] == s.id)["teleporting"] is True
    for kind, target in (("hide", game.house.spots[0].id), ("trap", None), ("portal", EAST)):
        assert game.handle_action(s.id, {"kind": kind, "target": target}, RELEASED + 0.5) == \
            (False, "busy teleporting")
    assert not s.hidden


def test_portal_cooldown_is_20_seconds_per_player() -> None:
    game, hunter, (s, other) = make_round()
    at_portal(game, s)
    assert use(game, s, RELEASED)[0]
    now = arrive(game, RELEASED)
    assert game.snapshot_for(s.id, now)["you"]["portal_ready_in"] == pytest.approx(config.PORTAL_COOLDOWN - 1, abs=0.1)
    assert game.snapshot_for(hunter.id, now)["you"]["portal_ready_in"] is None
    game.handle_action(s.id, {"kind": "unhide"}, now)
    at_portal(game, s)
    assert use(game, s, now + 1) == (False, "cooldown")
    at_portal(game, other)                                 # the cooldown is per player
    assert use(game, other, now + 1)[0]
    assert use(game, s, RELEASED + config.PORTAL_COOLDOWN + 0.01)[0]


def test_portal_refusals() -> None:
    game, hunter, (s, other) = make_round()
    at_portal(game, hunter)
    assert use(game, hunter, RELEASED) == (False, "not allowed for your role")
    at_portal(game, s)
    assert use(game, s, RELEASED, "portal_nowhere") == (False, "unknown portal")
    assert use(game, s, RELEASED, WEST) == (False, "out of range")
    assert use(game, s, RELEASED, "portal_hallway_east") == (False, "out of range")  # same x, y upstairs
    s.hidden_spot = game.house.spots[0].id
    assert use(game, s, RELEASED) == (False, "hidden")
    s.hidden_spot = None
    game._catch(s, "touch", RELEASED)
    at_portal(game, other)
    for spot in game.house.spots:                          # every spot taken by someone
        ghost = Player(1000 + len(game.players), f"x{len(game.players)}", 0, 0, role=SURVIVOR)
        ghost.hidden_spot = spot.id
        game.players[ghost.id] = ghost
    assert use(game, other, RELEASED) == (False, "no free spot")
    lobby = GameState()
    p = lobby.add_player("A", now=0)
    at_portal(lobby, p)
    assert lobby.handle_action(p.id, {"kind": "portal", "target": EAST}, 0) == (False, "no round running")


def test_destinations_avoid_own_room_hunter_room_and_hunter_surroundings() -> None:
    rooms = set()
    for seed in range(40):
        game, hunter, (s, *_) = make_round(seed=seed)
        put(hunter, tile(8, 5))                            # Hunter in the living room
        game.step(0.05, RELEASED)
        at_portal(game, s, WEST)
        assert use(game, s, RELEASED, WEST)[0]
        spot = game.house.spot_by_id(s.teleport.spot_id)
        assert spot.room_id not in ("entrance_hall", "living_room")
        if spot.floor == 0:
            assert math.dist((hunter.x, hunter.y), spot.center) > config.PORTAL_MIN_HUNTER_DISTANCE
        rooms.add(spot.room_id)
    assert len(rooms) >= 8 and {0, 1} <= {game.house.rooms[r].floor for r in rooms}  # random, both floors


def test_reserved_spot_is_occupied_for_everyone_and_freed_when_caught() -> None:
    game, hunter, (s, other) = make_round()
    at_portal(game, s)
    assert use(game, s, RELEASED)[0]
    reserved = game.house.spot_by_id(s.teleport.spot_id)
    other.floor = reserved.floor
    put(other, game.house.approach_points(reserved)[0])
    assert game.handle_action(other.id, {"kind": "hide", "target": reserved.id}, RELEASED) == (False, "spot occupied")
    at_portal(game, other)
    assert use(game, other, RELEASED)[0]
    assert other.teleport.spot_id != reserved.id           # two teleports never share a spot
    game._catch(s, "touch", RELEASED + 0.5)                 # caught while stepping through
    assert s.teleport is None and not game._spot_taken(reserved.id)
    arrive(game, RELEASED)
    assert not s.hidden


def test_teleport_finishes_while_disconnected_and_unhide_puts_you_next_to_the_spot() -> None:
    game, hunter, (s, *_) = make_round()
    at_portal(game, s)
    assert use(game, s, RELEASED)[0]
    game.disconnect_player(s.id, RELEASED + 0.2)
    now = arrive(game, RELEASED)
    assert s.hidden and not s.connected
    game.resume_player(s.id, now + 1)
    spot = game.house.spot_by_id(s.hidden_spot)
    assert game.handle_action(s.id, {"kind": "unhide"}, now + 1)[0]
    assert (s.x, s.y) in game.house.approach_points(spot)
    assert game.house.room_at(s.floor, s.x, s.y) == spot.room_id


def test_portal_hum_is_heard_by_everyone_in_range() -> None:
    game, hunter, (s, other) = make_round()
    portal = game.house.portals[EAST]
    put(hunter, (portal.center[0] - 400, portal.center[1]))
    put(other, (portal.center[0] - 300, portal.center[1] + 96))
    at_portal(game, s)
    assert use(game, s, RELEASED)[0]
    for who in (hunter, other, s):
        heard = game.snapshot_for(who.id, RELEASED)["noises"]
        assert [n["kind"] for n in heard] == ["portal"], who.name
    assert game.stats.teleports == 1


def test_new_round_resets_the_portal_cooldown() -> None:
    game, hunter, (s, *_) = make_round()
    at_portal(game, s)
    assert use(game, s, RELEASED)[0]
    game.force_end(RELEASED + 2)
    assert "started" in game.force_start(RELEASED + 3)
    assert all(p.portal_ready_at == 0 and p.teleport is None for p in game.players.values())


# --- lobby settings -------------------------------------------------------------------------------
def lobby(n: int = 3) -> tuple[GameState, list[Player]]:
    game = GameState(rng=random.Random(3))
    players = [game.add_player(f"P{i}", now=0) for i in range(n)]
    game.drain_outbox()
    return game, players


def settings(game: GameState, p: Player, duration, now: float = 1.0, **hunters) -> tuple[bool, str]:
    """LOBBY_SETTINGS from ``p``; v16 keyword fields: hunter_count, hunter_mode, hunters."""
    return game.set_lobby_settings(p.id, {"action_id": 1, "duration_s": duration, **hunters}, now)


DEFAULTS = {"hunter_count": 1, "hunter_mode": "random", "hunters": [], "duration_s": int(config.ROUND_DURATION), "floors": 2, "map": "house"}


def last_lobby(game: GameState) -> dict:
    return [m.data for m in game.drain_outbox() if m.msg_type == "LOBBY"][-1]


def test_lobby_shows_host_and_default_settings() -> None:
    game, (a, b, c) = lobby()
    game.set_ready(b.id, False, now=0)
    data = last_lobby(game)
    assert data["host_id"] == a.id
    assert no_seed(data["settings"]) == DEFAULTS
    assert data["start_blocker"] == "Waiting for everyone to be ready"


def test_only_the_host_changes_settings_and_everyone_gets_them() -> None:
    game, (a, b, c) = lobby()
    assert settings(game, b, 120) == (False, "not host")
    ok, detail = settings(game, a, 420, hunter_mode="host", hunters=["p2"])   # names are case-insensitive
    assert ok and "P2" in detail
    assert no_seed(last_lobby(game)["settings"]) == {**DEFAULTS, "hunter_mode": "host", "hunters": ["P2"],
                                                     "duration_s": 420}


@pytest.mark.parametrize("duration, extra, reason", [
    (59, {}, "bad duration"), (901, {}, "bad duration"), (300.5, {}, "bad duration"),
    ("300", {}, "invalid action"), (True, {}, "invalid action"), (None, {}, "invalid action"),
    (float("nan"), {}, "invalid action"),
    (300, {"hunter_mode": "host", "hunters": ["Nobody"]}, "unknown player"),
    (300, {"hunter_count": 0}, "bad hunter count"), (300, {"hunter_count": 4}, "bad hunter count"),
    (300, {"hunter_count": 2.0}, "bad hunter count"), (300, {"hunter_count": True}, "bad hunter count"),
    (300, {"hunter_count": 3}, "not enough players"),                # 3 players: nobody would be left
    (300, {"hunter_mode": "vote"}, "bad hunter mode"), (300, {"hunter_mode": ["host"]}, "bad hunter mode"),
    (300, {"hunter_mode": "host", "hunters": "P1"}, "bad hunters"),
    (300, {"hunter_mode": "host", "hunters": [1]}, "bad hunters"),
    (300, {"hunter_mode": "host", "hunters": ["P1", "p1"]}, "bad hunters"),   # twice
    (300, {"hunter_mode": "host", "hunters": ["P1", "P2"]}, "bad hunters"),   # more names than Hunters
])
def test_bad_settings_are_refused(duration, extra, reason) -> None:
    game, (a, *_) = lobby()
    assert settings(game, a, duration, **extra) == (False, reason)
    assert no_seed(game.settings_view()) == DEFAULTS                  # nothing applied


def test_host_picks_stay_for_the_next_rounds_and_duration_is_kept() -> None:
    game, (a, b, c) = lobby()
    assert settings(game, a, 180, hunter_mode="host", hunters=["P1"])[0]
    assert settings(game, a, 180, hunter_mode="random")[0] and game.hunter_picks == []   # random clears the picks
    assert settings(game, a, 180, hunter_mode="host", hunters=["P1"])[0]
    for p in (a, b, c):
        game.set_ready(p.id, True, now=1)
    assert game.start_game(a.id, now=1)[0]
    game.step(0.05, 1 + START)
    assert game.phase == ROUND and game.hunter is b and game.hunters == [b]
    assert game.round_ends - game.release_at == 180
    assert game.snapshot_for(a.id, 1 + START)["time_left"] == 180
    assert settings(game, a, 300, now=2 + START) == (False, "round in progress")
    game.force_end(3 + START)
    assert no_seed(last_lobby(game)["settings"]) == {**DEFAULTS, "hunter_mode": "host", "hunters": ["P1"],
                                                     "duration_s": 180}   # v16: the picks stay


def test_change_during_countdown_restarts_it() -> None:
    game, players = lobby(2)
    for p in players:
        game.set_ready(p.id, True, now=0)
    assert game.start_game(players[0].id, now=0)[0]
    assert game.phase == COUNTDOWN
    assert settings(game, players[0], 240, now=2.5)[0]
    game.step(0.05, config.COUNTDOWN_SECONDS + 0.1)
    assert game.phase == COUNTDOWN                       # restarted at 2.5 s
    game.step(0.05, 2.5 + config.COUNTDOWN_SECONDS + 0.01)
    assert game.phase == ROUND and game.round_duration == 240


def test_host_moves_on_and_a_picked_hunter_who_leaves_is_unpicked() -> None:
    game, (a, b, c) = lobby()
    assert settings(game, a, 300, hunter_mode="host", hunters=["P2"])[0]
    game.remove_player(c.id, now=2)
    data = last_lobby(game)
    assert data["settings"]["hunters"] == [] and data["settings"]["hunter_mode"] == "host"
    assert data["start_blocker"] == "Host: pick 1 Hunter (0 picked)" and not data["can_start"]
    game.remove_player(a.id, now=3)
    assert last_lobby(game)["host_id"] == b.id
    assert settings(game, b, 600, now=4, hunter_mode="random")[0]


def test_admin_console_sets_hunter_and_time() -> None:
    game, (a, b, c) = lobby()

    class FakeServer:  # v9: one open room with code 417
        def room_for(self, code):
            return (SimpleNamespace(code=417, game=game), "") if code in (None, "417") else (None, "no room")
    admin = AdminConsole(FakeServer())
    assert "P1 will be the next Hunter" in admin.execute("/sethunter p1")[0]
    assert last_lobby(game)["settings"]["hunters"] == ["P1"]
    assert "P0, P2 will be the next Hunters" in admin.execute("/sethunter 417 p0,P2")[0]
    assert last_lobby(game)["settings"]["hunter_count"] == 2
    assert "at least one player" in admin.execute("/sethunter P0,P1,P2")[0]   # nobody would be left
    assert "no player named" in admin.execute("/sethunter Ghost")[0]
    assert "random" in admin.execute("/sethunter 417 random")[0]
    assert admin.execute("/sethunters 417 1") == ["room 417: 1 Hunter per round"]
    assert "need at least 4 players" in admin.execute("/sethunters 3")[0]
    assert "1-3" in admin.execute("/sethunters 9")[0]
    assert admin.execute("/settime 417 7") == ["room 417: round time 7 min"]
    assert no_seed(last_lobby(game)["settings"]) == {**DEFAULTS, "duration_s": 420}
    assert admin.execute("/settime 123 7") == ["no room"]
    for bad in ("/settime 0", "/settime 16", "/settime soon"):
        assert game.settings_duration == 420 and "1-15" in admin.execute(bad)[0]
