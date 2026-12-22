"""Escape the Hunter TCP server (networking only; rules live in game_state.py).

Threads:
  * main thread     - accept loop: waits for new TCP connections.
  * game-loop       - 20 Hz: moves players, queues STATE for every client,
                      sends heartbeat PINGs, drops silent clients, logs STATS.
  * reader (per client) - blocking recv loop: HELLO/RESUME handshake, then
                      INPUT/ACTION/READY/PING/PONG/BYE (answers ACTION with ACK/NACK).
  * writer (per client) - drains that client's bounded SendQueue onto the socket.
  * find-room       - v21: answers FIND_ROOM <code> queries on UDP 5557 (server/discovery.py).
  * admin-console   - reads /commands from stdin (server/admin.py).

A slow client only blocks its own writer thread; its queue then fills up and
its STATE snapshots are dropped, while the game loop and other clients carry on.
A client whose connection breaks mid-round keeps its slot for 30 s and can
come back with RESUME + its session token.

Local network only (v20): connections from anything but a private LAN address or this PC are
closed right after accept(). The game itself runs this same server for the player who creates a room
(client/hosting.py, ``open`` + ``serve_forever`` on a background thread, ``close_rooms`` + ``stop``).

Rooms (v9): after HELLO a client is in the *menu*. CREATE_ROOM / JOIN_ROOM put it into a
``Room`` (a 3-digit code + its own GameState); every room is a separate game, all ticked by the
one game loop. LOBBY/STATE/EVENT/ACK only go to players of the same room.

Run:  python -m server.server --host 0.0.0.0 --port 5555
"""
from __future__ import annotations

import argparse
import itertools
import random
import signal
import socket
import threading
import time
from dataclasses import dataclass
from typing import Any

from common import config
from common.logger import get_logger, setup_logging
from common.findroom import pick_room_code, valid_code
from common.netinfo import get_lan_ips, is_lan_address
from common.names import RULE_TEXT, clean_name, clean_room_name, unique_name
from common.protocol import Connection, ConnectionClosed, ProtocolError
from common.send_queue import CLOSE_AFTER_FLUSH, SendQueue
from server.admin import AdminConsole
from server.discovery import FindRoomResponder
from server.game_state import ROUND, GameState, Outgoing
from server.ratelimit import RateLimiter

log = get_logger("SERVER")

QUIET_TYPES = frozenset({"STATE", "INPUT", "PING", "PONG"})  # summarised in STATS, not logged one by one
TOTAL_MSG_LIMIT = 200  # any client sending more messages than this per second is being abusive
ROOM_MESSAGES = frozenset({"INPUT", "ACTION", "READY", "START", "LOBBY_SETTINGS"})  # need a room (v9)


@dataclass
class Room:
    """One game room (v9): its code and its own rules engine; v20: its name."""

    code: int
    game: GameState
    created_by: str
    name: str = ""


class Stats:
    """Thread-safe counters reset every STATS interval."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, int] = {}
        self.totals: dict[str, int] = {}

    def incr(self, key: str, n: int = 1) -> None:
        """Add ``n`` to counter ``key`` (and to its running total)."""
        with self._lock:
            self._counts[key] = self._counts.get(key, 0) + n
            self.totals[key] = self.totals.get(key, 0) + n

    def take(self) -> dict[str, int]:
        """Return the counters of this interval and reset them to zero."""
        with self._lock:
            counts, self._counts = self._counts, {}
            return counts


def _short_token(token: str) -> str:
    """Never log a full session token (it is a password for the player)."""
    return token[:4] + "..." if token else "-"


class ClientHandler:
    """One TCP connection: its socket, reader/writer threads and send queue."""

    def __init__(self, server: "GameServer", sock: socket.socket, addr: tuple[str, int]) -> None:
        self.server = server
        self.sock = sock
        self.addr = f"{addr[0]}:{addr[1]}"
        self.conn = Connection(sock)
        self.queue = SendQueue(config.SEND_QUEUE_SIZE, config.STATE_QUEUE_LIMIT)
        self.player_id: int | None = None      # set while in a room (v9)
        self.name = "?"                        # name in the room (maybe numbered), else the HELLO name
        self.hello_name = "?"                  # v9: the cleaned HELLO name, used for every room joined
        self.bot = False                       # v12: HELLO.bot (test bots are never warped)
        self.room: Room | None = None          # v9: None = in the menu
        self.last_seen = time.monotonic()      # updated on every received message
        self.last_ping_sent = time.monotonic()
        self.rtt_ms: float | None = None
        self.dropped_states = 0                # STATE snapshots dropped for this client
        self.closed = threading.Event()
        self._close_lock = threading.Lock()
        self._close_reason = ""
        self._close_graceful = True
        self.input_limiter = RateLimiter(config.INPUT_RATE_LIMIT)
        self.action_limiter = RateLimiter(config.ACTION_RATE_LIMIT)
        self.total_limiter = RateLimiter(TOTAL_MSG_LIMIT)
        self.reader = threading.Thread(target=self._reader_loop, name=f"reader-{self.addr}", daemon=True)
        self.writer = threading.Thread(target=self._writer_loop, name=f"writer-{self.addr}", daemon=True)

    @property
    def label(self) -> str:
        """Short id for log lines, e.g. ``Alice#3@192.168.0.12:51234`` (``Alice@...`` in the menu)."""
        if self.player_id is None:
            return self.addr if self.hello_name == "?" else f"{self.hello_name}@{self.addr}"
        return f"{self.name}#{self.player_id}@{self.addr}"

    def start(self) -> None:
        """Start the reader thread (the writer starts after a successful handshake)."""
        self.reader.start()

    # --- sending (called from any thread, never blocks) --------------------------
    def send_critical(self, msg_type: str, data: dict[str, Any]) -> None:
        """Queue a message that must arrive; disconnect the client if its queue is full."""
        if self.closed.is_set():
            return
        if not self.queue.put_critical((msg_type, data)):
            log.error("SEND QUEUE FULL %s: client too slow, disconnecting", self.label)
            self.close("send queue overflow")

    def send_state(self, data: dict[str, Any]) -> None:
        """Queue a STATE snapshot; dropped (and counted) if the client is lagging."""
        if self.closed.is_set():
            return
        data["net"] = {"dropped_snapshots": self.dropped_states}  # for the client's F3 HUD
        if not self.queue.put_droppable(("STATE", data)):
            self.dropped_states += 1
            self.server.stats.incr("dropped_states")

    # --- reader thread ----------------------------------------------------------
    def _reader_loop(self) -> None:
        """Handshake, then receive messages until the connection ends."""
        try:
            if not self._handshake():
                return
            while not self.closed.is_set():
                msg = self.conn.recv()  # blocks until one full frame arrived (no timeout after HELLO)
                self.last_seen = time.monotonic()  # any message proves the client is alive
                self._dispatch(msg)
        except ConnectionClosed:
            self.close("connection closed by client", graceful=False)
        except ProtocolError as exc:
            log.warning("PROTOCOL ERROR from %s: %s", self.label, exc)
            self.close(f"protocol error: {exc}", graceful=False)
        except OSError as exc:  # e.g. connection reset (laptop crashed / Wi-Fi lost)
            self.close(f"connection lost ({exc.__class__.__name__})", graceful=False)

    def _handshake(self) -> bool:
        """Wait for HELLO or RESUME, answer WELCOME or REJECT. True if the client is in."""
        self.sock.settimeout(config.HELLO_TIMEOUT)  # recv raises socket.timeout after 5 s of silence
        try:
            msg = self.conn.recv()  # the first message must be HELLO or RESUME
        except socket.timeout:
            log.warning("HELLO TIMEOUT %s: no HELLO within %.0f s, closing", self.addr, config.HELLO_TIMEOUT)
            self.close("hello timeout")
            return False
        msg_type, data = msg["type"], msg["data"]
        if msg_type == "ROOM_QUERY":             # v21: a joiner's TCP scan asking for a room code
            self._answer_room_query(data)
            return False
        if msg_type not in ("HELLO", "RESUME"):
            self._reject(f"expected HELLO or RESUME, got {msg_type}")
            return False
        if data.get("version") != config.PROTOCOL_VERSION:
            self._reject(f"version mismatch (server {config.PROTOCOL_VERSION}, client {data.get('version')})")
            return False
        if msg_type == "RESUME":
            token = data.get("session_token")
            log.info("RESUME from %s token=%s", self.addr, _short_token(token if isinstance(token, str) else ""))
            reason = self.server.resume(self, token if isinstance(token, str) else "")
        else:
            self.bot = data.get("bot") is True
            log.info("HELLO from %s name=%r version=%r%s", self.addr, data.get("name"), data.get("version"),
                     " (bot)" if self.bot else "")
            name = clean_name(data.get("name"))   # same rule as the client's name screen
            if name is None:
                self._reject(f"bad name ({RULE_TEXT}; not 'random')")
                return False
            reason = self.server.register(self, name)
        if reason:
            self._reject(reason)
            return False
        self.sock.settimeout(None)  # back to blocking reads; liveness is checked by the game loop
        self.writer.start()        # from now on, all sends go through the queue + writer thread
        log.info("WELCOME %s (%s, players online: %d)", self.label,
                 f"resumed in room {self.room.code}" if self.room else "in the menu", self.server.client_count())
        return True

    def _answer_room_query(self, data: dict[str, Any]) -> None:
        """ROOM_QUERY {code, version} -> ROOM_ANSWER {code, found, version}, then close (v21)."""
        code, version = data.get("code"), data.get("version")
        found = valid_code(code) and version == config.PROTOCOL_VERSION and self.server.has_room(code)
        log.info("ROOM_QUERY %s from %s (v%s) -> %s", code, self.addr, version, "found" if found else "not here")
        try:
            self.conn.send("ROOM_ANSWER", {"code": code if valid_code(code) else None, "found": found,
                                           "version": config.PROTOCOL_VERSION})
        except OSError:
            pass                                 # the scanner already gave up
        self.close("room query answered")

    def _reject(self, reason: str) -> None:
        """Send REJECT directly (no writer thread yet) and close the socket."""
        log.warning("REJECT %s: %s", self.addr, reason)
        try:
            self.conn.send("REJECT", {"reason": reason})  # small message, goes straight to the socket
        except OSError:
            pass  # client already gone; nothing to tell it
        self.close(f"rejected: {reason}")

    def _dispatch(self, msg: dict[str, Any]) -> None:
        """Handle one message from a joined client."""
        msg_type, data = msg["type"], msg["data"]
        now = time.monotonic()
        if not self.total_limiter.allow(now):  # flood protection for every message type
            if self.total_limiter.first_violation():
                log.warning("RATE LIMIT %s: more than %d messages/s, ignoring extra", self.label, TOTAL_MSG_LIMIT)
            self.server.stats.incr("rate_limited")
            return
        if msg_type not in QUIET_TYPES:
            log.info("RECV %s from %s %s", msg_type, self.label, data)
        if msg_type in ROOM_MESSAGES and self.room is None:  # v9: in the menu there is no game to act in
            log.warning("IGNORED %s from %s: not in a room", msg_type, self.label)
            return
        if msg_type == "CREATE_ROOM":
            self.server.create_room(self, data.get("name"))   # v20: optional room name
        elif msg_type == "JOIN_ROOM":
            self.server.join_room(self, data.get("code"))
        elif msg_type == "LEAVE_ROOM":
            self.server.leave_room(self)
        elif msg_type == "START":  # v9: host only; ACK/NACK + rate limit like an ACTION
            self._handle_action(data, now, kind="start")
        elif msg_type == "INPUT":
            self._handle_input(data, now)
        elif msg_type == "ACTION":
            self._handle_action(data, now)
        elif msg_type == "LOBBY_SETTINGS":  # v6: host only; same ACK/NACK + rate limit as an ACTION
            self._handle_action(data, now, kind="lobby_settings")
        elif msg_type == "PING":
            self.send_critical("PONG", {"t": data.get("t")})  # echo the client's timestamp
        elif msg_type == "PONG":
            t = data.get("t")
            if isinstance(t, (int, float)) and not isinstance(t, bool):
                self.rtt_ms = max(0.0, (time.time() - t) * 1000.0)  # our own clock both times
                log.debug("RTT %s %.1f ms", self.label, self.rtt_ms)
        elif msg_type == "READY":
            ready = data.get("ready")
            if not isinstance(ready, bool):
                log.warning("INVALID READY from %s: %s", self.label, data)
            elif not self.room.game.set_ready(self.player_id, ready):
                log.info("READY ignored from %s: round in progress", self.label)
        elif msg_type == "BYE":
            self.close(f"bye ({data.get('reason', 'no reason')})", graceful=True)
        else:
            log.warning("IGNORED %s from %s (not a client message)", msg_type, self.label)

    def _handle_input(self, data: dict[str, Any], now: float) -> None:
        """Rate-limit and validate INPUT, then hand it to the rules engine."""
        if not self.input_limiter.allow(now):
            if self.input_limiter.first_violation():
                log.warning("RATE LIMIT %s: more than %d INPUT/s, ignoring extra", self.label,
                            config.INPUT_RATE_LIMIT)
            self.server.stats.incr("rate_limited")
            return
        self.server.stats.incr("inputs")
        room = self.room
        if room is None or self.player_id is None or not room.game.set_input(self.player_id, data):
            log.warning("INVALID INPUT from %s: %s", self.label, data)

    def _handle_action(self, data: dict[str, Any], now: float, kind: str | None = None) -> None:
        """Rate-limit an ACTION (or LOBBY_SETTINGS / START, ``kind="lobby_settings"`` / ``"start"``),
        let the room's rules engine judge it, answer ACK or NACK."""
        action_id = data.get("action_id")
        special = kind
        if special is None:
            kind = data.get("kind")
        if not isinstance(action_id, int) or isinstance(action_id, bool) or action_id < 1:
            log.warning("INVALID ACTION from %s (no valid action_id, can't answer): %s", self.label, data)
            return
        count = self.action_limiter.hit(now)
        if count > config.ACTION_DROP_LIMIT:  # flooding: don't even answer
            if count == config.ACTION_DROP_LIMIT + 1:
                log.warning("RATE LIMIT %s: more than %d ACTION/s, dropping silently", self.label,
                            config.ACTION_DROP_LIMIT)
            self.server.stats.incr("rate_limited")
            return
        if count > config.ACTION_RATE_LIMIT:
            if self.action_limiter.first_violation():
                log.warning("RATE LIMIT %s: more than %d ACTION/s, answering NACK", self.label,
                            config.ACTION_RATE_LIMIT)
            self.server.stats.incr("rate_limited")
            ok, text = False, "rate limited"
        elif self.room is None or self.player_id is None:  # left the room meanwhile
            ok, text = False, "not in a room"
        elif special == "lobby_settings":
            ok, text = self.room.game.set_lobby_settings(self.player_id, data, now)
        elif special == "start":
            ok, text = self.room.game.start_game(self.player_id, now)
        else:
            ok, text = self.room.game.handle_action(self.player_id, data)
        if ok:
            self.send_critical("ACK", {"action_id": action_id, "kind": kind, "detail": text})
        else:
            self.send_critical("NACK", {"action_id": action_id, "kind": kind, "reason": text})
        self.server.stats.incr("acks" if ok else "nacks")

    # --- writer thread ------------------------------------------------------------
    def _writer_loop(self) -> None:
        """Send queued messages one by one. Only this thread blocks on a slow client."""
        try:
            while not self.closed.is_set():
                item = self.queue.get(timeout=0.25)  # wake up regularly to notice close()
                if item is None:
                    continue
                if item is CLOSE_AFTER_FLUSH:  # everything before it has been sent
                    self.close(self._close_reason or "server shutdown", graceful=self._close_graceful)
                    return
                msg_type, data = item
                self.conn.send(msg_type, data)  # sendall; blocks if the client's TCP window is full
                if msg_type == "STATE":
                    self.server.stats.incr("states_sent")
                elif msg_type not in QUIET_TYPES:
                    log.info("SEND %s to %s %s", msg_type, self.label, data)
        except OSError as exc:  # broken pipe / reset: the client is gone
            self.close(f"send failed ({exc.__class__.__name__})", graceful=False)

    def close_after_flush(self, reason: str, bye: bool = True) -> None:
        """Graceful close: optionally queue BYE, let the writer send it, then close."""
        self._close_reason, self._close_graceful = reason, True
        if bye:
            self.send_critical("BYE", {"reason": reason})
        if self.writer.is_alive():
            if not self.queue.put_critical(CLOSE_AFTER_FLUSH):
                self.close(reason)
        else:
            self.close(reason)

    # --- teardown ----------------------------------------------------------------
    def close(self, reason: str, graceful: bool = True) -> None:
        """Close the socket once and tell the server (idempotent, any thread).

        ``graceful`` = the player meant to leave (BYE, kick, shutdown): no slot is kept.
        Otherwise the connection was *lost* and the player may RESUME.
        """
        with self._close_lock:
            if self.closed.is_set():
                return
            self.closed.set()
        self.conn.close()  # shutdown() also unblocks our reader/writer threads
        self.server.on_client_closed(self, reason, graceful)


class GameServer:
    """Owns the listening socket, all ClientHandlers, the rooms and the game-loop thread."""

    def __init__(self, host: str, port: int, round_duration: float = config.ROUND_DURATION,
                 head_start: float = config.HEAD_START, name: str | None = None,
                 find_port: int | None = config.FIND_PORT) -> None:
        self.host = host
        self.port = port
        self.name = name or socket.gethostname()
        self.round_duration = round_duration         # defaults for every new room
        self.head_start = head_start
        self.rooms: dict[int, Room] = {}             # v9: room code -> Room
        self.rng = random.Random()                   # picks free room codes
        self._ids = itertools.count(1)               # player ids, unique across all rooms
        self.stats = Stats()
        self.handlers: set[ClientHandler] = set()    # every connection past the handshake (menu or room)
        self.clients: dict[int, ClientHandler] = {}  # player_id -> live handler (players in a room)
        self.ready = threading.Event()               # set once listening (used by tests)
        self.tick_rate = 0.0                         # measured ticks per second
        self._lock = threading.Lock()
        self._running = threading.Event()
        self._listener: socket.socket | None = None
        self._finder = FindRoomResponder(self.has_room, lambda: self.port, find_port) \
            if find_port is not None else None      # v21: answers "who has room 482?" on UDP

    # --- handshake -------------------------------------------------------------------
    def register(self, handler: ClientHandler, name: str) -> str | None:
        """A valid HELLO: the client is in the menu (no room yet). Returns a REJECT reason or None."""
        with self._lock:
            if len(self.handlers) >= config.MAX_CONNECTIONS:
                return f"server full ({config.MAX_CONNECTIONS} players)"
            handler.hello_name = handler.name = name
            handler.queue.put_critical(("WELCOME", self._welcome(handler, None, None)))
            self.handlers.add(handler)
        log.info("HELLO OK %s: in the menu", handler.label)
        return None

    def resume(self, handler: ClientHandler, token: str) -> str | None:
        """RESUME with a session token: reattach the client to its old player, in its old room."""
        old: ClientHandler | None = None
        with self._lock:
            found = next(((room, p) for room in self.rooms.values()
                          if (p := room.game.find_by_token(token)) is not None), None)
            if found is None:
                return "unknown or expired session"
            room, player = found
            old = self.clients.get(player.id)
            handler.player_id, handler.name, handler.hello_name, handler.room = player.id, player.name, player.name, room
            handler.bot = player.is_bot                # v12: a bot stays a bot over a RESUME
            handler.queue.put_critical(("WELCOME", self._welcome(handler, player, room)))
            self.clients[player.id] = handler  # from now on the old handler is not "current"
            self.handlers.add(handler)
        if old is not None and not old.closed.is_set():
            # The old connection still looks open (we hadn't noticed it died): replace it.
            log.warning("SUPERSEDED %s: old connection replaced by RESUME from %s", old.label, handler.addr)
            old.close("superseded by RESUME", graceful=False)
        room.game.resume_player(player.id)
        self.stats.incr("resumes")
        return None

    def _welcome(self, handler: ClientHandler, player: Any, room: Room | None) -> dict[str, Any]:
        """WELCOME: in the menu after HELLO (no player yet), or back in the room after RESUME."""
        return {"player_id": player.id if player else None, "name": player.name if player else handler.name,
                "session_token": player.session_token if player else None, "map_id": config.MAP_ID,
                "tick_rate": config.TICK_RATE, "phase": room.game.phase if room else "MENU",
                "resumed": player is not None, "resume_window": config.RESUME_WINDOW,
                "room_code": room.code if room else None}

    # --- rooms (v9) --------------------------------------------------------------------
    def create_room(self, handler: ClientHandler, name: Any = None) -> None:
        """CREATE_ROOM: a new room with a random free code; the creator joins it as host.
        v20: ``name`` is the room's name (missing or "" = "Room <code>")."""
        room_name = None if name in (None, "") else clean_room_name(name)
        with self._lock:
            if handler.room is not None:
                error = "already in a room"
            elif room_name is None and name not in (None, ""):
                error = "bad room name"
            else:
                code = pick_room_code(self.rooms, self.rng)   # random free 100-999 on this server
                error = None if code is not None else "no free room codes"
            if error is None:
                assert code is not None
                game = GameState(round_duration=self.round_duration, head_start=self.head_start,
                                 code=code, next_id=lambda: next(self._ids))
                room = Room(code, game, handler.hello_name, room_name or f"Room {code}")
                game.room_name = room.name
                self.rooms[code] = room
                log.info("ROOM %d %r created by %s (rooms open: %d)", code, room.name, handler.hello_name,
                         len(self.rooms))
                self._enter(handler, room, created=True)
        if error is not None:
            self._room_error(handler, "create", None, error)

    def join_room(self, handler: ClientHandler, code: Any) -> None:
        """JOIN_ROOM: checks the code, then joins (a taken name is numbered within the room)."""
        error, room = None, None
        if not isinstance(code, int) or isinstance(code, bool) or \
                not config.ROOM_CODE_MIN <= code <= config.ROOM_CODE_MAX:
            error = "bad code"
        else:
            with self._lock:
                room = self.rooms.get(code)
                if handler.room is not None:
                    error = "already in a room"
                elif room is None:
                    error = "room not found"
                else:
                    with room.game._lock:  # the phase can't change between the check and the join
                        if len(room.game.players) >= config.MAX_PLAYERS:
                            error = "room full"
                        elif room.game.phase == ROUND:
                            error = "game already started"
                        else:
                            self._enter(handler, room, created=False)
        if error is not None:
            self._room_error(handler, "join", code if isinstance(code, int) and not isinstance(code, bool) else None,
                             error)
        elif room is not None:
            self._room_event(room, {"kind": "join", "player_id": handler.player_id, "name": handler.name},
                             exclude=handler)

    def _enter(self, handler: ClientHandler, room: Room, created: bool) -> None:
        """Add the handler's player to ``room`` (caller holds ``self._lock``)."""
        asked = handler.hello_name
        name = unique_name(asked, room.game.names())  # includes players whose slot is held
        player = room.game.add_player(name, bot=handler.bot)
        handler.player_id, handler.name, handler.room = player.id, name, room
        # Queue ROOM_JOINED *before* the game loop can see this player, so it comes before any STATE.
        # (put_critical directly: send_critical could close the handler, which needs self._lock.)
        handler.queue.put_critical(("ROOM_JOINED", {"code": room.code, "room_name": room.name,
                                                    "player_id": player.id, "name": name,
                                                    "session_token": player.session_token,
                                                    "phase": room.game.phase, "created": created}))
        self.clients[player.id] = handler
        log.info("JOIN %s room %d at (%.0f, %.0f) token=%s%s%s", handler.label, room.code, player.x, player.y,
                 _short_token(player.session_token), f" (asked for {asked!r})" if name != asked else "",
                 " (bot)" if handler.bot else "")

    def _room_error(self, handler: ClientHandler, request: str, code: int | None, reason: str) -> None:
        log.info("ROOM ERROR %s %s from %s: %s", request, code if code is not None else "-", handler.label, reason)
        handler.send_critical("ROOM_ERROR", {"request": request, "code": code, "reason": reason})

    def leave_room(self, handler: ClientHandler) -> None:
        """LEAVE_ROOM: removed like a BYE (nothing held), back in the menu on the same connection."""
        with self._lock:
            room, pid = handler.room, handler.player_id
            if room is None or pid is None:
                room = None
            else:
                if self.clients.get(pid) is handler:
                    del self.clients[pid]
                handler.room, handler.player_id, handler.name = None, None, handler.hello_name
        if room is None:
            log.warning("IGNORED LEAVE_ROOM from %s: not in a room", handler.label)
            return
        room.game.remove_player(pid, reason="left room")
        handler.send_critical("ROOM_LEFT", {"code": room.code, "reason": "left"})
        log.info("LEAVE ROOM %d %s", room.code, handler.label)
        self._close_if_empty(room)

    def close_rooms(self, reason: str = "host left") -> int:
        """v20: the host is stopping the server. ROOM_CLOSED to everyone in every room (before the BYE
        that ``shutdown`` sends). Returns how many players were told."""
        told = 0
        for room in self._rooms():
            members = self._members(room)
            for handler in members.values():
                handler.send_critical("ROOM_CLOSED", {"code": room.code, "reason": reason})
            told += len(members)
            log.info("ROOM %d %r CLOSED: %s (%d players told)", room.code, room.name, reason, len(members))
        return told

    def _close_if_empty(self, room: Room) -> None:
        """Free the code once nobody is in the room (no connection, no held slot)."""
        with self._lock:
            if self.rooms.get(room.code) is room and not room.game.players:
                del self.rooms[room.code]
                log.info("ROOM %d closed (empty, rooms open: %d)", room.code, len(self.rooms))

    def room_for(self, code_text: str | None) -> tuple[Room | None, str]:
        """Admin helper: the room with this code, or the only room when no code is given."""
        with self._lock:
            rooms = dict(self.rooms)
        if not code_text:
            if len(rooms) == 1:
                return next(iter(rooms.values())), ""
            return None, "no rooms open" if not rooms else "several rooms are open: give the room code"
        if not code_text.isdigit() or int(code_text) not in rooms:
            return None, f"no room {code_text!r}"
        return rooms[int(code_text)], ""

    def on_client_closed(self, handler: ClientHandler, reason: str, graceful: bool) -> None:
        """Called exactly once per handler when its socket is closed."""
        with self._lock:
            known = handler in self.handlers
            self.handlers.discard(handler)
            room, pid = handler.room, handler.player_id
            current = pid is not None and self.clients.get(pid) is handler
            if current:
                del self.clients[pid]
        if room is None or pid is None:
            if known:
                log.info("LEAVE %s from the menu: %s (players online: %d)", handler.label, reason, self.client_count())
            else:
                log.info("DISCONNECT %s before joining: %s", handler.addr, reason)
            return
        if not current:  # superseded by a RESUME: the player lives on with the new connection
            log.info("CLOSED old connection %s: %s", handler.label, reason)
            return
        short = reason.split(" (")[0]
        if graceful:
            room.game.remove_player(pid, reason=short)
            log.info("LEAVE %s room %d: %s (players online: %d)", handler.label, room.code, reason,
                     self.client_count())
        elif room.game.disconnect_player(pid, reason=short):
            self.stats.incr("connections_lost")
            log.warning("CONNECTION LOST %s room %d: %s -> slot held %.0f s for RESUME", handler.label,
                        room.code, reason, config.RESUME_WINDOW)
        else:
            log.info("LEAVE %s room %d: %s (not in a round, nothing to resume; players online: %d)",
                     handler.label, room.code, reason, self.client_count())
        self._close_if_empty(room)

    def kick(self, name: str, code_text: str | None = None) -> str:
        """Admin /kick: BYE + remove; no slot is kept, so the client won't come back as this player."""
        with self._lock:
            rooms = [r for r in self.rooms.values() if code_text is None or str(r.code) == code_text]
        found = [(r, p) for r in rooms if (p := r.game.find_by_name(name)) is not None]
        if not found:
            return f"no player named {name!r}"
        if len(found) > 1:
            return f"{name!r} is in rooms {', '.join(str(r.code) for r, _ in found)}: use /kick <code> <name>"
        room, player = found[0]
        with self._lock:
            handler = self.clients.get(player.id)
        if handler is not None:
            log.info("KICK %s room %d", handler.label, room.code)
            handler.close_after_flush("kicked by admin")
        else:  # only a held slot: just drop it
            room.game.remove_player(player.id, reason="kicked")
            self._close_if_empty(room)
        return f"kicked {player.name} from room {room.code}"

    def client_count(self) -> int:
        """Number of live connections past the handshake (menu and rooms)."""
        with self._lock:
            return len(self.handlers)

    def _handlers(self) -> list[ClientHandler]:
        """Snapshot of live handlers (so we never send while holding the lock)."""
        with self._lock:
            return list(self.handlers)

    def _rooms(self) -> list[Room]:
        with self._lock:
            return list(self.rooms.values())

    def _members(self, room: Room) -> dict[int, ClientHandler]:
        """Live handlers of the players in ``room``."""
        with self._lock:
            return {pid: h for pid in list(room.game.players) if (h := self.clients.get(pid)) is not None}

    def _room_event(self, room: Room, data: dict[str, Any], exclude: ClientHandler | None = None) -> None:
        """Queue an EVENT for every player of one room (critical, never dropped)."""
        for handler in self._members(room).values():
            if handler is not exclude:
                handler.send_critical("EVENT", data)

    def has_room(self, code: int) -> bool:
        """v21: is room ``code`` open here? (FIND_ROOM over UDP and ROOM_QUERY over TCP ask this.)"""
        with self._lock:
            return code in self.rooms

    # --- main loops ----------------------------------------------------------------
    def open(self) -> None:
        """Bind and listen, start the game loop and the FIND_ROOM responder. Raises OSError if the port is taken.
        ``serve_forever`` calls it (if nobody did yet), then accepts clients."""
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)  # IPv4 TCP socket
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):  # Windows: stop other programs stealing the port
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:  # Linux/macOS: allow quick restarts while old connections sit in TIME_WAIT
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind((self.host, self.port))   # 0.0.0.0 = accept on every interface (Wi-Fi, Ethernet...)
            listener.listen(config.LISTEN_BACKLOG)  # start accepting TCP handshakes
        except OSError:
            listener.close()                        # e.g. port taken: the caller may try another one
            raise
        listener.settimeout(0.5)  # accept() wakes up twice a second so Ctrl+C works on Windows
        self.port = listener.getsockname()[1]   # the real port (if 0 = "any free port" was asked)
        self._listener = listener
        self._running.set()
        log.info("LISTENING on %s:%d as %r (protocol v%d, tick %d Hz, rooms %d-%d of max %d players, "
                 "max %d connections, round %.0f s + %.0f s head start, resume window %.0f s)",
                 self.host, self.port, self.name, config.PROTOCOL_VERSION, config.TICK_RATE,
                 config.ROOM_CODE_MIN, config.ROOM_CODE_MAX, config.MAX_PLAYERS, config.MAX_CONNECTIONS,
                 self.round_duration, self.head_start, config.RESUME_WINDOW)
        for ip in get_lan_ips():
            log.info("LAN address: %s (players join with the room code under Play > Join Room; "
                     "bots: python -m tools.bot_swarm --host %s --port %d)", ip, ip, self.port)
        if self._finder is not None:
            try:
                self._finder.start()
            except OSError as exc:            # joiners can still find us with the TCP scan
                log.warning("FIND_ROOM disabled (UDP port %s: %s)", self._finder.port, exc)
                self._finder = None
        threading.Thread(target=self._game_loop, name="game-loop", daemon=True).start()
        self.ready.set()

    def serve_forever(self) -> None:
        """Accept clients until Ctrl+C or stop() (binds first if ``open`` wasn't called)."""
        if self._listener is None:
            self.open()
        listener = self._listener
        assert listener is not None
        try:
            while self._running.is_set():
                try:
                    sock, addr = listener.accept()  # new TCP connection (3-way handshake done by the OS)
                except socket.timeout:
                    continue  # no one connected in the last 0.5 s
                except OSError:
                    break     # listener closed by stop()
                if not is_lan_address(addr[0]):  # v20: local network only (PROTOCOL.md "Local network only")
                    log.warning("REFUSED %s:%d: not a local network address", addr[0], addr[1])
                    sock.close()
                    continue
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # send small frames immediately (no Nagle delay)
                log.info("CONNECT from %s:%d", addr[0], addr[1])
                ClientHandler(self, sock, addr).start()
        except KeyboardInterrupt:
            log.info("SHUTDOWN requested (Ctrl+C)")
        finally:
            self.shutdown()

    def stop(self) -> None:
        """Ask serve_forever to return; it then shuts down (BYE to everyone). Used by tests and v20 hosting."""
        self._running.clear()

    def _game_loop(self) -> None:
        """Fixed 20 Hz tick: simulate every room, heartbeat, timeouts, STATE, STATS."""
        next_tick = time.monotonic()
        next_stats = next_tick + config.STATS_INTERVAL
        stats_start = next_tick
        tick_time_total, ticks = 0.0, 0
        while self._running.is_set():
            start = time.monotonic()
            for room in self._rooms():  # v9: every room is its own game
                room.game.step(config.TICK_INTERVAL, start)
                self._send_outbox(room, room.game.drain_outbox())  # LOBBY/ROUND_START/EVENT/ROUND_END before STATE
                if not room.game.players:  # e.g. the last held slot expired
                    self._close_if_empty(room)
            for handler in self._handlers():
                self._service_client(handler, start)
            tick_time_total += time.monotonic() - start
            ticks += 1
            if start >= next_stats:
                interval = start - stats_start
                self.tick_rate = ticks / interval if interval > 0 else 0.0
                self._log_stats(interval, tick_time_total / max(ticks, 1))
                next_stats, stats_start, tick_time_total, ticks = start + config.STATS_INTERVAL, start, 0.0, 0
            next_tick += config.TICK_INTERVAL
            delay = next_tick - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -1.0:  # fell far behind (e.g. laptop suspended): don't try to catch up
                next_tick = time.monotonic()

    def _send_outbox(self, room: Room, messages: list[Outgoing]) -> None:
        """Queue one room's rules-engine messages as critical (never dropped), to that room only."""
        if not messages:
            return
        handlers = self._members(room)
        for out in messages:
            targets = handlers.values() if out.to is None else [handlers[i] for i in out.to if i in handlers]
            for handler in targets:
                handler.send_critical(out.msg_type, out.data)

    def _service_client(self, handler: ClientHandler, now: float) -> None:
        """Timeout check, heartbeat PING and STATE for one client (never blocks)."""
        silent = now - handler.last_seen
        if silent > config.TIMEOUT:
            log.warning("TIMEOUT %s: silent for %.1f s", handler.label, silent)
            handler.close("timeout", graceful=False)
            return
        if now - handler.last_ping_sent >= config.PING_INTERVAL:
            handler.last_ping_sent = now
            handler.send_critical("PING", {"t": time.time()})  # client echoes t back in PONG
        room = handler.room
        if room is not None and handler.player_id is not None:
            state = room.game.snapshot_for(handler.player_id, now)
            if state is not None:
                handler.send_state(state)

    def _log_stats(self, interval: float, avg_tick_s: float) -> None:
        """One STATS line: clients, tick rate, inputs/s, snapshots, drops, RTT, reliability counters."""
        counts = self.stats.take()
        handlers = self._handlers()
        rtts = [h.rtt_ms for h in handlers if h.rtt_ms is not None]
        avg_rtt = f"{sum(rtts) / len(rtts):.1f} ms" if rtts else "n/a"
        rooms = self._rooms()
        held = sum(1 for r in rooms for p in list(r.game.players.values()) if not p.connected)
        totals = self.stats.totals
        log.info("STATS clients=%d rooms=%d held_slots=%d tick_rate=%.1f Hz tick=%.2f ms inputs/s=%.1f states/s=%.1f "
                 "dropped_snapshots=%d (total %d) avg_rtt=%s acks=%d nacks=%d rate_limited=%d "
                 "lost=%d resumes=%d (total %d) threads=%d",
                 len(handlers), len(rooms), held, self.tick_rate, avg_tick_s * 1000, counts.get("inputs", 0) / interval,
                 counts.get("states_sent", 0) / interval, counts.get("dropped_states", 0),
                 totals.get("dropped_states", 0), avg_rtt, counts.get("acks", 0), counts.get("nacks", 0),
                 counts.get("rate_limited", 0), counts.get("connections_lost", 0), counts.get("resumes", 0),
                 totals.get("resumes", 0), threading.active_count())

    def players_report(self, code_text: str | None = None) -> list[str]:
        """Admin /players [code]: one line per player, grouped by room, plus who is in the menu."""
        with self._lock:
            handlers = dict(self.clients)
            menu = [h.label for h in self.handlers if h.room is None]
            rooms = sorted(self.rooms.values(), key=lambda r: r.code)
        lines = []
        for room in rooms:
            if code_text and str(room.code) != code_text:
                continue
            lines.append(f"room {room.code} ({room.game.phase}, round {room.game.round_no}, host "
                         f"#{room.game.host_id}):")
            for p in list(room.game.players.values()):
                h = handlers.get(p.id)
                conn = (f"{h.addr} rtt={h.rtt_ms:.0f}ms" if h and h.rtt_ms is not None else h.addr if h
                        else f"DISCONNECTED {time.monotonic() - p.disconnected_at:.0f}s")
                lines.append(f"  #{p.id} {p.name:<12} role={p.role:<9} alive={p.alive} "
                             f"hidden={p.hidden_spot or '-'} ready={p.ready} traps={p.traps_left} {conn}")
        if menu and not code_text:
            lines.append(f"in the menu: {', '.join(sorted(menu))}")
        return lines

    def stats_report(self) -> list[str]:
        """Admin /stats: current numbers."""
        handlers = self._handlers()
        rtts = [h.rtt_ms for h in handlers if h.rtt_ms is not None]
        t = self.stats.totals
        rooms = self._rooms()
        return [f"rooms={len(rooms)} " + " ".join(f"[{r.code} {r.game.phase} round={r.game.round_no} "
                                                  f"players={len(r.game.players)}]" for r in rooms),
                f"connected={len(handlers)} tick_rate={self.tick_rate:.1f} Hz",
                f"avg_rtt={(sum(rtts) / len(rtts)) if rtts else 0:.1f} ms dropped_snapshots={t.get('dropped_states', 0)} "
                f"acks={t.get('acks', 0)} nacks={t.get('nacks', 0)} rate_limited={t.get('rate_limited', 0)} "
                f"lost={t.get('connections_lost', 0)} resumes={t.get('resumes', 0)}"]

    def shutdown(self) -> None:
        """Send BYE to everyone, give writers a moment to flush, close all sockets."""
        self._running.clear()
        if self._finder is not None:
            self._finder.stop()
        handlers = self._handlers()
        for handler in handlers:
            handler.close_after_flush("server shutdown")
        deadline = time.monotonic() + 1.0
        for handler in handlers:
            if handler.writer.is_alive():
                handler.writer.join(timeout=max(0.0, deadline - time.monotonic()))
            handler.close("server shutdown")
        if self._listener is not None:
            self._listener.close()  # stop accepting new connections
        log.info("SERVER STOPPED")


def _raise_interrupt(signum: int, frame: Any) -> None:
    """Turn Ctrl+Break (Windows) into the same clean shutdown as Ctrl+C."""
    raise KeyboardInterrupt


def main() -> None:
    """Parse CLI args and run the server."""
    parser = argparse.ArgumentParser(description="Escape the Hunter server")
    parser.add_argument("--host", default=config.DEFAULT_BIND_HOST, help="interface to bind (default 0.0.0.0)")
    parser.add_argument("--port", type=int, default=config.DEFAULT_PORT)
    parser.add_argument("--name", default=None, help="server name for the logs (default: hostname)")
    parser.add_argument("--find-port", type=int, default=config.FIND_PORT,
                        help="UDP port for FIND_ROOM code lookups (default 5557; -1 disables)")
    parser.add_argument("--log-file", default=None, help="also write the log to this file")
    parser.add_argument("--debug", action="store_true", help="log PING/PONG/RTT and HUNTER VIEW details")
    parser.add_argument("--round-duration", type=float, default=config.ROUND_DURATION,
                        help="hunting time per round in seconds, after the head start (default 300)")
    parser.add_argument("--head-start", type=float, default=config.HEAD_START,
                        help="seconds the Hunter is frozen and blind at round start (default 20)")
    args = parser.parse_args()
    setup_logging(args.log_file, args.debug)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _raise_interrupt)
    server = GameServer(args.host, args.port, args.round_duration, args.head_start, args.name,
                        None if args.find_port < 0 else args.find_port)
    AdminConsole(server).start()
    server.serve_forever()


if __name__ == "__main__":
    main()
