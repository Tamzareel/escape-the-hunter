"""Which sound to play when (client only). Rules stay on the server: this module only *reacts* to
what the client already receives (STATE, EVENT, ACK/NACK, LOBBY, ROUND_START/END) and to the local
player's own movement and menu clicks. It never sends anything. client/audio.py plays the sounds.

Positional sounds come from STATE.noises (the server already decided who may hear them, PROTOCOL.md
"Noise"); everything else is about the local player (hiding, the jump scare...).
Survivors' footsteps make no sound: ``step`` noises (v22: only sent while the Hunter's Sense runs) are only
drawn as ripples (client/renderer.py). Bumps play ``bump_<material>`` placed and panned (``noise``).
"""
from __future__ import annotations

import math
import random
from typing import Any, Protocol

from client.audio import AMBIENCE, TENSE

T = 48  # tile size (px)

WARDROBE_KINDS = ("wardrobe", "coat_closet", "linen_closet", "pantry", "broken_closet", "china_cabinet",
                  "tool_cabinet", "cupboard", "linen_cupboard", "cabinet", "shoe_cabinet", "dresser")
NOISE_SOUNDS = {"door": "creak", "portal": "portal_whoosh", "breath": "gasp",
                "rattle": "rattle", "stairs": "stairs_creak",
                "fall": "fall_crash"}  # bump -> bump_<material>; step: silent
SCARE_COOLDOWN = 10.0        # s between two Hunter-appears stings for the same Survivor
HUNTER_STEP_PX = 62.0        # the Hunter's long heavy stride
AMBIENCE_GAP = (20.0, 60.0)  # s between random haunted sounds in a round
MAZE_AMBIENCE_GAP = (10.0, 30.0)   # v12: The Maze is outdoors: howls, dripping water, creaking wood
                                   # (one-shots only, no constant ambience loop)
MAZE_SOUNDS = ["howl", "howl", "drip", "drip", "wood_creak", "wood_creak", "wind_gust", "branch_creak", "whisper"]
TENSE_AT = 60.0              # the tense music layer fades in for the last minute
CALM_BEAT = 1.2              # v19: seconds between heartbeats when calm (50 bpm)
POUNDING_HEARTBEAT_INTERVAL = 0.65   # seconds between heartbeats when pounding (~90 bpm: tense, not frantic)
CALM_VOLUME = 0.25
POUNDING_VOLUME = 1.0
NOISE_RANGE = 10_000.0       # noises: the server already set the loudness, only pan them


class AudioLike(Protocol):
    """What the director needs from client.audio.Audio (a fake in tests)."""

    def play(self, name: str, volume: float = 1.0, group: str = "sfx") -> None: ...
    def play_at(self, name: str, source: tuple[float, float], source_floor: int, listener: tuple[float, float],
                listener_floor: int, volume: float = 1.0, hear: float = ...) -> None: ...
    def ui(self, name: str, volume: float | None = None) -> None: ...
    def scene(self, name: str) -> None: ...
    def loop(self, channel_id: int, name: str, volume: float, group: str = "music") -> None: ...
    def stop_loop(self, channel_id: int) -> None: ...


class SoundDirector:
    """Turns game messages and local movement into sounds. Call ``frame`` once per rendered frame."""

    def __init__(self, audio: AudioLike, house, rng: random.Random | None = None) -> None:
        self.audio = audio
        self.house = house
        self.rng = rng or random.Random()
        self.jump_scare_at = -100.0     # main.py shakes / flashes the screen right after this
        self._scare_ready_at = 0.0
        self._hunter_was_visible = False
        self._last_pos: tuple[float, float] | None = None
        self._walked = 0.0
        self._hunter_last: tuple[float, float] | None = None
        self._hunter_walked = 0.0
        self._hunter_steps = 0
        self._danger = 0.0
        self._danger_changed_at = -100.0
        self._next_hunter_step = 0.0
        self._next_beat = 0.0
        self._beat_danger = 0.0          # the danger of the last frame (calm -> pounding beats at once)
        self.last_beat = -10.0          # main.py pulses the vignette with the heartbeat
        self._was_hidden = False
        self._was_inspecting = False
        self._was_climbing = False
        self._next_ambience = 0.0
        self._tense = 0.0
        self._last_frame = 0.0
        self._beeped: int | None = None
        self._burst_seen = 0.0
        self._queued: list[tuple[float, str, float]] = []   # (when, name, volume): delayed one-shots

    # ------------------------------------------------------------------ every frame
    def frame(self, st: dict[str, Any] | None, now: float, positions: dict[int, tuple[float, float]],
              countdown_left: float | None = None, flicker_burst: float = 0.0) -> None:
        """Music, loops, the Hunter's steps, heartbeat, jump scare, hiding, ambience, beeps."""
        dt = min(0.1, max(0.0, now - self._last_frame)) if self._last_frame else 0.0
        self._last_frame = now
        self._play_queued(now)
        in_round = bool(st and st["phase"] == "ROUND")
        self.audio.scene("game" if in_round else "menu")  # v10: lobby / end screen = the menu track
        self.audio.music(0.55)                             # (crossfaded over 2 s)
        if self.maze:                                      # v12: no constant loop on The Maze (the wind
            self.audio.stop_loop(AMBIENCE)                 # hiss was too noisy); only the one-shots below
        else:
            self.audio.loop(AMBIENCE, "ambient", 0.3 if in_round else 0.15, "ambience")
        self._tense_layer(st, dt)
        self._countdown_beeps(countdown_left)
        if st is None:
            return
        me = st["you"]
        pos = positions.get(me["id"], (me["x"], me["y"]))
        if not in_round:
            self._hunter_was_visible = False
            self._next_ambience = now + self.rng.uniform(*self._gap) / 2
        self._hunter_own_steps(st, me, pos)
        self._hiding_and_climbing(st, me, pos)
        if in_round:
            self._jump_scare(st, me, now)
            self._hunter_footsteps(st, me, pos, positions, now)
            self._heartbeat(st, now)
            self._ambience(st, me, pos, now)
            if flicker_burst > self._burst_seen and flicker_burst > now:  # a new flicker burst began
                self.audio.play("buzz", 0.3)
            self._burst_seen = max(self._burst_seen, flicker_burst)

    def _play_queued(self, now: float) -> None:
        due = [q for q in self._queued if q[0] <= now]
        self._queued = [q for q in self._queued if q[0] > now]
        for _, name, volume in due:
            self.audio.play(name, volume)

    def _tense_layer(self, st: dict[str, Any] | None, dt: float) -> None:
        """Fade the tense layer in over ~2 s when the round has a minute left; out otherwise."""
        left = st.get("time_left") if st and st["phase"] == "ROUND" else None
        target = 1.0 if left is not None and left <= TENSE_AT else 0.0
        self._tense += (target - self._tense) * min(1.0, dt / 2.0) if dt else 0.0
        if self._tense > 0.01:
            self.audio.loop(TENSE, "music_tense", 0.55 * self._tense, "music")
        else:
            self.audio.stop_loop(TENSE)

    def _countdown_beeps(self, left: float | None) -> None:
        """3 - 2 - 1 beeps while the round countdown runs."""
        if left is None:
            self._beeped = None
            return
        second = math.ceil(left)
        if 1 <= second <= 3 and second != self._beeped:
            self._beeped = second
            self.audio.play("beep", 0.6, "ui")

    def _hunter_own_steps(self, st: dict[str, Any], me: dict[str, Any], pos: tuple[float, float]) -> None:
        """Playing the Hunter, you hear your own heavy stomp (Survivors' own steps are silent)."""
        moving_allowed = st["role"] == "HUNTER" and not me.get("climbing")
        if self._last_pos is None or not moving_allowed:
            self._last_pos, self._walked = pos, 0.0
            return
        d = math.dist(pos, self._last_pos)
        self._last_pos = pos
        if d > 60:          # stairs, portal, respawn: a jump, not a step
            return
        self._walked += d
        if self._walked >= HUNTER_STEP_PX:
            self._walked = 0.0
            self.audio.play("hunter_step", 0.35)

    def _hiding_and_climbing(self, st: dict[str, Any], me: dict[str, Any], pos: tuple[float, float]) -> None:
        hidden = bool(me.get("hidden"))
        if hidden != self._was_hidden and me.get("alive", True):
            self.audio.play("hide_in" if hidden else "hide_out", 0.45)  # only we hear our own rustle
        self._was_hidden = hidden
        inspecting = bool(me.get("inspecting"))
        if inspecting and not self._was_inspecting:
            self.audio.play("growl", 0.6)                                 # the Hunter growls at the spot
        self._was_inspecting = inspecting
        climbing = bool(me.get("climbing"))
        if climbing and not self._was_climbing and st["phase"] != "ROUND":
            self.audio.play("stairs_creak", 0.5)  # in a round the server's `stairs` noise plays it
        self._was_climbing = climbing

    def _jump_scare(self, st: dict[str, Any], me: dict[str, Any], now: float) -> None:
        """The Hunter just came into our view (in STATE now, not before): sting, at most every 10 s."""
        visible = any(p.get("role") == "HUNTER" for p in st["visible_players"] if p["id"] != me["id"])
        if st["role"] == "SURVIVOR" and me.get("alive") and visible and not self._hunter_was_visible \
                and now >= self._scare_ready_at and st.get("head_start_left", 0) <= 0:
            self.audio.play("sting", 1.0)
            self.jump_scare_at = now
            self._scare_ready_at = now + SCARE_COOLDOWN
        self._hunter_was_visible = visible

    def _hunter_footsteps(self, st: dict[str, Any], me: dict[str, Any], pos: tuple[float, float],
                          positions: dict[int, tuple[float, float]], now: float) -> None:
        """Survivors hear the Hunter's heavy steps (and his axe dragging) when he is close.

        If we can see him, the steps come from where he is. If not, only the server's ``danger``
        value tells us he is near: the steps play centred (no direction) while it keeps changing.
        """
        if st["role"] != "SURVIVOR" or not me.get("alive"):
            return
        hunter = next((p for p in st["visible_players"] if p.get("role") == "HUNTER"), None)
        if hunter is not None:
            hpos = positions.get(hunter["id"], (hunter["x"], hunter["y"]))
            if self._hunter_last is not None and math.dist(hpos, self._hunter_last) < 60:
                self._hunter_walked += math.dist(hpos, self._hunter_last)
            self._hunter_last = hpos
            if self._hunter_walked >= HUNTER_STEP_PX:
                self._hunter_walked = 0.0
                self._hunter_steps += 1
                floor = me.get("floor", 0)
                name = "axe_drag" if self._hunter_steps % 4 == 0 else "hunter_step"
                self.audio.play_at(name, hpos, floor, pos, floor, 0.9)
            return
        self._hunter_last = None
        danger = st.get("danger") or 0.0
        if danger != self._danger:
            self._danger, self._danger_changed_at = danger, now
        if danger >= 0.2 and now - self._danger_changed_at < 0.8 and now >= self._next_hunter_step:
            self._hunter_steps += 1
            name = "axe_drag" if self._hunter_steps % 4 == 0 else "hunter_step"
            self.audio.play(name, 0.15 + 0.6 * danger ** 1.5)
            self._next_hunter_step = now + 0.75 - 0.25 * danger

    def _heartbeat(self, st: dict[str, Any], now: float) -> None:
        """Survivors (v19): a soft slow beat when calm, a loud fast one when pounding (the server's danger)."""
        danger = st.get("danger") or 0.0
        jumped = danger >= 0.5 > self._beat_danger     # calm -> pounding: beat NOW, not after the calm gap
        self._beat_danger = danger
        if st["role"] != "SURVIVOR" or not st["you"].get("alive", True):
            self._next_beat = now
            return
        if jumped or now >= self._next_beat:
            self.audio.play("heartbeat", POUNDING_VOLUME if danger >= 0.5 else CALM_VOLUME)
            self.last_beat = now
            self._next_beat = now + heartbeat_interval(danger)

    def _ambience(self, st: dict[str, Any], me: dict[str, Any], pos: tuple[float, float], now: float) -> None:
        """Every 20-60 s a haunted sound, picked by where we are, from a random direction
        (v12: every 10-30 s on The Maze: howls, dripping water, creaking wood, wind)."""
        if now < self._next_ambience:
            return
        self._next_ambience = now + self.rng.uniform(*self._gap)
        room = me.get("room") or ""
        if self.maze:
            options = list(MAZE_SOUNDS)
        else:
            options = ["whisper", "whisper", "scream", "child_laugh", "buzz"]
        if "bathroom" in room:
            options += ["drip"] * 4
        if room == "study":
            options += ["clock_tick"] * 4
        if room == "kids_bedroom":
            options += ["child_laugh"] * 3
        if not self.maze and self.near_garden(pos):
            options += ["wind_gust", "branch_creak"] * 2
        name = self.rng.choice(options)
        ang = self.rng.uniform(0, 2 * math.pi)
        src = (pos[0] + math.cos(ang) * 260, pos[1] + math.sin(ang) * 260)
        floor = me.get("floor", 0)
        volume = 0.25 if name == "scream" else (0.35 if name == "howl" else 0.45)
        if name == "howl":                  # far away, out in the dark
            src = (pos[0] + math.cos(ang) * 450, pos[1] + math.sin(ang) * 450)
        self.audio.play_at(name, src, floor, pos, floor, volume)

    @property
    def maze(self) -> bool:
        """v12: are we on The Maze (outdoor sounds)?"""
        return getattr(self.house, "map_id", "house") == "maze"

    @property
    def _gap(self) -> tuple[float, float]:
        return MAZE_AMBIENCE_GAP if self.maze else AMBIENCE_GAP

    def near_garden(self, pos: tuple[float, float]) -> bool:
        """Close to an outside wall (the dead trees and the wind are out there)."""
        w, h = self.house.pixel_size
        return min(pos[0], pos[1], w - pos[0], h - pos[1]) < 3 * T

    # ------------------------------------------------------------------ messages
    def noise(self, n: dict[str, Any], listener: tuple[float, float], listener_floor: int) -> None:
        """A noise from STATE.noises, the first time we see its id: placed sound, loudness from the server."""
        kind = n.get("kind")
        name = f"bump_{n.get('material', 'wood')}" if kind == "bump" else NOISE_SOUNDS.get(kind)
        if name is None:
            return
        level = 0.25 + 0.75 * n.get("strength", 0.5)
        if kind == "bump" and not n.get("loud", True):
            level *= 0.5
        floor = listener_floor + 1 if n.get("via_stairs") else n.get("floor", listener_floor)  # another floor: muffled
        self.audio.play_at(name, (n["x"], n["y"]), floor, listener, listener_floor, level, NOISE_RANGE)

    def event(self, data: dict[str, Any], me_id: int | None, where: tuple[int, float, float] | None,
              listener: tuple[float, float], listener_floor: int, now: float) -> None:
        """EVENTs that make a sound. ``where`` = (floor, x, y) of the event if we know it."""
        k, d = data.get("kind"), data.get
        if k == "caught":
            involved = me_id in (d("player_id"), d("hunter_id"))
            self.audio.play("swing", 0.8 if involved else 0.35)
            self._queued.append((now + 0.18, "splat", 0.9 if involved else 0.35))
            if d("player_id") == me_id:
                self.audio.play("death_sting", 1.0)
            else:
                self.audio.play("caught_sting", 0.7, "ui")   # everyone hears that someone is gone
                self._queued.append((now + 0.25, "scream", 0.6 if involved else 0.3))
        elif k == "trap_triggered":
            self.audio.play("trap_clang", 0.9)
            self._queued.append((now + 0.3, "roar", 0.9))
        elif k == "teleported":
            self.audio.play("portal_arrive", 0.7)
        elif k == "warped":                    # v12: only the warped Survivor gets these three
            self.audio.play("warp_whoosh", 0.9)
        elif k == "potion_picked":
            self.audio.play("potion_pickup", 0.8)
        elif k == "potion_teleport":
            self.audio.play("potion_drink", 0.9)
            self._queued.append((now + 0.2, "warp_whoosh", 0.8))
        elif k == "fell":                      # v10: only the one who fell gets this EVENT
            self.audio.play("fall_crash", 1.0)
            self._queued.append((now + 0.55, "groan", 0.9))
        elif k == "door_locked":
            self.audio.play("lock", 0.7)
        elif k == "hunter_ability":
            self.audio.play(d("ability"), 0.9)
        elif k == "breath_result" and not d("success"):
            self.audio.play("gasp", 1.0)
        elif k in ("inspect_found", "inspect_empty"):
            spot = self.house.spot_by_id(d("spot_id"))
            if spot is not None and spot.kind in WARDROBE_KINDS:
                self.audio.play_at("smash", spot.center, spot.floor, listener, listener_floor, 0.9)

    def ack(self, msg_type: str, data: dict[str, Any]) -> None:
        """ACK/NACK: a snap when our trap is set, an error blip on any refusal (v10: the darker
        ``ui_error`` buzz for lobby buttons: a locked Start or settings the server refused)."""
        if msg_type == "NACK" and data.get("kind") in ("start", "lobby_settings"):
            self.audio.ui("ui_error")
        elif msg_type == "NACK":
            self.audio.ui("nack", 0.5)
        elif data.get("kind") == "trap":
            self.audio.play("trap_snap", 0.6)

    def round_start(self) -> None:
        self.audio.play("horn", 0.7)
        self._scare_ready_at = 0.0

    def round_end(self, winner: str | None) -> None:
        if winner == "HUNTER":
            self.audio.play("win_hunter", 0.8)
        elif winner == "SURVIVORS":
            self.audio.play("win_survivors", 0.8)

    def click(self) -> None:
        self.audio.ui("ui_click")

    def hover(self) -> None:
        self.audio.ui("ui_hover")


def heartbeat_interval(danger: float) -> float:
    """Seconds between heartbeats (v19: only two values, calm or pounding)."""
    return POUNDING_HEARTBEAT_INTERVAL if danger >= 0.5 else CALM_BEAT
