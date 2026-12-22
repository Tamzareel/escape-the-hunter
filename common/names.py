"""Player name rules, shared by the client (name screen) and the server (HELLO). PROTOCOL.md "Handshake".

A name is trimmed, then must be 1-16 characters of ASCII letters, digits, space, ``_`` or ``-``.
``random`` is refused: in the lobby settings it means "random Hunter". Names are unique on the
server, ignoring case; a taken name gets the lowest free number appended (Sam -> Sam2, Sam3...).
"""
from __future__ import annotations

import re
from typing import Iterable

from common import config

NAME_RE = re.compile(r"^[A-Za-z0-9_\- ]+$")
ALLOWED_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_- ")
RULE_TEXT = "1-16 letters, digits, spaces, _ or -"


def clean_name(raw: object) -> str | None:
    """The trimmed name if it follows the rules, else None."""
    if not isinstance(raw, str):
        return None
    name = raw.strip()
    if not 1 <= len(name) <= config.NAME_MAX_LEN or not NAME_RE.match(name):
        return None
    if name.lower() == config.RANDOM_HUNTER:
        return None
    return name


def unique_name(name: str, taken: Iterable[str]) -> str:
    """``name`` if nobody has it (ignoring case), else ``name`` + the lowest free number from 2.

    The base is shortened so the result still fits in NAME_MAX_LEN characters.
    """
    used = {t.lower() for t in taken}
    if name.lower() not in used:
        return name
    n = 2
    while True:
        suffix = str(n)
        candidate = name[: config.NAME_MAX_LEN - len(suffix)].rstrip() + suffix
        if candidate.lower() not in used:
            return candidate
        n += 1


# --- room names (v20, PROTOCOL.md "Room names") ----------------------------------------------------
ROOM_NAME_RE = re.compile(r"^[A-Za-z0-9_\- '!?]+$")
ROOM_NAME_CHARS = frozenset(ALLOWED_CHARS | set("'!?"))
ROOM_RULE_TEXT = "1-24 letters, digits, spaces, _ - ' ! or ?"


def clean_room_name(raw: object) -> str | None:
    """The trimmed room name if it follows the rule, else None."""
    if not isinstance(raw, str):
        return None
    name = raw.strip()
    if not 1 <= len(name) <= config.ROOM_NAME_MAX_LEN or not ROOM_NAME_RE.match(name):
        return None
    return name

