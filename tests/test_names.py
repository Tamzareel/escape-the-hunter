"""v8 names and catches: the shared name rule, numbering taken names, the name box, the caught
EVENT fields, and that the Hunter never receives a hidden Survivor's name.
(Over real sockets: tests/test_reliability.py.)"""
from __future__ import annotations

import json

from client.name_entry import NameBox, load_saved_name, save_name
from client.audio import Volumes
from common import config
from common.names import clean_name, unique_name
from tests.test_rules import RELEASED, START, living_spots, make_round, put


# --- the rule -----------------------------------------------------------------------------------
def test_clean_name_trims_and_checks_length_and_characters() -> None:
    assert clean_name("  Sam  ") == "Sam"
    assert clean_name("Mary Jane_2") == "Mary Jane_2"
    assert clean_name("x-ray") == "x-ray"                  # '-' is allowed
    assert clean_name("A" * 16) == "A" * 16
    for bad in ("", "   ", "A" * 17, "Sam!", "Zoë", "名前", "tab\there", "a.b", None, 42):
        assert clean_name(bad) is None, bad
    assert clean_name("random") is None and clean_name(" RANDOM ") is None   # means "random Hunter"


def test_unique_name_numbers_taken_names_ignoring_case_and_fits_16() -> None:
    assert unique_name("Sam", []) == "Sam"
    assert unique_name("Sam", ["sam"]) == "Sam2"
    assert unique_name("sam", ["Sam", "SAM2"]) == "sam3"
    assert unique_name("Bob", ["Sam"]) == "Bob"
    long = "SixteenCharsName"
    assert unique_name(long, [long]) == "SixteenCharsNam2"
    taken = [long] + [f"SixteenCharsNam{i}" for i in range(2, 10)]
    assert unique_name(long, taken) == "SixteenCharsNa10"   # still 16
    assert unique_name("Ann B", ["ann b"]) == "Ann B2"
    assert unique_name("SixteenCharsNa b", ["SixteenCharsNa b"]) == "SixteenCharsNa2"  # no trailing space


# --- the name box (client) --------------------------------------------------------------------------
def test_name_box_typing_filter_limit_backspace() -> None:
    box = NameBox("Sa")
    box.type("m!?é")                       # not allowed: ignored
    assert box.text == "Sam" and box.value() == "Sam"
    box.type(" " + "x" * 20)
    assert len(box.text) == config.NAME_MAX_LEN
    for _ in range(30):
        box.backspace()
    assert box.text == "" and box.value() is None
    box.type("   ")
    assert box.value() is None             # only spaces: not a name
    box.type("random")
    assert box.value() is None


def test_last_name_is_saved_next_to_the_sound_settings(tmp_path) -> None:
    path = tmp_path / "client_settings.json"
    assert load_saved_name(path) is None
    Volumes(music=0.3).save(path)
    save_name("Sam", path)
    assert load_saved_name(path) == "Sam"
    assert Volumes.load(path).music == 0.3          # the sound section is kept
    data = json.loads(path.read_text())
    data["player"]["name"] = "bad!"
    path.write_text(json.dumps(data))
    assert load_saved_name(path) is None            # an invalid saved name is not prefilled


# --- the server ----------------------------------------------------------------------------------------
def test_caught_event_names_victim_and_hunter_and_goes_to_everyone() -> None:
    game, hunter, (s1, s2, s3) = make_round(4)
    late = game.add_player("Late", now=START)        # joins mid-round: spectator
    game.drain_outbox()
    game._catch(s1, "touch", RELEASED)
    caught = [o for o in game.drain_outbox() if o.msg_type == "EVENT" and o.data["kind"] == "caught"]
    assert len(caught) == 1 and caught[0].to is None  # to=None: every client (spectators too)
    data = caught[0].data
    assert data["victim_name"] == data["name"] == s1.name and data["player_id"] == s1.id
    assert data["hunter_name"] == hunter.name and data["hunter_id"] == hunter.id
    assert data["by"] == "touch" and data["survivors_left"] == 2
    assert late.role == "SPECTATOR"


def test_hunter_never_receives_a_hidden_survivors_name() -> None:
    game, hunter, (s1, s2) = make_round()
    s1.name = "Hidey"
    spot = living_spots(game)[1]
    put(s1, game.house.approach_points(spot)[0])
    put(hunter, game.house.approach_points(spot)[-1])   # right next to the spot
    hunter.aim = 0.0
    assert game.handle_action(s1.id, {"kind": "hide", "target": spot.id}, START)[0]
    for t in (RELEASED, RELEASED + 0.05):
        game.step(0.05, t)
        assert "Hidey" not in json.dumps(game.snapshot_for(hunter.id, t))   # nowhere in his STATE
    spectator_view = json.dumps(game.snapshot_for(s1.id, RELEASED + 0.05))
    assert "Hidey" in spectator_view                       # (the Survivor's own STATE does have it)


def test_name_screen_event_loop_returns_and_saves_the_typed_name(tmp_path) -> None:
    import os
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    import pygame
    from client.name_entry import ask_name
    pygame.init()
    screen = pygame.display.set_mode((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
    path = tmp_path / "s.json"
    pygame.event.clear()
    for ev in (pygame.event.Event(pygame.KEYDOWN, key=pygame.K_BACKSPACE),       # prefill "Sam" -> "Sa"
               pygame.event.Event(pygame.TEXTINPUT, text="m!"),                  # '!' ignored
               pygame.event.Event(pygame.TEXTINPUT, text=" B"),
               pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN)):
        pygame.event.post(ev)
    assert ask_name(screen, "Sam", path) == "Sam B"
    assert load_saved_name(path) == "Sam B"
    pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE))
    assert ask_name(screen, "Sam", path) is None
