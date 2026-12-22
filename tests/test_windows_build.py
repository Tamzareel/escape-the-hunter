"""Windows build (PyInstaller, one file): file paths, no address box, build.bat, the icon.

The real .exe check is ``EscapeTheHunter.exe --smoke-test`` after ``build.bat`` (hosts a room, joins it).
"""
from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import pytest

from client import audio, sprites, theme
from common import logger, netinfo
from common.resources import PROJECT_ROOT, is_frozen, resource_path, user_data_dir

ROOT = Path(__file__).resolve().parent.parent


# --- resource_path / user_data_dir -------------------------------------------------------------------
def test_from_source_files_come_from_the_project() -> None:
    assert not is_frozen()
    assert PROJECT_ROOT == ROOT
    assert resource_path("client", "assets") == ROOT / "client" / "assets"
    assert user_data_dir() == ROOT


def test_frozen_files_come_from_meipass_and_settings_go_to_local_app_data(monkeypatch, tmp_path) -> None:
    bundle, exe_dir = tmp_path / "_internal", tmp_path / "EscapeTheHunter"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(bundle), raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "EscapeTheHunter.exe"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "Local"))
    assert is_frozen()
    assert resource_path("client", "assets", "fonts") == bundle / "client" / "assets" / "fonts"
    assert user_data_dir() == tmp_path / "Local" / "EscapeTheHunter"      # tests/test_user_data.py: fallbacks


def test_every_asset_folder_uses_resource_path() -> None:
    assert theme.FONT_DIR == resource_path("client", "assets", "fonts")
    assert audio.SOUND_DIR == resource_path("client", "assets", "sounds")
    assert sprites.ASSET_DIR == resource_path("client", "assets")
    assert audio.SETTINGS_FILE == user_data_dir() / "client_settings.json"
    assert (theme.FONT_DIR / theme.DISPLAY_FONT).is_file() and (theme.FONT_DIR / theme.TEXT_FONT).is_file()
    assert (audio.SOUND_DIR / "heartbeat.wav").is_file() and list((audio.SOUND_DIR / "music").glob("*.wav"))
    for module in ("client/theme.py", "client/audio.py", "client/sprites.py"):   # no more __file__ paths
        assert 'Path(__file__).resolve().parent / "assets"' not in (ROOT / module).read_text(encoding="utf-8")


def test_logging_works_without_a_console(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(sys, "stdout", None)                 # a --noconsole .exe
    log_file = tmp_path / "client.log"
    logger.setup_logging(str(log_file))
    try:
        logger.get_logger("CLIENT").info("hello from the exe")
        for h in logging.getLogger("eth").handlers:
            h.flush()
        assert "hello from the exe" in log_file.read_text(encoding="utf-8")
    finally:
        for h in logging.getLogger("eth").handlers:
            h.close()
        logging.getLogger("eth").handlers.clear()


# --- no addresses anywhere (v20) -----------------------------------------------------------------
def test_no_address_box_and_no_hardcoded_loopback() -> None:
    ip = netinfo.main_lan_ip()                          # the creator joins their own room here
    assert not ip.startswith("127.") and ip != "localhost"
    assert not (ROOT / "client" / "server_address.py").exists()
    main_py = (ROOT / "client" / "main.py").read_text(encoding="utf-8")
    assert "--host" not in main_py and "AddressBox" not in main_py
    for folder in ("client", "common", "server", "tools", "packaging"):   # design rule: no hardcoded loopback address
        for f in (ROOT / folder).rglob("*.py"):
            text = f.read_text(encoding="utf-8")
            if f.name != "netinfo.py":                # the LAN-only rule names 127.0.0.1 as allowed
                assert "127.0.0.1" not in text and "localhost" not in text, f


# --- build.bat ------------------------------------------------------------------------------------
def test_build_script() -> None:
    raw = (ROOT / "build.bat").read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")      # CRLF, or cmd.exe misreads labels
    bat = raw.decode("ascii")
    assert "--onefile --noconsole --name EscapeTheHunter" in bat           # v20: ONE file, dist\EscapeTheHunter.exe
    assert "EscapeServer" not in bat.split("[4/4]")[1] and "--onedir" not in bat and "Compress-Archive" not in bat
    assert r'--add-data "%CD%\client\assets;client\assets"' in bat
    assert r"Done: dist\EscapeTheHunter.exe" in bat
    assert (ROOT / "packaging" / "run_client.py").is_file() and not (ROOT / "packaging" / "run_server.py").exists()
    assert (ROOT / "server" / "server.py").is_file()                     # the dev server stays
    assert "pyinstaller" in (ROOT / "requirements-build.txt").read_text(encoding="utf-8").lower()
    assert "pyinstaller" not in (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()


def test_build_uses_only_the_project_venv() -> None:
    """build.bat must never fall back to the system Python (its pip install would change system packages)."""
    bat = (ROOT / "build.bat").read_text(encoding="ascii")
    setup = bat.split("[1/4]")[0]                             # everything before the first pip install
    assert 'set "PY=python"' not in bat                       # the old PATH fallback
    assert r'set "VENV=%CD%\.venv"' in setup and r'set "PY=%VENV%\Scripts\python.exe"' in setup
    assert 'if not exist "%VENV%\\" (' in setup and 'if not exist "%PY%" (' in setup
    assert "sys.prefix != sys.base_prefix" in setup and 'os.path.realpath(sys.prefix)' in setup  # this .venv
    assert '"%VENV%" || (' in setup                           # a failed check stops the build
    assert 'set "PIP_REQUIRE_VIRTUALENV=true"' in setup       # pip's own guard
    assert setup.count("exit /b 1") >= 3


@pytest.mark.parametrize("name", ["build/", "dist/", "logs/"])
def test_build_output_is_not_committed(name: str) -> None:
    assert name in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()


# --- the game's icon ----------------------------------------------------------------------------------
def test_window_icon_is_set_from_the_bundled_png(monkeypatch, tmp_path) -> None:
    import pygame

    from client import main as client_main
    assert client_main.WINDOW_ICON == resource_path("assets", "icon_256.png")
    shown = []
    monkeypatch.setattr(pygame.display, "set_icon", lambda surface: shown.append(surface.get_size()))
    png = tmp_path / "icon_256.png"
    pygame.image.save(pygame.Surface((256, 256)), str(png))
    assert client_main.set_window_icon(png) and shown == [(256, 256)]


def test_a_missing_or_broken_icon_never_stops_the_game(monkeypatch, tmp_path) -> None:
    import pygame

    from client import main as client_main
    monkeypatch.setattr(pygame.display, "set_icon", lambda surface: None)
    assert client_main.set_window_icon(tmp_path / "nope.png") is False
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"not a png")
    assert client_main.set_window_icon(broken) is False


def test_the_exe_gets_the_icon_and_bundles_the_png() -> None:
    bat = (ROOT / "build.bat").read_text(encoding="ascii")
    build = bat.split("[4/4]")[1]
    assert r'--icon "%CD%\assets\icon.ico"' in build
    assert r'--add-data "%CD%\assets\icon_256.png;assets"' in build


def test_log_file_in_a_missing_folder_is_created(tmp_path) -> None:
    """``--log-file logs/x.log`` run from a folder without logs\\ used to crash the windowed .exe."""
    import logging

    from common.logger import get_logger, setup_logging

    path = tmp_path / "new_logs" / "smoke.log"
    setup_logging(str(path))
    try:
        get_logger("TEST").info("hello")
        assert path.exists() and "hello" in path.read_text(encoding="utf-8")
    finally:
        for handler in list(logging.getLogger("eth").handlers):
            handler.close()
        setup_logging()
