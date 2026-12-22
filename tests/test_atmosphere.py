"""Client atmosphere helpers: flicker range, shake decay, scratch marks."""
from __future__ import annotations

import random

from client.atmosphere import SCRATCH_SECONDS, Flicker, ScratchMarks, Shake


def test_flicker_stays_in_range_and_bursts_sometimes() -> None:
    f = Flicker(random.Random(1))
    levels = [f.level(t / 60) for t in range(60 * 60)]   # one minute at 60 fps
    assert all(0.3 <= v <= 1.0 for v in levels)
    assert min(levels) < 0.6                             # at least one flicker burst
    assert sum(v > 0.88 for v in levels) > 0.8 * len(levels)  # mostly steady


def test_shake_decays_to_zero() -> None:
    s = Shake(random.Random(2))
    s.start(0.0, 20, 1.0)
    early = max(max(abs(v) for v in s.offset(0.05)) for _ in range(50))
    late = max(max(abs(v) for v in s.offset(0.95)) for _ in range(50))
    assert early > late and s.offset(1.01) == (0, 0)
    s.start(0.5, 5, 1.0)                                  # weaker shake doesn't cut a stronger one
    assert s.strength == 20


def test_scratch_marks_follow_the_hunter_and_fade() -> None:
    marks = ScratchMarks()
    for i in range(20):
        marks.track(i * 0.1, (100 + i * 10.0, 200.0))      # walks 190 px
    assert 5 <= len(marks.marks) <= 8                     # one set every ~26 px
    marks.track(2.5, None)                                 # out of sight: no mark across the gap
    marks.track(2.6, (900.0, 900.0))
    n = len(marks.marks)
    marks.track(2.7, (902.0, 900.0))
    assert len(marks.marks) == n
    marks.track(SCRATCH_SECONDS + 3, None)
    assert marks.marks == []
