"""Esc pause overlay (client only): Resume, Controls, Sound & video, Leave room, Quit.

The game keeps running underneath (it is a multiplayer game): only your own movement stops
while the overlay is open. Sound and video settings are applied through a callback and saved
in client_settings.json by client/audio.py and client/lighting.py.
"""
from __future__ import annotations

from typing import Any, Callable

import pygame

from client import display
from client import theme
from client.menus import CONTROLS

# (label, setting key) rows of the "Sound & video" page; main.py applies and labels them.
SETTING_ROWS: tuple[tuple[str, str], ...] = (
    ("Master volume", "master"), ("Music volume", "music"), ("Effects volume", "sfx"),
    ("Music track", "track"), ("Brightness", "brightness"), ("Effects quality", "quality"))


class PauseMenu:
    """Three pages: "main", "controls", "settings". ``handle`` returns "resume", "leave", "quit" or None.

    ``change(key, step)`` changes a setting one notch (step -1 / +1); ``value(key)`` gives its label.
    """

    def __init__(self, change: Callable[[str, int], None], value: Callable[[str], str],
                 sound: Callable[[str], None] | None = None) -> None:
        self.change = change
        self.value = value
        self.sound = sound or (lambda name: None)
        self.page = "main"
        self.row = 0
        self.rows: list[pygame.Rect] = []
        self.main = theme.ButtonGroup([theme.Button("Resume", "resume"), theme.Button("Controls", "controls"),
                                       theme.Button("Sound & video", "settings"),
                                       theme.Button("Leave room", "leave"), theme.Button("Quit game", "quit")],
                                      self.sound)
        self.back = theme.ButtonGroup([theme.Button("Back", "back", size=24)], self.sound)
        self.in_room = True

    def open(self, in_room: bool = True) -> None:
        """Show the main page with Resume focused."""
        self.page, self.main.focus, self.in_room = "main", 0, in_room
        self.main.buttons[3].enabled = in_room

    def handle(self, event: pygame.event.Event) -> str | None:
        if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.sound("ui_back")
            if self.page == "main":
                return "resume"
            self.page = "main"
            return None
        if self.page == "main":
            choice = self.main.handle(event)
            if choice in ("controls", "settings"):
                self.page, self.row = choice, 0
                self.back.focus = 0
                return None
            return choice
        if self.page == "settings" and self._settings_event(event):
            return None
        if self.back.handle(event) == "back":
            self.page = "main"
        return None

    def _settings_event(self, event: pygame.event.Event) -> bool:
        """Up / Down pick a row, Left / Right (or a click on a half, or the wheel) change it."""
        n = len(SETTING_ROWS)
        if event.type == pygame.KEYDOWN:
            if event.key in (pygame.K_UP, pygame.K_w, pygame.K_DOWN, pygame.K_s):
                self.row = (self.row + (-1 if event.key in (pygame.K_UP, pygame.K_w) else 1)) % n
                self.sound("ui_hover")
                return True
            if event.key in (pygame.K_LEFT, pygame.K_a, pygame.K_RIGHT, pygame.K_d):
                self.change(SETTING_ROWS[self.row][1], -1 if event.key in (pygame.K_LEFT, pygame.K_a) else 1)
                return True
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                return False                       # Enter presses Back
        hit = next((i for i, r in enumerate(self.rows) if r.collidepoint(display.mouse_pos())), None)
        if event.type == pygame.MOUSEWHEEL and hit is not None and event.y:
            self.row = hit
            self.change(SETTING_ROWS[hit][1], 1 if event.y > 0 else -1)
            return True
        if event.type == pygame.MOUSEBUTTONDOWN and event.button in (1, 3) and hit is not None:
            self.row = hit
            r = self.rows[hit]
            self.change(SETTING_ROWS[hit][1], -1 if event.button == 3 or event.pos[0] < r.right - 130 else 1)
            return True
        if event.type == pygame.MOUSEMOTION and hit is not None and hit != self.row:
            self.row = hit
        return False

    # --- drawing ------------------------------------------------------------------------------------
    def draw(self, screen: pygame.Surface, now: float) -> None:
        w, h = screen.get_size()
        veil = pygame.Surface((w, h), pygame.SRCALPHA)
        veil.fill((0, 0, 0, 165))
        screen.blit(veil, (0, 0))
        if self.page == "main":
            box = pygame.Rect(0, 0, 420, 470)
            box.center = (w // 2, h // 2)
            theme.panel(screen, box)
            theme.text(screen, "Paused", (box.centerx, box.y + 18), 60, theme.BLOOD, "midtop", display=True)
            theme.text(screen, "the house does not wait for you", (box.centerx, box.y + 88), 17, theme.ASH, "midtop")
            self.main.stack(box.centerx, box.y + 124, 300, 50, 14)
            self.main.draw(screen, now)
        elif self.page == "controls":
            self._draw_controls(screen, now)
        else:
            self._draw_settings(screen, now)

    def _draw_controls(self, screen: pygame.Surface, now: float) -> None:
        w, h = screen.get_size()
        box = pygame.Rect(0, 0, 980, 600)
        box.center = (w // 2, h // 2)
        theme.panel(screen, box)
        theme.text(screen, "Controls", (box.centerx, box.y + 14), 52, theme.BLOOD, "midtop", display=True)
        columns = [CONTROLS[:2], CONTROLS[2:]]
        for col, groups in enumerate(columns):
            x, y = box.x + 40 + col * 480, box.y + 90
            for group, keys in groups:
                theme.text(screen, group, (x, y), 22, theme.BLOOD_BRIGHT)
                y += 30
                for key, what in keys:
                    theme.text(screen, key, (x + 8, y), 18, theme.BONE)
                    for k, part in enumerate(theme.wrap(what, 17, 250)):
                        theme.text(screen, part, (x + 168, y + k * 21), 17, theme.BONE_DIM)
                        y += 21 if k else 0
                    y += 25
                y += 10
        self.back.stack(box.centerx, box.bottom - 64, 200, 46)
        self.back.draw(screen, now)

    def _draw_settings(self, screen: pygame.Surface, now: float) -> None:
        w, h = screen.get_size()
        box = pygame.Rect(0, 0, 640, 520)
        box.center = (w // 2, h // 2)
        theme.panel(screen, box)
        theme.text(screen, "Sound & video", (box.centerx, box.y + 14), 52, theme.BLOOD, "midtop", display=True)
        self.rows = []
        y = box.y + 96
        for i, (label, key) in enumerate(SETTING_ROWS):
            r = pygame.Rect(box.x + 40, y, box.width - 80, 44)
            hot = i == self.row
            if hot:
                theme.glow(screen, r, theme.BLOOD_BRIGHT, 0.5, 8)
            pygame.draw.rect(screen, (40, 8, 12) if hot else (20, 14, 16), r, border_radius=4)
            theme.text(screen, label, (r.x + 16, r.centery), 20, theme.BONE if hot else theme.BONE_DIM, "midleft")
            theme.text(screen, f"<   {self.value(key)}   >", (r.right - 16, r.centery), 19,
                       theme.BONE if hot else theme.BONE_DIM, "midright")
            self.rows.append(r)
            y += 52
        theme.text(screen, "Up / Down choose   Left / Right change   (click or wheel)   M mute",
                   (box.centerx, y + 4), 16, theme.ASH, "midtop")
        self.back.stack(box.centerx, box.bottom - 62, 200, 46)
        self.back.draw(screen, now)


def volume_bar(value: float, muted: bool, cells: int = 10) -> str:
    """'|||||||---  70%' for a volume row ('MUTED' first when muted)."""
    filled = round(value * cells)
    return ("MUTED  " if muted else "") + "|" * filled + "-" * (cells - filled) + f"  {round(value * 100)}%"


def describe(key: str, audio: Any, video: Any, track_choice: Callable[[Any], str]) -> str:
    """The value label of a settings row."""
    if key == "brightness":
        return f"{video.brightness * 100:.0f}%"
    if key == "quality":
        return "High" if video.high else "Low"
    if key == "track":
        return track_choice(audio)
    return volume_bar(getattr(audio.volumes, key), audio.volumes.muted)
