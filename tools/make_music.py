"""Generate the background music tracks into client/assets/sounds/music/ (standard library only).

    python -m tools.make_music                 # every track (tools.make_sounds runs this too)
    python -m tools.make_music haunted_house   # just one
    python -m tools.listen music/haunted_house # hear it on its own, looping

A track is a *score*: a slow-beating low drone shaped by a volume curve (swells and near-silent
gaps), plus events placed on a timeline: a detuned music-box lullaby in A minor with reverb, and
distant creaks, bell tolls, a breath and a metal scrape. Noise is only a faint texture.

Seamless loops, without crossfading:
  * every drone frequency is rounded so it repeats a whole number of times in the loop (``_cyc``),
  * the volume curve wraps from its last point back to its first,
  * an event (with its reverb tail) that runs past the end continues at the start (``_place``).
"""
from __future__ import annotations

import math
import random
import sys
from dataclasses import dataclass, field

from tools.make_sounds import ASSETS, RATE, _band_noise, _lowpass, _write, creak, stairs_creak

MUSIC_DIR = ASSETS / "music"
TAU = 2 * math.pi
A4 = 440.0
PEAK = 0.85  # every track is normalised to this peak

# Lullaby phrases in A minor: (beat, semitones from A4, loudness). Negative semitones below -9
# are the soft accompaniment an octave down.
PHRASES: dict[str, list[tuple[float, int, float]]] = {
    "lullaby_a": [(0, 7, 1.0), (1, 3, 0.8), (2, 0, 0.8), (3, 2, 0.9), (4, 3, 0.8), (5, 2, 0.7),
                  (6, -1, 1.0), (8, 0, 0.9),
                  (0, -12, 0.35), (3, -17, 0.3), (6, -17, 0.3), (8, -12, 0.3)],
    "lullaby_b": [(0, 7, 1.0), (1, 8, 0.9), (2, 7, 0.8), (3, 5, 0.8), (4, 3, 0.8), (5, 2, 0.8),
                  (6, 0, 0.9), (7, -1, 0.8), (9, -5, 0.9),
                  (0, -12, 0.35), (3, -16, 0.3), (6, -19, 0.3), (9, -17, 0.35)],
    # the music box winding down: slows, and stops on the unresolved G#
    "lullaby_dying": [(0, 7, 1.0), (1, 3, 0.8), (2, 0, 0.8), (3, 2, 0.8), (4, 3, 0.7), (5, 2, 0.6),
                      (6, -1, 0.7), (0, -12, 0.3), (3, -17, 0.25)],
}


@dataclass
class Track:
    """One looping track: length, drone tones, volume curve and timed events."""

    name: str
    length: float                                  # seconds
    seed: int
    drone: tuple[float, float, float]              # sine, detuned saw, faint dissonant sine (Hz)
    swell: list[tuple[float, float]]               # (time s, drone level 0..1), wraps around
    events: list[tuple] = field(default_factory=list)  # (time s, kind, gain, *args)


TRACKS = [
    Track("haunted_house", 75.0, 11, (55.0, 55.4, 58.3),
          swell=[(0, 0.30), (5, 0.50), (13, 0.85), (19, 0.60), (23.5, 0.10), (29, 0.06), (34, 0.45),
                 (42, 1.00), (47, 0.75), (52, 0.12), (58, 0.05), (62, 0.35), (68, 0.70), (73, 0.45)],
          events=[(8.0, "box", 0.55, "lullaby_a", 0.46, 1.0, 0),
                  (17.5, "creak", 0.35),
                  (24.5, "bell", 0.35, 110.0, 3, 3.4),          # tolls into the first silence
                  (34.0, "box", 0.50, "lullaby_b", 0.48, 1.0, 0),
                  (44.0, "scrape", 0.30),
                  (50.5, "stairs", 0.30),
                  (57.0, "breath", 0.35),                       # a breath at the end of the second silence
                  (61.0, "box", 0.50, "lullaby_dying", 0.50, 1.12, 0),
                  (71.0, "creak", 0.25)]),
    Track("cellar", 64.0, 23, (58.0, 58.35, 61.7),
          swell=[(0, 0.20), (8, 0.70), (16, 0.90), (22, 0.12), (30, 0.06), (36, 0.60), (44, 0.95),
                 (50, 0.30), (56, 0.04), (60, 0.10)],
          events=[(4.0, "scrape", 0.30),
                  (11.0, "bell", 0.40, 98.0, 3, 4.0),
                  (24.0, "breath", 0.35),
                  (27.5, "creak", 0.30),
                  (33.0, "box", 0.45, "lullaby_dying", 0.56, 1.10, -12),  # a broken toy, an octave down
                  (47.0, "scrape", 0.25),
                  (52.0, "stairs", 0.25),
                  (57.0, "breath", 0.25)]),
]


# --- building blocks --------------------------------------------------------------------------------
def _cyc(freq: float, length: float) -> float:
    """The nearest frequency that repeats a whole number of times in ``length`` s (no click at the seam)."""
    return max(1, round(freq * length)) / length


def _curve(points: list[tuple[float, float]], length: float, n: int) -> list[float]:
    """Cosine-smoothed curve through (time, level) points; after the last point it glides back to the first."""
    pts = sorted(points)
    ext = [(pts[-1][0] - length, pts[-1][1])] + pts + [(pts[0][0] + length, pts[0][1])]
    out, j = [0.0] * n, 0
    for i in range(n):
        t = i / RATE
        while ext[j + 1][0] <= t:
            j += 1
        (t0, v0), (t1, v1) = ext[j], ext[j + 1]
        x = (1 - math.cos(math.pi * (t - t0) / (t1 - t0))) / 2
        out[i] = v0 + (v1 - v0) * x
    return out


def _drone(track: Track, n: int) -> list[float]:
    """Two detuned low tones beating slowly (a sine and a soft saw), plus a faint minor-second rub.
    The saw's harmonics (110, 165, 220 Hz...) are what laptop speakers can actually play."""
    w1, w2, w3 = (TAU * _cyc(f, track.length) for f in track.drone)
    wb = TAU * 3 / track.length          # the saw gets brighter and darker 3 times per loop
    out = [0.0] * n
    for i in range(n):
        t = i / RATE
        bright = 0.45 + 0.25 * math.sin(wb * t)
        x = w2 * t                       # band-limited saw: sum sin(kx) b^(k-1) / k, via the
        s1, c1 = math.sin(x), math.cos(x)  # recurrence sin(kx) = 2 cos(x) sin((k-1)x) - sin((k-2)x)
        prev, cur, saw, amp = 0.0, s1, 0.0, 1.0
        for k in range(1, 8):
            saw += cur * amp / k
            prev, cur = cur, 2 * c1 * cur - prev
            amp *= bright
        out[i] = 0.55 * math.sin(w1 * t) + 0.12 * math.sin(2 * w1 * t) + 0.45 * saw + 0.10 * math.sin(w3 * t)
    return out


def _peak(samples: list[float], peak: float) -> list[float]:
    top = max((abs(v) for v in samples), default=0.0)
    return [v * peak / top for v in samples] if top else samples


def _reverb(dry: list[float], wet: float, dry_level: float = 1.0, tail: float = 4.0) -> list[float]:
    """A small Schroeder reverb (4 damped comb filters, 2 all-passes): ~3 s of hall after the sound."""
    n = len(dry) + int(tail * RATE)
    x = dry + [0.0] * (n - len(dry))
    acc = [0.0] * n
    for d in (1090, 1131, 1044, 995):            # comb delays in samples (~45-51 ms)
        buf, idx, low = [0.0] * d, 0, 0.0
        for i in range(n):
            y = buf[idx]
            low = y * 0.7 + low * 0.3            # damping: the echoes lose their highs
            buf[idx] = x[i] + low * 0.9
            acc[i] += y
            idx = idx + 1 if idx + 1 < d else 0
    for d in (278, 220):                          # all-passes smear the echoes into a wash
        buf, idx = [0.0] * d, 0
        for i in range(n):
            b = buf[idx]
            buf[idx] = acc[i] + b * 0.5
            acc[i] = b - acc[i]
            idx = idx + 1 if idx + 1 < d else 0
    return [dry_level * x[i] + wet * 0.25 * acc[i] for i in range(n)]


def _place(buf: list[float], samples: list[float], start: float, gain: float) -> None:
    """Add ``samples`` at ``start`` s; whatever runs past the end of the loop continues at the start."""
    n, at = len(buf), int(start * RATE)
    for i, v in enumerate(samples):
        buf[(at + i) % n] += gain * v


# --- events --------------------------------------------------------------------------------------------
def _box_note(freq: float, rng: random.Random) -> list[float]:
    """One music-box tine: a ringing tone with inharmonic overtones, a few cents out of tune, warbling."""
    f = freq * 2 ** (rng.gauss(0, 10) / 1200)   # out of tune by ~10 cents
    wobble = rng.uniform(0, TAU)
    partials = ((1.0, 1.0, 2.2), (2.0, 0.10, 3.5), (5.95, 0.16, 7.0), (9.1, 0.05, 12.0))  # ratio, amp, decay
    out = []
    for i in range(int(2.6 * RATE)):
        t = i / RATE
        bend = 1 + 0.002 * math.sin(TAU * 4.5 * t + wobble)
        s = sum(a * math.sin(TAU * f * r * t * bend) * math.exp(-d * t) for r, a, d in partials)
        out.append(min(1.0, t / 0.003) * s)
    return out


def _music_box(rng: random.Random, phrase: str, beat: float, slowing: float, transpose: int) -> list[float]:
    """A lullaby phrase; ``slowing`` > 1 stretches every next beat (a music box winding down)."""
    notes = PHRASES[phrase]
    beat_time, t, last = {}, 0.0, max(b for b, _, _ in notes)
    step = beat
    for b in range(int(last) + 1):
        beat_time[b] = t
        t += step
        step *= slowing
    parts = []
    for b, semi, amp in notes:
        start = beat_time[int(b)]
        note = _box_note(A4 * 2 ** ((semi + transpose) / 12), rng)
        parts.append((start, amp * (0.6 if semi < -9 else 1.0), note))
    total = int((t + 3.0) * RATE)
    out = [0.0] * total
    for start, amp, note in parts:
        at = int(start * RATE)
        for i, v in enumerate(note[: total - at]):
            out[at + i] += amp * v
    return _reverb(_lowpass(out, 0.15), wet=0.9, dry_level=0.8)


def _bell(freq: float, tolls: int, gap: float) -> list[float]:
    """A distant church bell: inharmonic partials (hum, minor third...) with long decays, low-passed."""
    partials = ((0.5, 0.5, 0.35), (1.0, 1.0, 0.6), (1.19, 0.55, 0.9), (1.5, 0.35, 1.1), (2.0, 0.4, 1.4),
                (2.74, 0.2, 2.2), (3.76, 0.12, 3.0))
    one = [sum(a * math.sin(TAU * freq * r * (i / RATE)) * math.exp(-d * i / RATE) for r, a, d in partials)
           * min(1.0, i / (0.004 * RATE)) for i in range(int(6.0 * RATE))]
    out = [0.0] * int((gap * (tolls - 1) + 6.0) * RATE)
    for k in range(tolls):
        at = int(k * gap * RATE)
        for i, v in enumerate(one):
            out[at + i] += v * (0.85 ** k)
    return _reverb(_lowpass(out, 0.55), wet=1.0, dry_level=0.6)


def _breath(rng: random.Random) -> list[float]:
    """A slow, close-sounding breath: in, a pause, a long shaky out."""
    def part(seconds: float, low: float, high: float, shake: float) -> list[float]:
        band = _band_noise(seconds, low, high)
        return [v * math.sin(math.pi * i / len(band)) ** 2 * (1 + shake * math.sin(TAU * 7 * i / RATE))
                for i, v in enumerate(band)]
    out = part(1.3, 0.6, 0.96, 0.0) + [0.0] * int(0.35 * RATE) + part(2.0, 0.7, 0.975, 0.35)
    return _reverb(_lowpass(_peak(out, 1.0), 0.4), wet=0.6)


def _scrape(rng: random.Random, seconds: float = 3.2) -> list[float]:
    """Something metal dragged far away: inharmonic ringing excited by rough friction, sliding down."""
    friction = _lowpass([rng.uniform(-1, 1) for _ in range(int(seconds * RATE))], 0.97)
    friction = _peak(friction, 1.0)
    freqs = (233.0, 377.0, 521.0, 813.0, 1187.0)
    out, phases = [], [0.0] * len(freqs)
    for i, rough in enumerate(friction):
        t = i / RATE
        glide = 1 - 0.04 * t / seconds
        s = 0.0
        for k, f in enumerate(freqs):
            phases[k] += TAU * f * glide / RATE
            s += math.sin(phases[k]) / (k + 1)
        out.append(s * (0.3 + abs(rough)) * math.sin(math.pi * t / seconds) ** 1.5)
    return _reverb(_lowpass(_peak(out, 1.0), 0.5), wet=0.9, dry_level=0.5)


def _distant(samples: list[float]) -> list[float]:
    """A house sound from rooms away: darker and mostly reverb."""
    return _reverb(_lowpass(_lowpass(_peak(samples, 1.0), 0.6), 0.6), wet=1.0, dry_level=0.5)


def _event(kind: str, args: tuple, rng: random.Random) -> list[float]:
    if kind == "box":
        return _music_box(rng, *args)
    if kind == "bell":
        return _bell(*args)
    if kind == "breath":
        return _breath(rng)
    if kind == "scrape":
        return _scrape(rng)
    if kind == "creak":
        return _distant(creak() + [0.0] * int(0.15 * RATE) + creak()[: int(0.5 * RATE)])
    if kind == "stairs":
        return _distant(stairs_creak())
    raise ValueError(f"unknown event {kind!r}")


# --- the whole track -----------------------------------------------------------------------------------
def render(track: Track) -> list[float]:
    """Drone x volume curve, a faint noise floor, then every event placed on the loop."""
    rng = random.Random(track.seed)
    n = int(track.length * RATE)
    swell = _curve(track.swell, track.length, n)
    drone = _drone(track, n)
    floor = _lowpass(_lowpass([rng.uniform(-1, 1) for _ in range(n)], 0.95), 0.95)
    mix = [0.40 * d * s + 0.03 * f for d, s, f in zip(drone, swell, floor)]   # noise: texture only
    for at, kind, gain, *args in track.events:
        _place(mix, _peak(_event(kind, tuple(args), rng), 1.0), at, gain)
    return _peak(mix, PEAK)


def main(names: list[str]) -> None:
    """Write the named tracks (all when none are named) to client/assets/sounds/music/."""
    MUSIC_DIR.mkdir(parents=True, exist_ok=True)
    for track in TRACKS:
        if not names or track.name in names:
            _write(f"music/{track.name}", render(track))


if __name__ == "__main__":
    main(sys.argv[1:])
