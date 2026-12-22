"""Where the .exe keeps settings and logs, and that neither can stop the game from starting.

Packaged: ``%LOCALAPPDATA%\\EscapeTheHunter``, else the .exe's folder, else ``%TEMP%\\EscapeTheHunter``.
From source: the project folder (unchanged). The log rotates and falls back to the temp folder, then stderr.
"""
from __future__ import annotations

import io
import json
import logging
import sys
import tempfile
from pathlib import Path

import pytest

from client import main as client_main
from client.audio import SETTINGS_FILE, Volumes
from client.display import load_fullscreen, save_fullscreen
from client.name_entry import load_saved_name, save_name
from common import logger, resources
from common.resources import PROJECT_ROOT, SETTINGS_NAME, adopt_legacy_settings, user_data_dir


@pytest.fixture
def frozen(monkeypatch, tmp_path) -> dict[str, Path]:
    """Pretend to be EscapeTheHunter.exe with its own app-data, exe and temp folders under ``tmp_path``."""
    folders = {"local": tmp_path / "Local", "exe": tmp_path / "Games", "temp": tmp_path / "Temp"}
    folders["exe"].mkdir()
    folders["temp"].mkdir()
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(folders["exe"] / "EscapeTheHunter.exe"))
    monkeypatch.setenv("LOCALAPPDATA", str(folders["local"]))
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(folders["temp"]))
    return folders


def blocked(tmp_path: Path, name: str) -> Path:
    """A folder path that can never be created: its parent is a plain file."""
    wall = tmp_path / f"{name}_is_a_file"
    wall.write_text("not a folder", encoding="utf-8")
    return wall / "EscapeTheHunter"


@pytest.fixture
def clean_logging():
    """Close every log file a test opened and give the other tests their console log back."""
    yield
    for handler in list(logging.getLogger("eth").handlers):
        handler.close()
    logging.getLogger("eth").handlers.clear()
    logger.setup_logging()


def read(path: Path) -> str:
    for handler in logging.getLogger("eth").handlers:
        handler.flush()
    return path.read_text(encoding="utf-8")


# --- the user data folder ------------------------------------------------------------------------------
def test_from_source_settings_stay_in_the_project_and_nothing_is_logged_to_a_file() -> None:
    assert not resources.is_frozen()
    assert user_data_dir() == PROJECT_ROOT and SETTINGS_FILE == PROJECT_ROOT / SETTINGS_NAME
    assert client_main.default_log_file() is None            # console only, as before
    assert adopt_legacy_settings(SETTINGS_FILE) is None       # never copies anything from source


def test_the_exe_uses_local_app_data_and_creates_it(frozen) -> None:
    folder = user_data_dir()
    assert folder == frozen["local"] / "EscapeTheHunter" and folder.is_dir()
    assert client_main.default_log_file() == str(SETTINGS_FILE.parent / "logs" / "client.log")


def test_local_app_data_that_cannot_be_created_falls_back_to_the_exe_folder(frozen, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(blocked(tmp_path, "local").parent))
    assert user_data_dir() == frozen["exe"]


def test_a_read_only_exe_folder_falls_back_to_temp(frozen, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(blocked(tmp_path, "local").parent))
    real = tempfile.TemporaryFile

    def no_write_next_to_the_exe(*args, **kwargs):
        if Path(kwargs.get("dir", "")) == frozen["exe"]:
            raise PermissionError("Access is denied")     # e.g. C:\Program Files
        return real(*args, **kwargs)

    monkeypatch.setattr(tempfile, "TemporaryFile", no_write_next_to_the_exe)
    assert user_data_dir() == frozen["temp"] / "EscapeTheHunter"


def test_no_writable_folder_at_all_still_returns_a_path(frozen, monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(blocked(tmp_path, "local").parent))
    monkeypatch.setattr(sys, "executable", str(blocked(tmp_path, "exe") / "EscapeTheHunter.exe"))
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(blocked(tmp_path, "temp").parent))
    assert user_data_dir() == blocked(tmp_path, "local")     # the preferred one; saves then fail softly
    Volumes(master=0.3).save(user_data_dir() / SETTINGS_NAME)  # logs a warning, never raises
    assert Volumes.load(user_data_dir() / SETTINGS_NAME) == Volumes()


# --- settings in that folder (format unchanged) ----------------------------------------------------------
def test_settings_save_and_load_in_the_user_data_folder(frozen) -> None:
    path = user_data_dir() / SETTINGS_NAME
    Volumes(master=0.25, music=0.5, sfx=0.75, muted=True, track="cellar").save(path)
    save_name("Sam", path)
    save_fullscreen(True, path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data) == {"sound", "player", "window"}         # one file, the same sections as before
    assert Volumes.load(path) == Volumes(master=0.25, music=0.5, sfx=0.75, muted=True, track="cellar")
    assert load_saved_name(path) == "Sam" and load_fullscreen(path) is True


def test_old_settings_next_to_the_exe_are_copied_once(frozen) -> None:
    old = frozen["exe"] / SETTINGS_NAME
    old.write_text(json.dumps({"player": {"name": "Ann"}, "sound": {"master": 0.4}}), encoding="utf-8")
    new = user_data_dir() / SETTINGS_NAME
    assert "copied" in (adopt_legacy_settings(new) or "")
    assert load_saved_name(new) == "Ann" and Volumes.load(new).master == pytest.approx(0.4)
    save_name("Bea", new)
    assert adopt_legacy_settings(new) is None                  # already there: never overwritten
    assert load_saved_name(new) == "Bea" and old.is_file()     # the old file is left alone


# --- the log file ---------------------------------------------------------------------------------------
def test_the_log_goes_to_the_wanted_file(frozen, monkeypatch, clean_logging) -> None:
    monkeypatch.setattr(sys, "stdout", None)                   # the windowed .exe
    path = Path(client_main.default_log_file() or "")
    logger.setup_logging(str(path))
    logger.get_logger("CLIENT").info("hello")
    assert "hello" in read(path)


def test_a_log_folder_that_cannot_be_created_falls_back_to_temp(frozen, monkeypatch, tmp_path,
                                                               clean_logging) -> None:
    monkeypatch.setattr(sys, "stdout", None)
    wanted = blocked(tmp_path, "logs") / "client.log"
    logger.setup_logging(str(wanted))                          # used to raise and close the game
    logger.get_logger("CLIENT").info("still running")
    text = read(frozen["temp"] / "EscapeTheHunter" / "client.log")
    assert "still running" in text
    assert f"could not open the log file {wanted}" in text and "logging to" in text   # not silent


def test_a_log_file_that_cannot_be_opened_falls_back_to_temp(frozen, monkeypatch, tmp_path, clean_logging) -> None:
    monkeypatch.setattr(sys, "stdout", None)
    wanted = tmp_path / "client.log"
    wanted.mkdir()                                             # a folder where the file should be
    logger.setup_logging(str(wanted))
    logger.get_logger("CLIENT").info("still running")
    text = read(frozen["temp"] / "EscapeTheHunter" / "client.log")
    assert "still running" in text and "could not open the log file" in text


def test_no_log_file_anywhere_reports_to_stderr_and_never_raises(frozen, monkeypatch, tmp_path,
                                                                 clean_logging) -> None:
    err = io.StringIO()
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", err)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(blocked(tmp_path, "temp").parent))
    logger.setup_logging(str(blocked(tmp_path, "logs") / "client.log"))
    logger.get_logger("CLIENT").info("still running")
    assert "could not open the log file" in err.getvalue() and "still running" in err.getvalue()


def test_the_log_rotates_and_keeps_three_old_files(monkeypatch, tmp_path, clean_logging) -> None:
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(logger, "LOG_MAX_BYTES", 400)
    path = tmp_path / "client.log"
    logger.setup_logging(str(path))
    for i in range(200):
        logger.get_logger("CLIENT").info("line %03d %s", i, "x" * 40)
    read(path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["client.log", "client.log.1", "client.log.2",
                                                          "client.log.3"]
    assert all(p.stat().st_size <= 400 + 200 for p in tmp_path.iterdir())   # bounded (one line of slack)
    assert "line 199" in read(path)


def test_a_failed_rotation_keeps_logging(monkeypatch, tmp_path, clean_logging) -> None:
    """On Windows a second copy of the game holding client.log open makes the rename fail."""
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(logger, "LOG_MAX_BYTES", 200)

    def locked(self, source, dest):
        raise PermissionError("The process cannot access the file because it is being used")

    monkeypatch.setattr(logger.SafeRotatingFileHandler, "rotate", locked)
    path = tmp_path / "client.log"
    logger.setup_logging(str(path))
    for i in range(20):
        logger.get_logger("CLIENT").info("line %02d %s", i, "x" * 40)
    text = read(path)
    assert all(f"line {i:02d}" in text for i in range(20))     # no line lost
