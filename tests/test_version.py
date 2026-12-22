"""The game's release version (common/version.py), the .exe's version resource and the title screen tag."""
from __future__ import annotations

import ast
import re
from pathlib import Path

from client import menus
from common import config, version
from tools import make_version_info

ROOT = Path(__file__).resolve().parent.parent


def test_the_version_is_semver_and_matches_its_tuple() -> None:
    assert version.__version__ == "1.0.0"
    assert re.fullmatch(r"\d+\.\d+\.\d+", version.__version__)
    assert tuple(int(p) for p in version.__version__.split(".")) == version.VERSION_TUPLE


def test_the_game_version_is_separate_from_the_protocol_version() -> None:
    assert config.PROTOCOL_VERSION == 22                       # unchanged: it decides who can play together
    assert not hasattr(config, "__version__") and not hasattr(config, "VERSION_TUPLE")
    assert not hasattr(version, "PROTOCOL_VERSION")


def test_the_version_resource_names_the_game_and_the_team() -> None:
    text = make_version_info.version_info()
    assert "filevers=(1, 0, 0, 0)" in text and "prodvers=(1, 0, 0, 0)" in text
    for key, value in [("ProductName", "Escape the Hunter"), ("FileDescription", "Escape the Hunter"),
                       ("FileVersion", "1.0.0"), ("ProductVersion", "1.0.0"),
                       ("CompanyName", "Escape the Hunter team"),
                       ("LegalCopyright", "(c) 2026 Escape the Hunter team"),
                       ("OriginalFilename", "EscapeTheHunter.exe"), ("InternalName", "EscapeTheHunter")]:
        assert f"StringStruct({key!r}, {value!r})" in text
    ast.parse(text)                                            # PyInstaller evaluates it as Python


def test_make_version_info_writes_the_file(tmp_path) -> None:
    out = tmp_path / "build" / "version_info.txt"
    assert make_version_info.main([str(out)]) == 0
    assert out.read_text(encoding="utf-8") == make_version_info.version_info()
    assert make_version_info.main([]) == 2                     # usage error, nothing written


def test_build_bat_stamps_the_exe_with_the_version() -> None:
    build = (ROOT / "build.bat").read_text(encoding="ascii").split("[4/4]")[1]
    make = build.index(r'-m tools.make_version_info "build\version_info.txt"')
    assert make < build.index("-m PyInstaller")                # generated before PyInstaller reads it
    assert r'--version-file "%CD%\build\version_info.txt"' in build


def test_the_title_screen_shows_the_version() -> None:
    assert menus.version_label() == "v1.0.0"
