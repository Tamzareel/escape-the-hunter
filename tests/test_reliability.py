"""Integration tests over real TCP/UDP sockets against an in-process server.

RESUME (incl. a hidden Survivor surviving an outage), superseding a stale connection,
ACK/NACK over the wire, rate limiting and the admin console (v20 announcements: test_wifi_rooms.py).
v9: every client is put into a room first (``client`` creates one or joins ``code``).
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Any, Callable

import pytest

from client.network import RECONNECTED, RECONNECTING, NetworkClient, RoomRefused, ServerRejected
from common import config
from common.logger import get_logger
from common.netinfo import get_lan_ips
from common.protocol import Connection
from server.admin import AdminConsole
from server.ratelimit import RateLimiter
from server.server import GameServer

# Never hardcode localhost: talk to this machine through its LAN address like a real client.
HOST = (get_lan_ips() or [socket.gethostbyname(socket.gethostname())])[0]
log = get_logger("TEST")


def wait_for(pred: Callable[[], Any], timeout: float = 5.0) -> Any:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = pred()
        if value:
            return value
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


def next_msg(net: NetworkClient, msg_type: str, timeout: float = 5.0,
             pred: Callable[[dict], bool] = lambda d: True) -> dict:
    """Pop inbound messages until one of ``msg_type`` matches ``pred``."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            msg = net.inbound.get(timeout=0.1)
        except Exception:
            continue
        if msg["type"] == msg_type and pred(msg["data"]):
            return msg["data"]
    raise AssertionError(f"no {msg_type} within {timeout} s")


@pytest.fixture
def server():
    srv = GameServer("0.0.0.0", 0, round_duration=120, head_start=0.3, find_port=None)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    assert srv.ready.wait(5)
    yield srv
    srv.stop()
    thread.join(5)


def client(srv: GameServer, name: str, code: int | None = None, room: bool = True) -> NetworkClient:
    """Connect; then create a room (``code`` None) or join room ``code`` (v9). ``room=False``: stay in the menu."""
    net = NetworkClient(HOST, srv.port, name, log)
    net.connect()
    if room:
        net.create_room() if code is None else net.join_room(code)
        net.wait_for_room()
    return net


def group(srv: GameServer, *names: str) -> list[NetworkClient]:
    """The first one creates a room, the others join it."""
    first = client(srv, names[0])
    return [first] + [client(srv, n, first.room_code) for n in names[1:]]


def game_of(srv: GameServer, net: NetworkClient):
    return srv.rooms[net.room_code].game


def start_round(srv: GameServer, hunter: NetworkClient) -> None:
    game = game_of(srv, hunter)
    game.set_next_hunter(hunter.name)
    assert "started" in game.force_start()
    wait_for(lambda: not game.in_head_start(time.monotonic()))


# --- RESUME --------------------------------------------------------------------------
def test_hidden_survivor_outage_resumes_still_hidden(server) -> None:
    hunter, alice = group(server, "Hunter", "Alice")
    start_round(server, hunter)
    game = game_of(server, hunter)
    me = game.players[alice.player_id]
    spot = game.house.spots[0]
    with game._lock:
        me.x, me.y = game.house.approach_points(spot)[0]
    action_id = alice.send_action("hide", spot.id)
    ack = next_msg(alice, "ACK", pred=lambda d: d["action_id"] == action_id)
    assert spot.id in ack["detail"]
    old_id = alice.player_id

    alice.simulate_outage(1.5)                       # Wi-Fi "pulled" for 1.5 s
    next_msg(alice, RECONNECTING)
    wait_for(lambda: not game.players[old_id].connected)
    assert game.players[old_id].hidden_spot == spot.id   # still hidden while gone
    hunter_view = game.snapshot_for(hunter.player_id)
    assert old_id not in {p["id"] for p in hunter_view["visible_players"]}

    back = next_msg(alice, RECONNECTED, timeout=6)
    assert back["resumed"] is True and alice.player_id == old_id
    state = next_msg(alice, "STATE")
    assert state["you"]["hidden"] and state["you"]["spot_id"] == spot.id and state["role"] == "SURVIVOR"
    assert game.players[old_id].connected and server.stats.totals.get("resumes") == 1
    for net in (hunter, alice):
        net.close()


def test_last_survivor_quitting_mid_round_ends_it_and_cannot_resume(server) -> None:
    hunter, alice = group(server, "Hunter", "Alice")
    start_round(server, hunter)
    game = game_of(server, hunter)
    token, old_id = alice.session_token, alice.player_id
    alice.close("quit")                              # window closed: BYE, a deliberate leave
    leave = next_msg(hunter, "EVENT", pred=lambda d: d.get("kind") == "leave")
    assert leave["player_id"] == old_id
    end = next_msg(hunter, "ROUND_END")
    assert end["winner"] == "HUNTER" and end["reason"] == "survivors left"
    wait_for(lambda: game.phase == "LOBBY")
    assert old_id not in game.players

    sock = socket.create_connection((HOST, server.port), timeout=3)
    conn = Connection(sock)                          # the old token is gone: no slot to reclaim
    conn.send("RESUME", {"session_token": token, "version": config.PROTOCOL_VERSION})
    reply = conn.recv()
    assert reply["type"] == "REJECT" and reply["data"]["reason"] == "unknown or expired session"
    conn.close()
    hunter.close()


def test_resume_with_bad_token_is_rejected(server) -> None:
    sock = socket.create_connection((HOST, server.port), timeout=3)
    conn = Connection(sock)
    conn.send("RESUME", {"session_token": "deadbeefdeadbeef", "version": config.PROTOCOL_VERSION})
    reply = conn.recv()
    assert reply["type"] == "REJECT" and reply["data"]["reason"] == "unknown or expired session"
    conn.close()


def test_resume_in_lobby_falls_back_to_hello_and_rejoins_the_room(server) -> None:
    bob, alice = group(server, "Bob", "Alice")      # Bob keeps the room open
    code, first_id = alice.room_code, alice.player_id
    alice.simulate_outage(0.5)                      # lobby: the server forgets us at once
    back = next_msg(alice, RECONNECTED, timeout=6)
    assert back["resumed"] is False
    joined = next_msg(alice, "ROOM_JOINED")         # v9: HELLO, then JOIN_ROOM with the old code
    assert joined["code"] == code and alice.player_id == joined["player_id"] != first_id
    assert sorted(p.name for p in server.rooms[code].game.players.values()) == ["Alice", "Bob"]
    for net in (alice, bob):
        net.close()


def test_resume_supersedes_a_stale_connection(server) -> None:
    hunter, alice = group(server, "Hunter", "Alice")
    start_round(server, hunter)
    alice.auto_reconnect = False                    # the old client must not fight back
    sock = socket.create_connection((HOST, server.port), timeout=3)
    conn = Connection(sock)
    conn.send("RESUME", {"session_token": alice.session_token, "version": config.PROTOCOL_VERSION})
    reply = conn.recv()
    assert reply["type"] == "WELCOME" and reply["data"]["resumed"] and reply["data"]["player_id"] == alice.player_id
    assert reply["data"]["room_code"] == alice.room_code   # v9: back in the same room
    wait_for(lambda: not alice.connected)            # the server closed the old connection
    assert game_of(server, hunter).players[alice.player_id].connected
    assert server.clients[alice.player_id].sock is not None and server.client_count() == 2
    conn.close()
    hunter.close()


# --- ACK / NACK -------------------------------------------------------------------------
def test_ack_nack_over_the_wire(server) -> None:
    hunter, alice = group(server, "Hunter", "Alice")
    aid = alice.send_action("trap")
    assert next_msg(alice, "NACK", pred=lambda d: d["action_id"] == aid)["reason"] == "no round running"
    start_round(server, hunter)
    game = game_of(server, hunter)
    aid = alice.send_action("inspect", "living_room_sofa_1")
    assert next_msg(alice, "NACK", pred=lambda d: d["action_id"] == aid)["reason"] == "not allowed for your role"
    aid = alice.send_action("hide", "study_desk_1")       # first floor
    assert next_msg(alice, "NACK", pred=lambda d: d["action_id"] == aid)["reason"] == "out of range"
    replies = []
    for x in (30, 32, 34):                           # 3 traps, 2 allowed
        with game._lock:
            p = game.players[alice.player_id]
            p.x, p.y = (x + 0.5) * config.TILE_SIZE, 20.5 * config.TILE_SIZE
        aid = alice.send_action("trap")
        msg = next_msg(alice, "ACK", pred=lambda d, a=aid: d["action_id"] == a) if x < 34 else \
            next_msg(alice, "NACK", pred=lambda d, a=aid: d["action_id"] == a)
        replies.append(msg)
    assert replies[2]["reason"] == "no traps left"
    hunter.close()
    alice.close()


# --- rate limiting -------------------------------------------------------------------------
def test_rate_limiter_windows() -> None:
    rl = RateLimiter(3)
    assert [rl.allow(0.0) for _ in range(5)] == [True, True, True, False, False]
    assert rl.violations == 2
    assert rl.allow(1.0)                             # new window
    rl2 = RateLimiter(2)
    rl2.hit(0.0), rl2.hit(0.1), rl2.hit(0.2)
    assert rl2.first_violation()


def test_action_and_input_flood_is_limited_not_fatal(server) -> None:
    sock = socket.create_connection((HOST, server.port), timeout=5)
    conn = Connection(sock)
    conn.send("HELLO", {"name": "Spammer", "version": config.PROTOCOL_VERSION})
    assert conn.recv()["type"] == "WELCOME"
    conn.send("CREATE_ROOM", {})                     # v9: actions need a room
    while conn.recv()["type"] != "ROOM_JOINED":
        pass
    for i in range(1, 31):                           # 30 ACTIONs in a burst
        conn.send("ACTION", {"action_id": i, "kind": "trap"})
    for _ in range(100):                             # 100 INPUTs in a burst
        conn.send("INPUT", {"dx": 1, "dy": 0, "aim_angle": 0, "sneak": False})
    conn.send("PING", {"t": 123.0})
    answers: dict[int, str] = {}
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        msg = conn.recv()
        if msg["type"] in ("ACK", "NACK"):
            answers[msg["data"]["action_id"]] = msg["data"].get("reason", "ACK")
        if msg["type"] == "PONG" and msg["data"]["t"] == 123.0:
            break                                    # still served after the flood
    else:
        raise AssertionError("no PONG after flood")
    assert all(answers[i] == "no round running" for i in range(1, 11))
    assert all(answers[i] == "rate limited" for i in range(11, 21))
    assert not any(i in answers for i in range(21, 31))  # dropped silently
    assert server.stats.totals.get("rate_limited", 0) >= 20 + 40
    conn.close()


# --- admin console -------------------------------------------------------------------------
def test_admin_commands(server) -> None:
    hunter, alice = group(server, "Hunter", "Alice")
    code, game = hunter.room_code, game_of(server, hunter)
    admin = AdminConsole(server)
    wait_for(lambda: len(admin.execute("/players")) == 3)          # the room line + 2 players
    assert "Alice will be the next Hunter" in admin.execute("/sethunter alice")[0]   # the only room
    assert "started" in admin.execute(f"/start {code}")[0] and game.hunter.name == "Alice"
    assert any("tick_rate" in line for line in admin.execute("/stats"))
    assert admin.execute("/end") == [f"room {code}: round ended"]
    assert any(str(code) in line for line in admin.execute("/rooms"))
    assert admin.execute("/start 999")[0] == "no room '999'"
    assert admin.execute(f"/kick {code} Hunter") == [f"kicked Hunter from room {code}"]
    data = next_msg(hunter, "_DISCONNECTED")
    assert "kicked by admin" in data["reason"]           # BYE: no reconnect attempt
    wait_for(lambda: game.find_by_name("Hunter") is None)
    assert "unknown command" in admin.execute("/fly")[0]
    alice.close()


def test_taken_names_are_numbered_and_bad_names_rejected(server) -> None:
    first = client(server, "Sam")
    second, third = client(server, "sam", first.room_code), client(server, "  SAM ", first.room_code)
    assert (first.name, second.name, third.name) == ("Sam", "sam2", "SAM3")   # ROOM_JOINED.name
    assert second.welcome["name"] == "sam" and second.requested_name == "sam"  # WELCOME: just cleaned
    other = client(server, "Sam")                         # v9: names are unique per room only
    assert other.name == "Sam" and other.room_code != first.room_code
    lobby = next_msg(first, "LOBBY", pred=lambda d: len(d["players"]) == 3)
    assert sorted(p["name"] for p in lobby["players"]) == ["SAM3", "Sam", "sam2"]
    for bad in ("Sam!", "random", "x" * 17, "   "):
        with pytest.raises(ServerRejected, match="bad name"):
            NetworkClient(HOST, server.port, bad, log).connect()


def test_caught_broadcast_reaches_every_client(server) -> None:
    hunter, sam, ann, bob = group(server, "Hunter", "Sam", "Ann", "Bob")
    start_round(server, hunter)
    with pytest.raises(RoomRefused, match="game already started"):   # v9: no joining mid-round
        client(server, "Late", hunter.room_code)
    game = game_of(server, hunter)
    with game._lock:
        game._catch(game.players[sam.player_id], "touch", time.monotonic())
    for net in (hunter, sam, ann, bob):
        ev = next_msg(net, "EVENT", pred=lambda d: d["kind"] == "caught")
        assert (ev["victim_name"], ev["hunter_name"], ev["survivors_left"]) == ("Sam", "Hunter", 2)
        assert ev["player_id"] == sam.player_id and ev["by"] == "touch"


# --- v6: lobby settings over the wire ----------------------------------------------------------
def test_lobby_settings_ack_for_the_host_nack_for_others(server) -> None:
    host, guest = group(server, "Host", "Guest")
    lobby = next_msg(guest, "LOBBY", pred=lambda d: len(d["players"]) == 2)
    assert lobby["host_id"] == host.player_id
    aid = guest.send_lobby_settings(180)
    nack = next_msg(guest, "NACK", pred=lambda d: d["action_id"] == aid)
    assert nack == {"action_id": aid, "kind": "lobby_settings", "reason": "not host"}
    aid = host.send_lobby_settings(420, hunter_mode="host", hunters=["guest"])
    ack = next_msg(host, "ACK", pred=lambda d: d["action_id"] == aid)
    assert ack["kind"] == "lobby_settings"
    lobby = next_msg(guest, "LOBBY", pred=lambda d: d["settings"]["duration_s"] == 420)
    assert lobby["settings"]["hunters"] == ["Guest"] and lobby["settings"]["hunter_mode"] == "host"
    aid = host.send_lobby_settings(5)
    assert next_msg(host, "NACK", pred=lambda d: d["action_id"] == aid)["reason"] == "bad duration"
    aid = host.send_lobby_settings(420, hunter_count=2)      # v16: 2 players can't have 2 Hunters
    assert next_msg(host, "NACK", pred=lambda d: d["action_id"] == aid)["reason"] == "not enough players"
    for net in (host, guest):
        net.close()


def test_random_is_not_a_player_name(server) -> None:
    with pytest.raises(ServerRejected, match="bad name"):
        client(server, "Random")
