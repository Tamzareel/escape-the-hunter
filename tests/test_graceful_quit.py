"""Graceful quit (NetworkClient.close): the BYE must reach the server even while STATE keeps arriving.

Closing a socket with unread data makes Windows reset the connection, which can throw the BYE away
(seen in a real two-laptop test: the host logged CONNECTION LOST instead of RECV BYE). close() now
half-closes after the BYE and drains until the server closes, for at most BYE_TIMEOUT.
"""
from __future__ import annotations

import socket
import struct
import threading
import time
from typing import Any

import pytest

from client.network import BYE_TIMEOUT, RECONNECTED, RECONNECTING, NetworkClient
from common import config
from common.protocol import Connection, ConnectionClosed, ProtocolError
from tests.test_reliability import HOST, game_of, group, log, next_msg, server, start_round, wait_for  # noqa: F401


# --- a fake game server that floods STATE -------------------------------------------------------
class FloodServer:
    """Accepts one client, answers HELLO with WELCOME, then sends STATE every 5 ms without pause.

    ``after_bye``: what to do once the client's BYE was read:
      "close"   - keep reading until end-of-stream, then close normally;
      "close_now" - close normally the moment the BYE is read (what the real server does), often before
                  the client has even half-closed;
      "linger"  - read until end-of-stream but never close (the client must give up after BYE_TIMEOUT);
      "reset"   - reset the connection at once (SO_LINGER 0).
    ``read_delay``: seconds before it starts reading the client's messages (a busy host, or Wi-Fi delay):
    the BYE waits unread in its buffer meanwhile, which is when a reset from the client destroys it.
    """

    def __init__(self, after_bye: str = "close", read_delay: float = 0.0) -> None:
        self.after_bye = after_bye
        self.read_delay = read_delay
        self.listener = socket.create_server((HOST, 0))
        self.port = self.listener.getsockname()[1]
        self.got: list[str] = []          # message types read from the client, in order
        self.eof = threading.Event()      # the client's FIN arrived after the BYE
        self.bye = threading.Event()
        self.stop = threading.Event()
        self.conn: Connection | None = None
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self) -> None:
        sock, _ = self.listener.accept()
        self.conn = Connection(sock)
        hello = self.conn.recv()
        self.got.append(hello["type"])
        self.conn.send("WELCOME", {"player_id": None, "name": hello["data"]["name"], "session_token": None,
                                   "map_id": config.MAP_ID, "tick_rate": config.TICK_RATE, "phase": "MENU",
                                   "resumed": False, "resume_window": config.RESUME_WINDOW, "room_code": None})
        threading.Thread(target=self._flood, daemon=True).start()
        time.sleep(self.read_delay)
        try:
            while True:
                msg = self.conn.recv()
                self.got.append(msg["type"])
                if msg["type"] == "BYE":
                    self.bye.set()
                    if self.after_bye == "close_now":
                        self.stop.set()
                        self.conn.close()
                        return
                    if self.after_bye == "reset":
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                        self.stop.set()
                        sock.close()               # abortive close: the client sees a reset
                        return
        except ConnectionClosed:
            self.eof.set()                         # a clean FIN after everything the client sent
        except (OSError, ProtocolError) as exc:
            self.got.append(type(exc).__name__)    # e.g. ConnectionAbortedError: the BYE was destroyed
            return
        if self.after_bye == "close":
            self.stop.set()
            self.conn.close()

    def _flood(self) -> None:
        tick = 0
        while not self.stop.is_set():
            tick += 1
            try:
                assert self.conn is not None
                self.conn.send("STATE", {"tick": tick, "pad": "x" * 400})
            except OSError:
                return
            time.sleep(0.005)

    def shutdown(self) -> None:
        self.stop.set()
        if self.conn is not None:
            self.conn.close()
        self.listener.close()


def connected_to(fake: FloodServer, name: str = "Alice") -> NetworkClient:
    net = NetworkClient(HOST, fake.port, name, log)
    net.connect()
    wait_for(lambda: net.inbound.qsize() >= 20)          # STATE is streaming in
    return net


def no_reconnect(net: NetworkClient) -> bool:
    """Nothing in inbound says the client tried to reconnect, and it isn't trying."""
    types = []
    while not net.inbound.empty():
        types.append(net.inbound.get_nowait()["type"])
    return RECONNECTING not in types and not net.reconnecting


# --- the BYE gets through while STATE streams -----------------------------------------------------
def test_quit_while_state_streams_sends_bye_then_a_clean_close() -> None:
    fake = FloodServer("close")
    try:
        net = connected_to(fake)
        started = time.monotonic()
        assert net.close("quit") is True                      # the server closed its side after our BYE
        assert time.monotonic() - started < BYE_TIMEOUT
        assert fake.bye.is_set() and fake.eof.is_set()        # BYE, then a FIN: no reset ate it
        assert fake.got[-1] == "BYE"
        assert no_reconnect(net)
    finally:
        fake.shutdown()


@pytest.mark.parametrize("attempt", range(5))
def test_quit_is_confirmed_when_the_server_closes_at_once(attempt: int) -> None:
    """Race found while verifying the release: the server read the BYE and closed before our writer had
    half-closed, so the writer stopped without recording the BYE and close() wrongly said "not sent"."""
    fake = FloodServer("close_now")
    try:
        net = connected_to(fake)
        assert net.close("quit") is True
        assert fake.bye.is_set()
        assert no_reconnect(net)
    finally:
        fake.shutdown()


def test_bye_survives_a_server_that_reads_it_late() -> None:
    """The field bug: the old close() reset the connection while the BYE sat unread on the host, which
    then saw ConnectionAbortedError and held the slot for 30 s. Now the client waits for the server."""
    fake = FloodServer("close", read_delay=0.5)
    try:
        net = connected_to(fake)
        confirmed = net.close("quit")
        fake.bye.wait(1.5)
        assert "ConnectionAbortedError" not in fake.got and "ConnectionResetError" not in fake.got
        assert fake.bye.is_set() and fake.eof.is_set()           # the host read the BYE, then a clean FIN
        assert confirmed is True
    finally:
        fake.shutdown()


def test_quit_gives_up_after_the_timeout_when_the_server_never_closes() -> None:
    fake = FloodServer("linger")
    try:
        net = connected_to(fake)
        started = time.monotonic()
        assert net.close("quit") is False                     # never confirmed...
        took = time.monotonic() - started
        assert BYE_TIMEOUT - 0.05 <= took < BYE_TIMEOUT + 0.5  # ...but the game isn't held up past the limit
        assert fake.bye.wait(1) and fake.got[-1] == "BYE"     # the BYE itself still arrived
        assert no_reconnect(net) and not net.connected
    finally:
        fake.shutdown()


def test_quit_survives_a_reset_from_the_server() -> None:
    fake = FloodServer("reset")
    try:
        net = connected_to(fake)
        started = time.monotonic()
        assert net.close("quit") is False                     # a reset is not a confirmation, and no crash
        assert time.monotonic() - started < BYE_TIMEOUT + 0.3
        assert fake.bye.is_set()
        assert no_reconnect(net)
    finally:
        fake.shutdown()


class _ShutdownFails:
    """Wraps the client's socket so that shutdown() raises (any socket error while closing)."""

    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock

    def shutdown(self, how: int) -> None:
        if how == socket.SHUT_WR:
            raise OSError("simulated shutdown failure")
        self._sock.shutdown(how)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._sock, name)


def test_quit_survives_a_socket_error_while_shutting_down() -> None:
    fake = FloodServer("close")
    try:
        net = connected_to(fake)
        link = net._link
        assert link is not None
        link.conn.sock = _ShutdownFails(link.conn.sock)      # type: ignore[assignment]
        started = time.monotonic()
        assert net.close("quit") is False
        assert time.monotonic() - started < BYE_TIMEOUT + 0.3
        assert no_reconnect(net) and not net.connected
    finally:
        fake.shutdown()


def test_close_twice_and_close_without_a_link_are_harmless() -> None:
    net = NetworkClient(HOST, 1, "Nobody", log)
    assert net.close("quit") is False and net.close("quit") is False


# --- against the real server --------------------------------------------------------------------
@pytest.mark.parametrize("attempt", range(3))
def test_quitting_mid_round_is_a_deliberate_leave_on_the_server(server, attempt: int) -> None:
    hunter, alice = group(server, "Hunter", "Alice")
    start_round(server, hunter)
    game = game_of(server, hunter)
    next_msg(alice, "STATE")
    time.sleep(0.2)                                            # let STATE pile up unread
    old_id = alice.player_id
    assert alice.close("quit") is True
    end = next_msg(hunter, "ROUND_END")
    assert end["winner"] == "HUNTER" and end["reason"] == "survivors left"
    assert old_id not in game.players
    assert not server.stats.totals.get("connections_lost")   # BYE, not a lost connection: no slot held
    hunter.close()


def test_a_genuine_drop_still_reconnects(server) -> None:
    hunter, alice = group(server, "Hunter", "Alice")
    start_round(server, hunter)
    game = game_of(server, hunter)
    old_id = alice.player_id
    server.clients[old_id].conn.close()                        # the connection dies under the client
    next_msg(alice, RECONNECTING)
    back = next_msg(alice, RECONNECTED, timeout=8)
    assert back["resumed"] is True and alice.player_id == old_id
    assert game.players[old_id].connected and game.phase == "ROUND"
    for net in (hunter, alice):
        net.close()
