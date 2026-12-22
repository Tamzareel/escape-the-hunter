"""Finding a room by its 3-digit code (v21, PROTOCOL.md "Finding a room by code"): message formats and codes.

UDP datagrams are short ASCII lines (no JSON, no framing):
    FIND_ROOM <code> <version>             joiner -> broadcast, UDP 5557
    ROOM_HERE <code> <tcp port> <version>   host -> joiner: "I have it, connect to this port"
    NO_ROOM <code> <version>                host -> joiner: "not here" (or another version)
The TCP scan uses normal frames instead: ROOM_QUERY {code, version} -> ROOM_ANSWER {code, found, version}.
Nothing here touches a socket: server/discovery.py answers, client/discovery.py asks.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Iterable

from common import config


def valid_code(code: object) -> bool:
    """A room code is an int from 100 to 999 (bool is not an int here)."""
    return isinstance(code, int) and not isinstance(code, bool) and config.ROOM_CODE_MIN <= code <= config.ROOM_CODE_MAX


def pick_room_code(taken: Iterable[int], rng: random.Random) -> int | None:
    """A random free code from 100 to 999 that isn't in ``taken`` (None if all 900 are in use)."""
    used = set(taken)
    free = [c for c in range(config.ROOM_CODE_MIN, config.ROOM_CODE_MAX + 1) if c not in used]
    return rng.choice(free) if free else None


def parse_code_text(text: str) -> int | None:
    """What the player typed in the code box: exactly 3 ASCII digits making a valid code, else None."""
    if len(text) != 3 or not all("0" <= ch <= "9" for ch in text):
        return None
    code = int(text)
    return code if valid_code(code) else None


def _words(data: bytes) -> list[str] | None:
    if len(data) > config.FIND_MAX_BYTES:
        return None
    try:
        return data.decode("ascii").split()
    except UnicodeDecodeError:
        return None


def _number(word: str, low: int, high: int) -> int | None:
    if not word.isdigit() or not word.isascii() or len(word) > 6:
        return None
    value = int(word)
    return value if low <= value <= high else None


# --- FIND_ROOM (joiner -> broadcast) -----------------------------------------------------------------
def find_query(code: int, version: int = config.PROTOCOL_VERSION) -> bytes:
    return f"FIND_ROOM {code} {version}".encode("ascii")


def parse_find_query(data: bytes) -> tuple[int, int] | None:
    """(code, version) from a FIND_ROOM datagram, or None if it isn't one."""
    words = _words(data)
    if not words or len(words) != 3 or words[0] != "FIND_ROOM":
        return None
    code, version = _number(words[1], config.ROOM_CODE_MIN, config.ROOM_CODE_MAX), _number(words[2], 1, 99999)
    return None if code is None or version is None else (code, version)


# --- ROOM_HERE / NO_ROOM (host -> joiner) ------------------------------------------------------------
@dataclass(frozen=True)
class FindReply:
    """A host's answer: ``found`` with the TCP ``port``, or not (``port`` None)."""

    code: int
    found: bool
    port: int | None
    version: int


def room_here(code: int, port: int, version: int = config.PROTOCOL_VERSION) -> bytes:
    return f"ROOM_HERE {code} {port} {version}".encode("ascii")


def no_room(code: int, version: int = config.PROTOCOL_VERSION) -> bytes:
    return f"NO_ROOM {code} {version}".encode("ascii")


def parse_find_reply(data: bytes) -> FindReply | None:
    """A ROOM_HERE or NO_ROOM datagram, or None if it is neither."""
    words = _words(data)
    if not words:
        return None
    if words[0] == "ROOM_HERE" and len(words) == 4:
        code, port = _number(words[1], config.ROOM_CODE_MIN, config.ROOM_CODE_MAX), _number(words[2], 1, 65535)
        version = _number(words[3], 1, 99999)
        if code is not None and port is not None and version is not None:
            return FindReply(code, True, port, version)
    elif words[0] == "NO_ROOM" and len(words) == 3:
        code, version = _number(words[1], config.ROOM_CODE_MIN, config.ROOM_CODE_MAX), _number(words[2], 1, 99999)
        if code is not None and version is not None:
            return FindReply(code, False, None, version)
    return None
