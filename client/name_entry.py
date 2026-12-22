"""'Enter your name' screen, shown before connecting (client only, no networking).

The name follows common/names.py (the server checks the same rule again and numbers a taken name,
PROTOCOL.md "Handshake"). The last name you confirmed is saved in client_settings.json.
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pygame

from client import display
from client import theme
from client.audio import SETTINGS_FILE
from common import config
from common.logger import get_logger
from common.names import ALLOWED_CHARS, RULE_TEXT, clean_name

log = get_logger("CLIENT")


class NameBox:
    """The text being typed: only allowed characters, at most NAME_MAX_LEN of them."""

    def __init__(self, text: str = "") -> None:
        self.text = ""
        self.type(text)

    def type(self, text: str) -> None:
        """Add typed characters, dropping any the rule doesn't allow and anything past the limit."""
        for ch in text:
            if ch in ALLOWED_CHARS and len(self.text) < config.NAME_MAX_LEN:
                self.text += ch

    def backspace(self) -> None:
        self.text = self.text[:-1]

    def value(self) -> str | None:
        """The name to use (trimmed) if it is valid, else None."""
        return clean_name(self.text)


def load_saved_name(path: Path = SETTINGS_FILE) -> str | None:
    """The last confirmed name from client_settings.json, if it is still valid."""
    try:
        return clean_name(json.loads(Path(path).read_text(encoding="utf-8")).get("player", {}).get("name"))
    except (OSError, ValueError, AttributeError):
        return None


def save_name(name: str, path: Path = SETTINGS_FILE) -> None:
    """Remember the name for next time (keeps the other sections, e.g. sound)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).is_file() else {}
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["player"] = {"name": name}
    try:
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError as exc:
        log.warning("could not save the name to %s: %s", path, exc)


def ask_name(screen: pygame.Surface, prefill: str | None, path: Path = SETTINGS_FILE,
             ui: Any | None = None) -> str | None:
    """Show the name screen until Enter confirms a valid name (returned, and saved) or ESC / close (None).

    ``ui`` (client.menus.Ui) adds the menu backdrop, music and sounds; without it the screen is plain.
    """
    box = NameBox(prefill or "")
    error = ""
    clock = pygame.time.Clock()
    pygame.key.start_text_input()          # TEXTINPUT events follow the keyboard layout
    try:
        while True:
            for event in display.events():
                if event.type == pygame.QUIT:
                    pygame.event.post(pygame.event.Event(pygame.QUIT))  # the title screen closes too
                    return None
                if event.type == pygame.TEXTINPUT:
                    before = box.text
                    box.type(event.text)
                    error = "" if box.text != before or not event.text.strip() else f"Allowed: {RULE_TEXT}"
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        if ui is not None:
                            ui.sound("ui_back")
                        return None
                    if event.key == pygame.K_BACKSPACE:
                        box.backspace()
                        error = ""
                    elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                        name = box.value()
                        if name is not None:
                            if ui is not None:
                                ui.sound("ui_click")
                            save_name(name, path)
                            log.info("NAME chosen: %r", name)
                            return name
                        error = "'random' is reserved" if box.text.strip().lower() == config.RANDOM_HUNTER \
                            else f"The name needs {RULE_TEXT}"
                        if ui is not None:
                            ui.sound("ui_error")
            _draw(screen, box, error, ui)
            if ui is not None:
                ui.frame()
            else:
                display.present()
                clock.tick(30)
    finally:
        pygame.key.stop_text_input()


def _draw(screen: pygame.Surface, box: NameBox, error: str, ui: Any | None) -> None:
    """Backdrop, a panel with the heading, the text field, the rule and any error."""
    now = time.monotonic()
    w, h = screen.get_size()
    if ui is not None:
        ui.background(now, dim=120)
    else:
        screen.fill(theme.BG)
    panel = pygame.Rect(0, 0, 640, 330)
    panel.center = (w // 2, h // 2)
    theme.panel(screen, panel)
    theme.text(screen, "What is your name?", (panel.centerx, panel.y + 26), 52, theme.BLOOD, "midtop",
               display=True)
    field = pygame.Rect(0, 0, 400, 58)
    field.midtop = (panel.centerx, panel.y + 112)
    ok = box.value() is not None
    if ok:
        theme.glow(screen, field, theme.BLOOD_BRIGHT, 0.45)
    pygame.draw.rect(screen, (20, 12, 14), field, border_radius=5)
    pygame.draw.rect(screen, theme.BLOOD_BRIGHT if ok else theme.BLOOD, field, 2, border_radius=5)
    typed = theme.text(screen, box.text, (field.x + 16, field.centery), 30, theme.BONE, "midleft")
    if int(now * 2) % 2 == 0:                       # blinking caret
        x = typed.right + 3 if box.text else field.x + 18
        pygame.draw.line(screen, theme.BONE, (x, field.y + 13), (x, field.bottom - 13), 2)
    theme.text(screen, f"{len(box.text)}/{config.NAME_MAX_LEN}", (field.right - 10, field.bottom + 8), 16,
               theme.ASH, "topright")
    theme.text(screen, RULE_TEXT, (panel.centerx, field.bottom + 34), 18, theme.BONE_DIM, "midtop")
    if error:
        theme.text(screen, error, (panel.centerx, field.bottom + 66), 20, theme.BLOOD_BRIGHT, "midtop")
    elif not ok:
        theme.text(screen, "Type a name", (panel.centerx, field.bottom + 66), 20, theme.BONE, "midtop")
    theme.text(screen, "Enter: confirm     Backspace: delete     Esc: back", (panel.centerx, panel.bottom - 34), 17,
               theme.ASH, "midtop")
