"""The Rooms screen (v20/v21, client only): Create Room / Join Room on the same Wi-Fi, no addresses anywhere.

* ``rooms_menu``   - the two choices (and Back), with a notice such as "The host left the room".
* ``JoinCodeScreen`` - Join Room (v21): a box for the 3-digit code (digits only) and a Join button; while
                     ``client/discovery.RoomFinder`` looks for the host it shows "Looking for room 482...".
* ``wait_joined``  - after CREATE_ROOM / JOIN_ROOM: wait for ROOM_JOINED (or the reason it failed).

Nothing here touches a socket: the search runs on RoomFinder's threads and the room answer comes from
``NetworkClient.inbound``.
"""
from __future__ import annotations

import time
from typing import Any

import pygame

from client import display
from client import theme
from client.discovery import FOUND, NO_ANSWER, NOT_FOUND, OTHER_VERSION, FindResult, RoomFinder
from client.menus import Ui, message_screen, room_error_text
from client.network import DISCONNECTED
from common import config
from common.findroom import parse_code_text
from common.logger import get_logger

log = get_logger("CLIENT")
HOST_LEFT_TEXT = "The host left the room"
NO_ANSWER_TEXT = ("Couldn't reach any room. On BOTH laptops, allow EscapeTheHunter through Windows Firewall for "
                  "Private networks, and make sure the Wi-Fi is set to Private, not Public.")
JOIN_TIMEOUT = 6.0          # s to wait for ROOM_JOINED / ROOM_ERROR


def _quit(event: pygame.event.Event) -> bool:
    return event.type == pygame.QUIT


def busy_frame(ui: Ui, words: str) -> None:
    """One frame saying what we are doing ("Opening your room..."), shown before a short blocking step."""
    w, h = ui.screen.get_size()
    ui.background(time.monotonic(), dim=150)
    theme.text(ui.screen, words, (w // 2, h // 2), 30, theme.BONE, "center")
    ui.frame()


def find_error_text(result: FindResult, code: int) -> str:
    """What to tell the player when the search didn't find room ``code``."""
    if result.status == NOT_FOUND:
        return f"No room with code {code} on this Wi-Fi."
    if result.status == OTHER_VERSION:
        return f"Room {code} is on a different version of the game."
    if result.status == NO_ANSWER:
        return NO_ANSWER_TEXT
    return ""


# --- Rooms: Create / Join -------------------------------------------------------------------------
def rooms_menu(ui: Ui, notice: str = "") -> str:
    """Create Room / Join Room / Back. Returns "create", "join", "back" or "quit"."""
    buttons = theme.ButtonGroup([theme.Button("Create Room", "create"), theme.Button("Join Room", "join"),
                                 theme.Button("Back", "back", size=24)], ui.sound)
    w, h = ui.screen.get_size()
    buttons.stack(w // 2, 300, 300, 54)
    if notice:
        ui.sound("ui_error")
    while True:
        now = time.monotonic()
        for event in display.events():
            if _quit(event):
                return "quit"
            if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                ui.sound("ui_back")
                return "back"
            choice = buttons.handle(event)
            if choice:
                return choice
        ui.background(now, dim=110)
        theme.text(ui.screen, "Rooms", (w // 2, 120), 80, theme.BLOOD, "center", display=True)
        theme.text(ui.screen, "Create a room and share its code, or join a friend's room with its code.",
                   (w // 2, 200), 22, theme.BONE, "center")
        if notice:
            theme.text(ui.screen, notice, (w // 2, 252), 26, theme.BLOOD_BRIGHT, "center")
        buttons.draw(ui.screen, now)
        theme.text(ui.screen, "Esc: back to the title", (w // 2, h - 26), 16, theme.ASH, "center")
        ui.frame()


def firewall_note(ui: Ui, lines: list[str]) -> bool:
    """v21: the one-time "click Allow on the Windows popup" note. False if the window was closed."""
    return message_screen(ui, "Windows Firewall", lines)


# --- Join Room: the code ---------------------------------------------------------------------------
class CodeBox:
    """The 3-digit room code being typed: ASCII digits only, at most 3."""

    def __init__(self) -> None:
        self.text = ""

    def type(self, typed: str) -> bool:
        """Add the digits in ``typed`` (anything else is dropped). True if something was added."""
        before = self.text
        for ch in typed:
            if "0" <= ch <= "9" and len(self.text) < 3:
                self.text += ch
        return self.text != before

    def backspace(self) -> None:
        self.text = self.text[:-1]

    def value(self) -> int | None:
        """The code (100-999) once 3 digits are typed, else None."""
        return parse_code_text(self.text)


class JoinCodeScreen:
    """Type the code, press Join (or Enter). ``run`` returns the code, "back" or "quit";
    ``search`` shows the search for it. Set ``error`` to show why the last attempt failed."""

    def __init__(self, ui: Ui) -> None:
        self.ui = ui
        self.box = CodeBox()
        self.error = ""
        self.status = ""                 # "Looking for room 482 on this Wi-Fi..." while searching
        self.buttons = theme.ButtonGroup([theme.Button("Join", "join"), theme.Button("Back", "back", size=24)],
                                         ui.sound, horizontal=True)
        self.buttons.row(config.SCREEN_WIDTH // 2, 450, 200, 50)

    def run(self) -> int | str:
        pygame.key.start_text_input()
        try:
            while True:
                for event in display.events():
                    result = self._on_event(event)
                    if result is not None:
                        return result
                self._draw(time.monotonic())
                self.ui.frame()
        finally:
            pygame.key.stop_text_input()

    def _on_event(self, event: pygame.event.Event) -> int | str | None:
        if _quit(event):
            return "quit"
        if event.type == pygame.TEXTINPUT:
            if self.box.type(event.text):
                self.error = ""
            return None
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                self.ui.sound("ui_back")
                return "back"
            if event.key == pygame.K_BACKSPACE:
                self.box.backspace()
                self.error = ""
                return None
            if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                return self._join()
            if event.key not in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_TAB):
                return None                 # digits arrive as TEXTINPUT; other keys do nothing here
        choice = self.buttons.handle(event)
        if choice == "join":
            return self._join()
        if choice == "back":
            return "back"
        return None

    def _join(self) -> int | None:
        code = self.box.value()
        if code is None:
            self.ui.sound("ui_error")
            self.error = "Type the room's 3-digit code (100-999)."
            return None
        self.ui.sound("ui_click")
        self.error = ""
        log.info("JOIN code %d typed", code)
        return code

    def search(self, finder: RoomFinder) -> FindResult | None:
        """Draw "Looking for room 482..." until the finder is done; None if the window was closed (Esc cancels)."""
        finder.start()
        try:
            while not finder.done:
                for event in display.events():
                    if _quit(event):
                        finder.cancel()
                        return None
                    if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                        finder.cancel()              # the result comes at once (whatever was heard so far)
                now = time.monotonic()
                self.status = f"Looking for room {finder.code} on this Wi-Fi" + "." * (1 + int(now * 3) % 3)
                self._draw(now)
                self.ui.frame()
            return finder.result
        finally:
            self.status = ""

    def _draw(self, now: float) -> None:
        ui, w, h = self.ui, self.ui.screen.get_width(), self.ui.screen.get_height()
        ui.background(now, dim=120)
        theme.text(ui.screen, "Join a room", (w // 2, 110), 72, theme.BLOOD, "center", display=True)
        theme.text(ui.screen, "Type the room code your friend sees in their lobby", (w // 2, 182), 22,
                   theme.BONE, "center")
        self._draw_code(now)
        self.buttons.buttons[0].enabled = self.box.value() is not None and not self.status
        self.buttons.draw(ui.screen, now)
        y = 540
        if self.status:
            theme.text(ui.screen, self.status, (w // 2, y), 24, theme.BONE, "center")
        elif self.error:
            for i, part in enumerate(theme.wrap(self.error, 21, 980)):
                theme.text(ui.screen, part, (w // 2, y + i * 28), 21, theme.BLOOD_BRIGHT, "center")
        theme.text(ui.screen, "digits, Backspace, Enter to join     Esc: back", (w // 2, h - 26), 16, theme.ASH,
                   "center")

    def _draw_code(self, now: float) -> None:
        """Three slots, one per digit, with a blinking caret under the next one."""
        w = self.ui.screen.get_width()
        for i in range(3):
            slot = pygame.Rect(0, 0, 84, 106)
            slot.center = (w // 2 + (i - 1) * 100, 330)
            active = i == len(self.box.text) and not self.status
            if active:
                theme.glow(self.ui.screen, slot, theme.BLOOD_BRIGHT, 0.5)
            pygame.draw.rect(self.ui.screen, (18, 10, 12), slot, border_radius=6)
            pygame.draw.rect(self.ui.screen, theme.BLOOD_BRIGHT if active else theme.BLOOD, slot, 2, border_radius=6)
            if i < len(self.box.text):
                theme.text(self.ui.screen, self.box.text[i], slot.center, 78, theme.BONE, "center", display=True)
            elif active and int(now * 2) % 2 == 0:
                pygame.draw.line(self.ui.screen, theme.BONE, (slot.centerx - 16, slot.bottom - 22),
                                 (slot.centerx + 16, slot.bottom - 22), 3)


# --- waiting for the room's answer ----------------------------------------------------------------
def wait_joined(ui: Ui, net: Any, words: str, timeout: float = JOIN_TIMEOUT) -> str | None:
    """After CREATE_ROOM / JOIN_ROOM: take messages from ``net.inbound`` up to ROOM_JOINED (None = in the
    room; what follows, e.g. LOBBY, stays for the game screen) or return why it failed."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for event in display.events():
            if _quit(event):
                pygame.event.post(pygame.event.Event(pygame.QUIT))
        while not net.inbound.empty():
            msg = net.inbound.get_nowait()
            kind, data = msg["type"], msg["data"]
            if kind == "ROOM_JOINED":
                log.info("ROOMS: in room %s (%s)", data.get("code"), "created" if data.get("created") else "joined")
                return None
            if kind == "ROOM_ERROR":
                return room_error_text(data)
            if kind == "ROOM_CLOSED":
                return HOST_LEFT_TEXT
            if kind == DISCONNECTED:
                return "Lost the connection to that room."
        busy_frame(ui, words + "." * (1 + int(time.monotonic() * 3) % 3))
    return "The room did not answer. Try again."


__all__ = ["FOUND", "HOST_LEFT_TEXT", "NO_ANSWER_TEXT", "JoinCodeScreen", "CodeBox", "busy_frame", "find_error_text",
           "firewall_note", "rooms_menu", "wait_joined"]
