"""Room lobby panel (client only, v9): room code, players, host settings, Ready / Start / Leave.

Drawn on the left of the screen while the players can still walk around the house on the right.
It only shows the server's LOBBY message and turns clicks / keys into requests ("intents") that
client/main.py sends: READY, START, LOBBY_SETTINGS, LEAVE_ROOM. The server decides everything
(who is host, whether Start is allowed); ``can_start`` comes from LOBBY.
v16: the Hunters row (1-3), the "Chosen by" row (Random / Host picks) and, in "Host picks", the host
clicks names in the player list (or presses 1-8) to pick the Hunters; everyone sees an axe next to
each picked name. Why Start is locked comes from LOBBY.start_blocker.
"""
from __future__ import annotations

import math
import time
from typing import Any

import pygame

from client import display
from client import theme
from client.lobby_menu import LobbyMenu
from client.maze_art import map_preview
from common import config

PANEL = pygame.Rect(14, 14, 430, config.SCREEN_HEIGHT - 28)
PREVIEW = (112, 54)          # v12: size of each map picture in the Map row

Intent = tuple[Any, ...]   # ("ready", bool) | ("start",) | ("leave",) | ("swallow",) |
#                            ("settings", {LOBBY_SETTINGS fields: duration_s, floors, map_name, hunter_count,
#                                          hunter_mode, hunters})   (fields left out = unchanged)
ROUND_TAG_ROOM = 84          # px kept free on each side of the centred room-code title for the "Round N" tag
PICK_KEYS = {getattr(pygame, f"K_{i}"): i - 1 for i in range(1, 9)}   # v16: 1-8 pick a player (host picks)


def room_title_size(name: str, width: int = PANEL.width - 48) -> int:
    """The biggest display size (from 58 down to 26) at which the room title fits the panel."""
    for size in range(58, 26, -4):
        if theme.font(size, display=True).size(name)[0] <= width:
            return size
    return 26


def start_hint(lobby: dict[str, Any], is_host: bool) -> str:
    """Why Start is locked (or that it is not), from the LOBBY message (v16: the server's start_blocker)."""
    players = lobby.get("players", [])
    need = lobby.get("min_players", config.MIN_PLAYERS)
    if lobby.get("countdown") is not None:
        return "The round is starting..."
    if len(players) < need:
        return f"Waiting for players: at least {need} are needed"
    blocker = lobby.get("start_blocker")
    if isinstance(blocker, str) and "ready" not in blocker.lower():
        return blocker                       # e.g. "2 Hunters need at least 3 players", "Host: pick 2 Hunters"
    waiting = sum(1 for p in players if not p["ready"])
    if waiting:
        return f"Waiting for {waiting} player{'s' if waiting > 1 else ''} to get ready"
    if is_host:
        return "Everyone is ready: press Start"
    host = next((p["name"] for p in players if p["id"] == lobby.get("host_id")), "the host")
    return f"Everyone is ready: waiting for {host} to start"


class LobbyView:
    """The panel plus its buttons. ``handle`` returns an intent or None; ``draw`` paints the panel."""

    def __init__(self, sound: Any = None) -> None:
        self.sound = sound or (lambda name: None)
        self.buttons: dict[str, theme.Button] = {}
        self.arrows: dict[str, tuple[pygame.Rect, pygame.Rect]] = {}   # settings row -> (left, right) arrows
        self.previews: dict[str, pygame.Rect] = {}                      # v12: map -> its picture (click = pick)
        self.names: dict[str, pygame.Rect] = {}                         # v16: player name -> its row (click = pick)
        self._pictures: dict[tuple[str, int], pygame.Surface] = {}
        self._hover: str | None = None

    # --- input --------------------------------------------------------------------------------------
    def handle(self, event: pygame.event.Event, lobby: dict[str, Any] | None, my_id: int | None) -> Intent | None:
        """Keys R / Enter / H / C / T / B / P / 1-8 and clicks on the panel. Returns an intent, or None if not ours."""
        if not lobby:
            return None
        host = LobbyMenu.is_host(lobby, my_id)
        me = next((p for p in lobby.get("players", []) if p["id"] == my_id), None)
        ready = bool(me and me["ready"])
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_r:
                return self._press("ready", ("ready", not ready))
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER) and host:
                return self._press("start", ("start",))
            if event.key == pygame.K_b and LobbyMenu.map_name(lobby) != config.MAP_HOUSE:
                return None                                       # no Building row on The Maze
            if event.key in PICK_KEYS and host and LobbyMenu.hunter_mode(lobby) == config.HUNTER_MODE_HOST:
                players = lobby.get("players", [])
                if PICK_KEYS[event.key] < len(players):
                    self.sound("ui_click")
                    return self._pick_intent(lobby, players[PICK_KEYS[event.key]]["name"])
                return None
            if event.key in (pygame.K_h, pygame.K_c, pygame.K_t, pygame.K_b, pygame.K_p):  # a guest gets NACK "not host"
                self.sound("ui_click")
                return self._setting_intent(lobby, {pygame.K_h: "hunters", pygame.K_c: "mode", pygame.K_t: "time",
                                                    pygame.K_b: "floors", pygame.K_p: "map"}[event.key], 1)
            return None
        if event.type == pygame.MOUSEMOTION:
            hot = next((k for k, b in self.buttons.items() if b.enabled and b.rect.collidepoint(event.pos)), None)
            if hot is not None and hot != self._hover:
                self.sound("ui_hover")
            self._hover = hot
            return None
        if event.type != pygame.MOUSEBUTTONDOWN or event.button not in (1, 3):
            return None
        for key, b in self.buttons.items():
            if b.rect.collidepoint(event.pos):
                return self._press(key, {"ready": ("ready", not ready), "start": ("start",),
                                         "leave": ("leave",)}[key])
        for name, rect in self.previews.items():                # v12: click a map picture to pick it
            if rect.collidepoint(event.pos) and host:
                self.sound("ui_click")
                return ("settings", {**LobbyMenu.base(lobby), "map_name": name})
        if host and LobbyMenu.hunter_mode(lobby) == config.HUNTER_MODE_HOST:   # v16: click a name to pick it
            for name, rect in self.names.items():
                if rect.collidepoint(event.pos):
                    self.sound("ui_click")
                    return self._pick_intent(lobby, name)
        for row, (left, right) in self.arrows.items():
            whole = left.union(right)
            if whole.collidepoint(event.pos) and host:
                step = -1 if left.collidepoint(event.pos) or event.button == 3 else 1
                self.sound("ui_click")
                return self._setting_intent(lobby, row, step)
        return ("swallow",) if PANEL.collidepoint(event.pos) else None   # clicks on the panel stop here

    @staticmethod
    def _setting_intent(lobby: dict[str, Any], row: str, step: int) -> Intent:
        """The LOBBY_SETTINGS request for one notch of a settings row (map / hunters / mode / time / floors)."""
        fields = LobbyMenu.base(lobby)
        if row == "map":
            fields["map_name"] = LobbyMenu.cycle_map(lobby, step)
        elif row == "hunters":
            fields["hunter_count"] = LobbyMenu.cycle_hunter_count(lobby, step)
        elif row == "mode":
            fields["hunter_mode"] = LobbyMenu.cycle_mode(lobby)
        elif row == "time":
            fields["duration_s"] = LobbyMenu.cycle_time(lobby, step)
        else:
            fields["floors"] = LobbyMenu.cycle_floors(lobby, step)
        return ("settings", fields)

    @staticmethod
    def _pick_intent(lobby: dict[str, Any], name: str) -> Intent:
        """v16 Host picks: pick or un-pick ``name`` (the server checks it)."""
        return ("settings", {**LobbyMenu.base(lobby), "hunters": LobbyMenu.toggle_pick(lobby, name)})

    def _press(self, key: str, intent: Intent) -> Intent:
        """A button or its key. A greyed Start is still sent: the server's NACK says why it is locked."""
        b = self.buttons.get(key)
        if b is None or b.enabled:
            self.sound(theme.press_sound(key))
        else:
            self.sound("ui_error")                     # greyed out: the NACK will say why
        return intent

    # --- drawing ------------------------------------------------------------------------------------
    def draw(self, screen: pygame.Surface, lobby: dict[str, Any], my_id: int | None, now: float) -> None:
        """The whole panel; remembers the button and arrow rects for ``handle``."""
        theme.panel(screen, PANEL, alpha=232)
        x, cx, y = PANEL.x + 24, PANEL.centerx, PANEL.y + 16
        host = LobbyMenu.is_host(lobby, my_id)
        code = lobby.get("room_code")                                    # v21: the code is how friends join
        title = f"Room code: {code}" if code is not None else "Room code: ---"
        size = room_title_size(title, PANEL.width - 2 * ROUND_TAG_ROOM)   # centred, clear of the "Round N" tag
        code_rect = theme.text(screen, title, (cx, y + 8), size, theme.BLOOD, "midtop", display=True)
        theme.text(screen, "friends on this Wi-Fi: Play > Join Room, type the code", (cx, code_rect.bottom + 2), 16,
                   theme.ASH, "midtop")
        theme.text(screen, f"Round {lobby.get('round', 0) + 1}", (PANEL.right - 18, PANEL.y + 14), 17,
                   theme.BONE_DIM, "topright", display=True)
        y = code_rect.bottom + 18
        players = lobby.get("players", [])
        picking = LobbyMenu.hunter_mode(lobby) == config.HUNTER_MODE_HOST
        picked = {n.lower() for n in LobbyMenu.picked(lobby)}
        heading_y = y
        y = self._heading(screen, f"Players  {len(players)}/{config.MAX_PLAYERS}", x, y)
        if picking:                                          # v16: who picks, and how many so far
            note = "click names to pick Hunters" if host else \
                f"Hunters picked {len(picked)}/{LobbyMenu.hunter_count(lobby)}"
            theme.text(screen, note, (PANEL.right - 24, heading_y + 6), 15, theme.ASH, "topright")
        two = len(players) > 4                              # v12: two columns so 8 players still fit
        col_w = (PANEL.right - 24 - x) // 2
        self.names = {}
        mouse = display.mouse_pos()
        for i, p in enumerate(players):
            px = x + (i % 2) * col_w if two else x
            py = y + (i // 2 if two else i) * 28
            right = px + col_w - 14 if two else PANEL.right - 36
            if p["id"] == lobby.get("host_id"):
                screen.blit(theme.crown(18), (px, py + 3))
            me = p["id"] == my_id
            row = pygame.Rect(px, py, right - px - 16, 28)
            self.names[p["name"]] = row
            if host and picking and row.collidepoint(mouse):
                pygame.draw.rect(screen, (50, 10, 14), row, border_radius=4)
            name = theme.text(screen, p["name"], (px + 26, py), 21, theme.BONE if me else theme.BONE_DIM)
            if me and not two:
                theme.text(screen, "(you)", (name.right + 8, py + 3), 16, theme.ASH)
            if p["name"].lower() in picked:                  # v16: everyone sees who was picked
                draw_axe(screen, (right - 30, py + 13))
            theme.tick(screen, (right, py + 12), p["ready"])
        y += ((len(players) + 1) // 2 if two else len(players)) * 28 + 8
        duration = LobbyMenu.duration(lobby)
        heading = "Settings" if host else "Settings (the host decides)"
        top = y
        y = self._heading(screen, heading, x, y)
        if host:                                             # the keys, on the heading line
            keys = "P / T / H / C / B" if LobbyMenu.map_name(lobby) == config.MAP_HOUSE else "P / T / H / C"
            theme.text(screen, f"keys {keys} or click", (PANEL.right - 24, top + 6), 15, theme.ASH, "topright")
        self.arrows = {}
        y = self._map_row(screen, lobby, x, y, host)
        count = LobbyMenu.hunter_count(lobby)
        rows = [("time", "Round time", LobbyMenu.time_label(duration)),
                ("hunters", "Hunters", LobbyMenu.count_label(count)),
                ("mode", "Chosen by", LobbyMenu.mode_label(LobbyMenu.hunter_mode(lobby)))]
        if LobbyMenu.map_name(lobby) == config.MAP_HOUSE:          # v12: The Maze has one level
            rows.append(("floors", "Building", LobbyMenu.floors_label(LobbyMenu.floors(lobby))))
        for row, label, value in rows:
            theme.text(screen, label, (x, y + 4), 20, theme.BONE_DIM)
            vx = PANEL.right - 110
            short = row == "hunters" and len(players) < LobbyMenu.needed_players(count)   # v16: no Survivor left
            theme.text(screen, value, (vx, y + 4), 21, theme.BLOOD_BRIGHT if short else theme.BONE, "midtop")
            if host:
                left, right = pygame.Rect(vx - 96, y, 28, 30), pygame.Rect(vx + 68, y, 28, 30)
                mouse = display.mouse_pos()
                for r, mark in ((left, "<"), (right, ">")):
                    hot = r.collidepoint(mouse)
                    pygame.draw.rect(screen, (50, 10, 14) if hot else (22, 14, 16), r, border_radius=4)
                    pygame.draw.rect(screen, theme.BLOOD_BRIGHT if hot else theme.BLOOD, r, 1, border_radius=4)
                    theme.text(screen, mark, r.center, 20, theme.BONE, "center", shadow=False)
                self.arrows[row] = (left, right)
            y += 31
        self._draw_buttons(screen, lobby, my_id, host, now)

    def _map_row(self, screen: pygame.Surface, lobby: dict[str, Any], x: int, y: int, host: bool) -> int:
        """v12: "Map" and a small picture of each map; the chosen one is framed in red. Everyone sees
        it change live (it is drawn from LOBBY). Returns the y under the row."""
        chosen = LobbyMenu.map_name(lobby)
        seed = LobbyMenu.map_seed(lobby)
        theme.text(screen, "Map", (x, y + 4), 20, theme.BONE_DIM)
        mouse = display.mouse_pos()
        self.previews = {}
        px = PANEL.right - 24 - 2 * PREVIEW[0] - 12
        for name in config.MAPS:
            rect = pygame.Rect(px, y, *PREVIEW)
            key = (name, seed if name == config.MAP_MAZE else 0)
            if key not in self._pictures:
                if len(self._pictures) > 6:
                    self._pictures.clear()
                self._pictures[key] = map_preview(name, key[1], (PREVIEW[0] - 6, PREVIEW[1] - 6))
            pygame.draw.rect(screen, (8, 6, 8), rect)
            screen.blit(self._pictures[key], (rect.x + 3, rect.y + 3))
            on = name == chosen
            hot = host and rect.collidepoint(mouse)
            if not on:
                shade = pygame.Surface(rect.size, pygame.SRCALPHA)
                shade.fill((0, 0, 0, 90 if hot else 140))
                screen.blit(shade, rect)
            pygame.draw.rect(screen, theme.BLOOD_BRIGHT if on else ((150, 120, 110) if hot else (70, 50, 50)),
                             rect, 3 if on else 1)
            band = pygame.Surface((rect.width - 6, 18), pygame.SRCALPHA)   # the name across the bottom
            band.fill((0, 0, 0, 170))
            screen.blit(band, (rect.x + 3, rect.bottom - 21))
            theme.text(screen, LobbyMenu.map_label(name), (rect.centerx, rect.bottom - 12), 15,
                       theme.BONE if on else theme.ASH, "center", shadow=False)
            self.previews[name] = rect
            px += PREVIEW[0] + 12
        return y + PREVIEW[1] + 10

    def _heading(self, screen: pygame.Surface, words: str, x: int, y: int) -> int:
        r = theme.text(screen, words, (x, y), 24, theme.BLOOD_BRIGHT)
        pygame.draw.line(screen, (90, 16, 18), (x, r.bottom + 2), (PANEL.right - 24, r.bottom + 2))
        return r.bottom + 10

    def _draw_buttons(self, screen: pygame.Surface, lobby: dict[str, Any], my_id: int | None, host: bool,
                      now: float) -> None:
        me = next((p for p in lobby.get("players", []) if p["id"] == my_id), None)
        ready = bool(me and me["ready"])
        counting = lobby.get("countdown") is not None
        bottom = PANEL.bottom - 18
        w = PANEL.width - 48
        self.buttons = {"leave": theme.Button("Leave room", "leave", pygame.Rect(PANEL.x + 24, bottom - 42, w, 42),
                                              size=22)}
        top = bottom - 42 - 14 - 52
        if host:
            half = (w - 14) // 2
            self.buttons["ready"] = theme.Button("Cancel ready (R)" if ready else "Ready (R)", "ready",
                                                 pygame.Rect(PANEL.x + 24, top, half, 52), size=24)
            self.buttons["start"] = theme.Button("Start (Enter)", "start",
                                                 pygame.Rect(PANEL.x + 24 + half + 14, top, half, 52),
                                                 enabled=bool(lobby.get("can_start")) and not counting, size=24)
        else:
            self.buttons["ready"] = theme.Button("Cancel ready (R)" if ready else "I'm ready (R)", "ready",
                                                 pygame.Rect(PANEL.x + 24, top, w, 52), size=24)
        mouse = display.mouse_pos()
        for key, b in self.buttons.items():
            pulse = key == "start" and b.enabled                    # Start glows when it can be pressed
            b.draw(screen, b.enabled and (b.rect.collidepoint(mouse) or pulse), now)
        hint = start_hint(lobby, host)
        theme.text(screen, hint, (PANEL.centerx, top - 26), 18,
                   theme.GOOD if "press Start" in hint else theme.BONE_DIM, "midtop")


def draw_axe(screen: pygame.Surface, center: tuple[int, int]) -> None:
    """v16: a small red axe next to a picked Hunter's name."""
    cx, cy = center
    pygame.draw.line(screen, (120, 84, 56), (cx - 6, cy + 8), (cx + 5, cy - 7), 3)        # handle
    pygame.draw.polygon(screen, theme.BLOOD_BRIGHT, [(cx + 1, cy - 9), (cx + 9, cy - 4),
                                                      (cx + 8, cy + 3), (cx + 3, cy - 2)])  # blade


def draw_countdown(screen: pygame.Surface, lobby: dict[str, Any], area: pygame.Rect) -> None:
    """3-2-1 in big dripping letters in the middle of ``area`` while the server counts down."""
    left = lobby["countdown"] - (time.monotonic() - lobby.get("_received", time.monotonic()))
    n = max(1, math.ceil(left))
    frac = n - left                                  # 0 -> 1 within each second: grows and fades
    img = theme.dripping_title(str(n), 200, seed=n)
    scale = 1.0 + 0.25 * frac
    img = pygame.transform.smoothscale(img, (int(img.get_width() * scale), int(img.get_height() * scale)))
    img.set_alpha(int(255 * (1 - 0.6 * frac)))
    screen.blit(img, img.get_rect(center=area.center))
    theme.text(screen, "the hunt begins", (area.centerx, area.centery + 150), 26, theme.BONE_DIM, "center")
