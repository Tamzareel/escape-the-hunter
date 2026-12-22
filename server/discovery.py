"""Answering "who has room 482?" over UDP (v21, PROTOCOL.md "Finding a room by code").

A joiner broadcasts ``FIND_ROOM 482 21`` to port 5557 on its subnet; this thread receives it and replies
straight back to the sender: ``ROOM_HERE 482 5555 21`` if room 482 is open on this server, else
``NO_ROOM 482 21``. UDP fits here: one tiny question to every PC on the Wi-Fi at once (broadcasts only
exist for UDP) and one tiny answer. Nothing else goes over UDP.
"""
from __future__ import annotations

import socket
import threading
import time
from typing import Callable

from common import config
from common.findroom import no_room, parse_find_query, room_here
from common.logger import get_logger
from common.netinfo import is_lan_address

log = get_logger("FIND")


class FindRoomResponder:
    """Background thread answering FIND_ROOM datagrams on UDP ``port``."""

    def __init__(self, has_room: Callable[[int], bool], tcp_port: Callable[[], int],
                 port: int = config.FIND_PORT) -> None:
        self._has_room = has_room        # code -> is that room open on this server?
        self._tcp_port = tcp_port        # the game's TCP port (known once the server listens)
        self.port = port
        self._sock: socket.socket | None = None
        self._running = threading.Event()
        self._thread: threading.Thread | None = None
        self._replies: dict[str, tuple[float, int]] = {}   # ip -> (window start, replies) for the rate limit

    def start(self) -> None:
        """Bind UDP 0.0.0.0:5557 and start answering. Raises OSError if that is impossible."""
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)       # UDP socket
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)    # 2 hosting games on one PC both hear queries
        try:
            sock.bind(("0.0.0.0", self.port))   # every interface: a broadcast arrives on the Wi-Fi's
        except OSError:
            sock.close()
            raise
        sock.settimeout(0.5)                    # wake up regularly so stop() is noticed
        self.port = sock.getsockname()[1]
        self._sock = sock
        self._running.set()
        self._thread = threading.Thread(target=self._loop, name="find-room", daemon=True)
        self._thread.start()
        log.info("FIND_ROOM answering on UDP %d", self.port)

    def stop(self) -> None:
        self._running.clear()
        if self._sock is not None:
            self._sock.close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        log.info("FIND_ROOM stopped")

    def _loop(self) -> None:
        assert self._sock is not None
        while self._running.is_set():
            try:
                data, sender = self._sock.recvfrom(config.FIND_MAX_BYTES + 1)   # one datagram + (ip, port)
            except socket.timeout:
                continue
            except OSError:
                return                           # socket closed by stop()
            self.handle(data, sender)

    def handle(self, data: bytes, sender: tuple[str, int]) -> bytes | None:
        """Answer one datagram; returns the reply sent (None if it was ignored)."""
        query = parse_find_query(data)
        if query is None:
            log.warning("FIND_ROOM ignored from %s:%d: not a FIND_ROOM (%d bytes)", sender[0], sender[1], len(data))
            return None
        if not is_lan_address(sender[0]):
            log.warning("FIND_ROOM ignored from %s:%d: not a local network address", *sender)
            return None
        if not self._allow(sender[0]):
            return None
        code, version = query
        if version != config.PROTOCOL_VERSION:
            reply, what = no_room(code), f"NO_ROOM (they speak v{version}, we speak v{config.PROTOCOL_VERSION})"
        elif self._has_room(code):
            port = self._tcp_port()
            reply, what = room_here(code, port), f"ROOM_HERE {port}"
        else:
            reply, what = no_room(code), "NO_ROOM"
        try:
            assert self._sock is not None
            self._sock.sendto(reply, sender)     # unicast, straight back to the asker's socket
        except OSError as exc:
            log.warning("FIND_ROOM %d from %s:%d: reply failed: %s", code, sender[0], sender[1], exc)
            return None
        log.info("FIND_ROOM %d from %s:%d -> %s", code, sender[0], sender[1], what)
        return reply

    def _allow(self, ip: str) -> bool:
        """At most FIND_REPLY_LIMIT answers per second per IP (no flooding through us)."""
        now = time.monotonic()
        start, count = self._replies.get(ip, (now, 0))
        if now - start >= 1.0:
            start, count = now, 0
        self._replies[ip] = (start, count + 1)
        if count + 1 == config.FIND_REPLY_LIMIT + 1:
            log.warning("FIND_ROOM rate limit for %s: ignoring extra queries this second", ip)
        return count + 1 <= config.FIND_REPLY_LIMIT
