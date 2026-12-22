"""The game's release version (SemVer), shown on the title screen and in the .exe's file properties.

Separate from ``config.PROTOCOL_VERSION``, which decides which copies of the game can play together:
a release may keep the same protocol, and the game version is never sent over the network.
"""
from __future__ import annotations

__version__ = "1.0.0"
VERSION_TUPLE: tuple[int, int, int] = (1, 0, 0)
APP_NAME = "Escape the Hunter"
COMPANY_NAME = "Escape the Hunter team"
COPYRIGHT_YEAR = 2026
