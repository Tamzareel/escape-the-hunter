"""Menu screens before a round (client only): title, help, notices. The Rooms screen (create / join a
room on the same Wi-Fi) is client/rooms_screen.py.

Each screen is a small loop that reads pygame events and draws with client/theme.py; this module never
touches a socket.
"""
from __future__ import annotations

import math
import time
from typing import Any

import pygame

from client import display
from client import theme
from common import config
from common.version import __version__
from common.logger import get_logger

log = get_logger("CLIENT")

# Controls by role: shown in Help and in the Esc pause overlay (the HUD shows none).
CONTROLS: list[tuple[str, list[tuple[str, str]]]] = [
    ("Everyone", [("W A S D / arrows", "move"), ("Mouse", "aim your light"),
                  ("E", "hide / unhide, inspect, stairs, portal, lock a door"),
                  ("Esc", "pause menu (the game keeps running)"), ("M", "mute"), ("F3", "network stats"),
                  ("F11 / Alt+Enter", "fullscreen on / off (the window can also be resized)")]),
    ("Survivor", [("Shift (hold)", "sneak: silent but slow"), ("F", "place a trap"),
                  ("Q", "drink a potion (The Maze)"),
                  ("Space", "hold your breath (when the bar appears)"),
                  ("Space x5 (quickly)", "climb out of a hole"), ("L", "torch on / off")]),
    ("Hunter", [("Q", "Sense: hear every Survivor for 2 s"), ("R", "Lantern: wide light for 5 s"),
                ("L", "torch on / off (off: you see nobody)")]),
    ("Ghost (caught)", [("Tab", "Hunter's eyes / free camera"), ("Page Up / Down", "floor (free camera)")]),
    ("Room lobby", [("R", "ready / not ready"), ("Enter", "start the round (host)"),
                    ("P / T / B", "map / round time / building size (host)"),
                    ("H / C", "how many Hunters / chosen by: Random or Host picks (host)"),
                    ("click a name / 1-8", "pick a Hunter in Host picks (host)")]),
]

HELP_SECTIONS: list[tuple[str, str]] = [
    ("The goal", "One player is the Hunter, everyone else is a Survivor. The Survivors hide in a dark "
                 "house of one to three floors (or out in The Maze) until the clock runs out; the Hunter "
                 "tries to find them all."),
    ("Two maps", "The host picks the map in the room lobby (P, or click its picture): the Haunted House "
                 "or The Maze. Everyone sees the choice at once. The Building row is only for the house."),
    ("The Hunter", "Picked at random each round (or chosen by the host). He waits blind during the head "
                   "start, then hunts. He is faster than you and sees in a red cone. Q Sense lets him hear "
                   "every Survivor for 2 s (once a minute); R Lantern widens his light for 5 s. A small "
                   "radar in his top-right corner flashes where a Survivor bumped into something."),
    ("Several Hunters", "The host picks 1, 2 or 3 Hunters per round (H) and how they are chosen (C): Random "
                        "takes turns so the same players aren't always Hunters; Host picks lets the host "
                        "click names in the player list (an axe marks every pick). Everyone else is a "
                        "Survivor, and there is always at least one. Each Hunter has his own torch, his own 2 "
                        "inspections per room, his own Sense and Lantern, and a trap freezes only the Hunter "
                        "who steps on it. Hunters always see each other, never hidden Survivors or traps."),
    ("The Survivors", "You carry a torch, 2 traps and 1 door lock. Your footsteps leave no marks, but the "
                      "Hunter's Sense picks them up for 2 s. Bumping into furniture or props makes noise: "
                      "hold Shift to sneak and soften it."),
    ("Torches", "You only see the Hunter inside your own torch beam (4.5 tiles in the house, 7 on The Maze), "
                "and walls block it; with the torch off (L) you can't see him at all. The Hunter sees you the "
                "same way, in his own beam. While you hide you need no torch: you notice the Hunter whenever "
                "he is in your room, or within 2.5 tiles of your spot, even through a wall."),
    ("Bumps and the radar", "Walking into furniture (a table, a wardrobe...), the stairs, or the bones, glass, "
                            "chains, barrels and rubble lying about makes a sound (glass crunches, bones rattle, "
                            "chains clink, wood knocks; at most once a second). A Hunter on your floor within 30 "
                            "tiles hears it, and a red dot flashes on his radar at that spot for 3 s - only "
                            "where it happened, never where you go next. Sneaking cuts it to 6 tiles. "
                            "Survivors have no radar."),
    ("Hiding spots", "Wardrobes, beds, cupboards, chests... stand next to one and press E. While hidden you "
                     "cannot move and the Hunter cannot see you. When he comes close, a bar appears: press "
                     "Space while the marker is in the green or you gasp."),
    ("Rooms in the dark", "In the Haunted House you only see the room or hallway you are standing in, and "
                          "only as far as your small light reaches. Every other room stays pitch black: from "
                          "the hallway you see a room's walls and doorway, never what is inside, and from a "
                          "room you never see into the next one, not even through an open door. Step into a "
                          "doorway to see both sides. The same goes for the Hunter. You can still hear "
                          "what happens next door. On The Maze the rooms work the same way, and the paths "
                          "outside them count as one hallway."),
    ("Inspections", "The Hunter presses E at a spot to search it: at most 2 inspections per room per "
                    "visit. He has to leave the room and come back for more."),
    ("Room cooldown", f"A room the Hunter leaves is shut to him for {config.HUNTER_ROOM_COOLDOWN:g} s: he stops at "
                      "its doors as at a wall (he sees red chains and a countdown; Survivors don't). Every room "
                      "has its own timer, hallways and stairs never shut, and Survivors are never blocked."),
    ("Doors", "Doors creak when someone walks through (quieter when sneaking). A Survivor can lock one "
              "door per round for 5 s with E."),
    ("The building", "The host picks 1, 2 or 3 floors in the room lobby (B). The second floor has a "
                     "library, a nursery, an old chapel, a dusty bedroom, a bathroom and a storeroom."),
    ("Stairs", "The stairs stand in the middle of the hallways: two between each pair of floors (none in a "
               "one-floor house). Press E next to them. You only see your own floor; sounds from the floor "
               "above or below are faint."),
    ("Holes", "About half of the rooms have a hole of broken floorboards in the middle. Run over it and you "
              "fall in: a loud crash the Hunter can hear. Press Space 5 times quickly to climb out - if the "
              "Hunter gets there first, you are caught. Sneaking (Shift) gets you across safely, and the "
              "Hunter never falls."),
    ("Portals", "Two glowing portals in each hallway throw a Survivor into a free hiding spot somewhere "
                "else, on any floor (you arrive hidden). They hum loudly and need 20 s to recharge."),
    ("The Maze", "An abandoned place outdoors: winding paths of rock, dirt and rotten planks between "
                 "broken walls, fences and dead trees, with 10-12 crooked rooms hidden in it. It is pitch "
                 "dark: you see by your torch and the small round light around you, and a room stays black "
                 "until you step inside. Every round brings a new maze. Hiding "
                 "spots are crates, boxes, barrels, broken wardrobes, lockers, overturned tables and "
                 "rubble, in the rooms and in a few dead ends. All the other rules work as in the house; "
                 "there are no portals or stairs."),
    ("Warp", "On The Maze, a Survivor who walks out of a room's doorway comes out at the doorway of a "
             "different room, never next to the Hunter. The Hunter (and the bots) leave rooms normally."),
    ("Potions", "Glowing green bottles lie along the paths and in the rooms of The Maze. Walk over one to "
                "pick it up (at most 2 per round; the Hunter can't). Press Q to drink: it takes you at "
                "once to a random room, away from the Hunter. Picked potions don't come back."),
    ("Traps", "Press F to set a trap. If the Hunter steps on it he is frozen for 15 s. The Hunter never "
              "sees traps."),
    ("The timer", "The host picks 2, 3, 5, 7 or 10 minutes. The clock starts after the head start."),
    ("Caught", "A visible Survivor is caught when the Hunter touches them; a hidden one when the Hunter "
               "inspects their spot. Caught players become ghosts and watch the rest of the round."),
    ("Who wins", "The Hunters win if every Survivor is caught. The Survivors win if at least one is still "
                 "free when the timer reaches 0."),
]


class Ui:
    """What every screen shares: the window, sounds, the music and the frame clock."""

    def __init__(self, screen: pygame.Surface, audio: Any | None = None) -> None:
        self.screen = screen
        self.audio = audio
        self.clock = pygame.time.Clock()

    def sound(self, name: str) -> None:
        """Menu sound (v10): "ui_hover", "ui_click", "ui_back" or "ui_error" (levels in audio.UI_LEVELS)."""
        if self.audio is not None:
            self.audio.ui(name)

    def frame(self) -> float:
        """Show the frame, keep the (menu) music going, wait for the next one; returns seconds passed."""
        if self.audio is not None:
            self.audio.scene("menu")      # v10: the menu track (fades back from the game's in 2 s)
            self.audio.music(0.55)
        display.present()
        return self.clock.tick(config.FPS) / 1000.0

    def background(self, now: float, dim: int = 0, shadow: bool = False) -> None:
        """The haunted house backdrop, optionally with the Hunter's shadow and a dark veil."""
        w, h = self.screen.get_size()
        self.screen.blit(theme.backdrop(w, h), (0, 0))
        if shadow:                                    # the Hunter, waiting in the yard
            img = theme.hunter_silhouette(360)
            img.set_alpha(int(170 + 50 * math.sin(now * 0.7)))
            x = int(w * 0.08 + 10 * math.sin(now * 0.35))
            self.screen.blit(img, (x, h - img.get_height() + 8))
        if dim:
            veil = pygame.Surface((w, h), pygame.SRCALPHA)
            veil.fill((0, 0, 0, dim))
            self.screen.blit(veil, (0, 0))


def _quit(event: pygame.event.Event) -> bool:
    return event.type == pygame.QUIT


# --- title + help -------------------------------------------------------------------------------
def title_screen(ui: Ui) -> str:
    """'Escape The Hunter' with Play / Help / Quit. Returns "play", "help" or "quit".
    v20: no address anywhere: Play leads to the Rooms screen (rooms on the same Wi-Fi)."""
    buttons = theme.ButtonGroup([theme.Button("Play", "play"), theme.Button("Help", "help"),
                                 theme.Button("Quit", "quit", size=24)], ui.sound)
    w, h = ui.screen.get_size()
    buttons.stack(w // 2, 360)
    buttons.buttons[-1].rect.height = 44
    title = theme.dripping_title("Escape The Hunter", 112)
    while True:
        now = time.monotonic()
        for event in display.events():
            if _quit(event) or (event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE):
                return "quit"
            choice = buttons.handle(event)
            if choice:
                return choice
        ui.background(now, shadow=True)
        title.set_alpha(int(255 * (0.55 + 0.45 * theme.flicker(now))))
        ui.screen.blit(title, title.get_rect(midtop=(w // 2, 70)))
        theme.text(ui.screen, "hide.  breathe.  don't let him find you.", (w // 2, 262), 24, theme.BONE_DIM,
                   "center")
        buttons.draw(ui.screen, now)
        theme.text(ui.screen, "arrows + Enter, or the mouse", (w // 2, h - 26), 16, theme.ASH, "center")
        theme.text(ui.screen, version_label(), (w - 20, h - 26), 16, theme.ASH, "midright")
        ui.frame()


def version_label() -> str:
    """The small release tag in the title screen's bottom-right corner, e.g. "v1.0.0"."""
    return f"v{__version__}"


def _help_page(width: int) -> pygame.Surface:
    """All the help text rendered once onto a tall transparent page (ink on paper)."""
    lines: list[tuple[str, int, tuple[int, int, int], bool, int]] = []   # text, size, colour, display, indent
    for heading, body in HELP_SECTIONS:
        lines.append((heading, 30, theme.BLOOD, True, 0))
        lines.extend((line, 20, theme.INK, False, 0) for line in theme.wrap(body, 20, width - 20))
        lines.append(("", 10, theme.INK, False, 0))
    lines.append(("Controls", 30, theme.BLOOD, True, 0))
    for group, keys in CONTROLS:
        lines.append((group, 22, (90, 30, 26), False, 0))
        lines.extend((f"{k}\t{what}", 19, theme.INK, False, 16) for k, what in keys)
    height = sum(theme.font(size, disp).get_linesize() + 2 for _, size, _, disp, _ in lines) + 20
    page = pygame.Surface((width, height), pygame.SRCALPHA)
    y = 0
    for words, size, color, display, indent in lines:
        if "\t" in words:
            key, what = words.split("\t")
            theme.text(page, key, (indent, y), size, (110, 24, 22), shadow=False)
            theme.text(page, what, (indent + 190, y), size, color, shadow=False)
        elif words:
            theme.text(page, words, (indent, y), size, color, display=display, shadow=False)
        y += theme.font(size, display).get_linesize() + 2
    return page


def help_screen(ui: Ui) -> None:
    """The rules on a torn journal page; wheel / arrows / Page Up-Down scroll, Back or Esc returns."""
    w, h = ui.screen.get_size()
    paper_rect = pygame.Rect(0, 0, 860, h - 130)
    paper_rect.midtop = (w // 2, 24)
    paper = theme.torn_paper(*paper_rect.size)
    view = paper_rect.inflate(-110, -70)
    page = _help_page(view.width)
    back = theme.ButtonGroup([theme.Button("Back", "back")], ui.sound)
    back.stack(w // 2, paper_rect.bottom + 22, 220, 48)
    scroll, target = 0.0, 0.0
    limit = max(0, page.get_height() - view.height)
    while True:
        now = time.monotonic()
        for event in display.events():
            if _quit(event):
                pygame.event.post(pygame.event.Event(pygame.QUIT))
                return
            if event.type == pygame.KEYDOWN and event.key in (pygame.K_ESCAPE, pygame.K_BACKSPACE):
                ui.sound("ui_back")
                return
            if event.type == pygame.MOUSEWHEEL:
                target -= event.y * 60
            elif event.type == pygame.KEYDOWN and event.key in (pygame.K_DOWN, pygame.K_s, pygame.K_UP, pygame.K_w,
                                                                pygame.K_PAGEDOWN, pygame.K_PAGEUP):
                step = view.height - 60 if event.key in (pygame.K_PAGEDOWN, pygame.K_PAGEUP) else 50
                target += step if event.key in (pygame.K_DOWN, pygame.K_s, pygame.K_PAGEDOWN) else -step
            elif back.handle(event):
                return
        target = max(0.0, min(limit, target))
        scroll += (target - scroll) * 0.25
        ui.background(now, dim=120)
        ui.screen.blit(paper, paper_rect)
        ui.screen.blit(page, view.topleft, pygame.Rect(0, int(scroll), view.width, view.height))
        if limit:                                       # a thin scroll mark on the right edge
            bar_h = max(30, view.height * view.height // page.get_height())
            y = view.y + int((view.height - bar_h) * scroll / limit)
            pygame.draw.rect(ui.screen, (120, 40, 30), (view.right + 24, y, 5, bar_h), border_radius=2)
        back.draw(ui.screen, now)
        theme.text(ui.screen, "scroll: wheel / arrows", (paper_rect.right - 10, paper_rect.bottom + 34), 16,
                   theme.ASH, "topright")
        ui.frame()


def message_screen(ui: Ui, title: str, lines: list[str]) -> bool:
    """A themed notice (e.g. cannot reach the server). Any key or click continues; False if the window closed."""
    w, h = ui.screen.get_size()
    while True:
        now = time.monotonic()
        for event in display.events():
            if _quit(event):
                return False
            if event.type in (pygame.KEYDOWN, pygame.MOUSEBUTTONDOWN):
                ui.sound("ui_click")
                return True
        ui.background(now, dim=150)
        box = pygame.Rect(0, 0, 760, 180 + 30 * len(lines))
        box.center = (w // 2, h // 2)
        theme.panel(ui.screen, box)
        theme.text(ui.screen, title, (box.centerx, box.y + 22), 52, theme.BLOOD, "midtop", display=True)
        y = box.y + 100
        for line in lines:
            for part in theme.wrap(line, 20, box.width - 60):
                theme.text(ui.screen, part, (box.centerx, y), 20, theme.BONE, "midtop")
                y += 28
        theme.text(ui.screen, "press any key", (box.centerx, box.bottom - 34), 18, theme.BONE_DIM, "midtop")
        ui.frame()


ROOM_ERRORS = {
    "room not found": "That room has just closed.",
    "room full": "That room is full ({max} players).",
    "game already started": "That room is already playing. Wait for the round to end, or create a room.",
    "no free room codes": "That game can't open another room right now.",
    "bad code": "That room can't be joined.",
    "bad room name": "Room names need 1-24 letters, digits, spaces, _ - ' ! or ?",
    "already in a room": "You are already in a room.",
}


def room_error_text(data: dict[str, Any]) -> str:
    """A clear sentence for a ROOM_ERROR (PROTOCOL.md "Rooms"). v20: room codes are never shown."""
    reason = str(data.get("reason", "refused"))
    return ROOM_ERRORS.get(reason, f"The room refused: {reason}").format(max=config.MAX_PLAYERS)
