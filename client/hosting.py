"""Hosting a room from the game (v20, PROTOCOL.md "Hosting a room").

When a player picks Create Room, their game runs the normal ``server.server.GameServer`` (the same
code as ``python -m server.server``, not a copy) on a background thread. Its accept loop, reader and
writer threads, 20 Hz game loop and FIND_ROOM responder all run inside this program; pygame never touches
them. The creator's own client then connects to it over TCP like any other player.

Stopping (the creator leaves or quits): ROOM_CLOSED to everyone still in the room, then the server's
normal shutdown (BYE, sockets closed, threads end).
"""
from __future__ import annotations

import threading

from common import config
from common.logger import get_logger
from server.server import GameServer

log = get_logger("HOST")
STOP_TIMEOUT = 3.0     # s to wait for the server thread after stop (its shutdown flushes for up to 1 s)


class HostedRoom:
    """The server for the room this player creates, on a background thread."""

    def __init__(self, creator: str, port: int = config.DEFAULT_PORT,
                 find_port: int | None = config.FIND_PORT,
                 round_duration: float = config.ROUND_DURATION, head_start: float = config.HEAD_START) -> None:
        self.creator = creator
        self.port = port                      # wanted TCP port; any free port if it is taken
        self.find_port = find_port
        self.round_duration = round_duration
        self.head_start = head_start
        self.server: GameServer | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> int:
        """Start the server on 0.0.0.0 (all interfaces). Returns the TCP port it listens on.
        Raises OSError if it can't listen at all."""
        for port in dict.fromkeys((self.port, 0)):          # 5555, else any free port (0)
            server = GameServer(config.DEFAULT_BIND_HOST, port, self.round_duration, self.head_start,
                                name=f"{self.creator}'s game", find_port=self.find_port)
            try:
                server.open()                                # bind + listen + game loop + FIND_ROOM
            except OSError as exc:
                if port == 0:
                    raise
                log.warning("HOSTING: TCP port %d is taken (%s), using any free port", port, exc)
                continue
            self.server = server
            break
        assert self.server is not None
        self._thread = threading.Thread(target=self.server.serve_forever, name="hosted-server", daemon=True)
        self._thread.start()
        log.info("HOSTING started for %s on TCP port %d", self.creator, self.server.port)
        return self.server.port

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def stop(self, reason: str = "host left") -> None:
        """Tell everyone in the room (ROOM_CLOSED), then shut the server down and wait for its thread."""
        server, self.server = self.server, None
        if server is None:
            return
        told = server.close_rooms(reason)
        server.stop()                                        # serve_forever returns and runs shutdown()
        if self._thread is not None:
            self._thread.join(timeout=STOP_TIMEOUT)
            if self._thread.is_alive():
                log.warning("HOSTING: server thread still running after %.0f s", STOP_TIMEOUT)
        log.info("HOSTING stopped (%s, %d players told)", reason, told)
