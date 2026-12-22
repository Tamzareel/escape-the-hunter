"""Escape the Hunter client: menus, room lobby, rounds, darkness, HUD.

    python -m client.main --name Alice

Flow (v21): title (Play / Help) -> name (client/name_entry.py, prefilled with --name or the last name)
-> Rooms (client/rooms_screen.py): Create Room runs the server inside this program (client/hosting.py)
and joins it as the host (the lobby shows the room's 3-digit code); Join Room takes the code and finds
the host on the Wi-Fi (client/discovery.py: UDP FIND_ROOM + TCP scan) -> room lobby (client/lobby_view.py)
-> rounds. Leaving the room (or the host leaving) goes back to the Rooms screen. No IP address is ever typed or shown. The server may number a taken name.

Controls are listed in Help and in the Esc pause overlay (client/pause_menu.py); the HUD
(client/hud.py) shows none.

Two floors (v5): the screen only ever shows one floor (``_view_floor``).
Darkness and lights are client-only visuals (client/lighting.py); what is *visible* is the server's STATE.

The pygame loop never touches a socket: it reads messages from
``NetworkClient.inbound`` and calls ``send_*``; client/network.py does the rest.
The client never decides rules: it only sends requests and shows the server's STATE.
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from collections import deque
from pathlib import Path
from typing import Any

import pygame

from client import display
from common import config
from common.house_map import HouseMap
from common.maps import build_map
from common.logger import get_logger, setup_logging
from common.names import clean_name
from common.netinfo import main_lan_ip
from common.protocol import ProtocolError
from common.resources import adopt_legacy_settings, is_frozen, resource_path
from common.version import APP_NAME, __version__
from client.anim import DOOR_NOISE_OPEN, Animator, RoomLabel, open_doors, swing_frame
from client.atmosphere import Flicker, Haunting, ScratchMarks, Shake
from client.barriers import RoomBarriers
from client.audio import SETTINGS_FILE, SOUND_DIR, Audio, track_label
from client.sound_director import SoundDirector, heartbeat_interval  # noqa: F401  (heartbeat_interval: tests)
from client.interpolation import Interpolator
from client import theme
from client.hud import Hud, heartbeat_word, hunter_slots, survivor_slots
from client.lobby_menu import LobbyMenu
from client.lobby_view import PANEL as LOBBY_PANEL, LobbyView, draw_countdown
from client import firewall
from client.discovery import FOUND, RoomFinder
from client.hosting import HostedRoom
from client.menus import Ui, room_error_text, help_screen, title_screen
from client.name_entry import ask_name, load_saved_name
from client.network import DISCONNECTED, RECONNECTED, RECONNECTING, NetworkClient, RoomRefused, ServerRejected
from client.rooms_screen import (HOST_LEFT_TEXT, NO_ANSWER_TEXT, JoinCodeScreen, busy_frame, find_error_text,
                                 firewall_note, rooms_menu, wait_joined)
from client.lighting import Lighting, VideoSettings, View, draw_effects, draw_scene
from client.maze_art import Dust, MazeRenderer
from client.radar import Radar
from client.fog import FOG_COLOR, HUNTER_FOG_COLOR, RoomFog
from client.pause_menu import PauseMenu, describe, volume_bar  # noqa: F401  (volume_bar: tests)
from client.renderer import GOLD, HUNTER_COLOR, ME_COLOR, RIPPLE_SECONDS, TEXT, WARN, Renderer

log = get_logger("CLIENT")
EVENT_SHOW_SECONDS = 5.0
CAUGHT_TOAST_SECONDS = 3.0   # v8: the big "Sam was caught!" toast
CAUGHT_TOASTS_MAX = 3        # at most this many stacked at once
KILL_FEED_SIZE = 5
BANNER_SECONDS = 4.0
RESULTS_SECONDS = 12.0
SETTINGS_NACKS = {   # v16: LOBBY_SETTINGS NACK reasons in words
    "not enough players": "that many Hunters would leave no Survivor (each Hunter needs one more player)",
    "bad hunters": "pick at most as many players as there are Hunters",
    "not host": "only the host can change the settings",
}
SPECTATOR_CAM_SPEED = 520.0
ARRIVE_FADE = 0.35        # seconds of fade-in after arriving on another floor
WARP_FADE = 0.45          # v12: the quick dark fade after a room exit warp or a potion
CLIMB_SEND_GAP = 0.12     # v10: at most one climb_out per 0.12 s (the server allows 10 actions/s)


def heartbeat_label(danger: float) -> str:
    """HUD word for STATE.danger (v19: "calm" or "pounding", the same word the HUD heart shows)."""
    return heartbeat_word(danger)


class Shared:
    """What survives leaving a room: the sound, video settings and the baked map drawings
    (building the Renderer takes a moment, so each building size / maze is made once per window)."""

    MAZES_KEPT = 2            # v12: a new maze every round, so only the last few are kept

    def __init__(self, screen: pygame.Surface, audio: Audio | None = None) -> None:
        self.screen = screen
        self.audio = audio or Audio()
        self.video = VideoSettings.load(SETTINGS_FILE)               # Brightness, Effects quality
        self._buildings: dict[tuple[str, int, int], tuple[HouseMap, Renderer, Lighting]] = {}
        self.house, self.renderer, self.lighting = self.building(config.MAP_HOUSE, config.DEFAULT_FLOORS, 0)

    @staticmethod
    def key(map_name: str, floors: int, seed: int) -> tuple[str, int, int]:
        """What makes two maps the same: the house by its size, a maze by its seed."""
        return (map_name, 1, seed) if map_name == config.MAP_MAZE else (map_name, floors, 0)

    def building(self, map_name: str, floors: int, seed: int) -> tuple[HouseMap, Renderer, Lighting]:
        """v10/v12: the map (the house of ``floors`` floors, or the maze of ``seed``), its baked
        drawings and its lights (made the first time a room uses it, then kept)."""
        key = self.key(map_name, floors, seed)
        if key not in self._buildings:
            started = time.monotonic()
            house = build_map(map_name, floors, seed)       # the same generator and seed as the server
            if map_name == config.MAP_MAZE:
                old = [k for k in self._buildings if k[0] == config.MAP_MAZE]
                for k in old[:max(0, len(old) - self.MAZES_KEPT + 1)]:
                    del self._buildings[k]
                renderer: Renderer = MazeRenderer(self.screen, house)
            else:
                renderer = Renderer(self.screen, house)
            self._buildings[key] = (house, renderer, Lighting(self.screen, house, self.video))  # client-only lights
            log.info("BUILDING %s baked in %.2f s", f"maze (seed {seed})" if map_name == config.MAP_MAZE
                     else f"{floors} floor(s)", time.monotonic() - started)
        return self._buildings[key]


class GameClient:
    """One stay in a room: input -> network, network -> latest state -> renderer.

    ``run`` returns why it ended: "left_room", "room_lost" (see ``room_lost_reason``),
    "disconnected" (see ``disconnect_reason``) or "quit".
    """

    def __init__(self, net: NetworkClient, screen: pygame.Surface, shared: Shared | None = None) -> None:
        self.net = net
        shared = shared or Shared(screen)
        self.shared = shared
        self.house = shared.house
        self.house.set_locked([])
        self.screen = screen
        pygame.display.set_caption(f"Escape the Hunter - {net.name}")
        self.renderer = shared.renderer
        self.video = shared.video
        self.lighting = shared.lighting
        self.flashlight_on = True         # L: your torch (v17: sent in INPUT.torch; the server's sight uses it)
        self.dust = Dust()                # v12: drifting dust on The Maze (client only)
        self.warped_at = -10.0            # v12: last room exit warp / potion (quick dark fade)
        self.clock = pygame.time.Clock()
        self.state: dict[str, Any] | None = None
        self.lobby: dict[str, Any] | None = None
        self.round_hunters: list[int] = []      # v16: ROUND_START.hunters ids (ghosts ride with the first)
        self.result: dict[str, Any] | None = None
        self.result_at = 0.0
        self.banner: tuple[str, tuple[int, int, int], float] | None = None
        self.positions: dict[int, tuple[float, float]] = {}  # interpolated display positions
        self.interp = Interpolator()                           # renders ~100 ms behind the server
        self.events: list[tuple[float, str, tuple[int, int, int]]] = []
        self.caught_toasts: list[tuple[float, str]] = []           # v8: (when, "Sam was caught! ...")
        self.kill_feed: deque[str] = deque(maxlen=KILL_FEED_SIZE)  # v8: the last catches
        self.ripples: dict[int, tuple[float, dict[str, Any]]] = {}  # noise id -> (first seen, noise)
        self.audio = shared.audio
        self.sound = SoundDirector(self.audio, self.house)  # v7: which sound to play when (client only)
        if net.name != net.requested_name:                  # v8: the server numbered a taken name
            self._toast(f"'{net.requested_name}' was taken - you are {net.name}", GOLD)
        self.scare_seen = -100.0  # last jump scare we already shook the screen for
        self.breath: dict[str, Any] | None = None  # current breath check: id, window, sweep, seen, answered
        self.flicker = Flicker()          # client-only atmosphere (no rules, no network)
        self.shake = Shake()
        self.barriers = RoomBarriers()       # v11: rooms shut to us while we are the Hunter
        self.radar = Radar()                 # v13: prop-bump blips (only the Hunter gets EVENT prop_bump)
        self.fog = RoomFog()                 # v14: house rounds: other rooms stay dark (fog of war)
        self.barrier_tick = -1               # STATE tick of the last bump check
        self.scratches = ScratchMarks()
        self.haunt = Haunting()           # blood, axe swing, whispers (client-only)
        self.flash_until = 0.0            # red flash after being caught
        self.disconnect_reason: str | None = None
        self.reconnecting: tuple[float, str] | None = None     # (since, reason) while the link is down
        self.show_net = False                                  # F3 network HUD
        self.next_input = 0.0
        self.spectator_cam: tuple[float, float] | None = None
        self.ghost_free = False   # ghosts: False = watch through the Hunter's eyes, True = free camera
        self.ghost_floor = 0      # floor the ghost's free camera shows (Page Up / Page Down)
        self.my_floor: int | None = None
        self.arrived_at = -10.0   # when we last arrived on another floor (fade in)
        self.aim = 0.0
        self.cam = (0, 0)
        self.animator = Animator()        # facing + walk frames (client-only)
        self.room_label = RoomLabel()     # room name when entering a room
        self.frame_ms = 0.0               # time spent drawing the last frame (F3)
        self.hud = Hud(self.screen)       # v9 HUD: timer, badge, skulls, cooldown icons
        self.lobby_view = LobbyView(self._ui_sound)
        self.pause = PauseMenu(self._change_setting, self._setting_label, self._ui_sound)
        self.pause_open = False           # Esc overlay (the game keeps running underneath)
        self.outcome: str | None = None   # set when this stay in the room is over
        self.climb_pressed_at = -10.0     # v10: last climb_out press (SPACE in a hole)
        self.room_lost_reason = ""
        self.leaving_since: float | None = None   # LEAVE_ROOM sent, waiting for ROOM_LEFT

    # --- main loop ----------------------------------------------------------------------
    def run(self) -> str:
        """Main loop until we leave the room, lose it, get disconnected or close the window."""
        while self.outcome is None:
            dt = self.clock.tick(config.FPS) / 1000.0
            for event in display.events():
                self._on_input(event)
            self._process_network()
            if self.leaving_since is not None and time.monotonic() - self.leaving_since > 3.0:
                self.outcome = "left_room"    # no ROOM_LEFT in time: the room screen drops what comes late
            if self.disconnect_reason is None and self.reconnecting is None:
                self._send_input()
            self._interpolate()
            self._move_spectator_cam(dt)
            self._update_audio()
            start = time.perf_counter()
            self._draw()
            self.frame_ms = 0.9 * self.frame_ms + 0.1 * (time.perf_counter() - start) * 1000
        self.audio.stop_loop(0)
        self.audio.stop_loop(1)
        return self.outcome

    def _on_input(self, event: pygame.event.Event) -> None:
        """Route one pygame event: pause overlay first, then the lobby panel, then the game keys."""
        if event.type == pygame.QUIT:
            self.outcome = "quit"
            return
        if self.disconnect_reason is not None:        # "Disconnected": any key goes back to the menu
            if event.type in (pygame.KEYDOWN, pygame.MOUSEBUTTONDOWN):
                self.outcome = "disconnected"
            return
        if event.type == pygame.KEYDOWN and event.key == pygame.K_m:   # mute works everywhere
            muted = self.audio.toggle_mute()
            self._toast("Sound muted (M)" if muted else "Sound on (M)", GOLD)
            return
        if self.pause_open:
            choice = self.pause.handle(event)
            if choice == "resume":
                self.pause_open = False
            elif choice == "leave":
                self.pause_open = False
                self._leave_room()
            elif choice == "quit":
                self.outcome = "quit"
            return
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.pause.open(in_room=True)
            self.pause_open = True
            self._ui_sound("ui_click")
            return
        phase = self.state["phase"] if self.state else "LOBBY"
        if phase in ("LOBBY", "COUNTDOWN") and self.reconnecting is None and self.leaving_since is None:
            intent = self.lobby_view.handle(event, self.lobby, self.net.player_id)
            if intent is not None:
                self._lobby_intent(intent)
                return
        if event.type == pygame.KEYDOWN:
            self._on_key(event.key)

    def _process_network(self) -> None:
        """Drain every message the network thread queued since the last frame."""
        while not self.net.inbound.empty():
            msg = self.net.inbound.get_nowait()
            kind, data = msg["type"], msg["data"]
            if kind == "STATE":
                self.state = data
                floor = data["you"].get("floor", 0)
                if self.my_floor is not None and floor != self.my_floor:
                    self.arrived_at = time.monotonic()
                self.my_floor = floor
                self._remember_noises(data.get("noises", []))
                self.house.set_locked([d["id"] for d in data.get("locked_doors", [])])  # cone rays stop there
                self._track_breath(data["you"].get("breath"))
                self.interp.push(data["tick"], {p["id"]: (p["x"], p["y"]) for p in data["visible_players"]},
                                 time.monotonic())
            elif kind in ("ACK", "NACK"):
                self._on_ack(kind, data)
                self.sound.ack(kind, data)
            elif kind == RECONNECTING:
                self.reconnecting = (time.monotonic(), data["reason"])
            elif kind == RECONNECTED:
                self.reconnecting = None
                self._toast("Reconnected - you are back in the game" if data.get("resumed")
                            else "Reconnected as a new player (your old slot had expired)", ME_COLOR)
            elif kind == "LOBBY":
                self.lobby = data
                self.lobby["_received"] = time.monotonic()
                self._use_building(LobbyMenu.map_name(data), LobbyMenu.floors(data),   # v10/v12: the host
                                   LobbyMenu.map_seed(data))                          # may change the map
            elif kind == "ROUND_START":
                self._use_building(data.get("map", self.house.map_id), data.get("floors", self.house.floors),
                                   data.get("map_seed", self.house.seed))
                self.barriers.clear()
                self.radar.clear()
                self.fog.reset()
                self._on_round_start(data)
                self.sound.round_start()
            elif kind == "ROUND_END":
                self.result, self.result_at = data, time.monotonic()
                self.barriers.clear()
                self.radar.clear()
                self.spectator_cam = None
                self.sound.round_end(data.get("winner"))
            elif kind == "EVENT":
                self._on_event(data)
                listener, floor = self._listener()
                self.sound.event(data, self.net.player_id, None, listener, floor, time.monotonic())
            elif kind == DISCONNECTED:
                self.reconnecting = None
                self.disconnect_reason = data["reason"]
            elif kind == "ROOM_LEFT":                 # v9: we are back in the menu
                self.outcome = "left_room"
                return                                 # the rest of inbound belongs to the room screen
            elif kind == "ROOM_CLOSED":               # v20: the host stopped the game
                self.room_lost_reason = HOST_LEFT_TEXT
                self.outcome = "room_lost"
                return
            elif kind == "ROOM_ERROR":                # v9: rejoining after a reconnect failed
                self.room_lost_reason = room_error_text(data)
                self.outcome = "room_lost"
                return
            elif kind == "ROOM_JOINED":               # v9: rejoined our room after a reconnect
                self.lobby = None
                self._toast(f"Back in room {data.get('code')}", ME_COLOR)

    def _use_building(self, map_name: str, floors: int, seed: int) -> None:
        """v10: switch to the house of ``floors`` floors; v12: or to the maze of ``seed`` (the server
        sent a new map, size or maze)."""
        if map_name not in config.MAPS or not isinstance(floors, int) or isinstance(seed, bool) or \
                not isinstance(seed, int) or not config.MIN_FLOORS <= floors <= config.MAX_FLOORS:
            return
        if map_name == config.MAP_HOUSE:
            seed = 0
        if Shared.key(map_name, floors, seed) == Shared.key(self.house.map_id, self.house.floors, self.house.seed):
            return
        self.house, self.renderer, self.lighting = self.shared.building(map_name, floors, seed)
        self.house.set_locked([])
        self.sound.house = self.house
        self.ghost_floor = min(self.ghost_floor, floors - 1)
        self.room_label = RoomLabel()
        self.barriers.clear()
        self.interp = Interpolator()          # everyone was moved back to the entrance hall
        self.positions.clear()
        log.info("BUILDING now %s", f"maze (seed {seed})" if map_name == config.MAP_MAZE
                 else f"{floors} floor(s)")

    def _remember_noises(self, noises: list[dict[str, Any]]) -> None:
        """A noise is in several STATEs (it lives 0.6 s): animate each id once, from first sight."""
        now = time.monotonic()
        listener, floor = self._listener()
        for n in noises:
            if n["id"] not in self.ripples:
                self.ripples[n["id"]] = (now, n)
                self.sound.noise(n, listener, floor)  # placed in stereo, loudness from the server
        self.ripples = {i: r for i, r in self.ripples.items() if now - r[0] < RIPPLE_SECONDS + 1.0}

    def _track_breath(self, check: dict[str, Any] | None) -> None:
        """Start the mini-game clock the first time a check id appears (that is what ``t`` measures)."""
        if check is None:
            self.breath = None
        elif self.breath is None or self.breath["id"] != check["id"]:
            self.breath = {**check, "seen": time.monotonic(), "answered": False}
            log.info("BREATH CHECK #%d shown: green %.2f-%.2f s", check["id"], *check["window"])

    def _answer_breath(self) -> None:
        """Space during a check: send how long after seeing it we pressed. The server judges it."""
        b = self.breath
        if b is None or b["answered"]:
            return
        t = round(time.monotonic() - b["seen"], 3)
        if self.net.send_action("breath", str(b["id"]), t=t) is not None:
            b["answered"] = True

    def _climb_out(self) -> None:
        """SPACE while lying in a hole: one climb_out press (the server counts them; at most ~8/s so
        mashing never hits the 10/s action limit)."""
        now = time.monotonic()
        if now - self.climb_pressed_at >= CLIMB_SEND_GAP:
            self.climb_pressed_at = now
            self.net.send_action("climb_out")

    def _toast(self, text: str, color: tuple[int, int, int] = GOLD) -> None:
        self.events.append((time.monotonic(), text, color))

    def _on_ack(self, kind: str, data: dict[str, Any]) -> None:
        """NACK -> short red toast with the server's reason; ACK only for traps (others show in STATE)."""
        if kind == "NACK" and data.get("kind") == "lobby_settings":
            self._toast(f"Settings not changed: {SETTINGS_NACKS.get(data.get('reason'), data.get('reason'))}", WARN)
        elif kind == "NACK" and data.get("kind") == "start" and self.lobby and self.lobby.get("start_blocker"):
            self._toast(f"Can't start: {self.lobby['start_blocker']}", WARN)     # v16: the clear reason
        elif kind == "NACK":
            self._toast(f"Can't {data.get('kind')}: {data.get('reason')}", WARN)
        elif data.get("kind") == "trap":
            self._toast("Trap placed", ME_COLOR)

    def _on_round_start(self, data: dict[str, Any]) -> None:
        self.result = None
        self.kill_feed.clear()
        self.spectator_cam = None
        self.flashlight_on = True                 # v17: the server starts every round with the torch on
        self.haunt.new_round()
        role = data.get("your_role")
        self.round_hunters = [h.get("id") for h in data.get("hunters") or [] if isinstance(h, dict)]
        names = [h.get("name") for h in data.get("hunters") or [] if isinstance(h, dict)] or [data.get("hunter_name")]
        mates = [h.get("name") for h in data.get("hunters") or []
                 if isinstance(h, dict) and h.get("id") != self.net.player_id]
        if role == "HUNTER":
            text = "You are the HUNTER" + (f" with {join_names(mates)}" if mates else "")
            self.banner = (text, HUNTER_COLOR, time.monotonic())
        elif role == "SURVIVOR":
            hunting = f"{join_names(names)} {'is the Hunter' if len(names) == 1 else 'are the Hunters'}"
            self.banner = (f"SURVIVOR - hide! {hunting}", ME_COLOR, time.monotonic())
        else:
            self.banner = ("Round in progress - spectating", TEXT, time.monotonic())

    def _on_event(self, data: dict[str, Any]) -> None:
        """Turn EVENTs into short notifications."""
        k, d = data.get("kind"), data.get
        if k == "join":
            text = f"{d('name')} joined"
        elif k == "leave":
            text = f"{d('name')} left ({d('reason')})"
        elif k == "caught":
            now = time.monotonic()
            victim, hunter = d("victim_name") or d("name"), d("hunter_name") or "the Hunter"
            left = d("survivors_left")
            self.caught_toasts.append((now, f"{victim} was caught! ({left} survivor{'' if left == 1 else 's'} left)"))
            self.kill_feed.append(f"{victim}  -  {'touched' if d('by') == 'touch' else 'found hiding'} by {hunter}")
            me = self.net.player_id
            self.haunt.catch(now, d("hunter_id"), self._where(d("player_id")) or self._where(d("hunter_id")),
                             me in (d("player_id"), d("hunter_id")))
            if d("player_id") == self.net.player_id:  # jump scare: it's you (sounds: SoundDirector)
                self.shake.start(now, 22, 0.9)
                self.flash_until = now + 0.6
            else:
                self.shake.start(now, 7, 0.45)
            return                                       # shown as the big toast + kill feed, not a small one
        elif k == "inspect_found":
            text = f"Found {d('name')} in {_spot_name(d('spot_id'))}!"
        elif k == "inspect_empty":
            text = f"{_spot_name(d('spot_id'))} is empty"
        elif k == "trap_triggered":
            text = f"The Hunter stepped on {d('owner_name')}'s trap! Frozen {d('freeze_seconds')} s"
        elif k == "hunter_unfrozen":
            text = "The Hunter can move again"
        elif k == "player_disconnected":
            text = f"{d('name')} lost connection (slot kept {d('resume_window'):.0f} s)"
        elif k == "reconnect":
            text = f"{d('name')} reconnected"
        elif k == "door_locked":
            text = f"A door was locked for {d('seconds'):.0f} s"
        elif k == "door_unlocked":
            text = "A door unlocked"
        elif k == "hunter_ability":
            role = self.state["role"] if self.state else ""
            if d("ability") == "sense":
                text = ("SENSE: you hear every survivor for 2 s" if role == "HUNTER"
                        else "The Hunter is SENSING... don't move!")
            else:
                text = ("LANTERN lit: wide beam for 5 s" if role == "HUNTER"
                        else "The Hunter lit a LANTERN!")
            self._toast(text, HUNTER_COLOR if role != "HUNTER" else GOLD)
            return
        elif k == "breath_result":
            if d("success"):
                self._toast("You held your breath...", ME_COLOR)
            else:
                self._toast("You gasped! The Hunter may have heard you" if d("reason") != "too slow"
                            else "You couldn't hold it any longer - you gasped!", WARN)
            return
        elif k == "teleported":  # v6: only we get this, with where we landed
            room = self.house.rooms.get(d("room"))
            spot = self.house.spot_by_id(d("spot_id"))
            self.arrived_at = time.monotonic()  # fade in, like after the stairs
            self._toast(f"The portal spat you out: hidden in the {_kind_name(spot.kind) if spot else 'dark'}, "
                        f"{room.name if room else '?'} ({config.FLOOR_NAMES[d('floor') or 0]})", (190, 140, 255))
            return
        elif k == "warped":  # v12: only we get this: we walked out of a maze room and came out elsewhere
            self.warped_at = time.monotonic()
            room = self.house.rooms.get(d("to_room"))
            self._toast(f"The maze shifts... you stumble out by the {room.name if room else 'dark'}", (150, 200, 170))
            return
        elif k == "potion_picked":  # v12: only we get this
            self._toast(f"Potion picked up ({d('held')} held, {d('collected')}/{d('max')} this round) "
                        f"- press Q to drink it", (110, 240, 150))
            return
        elif k == "potion_teleport":  # v12: only we get this: where the potion took us
            self.warped_at = time.monotonic()
            room = self.house.rooms.get(d("to_room"))
            self._toast(f"The potion pulls you away... into the {room.name if room else 'dark'}", (110, 240, 150))
            return
        elif k == "fell":  # v10: only we get this: we fell into a hole
            self.shake.start(time.monotonic(), 16, 0.5)
            self._toast(f"The floor gave way! Press SPACE {d('presses')} times quickly to climb out", WARN)
            return
        elif k == "prop_bump":  # v13: only the Hunter gets this: a blip on his radar (the noise plays the sound)
            self.radar.add(d("x") or 0.0, d("y") or 0.0, d("floor") or 0, time.monotonic())
            return
        elif k == "room_cooldowns":  # v11: only the Hunter gets this; drawn over the doors, no toast
            self.barriers.update(data, time.monotonic())
            return
        elif k == "hunter_replaced":
            text = f"{d('old_hunter_name')} never came back: {d('hunter_name')} is the new Hunter!"
            if d("hunter_id") == self.net.player_id:
                self.banner = ("You are now the HUNTER", HUNTER_COLOR, time.monotonic())
        else:
            text = f"event: {k}"
        self._toast(text)

    def _where(self, player_id: int | None) -> tuple[int, float, float] | None:
        """(floor, x, y) where we last saw ``player_id`` (ourselves included), or None."""
        if self.state is None or player_id is None:
            return None
        me = self.state["you"]
        p = me if player_id == me["id"] else \
            next((v for v in self.state["visible_players"] if v["id"] == player_id), None)
        if p is None:
            return None
        x, y = self.positions.get(player_id, (p["x"], p["y"]))
        return p.get("floor", 0), x, y

    # --- input ----------------------------------------------------------------------------
    def _me(self) -> dict[str, Any] | None:
        return self.state["you"] if self.state else None

    def _interaction(self) -> tuple[str | None, str | None, str] | None:
        """(action kind or None, target, prompt text) available right now, or None."""
        if not self.state:
            return None
        me, role = self.state["you"], self.state["role"]
        if me.get("climbing") or me.get("teleporting") or me.get("fallen"):
            return None
        floor = me.get("floor", 0)
        if self.state["phase"] != "ROUND":
            return self._stairs_prompt(me)  # the stairs also work in the lobby
        if role == "SURVIVOR" and me["alive"]:
            if me["hidden"]:
                return "unhide", None, "[E] Leave hiding spot"
            spot = self.house.nearest_spot(floor, me["x"], me["y"], config.INTERACT_RANGE)
            if spot:
                return "hide", spot.id, f"[E] Hide in {_kind_name(spot.kind)}"
            portal = self.house.nearest_portal(floor, me["x"], me["y"], config.INTERACT_RANGE)
            if portal:
                wait = me.get("portal_ready_in") or 0.0
                if wait > 0:
                    return None, None, f"The portal is recharging: {wait:.0f} s"
                return "portal", portal.id, "[E] Step into the portal (a random hiding spot, any floor)"
            stairs = self._stairs_prompt(me)
            if stairs:
                return stairs
            door = self.house.nearest_door(floor, me["x"], me["y"], config.INTERACT_RANGE)
            locked = {d["id"] for d in self.state.get("locked_doors", [])}
            if door and me.get("locks_left", 0) > 0 and door.id not in locked:
                return "lock", door.id, f"[E] Lock this door ({config.DOOR_LOCK_TIME:.0f} s, once per round)"
        elif role == "HUNTER" and self.state["head_start_left"] <= 0 and self.state["frozen_left"] <= 0 \
                and me.get("inspecting") is None:
            room = self.state["room"]
            spot = self.house.nearest_spot(floor, me["x"], me["y"], config.INTERACT_RANGE, room_id=room["id"])
            left = room["inspections_left"]
            if spot and left > 0:
                return "inspect", spot.id, f"[E] Inspect {_kind_name(spot.kind)} ({left}/{room['max']} left here)"
            stairs = self._stairs_prompt(me)
            if stairs:
                return stairs
            if spot:
                return None, None, "No inspections left in this room - leave and come back"
            if self.house.nearest_portal(floor, me["x"], me["y"], config.INTERACT_RANGE):
                return None, None, "A portal - only Survivors can use it"
        return None

    def _stairs_prompt(self, me: dict[str, Any]) -> tuple[str, str, str] | None:
        """E next to a staircase: ask the server to climb (it checks range, role and timing)."""
        floor = me.get("floor", 0)
        stairs = self.house.nearest_stairs(floor, me["x"], me["y"], config.INTERACT_RANGE)
        if stairs is None:
            return None
        to = stairs.other_floor(floor)
        where = f"{'up' if to > floor else 'down'} to the {config.FLOOR_NAMES[to].lower()}"
        return "stairs", stairs.id, f"[E] Take the {stairs.name.lower()} {where}"

    def _view_floor(self, st: dict[str, Any]) -> int:
        """The one floor this screen shows: our own, or (ghosts) the Hunter's or the chosen one."""
        if st["role"] == "SPECTATOR" and st["phase"] == "ROUND":
            hunter = self._hunter_view(st)
            return hunter.get("floor", 0) if hunter is not None else self.ghost_floor
        return st["you"].get("floor", 0)

    def _on_key(self, key: int) -> None:
        """Discrete actions in the house: each key press is one request to the server."""
        phase = self.state["phase"] if self.state else "LOBBY"
        if key == pygame.K_F3:
            self.show_net = not self.show_net
            return
        if key == pygame.K_TAB and self.state and self.state["role"] == "SPECTATOR":
            self.ghost_floor = self._view_floor(self.state)  # free camera starts on the floor we watch
            self.ghost_free = not self.ghost_free
            self.spectator_cam = None  # free camera starts where we are looking now
            return
        if key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN) and self.state and self.state["role"] == "SPECTATOR" \
                and self.ghost_free:
            step = 1 if key == pygame.K_PAGEUP else -1          # local only: ghosts see every floor
            self.ghost_floor = max(0, min(self.house.floors - 1, self.ghost_floor + step))
            return
        if self.reconnecting is not None or self.leaving_since is not None:
            return  # nothing can be sent while the link is down
        if key == pygame.K_SPACE:
            me = self._me()
            if me is not None and me.get("fallen") and phase == "ROUND":
                self._climb_out()
            elif self.breath is not None:
                self._answer_breath()
            else:
                self.result = None
        elif key in (pygame.K_q, pygame.K_r) and phase == "ROUND" and self.state and self.state["role"] == "HUNTER":
            self.net.send_action("sense" if key == pygame.K_q else "lantern")  # the server checks cooldowns
        elif key == pygame.K_q and phase == "ROUND" and self.state and self.state["role"] == "SURVIVOR" \
                and self.state["you"].get("potions") is not None:
            self.net.send_action("potion")         # v12: drink a potion; NACK "no potions" if none held
        elif key == pygame.K_e:
            action = self._interaction()
            if action and action[0]:
                self.net.send_action(action[0], action[1])
        elif key == pygame.K_l and phase == "ROUND" and self.state and self.state["role"] in ("SURVIVOR", "HUNTER"):
            self.flashlight_on = not self.flashlight_on  # v17: the server hears it in the next INPUT
            self.sound.click()
        elif key == pygame.K_f and self.state and self.state["role"] == "SURVIVOR":
            me = self.state["you"]
            if me["alive"] and not me["hidden"] and me["traps_left"] > 0:
                self.net.send_action("trap")

    # --- room lobby (v9) ---------------------------------------------------------------------
    def _lobby_intent(self, intent: tuple[Any, ...]) -> None:
        """Turn a lobby panel intent into a request; the server answers with LOBBY / ACK / NACK."""
        what = intent[0]
        if what == "ready":
            self.result = None
            self.net.send_ready(bool(intent[1]))
        elif what == "start":
            self.net.send_start()                 # the server checks host / ready / players again
        elif what == "leave":
            self._leave_room()
        elif what == "settings":
            self.net.send_lobby_settings(**intent[1])   # a guest gets NACK "not host"; the server checks it all

    def _leave_room(self) -> None:
        """LEAVE_ROOM; ``run`` ends when ROOM_LEFT arrives (or after 3 s)."""
        if self.leaving_since is None and self.net.leave_room():
            self.leaving_since = time.monotonic()
        elif self.leaving_since is None:
            self.outcome = "left_room"

    def _ui_sound(self, name: str) -> None:
        self.audio.ui(name)

    # --- sound & video settings (pause overlay) ------------------------------------------------
    def _change_setting(self, key: str, step: int) -> None:
        """One notch of a "Sound & video" row; saved in client_settings.json."""
        if key == "brightness":
            self.video.brightness = round(min(1.5, max(0.5, self.video.brightness + 0.1 * step)), 2)
            self.video.save(SETTINGS_FILE)
        elif key == "quality":
            self.video.quality = "low" if self.video.high else "high"
            self.video.save(SETTINGS_FILE)
            display.set_smooth(self.video.high)          # Low also scales the window the cheap way
        elif key == "track":                   # cycles through the music folder
            if self.audio.next_track(step) is None:
                self._toast("No music: put .ogg / .wav files in client/assets/sounds/music/", GOLD)
        else:
            self.audio.set_volume(key, getattr(self.audio.volumes, key) + 0.1 * step)
        self.sound.click()                     # you hear the new level right away

    def _setting_label(self, key: str) -> str:
        return describe(key, self.audio, self.video, track_choice)

    def _my_ready(self) -> bool:
        if not self.lobby:
            return False
        return any(p["id"] == self.net.player_id and p["ready"] for p in self.lobby["players"])

    def _send_input(self) -> None:
        """Read WASD/arrows + mouse aim and send INPUT at CLIENT_INPUT_RATE Hz."""
        now = time.monotonic()
        me = self._me()
        if me is not None:  # aim from the player's on-screen position to the mouse
            mx, my = display.mouse_pos()
            px, py = self.positions.get(me["id"], (me["x"], me["y"]))
            self.aim = math.atan2(my - (py - self.cam[1]), mx - (px - self.cam[0]))
        if now < self.next_input:
            return
        self.next_input = now + 1.0 / config.CLIENT_INPUT_RATE
        dx, dy = self._wasd()
        if (self.state and self.state["role"] == "SPECTATOR") or self.pause_open or self.leaving_since:
            dx = dy = 0.0  # spectators fly a local camera instead; paused / leaving players stand still
        sneak = bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)
        self.net.send_input(dx, dy, round(self.aim % (2 * math.pi), 3), sneak, self.flashlight_on)

    @staticmethod
    def _wasd() -> tuple[float, float]:
        keys = pygame.key.get_pressed()
        dx = (keys[pygame.K_d] or keys[pygame.K_RIGHT]) - (keys[pygame.K_a] or keys[pygame.K_LEFT])
        dy = (keys[pygame.K_s] or keys[pygame.K_DOWN]) - (keys[pygame.K_w] or keys[pygame.K_UP])
        if dx and dy:  # diagonal: send a unit vector (longer counts as a speed violation)
            return dx * math.sqrt(0.5), dy * math.sqrt(0.5)
        return float(dx), float(dy)

    def _hunter_view(self, st: dict[str, Any]) -> dict[str, Any] | None:
        """The Hunter entry if this ghost is watching through the Hunter's eyes, else None
        (v16: the first Hunter of the round, like the sounds the server sends ghosts)."""
        if st["role"] != "SPECTATOR" or st["phase"] != "ROUND" or self.ghost_free:
            return None
        hunters = [p for p in st["visible_players"] if p.get("role") == "HUNTER"]
        hunters.sort(key=lambda p: self.round_hunters.index(p["id"]) if p["id"] in self.round_hunters else 99)
        return hunters[0] if hunters else None

    def _move_spectator_cam(self, dt: float) -> None:
        if not self.state or self.state["role"] != "SPECTATOR" or self._hunter_view(self.state):
            return
        if self.spectator_cam is None:
            hunter = next((p for p in self.state["visible_players"] if p.get("role") == "HUNTER"), None)
            me = hunter or self.state["you"]
            self.spectator_cam = self.positions.get(me["id"], (me["x"], me["y"]))
        dx, dy = self._wasd()
        w, h = self.house.pixel_size
        x = min(max(self.spectator_cam[0] + dx * SPECTATOR_CAM_SPEED * dt, 0), w)
        y = min(max(self.spectator_cam[1] + dy * SPECTATOR_CAM_SPEED * dt, 0), h)
        self.spectator_cam = (x, y)

    def _danger(self) -> float:
        """STATE.danger for an alive Survivor in a round, else 0."""
        st = self.state
        if not st or st["phase"] != "ROUND" or st["role"] != "SURVIVOR" or self.reconnecting is not None:
            return 0.0
        return st.get("danger") or 0.0

    def _update_audio(self) -> None:
        """All sounds of this frame (client/sound_director.py), plus the jump-scare shake and flash."""
        now = time.monotonic()
        countdown = None
        if self.lobby and self.lobby.get("countdown") is not None and self.state and self.state["phase"] != "ROUND":
            countdown = self.lobby["countdown"] - (now - self.lobby["_received"])
        self.sound.frame(self.state if self.reconnecting is None else None, now, self.positions,
                         countdown, self.flicker.burst_until)
        self._check_barrier_bump(now)
        if self.sound.jump_scare_at > self.scare_seen:  # the Hunter just appeared: short shake + red flash
            self.scare_seen = self.sound.jump_scare_at
            self.shake.start(now, 9, 0.4)
            self.flash_until = now + 0.35

    def _check_barrier_bump(self, now: float) -> None:
        """v11: a dull thud and a small shake when we (the Hunter) push against a shut room's door.
        Checked once per new STATE, because the position only changes when one arrives."""
        st = self.state
        if (not st or st["phase"] != "ROUND" or st["role"] != "HUNTER" or self.reconnecting is not None
                or st.get("tick") == self.barrier_tick):
            return
        self.barrier_tick = st.get("tick", -1)
        me = st["you"]
        move = (0.0, 0.0) if self.pause_open or self.leaving_since else self._wasd()
        if self.barriers.bumped(self.house, me.get("floor", 0), (me["x"], me["y"]), move, now):
            self.audio.play("barrier_thud", 0.7)
            self.shake.start(now, 5, 0.25)

    @property
    def last_beat(self) -> float:
        """When the last heartbeat played (the danger vignette pulses with it)."""
        return self.sound.last_beat

    def _listener(self) -> tuple[tuple[float, float], int]:
        """Where our ears are: our own position; ghosts hear from the Hunter or their free camera."""
        st = self.state
        if st is None:
            return (0.0, 0.0), 0
        me = st["you"]
        if st["role"] == "SPECTATOR":
            ghost_of = self._hunter_view(st)
            if ghost_of is not None:
                return self.positions.get(ghost_of["id"], (ghost_of["x"], ghost_of["y"])), ghost_of.get("floor", 0)
            if self.spectator_cam is not None:
                return self.spectator_cam, self.ghost_floor
        return self.positions.get(me["id"], (me["x"], me["y"])), me.get("floor", 0)

    def _interpolate(self) -> None:
        """Display positions = the world ~100 ms ago, blended between two snapshots."""
        self.positions = self.interp.sample(time.monotonic())

    # --- drawing ------------------------------------------------------------------------------
    def _draw(self) -> None:
        """Render one frame."""
        st = self.state
        if st is None:
            self.screen.fill(theme.BG)
            theme.text(self.screen, f"Entering room {self.net.room_code}...",
                       (self.screen.get_width() // 2, self.screen.get_height() // 2), 30, TEXT, "center")
        elif st["phase"] == "ROUND" and st["role"] == "HUNTER" and st["head_start_left"] > 0:
            self.renderer.draw_blackout("You are the HUNTER",
                                        f"The survivors are hiding... released in {st['head_start_left']:.0f} s")
        else:
            self._draw_world(st)
            self._draw_overlays(st)
        if self.show_net:
            self.renderer.draw_net_panel(self._net_lines())
        if self.reconnecting is not None:
            since, reason = self.reconnecting
            self.renderer.draw_message("Reconnecting...", f"{reason}  -  retrying for "
                                       f"{max(0, config.RESUME_WINDOW - (time.monotonic() - since)):.0f} more s")
        if self.leaving_since is not None:
            self.renderer.draw_message("Leaving the room...", "back to the room menu in a moment")
        if self.disconnect_reason is not None:
            self.renderer.draw_message("Disconnected", self.disconnect_reason, "press any key")
        elif self.pause_open:
            self.pause.draw(self.screen, time.monotonic())
        display.present()

    def _net_lines(self) -> list[str]:
        """F3 network HUD contents."""
        n, st = self.net, self.state or {}
        rtt = f"{n.rtt_ms:.1f} ms" if n.rtt_ms is not None else "n/a"
        server_drops = (st.get("net") or {}).get("dropped_snapshots", 0)
        return [f"FPS {self.clock.get_fps():.0f} (target {config.FPS})    draw {self.frame_ms:.1f} ms/frame",
                f"NETWORK (F3)   room {n.room_code}   player #{n.player_id}",
                f"ping {rtt}    packets/s in {n.rates['msgs_in']:.0f}  out {n.rates['msgs_out']:.0f}"
                f"    STATE/s {n.rates['states']:.0f}",
                f"dropped snapshots: server {server_drops}, client {n.totals['dropped_states']}"
                f"    dropped inputs {n.totals['dropped_inputs']}",
                f"reconnects {n.reconnects}    entities filtered by visibility {st.get('filtered', 0)}",
                f"interpolation delay {self.interp.delay * 1000:.0f} ms    buffered "
                f"{self.interp.buffered_ms(time.monotonic()):.0f} ms ahead    tick {st.get('tick', '-')}"]

    def _draw_world(self, st: dict[str, Any]) -> None:
        me = st["you"]
        ghost_of = self._hunter_view(st)  # ghosts ride along with the Hunter by default
        if ghost_of is not None:
            focus = self.positions.get(ghost_of["id"], (ghost_of["x"], ghost_of["y"]))
        elif st["role"] == "SPECTATOR" and self.spectator_cam is not None:
            focus = self.spectator_cam
        else:
            focus = self.positions.get(me["id"], (me["x"], me["y"]))
        now = time.monotonic()
        base = self.renderer.camera_offset(focus)
        ox, oy = self.shake.offset(now)
        self.cam = cam = (base[0] + ox, base[1] + oy)
        inspected = st["room"]["inspected"] if st["role"] == "HUNTER" else []
        floor = self._view_floor(st)
        self.renderer.draw_house(cam, inspected, floor)
        self.renderer.draw_portals(cam, floor, now)
        maze = isinstance(self.renderer, MazeRenderer)
        if maze:                                    # v12: potions (from STATE) and drifting dust
            self.renderer.draw_potions(st.get("potions", []), cam, now)
            self.dust.draw(self.screen, cam, now)
        self.renderer.draw_blood(self.haunt.blood_on(floor), cam)
        hunters = {p["id"] for p in st["visible_players"] if p.get("role") == "HUNTER"}
        anim = self.animator.update(self.positions, now, heavy=hunters)
        for hid in hunters:  # axe swing after a catch
            frame = swing_frame(self.haunt.swings.get(hid), now)
            if frame is not None:
                anim[hid] = (anim.get(hid, (0.0, 0))[0], frame)
        hunter = next((p for p in st["visible_players"]
                       if p.get("role") == "HUNTER" and p.get("floor", 0) == floor), None)
        self.scratches.track(now, self.positions.get(hunter["id"], (hunter["x"], hunter["y"]))
                             if hunter and st["phase"] == "ROUND" else None)
        self.scratches.draw(self.screen, now, cam)  # under the darkness: only seen where it's lit
        players = [p for p in st["visible_players"] if p.get("floor", 0) == floor]
        people = [self.positions.get(p["id"], (p["x"], p["y"])) for p in players if not p.get("hidden")]
        creaks = [(n["x"], n["y"]) for seen, n in self.ripples.values()
                  if n["kind"] == "door" and n.get("floor", 0) == floor and now - seen < DOOR_NOISE_OPEN]
        locked = st.get("locked_doors", [])
        self.renderer.draw_doors(open_doors(self.house.doors.values(), floor, people, creaks), locked, cam, floor)
        dark = (st["phase"] == "ROUND" and st["role"] in ("HUNTER", "SURVIVOR") and me["alive"]) or ghost_of
        regions = None                              # v14: the rooms we see (None = no fog)
        if dark and st["phase"] == "ROUND" and self.house.room_fog:
            regions = self.fog.update(self.house, floor, focus, now)
        else:
            self.fog.reset()
        if dark:
            self._draw_lighting(st, cam, floor, focus, ghost_of is not None, now, regions)
        self.renderer.draw_portrait_eyes(cam, floor, focus, now, regions)
        if regions is not None:                     # over the floor, props, spots, holes and lights of other rooms
            hunter_look = st["role"] == "HUNTER" or ghost_of is not None
            self.fog.draw(self.screen, self.house, floor, cam, HUNTER_FOG_COLOR if hunter_look else FOG_COLOR)
        self.renderer.draw_locked_labels(locked, cam, floor)
        shut = (self.barriers.doors_on(self.house, floor, now)   # v11: only the Hunter sees the barriers
                if st["role"] == "HUNTER" and st["phase"] == "ROUND" else [])
        self.renderer.draw_room_barriers(shut, cam, now)
        if ghost_of is not None:  # only what the server says the Hunter sees (plus fellow ghosts)
            players = [p for p in players if p.get("seen_by_hunter") or p.get("role") == "SPECTATOR"]
        else:  # the Hunter never gets traps
            self.renderer.draw_traps([t for t in st["my_traps"] if t.get("floor", 0) == floor], cam)
        self.renderer.draw_players(players, self.positions, self.net.player_id, cam, anim)
        if now < self.flash_until:
            self.renderer.draw_tint((170, 0, 0), int(160 * (self.flash_until - now) / 0.6))
        self.renderer.draw_screen_blood(self.haunt.splatter(now))
        self.renderer.draw_ripples([(now - seen, n) for seen, n in self.ripples.values()
                                    if now - seen < RIPPLE_SECONDS and n.get("floor", 0) == floor], cam)
        sense = (st.get("abilities") or {}).get("sense") or {}
        if sense.get("active_left", 0) > 0:  # Hunter sensing: purple wash, ripples stand out
            self.renderer.draw_tint((90, 40, 140), 60)
        danger = self._danger()
        if danger > 0:
            pulse = max(0.0, 1.0 - (now - self.last_beat) / 0.35)  # flashes with each heartbeat
            self.renderer.draw_vignette(danger * 0.75 + pulse * danger * 0.25)
        teleporting = me.get("teleporting")
        if teleporting:  # v6: violet swirl that swallows the screen during the 1 s teleport
            done = 1.0 - teleporting["left"] / config.PORTAL_TIME
            self.renderer.draw_tint((90, 40, 150), int(220 * max(0.0, min(1.0, done))))
        climbing = me.get("climbing")
        if climbing:  # fade to black on the stairs, fade back in on arrival
            done = 1.0 - climbing["left"] / config.STAIRS_TIME
            self.renderer.draw_tint((0, 0, 0), int(235 * max(0.0, min(1.0, done))))
        elif now - self.arrived_at < ARRIVE_FADE:
            self.renderer.draw_tint((0, 0, 0), int(235 * (1 - (now - self.arrived_at) / ARRIVE_FADE)))
        if now - self.warped_at < WARP_FADE:          # v12: warp / potion: a quick dark fade back in
            self.renderer.draw_tint((4, 8, 6), int(250 * (1 - (now - self.warped_at) / WARP_FADE)))
        if dark:  # vignette: over the world, under the HUD
            draw_effects(self.lighting)
        if st["role"] != "SPECTATOR":
            self.room_label.update(me.get("room"), now)
            room = self.house.rooms.get(self.room_label.room or "")   # None until the map matches the server's
            if room is not None:
                self.renderer.draw_room_label(room.name, self.house.display_name if maze
                                              else config.FLOOR_NAMES[room.floor], self.room_label.alpha(now))
        if shut and not climbing:
            self.renderer.draw_barrier_countdowns(shut, cam)

    def _draw_lighting(self, st: dict[str, Any], cam: tuple[int, int], floor: int,
                       focus: tuple[float, float], riding: bool, now: float,
                       regions: frozenset[str] | None = None) -> None:
        """Darkness, lights and tints for this frame (client/lighting.py), then the faint blood layer.
        Only looks: who is *visible* was already decided by the server's STATE."""
        me = st["you"]
        if st["role"] == "HUNTER" or riding:
            look = "hunter"
        elif me.get("hidden"):
            look = "hidden"
        else:
            look = "survivor"
        hunters = []
        for p in st["visible_players"]:
            if p.get("role") != "HUNTER" or p.get("floor", 0) != floor:
                continue
            hx, hy = self.positions.get(p["id"], (p["x"], p["y"]))
            mine = p["id"] == me["id"] or riding
            if p["id"] != me["id"] and p.get("torch") is False:
                continue                              # v17: a Hunter with the torch off shows no beam
            aim = self.aim if p["id"] == me["id"] else p.get("aim", 0.0)  # own view follows the mouse
            hunters.append((hx, hy, aim, bool(p.get("lantern")), mine))
        beams = [(*self.positions.get(p["id"], (p["x"], p["y"])), p.get("aim", 0.0)) for p in st["visible_players"]
                 if p.get("role") == "SURVIVOR" and p["id"] != me["id"] and p.get("floor", 0) == floor
                 and p.get("torch", True) and not p.get("hidden") and st["phase"] == "ROUND"]
        outdoor = self.house.map_id == config.MAP_MAZE
        others = [self.positions.get(p["id"], (p["x"], p["y"])) for p in st["visible_players"]
                  if outdoor and p["id"] != me["id"] and p.get("floor", 0) == floor and not p.get("hidden")]
        view = View(floor=floor, cam=cam, now=now, look=look, me=focus, aim=self.aim,
                    flashlight_on=self.flashlight_on, danger=self._danger(),
                    house_light=self.flicker.level(now), hunters=hunters, outdoor=outdoor, others=others,
                    potions=[(p["x"], p["y"]) for p in st.get("potions", [])] if outdoor else [],
                    regions=regions, beams=beams,
                    hunter_torch=self.flashlight_on or st["role"] != "HUNTER")
        events = draw_scene(self.lighting, view)
        if look != "hidden":
            if not outdoor:                           # v15: not on The Maze (nothing shows outside the torch)
                self.renderer.draw_faint(cam, floor, 38)  # blood and photos: faintly there even in the dark
        listener, ear_floor = self._listener()
        for pos in events["buzz"]:
            self.audio.play_at("buzz", pos, floor, listener, ear_floor, 0.5)
        if events["thunder"]:
            self.audio.play("thunder", 0.8)
        self.lighting.watch_fps(self.clock.get_fps(), now)

    def _draw_overlays(self, st: dict[str, Any]) -> None:
        """HUD (client/hud.py), banners, prompts, toasts, then the lobby panel / results."""
        now = time.monotonic()
        me, role, phase = st["you"], st["role"], st["phase"]
        room = self.house.rooms.get(me.get("room") or "")      # (a STATE may come before the LOBBY with the map)
        room_name = room.name if room else None
        in_lobby = phase in ("LOBBY", "COUNTDOWN")
        place = self.hud.place(self._view_floor(st), None if role == "SPECTATOR" and phase == "ROUND" else room_name,
                               self.house.display_name if self.house.map_id == config.MAP_MAZE else None)
        if phase == "ROUND":
            note = None
            if st["head_start_left"] > 0:
                note = f"the Hunter is released in {st['head_start_left']:.0f} s"
            self.hud.timer(st["time_left"] or 0.0, now, note)
            status = None
            if role == "SPECTATOR":
                status = "Free camera" if self.ghost_free else "Watching through the Hunter's eyes"
            danger = (st.get("danger") or 0.0) if role == "SURVIVOR" and me["alive"] else None
            ident = self.hud.identity(me["name"], role, st.get("survivors"), status, danger,
                                      now - self.last_beat)
            top = ident.bottom + (30 if status else 10)
            if role == "HUNTER":
                self.hud.slots(hunter_slots(st, self.flashlight_on), top, now)
                hx, hy = self.positions.get(me["id"], (me["x"], me["y"]))
                self.radar.draw(self.screen, (place.right, place.bottom + 8), (hx, hy, me.get("floor", 0)), now)
            elif role == "SURVIVOR" and me["alive"]:
                sneaking = bool(pygame.key.get_mods() & pygame.KMOD_SHIFT) and not me["hidden"]
                self.hud.slots(survivor_slots(me, self.flashlight_on, sneaking), top, now)
        self.events = [e for e in self.events if now - e[0] < EVENT_SHOW_SECONDS]
        self.renderer.draw_events([(text, color) for _, text, color in self.events], place.bottom + 14)
        self._draw_catches(now)

        if me.get("climbing"):
            going = "up" if me["climbing"]["to"] > me.get("floor", 0) else "down"
            self.renderer.draw_banner(f"Climbing {going} the stairs...", TEXT, 150)
        if me.get("teleporting"):
            self.renderer.draw_banner("The portal pulls you in...", (200, 150, 255), 150)
        if phase == "ROUND":
            if role == "HUNTER" and st["frozen_left"] > 0:
                self.renderer.draw_banner(f"Frozen by a trap!  {st['frozen_left']:.1f} s", WARN, 150)
            if me.get("inspecting"):
                self.renderer.draw_banner(f"Inspecting the {_spot_name(me['inspecting']['spot_id'])}...", GOLD, 150)
            fallen = me.get("fallen")
            if fallen and role == "SURVIVOR":   # v10: SPACE x5 to climb out of the hole
                self.renderer.draw_climb_bar(fallen["presses"], fallen["needed"],
                                             now - self.climb_pressed_at)
            b = self.breath
            if b is not None and role == "SURVIVOR":
                sweep = b["sweep"]
                self.renderer.draw_breath_bar((now - b["seen"]) / sweep,
                                              (b["window"][0] / sweep, b["window"][1] / sweep), b["answered"])
        action = self._interaction()
        if action and not self.pause_open:   # in the lobby: centred right of the panel, not under it
            self.renderer.draw_prompt(action[2], (LOBBY_PANEL.right + self.screen.get_width()) // 2
                                      if in_lobby else None)
        if self.banner and now - self.banner[2] < BANNER_SECONDS:
            self.renderer.draw_banner(self.banner[0], self.banner[1], 110 if phase == "ROUND" else 70)
        world = pygame.Rect(LOBBY_PANEL.right, 0, self.screen.get_width() - LOBBY_PANEL.right,
                            self.screen.get_height()) if in_lobby else self.screen.get_rect()
        if in_lobby and self.lobby:
            self.lobby_view.draw(self.screen, self.lobby, self.net.player_id, now)
            if self.lobby.get("countdown") is not None:
                draw_countdown(self.screen, self.lobby, world)
        if self.result and now - self.result_at < RESULTS_SECONDS:
            self._draw_results(world.center)

    def _draw_catches(self, now: float) -> None:
        """Big caught toasts (3 s each, the newest few stacked, fading out) and the kill feed."""
        self.caught_toasts = [t for t in self.caught_toasts if now - t[0] < CAUGHT_TOAST_SECONDS]
        shown = self.caught_toasts[-CAUGHT_TOASTS_MAX:]
        self.renderer.draw_caught_toasts([(text, min(1.0, (CAUGHT_TOAST_SECONDS - (now - at)) / 0.4))
                                          for at, text in shown])
        if self.kill_feed:
            self.renderer.draw_kill_feed(list(self.kill_feed))

    def _draw_results(self, center: tuple[int, int]) -> None:
        r = self.result or {}
        s = r.get("stats", {})
        names = [h.get("name") for h in r.get("hunters") or [] if isinstance(h, dict)] or [r.get("hunter_name")]
        several = len(names) > 1
        won = ("The Hunters win" if several else "The Hunter wins") if r.get("winner") == "HUNTER" \
            else "The Survivors win"
        lines = [
            (f"{'Hunters' if several else 'Hunter'}: {join_names(names)}  -  {r.get('reason')}", TEXT),
            (f"Caught: {', '.join(s.get('caught', [])) or 'nobody'}", WARN),
            (f"Still free: {', '.join(s.get('survivors_left', [])) or 'nobody'}", ME_COLOR),
            (f"Traps placed {s.get('traps_placed', 0)}, triggered {s.get('traps_triggered', 0)}   "
             f"Inspections {s.get('inspections', 0)}   Portal jumps {s.get('teleports', 0)}", theme.BONE_DIM),
        ]
        self.renderer.draw_panel(f"Round {r.get('round')}: {won}", lines,
                                 "Space: close     R: ready for the next round", center)


def join_names(names: list[Any]) -> str:
    """'Bob', 'Bob and Eve', 'Bob, Eve and Max' (v16 banners and results)."""
    names = [str(n) for n in names if n]
    return " and ".join(names) if len(names) < 3 else f"{', '.join(names[:-1])} and {names[-1]}"


def track_choice(audio: Audio) -> str:
    """'Haunted house  (1/3)' for the music track row."""
    track = audio.current_track()
    if track is None:
        return "none (add files to assets/sounds/music)"
    return f"{track_label(track)}  ({audio.tracks.index(track) + 1}/{len(audio.tracks)})"


def _kind_name(kind: str) -> str:
    """'fridge_side' -> 'fridge side'."""
    return kind.replace("_", " ")


def _spot_name(spot_id: str | None) -> str:
    """'kitchen_cupboard_1' -> 'kitchen cupboard'."""
    if not spot_id:
        return "?"
    return " ".join(spot_id.split("_")[:-1])


def default_log_file() -> str | None:
    """The windowed .exe has no console, so it logs to ``logs\\client.log`` in the user data folder (next
    to ``client_settings.json``); from source the log goes to the console only (None)."""
    if not is_frozen():
        return None
    return str(SETTINGS_FILE.parent / "logs" / "client.log")


def main() -> None:
    """Parse args, then: title -> help / name -> Rooms (create or join on the same Wi-Fi) -> game, and back."""
    parser = argparse.ArgumentParser(description="Escape the Hunter")
    parser.add_argument("--name", default=None, help="prefills the name screen (1-16 chars)")
    parser.add_argument("--port", type=int, default=config.DEFAULT_PORT,
                        help="TCP port for a room you create (any free port if it is taken)")
    parser.add_argument("--find-port", type=int, default=config.FIND_PORT,
                        help="UDP port for finding rooms by code (default 5557)")
    parser.add_argument("--log-file", default=None)
    parser.add_argument("--debug", action="store_true")
    parser.add_argument("--smoke-test", action="store_true",
                        help="check a build: find the fonts/sounds, open the window, bake the house, host a room, "
                             "find it by code (UDP + TCP scan), join it, exit 0 (or 1)")
    args = parser.parse_args()
    if args.log_file is None:
        args.log_file = default_log_file()
    setup_logging(args.log_file, args.debug)       # never raises: falls back to %TEMP%, then stderr
    log.info("%s %s (protocol v%d)", APP_NAME, __version__, config.PROTOCOL_VERSION)
    if is_frozen():
        log.info("user data folder: %s", SETTINGS_FILE.parent)
    moved = adopt_legacy_settings(SETTINGS_FILE)  # before anything reads the settings
    if moved:
        log.info("SETTINGS %s", moved)
    if args.smoke_test:
        sys.exit(smoke_test(args))

    pygame.init()
    set_window_icon()                              # before set_mode, so the window and taskbar get it
    screen = display.Display().open()              # resizable window; everything draws to this 1280x720 canvas
    display.set_smooth(VideoSettings.load(SETTINGS_FILE).high)
    pygame.display.set_caption("Escape the Hunter")
    ui = Ui(screen, Audio())
    prefill = clean_name(args.name or "") or load_saved_name()
    shared: Shared | None = None
    try:
        while True:
            pygame.display.set_caption("Escape the Hunter")
            choice = title_screen(ui)
            if choice == "quit":
                return
            if choice == "help":
                help_screen(ui)
                continue
            name = ask_name(screen, prefill, ui=ui)
            if name is None:
                continue                                  # Esc: back to the title
            prefill = name
            if shared is None:
                shared = Shared(screen, ui.audio)         # bakes the house once
            if not rooms(ui, args, name, shared):
                return                                    # window closed
    finally:
        pygame.quit()


def rooms(ui: Ui, args: argparse.Namespace, name: str, shared: Shared) -> bool:
    """v20: the Rooms screen. Create or join a room, play, come back here. False = the window was closed."""
    notice = ""
    while True:
        pygame.display.set_caption("Escape the Hunter - Rooms")
        choice = rooms_menu(ui, notice)
        if choice == "quit":
            return False
        if choice == "back":
            return True
        outcome = create_and_play(ui, args, name, shared) if choice == "create" else \
            join_and_play(ui, args, name, shared)
        if outcome is False:
            return False
        notice = outcome


def create_and_play(ui: Ui, args: argparse.Namespace, name: str, shared: Shared) -> str | bool:
    """Create Room: run the server in this program, join it as the host (it gets a 3-digit code), play.
    Returns a notice for the Rooms screen ("" = none) or False if the window was closed."""
    address = main_lan_ip()                          # this PC on the Wi-Fi (never a typed or fixed address)
    if not address:
        return "This PC isn't on a network. Connect to the Wi-Fi first."
    if not prepare_firewall(ui):
        return False
    busy_frame(ui, "Opening your room...")
    hosted = HostedRoom(name, port=args.port, find_port=args.find_port)
    try:
        try:
            port = hosted.start()
        except OSError as exc:
            log.error("HOSTING failed: %s", exc)
            return "Couldn't open a room on this PC (the network refused it)."
        net = NetworkClient(address, port, name, log)
        try:
            net.connect()
        except (OSError, ProtocolError, ServerRejected) as exc:
            log.error("HOSTING: cannot join our own room: %s", exc)
            return "Couldn't open the room. Is this PC on the Wi-Fi?"
        net.create_room()
        error = wait_joined(ui, net, "Opening your room")
        if error is not None:
            net.close("quit")
            return error
        log.info("HOSTING room code %s", net.room_code)
        return play_room(ui, net, shared)
    finally:
        hosted.stop("host left")                     # everyone else gets ROOM_CLOSED: "The host left the room"


_firewall_checked = False


def prepare_firewall(ui: Ui) -> bool:
    """v21: the first time this run hosts, add the firewall allow rules (or show the one-time "click Allow"
    note when that needs admin rights). False if the window was closed."""
    global _firewall_checked
    if _firewall_checked:
        return True
    _firewall_checked = True
    busy_frame(ui, "Opening your room...")
    outcome = firewall.ensure_rules()
    if firewall.should_show_note(outcome):
        firewall.remember_note_shown()
        return firewall_note(ui, firewall.ALLOW_NOTE)
    return True


def join_and_play(ui: Ui, args: argparse.Namespace, name: str, shared: Shared) -> str | bool:
    """Join Room (v21): type the code, find the PC hosting it on the Wi-Fi (UDP query + TCP scan at once),
    join. Returns a notice for the Rooms screen or False if the window was closed."""
    screen = JoinCodeScreen(ui)
    while True:
        code = screen.run()
        if code == "quit":
            return False
        if not isinstance(code, int):
            return ""                                # Back
        result = screen.search(RoomFinder(code, find_port=args.find_port, game_port=args.port))
        if result is None:
            return False
        if result.status != FOUND or result.host is None or result.port is None:
            screen.error = find_error_text(result, code)
            ui.sound("ui_error")
            continue
        busy_frame(ui, f"Joining room {code}...")
        net = NetworkClient(result.host, result.port, name, log)
        try:
            net.connect()
        except (OSError, ProtocolError, ServerRejected) as exc:
            log.warning("JOIN room %d failed: %s", code, exc)
            screen.error = ("That game refused us: " + exc.reason) if isinstance(exc, ServerRejected) \
                else f"Found room {code} but couldn't connect. {NO_ANSWER_TEXT}"
            continue
        net.join_room(code)
        error = wait_joined(ui, net, f"Joining room {code}")
        if error is None:
            return play_room(ui, net, shared)
        net.close("quit")
        screen.error = error


def play_room(ui: Ui, net: NetworkClient, shared: Shared) -> str | bool:
    """The room lobby and its rounds on one connection, until we leave or lose the room.
    Returns a notice for the Rooms screen or False if the window was closed."""
    try:
        pygame.display.set_caption(f"Escape the Hunter - Room {net.room_code} - {net.name}")
        game = GameClient(net, ui.screen, shared)
        outcome = game.run()
        if outcome == "quit":
            return False
        if outcome == "room_lost":
            return game.room_lost_reason
        if outcome == "disconnected":
            return f"Disconnected: {game.disconnect_reason or 'connection lost'}"
        return ""
    finally:
        net.close("quit")


WINDOW_ICON = resource_path("assets", "icon_256.png")   # bundled next to the client in the .exe build


def set_window_icon(path: Path = WINDOW_ICON) -> bool:
    """Give the game window (title bar + taskbar) the game's icon. A missing or broken file is only
    logged: the game never fails to start over its icon. Call before ``pygame.display.set_mode``."""
    try:
        pygame.display.set_icon(pygame.image.load(str(path)))
    except (FileNotFoundError, pygame.error) as exc:
        log.warning("window icon skipped (%s): %s", path, exc)
        return False
    return True


def smoke_test(args: argparse.Namespace) -> int:
    """``--smoke-test``: prove a build works without anyone clicking: its files, the window, hosting a room,
    finding it by its code (UDP query and TCP scan, each on its own) and joining it. Exit code 0 = OK."""
    needed = [theme.FONT_DIR / theme.DISPLAY_FONT, theme.FONT_DIR / theme.TEXT_FONT,
              SOUND_DIR / "heartbeat.wav", SOUND_DIR / "menu_music.wav"]
    missing = [str(p) for p in needed if not p.is_file()]
    tracks = [p for p in (SOUND_DIR / "music").glob("*") if p.suffix.lower() in (".wav", ".ogg", ".mp3")]
    sounds = list(SOUND_DIR.glob("*.wav"))
    log.info("SMOKE TEST files: fonts in %s, %d sounds, %d music tracks, missing %s",
             theme.FONT_DIR, len(sounds), len(tracks), missing or "none")
    if missing or not tracks:
        log.error("SMOKE TEST FAILED: files missing")
        return 1
    pygame.init()
    hosted = HostedRoom("SmokeTest", port=args.port, find_port=args.find_port)
    try:
        log.info("SMOKE TEST window icon: %s", "set" if set_window_icon() else "missing (skipped)")
        screen = display.Display().open(fullscreen=False)  # the resizable window + its fixed canvas
        shared = Shared(screen, Audio())                  # loads the sounds and bakes the house drawings
        theme.text(screen, "smoke test", (20, 20))        # renders with the bundled font
        display.present()
        log.info("SMOKE TEST window open, sounds loaded, house baked (%dx%d px)", *shared.house.pixel_size)
        address = main_lan_ip()
        if not address:
            log.error("SMOKE TEST FAILED: this PC is on no network")
            return 1
        port = hosted.start()
        host = NetworkClient(address, port, "SmokeHost", log)
        try:
            host.connect()
            host.create_room()
            code = host.wait_for_room(5.0)
        except (OSError, ProtocolError, ServerRejected, RoomRefused, TimeoutError) as exc:
            log.error("SMOKE TEST FAILED: cannot open a room: %s", exc)
            return 1
        for how, udp, scan in (("udp", True, False), ("tcp", False, True)):
            found = RoomFinder(code, find_port=args.find_port, game_port=port, udp=udp, scan=scan)
            found.start()
            result = found.wait()
            if result is None or result.status != FOUND:
                log.error("SMOKE TEST FAILED: room %d not found by the %s search (%s)", code, how,
                          result.status if result else "no result")
                return 1
            log.info("SMOKE TEST room %d found by the %s search in %.2f s", code, how, result.seconds)
        guest = NetworkClient(result.host or address, result.port or port, args.name or "SmokeGuest", log)
        try:
            guest.connect()
            guest.join_room(code)
            guest.wait_for_room(5.0)
        except (OSError, ProtocolError, ServerRejected, RoomRefused, TimeoutError) as exc:
            log.error("SMOKE TEST FAILED: found room %d but cannot join it: %s", code, exc)
            return 1
        log.info("SMOKE TEST OK: hosted room %d on TCP %d, found it by UDP and by TCP scan, joined it as %r "
                 "(game %s, protocol v%d)", code, port, guest.name, __version__, config.PROTOCOL_VERSION)
        guest.close("quit")
        host.close("quit")
        return 0
    except OSError as exc:
        log.error("SMOKE TEST FAILED: %s", exc)
        return 1
    finally:
        hosted.stop("smoke test over")
        pygame.quit()


if __name__ == "__main__":
    main()
