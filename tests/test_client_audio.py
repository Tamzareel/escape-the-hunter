"""Client sound (v7): the engine never crashes, positional math, settings, and which sound the
director plays for which message. Rules about *who hears what* are tested on the server side
(tests/test_sound_rules.py)."""
from __future__ import annotations

import math
import os
import random
import struct
import wave

os.environ.setdefault("SDL_AUDIODRIVER", "dummy")  # tests must run on machines without a sound card

import pygame
import pytest

from client.audio import AMBIENCE, SOUND_DIR, TENSE, Audio, Volumes, music_tracks, stereo, track_label
from client.main import heartbeat_interval, heartbeat_label, track_choice, volume_bar
from client.sound_director import NOISE_SOUNDS, POUNDING_HEARTBEAT_INTERVAL, SCARE_COOLDOWN, SoundDirector
from common.house_map import HouseMap
from tools.make_music import TRACKS
from tools.make_sounds import FAR, SOUNDS


# --- engine: never crash -------------------------------------------------------------------------
def test_missing_sound_files_are_skipped(tmp_path) -> None:
    audio = Audio(folder=tmp_path, settings_path=tmp_path / "s.json")   # empty folder: every sound missing
    audio.play("heartbeat", 0.5)
    audio.play_at("creak", (10, 10), 0, (0, 0), 0)
    audio.loop(AMBIENCE, "ambient", 0.3)
    audio.music(0.5)                        # no music folder: silence
    audio.ui("ui_click")
    audio.stop_loop(AMBIENCE)
    assert audio.current_track() is None and audio.next_track() is None
    assert audio._sounds.get("heartbeat") is None and not audio.has("creak")


def test_broken_sound_file_is_skipped(tmp_path) -> None:
    (tmp_path / "creak.wav").write_bytes(b"this is not a wav file")
    audio = Audio(folder=tmp_path, settings_path=tmp_path / "s.json")
    audio.play("creak")                     # no exception
    assert not audio.has("creak") or not audio.enabled


def test_no_audio_device_means_silence(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    def broken_init(*args, **kwargs) -> None:
        raise pygame.error("no audio device")
    monkeypatch.setattr(pygame.mixer, "get_init", lambda: None)
    monkeypatch.setattr(pygame.mixer, "init", broken_init)
    audio = Audio(settings_path=tmp_path / "s.json")
    assert not audio.enabled
    audio.play("heartbeat")                 # no exception
    audio.loop(AMBIENCE, "ambient", 0.3)
    audio.music(0.5)
    audio.toggle_mute()


def test_every_generated_sound_is_in_the_assets_folder() -> None:
    names = set(SOUNDS) | {f"{n}_far" for n in FAR}
    missing = [n for n in names if not (SOUND_DIR / f"{n}.wav").is_file()]
    assert not missing, f"run python -m tools.make_sounds: {missing}"
    with wave.open(str(SOUND_DIR / "music_tense.wav")) as w:
        assert w.getnframes() == w.getframerate() * 16


def _samples(path) -> tuple[list[float], int]:
    with wave.open(str(path)) as w:
        raw, rate = w.readframes(w.getnframes()), w.getframerate()
    return [v / 32768 for v in struct.unpack(f"<{len(raw) // 2}h", raw)], rate


@pytest.mark.parametrize("track", [t.name for t in TRACKS])
def test_music_tracks_are_long_seamless_loops_with_swells_and_gaps(track: str) -> None:
    s, rate = _samples(SOUND_DIR / "music" / f"{track}.wav")
    assert 60 <= len(s) / rate <= 90
    steps = sorted(abs(s[i + 1] - s[i]) for i in range(0, len(s) - 1, 7))
    assert abs(s[-1] - s[0]) < steps[int(len(steps) * 0.99)]    # the seam is no bigger than a normal step
    win = int(2.5 * rate)
    db = [10 * math.log10(max(1e-12, sum(x * x for x in s[i:i + win]) / win)) for i in range(0, len(s) - win, win)]
    assert max(db) - min(db) > 15                                # real swells and near-silent gaps
    highs = sum((s[i + 1] - s[i]) ** 2 for i in range(len(s) - 1)) / sum(x * x for x in s)
    assert highs < 0.02                                          # tones, not a noise wash


def test_real_assets_load_when_audio_works(tmp_path) -> None:
    audio = Audio(settings_path=tmp_path / "s.json")
    if not audio.enabled:
        pytest.skip("no mixer on this machine")
    assert audio.has("heartbeat") and audio.has("bump_bone") and audio.has("hunter_step_far")


# --- positional sound ------------------------------------------------------------------------------
def test_stereo_volume_and_pan() -> None:
    assert stereo(0, 0) == (1.0, 1.0)                          # on top of you: full, both ears
    left, right = stereo(300, 0)
    assert right > left > 0                                    # to the right: louder in the right ear
    left, right = stereo(-300, 0)
    assert left > right > 0
    near, far = stereo(0, 100), stereo(0, 500)
    assert near[0] == near[1] and near[0] > far[0] > 0         # straight ahead: centred, fades with distance
    assert stereo(0, 800) == (0.0, 0.0)                        # beyond hearing range: silent


class FakeAudio:
    """Records what would be played (no mixer needed)."""

    def __init__(self) -> None:
        self.played: list[tuple] = []
        self.loops: dict[int, tuple[str, float]] = {}

    def play(self, name: str, volume: float = 1.0, group: str = "sfx") -> None:
        self.played.append(("play", name, volume))

    def play_at(self, name, source, source_floor, listener, listener_floor, volume=1.0, hear=700.0) -> None:
        self.played.append(("at", name, volume, source_floor != listener_floor))

    def ui(self, name: str, volume: float | None = None) -> None:
        self.played.append(("ui", name, volume))

    def loop(self, channel_id: int, name: str, volume: float, group: str = "music") -> None:
        self.loops[channel_id] = (name, volume)

    def stop_loop(self, channel_id: int) -> None:
        self.loops.pop(channel_id, None)

    def music(self, volume: float) -> None:
        self.music_volume = volume

    def scene(self, name: str) -> None:
        self.scene_name = name

    def names(self) -> list[str]:
        return [p[1] for p in self.played]


def test_other_floor_plays_the_muffled_variant(tmp_path) -> None:
    audio = Audio(settings_path=tmp_path / "s.json")
    if not audio.enabled:
        pytest.skip("no mixer on this machine")
    started = []
    audio._start = lambda name, left, right, group: started.append((name, round(left, 2), round(right, 2)))
    audio.play_at("creak", (100, 0), 1, (0, 0), 0)
    audio.play_at("creak", (100, 0), 0, (0, 0), 0)
    (far_name, fl, fr), (near_name, nl, nr) = started
    assert far_name == "creak_far" and near_name == "creak" and fr < nr


# --- settings -----------------------------------------------------------------------------------------
def test_volumes_save_load_and_mute(tmp_path) -> None:
    path = tmp_path / "client_settings.json"
    audio = Audio(folder=tmp_path, settings_path=path)
    audio.set_volume("music", 0.25)
    audio.set_volume("sfx", 1.7)                               # clamped
    assert audio.toggle_mute() is True
    loaded = Volumes.load(path)
    assert (loaded.music, loaded.sfx, loaded.muted) == (0.25, 1.0, True)
    assert loaded.gain("sfx") == 0.0                           # muted: everything silent
    loaded.muted = False
    assert loaded.gain("music") == pytest.approx(loaded.master * 0.25)
    assert loaded.gain("ui") == pytest.approx(loaded.master * 1.0)   # UI follows the SFX slider
    assert loaded.track == "haunted_house"                             # the default track
    (tmp_path / "broken.json").write_text("{not json")
    assert Volumes.load(tmp_path / "broken.json") == Volumes()    # broken file: defaults
    assert volume_bar(0.8, False) == "||||||||--  80%" and volume_bar(0.0, True).startswith("MUTED")


# --- the director: which sound for which message -------------------------------------------------------
@pytest.fixture()
def director() -> tuple[SoundDirector, FakeAudio]:
    fake = FakeAudio()
    return SoundDirector(fake, HouseMap(), random.Random(3)), fake


def state(role: str = "SURVIVOR", phase: str = "ROUND", hunter_visible: bool = False, **you) -> dict:
    me = {"id": 1, "x": 500.0, "y": 600.0, "floor": 0, "room": "living_room", "alive": True, "hidden": False,
          "climbing": None, "teleporting": None, "inspecting": None, **you}
    players = [dict(me, role=role)]
    if hunter_visible:
        players.append({"id": 2, "x": 700.0, "y": 600.0, "floor": 0, "role": "HUNTER"})
    return {"phase": phase, "role": role, "you": me, "visible_players": players, "danger": 0.0,
            "time_left": 200.0, "head_start_left": 0.0}


def test_every_sound_the_director_uses_exists() -> None:
    used = set(NOISE_SOUNDS.values()) | {f"bump_{m}" for m in ("bone", "soft", "wood", "glass", "cardboard",
                                                                "porcelain", "metal", "cloth", "chain", "stone")}
    used |= {"music_tense", "ambient", "sting", "hunter_step", "axe_drag", "heartbeat",
             "hide_in", "hide_out", "growl", "smash", "swing", "splat", "death_sting", "scream", "trap_clang",
             "roar", "trap_snap", "portal_arrive", "lock", "sense", "lantern", "gasp", "horn", "win_hunter",
             "win_survivors", "ui_click", "ui_hover", "nack", "beep", "buzz", "whisper", "child_laugh", "drip",
             "clock_tick", "wind_gust", "branch_creak", "caught_sting"}
    assert used <= set(SOUNDS)


def test_noises_map_to_sounds_with_material_and_muffling(director) -> None:
    d, fake = director
    d.noise({"kind": "bump", "material": "bone", "x": 10, "y": 0, "floor": 0, "strength": 1.0, "loud": True},
            (0, 0), 0)
    d.noise({"kind": "bump", "material": "glass", "x": 10, "y": 0, "floor": 0, "strength": 1.0, "loud": False},
            (0, 0), 0)
    d.noise({"kind": "step", "x": 10, "y": 0, "floor": 0, "strength": 1.0}, (0, 0), 0)   # a ripple only
    d.noise({"kind": "door", "x": 10, "y": 0, "floor": 0, "strength": 0.5, "via_stairs": True}, (0, 0), 0)
    (_, bone, loud, _), (_, glass, soft, _), (_, door, _, muffled) = fake.played
    assert (bone, glass, door) == ("bump_bone", "bump_glass", "creak")
    assert soft < loud and muffled                             # sneaking bump quieter; via stairs muffled


def test_jump_scare_when_the_hunter_appears_with_cooldown(director) -> None:
    d, fake = director
    d.frame(state(), 10.0, {})
    d.frame(state(hunter_visible=True), 10.1, {})              # he appears: sting
    assert fake.names().count("sting") == 1 and d.jump_scare_at == 10.1
    d.frame(state(), 11.0, {})
    d.frame(state(hunter_visible=True), 12.0, {})              # again within 10 s: no spam
    assert fake.names().count("sting") == 1
    d.frame(state(), 10.2 + SCARE_COOLDOWN, {})
    d.frame(state(hunter_visible=True), 10.3 + SCARE_COOLDOWN, {})
    assert fake.names().count("sting") == 2
    d.frame(state(role="HUNTER", hunter_visible=True), 40.0, {})   # never for the Hunter himself
    assert fake.names().count("sting") == 2


def test_survivor_footsteps_are_silent_but_the_hunter_stomps(director) -> None:
    d, fake = director
    for i in range(20):                                        # a Survivor walking: no step sound at all
        d.frame(state(x=500.0 + i * 20, room="kitchen"), 10 + i * 0.1, {})
    assert not [n for n in fake.names() if "step" in n]
    for i in range(20):                                        # playing the Hunter: your own heavy stomp
        d.frame(state(role="HUNTER", x=500.0 + i * 20), 20 + i * 0.1, {})
    assert fake.names().count("hunter_step") >= 3


def test_hiding_inspecting_and_trap_sounds(director) -> None:
    d, fake = director
    d.frame(state(), 1.0, {})
    d.frame(state(hidden=True), 1.1, {})
    d.frame(state(hidden=False), 1.2, {})
    d.frame(state(role="HUNTER", inspecting={"spot_id": "x", "left": 0.9}), 1.3, {})
    d.ack("ACK", {"kind": "trap"})
    d.ack("NACK", {"kind": "hide", "reason": "spot occupied"})
    names = fake.names()
    assert {"hide_in", "hide_out", "growl", "trap_snap", "nack"} <= set(names)


def test_event_sounds(director) -> None:
    d, fake = director
    d.event({"kind": "caught", "player_id": 1, "hunter_id": 2}, 1, None, (0, 0), 0, 5.0)
    d.event({"kind": "trap_triggered"}, 1, None, (0, 0), 0, 5.0)
    d.event({"kind": "teleported"}, 1, None, (0, 0), 0, 5.0)
    wardrobe = next(s for s in d.house.spots if s.kind == "wardrobe")
    d.event({"kind": "inspect_empty", "spot_id": wardrobe.id}, 2, None, (0, 0), 0, 5.0)
    d.frame(None, 6.0, {})                                   # delayed splat, roar
    names = fake.names()
    assert {"swing", "death_sting", "trap_clang", "portal_arrive", "smash", "splat", "roar"} <= set(names)
    assert "scream" not in names                             # the victim hears the death sting instead
    assert "caught_sting" not in names
    fake.played.clear()
    d.event({"kind": "caught", "player_id": 3, "hunter_id": 2}, 1, None, (0, 0), 0, 7.0)   # someone else
    assert "caught_sting" in fake.names() and "death_sting" not in fake.names()


def test_music_tense_layer_and_countdown_beeps(director) -> None:
    d, fake = director
    d.frame(state(phase="LOBBY"), 1.0, {}, countdown_left=2.9)
    d.frame(state(phase="LOBBY"), 1.05, {}, countdown_left=2.85)
    d.frame(state(phase="LOBBY"), 2.0, {}, countdown_left=1.9)
    assert fake.names().count("beep") == 2                   # one per second: "3", "2"
    assert fake.scene_name == "menu"                        # v10: the lobby plays the menu track
    st = state()
    st["time_left"] = 45.0                                   # last minute: the tense layer fades in
    for i in range(40):
        d.frame(st, 3.0 + i * 0.1, {})
    assert fake.scene_name == "game" and fake.loops[TENSE][1] > 0.3
    st["time_left"] = 200.0
    for i in range(150):               # ~2 s fade, then the loop stops
        d.frame(st, 8.0 + i * 0.1, {})
    assert TENSE not in fake.loops


def _tone(path, seconds: float = 0.5) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(22050)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 10))) for i in range(int(seconds * 22050))))


def test_music_track_choice_saved_and_new_files_picked_up(tmp_path) -> None:
    music = tmp_path / "music"
    music.mkdir()
    _tone(music / "b_track.wav")
    _tone(music / "a_track.wav")
    (music / "notes.txt").write_text("not music")
    settings = tmp_path / "s.json"
    audio = Audio(folder=tmp_path, settings_path=settings)
    assert music_tracks(music) == ["a_track", "b_track"] and track_label("a_track") == "A track"
    assert audio.current_track() == "a_track"                   # the default isn't there: the first one
    assert audio.next_track() == "b_track" and Volumes.load(settings).track == "b_track"
    _tone(music / "c_track.wav")                                 # dropped in while the game runs
    assert audio.next_track() == "c_track" and audio.next_track(-1) == "b_track"
    assert track_choice(audio) == "B track  (2/3)"
    if audio.enabled:
        audio.music(0.5)
        assert audio._music_playing == "b_track"
        (music / "broken.ogg").write_bytes(b"not an ogg")
        audio.next_track()
        audio.volumes.track = "broken"
        audio.music(0.5)                                         # fails: warned, skipped, no crash
        assert "broken" in audio._bad_tracks and audio.current_track() != "broken"
        audio.stop_music()


def test_heartbeat_has_only_calm_and_pounding() -> None:
    """v19: two intervals, two words, never fast or racing."""
    assert POUNDING_HEARTBEAT_INTERVAL == 0.65                    # ~90 bpm: tense, not frantic
    assert {heartbeat_interval(d / 20) for d in range(21)} == {1.2, 0.65}
    assert heartbeat_interval(0.0) == pytest.approx(1.2) and heartbeat_interval(1.0) == pytest.approx(0.65)
    assert heartbeat_interval(1.0) < heartbeat_interval(0.0) * 0.6   # pounding is still clearly faster
    assert {heartbeat_label(d / 20) for d in range(21)} == {"calm", "pounding"}
    assert heartbeat_label(0.0) == "calm" and heartbeat_label(1.0) == "pounding"
