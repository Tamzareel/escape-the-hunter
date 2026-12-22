"""Client networking: TCP connection to the server, with no pygame anywhere in here.

Structure:
  * ``_Link``  - ONE TCP connection and its three threads:
        reader    - blocking recv loop; answers server PINGs, measures RTT,
                    pushes everything else into ``inbound`` for the game loop.
        writer    - drains a bounded SendQueue onto the socket (INPUT is droppable).
        heartbeat - PING every 1 s; declares the link dead after 8 s of silence.
  * ``NetworkClient`` - the session. When a link dies without a BYE it starts a
    reconnect thread: retry after 1, 2, 4, 4... s for up to 30 s, sending RESUME
    with the session token (or HELLO if the server no longer knows us, then
    JOIN_ROOM with the code we were in, v9).

Rooms (v9): HELLO only reaches the menu; ``create_room`` / ``join_room`` send CREATE_ROOM /
JOIN_ROOM and the reader thread records the answer (``room_code`` or ``room_error``), so
``wait_for_room`` can block on it without taking anything out of ``inbound``.

The game loop (pygame or a bot) only touches ``inbound`` and the ``send_*``
methods, so a slow or dead network can never freeze the window.

Local pseudo-messages put into ``inbound`` (never sent on the wire):
  _RECONNECTING {reason}, _RECONNECTED {resumed, player_id}, _DISCONNECTED {reason}
"""
from __future__ import annotations

import logging
import queue
import socket
import threading
import time
from typing import Any

from common import config
from common.protocol import Connection, ConnectionClosed, ProtocolError
from common.send_queue import CLOSE_AFTER_FLUSH, SendQueue

DISCONNECTED = "_DISCONNECTED"
RECONNECTING = "_RECONNECTING"
RECONNECTED = "_RECONNECTED"
BYE_TIMEOUT = 1.0                   # close(): longest wait for the server to confirm our BYE (s)
QUIET_TYPES = frozenset({"STATE", "INPUT", "PING", "PONG"})


class ServerRejected(Exception):
    """The server answered HELLO/RESUME with REJECT."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class RoomRefused(Exception):
    """The server answered CREATE_ROOM / JOIN_ROOM with ROOM_ERROR (v9)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class _Link:
    """One TCP connection (after a successful handshake) and its threads."""

    def __init__(self, client: "NetworkClient", conn: Connection) -> None:
        self.client = client
        self.conn = conn
        self.log = client.log
        self.out = SendQueue(config.SEND_QUEUE_SIZE, config.STATE_QUEUE_LIMIT)
        self.dead = threading.Event()
        self.frozen = threading.Event()   # test hook: a hung laptop (no reads, no writes)
        self.closing = threading.Event()  # close() is leaving: inbound messages are only drained now
        self.bye_sent = threading.Event()   # our BYE frame has been handed to the OS
        self.writer_done = threading.Event()
        self.reader_done = threading.Event()
        self.server_closed = threading.Event()   # the reader saw end-of-stream (a normal close)
        self.last_recv = time.monotonic()
        self._fail_lock = threading.Lock()

    def start(self) -> None:
        """Start reader, writer and heartbeat threads for this connection."""
        name = self.client.name
        for target, label in ((self._reader, "reader"), (self._writer, "writer"), (self._heartbeat, "heartbeat")):
            threading.Thread(target=target, name=f"{label}-{name}", daemon=True).start()

    def fail(self, reason: str, server_bye: bool = False) -> None:
        """Mark the link dead once, close the socket and tell the client."""
        with self._fail_lock:
            if self.dead.is_set():
                return
            self.dead.set()
        self.conn.close()  # shutdown + close: unblocks this link's reader/writer
        self.client._link_lost(self, reason, server_bye)

    def _reader(self) -> None:
        try:
            while not self.dead.is_set():
                msg = self.conn.recv()  # blocks until one complete frame arrives
                if self.frozen.is_set():
                    return  # hung client: stop reading but keep the socket open
                self.last_recv = time.monotonic()  # any message proves the server is alive
                if self.closing.is_set():
                    continue  # quitting: keep emptying the socket (see close()), but nobody wants these
                self.client._on_message(self, msg)
        except ConnectionClosed:
            if not self.dead.is_set():  # the server's end-of-stream, not our own close() (fail() sets dead first)
                self.server_closed.set()
            self.fail("server closed the connection")
        except ProtocolError as exc:
            self.fail(f"protocol error: {exc}")
        except OSError as exc:  # reset, aborted, or our own close() from another thread
            self.fail(f"connection lost ({exc.__class__.__name__})")
        finally:
            self.reader_done.set()  # close() waits for this: the server closed its side after our BYE

    def _writer(self) -> None:
        try:
            while not self.dead.is_set():
                item = self.out.get(timeout=0.25)
                if item is None or self.frozen.is_set():
                    continue
                if item is CLOSE_AFTER_FLUSH:   # close(): everything before it (the BYE) is sent
                    # Half-close: TCP sends a FIN *after* the BYE bytes, so the server reads the BYE, then
                    # end-of-stream. We can still receive. Done here, in the only thread that sends.
                    self.conn.sock.shutdown(socket.SHUT_WR)
                    return
                msg_type, data = item
                self.conn.send(msg_type, data)  # sendall onto the TCP socket
                self.client._count("msgs_out")
                if msg_type == "BYE":
                    # Recorded now, not after the half-close: the server may read the BYE and close the
                    # connection before we get there, and that close is exactly the confirmation we wait for.
                    self.bye_sent.set()
        except OSError as exc:
            self.fail(f"send failed ({exc.__class__.__name__})")
        finally:
            self.writer_done.set()

    def _heartbeat(self) -> None:
        while not self.dead.wait(config.PING_INTERVAL):  # sleeps 1 s, wakes early when the link dies
            if self.frozen.is_set() or self.closing.is_set():
                continue
            self.out.put_critical(("PING", {"t": time.time()}))  # server echoes t in PONG
            silent = time.monotonic() - self.last_recv
            if silent > config.TIMEOUT:
                self.log.warning("TIMEOUT: no data from server for %.1f s", silent)
                self.fail("server timeout (no data for 8 s)")
                return
            self.client._tick_stats()


class NetworkClient:
    """Session with one game server, used by the pygame client and the headless bots."""

    def __init__(self, host: str, port: int, name: str, logger: logging.Logger,
                 auto_reconnect: bool = True, bot: bool = False) -> None:
        self.host = host
        self.bot = bot                      # v12: HELLO.bot (only tools/bot_swarm.py sets it)
        self.port = port
        self.name = name
        self.requested_name = name          # what the player typed; ROOM_JOINED may number it (v8/v9)
        self.log = logger
        self.auto_reconnect = auto_reconnect
        self.inbound: queue.Queue[dict[str, Any]] = queue.Queue()
        self.player_id: int | None = None
        self.session_token: str | None = None
        self.room_code: int | None = None       # v9: the room we are in (None = menu)
        self.room_name = ""                     # v20: its name (ROOM_JOINED.room_name)
        self.room_error: str | None = None      # v9: reason of the last ROOM_ERROR
        self._room_answer = threading.Event()   # set by ROOM_JOINED / ROOM_ERROR
        self.welcome: dict[str, Any] = {}
        self.rtt_ms: float | None = None
        self.connected = False
        self.reconnecting = False
        self.reconnects = 0                     # successful reconnects (F3 HUD)
        self.rates = {"msgs_in": 0.0, "msgs_out": 0.0, "states": 0.0}  # per second (F3 HUD)
        self.totals = {"dropped_inputs": 0, "dropped_states": 0}
        self._link: _Link | None = None
        self._closed = threading.Event()        # the user quit: never reconnect again
        self._offline_until = 0.0               # chaos hook: no reconnect before this time
        self._action_id = 0
        self._stats_lock = threading.Lock()
        self._counts = {"msgs_in": 0, "msgs_out": 0, "states": 0, "inputs": 0, "dropped_inputs": 0,
                        "dropped_states": 0}
        self._last_rate = time.monotonic()
        self._next_stats_log = time.monotonic() + config.STATS_INTERVAL
        self._window: dict[str, int] = dict.fromkeys(self._counts, 0)

    # --- connect + handshake ---------------------------------------------------------
    def connect(self, timeout: float = config.CONNECT_TIMEOUT) -> dict[str, Any]:
        """First connection: HELLO -> WELCOME. Returns the WELCOME data.

        Raises OSError (unreachable/refused/timeout), ServerRejected or ProtocolError.
        """
        conn, welcome = self._open(resume=False, timeout=timeout)
        self._start_link(conn, welcome)
        return welcome

    def _open(self, resume: bool, timeout: float) -> tuple[Connection, dict[str, Any]]:
        """Open a TCP connection and do the HELLO or RESUME handshake."""
        self.log.info("CONNECT to %s:%d as %r (%s)", self.host, self.port, self.name, "RESUME" if resume else "HELLO")
        sock = socket.create_connection((self.host, self.port), timeout=timeout)  # DNS + TCP 3-way handshake, max `timeout` s
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # don't delay small INPUT frames (Nagle off)
        conn = Connection(sock)  # new connection = new sequence numbers starting at 1
        try:
            if resume:
                conn.send("RESUME", {"session_token": self.session_token, "version": config.PROTOCOL_VERSION})
                self.log.info("SEND RESUME token=%s...", (self.session_token or "")[:4])
            else:
                hello = {"name": self.name, "version": config.PROTOCOL_VERSION}
                if self.bot:
                    hello["bot"] = True
                conn.send("HELLO", hello)
                self.log.info("SEND HELLO name=%r version=%d%s", self.name, config.PROTOCOL_VERSION,
                              " bot" if self.bot else "")
            reply = conn.recv()  # wait (up to `timeout`) for WELCOME or REJECT
        except (OSError, ProtocolError):
            conn.close()
            raise
        if reply["type"] == "REJECT":
            reason = str(reply["data"].get("reason", "unknown"))
            self.log.warning("REJECTED by server: %s", reason)
            conn.close()
            raise ServerRejected(reason)
        if reply["type"] != "WELCOME":
            conn.close()
            raise ProtocolError(f"expected WELCOME, got {reply['type']}")
        sock.settimeout(None)  # blocking reads from now on; the heartbeat thread detects a dead server
        return conn, reply["data"]

    def _start_link(self, conn: Connection, welcome: dict[str, Any]) -> None:
        self.welcome = welcome
        self.player_id = welcome.get("player_id")          # v9: None until we are in a room
        self.session_token = welcome.get("session_token")
        self.room_code = welcome.get("room_code")          # v9: set again after a RESUME
        if isinstance(welcome.get("name"), str):
            self.name = welcome["name"]
        self.log.info("WELCOME player_id=%s name=%r map=%s phase=%s room=%s resumed=%s", self.player_id,
                      self.name, welcome.get("map_id"), welcome.get("phase"), self.room_code,
                      welcome.get("resumed"))
        link = _Link(self, conn)
        self._link = link
        self.connected, self.reconnecting = True, False
        link.start()

    # --- API for the game loop -------------------------------------------------------
    def send_input(self, dx: float, dy: float, aim_angle: float = 0.0, sneak: bool = False,
                   torch: bool = True) -> None:
        """Queue an INPUT (droppable: the next one replaces it anyway). v17: ``torch`` = L on/off."""
        link = self._link
        if link is None or link.dead.is_set():
            return
        data = {"dx": dx, "dy": dy, "aim_angle": aim_angle, "sneak": sneak, "torch": bool(torch)}
        self._count("inputs" if link.out.put_droppable(("INPUT", data)) else "dropped_inputs")

    def send_ready(self, ready: bool) -> bool:
        """Queue a READY toggle (critical). False if not connected right now."""
        return self._send_critical("READY", {"ready": ready})

    def send_action(self, kind: str, target: str | None = None, **extra: Any) -> int | None:
        """Queue an ACTION; returns its action_id (the server answers ACK/NACK with it), or None if offline.

        ``extra`` adds fields such as ``t`` for a breath answer (PROTOCOL.md "Hold your breath").
        """
        self._action_id += 1
        data: dict[str, Any] = {"action_id": self._action_id, "kind": kind}
        if target is not None:
            data["target"] = target
        data.update(extra)
        return self._action_id if self._send_critical("ACTION", data) else None

    # --- rooms (v9) ---------------------------------------------------------------------
    def create_room(self, name: str | None = None) -> bool:
        """CREATE_ROOM (v20: with the room's ``name``): answered by ROOM_JOINED (we are the host) or ROOM_ERROR."""
        self._room_answer.clear()
        self.room_error = None
        return self._send_critical("CREATE_ROOM", {"name": name} if name else {})

    def join_room(self, code: int) -> bool:
        """JOIN_ROOM with a 3-digit code: answered by ROOM_JOINED or ROOM_ERROR."""
        self._room_answer.clear()
        self.room_error = None
        return self._send_critical("JOIN_ROOM", {"code": code})

    def leave_room(self) -> bool:
        """LEAVE_ROOM: back to the menu on the same connection (answered by ROOM_LEFT)."""
        return self._send_critical("LEAVE_ROOM", {})

    def wait_for_room(self, timeout: float = 5.0) -> int:
        """Block until the last create/join is answered: the room code, or RoomRefused / TimeoutError.
        Reads the reader thread's record, so nothing is taken out of ``inbound``."""
        if not self._room_answer.wait(timeout):
            raise TimeoutError("no answer to CREATE_ROOM / JOIN_ROOM")
        if self.room_error is not None:
            raise RoomRefused(self.room_error)
        assert self.room_code is not None
        return self.room_code

    def send_start(self) -> int | None:
        """Host only (v9): start the countdown; answered by ACK/NACK with ``kind: "start"``."""
        self._action_id += 1
        return self._action_id if self._send_critical("START", {"action_id": self._action_id}) else None

    def send_lobby_settings(self, duration_s: int, floors: int | None = None, map_name: str | None = None,
                            hunter_count: int | None = None, hunter_mode: str | None = None,
                            hunters: list[str] | None = None) -> int | None:
        """Host only (v6): ask for new lobby settings; answered by ACK/NACK with ``kind: "lobby_settings"``.
        v10: ``floors`` (1-3) changes the building size; v12: ``map_name`` ("house"/"maze") the map;
        v16: ``hunter_count`` (1-3), ``hunter_mode`` ("random"/"host") and ``hunters`` (the picked names).
        None leaves a field as it is."""
        self._action_id += 1  # same id counter as ACTION, so every ACK/NACK id is unique
        data: dict[str, Any] = {"action_id": self._action_id, "duration_s": int(duration_s)}
        if floors is not None:
            data["floors"] = int(floors)
        if map_name is not None:
            data["map"] = map_name
        if hunter_count is not None:
            data["hunter_count"] = hunter_count
        if hunter_mode is not None:
            data["hunter_mode"] = hunter_mode
        if hunters is not None:
            data["hunters"] = list(hunters)
        return self._action_id if self._send_critical("LOBBY_SETTINGS", data) else None

    def _send_critical(self, msg_type: str, data: dict[str, Any]) -> bool:
        link = self._link
        if link is None or link.dead.is_set():
            self.log.info("NOT SENT %s %s: not connected", msg_type, data)
            return False
        self.log.info("SEND %s %s", msg_type, data)
        if not link.out.put_critical((msg_type, data)):
            link.fail("send queue overflow")
            return False
        return True

    def close(self, reason: str = "quit") -> bool:
        """Graceful leave: send BYE and close. No reconnect after this.

        Closing a socket that still has unread data (STATE keeps arriving 20 times a second) makes
        Windows *reset* the connection, and a reset can throw away a BYE that hasn't reached the
        server's program yet. So: the writer sends BYE and half-closes (``SHUT_WR``, a FIN after the
        BYE); the reader keeps emptying the socket until the server, having read the BYE, closes its
        side; only then is the socket closed. Never waits longer than ``BYE_TIMEOUT`` in total.
        Returns True if the server confirmed (closed its side after our BYE).
        """
        if self._closed.is_set():
            return False
        self._closed.set()                 # from now on a lost link starts no reconnect (_link_lost)
        link = self._link
        confirmed = False
        if link is not None and not link.dead.is_set():
            self.log.info("SEND BYE reason=%r", reason)
            link.closing.set()
            deadline = time.monotonic() + BYE_TIMEOUT
            if link.out.put_critical(("BYE", {"reason": reason})) and link.out.put_critical(CLOSE_AFTER_FLUSH):
                link.writer_done.wait(max(0.0, deadline - time.monotonic()))
                if link.bye_sent.is_set():
                    link.reader_done.wait(max(0.0, deadline - time.monotonic()))
                    confirmed = link.server_closed.is_set()
            if confirmed:
                self.log.info("BYE confirmed: the server closed the connection")
            else:
                self.log.warning("BYE not confirmed within %.1f s (%s): closing anyway", BYE_TIMEOUT,
                                 "sent" if link.bye_sent.is_set() else "not sent")
            link.dead.set()
            link.conn.close()              # wakes any thread still blocked on the socket
        self.connected = False
        self.log.info("CLOSED: left (%s)", reason)
        return confirmed

    # --- test hooks (bots / chaos) -----------------------------------------------------
    def freeze(self) -> None:
        """Stop all network activity without closing the socket (a hung laptop). No recovery."""
        self.log.warning("FREEZE: simulating a hung client (no more sends/reads)")
        self.auto_reconnect = False
        if self._link is not None:
            self._link.frozen.set()

    def simulate_outage(self, seconds: float, silent: bool = False) -> None:
        """Chaos: lose the connection for ``seconds``, then reconnect with RESUME.

        silent=False: the socket is closed at once (the server notices immediately).
        silent=True:  the link goes quiet first (like Wi-Fi dropping) and is abandoned
                      after ``seconds``; if that is > 8 s the server times it out.
        """
        link = self._link
        if link is None or link.dead.is_set():
            return
        self.log.warning("OUTAGE: simulating %s connection loss for %.1f s", "silent" if silent else "hard", seconds)
        self._offline_until = time.monotonic() + seconds
        if silent:
            link.frozen.set()
            threading.Timer(seconds, link.fail, args=("simulated silent outage",)).start()
        else:
            link.fail("simulated outage")

    # --- link events (called from link threads) -------------------------------------------
    def _on_message(self, link: _Link, msg: dict[str, Any]) -> None:
        """Handle heartbeat messages here; hand the rest to the game loop."""
        msg_type, data = msg["type"], msg["data"]
        self._count("msgs_in")
        if msg_type not in QUIET_TYPES:
            self.log.info("RECV %s %s", msg_type, data)
        if msg_type == "PING":
            link.out.put_critical(("PONG", {"t": data.get("t")}))  # echo so the server can measure RTT
        elif msg_type == "PONG":
            t = data.get("t")
            if isinstance(t, (int, float)) and not isinstance(t, bool):
                self.rtt_ms = max(0.0, (time.time() - t) * 1000.0)
        elif msg_type == "BYE":
            link.fail(f"server said BYE: {data.get('reason', '')}", server_bye=True)
        elif msg_type in ("ROOM_JOINED", "ROOM_ERROR", "ROOM_LEFT"):
            self._on_room_message(msg_type, data)
            self.inbound.put(msg)
        elif msg_type == "STATE":
            if self.inbound.qsize() >= config.INBOUND_STATE_LIMIT:
                self._count("dropped_states")  # game loop is behind; skip this snapshot
                return
            self._count("states")
            self.inbound.put(msg)
        else:
            self.inbound.put(msg)

    def _on_room_message(self, msg_type: str, data: dict[str, Any]) -> None:
        """Remember which room we are in (reader thread), then wake ``wait_for_room``."""
        if msg_type == "ROOM_JOINED":
            self.room_code, self.player_id = data.get("code"), data.get("player_id")
            self.room_name = str(data.get("room_name") or f"Room {self.room_code}")   # v20
            self.session_token = data.get("session_token")
            if isinstance(data.get("name"), str):   # the server may have numbered it (Sam -> Sam2)
                self.name = data["name"]
            self.room_error = None
            self._room_answer.set()
        elif msg_type == "ROOM_ERROR":
            self.room_error = str(data.get("reason", "refused"))
            self._room_answer.set()
        else:  # ROOM_LEFT: back in the menu
            self.room_code = self.player_id = self.session_token = None

    def _link_lost(self, link: _Link, reason: str, server_bye: bool) -> None:
        if link is not self._link or self._closed.is_set():
            return  # an old link, or we are quitting anyway
        self.connected = False
        if server_bye or not self.auto_reconnect:
            self.log.warning("DISCONNECTED: %s", reason)
            self.inbound.put({"type": DISCONNECTED, "data": {"reason": reason}})
            return
        self.log.warning("CONNECTION LOST: %s -> reconnecting (up to %.0f s)", reason, config.RESUME_WINDOW)
        self.reconnecting = True
        self.inbound.put({"type": RECONNECTING, "data": {"reason": reason}})
        threading.Thread(target=self._reconnect_loop, name=f"reconnect-{self.name}", daemon=True).start()

    def _reconnect_loop(self) -> None:
        """Retry with backoff 1, 2, 4, 4... s until RESUME (or a fresh HELLO) works or 30 s pass."""
        lost_at = time.monotonic()
        deadline = lost_at + config.RESUME_WINDOW
        attempt = 0
        while not self._closed.is_set():
            delay = config.RECONNECT_BACKOFF[min(attempt, len(config.RECONNECT_BACKOFF) - 1)]
            wake = max(time.monotonic() + delay, self._offline_until)
            if wake > deadline:
                break
            if self._closed.wait(wake - time.monotonic()):
                return
            attempt += 1
            self.log.info("RECONNECT attempt %d (%.1f s after loss)", attempt, time.monotonic() - lost_at)
            rejoin = None
            try:
                try:
                    conn, welcome = self._open(resume=True, timeout=2.0)
                except ServerRejected as exc:
                    if "session" not in exc.reason:
                        raise
                    rejoin = self.room_code  # v9: then JOIN_ROOM the room we were in
                    self.log.info("session gone on the server: joining again with HELLO%s",
                                  f", then room {rejoin}" if rejoin else "")
                    conn, welcome = self._open(resume=False, timeout=2.0)
            except (OSError, ProtocolError, ServerRejected) as exc:
                self.log.warning("RECONNECT attempt %d failed: %s", attempt, exc)
                continue
            if self._closed.is_set():
                conn.close()
                return
            self.reconnects += 1
            self._start_link(conn, welcome)
            if rejoin is not None:
                self.join_room(rejoin)  # the answer (ROOM_JOINED / ROOM_ERROR) arrives in inbound
            self.log.info("RECONNECTED after %.1f s (%d attempts, resumed=%s)", time.monotonic() - lost_at,
                          attempt, welcome.get("resumed"))
            self.inbound.put({"type": RECONNECTED, "data": {"resumed": welcome.get("resumed"),
                                                            "player_id": self.player_id}})
            return
        self.reconnecting = False
        self.log.warning("DISCONNECTED: could not reconnect within %.0f s", config.RESUME_WINDOW)
        self.inbound.put({"type": DISCONNECTED, "data": {"reason": "could not reconnect within 30 s"}})

    # --- stats ------------------------------------------------------------------------------
    def _count(self, key: str) -> None:
        with self._stats_lock:
            self._counts[key] += 1
            if key in self.totals:
                self.totals[key] += 1

    def _tick_stats(self) -> None:
        """Called about once a second: update per-second rates, log STATS every 5 s."""
        now = time.monotonic()
        with self._stats_lock:
            elapsed = max(now - self._last_rate, 1e-6)
            for key in self.rates:
                self.rates[key] = self._counts[key] / elapsed
            for key, value in self._counts.items():
                self._window[key] += value
            self._counts = dict.fromkeys(self._counts, 0)
            self._last_rate = now
            if now < self._next_stats_log:
                return
            w, self._window = self._window, dict.fromkeys(self._window, 0)
            self._next_stats_log = now + config.STATS_INTERVAL
        span = config.STATS_INTERVAL
        rtt = f"{self.rtt_ms:.1f} ms" if self.rtt_ms is not None else "n/a"
        self.log.info("STATS rtt=%s states/s=%.1f inputs/s=%.1f msgs_in/s=%.1f msgs_out/s=%.1f "
                      "dropped_inputs=%d dropped_states=%d reconnects=%d", rtt, w["states"] / span,
                      w["inputs"] / span, w["msgs_in"] / span, w["msgs_out"] / span,
                      w["dropped_inputs"], w["dropped_states"], self.reconnects)
