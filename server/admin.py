"""Server admin console: type commands into the server's terminal.

    /rooms                      list the open rooms (code, phase, players)
    /players [code]             list players per room (role, state, connection, RTT) and who is in the menu
    /kick [code] <name>         disconnect a player (BYE "kicked by admin", no reconnect)
    /start [code]               start that room's round now (ready or not)
    /end [code]                 end that room's round (no winner)
    /sethunter [code] <name[,name...]|random>   v16: the Hunters the host would pick (count = number of names),
                                or "random"; same as the host's lobby setting
    /sethunters [code] <1-3>    v16: how many Hunters each round has
    /settime [code] <minutes>   round time of the next round (1-15 min)
    /setfloors [code] <1-3>     building size (v10; lobby only), same as the host's Building row
    /setmap [code] house|maze   the map (v12; lobby only), same as the host's Map row
    /stats                      network/game statistics right now
    /help                       this list

v9: every game command works on one room. The code may be left out while only one room is open.
A daemon thread reads stdin; ``execute`` holds the logic so it can be unit-tested.
"""
from __future__ import annotations

import sys
import threading
import re
from typing import TYPE_CHECKING

from common.logger import get_logger

if TYPE_CHECKING:
    from server.server import GameServer

log = get_logger("ADMIN")

HELP = ["/rooms", "/players [code]", "/kick [code] <name>", "/start [code]", "/end [code]",
        "/sethunter [code] <name[,name...]|random>", "/sethunters [code] <1-3>", "/settime [code] <minutes>", "/setfloors [code] <1-3>",
        "/setmap [code] house|maze", "/stats", "/help"]
CODE_FIRST = re.compile(r"^(\d{3})\s+(.+)$")  # "417 Sam" -> room 417, argument "Sam"


def split_code(arg: str) -> tuple[str | None, str]:
    """``"417 Sam"`` -> ("417", "Sam"); ``"Sam"`` -> (None, "Sam")."""
    match = CODE_FIRST.match(arg)
    return (match.group(1), match.group(2).strip()) if match else (None, arg)


class AdminConsole:
    """Reads commands from stdin and runs them against the server."""

    def __init__(self, server: "GameServer") -> None:
        self.server = server

    def start(self) -> None:
        """Start the stdin reader thread (ends quietly if stdin is closed)."""
        threading.Thread(target=self._loop, name="admin-console", daemon=True).start()
        log.info("admin console ready: %s", "  ".join(HELP))

    def _loop(self) -> None:
        try:
            for line in sys.stdin:  # blocks until the operator presses Enter
                if line.strip():
                    self.execute(line)
        except (OSError, ValueError):
            pass  # no usable stdin (e.g. started from a script)

    def execute(self, line: str) -> list[str]:
        """Run one command; every output line is logged with a timestamp and returned."""
        parts = line.strip().split(maxsplit=1)
        if not parts:
            return []
        cmd, arg = parts[0].lower(), (parts[1].strip() if len(parts) > 1 else "")
        log.info("COMMAND %s", line.strip())
        if cmd == "/rooms":
            out = self.server.stats_report()[:1]
        elif cmd == "/players":
            out = self.server.players_report(arg or None) or ["no players"]
        elif cmd == "/kick":
            code, name = split_code(arg)
            out = [self.server.kick(name, code) if name else "usage: /kick [code] <name>"]
        elif cmd in ("/start", "/end"):
            out = [self._in_room(arg or None, lambda g: g.force_start() if cmd == "/start" else g.force_end())]
        elif cmd == "/sethunter":
            code, name = split_code(arg)
            out = [self._in_room(code, lambda g: g.set_next_hunter(name)) if name
                   else "usage: /sethunter [code] <name[,name...]|random>"]
        elif cmd == "/sethunters":
            code, count = split_code(arg)
            out = [self._in_room(code, lambda g: g.admin_set_hunters(count)) if count
                   else "usage: /sethunters [code] <1-3>"]
        elif cmd == "/settime":
            code, minutes = split_code(arg)
            out = [self._in_room(code, lambda g: g.set_round_minutes(minutes)) if minutes
                   else "usage: /settime [code] <minutes> (1-15)"]
        elif cmd == "/setfloors":
            code, floors = split_code(arg)
            out = [self._in_room(code, lambda g: g.admin_set_floors(floors)) if floors
                   else "usage: /setfloors [code] <1-3>"]
        elif cmd == "/setmap":
            code, name = split_code(arg)
            out = [self._in_room(code, lambda g: g.admin_set_map(name)) if name
                   else "usage: /setmap [code] house|maze"]
        elif cmd == "/stats":
            out = self.server.stats_report()
        elif cmd == "/help":
            out = HELP
        else:
            out = [f"unknown command {cmd!r}; try /help"]
        for text in out:
            log.info("  %s", text)
        return out

    def _in_room(self, code: str | None, command) -> str:
        """Run ``command(game)`` on the room with ``code`` (or the only open room)."""
        room, error = self.server.room_for(code)
        return f"room {room.code}: {command(room.game)}" if room else error
