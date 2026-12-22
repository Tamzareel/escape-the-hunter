"""Snapshot interpolation: draw other players ~100 ms in the past, smoothly.

The server sends STATE 20 times a second (every 50 ms). Drawing each snapshot
as it arrives looks jerky, and Wi-Fi jitter makes it worse. Instead we keep a
short buffer of snapshots and draw the world as it was INTERP_DELAY (100 ms)
ago: that moment almost always lies *between* two received snapshots, so we
can blend linearly between them.

Time base: each snapshot has a server ``tick``; its server time is
``tick * TICK_INTERVAL``. We estimate ``offset = local_receive_time - server_time``
(the smallest one seen = the least delayed packet) and render the server moment
``local_now - offset - delay``.

Pure Python, no pygame: unit-tested in tests/test_interpolation.py.
"""
from __future__ import annotations

from dataclasses import dataclass

from common import config

Positions = dict[int, tuple[float, float]]
SNAP_DISTANCE = 100.0  # px: a jump this big (hide/unhide, respawn) is snapped, not slid
BUFFER_SECONDS = 1.0
OFFSET_RELAX = 0.002   # s per snapshot: lets the offset drift up if clocks drift or the route changes


@dataclass
class Snapshot:
    """Positions of the players in one STATE, at server time ``t``."""

    t: float
    positions: Positions


def lerp(a: float, b: float, alpha: float) -> float:
    """Linear interpolation: alpha=0 -> a, alpha=1 -> b."""
    return a + (b - a) * alpha


def blend(s0: Snapshot, s1: Snapshot, t: float) -> Positions:
    """Positions at time ``t`` between snapshots s0 (earlier) and s1 (later).

    A player present in only one of the two is shown at that position
    (appearing / disappearing); a big jump switches at the midpoint.
    """
    span = s1.t - s0.t
    alpha = 0.0 if span <= 0 else min(1.0, max(0.0, (t - s0.t) / span))
    out: Positions = {}
    for pid in s0.positions.keys() | s1.positions.keys():
        p0, p1 = s0.positions.get(pid), s1.positions.get(pid)
        if p0 is None or p1 is None:  # appears / disappears: switch at the midpoint
            if p1 is not None and alpha >= 0.5:
                out[pid] = p1
            elif p0 is not None and alpha < 0.5:
                out[pid] = p0
            continue
        if abs(p1[0] - p0[0]) + abs(p1[1] - p0[1]) > SNAP_DISTANCE:
            out[pid] = p1 if alpha >= 0.5 else p0
        else:
            out[pid] = (lerp(p0[0], p1[0], alpha), lerp(p0[1], p1[1], alpha))
    return out


class Interpolator:
    """Buffer of recent snapshots + sampling at ``now - delay``."""

    def __init__(self, delay: float = config.INTERP_DELAY, tick_interval: float = config.TICK_INTERVAL) -> None:
        self.delay = delay
        self.tick_interval = tick_interval
        self.buffer: list[Snapshot] = []
        self.offset: float | None = None

    def push(self, tick: int, positions: Positions, received_at: float) -> None:
        """Add a snapshot received at local time ``received_at``."""
        t = tick * self.tick_interval
        if self.buffer and t <= self.buffer[-1].t:
            if t < self.buffer[-1].t - BUFFER_SECONDS:  # the server restarted or ticks went back: start over
                self.reset()
            else:
                return  # duplicate / out of order: ignore
        sample = received_at - t
        self.offset = sample if self.offset is None else min(self.offset + OFFSET_RELAX, sample)
        self.buffer.append(Snapshot(t, positions))
        while len(self.buffer) > 2 and self.buffer[1].t < t - BUFFER_SECONDS:
            self.buffer.pop(0)

    def reset(self) -> None:
        """Forget everything (e.g. after a reconnect)."""
        self.buffer.clear()
        self.offset = None

    def render_time(self, now: float) -> float:
        """Server time to draw at local time ``now``."""
        assert self.offset is not None
        return now - self.offset - self.delay

    def sample(self, now: float) -> Positions:
        """Interpolated positions for local time ``now`` (empty if nothing received yet)."""
        if not self.buffer or self.offset is None:
            return {}
        t = self.render_time(now)
        if t <= self.buffer[0].t:
            return dict(self.buffer[0].positions)
        for s0, s1 in zip(self.buffer, self.buffer[1:]):
            if s0.t <= t <= s1.t:
                return blend(s0, s1, t)
        return dict(self.buffer[-1].positions)  # starved (packet loss): hold the newest, never guess

    def buffered_ms(self, now: float) -> float:
        """How far ahead of the render time the newest snapshot is (F3 HUD)."""
        if not self.buffer or self.offset is None:
            return 0.0
        return (self.buffer[-1].t - self.render_time(now)) * 1000.0
