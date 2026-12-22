"""Generate the game's placeholder sounds into client/assets/sounds/ (standard library only).

    python -m tools.make_sounds

Every sound is synthesised from sine waves and random noise, so there are no licensing questions
and no extra dependencies. The WAVs are committed; run this again only after changing a recipe.
Output: 22 050 Hz, mono, 16-bit. Sounds that are heard at a distance (``FAR``) also get a muffled
``<name>_far.wav`` (low-passed and quieter): the client plays it for noises from the other floor.
To use real recordings instead, drop a WAV with the same name into client/assets/sounds/
(see CREDITS.md there for free CC0 sources).
"""
from __future__ import annotations

import math
import random
import struct
import wave
from pathlib import Path
from typing import Callable

RATE = 22050
ASSETS = Path(__file__).resolve().parent.parent / "client" / "assets" / "sounds"
rng = random.Random(7)  # fixed seed: the same files every time


def _write(name: str, samples: list[float]) -> None:
    """Normalise loud sounds to a 0.9 peak, clamp to [-1, 1] and save as 16-bit PCM."""
    ASSETS.mkdir(parents=True, exist_ok=True)
    peak = max((abs(v) for v in samples), default=0.0)
    if peak > 0.9:
        samples = [v * 0.9 / peak for v in samples]
    frames = b"".join(struct.pack("<h", int(max(-1.0, min(1.0, s)) * 32000)) for s in samples)
    with wave.open(str(ASSETS / f"{name}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(frames)
    print(f"{name}.wav  {len(samples) / RATE:.2f} s")


def _render(seconds: float, fn: Callable[[float], float]) -> list[float]:
    return [fn(i / RATE) for i in range(int(seconds * RATE))]


def _lowpass(samples: list[float], amount: float) -> list[float]:
    """One-pole low-pass filter: amount 0..1, higher = darker."""
    out, prev = [], 0.0
    for s in samples:
        prev = prev * amount + s * (1 - amount)
        out.append(prev)
    return out


def _thump(t: float, freq: float = 55.0, decay: float = 22.0) -> float:
    """A low drum-like hit: falling sine with a fast decay."""
    if t < 0:
        return 0.0
    return math.sin(2 * math.pi * freq * t * (1 - 0.3 * t)) * math.exp(-t * decay)


def _noise(seconds: float) -> list[float]:
    return [rng.uniform(-1, 1) for _ in range(int(seconds * RATE))]


def _env(samples: list[float], attack: float, decay: float, gain: float = 1.0) -> list[float]:
    """Linear attack, then exponential decay (per second)."""
    out = []
    for i, v in enumerate(samples):
        t = i / RATE
        e = t / attack if t < attack else math.exp(-(t - attack) * decay)
        out.append(gain * v * e)
    return out


def _mix(*parts: list[float]) -> list[float]:
    n = max(len(p) for p in parts)
    return [sum(p[i] for p in parts if i < len(p)) for i in range(n)]


def _delay(samples: list[float], seconds: float) -> list[float]:
    return [0.0] * int(seconds * RATE) + samples


def heartbeat() -> list[float]:
    """'lub-dub': two low thumps."""
    return _render(0.55, lambda t: 0.95 * _thump(t, 52) + 0.7 * _thump(t - 0.19, 46))


def _band_noise(seconds: float, low: float, high: float) -> list[float]:
    """White noise between two one-pole low-passes: a rough band-pass ('breathy' or 'airy')."""
    white = [rng.uniform(-1, 1) for _ in range(int(seconds * RATE))]
    a, b = _lowpass(white, low), _lowpass(white, high)
    return [x - y for x, y in zip(a, b)]


def gasp() -> list[float]:
    """A sharp, panicked inhale."""
    band = _band_noise(0.6, 0.55, 0.93)
    out = []
    for i, v in enumerate(band):
        t = i / RATE
        env = t / 0.06 if t < 0.06 else math.exp(-(t - 0.06) * 6)
        out.append(3.2 * v * env)
    return out


def sense() -> list[float]:
    """Hunter's Sense: a low swell rising in pitch with airy noise on top."""
    air = _band_noise(1.2, 0.7, 0.97)
    out = []
    for i, v in enumerate(air):
        t = i / RATE
        env = math.sin(math.pi * t / 1.2) ** 2
        tone = math.sin(2 * math.pi * (70 + 60 * t) * t) + 0.5 * math.sin(2 * math.pi * (105 + 90 * t) * t)
        out.append(env * (0.5 * tone + 1.5 * v))
    return out


def lantern() -> list[float]:
    """Lantern: a metallic click and a short warm hum."""
    def f(t: float) -> float:
        click = math.sin(2 * math.pi * 2400 * t) * math.exp(-t * 90)
        hum = 0.35 * math.sin(2 * math.pi * 120 * t) * math.exp(-t * 4) * min(1.0, t / 0.02)
        return click + hum
    return _render(0.5, f)


def creak() -> list[float]:
    """Old door: a wobbling, scratchy tone made of quick stick-slip pulses."""
    out, phase = [], 0.0
    for i in range(int(0.9 * RATE)):
        t = i / RATE
        freq = 210 - 70 * t + 25 * math.sin(2 * math.pi * 3.1 * t) + rng.uniform(-6, 6)
        phase += 2 * math.pi * freq / RATE
        pulse = (math.sin(phase) > 0.6) * 1.0 - 0.3  # rough, buzzy wave
        env = min(1.0, t / 0.05) * math.exp(-t * 1.6)
        out.append(0.6 * pulse * env)
    return _lowpass(out, 0.35)


def lock() -> list[float]:
    """A heavy bolt: low thud plus a metal click."""
    return _render(0.35, lambda t: 0.9 * _thump(t, 90) + 0.5 * math.sin(2 * math.pi * 1800 * t)
                   * math.exp(-max(0.0, t - 0.04) * 120) * (t >= 0.04))


def ambient() -> list[float]:
    """10 s seamless room tone under the music: a steady, barely audible dark hiss (no swell, no wind)."""
    seconds, fade = 10.0, 1.0
    n, f = int(seconds * RATE), int(fade * RATE)
    hiss = _lowpass(_lowpass(_noise(seconds + fade), 0.96), 0.9)  # a bit longer, for the crossfade
    hiss = [hiss[i] * (i / f) + hiss[i + n] * (1 - i / f) if i < f else hiss[i] for i in range(n)]
    return [0.3 * v for v in hiss]


def scare() -> list[float]:
    """Jump scare: a sudden dissonant screech gliding down, a boom and a noise burst."""
    out, ph = [], [0.0, 0.0, 0.0]
    for i in range(int(1.4 * RATE)):
        t = i / RATE
        glide = 1.0 - 0.35 * t
        vib = 1 + 0.02 * math.sin(2 * math.pi * 11 * t)
        screech = 0.0
        for k, base in enumerate((440.0, 466.2, 622.3)):  # minor second + tritone: as ugly as it gets
            ph[k] += 2 * math.pi * base * glide * vib / RATE
            screech += ((ph[k] / (2 * math.pi)) % 1.0) * 2 - 1  # sawtooth
        env = math.exp(-t * 2.2)
        burst = rng.uniform(-1, 1) * math.exp(-t * 14)
        out.append(0.35 * screech * env + 0.9 * _thump(t, 45) + 0.6 * burst)
    return _lowpass(out, 0.2)


def whisper() -> list[float]:
    """Unintelligible whispering: breathy noise shaped into fast syllables that come and go."""
    band = _band_noise(2.4, 0.35, 0.8)
    out = []
    for i, v in enumerate(band):
        t = i / RATE
        syllables = max(0.0, math.sin(2 * math.pi * 5.3 * t + 2 * math.sin(2 * math.pi * 0.7 * t))) ** 2
        phrase = math.sin(math.pi * t / 2.4) ** 1.5                      # swells in and out
        hiss = 0.55 + 0.45 * math.sin(2 * math.pi * 1.9 * t)              # some "s" sounds
        out.append(2.4 * v * syllables * phrase * hiss)
    return out


def splat() -> list[float]:
    """Wet impact for blood: a low thud and a squelchy noise burst."""
    burst = _lowpass([rng.uniform(-1, 1) for _ in range(int(0.45 * RATE))], 0.7)
    return [0.9 * _thump(i / RATE, 70) + 2.2 * v * math.exp(-(i / RATE) * 11) *
            (0.6 + 0.4 * math.sin(2 * math.pi * 31 * i / RATE)) for i, v in enumerate(burst)]


def swing() -> list[float]:
    """Axe swing: a fast whoosh whose pitch rises then falls."""
    band = _band_noise(0.5, 0.2, 0.75)
    return [3.0 * v * math.sin(math.pi * min(1.0, (i / RATE) / 0.5)) ** 3 for i, v in enumerate(band)]




# ================================================================== v7 sound system
# --- the tense layer (16 s seamless loop; the background tracks are made by tools/make_music.py) ----
LOOP = 16.0


def music_tense() -> list[float]:
    """Tense layer for the last minute: a heartbeat-like low pulse and a trembling dissonant high pair."""
    def f(t: float) -> float:
        beat = t % 0.5
        pulse = 0.8 * _thump(beat, 48, 14) + 0.5 * _thump(beat - 0.16, 44, 14)
        trem = 0.5 + 0.5 * math.sin(2 * math.pi * 8 * t)
        high = 0.06 * trem * (math.sin(2 * math.pi * 880 * t) + math.sin(2 * math.pi * 932.5 * t))
        rise = 0.05 * math.sin(2 * math.pi * 220 * t) * (0.5 + 0.5 * math.sin(2 * math.pi * t / 16.0))
        return pulse + high + rise
    return _render(LOOP, f)


# --- the Hunter (Survivors' footsteps are silent: no step sounds) --------------------------------
def hunter_step() -> list[float]:
    """The Hunter's heavy boot: a deep thud with a dull scuff."""
    return _mix(_render(0.4, lambda t: 1.0 * _thump(t, 42, 12)), _env(_lowpass(_noise(0.25), 0.85), 0.01, 18, 2.0))


def axe_drag() -> list[float]:
    """An axe head scraping along the floor."""
    out = []
    for i, v in enumerate(_band_noise(0.9, 0.3, 0.8)):
        t = i / RATE
        grit = 0.6 + 0.4 * (math.sin(2 * math.pi * 23 * t) > 0)
        out.append(2.6 * v * grit * math.sin(math.pi * t / 0.9))
    return out


# --- bumps: one per material ----------------------------------------------------------------------
def bump_bone() -> list[float]:
    """Bones rattling: a handful of quick dry clicks."""
    clicks = [_delay(_render(0.06, lambda t, f=rng.uniform(1400, 2400): math.sin(2 * math.pi * f * t) * math.exp(-t * 70)),
                     k * 0.045 + rng.uniform(0, 0.02)) for k in range(7)]
    return _mix(*clicks)


def bump_soft() -> list[float]:
    return _mix(_render(0.3, lambda t: 0.8 * _thump(t, 60, 18)), _env(_lowpass(_noise(0.2), 0.95), 0.01, 20, 3.0))


def bump_wood() -> list[float]:
    """Wood knock: two hollow taps."""
    knock = _render(0.15, lambda t: math.sin(2 * math.pi * 420 * t) * math.exp(-t * 40) + 0.6 * _thump(t, 160, 30))
    return _mix(knock, _delay([0.7 * v for v in knock], 0.11))


def bump_glass() -> list[float]:
    """Glass crunch: bright tinkles over a crunchy noise burst."""
    tinkles = [_delay(_render(0.2, lambda t, f=rng.uniform(2500, 4200): 0.4 * math.sin(2 * math.pi * f * t) * math.exp(-t * 25)),
                      rng.uniform(0, 0.15)) for _ in range(6)]
    crunch = _env([v * (rng.random() < 0.3) for v in _noise(0.25)], 0.005, 14, 1.4)
    return _mix(crunch, *tinkles)


def bump_cardboard() -> list[float]:
    return _mix(_render(0.25, lambda t: 0.5 * _thump(t, 120, 25)), _env(_lowpass(_noise(0.25), 0.7), 0.005, 16, 2.2))


def bump_porcelain() -> list[float]:
    """Porcelain / metal tub clang: a ringing inharmonic tone."""
    return _render(0.9, lambda t: (math.sin(2 * math.pi * 640 * t) + 0.6 * math.sin(2 * math.pi * 1530 * t)
                                   + 0.4 * math.sin(2 * math.pi * 2410 * t)) * 0.4 * math.exp(-t * 5)
                   + 0.5 * _thump(t, 200, 40))


def bump_metal() -> list[float]:
    """Chains / metal: jangling rings."""
    rings = [_delay(_render(0.4, lambda t, f=rng.uniform(900, 1700): 0.35 * math.sin(2 * math.pi * f * t) * math.exp(-t * 9)),
                    k * 0.07) for k in range(4)]
    return _mix(*rings)


def bump_cloth() -> list[float]:
    """A doll falling over: a soft flop and a tiny squeak."""
    return _mix(_env(_lowpass(_noise(0.2), 0.9), 0.01, 25, 2.5),
                _delay(_render(0.12, lambda t: 0.25 * math.sin(2 * math.pi * (1200 + 2000 * t) * t) * math.exp(-t * 20)), 0.06))


def rattle() -> list[float]:
    """A locked door shaken in its frame: fast wooden knocks and a metal latch clatter."""
    hits = []
    for k in range(6):
        hits.append(_delay(_render(0.1, lambda t: 0.8 * _thump(t, 130, 35)
                                   + 0.3 * math.sin(2 * math.pi * 1700 * t) * math.exp(-t * 60)), k * 0.07))
    return _mix(*hits)


def stairs_creak() -> list[float]:
    """Old stairs: a low groan under the weight."""
    out, phase = [], 0.0
    for i in range(int(0.7 * RATE)):
        t = i / RATE
        freq = 120 + 40 * math.sin(2 * math.pi * 1.4 * t) + rng.uniform(-4, 4)
        phase += 2 * math.pi * freq / RATE
        pulse = (math.sin(phase) > 0.4) * 1.0 - 0.3
        out.append(0.6 * pulse * math.sin(math.pi * t / 0.7))
    return _lowpass(out, 0.55)


# --- portals ---------------------------------------------------------------------------------------
def portal_whoosh() -> list[float]:
    """Warp: airy noise sweeping up into a wobbling tone."""
    band = _band_noise(1.1, 0.3, 0.9)
    out = []
    for i, v in enumerate(band):
        t = i / RATE
        tone = math.sin(2 * math.pi * (200 + 500 * t) * t + 3 * math.sin(2 * math.pi * 7 * t))
        env = math.sin(math.pi * t / 1.1) ** 2
        out.append(env * (2.2 * v + 0.35 * tone))
    return out


def portal_arrive() -> list[float]:
    """A soft shimmer when you land."""
    return _render(0.8, lambda t: sum(0.15 * math.sin(2 * math.pi * f * t) for f in (880, 1320, 1760))
                   * math.exp(-t * 4) * min(1.0, t / 0.03))


# --- scares, catches, Hunter ------------------------------------------------------------------------
def sting() -> list[float]:
    """Jump-scare sting (2.5 s): a slam and a shrieking string cluster that slowly dies."""
    out, ph = [], [0.0] * 4
    for i in range(int(2.5 * RATE)):
        t = i / RATE
        s = 0.0
        for k, base in enumerate((587.3, 622.3, 830.6, 1244.5)):
            ph[k] += 2 * math.pi * base * (1 + 0.012 * math.sin(2 * math.pi * (6 + k) * t)) / RATE
            s += ((ph[k] / (2 * math.pi)) % 1.0) * 2 - 1
        out.append(0.22 * s * math.exp(-t * 1.3) + 1.0 * _thump(t, 38, 6) + 0.6 * rng.uniform(-1, 1) * math.exp(-t * 18))
    return _lowpass(out, 0.25)


def death_sting() -> list[float]:
    """For the caught Survivor: a falling scream-like glide over a deep boom."""
    out, ph = [], 0.0
    for i in range(int(2.2 * RATE)):
        t = i / RATE
        ph += 2 * math.pi * (900 * math.exp(-t * 0.9) + 60) / RATE
        out.append(0.4 * math.sin(ph + 2 * math.sin(2 * math.pi * 9 * t)) * math.exp(-t * 1.1) + 0.9 * _thump(t, 34, 4))
    return out


def scream() -> list[float]:
    """A distant human-ish scream: a vibrato tone with breath, rising then falling."""
    band = _band_noise(1.4, 0.4, 0.85)
    out, ph = [], 0.0
    for i, v in enumerate(band):
        t = i / RATE
        ph += 2 * math.pi * (700 + 250 * math.sin(math.pi * t / 1.4)) * (1 + 0.03 * math.sin(2 * math.pi * 7 * t)) / RATE
        env = math.sin(math.pi * t / 1.4) ** 0.7
        out.append(env * (0.35 * math.sin(ph) + 0.15 * math.sin(2 * ph) + 1.0 * v))
    return _lowpass(out, 0.3)


def growl() -> list[float]:
    """The Hunter growls: a low rough rumble."""
    out = []
    for i, v in enumerate(_lowpass(_noise(1.1), 0.9)):
        t = i / RATE
        rough = 0.5 + 0.5 * math.sin(2 * math.pi * 31 * t)
        out.append(math.sin(math.pi * t / 1.1) * (4.0 * v * rough + 0.3 * math.sin(2 * math.pi * 70 * t)))
    return out


def roar() -> list[float]:
    """Trapped Hunter: a louder, longer roar."""
    out = []
    for i, v in enumerate(_lowpass(_noise(1.8), 0.82)):
        t = i / RATE
        rough = 0.5 + 0.5 * math.sin(2 * math.pi * (38 - 8 * t) * t)
        out.append(min(1.0, t / 0.08) * math.exp(-t * 0.8) * (4.5 * v * rough + 0.4 * math.sin(2 * math.pi * (95 - 20 * t) * t)))
    return out


def smash() -> list[float]:
    """Wood smash (inspecting a wardrobe): a crack, a crash and splinters."""
    crack = _env(_noise(0.5), 0.002, 9, 1.6)
    return _mix(crack, _render(0.5, lambda t: 1.0 * _thump(t, 85, 10)),
                *[_delay(_render(0.08, lambda t: 0.4 * math.sin(2 * math.pi * 900 * t) * math.exp(-t * 50)), 0.08 + k * 0.05)
                  for k in range(4)])


def trap_snap() -> list[float]:
    """Placing a trap: a spring-loaded metal snap."""
    return _render(0.3, lambda t: 0.8 * math.sin(2 * math.pi * 2100 * t) * math.exp(-t * 60)
                   + 0.6 * _thump(t, 220, 50) + 0.3 * math.sin(2 * math.pi * 700 * t) * math.exp(-t * 15))


def trap_clang() -> list[float]:
    """A trap slamming shut on the Hunter: a big metallic clang."""
    return _render(1.4, lambda t: (math.sin(2 * math.pi * 310 * t) + 0.7 * math.sin(2 * math.pi * 787 * t)
                                   + 0.5 * math.sin(2 * math.pi * 1290 * t)) * 0.45 * math.exp(-t * 2.8)
                   + 1.0 * _thump(t, 90, 15))


def hide_in() -> list[float]:
    """Slipping into a hiding place: a quiet rustle."""
    return _env(_band_noise(0.45, 0.5, 0.9), 0.08, 9, 1.4)


def hide_out() -> list[float]:
    """Leaving a hiding place: rustle and a small creak."""
    return _mix(_env(_band_noise(0.35, 0.5, 0.9), 0.03, 11, 1.2),
                _delay(_render(0.2, lambda t: 0.15 * math.sin(2 * math.pi * 260 * t) * math.exp(-t * 14)), 0.12))


# --- random haunted ambience -----------------------------------------------------------------------
def child_laugh() -> list[float]:
    """A faint child's giggle: short bright 'ha' syllables."""
    parts = []
    for k in range(5):
        f0 = 520 - k * 18
        parts.append(_delay(_render(0.12, lambda t, f0=f0: math.sin(math.pi * t / 0.12)
                                    * (0.3 * math.sin(2 * math.pi * f0 * t) + 0.1 * math.sin(2 * math.pi * 2 * f0 * t)
                                       + 0.2 * rng.uniform(-1, 1))), k * 0.16))
    return _lowpass(_mix(*parts), 0.4)


def drip() -> list[float]:
    """Dripping water: three plinks with an echo."""
    def plink(t: float) -> float:
        return 0.5 * math.sin(2 * math.pi * (1200 - 2500 * t) * t) * math.exp(-t * 30) if t >= 0 else 0.0
    out = _render(2.2, lambda t: plink(t) + plink(t - 0.9) + plink(t - 1.6))
    return _mix(out, _delay([0.3 * v for v in out], 0.13))


def clock_tick() -> list[float]:
    """An old clock ticking (4 s)."""
    def tick(t: float) -> float:
        return 0.5 * math.sin(2 * math.pi * 2600 * t) * math.exp(-t * 120) + 0.3 * _thump(t, 400, 80) if t >= 0 else 0.0
    return _render(4.0, lambda t: sum(tick(t - k * 0.5) * (1.0 if k % 2 else 0.7) for k in range(8)))


def wind_gust() -> list[float]:
    """Wind howling past the windows."""
    out = []
    for i, v in enumerate(_band_noise(3.0, 0.9, 0.99)):
        t = i / RATE
        out.append(5.0 * v * math.sin(math.pi * t / 3.0) ** 2 * (0.7 + 0.3 * math.sin(2 * math.pi * 1.3 * t)))
    return out


def branch_creak() -> list[float]:
    """The dead tree's branches creaking in the wind."""
    out, phase = [], 0.0
    for i in range(int(1.3 * RATE)):
        t = i / RATE
        freq = 330 - 120 * t + 30 * math.sin(2 * math.pi * 2.3 * t)
        phase += 2 * math.pi * freq / RATE
        out.append(0.4 * ((math.sin(phase) > 0.7) * 1.0 - 0.25) * math.sin(math.pi * t / 1.3))
    return _lowpass(out, 0.5)


def buzz() -> list[float]:
    """A dying light bulb buzzing and crackling."""
    return _render(1.0, lambda t: 0.25 * math.copysign(1, math.sin(2 * math.pi * 100 * t)) * (0.5 + 0.5 * (rng.random() < 0.8))
                   * math.sin(math.pi * t))


# --- round flow and UI ------------------------------------------------------------------------------
def beep() -> list[float]:
    return _render(0.18, lambda t: 0.5 * math.sin(2 * math.pi * 880 * t) * min(1.0, (0.18 - t) / 0.03))


def horn() -> list[float]:
    """Round start: a low, ominous horn."""
    return _render(1.6, lambda t: 0.4 * math.sin(math.pi * min(1.0, t / 1.6)) ** 0.5 * (
        math.sin(2 * math.pi * 110 * t) + 0.6 * math.sin(2 * math.pi * 165 * t) + 0.3 * math.sin(2 * math.pi * 220 * t)))


def _jingle(notes: list[tuple[float, float]], dur: float = 0.28) -> list[float]:
    parts = [_delay(_render(dur * 1.6, lambda t, f=f: 0.35 * (math.sin(2 * math.pi * f * t) + 0.3 * math.sin(4 * math.pi * f * t))
                            * math.exp(-t * 3.5)), at) for at, f in notes]
    return _mix(*parts)


def win_survivors() -> list[float]:
    """Survivors win: a hopeful rising major arpeggio."""
    return _jingle([(0.0, 392.0), (0.22, 493.9), (0.44, 587.3), (0.66, 784.0)])


def win_hunter() -> list[float]:
    """Hunter wins: a falling minor line ending low."""
    return _jingle([(0.0, 440.0), (0.25, 415.3), (0.5, 349.2), (0.8, 220.0)], 0.4)


def nack() -> list[float]:
    """Refused action: two low buzzy blips."""
    blip = _render(0.09, lambda t: 0.4 * math.copysign(1, math.sin(2 * math.pi * 180 * t)))
    return _mix(blip, _delay(blip, 0.12))


def caught_sting() -> list[float]:
    """Someone was caught (v8 toast): a low hit and a short falling tritone stab. No randomness, so
    adding it changes no other file."""
    def f(t: float) -> float:
        fall = 1 - 0.12 * min(1.0, t / 0.5)
        stab = sum(math.sin(2 * math.pi * hz * fall * t) for hz in (293.7, 415.3, 587.3)) * math.exp(-t * 4.5)
        return 0.9 * _thump(t, 55, 9) + 0.22 * stab * min(1.0, t / 0.01)
    return _render(0.8, f)


def thunder() -> list[float]:
    """Lightning (client/lighting.py): a sharp crack, then a long low rumble rolling away.
    Uses its own random.Random, so adding it changes no other file."""
    local = random.Random(91)
    seconds = 4.5
    white = [local.uniform(-1, 1) for _ in range(int(seconds * RATE))]
    rumble = _lowpass(_lowpass(white, 0.995), 0.99)
    peak = max(abs(v) for v in rumble) or 1.0
    out = []
    for i, (w, r) in enumerate(zip(white, rumble)):
        t = i / RATE
        crack = w * math.exp(-t * 18) * 0.8
        roll = (r / peak) * min(1.0, t / 0.25) * math.exp(-t * 0.9) * (0.75 + 0.25 * math.sin(2 * math.pi * 1.7 * t))
        out.append(crack + 1.2 * roll + 0.4 * _thump(t - 0.05, 40, 3))
    return out


# ================================================================== v10: menus, buttons and holes
# Each recipe below uses its own random.Random (or none), so adding them changes no other file.
def _fade_tail(samples: list[float], seconds: float = 0.04) -> list[float]:
    """Fade the last ``seconds`` out (no click when a short sound stops)."""
    n = min(len(samples), int(seconds * RATE))
    return samples[:len(samples) - n] + [v * (n - i) / n for i, v in enumerate(samples[len(samples) - n:])]


def ui_click() -> list[float]:
    """Button press: a deep, short metallic clank (inharmonic partials over a low knock), 0.25 s."""
    def f(t: float) -> float:
        ring = sum(a * math.sin(2 * math.pi * hz * t) * math.exp(-t * d)
                   for hz, a, d in ((182.0, 0.5, 22), (431.0, 0.35, 30), (697.0, 0.25, 38), (1131.0, 0.15, 55)))
        return 0.55 * ring + 0.7 * _thump(t, 70, 30)
    return _render(0.25, f)


def ui_hover() -> list[float]:
    """Focus moves: a soft low wooden thud with a faint creak on top, 0.16 s."""
    def f(t: float) -> float:
        creak = 0.08 * math.sin(2 * math.pi * (310 + 60 * t) * t) * (0.5 + 0.5 * math.sin(2 * math.pi * 55 * t))
        return 0.6 * _thump(t, 95, 26) + creak * math.exp(-t * 18)
    return _render(0.16, f)


def ui_back() -> list[float]:
    """Back / Cancel / Leave: a darker sound, a heavy muffled door knock (two low knocks), 0.28 s."""
    local = random.Random(101)
    knock = [0.8 * _thump(i / RATE, 62, 34) + 0.25 * local.uniform(-1, 1) * math.exp(-(i / RATE) * 120)
             for i in range(int(0.14 * RATE))]
    return _fade_tail(_lowpass(_mix(knock, _delay([0.75 * v for v in knock], 0.13)), 0.55))


def ui_error() -> list[float]:
    """Invalid action (bad room code, locked Start): a low dissonant error buzz, 0.24 s."""
    def f(t: float) -> float:
        sq = math.copysign(1, math.sin(2 * math.pi * 98 * t)) + math.copysign(1, math.sin(2 * math.pi * 104 * t))
        return 0.22 * sq * min(1.0, t / 0.008) * math.exp(-t * 7)
    return _fade_tail(_lowpass(_render(0.24, f), 0.6))


def fall_crash() -> list[float]:
    """Falling through the floor: boards cracking, a crash of splinters and a deep thud, 1.2 s."""
    local = random.Random(211)
    out = []
    for i in range(int(1.2 * RATE)):
        t = i / RATE
        crack = local.uniform(-1, 1) * (math.exp(-t * 40) + 0.6 * math.exp(-max(0.0, t - 0.09) * 25) * (t > 0.09))
        splinters = 0.0
        for k in range(5):                      # dry splinter ticks
            start = 0.12 + 0.11 * k
            if start <= t < start + 0.03:
                splinters += 0.5 * local.uniform(-1, 1) * math.exp(-(t - start) * 90)
        out.append(0.7 * crack + splinters + 1.1 * _thump(t - 0.18, 45, 5) + 0.6 * _thump(t - 0.05, 80, 16))
    return _fade_tail(out, 0.1)


def groan() -> list[float]:
    """The fallen Survivor groans: a low, breathy, vibrato 'uhhh' falling in pitch, 1.1 s."""
    local = random.Random(223)
    def f(t: float) -> float:
        pitch = 125 - 30 * t + 3 * math.sin(2 * math.pi * 5.5 * t)
        voice = sum(math.sin(2 * math.pi * pitch * k * t) / k for k in range(1, 7))
        env = min(1.0, t / 0.12) * math.exp(-max(0.0, t - 0.5) * 3.5)
        return 0.32 * voice * env + 0.05 * local.uniform(-1, 1) * env
    return _fade_tail(_lowpass(_render(1.1, f), 0.7), 0.1)


MENU_LOOP = 24.0   # seconds; every repeating part of the menu track fits a whole number of times


def menu_music() -> list[float]:
    """The menu track (24 s seamless loop): a slow low heartbeat-like pulse, high eerie strings, a
    detuned music box and distant whispers. Notes and whispers that ring past the end wrap around to
    the start, so the loop has no seam."""
    local = random.Random(307)
    n = int(MENU_LOOP * RATE)
    out = [0.0] * n

    def add(start: float, samples: list[float]) -> None:   # wrap-around mixing
        s0 = int(start * RATE)
        for i, v in enumerate(samples):
            out[(s0 + i) % n] += v

    def hz(f: float) -> float:                             # snap to a whole number of cycles per loop
        return round(f * MENU_LOOP) / MENU_LOOP

    strings = [hz(f) for f in (1318.5, 1324.0, 987.8, 659.3)]
    for i in range(n):
        t = i / RATE
        swell = 0.55 + 0.45 * math.sin(2 * math.pi * t / MENU_LOOP - math.pi / 2)     # one swell per loop
        trem = 0.6 + 0.4 * math.sin(2 * math.pi * t / 4.0)                             # slow tremolo (4 s)
        high = 0.035 * trem * swell * sum(math.sin(2 * math.pi * f * t) for f in strings[:3])
        low = 0.05 * math.sin(2 * math.pi * hz(55.0) * t) * (0.6 + 0.4 * math.sin(2 * math.pi * t / 6.0))
        alto = 0.012 * swell * math.sin(2 * math.pi * strings[3] * t)                  # a lower string
        out[i] += high + low + alto
    beat = _render(0.6, lambda t: 0.55 * _thump(t, 44, 11) + 0.35 * _thump(t - 0.22, 40, 11))
    for k in range(int(MENU_LOOP / 1.6)):                  # lub-dub every 1.6 s: 15 per loop
        add(k * 1.6, beat)
    tune = [(0.0, 659.3), (0.8, 587.3), (1.6, 523.3), (2.4, 493.9), (3.6, 523.3), (4.4, 440.0),
            (6.0, 415.3), (6.8, 440.0), (8.0, 493.9)]      # a slow minor music-box line, twice per loop
    for rep in (0.0, 12.0):
        for at, f in tune:
            detune = 1.0 + local.uniform(-0.012, 0.012)    # an old, out-of-tune music box
            note = _render(1.4, lambda t, f=f * detune: 0.12 * math.exp(-t * 3.2) * (
                math.sin(2 * math.pi * f * t) + 0.4 * math.sin(2 * math.pi * f * 2.76 * t) * math.exp(-t * 6)
                + 0.2 * math.sin(2 * math.pi * f * 5.4 * t) * math.exp(-t * 10)))
            add(rep + at + 0.5, note)
    for start in (3.0, 9.5, 15.0, 20.5):                    # distant whispers, low-passed and quiet
        seconds = 1.8
        breath = _lowpass([local.uniform(-1, 1) for _ in range(int(seconds * RATE))], 0.8)
        syll = [0.05 * v * max(0.0, math.sin(2 * math.pi * 3.3 * (i / RATE))) ** 2
                * math.sin(math.pi * i / len(breath)) for i, v in enumerate(breath)]
        add(start, syll)
    return out


# ================================================================== v11: the Hunter's room barrier
def barrier_thud() -> list[float]:
    """The Hunter bumps into a room shut to him: a short, dull, padded thud with a faint chain clink, 0.22 s."""
    local = random.Random(311)
    def f(t: float) -> float:
        body = 0.85 * _thump(t, 55, 24) + 0.35 * _thump(t, 110, 40)
        clink = 0.05 * math.sin(2 * math.pi * 1870 * t) * math.exp(-max(0.0, t - 0.03) * 60) * (t > 0.03)
        return body + clink + 0.08 * local.uniform(-1, 1) * math.exp(-t * 90)
    return _fade_tail(_lowpass(_render(0.22, f), 0.5))


# ================================================================== v13: prop-bump materials
def bump_chain() -> list[float]:
    """Chains: a bright clink-clink of links, then a short jangle settling, 0.6 s (own seed)."""
    local = random.Random(1301)
    def link(f: float, gain: float) -> list[float]:
        return _render(0.25, lambda t: gain * (math.sin(2 * math.pi * f * t) + 0.5 * math.sin(2 * math.pi * f * 2.7 * t))
                       * math.exp(-t * 22))
    hits = [_delay(link(local.uniform(2200, 3400), 0.3 * (0.85 ** k)), k * 0.055 + local.uniform(0, 0.02))
            for k in range(7)]
    return _fade_tail(_mix(*hits))


def bump_stone() -> list[float]:
    """Rubble: a dull knock and small stones trickling and crumbling, 0.5 s (own seed)."""
    local = random.Random(1302)
    knock = _render(0.2, lambda t: 0.7 * _thump(t, 90, 30))
    grit = [_delay(_render(0.04, lambda t, f=local.uniform(500, 1300): 0.22 * math.sin(2 * math.pi * f * t)
                           * math.exp(-t * 90)), local.uniform(0.02, 0.4)) for _ in range(12)]
    crumble = _lowpass([local.uniform(-1, 1) * math.exp(-i / RATE * 9) * 0.35 for i in range(int(0.45 * RATE))], 0.6)
    return _fade_tail(_mix(knock, crumble, *grit))


# ================================================================== v12: The Maze
def howl() -> list[float]:
    """A distant wolf-like howl: a breathy tone rising, holding with vibrato and sliding down, 3 s."""
    local = random.Random(401)
    out, phase = [], 0.0
    seconds = 3.0
    for i in range(int(seconds * RATE)):
        t = i / RATE
        rise = min(1.0, t / 0.7)
        fall = max(0.0, (t - 1.9) / 1.1)
        freq = 330 + 230 * rise - 200 * fall ** 1.5 + 9 * math.sin(2 * math.pi * 5.2 * t) * rise
        phase += 2 * math.pi * freq / RATE
        env = math.sin(math.pi * min(1.0, t / seconds)) ** 0.7
        tone = math.sin(phase) + 0.35 * math.sin(2 * phase) + 0.12 * math.sin(3 * phase)
        out.append(0.35 * env * (tone + 0.25 * local.uniform(-1, 1)))
    dry = _lowpass(out, 0.55)
    return _mix(dry, _delay([0.35 * v for v in dry], 0.21), _delay([0.18 * v for v in dry], 0.47))


def maze_wind() -> list[float]:
    """10 s seamless wind loop for The Maze: hollow band noise in slow gusts (the end meets the start)."""
    local = random.Random(402)
    seconds = 10.0
    n = int(seconds * RATE)
    raw = [local.uniform(-1, 1) for _ in range(n)]
    lo = hi = 0.0
    band = []
    for _ in range(2):                    # run twice so the filters are settled when the loop wraps
        band = []
        for v in raw:
            lo += 0.04 * (v - lo)
            hi += 0.004 * (lo - hi)
            band.append(lo - hi)
    out = []
    for i, v in enumerate(band):
        t = i / RATE
        gust = 0.55 + 0.3 * math.sin(2 * math.pi * t / 5.0) + 0.15 * math.sin(2 * math.pi * t / 2.5 + 1.0)
        out.append(4.0 * v * gust)
    return out


def wood_creak() -> list[float]:
    """Rotten planks creaking under weight: a slow, scratchy stick-slip groan, 1.1 s."""
    local = random.Random(403)
    out, phase = [], 0.0
    for i in range(int(1.1 * RATE)):
        t = i / RATE
        freq = 140 + 60 * math.sin(2 * math.pi * 0.9 * t) + 20 * local.uniform(-1, 1)
        phase += 2 * math.pi * freq / RATE
        pulse = 1.0 if math.sin(phase) > 0.85 else -0.15
        out.append(0.5 * pulse * math.sin(math.pi * t / 1.1) ** 0.6)
    return _fade_tail(_lowpass(out, 0.6))


def warp_whoosh() -> list[float]:
    """Room exit warp: a fast airy rush sweeping down with a soft sub thump at the end, 0.55 s."""
    local = random.Random(404)
    seconds = 0.55
    out, lo = [], 0.0
    for i in range(int(seconds * RATE)):
        t = i / RATE
        k = 0.5 - 0.42 * t / seconds              # the filter closes: the rush sweeps downward
        lo += k * (local.uniform(-1, 1) - lo)
        env = math.sin(math.pi * t / seconds) ** 1.5
        out.append(0.9 * lo * env + 0.6 * _thump(t - 0.38, 48, 18))
    return _fade_tail(out)


def potion_pickup() -> list[float]:
    """Picking up a potion: a glassy clink and two bright rising chimes, 0.6 s."""
    def chime(t: float, f: float) -> float:
        if t < 0:
            return 0.0
        return 0.3 * math.exp(-t * 7) * (math.sin(2 * math.pi * f * t) + 0.3 * math.sin(2 * math.pi * f * 2.76 * t))
    return _fade_tail(_render(0.6, lambda t: chime(t, 1568) + chime(t - 0.09, 2093) + chime(t - 0.18, 2637)))


def potion_drink() -> list[float]:
    """Drinking a potion: a cork pop, three gulps and a shimmering swell, 1.1 s."""
    local = random.Random(405)
    def f(t: float) -> float:
        pop = 0.6 * math.sin(2 * math.pi * 900 * t) * math.exp(-t * 80)
        gulps = sum(0.5 * _thump(t - 0.18 - k * 0.17, 180 - 20 * k, 30) for k in range(3))
        shimmer = 0.0
        if t > 0.62:
            u = t - 0.62
            shimmer = 0.12 * math.sin(math.pi * u / 0.48) * sum(math.sin(2 * math.pi * (880 + 300 * u) * m * u)
                                                                for m in (1, 1.5, 2))
        return pop + gulps + shimmer + 0.03 * local.uniform(-1, 1) * math.exp(-t * 20)
    return _fade_tail(_render(1.1, f))


SOUNDS: dict[str, Callable[[], list[float]]] = {
    # music and ambience loops
    "music_tense": music_tense, "ambient": ambient,
    # the Hunter's heavy steps
    "hunter_step": hunter_step, "axe_drag": axe_drag,
    # bumps and world noises
    "bump_bone": bump_bone, "bump_soft": bump_soft, "bump_wood": bump_wood, "bump_glass": bump_glass,
    "bump_cardboard": bump_cardboard, "bump_porcelain": bump_porcelain, "bump_metal": bump_metal,
    "bump_cloth": bump_cloth, "creak": creak, "rattle": rattle, "stairs_creak": stairs_creak, "lock": lock,
    "portal_whoosh": portal_whoosh, "portal_arrive": portal_arrive, "gasp": gasp,
    # Hunter, catches, traps, hiding
    "heartbeat": heartbeat, "sense": sense, "lantern": lantern, "scare": scare, "sting": sting,
    "death_sting": death_sting, "scream": scream, "growl": growl, "roar": roar, "smash": smash,
    "swing": swing, "splat": splat, "trap_snap": trap_snap, "trap_clang": trap_clang,
    "hide_in": hide_in, "hide_out": hide_out,
    # random haunted ambience
    "whisper": whisper, "child_laugh": child_laugh, "drip": drip, "clock_tick": clock_tick,
    "wind_gust": wind_gust, "branch_creak": branch_creak, "buzz": buzz,
    # round flow and UI
    "beep": beep, "horn": horn, "win_survivors": win_survivors, "win_hunter": win_hunter,
    "ui_click": ui_click, "ui_hover": ui_hover, "nack": nack,
    # v8: someone was caught (keep last: it uses no randomness, so the files above stay the same)
    "caught_sting": caught_sting,
    # lighting: lightning strikes (own seed, so nothing above changes)
    "thunder": thunder,
    # v10: button sounds, falling into a hole, the menu track (own seeds)
    "ui_back": ui_back, "ui_error": ui_error, "fall_crash": fall_crash, "groan": groan,
    "menu_music": menu_music,
    # v11: the Hunter pushes against a room on cooldown (own seed)
    "barrier_thud": barrier_thud,
    # v12: The Maze (own seeds): howls, wind loop, creaking wood, the warp and the potions
    "howl": howl, "maze_wind": maze_wind, "wood_creak": wood_creak, "warp_whoosh": warp_whoosh,
    "potion_pickup": potion_pickup, "potion_drink": potion_drink,
    # v13: prop-bump materials (own seeds): chains clink, rubble crumbles
    "bump_chain": bump_chain, "bump_stone": bump_stone,
}

# Heard from a distance / the other floor: also written as a muffled <name>_far.wav
FAR = ("hunter_step", "creak", "rattle", "stairs_creak", "portal_whoosh", "gasp", "scream",
       "bump_bone", "bump_soft", "bump_wood", "bump_glass", "bump_cardboard", "bump_porcelain",
       "bump_metal", "bump_cloth", "fall_crash", "bump_chain", "bump_stone")


def muffled(samples: list[float]) -> list[float]:
    """Through a floor: twice low-passed (no highs left) and at half the level."""
    return [0.5 * v for v in _lowpass(_lowpass(samples, 0.85), 0.85)]


def main(names: list[str]) -> None:
    """Write every sound in SOUNDS (plus the muffled _far variants) and the music tracks;
    with names, only those (``python -m tools.make_sounds ambient music/cellar``)."""
    from tools import make_music  # imported here: make_music uses this module's helpers
    for name, recipe in SOUNDS.items():
        if names and name not in names:
            continue
        samples = recipe()
        _write(name, samples)
        if name in FAR:
            _write(f"{name}_far", muffled(samples))
    tracks = [n.removeprefix("music/") for n in names if n.startswith("music/")]
    if not names or tracks:
        make_music.main(tracks)


if __name__ == "__main__":
    import sys
    main(sys.argv[1:])
