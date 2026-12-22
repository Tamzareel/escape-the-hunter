"""Bounded outgoing message queue with droppable and critical messages.

The game loop never calls ``socket.send`` itself. It puts messages into a
per-peer SendQueue and a dedicated writer thread drains it. If a peer is slow
(bad Wi-Fi, frozen laptop), only that writer thread blocks; the queue fills up.

* Droppable messages (STATE, INPUT) are only queued while the backlog is small.
  A newer snapshot will replace them anyway, so dropping is harmless.
* Critical messages (WELCOME, EVENT, PING, BYE, ...) may use the whole queue.
  If even that is full, ``put_critical`` returns False and the caller
  disconnects the peer: we never silently lose a critical message.
"""
from __future__ import annotations

import queue
from typing import Any

# Put into the queue to ask the writer thread to stop after sending everything before it.
CLOSE_AFTER_FLUSH = object()


class SendQueue:
    """Thread-safe bounded queue of outgoing ``(msg_type, data)`` items."""

    def __init__(self, maxsize: int, droppable_limit: int) -> None:
        self._q: queue.Queue[Any] = queue.Queue(maxsize=maxsize)
        self._droppable_limit = droppable_limit

    def put_critical(self, item: Any) -> bool:
        """Queue a message that must not be dropped. False = queue full (peer too slow)."""
        try:
            self._q.put_nowait(item)
            return True
        except queue.Full:
            return False

    def put_droppable(self, item: Any) -> bool:
        """Queue a droppable message only if the backlog is small. False = dropped."""
        if self._q.qsize() >= self._droppable_limit:
            return False
        try:
            self._q.put_nowait(item)
            return True
        except queue.Full:
            return False

    def get(self, timeout: float) -> Any:
        """Next item, or None if nothing arrived within ``timeout`` seconds."""
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None

    def qsize(self) -> int:
        """Approximate number of queued items."""
        return self._q.qsize()
