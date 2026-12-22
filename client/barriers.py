"""v11 Hunter room cooldown, client side (looks and sound only; the server does the blocking).

The Hunter receives ``EVENT room_cooldowns`` whenever the list of rooms shut to him changes.
``RoomBarriers`` turns its server-clock ``ends_at`` values into local end times, so the countdown
over each door does not depend on the two machines' clocks agreeing. ``bumped`` says when the
Hunter is pushing against one of those doors (for the thud and the small screen shake).
Survivors never get the event, so for them there is nothing to draw.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from common import config
from common.house_map import Door, HouseMap

BUMP_REACH = config.PLAYER_RADIUS + 10   # px from a shut door that counts as "against it"
BUMP_STILL = 2.0                         # moved less than this (px) since the last check = stuck
BUMP_GAP = 0.6                           # at most one thud this often (s)


@dataclass
class Barrier:
    """One room shut to the Hunter: its doors and when (local clock) it opens again."""

    room: str
    floor: int
    doors: tuple[str, ...]
    ends_at: float


class RoomBarriers:
    """The rooms shut to us (the Hunter), kept from the last EVENT room_cooldowns."""

    def __init__(self) -> None:
        self.barriers: list[Barrier] = []
        self._last_pos: tuple[float, float] | None = None
        self._last_thud = -1e9

    def update(self, event: dict[str, Any], now: float) -> None:
        """Replace the list from an EVENT room_cooldowns received at local time ``now``."""
        server_now = float(event.get("server_time", 0.0))
        self.barriers = []
        for r in event.get("rooms") or []:
            left = float(r.get("ends_at", server_now)) - server_now
            if left > 0:
                self.barriers.append(Barrier(str(r.get("room")), int(r.get("floor", 0)),
                                             tuple(r.get("doors") or ()), now + left))

    def clear(self) -> None:
        """Forget everything (round start / end, new building, leaving the room)."""
        self.barriers = []
        self._last_pos = None

    def active(self, now: float) -> list[Barrier]:
        """Barriers whose time is not over yet (the server sends the update when one opens)."""
        return [b for b in self.barriers if b.ends_at > now]

    def doors_on(self, house: HouseMap, floor: int, now: float) -> list[tuple[Door, float]]:
        """(door, seconds left) for every shut door on ``floor``; a door between two shut rooms once."""
        out: dict[str, tuple[Door, float]] = {}
        for b in self.active(now):
            for door_id in b.doors:
                door = house.doors.get(door_id)
                if door is None or door.floor != floor:
                    continue
                left = b.ends_at - now
                if door_id not in out or left > out[door_id][1]:
                    out[door_id] = (door, left)
        return list(out.values())

    def bumped(self, house: HouseMap, floor: int, pos: tuple[float, float], move: tuple[float, float],
               now: float) -> bool:
        """True (at most every BUMP_GAP s) when we push toward a shut door we are standing against."""
        last, self._last_pos = self._last_pos, pos
        if not (move[0] or move[1]) or last is None or math.dist(last, pos) > BUMP_STILL:
            return False
        if now - self._last_thud < BUMP_GAP:
            return False
        for door, _ in self.doors_on(house, floor, now):
            if house.door_distance(door, floor, *pos) > BUMP_REACH:
                continue
            to_door = (door.center[0] - pos[0], door.center[1] - pos[1])
            length = math.hypot(*to_door) or 1.0
            if (move[0] * to_door[0] + move[1] * to_door[1]) / length > 0.3:  # pushing toward it
                self._last_thud = now
                return True
        return False


def countdown_text(left: float) -> str:
    """10, 9, 8 ... 1 (whole seconds, rounded up, never 0 while still shut)."""
    return str(max(1, math.ceil(left - 1e-6)))
