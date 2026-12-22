"""v9 rooms: codes, join errors, separate games, host-only START and the ready / start rules.

Rule-level tests drive a GameState by hand; the rest talk to an in-process server over real
TCP sockets (helpers shared with tests/test_reliability.py).
"""
from __future__ import annotations

import random
import socket
import time

import pytest

from client.network import RoomRefused
from common import config
from common.protocol import Connection
from server.game_state import COUNTDOWN, LOBBY, ROUND, GameState
from tests.test_reliability import HOST, client, game_of, group, next_msg, server, wait_for  # noqa: F401 (fixture)


# --- rules (no sockets) --------------------------------------------------------------------------
def lobby_data(game: GameState) -> dict:
    return [m.data for m in game.drain_outbox() if m.msg_type == "LOBBY"][-1]


def test_ready_never_starts_by_itself_and_start_checks_in_order() -> None:
    game = GameState(rng=random.Random(1), code=417)
    host = game.add_player("Host", now=0)
    assert game.start_game(host.id, now=0) == (False, "need 2 players")
    guest = game.add_player("Guest", now=0)
    assert game.start_game(guest.id, now=0) == (False, "not host")             # checked first
    assert game.start_game(host.id, now=0) == (False, "not everyone ready")
    game.set_ready(guest.id, True, now=0)
    assert game.start_game(host.id, now=0) == (False, "not everyone ready")    # the host too
    game.set_ready(host.id, True, now=0)
    game.step(0.05, now=10)
    assert game.phase == LOBBY                                                 # still waiting for START
    assert game.start_game(host.id, now=10) == (True, f"countdown {config.COUNTDOWN_SECONDS:.0f} s")
    assert game.start_game(host.id, now=10) == (False, "already starting")
    game.step(0.05, now=10 + config.COUNTDOWN_SECONDS)
    assert game.phase == ROUND
    assert game.start_game(host.id, now=20) == (False, "round in progress")


def test_lobby_tells_everyone_the_room_and_whether_start_is_unlocked() -> None:
    game = GameState(rng=random.Random(1), code=417)
    a, b = game.add_player("A", now=0), game.add_player("B", now=0)
    data = lobby_data(game)
    assert data["room_code"] == 417 and data["can_start"] is False and data["host_id"] == a.id
    game.set_ready(a.id, True, now=0)
    assert lobby_data(game)["can_start"] is False
    game.set_ready(b.id, True, now=0)
    assert lobby_data(game)["can_start"] is True
    game.start_game(a.id, now=0)
    assert lobby_data(game)["can_start"] is False                               # counting down
    game.set_ready(b.id, False, now=1)                                          # un-ready cancels it
    assert game.phase == LOBBY and lobby_data(game)["can_start"] is False


def test_state_counts_survivors_left_and_total() -> None:
    game = GameState(rng=random.Random(2))
    players = [game.add_player(f"P{i}", now=0) for i in range(4)]
    assert game.snapshot_for(players[0].id, 0)["survivors"] is None             # lobby
    for p in players:
        game.set_ready(p.id, True, now=0)
    game.start_game(game.host_id, now=0)
    game.step(0.05, now=config.COUNTDOWN_SECONDS)
    victim = next(p for p in players if p.id != game.hunter_id)
    game._catch(victim, "touch", config.COUNTDOWN_SECONDS)
    for p in players:  # the same public count for everyone, the Hunter included
        assert game.snapshot_for(p.id, config.COUNTDOWN_SECONDS)["survivors"] == {"left": 2, "total": 3}


def test_player_ids_come_from_the_server_and_logs_name_the_room(caplog) -> None:
    ids = iter(range(50, 60))
    a = GameState(code=101, next_id=lambda: next(ids))
    b = GameState(code=202, next_id=lambda: next(ids))
    assert [a.add_player("X", now=0).id, b.add_player("X", now=0).id] == [50, 51]  # unique across rooms
    with caplog.at_level("INFO", logger="eth.GAME"):
        b.set_ready(51, True, now=0)
    assert "[202] READY X = True" in caplog.text


# --- over the wire ---------------------------------------------------------------------------------
def test_codes_are_three_digits_unique_and_freed_when_the_room_empties(server) -> None:
    nets = [client(server, f"P{i}") for i in range(5)]
    codes = [n.room_code for n in nets]
    assert len(set(codes)) == 5 and all(100 <= c <= 999 for c in codes)
    assert set(server.rooms) == set(codes)
    first = nets[0]
    first.leave_room()
    left = next_msg(first, "ROOM_LEFT")
    assert left == {"code": codes[0], "reason": "left"} and first.room_code is None
    wait_for(lambda: codes[0] not in server.rooms)                              # empty: code free again
    first.join_room(codes[1])                                                   # same connection, other room
    assert first.wait_for_room() == codes[1]
    for n in nets:
        n.close()
    wait_for(lambda: not server.rooms)


def test_no_free_codes(server, monkeypatch) -> None:
    monkeypatch.setattr(config, "ROOM_CODE_MIN", 100)
    monkeypatch.setattr(config, "ROOM_CODE_MAX", 101)
    a, b = client(server, "A"), client(server, "B")
    assert {a.room_code, b.room_code} == {100, 101}
    with pytest.raises(RoomRefused, match="no free room codes"):
        client(server, "C")


@pytest.mark.parametrize("code", [99, 1000, "417", True, None, 4.17])
def test_bad_codes(server, code) -> None:
    net = client(server, "Joe", room=False)
    net.join_room(code)
    with pytest.raises(RoomRefused, match="bad code"):
        net.wait_for_room()
    error = next_msg(net, "ROOM_ERROR")
    assert error["request"] == "join" and error["reason"] == "bad code"
    net.close()


def test_join_errors_not_found_full_started_and_already_in_a_room(server) -> None:
    host = client(server, "Host")
    code = host.room_code
    lost = client(server, "Lost", room=False)
    lost.join_room(999 if code != 999 else 998)
    with pytest.raises(RoomRefused, match="room not found"):
        lost.wait_for_room()
    game = game_of(server, host)
    for i in range(config.MAX_PLAYERS - 1):
        game.add_player(f"Filler{i}")                                          # 8 players: full
    with pytest.raises(RoomRefused, match="room full"):
        client(server, "Ninth", code)
    for p in [p for p in list(game.players.values()) if p.name.startswith("Filler")][:2]:
        game.remove_player(p.id)
    guest = client(server, "Guest", code)
    game.force_start()
    with pytest.raises(RoomRefused, match="game already started"):
        client(server, "Late", code)
    guest.create_room()
    with pytest.raises(RoomRefused, match="already in a room"):
        guest.wait_for_room()
    for n in (host, lost, guest):
        n.close()


def test_rooms_are_separate_games(server) -> None:
    ann, bob = group(server, "Ann", "Bob")
    cat, sam = group(server, "Cat", "Sam")
    sam_a = client(server, "Sam", ann.room_code)                              # same name, other room: fine
    assert sam_a.name == "Sam" and ann.room_code != cat.room_code
    lobby = next_msg(cat, "LOBBY", pred=lambda d: len(d["players"]) == 2)
    assert sorted(p["name"] for p in lobby["players"]) == ["Cat", "Sam"] and lobby["room_code"] == cat.room_code
    game_a, game_b = game_of(server, ann), game_of(server, cat)
    game_a.set_next_hunter("Ann")
    game_a.force_start()
    wait_for(lambda: game_a.phase == ROUND)
    assert game_b.phase == LOBBY                                               # room B is not affected
    with game_a._lock:
        game_a._catch(game_a.players[bob.player_id], "touch", time.monotonic())
    next_msg(ann, "EVENT", pred=lambda d: d["kind"] == "caught")
    state = next_msg(cat, "STATE")
    assert {p["name"] for p in state["visible_players"]} <= {"Cat", "Sam"} and state["phase"] == "LOBBY"
    time.sleep(0.3)
    seen = []
    while not cat.inbound.empty():
        seen.append(cat.inbound.get_nowait())
    assert not [m for m in seen if m["type"] in ("EVENT", "ROUND_START")]     # nothing from room A
    for n in (ann, bob, cat, sam, sam_a):
        n.close()


def test_start_over_the_wire_is_host_only_and_waits_for_everyone(server) -> None:
    host, guest = group(server, "Host", "Guest")
    aid = guest.send_start()
    assert next_msg(guest, "NACK", pred=lambda d: d["action_id"] == aid) == \
        {"action_id": aid, "kind": "start", "reason": "not host"}
    host.send_ready(True)
    aid = host.send_start()
    assert next_msg(host, "NACK", pred=lambda d: d["action_id"] == aid)["reason"] == "not everyone ready"
    guest.send_ready(True)
    next_msg(host, "LOBBY", pred=lambda d: d["can_start"])
    assert game_of(server, host).phase == LOBBY                               # ready is not a start
    aid = host.send_start()
    assert next_msg(host, "ACK", pred=lambda d: d["action_id"] == aid)["kind"] == "start"
    assert game_of(server, host).phase == COUNTDOWN
    roles = {next_msg(n, "ROUND_START", timeout=6)["your_role"] for n in (host, guest)}
    assert roles == {"HUNTER", "SURVIVOR"}
    for n in (host, guest):
        n.close()


def test_host_leaves_next_player_becomes_host(server) -> None:
    host, second, third = group(server, "Host", "Second", "Third")
    host.leave_room()
    next_msg(host, "ROOM_LEFT")
    leave = next_msg(third, "EVENT", pred=lambda d: d["kind"] == "leave")     # comes before the LOBBY
    assert leave["reason"] == "left room"
    lobby = next_msg(third, "LOBBY", pred=lambda d: len(d["players"]) == 2)
    assert lobby["host_id"] == second.player_id
    second.close()                                                             # BYE: the next one again
    lobby = next_msg(third, "LOBBY", pred=lambda d: len(d["players"]) == 1)
    assert lobby["host_id"] == third.player_id
    for n in (host, third):
        n.close()


def test_room_messages_are_ignored_in_the_menu(server) -> None:
    sock = socket.create_connection((HOST, server.port), timeout=5)
    conn = Connection(sock)
    conn.send("HELLO", {"name": "Menu", "version": config.PROTOCOL_VERSION})
    welcome = conn.recv()["data"]
    assert welcome["phase"] == "MENU" and welcome["room_code"] is None and welcome["player_id"] is None
    conn.send("READY", {"ready": True})
    conn.send("START", {"action_id": 1})
    conn.send("LEAVE_ROOM", {})
    conn.send("PING", {"t": 7.0})
    while (msg := conn.recv())["type"] != "PONG":                              # still alive, nothing answered
        assert msg["type"] == "PING"
    assert server.client_count() == 1 and not server.rooms
    conn.close()


def test_has_room_answers_code_lookups(server) -> None:
    a = client(server, "A")
    assert server.has_room(a.room_code)                                # v21: FIND_ROOM / ROOM_QUERY ask this
    assert not server.has_room(1000 - a.room_code if a.room_code != 500 else 501)
    a.leave_room()
    wait_for(lambda: not server.has_room(a.room_code))                 # an empty room closes
    a.close()
