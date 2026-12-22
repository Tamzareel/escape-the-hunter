"""v9 client menus and HUD (no network, dummy video driver): theme fonts, buttons,
room errors, lobby panel intents, pause overlay, HUD slots and the game screen's input routing."""
from __future__ import annotations

import os
import queue
from types import SimpleNamespace

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
import pygame  # noqa: E402

from client import theme  # noqa: E402
from client.hud import Hud, Slot, hunter_slots, survivor_slots  # noqa: E402
from client.lobby_view import LobbyView, start_hint  # noqa: E402
from client.menus import room_error_text  # noqa: E402
from client.pause_menu import SETTING_ROWS, PauseMenu  # noqa: E402
from common import config  # noqa: E402


@pytest.fixture(scope="module", autouse=True)
def display():
    pygame.init()
    screen = pygame.display.set_mode((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
    yield screen


def key(k: int) -> pygame.event.Event:
    return pygame.event.Event(pygame.KEYDOWN, key=k, mod=0, unicode="")


def click(pos: tuple[int, int], button: int = 1) -> pygame.event.Event:
    return pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=pos, button=button)


# --- theme -------------------------------------------------------------------------------------
def test_theme_fonts_load_from_assets() -> None:
    assert (theme.FONT_DIR / theme.DISPLAY_FONT).is_file() and (theme.FONT_DIR / theme.TEXT_FONT).is_file()
    assert theme.font(20) is theme.font(20)                       # cached
    assert theme.font(20, display=True) is not theme.font(20)


def test_missing_font_falls_back_to_the_default(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(theme, "FONT_DIR", tmp_path)              # no font files in here
    monkeypatch.setattr(theme, "_fonts", {})
    monkeypatch.setattr(theme, "_missing", set())
    f = theme.font(24, display=True)
    assert isinstance(f, pygame.font.Font) and f.render("Escape", True, theme.BONE).get_width() > 0
    assert theme.DISPLAY_FONT in theme._missing                    # warned once
    theme.font(30, display=True)
    assert theme._missing == {theme.DISPLAY_FONT}


def test_drawn_pieces_have_the_expected_size() -> None:
    assert theme.torn_paper(300, 200).get_size() == (300, 200)
    assert theme.backdrop(640, 360).get_size() == (640, 360)
    assert theme.hunter_silhouette(200).get_height() == 200
    title = theme.dripping_title("Escape", 60)
    assert title.get_height() > theme.font(60, True).get_height()  # room for the drips
    assert theme.wrap("one two three four five", 20, 80) == [*theme.wrap("one two three four five", 20, 80)]
    assert all(theme.font(20).size(line)[0] <= 80 or " " not in line for line in
               theme.wrap("one two three four five", 20, 80))


def test_button_group_keyboard_mouse_and_disabled_buttons() -> None:
    sounds: list[str] = []
    group = theme.ButtonGroup([theme.Button("Play", "play"), theme.Button("Off", "off", enabled=False),
                               theme.Button("Help", "help")], sounds.append)
    group.stack(400, 100)
    assert group.handle(key(pygame.K_DOWN)) is None and group.focus == 2   # skips the disabled one
    assert group.handle(key(pygame.K_RETURN)) == "help" and sounds[-1] == "ui_click"
    assert group.handle(key(pygame.K_UP)) is None and group.focus == 0
    assert group.handle(click(group.buttons[1].rect.center)) is None      # disabled: never pressed
    assert group.handle(click(group.buttons[0].rect.center)) == "play"
    assert "ui_hover" in sounds


# --- room errors (v20: the code is never shown) -----------------------------------------------------
@pytest.mark.parametrize("reason, words", [("room not found", "just closed"),
                                           ("room full", f"full ({config.MAX_PLAYERS} players)"),
                                           ("game already started", "already playing"),
                                           ("bad room name", "1-24 letters"),
                                           ("something new", "The room refused: something new")])
def test_room_errors_are_explained(reason: str, words: str) -> None:
    text = room_error_text({"request": "join", "code": 417, "reason": reason})
    assert words in text and "417" not in text


class FakeNet:
    """The parts of NetworkClient the game screen uses."""

    def __init__(self) -> None:
        self.inbound: queue.Queue = queue.Queue()
        self.sent: list[tuple] = []
        self.name, self.room_name = "Ann", "Ann's room"
        self.room_code = None
        self.player_id = None

    def leave_room(self) -> bool:
        self.sent.append(("leave",))
        return True


# --- room lobby ----------------------------------------------------------------------------------
def lobby(ready=(True, False), host=1, can_start=False, countdown=None) -> dict:
    players = [{"id": i + 1, "name": n, "ready": r} for i, (n, r) in enumerate(zip(("Ann", "Bob"), ready))]
    return {"room_code": 417, "round": 0, "players": players, "host_id": host, "can_start": can_start,
            "min_players": 2, "countdown": countdown,
            "settings": {"hunter_count": 1, "hunter_mode": "random", "hunters": [], "duration_s": 300}}


def test_start_hint_explains_why_start_is_locked() -> None:
    assert "2 are needed" in start_hint({**lobby(), "players": lobby()["players"][:1]}, True)
    assert "1 player to get ready" in start_hint(lobby(), True)
    assert start_hint(lobby(ready=(True, True), can_start=True), True) == "Everyone is ready: press Start"
    assert "waiting for Ann" in start_hint(lobby(ready=(True, True)), False)
    assert "starting" in start_hint(lobby(countdown=3.0), True)


def test_start_hint_shows_the_servers_hunter_blocker() -> None:
    picks = {**lobby(ready=(True, True)), "start_blocker": "Host: pick 2 Hunters (1 picked)"}
    assert start_hint(picks, True) == "Host: pick 2 Hunters (1 picked)"
    short = {**lobby(ready=(True, True)), "start_blocker": "2 Hunters need at least 3 players"}
    assert start_hint(short, False) == "2 Hunters need at least 3 players"
    waiting = {**lobby(), "start_blocker": "Waiting for everyone to be ready"}
    assert "1 player to get ready" in start_hint(waiting, True)          # the nicer count stays


def test_host_picks_hunters_by_clicking_names_and_everyone_sees_the_axe(display, monkeypatch) -> None:
    from client import lobby_view
    picked = {**lobby(), "settings": {"hunter_count": 1, "hunter_mode": "host", "hunters": ["Bob"],
                                      "duration_s": 300}}
    axes = []
    monkeypatch.setattr(lobby_view, "draw_axe", lambda screen, pos: axes.append(pos))
    view = LobbyView()
    view.draw(display, picked, 1, 0.0)
    assert set(view.arrows) >= {"hunters", "mode"} and set(view.names) == {"Ann", "Bob"}
    assert len(axes) == 1                                             # next to Bob only
    assert view.handle(click(view.names["Ann"].center), picked, 1) == \
        ("settings", {"duration_s": 300, "hunters": ["Ann"]})         # 1 Hunter: the pick moves to Ann
    assert view.handle(click(view.names["Bob"].center), picked, 1) == ("settings", {"duration_s": 300, "hunters": []})
    assert view.handle(key(pygame.K_1), picked, 1) == ("settings", {"duration_s": 300, "hunters": ["Ann"]})
    axes.clear()
    view.draw(display, picked, 2, 0.0)                                # a guest sees the pick too...
    assert len(axes) == 1
    assert view.handle(click(view.names["Ann"].center), picked, 2) == ("swallow",)   # ...but can't change it
    assert view.handle(key(pygame.K_1), picked, 2) is None
    random_mode = lobby()
    view.draw(display, random_mode, 1, 0.0)
    assert view.handle(click(view.names["Ann"].center), random_mode, 1) == ("swallow",)  # no picking in Random


def test_lobby_panel_intents_host_and_guest(display) -> None:
    view = LobbyView()
    view.draw(display, lobby(), 1, 0.0)                              # host: arrows + Ready + locked Start
    assert set(view.buttons) == {"ready", "start", "leave"} and not view.buttons["start"].enabled
    assert view.handle(key(pygame.K_r), lobby(), 1) == ("ready", False)   # Ann is ready -> un-ready
    assert view.handle(key(pygame.K_RETURN), lobby(), 1) == ("start",)   # greyed, but the server says why
    assert view.handle(key(pygame.K_t), lobby(), 1) == ("settings", {"duration_s": 420})
    assert view.handle(key(pygame.K_h), lobby(), 1) == ("settings", {"duration_s": 300, "hunter_count": 2})
    assert view.handle(key(pygame.K_c), lobby(), 1) == ("settings", {"duration_s": 300, "hunter_mode": "host"})
    left, right = view.arrows["time"]
    assert view.handle(click(left.center), lobby(), 1) == ("settings", {"duration_s": 180})
    assert view.handle(click(view.buttons["leave"].rect.center), lobby(), 1) == ("leave",)
    ok = lobby(ready=(True, True), can_start=True)
    view.draw(display, ok, 1, 0.0)
    assert view.handle(click(view.buttons["start"].rect.center), ok, 1) == ("start",)
    view.draw(display, lobby(), 2, 0.0)                              # guest: no Start, no arrows
    assert "start" not in view.buttons and view.arrows == {}
    assert view.handle(key(pygame.K_h), lobby(), 2) == ("settings", {"duration_s": 300, "hunter_count": 2})  # "not host"
    assert view.handle(key(pygame.K_r), lobby(), 2) == ("ready", True)
    assert view.handle(key(pygame.K_RETURN), lobby(), 2) is None      # Enter is not ours for a guest
    assert view.handle(click((900, 400)), lobby(), 2) is None         # clicks on the house pass through


# --- pause overlay -------------------------------------------------------------------------------
def test_pause_menu_pages_and_settings() -> None:
    changes: list[tuple[str, int]] = []
    menu = PauseMenu(lambda k, s: changes.append((k, s)), lambda k: "x")
    menu.open()
    assert menu.handle(key(pygame.K_ESCAPE)) == "resume"
    menu.open()
    menu.handle(key(pygame.K_DOWN))
    menu.handle(key(pygame.K_DOWN))
    assert menu.handle(key(pygame.K_RETURN)) is None and menu.page == "settings"
    menu.handle(key(pygame.K_DOWN))
    menu.handle(key(pygame.K_RIGHT))
    menu.handle(key(pygame.K_LEFT))
    assert changes == [(SETTING_ROWS[1][1], 1), (SETTING_ROWS[1][1], -1)]
    assert menu.handle(key(pygame.K_ESCAPE)) is None and menu.page == "main"   # Esc: back one page
    assert menu.main.focus == 2                                       # still on "Sound & video"
    menu.handle(key(pygame.K_DOWN))
    assert menu.handle(key(pygame.K_RETURN)) == "leave"
    menu.handle(key(pygame.K_DOWN))
    assert menu.handle(key(pygame.K_RETURN)) == "quit"


# --- HUD -----------------------------------------------------------------------------------------
def test_hud_slots_from_state(display) -> None:
    st = {"room": {"inspections_left": 0, "max": 2},
          "abilities": {"sense": {"ready_in": 30.0, "active_left": 0.0}, "lantern": {"ready_in": 0.0, "active_left": 2.0}}}
    search, sense, lantern, torch = hunter_slots(st)
    assert torch.icon == "flashlight" and torch.active and not hunter_slots(st, False)[3].active
    assert (search.count, search.usable) == (0, False)
    assert sense.ready == pytest.approx(0.5) and sense.wait == 30.0 and lantern.active
    me = {"portal_ready_in": 5.0, "traps_left": 2, "locks_left": 0}
    portal, trap, lock, light, sneak = survivor_slots(me, True, False)
    assert portal.ready == pytest.approx(0.75) and trap.count == 2 and not lock.usable
    assert light.active and not sneak.active
    hud = Hud(display)
    hud.timer(42.0, 1.0, "note")                                      # last minute: pulses, no crash
    rect = hud.identity("Ann", "SURVIVOR", {"left": 2, "total": 3}, None, 0.6, 0.1)
    hud.slots([Slot("portal", "E", ready=0.3, wait=12.0), Slot("trap", "F", count=1)], rect.bottom + 8, 0.0)
    assert hud.place(1, "Attic").width > 0
    for name in ("axe", "lantern", "ghost", "heart", "portal", "trap", "lock", "eye", "search", "stairs",
                 "flashlight", "sneak", "unknown"):
        assert hud.icon(name).get_size() == (30, 30)


# --- the game screen (GameClient) routes input -----------------------------------------------------
def test_game_screen_escape_pause_leave_and_room_left(display) -> None:
    from client.main import GameClient
    net = FakeNet()
    net.player_id, net.room_code, net.requested_name = 1, 417, "Ann"
    net.rtt_ms = None
    sent: list[tuple] = []
    net.send_ready = lambda r: sent.append(("ready", r))
    net.send_start = lambda: sent.append(("start",))
    net.send_lobby_settings = lambda **fields: sent.append(("settings", fields))
    net.send_input = lambda *a: None
    game = GameClient.__new__(GameClient)                             # no window / house needed
    game.net, game.state, game.lobby = net, None, lobby()
    game.pause = PauseMenu(lambda k, s: None, lambda k: "", lambda n: None)
    game.pause_open, game.outcome, game.leaving_since = False, None, None
    game.disconnect_reason, game.reconnecting, game.result = None, None, None
    game.lobby_view = LobbyView()
    game.audio = SimpleNamespace(toggle_mute=lambda: True, ui=lambda *a: None)
    game.events = []
    game._on_input(key(pygame.K_ESCAPE))
    assert game.pause_open                                            # Esc opens the overlay
    game._on_input(key(pygame.K_r))
    assert sent == []                                                 # keys go to the overlay while it is open
    game._on_input(key(pygame.K_ESCAPE))
    assert not game.pause_open
    game._on_input(key(pygame.K_r))
    assert sent == [("ready", False)]                                 # lobby panel: R toggles ready
    game._on_input(key(pygame.K_t))
    assert sent[-1] == ("settings", {"duration_s": 420})
    game._lobby_intent(("leave",))
    assert net.sent[-1] == ("leave",) and game.leaving_since is not None
    net.inbound.put({"type": "ROOM_LEFT", "data": {"code": 417, "reason": "left"}})
    net.inbound.put({"type": "STATE", "data": {}})                    # left for the room screen to drop
    game._process_network()
    assert game.outcome == "left_room" and net.inbound.qsize() == 1
    game.outcome = None
    net.inbound.get_nowait()
    net.inbound.put({"type": "ROOM_ERROR", "data": {"request": "join", "code": 417, "reason": "room not found"}})
    game._process_network()                                           # a rejoin after a reconnect failed
    assert game.outcome == "room_lost" and "just closed" in game.room_lost_reason
    game.outcome = None
    net.inbound.put({"type": "ROOM_CLOSED", "data": {"code": 417, "reason": "host left"}})   # v20
    game._process_network()
    assert game.outcome == "room_lost" and game.room_lost_reason == "The host left the room"
    game._on_input(pygame.event.Event(pygame.QUIT))
    assert game.outcome == "quit"
