"""Fixed-window rate limiter used to cap INPUT / ACTION / total messages per client."""
from __future__ import annotations


class RateLimiter:
    """Counts events in consecutive windows of ``window`` seconds.

    ``hit(now)`` records one event and returns how many happened in the current
    window (including this one), so the caller can apply several thresholds
    (e.g. NACK above 10/s, drop silently above 20/s). Not thread-safe: each
    client's reader thread owns its own limiters.
    """

    def __init__(self, limit: int, window: float = 1.0) -> None:
        self.limit = limit
        self.window = window
        self._window_start = float("-inf")
        self.count = 0
        self.violations = 0  # events over the limit since creation

    def hit(self, now: float) -> int:
        """Record one event at time ``now`` and return the count in the current window."""
        if now - self._window_start >= self.window:
            self._window_start, self.count = now, 0
        self.count += 1
        if self.count > self.limit:
            self.violations += 1
        return self.count

    def allow(self, now: float) -> bool:
        """Record one event; True if it is within the limit."""
        return self.hit(now) <= self.limit

    def first_violation(self) -> bool:
        """True exactly once per window: when the count has just gone over the limit (log it then)."""
        return self.count == self.limit + 1
