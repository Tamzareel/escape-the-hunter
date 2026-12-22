"""Lobby menu logic (client side): which map / Hunters / round time / building size the host picks next.

Pure logic, no drawing and no sockets: it turns a key press or click into the value to send in
LOBBY_SETTINGS (round time, building size, map, v16: Hunter count, how they are chosen and the
host's picks). The server validates it and broadcasts the result in LOBBY, which is always what
the menu displays.
v9: the menu offers the presets only (2/3/5/7/10 min); the server and the admin console
still accept any whole minute from 1 to 15, which is shown as it is.
v12: the Map row (Haunted House / The Maze); the Building row only matters for the house.
"""
from __future__ import annotations

from typing import Any

from common import config

PRESET_MINUTES = (2, 3, 5, 7, 10)


class LobbyMenu:
    """Host controls: cycle the Hunter settings, the round time presets, the building and the map."""

    # --- reading the server's LOBBY ------------------------------------------------------------
    @staticmethod
    def is_host(lobby: dict[str, Any] | None, my_id: int | None) -> bool:
        """True if the server says we are the host."""
        return bool(lobby) and my_id is not None and lobby.get("host_id") == my_id

    @staticmethod
    def duration(lobby: dict[str, Any] | None) -> int:
        """The round time (s) currently in force on the server."""
        s = (lobby or {}).get("settings") or {}
        return int(s.get("duration_s", config.ROUND_DURATION))

    @staticmethod
    def hunter_count(lobby: dict[str, Any] | None) -> int:
        """v16: Hunters per round (1-3) currently in force on the server."""
        value = ((lobby or {}).get("settings") or {}).get("hunter_count", config.DEFAULT_HUNTERS)
        return value if type(value) is int and config.MIN_HUNTERS <= value <= config.MAX_HUNTERS \
            else config.DEFAULT_HUNTERS

    @staticmethod
    def hunter_mode(lobby: dict[str, Any] | None) -> str:
        """v16: "random" or "host" (how the Hunters are chosen)."""
        value = ((lobby or {}).get("settings") or {}).get("hunter_mode", config.HUNTER_MODE_RANDOM)
        return value if value in config.HUNTER_MODES else config.HUNTER_MODE_RANDOM

    @staticmethod
    def picked(lobby: dict[str, Any] | None) -> list[str]:
        """v16: the names the host picked as Hunters (always [] in "random" mode)."""
        value = ((lobby or {}).get("settings") or {}).get("hunters", [])
        return [n for n in value if isinstance(n, str)] if isinstance(value, list) else []

    @classmethod
    def base(cls, lobby: dict[str, Any] | None) -> dict[str, Any]:
        """The LOBBY_SETTINGS fields every request carries (``duration_s`` is required)."""
        return {"duration_s": cls.duration(lobby)}

    @staticmethod
    def floors(lobby: dict[str, Any] | None) -> int:
        """v10: the building size (1-3 floors) currently in force on the server."""
        s = (lobby or {}).get("settings") or {}
        value = s.get("floors", config.DEFAULT_FLOORS)
        return value if isinstance(value, int) and config.MIN_FLOORS <= value <= config.MAX_FLOORS \
            else config.DEFAULT_FLOORS

    @staticmethod
    def map_name(lobby: dict[str, Any] | None) -> str:
        """v12: the map in force on the server ("house" or "maze")."""
        s = (lobby or {}).get("settings") or {}
        value = s.get("map", config.DEFAULT_MAP)
        return value if value in config.MAPS else config.DEFAULT_MAP

    @staticmethod
    def map_seed(lobby: dict[str, Any] | None) -> int:
        """v12: the seed of the next maze (the server picks a new one every round)."""
        value = ((lobby or {}).get("settings") or {}).get("map_seed", 0)
        return value if isinstance(value, int) and not isinstance(value, bool) else 0

    @staticmethod
    def map_label(map_name: str) -> str:
        """'Haunted House' / 'The Maze'."""
        return config.MAP_NAMES.get(map_name, map_name)

    @classmethod
    def cycle_map(cls, lobby: dict[str, Any] | None, step: int = 1) -> str:
        """Haunted House -> The Maze -> Haunted House ..."""
        maps = list(config.MAPS)
        return maps[(maps.index(cls.map_name(lobby)) + step) % len(maps)]

    @staticmethod
    def floors_label(floors: int) -> str:
        """'1 floor' / '3 floors'."""
        return f"{floors} floor{'s' if floors != 1 else ''}"

    @classmethod
    def cycle_floors(cls, lobby: dict[str, Any], step: int = 1) -> int:
        """1 -> 2 -> 3 -> 1 ... floors (v10 Building row)."""
        span = config.MAX_FLOORS - config.MIN_FLOORS + 1
        return config.MIN_FLOORS + (cls.floors(lobby) - config.MIN_FLOORS + step) % span

    @staticmethod
    def time_label(duration_s: int) -> str:
        """'5 min'."""
        return f"{duration_s // 60} min"

    @staticmethod
    def count_label(count: int) -> str:
        """'1 Hunter' / '3 Hunters'."""
        return f"{count} Hunter{'s' if count != 1 else ''}"

    @staticmethod
    def mode_label(mode: str) -> str:
        """'Random' / 'Host picks'."""
        return "Host picks" if mode == config.HUNTER_MODE_HOST else "Random"

    # --- host actions: each returns the new value to send ------------------------------------------
    @classmethod
    def cycle_hunter_count(cls, lobby: dict[str, Any], step: int = 1) -> int:
        """1 -> 2 -> 3 -> 1 Hunters (the server refuses a count that leaves no Survivor)."""
        span = config.MAX_HUNTERS - config.MIN_HUNTERS + 1
        return config.MIN_HUNTERS + (cls.hunter_count(lobby) - config.MIN_HUNTERS + step) % span

    @classmethod
    def cycle_mode(cls, lobby: dict[str, Any]) -> str:
        """Random <-> Host picks."""
        modes = list(config.HUNTER_MODES)
        return modes[(modes.index(cls.hunter_mode(lobby)) + 1) % len(modes)]

    @classmethod
    def toggle_pick(cls, lobby: dict[str, Any], name: str) -> list[str]:
        """Host picks: a picked name is un-picked; a new one is added, and when the picks are already
        full the oldest pick makes room for it (so with 1 Hunter a click simply moves the pick)."""
        picks = cls.picked(lobby)
        if any(n.lower() == name.lower() for n in picks):
            return [n for n in picks if n.lower() != name.lower()]
        picks.append(name)
        return picks[-cls.hunter_count(lobby):]

    @staticmethod
    def needed_players(count: int) -> int:
        """Players a round with ``count`` Hunters needs: at least one Survivor."""
        return max(config.MIN_PLAYERS, count + 1)

    @classmethod
    def cycle_time(cls, lobby: dict[str, Any], step: int = 1) -> int:
        """2 -> 3 -> 5 -> 7 -> 10 -> 2 ... minutes. A non-preset time (set by the admin) moves to the
        next preset in that direction."""
        minutes = cls.duration(lobby) // 60
        if minutes in PRESET_MINUTES:
            choice = PRESET_MINUTES[(PRESET_MINUTES.index(minutes) + step) % len(PRESET_MINUTES)]
        elif step > 0:
            choice = next((m for m in PRESET_MINUTES if m > minutes), PRESET_MINUTES[0])
        else:
            choice = next((m for m in reversed(PRESET_MINUTES) if m < minutes), PRESET_MINUTES[-1])
        return choice * 60
