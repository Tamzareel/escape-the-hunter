"""Where the game's files are, both from source and inside a PyInstaller build.

Read-only files (images, sounds, fonts) are found with ``resource_path``: from the project folder when
running from source, from PyInstaller's unpacked folder (``sys._MEIPASS``) when frozen. Files the player
changes (``client_settings.json``, ``logs\\client.log``) go to ``user_data_dir``: the project folder from
source; in the .exe the first writable folder of ``%LOCALAPPDATA%\\EscapeTheHunter``, the folder with the
.exe, ``%TEMP%\\EscapeTheHunter`` (so a game started from a read-only folder still runs).
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
APP_DIR_NAME = "EscapeTheHunter"            # %LOCALAPPDATA%\EscapeTheHunter
SETTINGS_NAME = "client_settings.json"


def is_frozen() -> bool:
    """True inside a PyInstaller build (EscapeTheHunter.exe)."""
    return bool(getattr(sys, "frozen", False))


def resource_path(*parts: str) -> Path:
    """A bundled read-only file or folder, e.g. ``resource_path("client", "assets", "fonts")``."""
    base = Path(getattr(sys, "_MEIPASS", PROJECT_ROOT))
    return base.joinpath(*parts)


def exe_dir() -> Path:
    """The folder that holds the running .exe (where older builds kept settings and logs)."""
    return Path(sys.executable).resolve().parent


def data_dir_candidates() -> list[Path]:
    """Where the .exe may keep its data, best first: per-user app data, next to the .exe, the temp folder."""
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return [Path(local) / APP_DIR_NAME, exe_dir(), Path(tempfile.gettempdir()) / APP_DIR_NAME]


def is_writable_dir(folder: Path) -> bool:
    """Create ``folder`` if needed and check that a file can be written in it. Never raises."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):   # a real write test (folder ACLs, read-only media)
            pass
        return True
    except OSError:
        return False


def user_data_dir() -> Path:
    """The writable folder for settings and logs (see the module docstring). Never raises: if no folder is
    writable it returns the preferred one, and every later write there fails softly with a log line."""
    if not is_frozen():
        return PROJECT_ROOT
    candidates = data_dir_candidates()
    for folder in candidates:
        if is_writable_dir(folder):
            return folder
    return candidates[0]


def adopt_legacy_settings(settings: Path) -> str | None:
    """Older builds kept ``client_settings.json`` next to the .exe: copy it once to
    ``settings`` so the player keeps their name, volumes and video choices. Returns a line for the log
    (what was copied, or why it couldn't be), or None when there was nothing to do."""
    if not is_frozen() or settings.exists():
        return None
    old = exe_dir() / SETTINGS_NAME
    if not old.is_file() or old.resolve() == settings.resolve():
        return None
    try:
        shutil.copy2(old, settings)
    except OSError as exc:
        return f"could not copy the old settings {old} to {settings}: {exc}"
    return f"copied the old settings {old} to {settings}"
