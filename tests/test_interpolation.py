"""Interpolation math (client/interpolation.py)."""
from __future__ import annotations

import pytest

from client.interpolation import SNAP_DISTANCE, Interpolator, Snapshot, blend, lerp

TICK = 0.05


def test_lerp() -> None:
    assert lerp(0, 10, 0) == 0
    assert lerp(0, 10, 1) == 10
    assert lerp(2, 4, 0.25) == pytest.approx(2.5)


def test_blend_halfway_and_clamped() -> None:
    s0, s1 = Snapshot(1.0, {1: (0.0, 0.0)}), Snapshot(1.05, {1: (10.0, 20.0)})
    assert blend(s0, s1, 1.025)[1] == pytest.approx((5.0, 10.0))
    assert blend(s0, s1, 0.9)[1] == (0.0, 0.0)      # before s0: clamp
    assert blend(s0, s1, 2.0)[1] == (10.0, 20.0)    # after s1: clamp, never extrapolate


def test_blend_snaps_big_jumps_and_handles_appear_disappear() -> None:
    far = SNAP_DISTANCE + 50
    s0 = Snapshot(0.0, {1: (0.0, 0.0), 2: (5.0, 5.0)})
    s1 = Snapshot(0.05, {1: (far, 0.0), 3: (9.0, 9.0)})
    early, late = blend(s0, s1, 0.01), blend(s0, s1, 0.04)
    assert early[1] == (0.0, 0.0) and late[1] == (far, 0.0)   # hide/unhide jump: no sliding through walls
    assert 2 in early and 2 not in late                       # disappeared in the newer snapshot
    assert 3 not in early and 3 in late                       # appeared


def test_renders_100ms_behind_between_snapshots() -> None:
    interp = Interpolator(delay=0.1, tick_interval=TICK)
    # tick 100 = server time 5.0; network delay 0.03 s -> received at local 1005.03
    for i, x in enumerate([0.0, 10.0, 20.0, 30.0]):
        interp.push(100 + i, {7: (x, 0.0)}, received_at=1005.03 + i * TICK)
    assert interp.offset == pytest.approx(1000.03)
    # local now = arrival of the last snapshot (server 5.15) -> render server time 5.05 = tick 101 exactly
    now = 1005.03 + 3 * TICK
    assert interp.render_time(now) == pytest.approx(5.05)
    assert interp.sample(now)[7][0] == pytest.approx(10.0)
    assert interp.sample(now + 0.025)[7][0] == pytest.approx(15.0)  # halfway between tick 101 and 102
    assert interp.buffered_ms(now) == pytest.approx(100.0)


def test_starved_buffer_holds_newest_and_jitter_uses_min_offset() -> None:
    interp = Interpolator(delay=0.1, tick_interval=TICK)
    interp.push(1, {1: (0.0, 0.0)}, received_at=10.10)   # late packet (jitter)
    interp.push(2, {1: (5.0, 0.0)}, received_at=10.11)   # fast packet: smaller offset wins
    assert interp.offset == pytest.approx(10.01)
    assert interp.sample(50.0)[1] == (5.0, 0.0)            # far in the future: hold, don't guess
    assert interp.sample(0.0)[1] == (0.0, 0.0)             # before the buffer: oldest


def test_duplicates_ignored_and_server_restart_resets() -> None:
    interp = Interpolator(tick_interval=TICK)
    interp.push(100, {1: (0.0, 0.0)}, 1.0)
    interp.push(100, {1: (99.0, 0.0)}, 1.01)               # duplicate tick: ignored
    assert len(interp.buffer) == 1
    interp.push(3, {1: (1.0, 1.0)}, 2.0)                   # ticks went way back: new server
    assert len(interp.buffer) == 1 and interp.buffer[0].positions[1] == (1.0, 1.0)


def test_empty_interpolator() -> None:
    assert Interpolator().sample(1.0) == {}
