"""Room fog of war on the Haunted House (v14) and The Maze (v15), client only.

During a round you only see the inside of the room or hallway you stand in (both sides while you
stand in a doorway). Every other room's floor rectangle is covered with near-black, so its floor,
props, hiding spots, holes and blood stay hidden; walls, doors and doorways sit outside those
rectangles and stay visible. A cover fades in or out over FADE_SECONDS when you leave or enter.

This is only a look. *Who* you see is decided by the server (server/visibility.py, v14 "Rooms"):
players in other rooms are never sent to you, so there is nothing under the fog to uncover.
"""
from __future__ import annotations

import pygame

from common.house_map import HouseMap

FADE_SECONDS = 0.35
FOG_COLOR = (5, 6, 14)            # the night-blue darkness, fully dark
HUNTER_FOG_COLOR = (14, 0, 1)     # the Hunter's red world after its tint


def step_towards(level: float, target: float, dt: float) -> float:
    """Move a cover level (0 = clear, 1 = covered) towards ``target`` at 1 / FADE_SECONDS per second."""
    step = dt / FADE_SECONDS
    if level < target:
        return min(target, level + step)
    return max(target, level - step)


class RoomFog:
    """Per-room cover levels for one viewer, and drawing them."""

    def __init__(self) -> None:
        self.levels: dict[str, float] = {}     # room id -> 0 (clear) .. 1 (covered)
        self.regions: frozenset[str] = frozenset()
        self._last: float | None = None
        self._floor: int | None = None
        self._sheet: pygame.Surface | None = None
        self._rects: dict[tuple[int, str], list[pygame.Rect]] = {}   # (map, room) -> floor rectangles

    def reset(self) -> None:
        """New round, new map, or no fog this frame: forget everything (the next update snaps)."""
        self.levels.clear()
        self.regions = frozenset()
        self._last = self._floor = None

    def update(self, house: HouseMap, floor: int, pos: tuple[float, float], now: float) -> frozenset[str]:
        """The viewer stands at ``pos`` on ``floor``: fade every room there towards clear (one of our
        regions) or covered. Returns our regions. On a wall tile (a frame of interpolation) the last
        regions are kept, so nothing flashes."""
        regions = house.regions_at(floor, *pos)
        if regions:
            self.regions = regions
        snap = self._last is None or floor != self._floor
        dt = 0.0 if self._last is None else max(0.0, min(0.25, now - self._last))
        self._last, self._floor = now, floor
        for room in house.rooms.values():
            if room.floor != floor:
                continue
            target = 0.0 if room.id in self.regions else 1.0
            if snap or room.id not in self.levels:
                self.levels[room.id] = target
            else:
                self.levels[room.id] = step_towards(self.levels[room.id], target, dt)
        return self.regions

    def covers(self, house: HouseMap, floor: int) -> list[tuple[pygame.Rect, float]]:
        """(world rectangle of a room's floor tiles, level) for every room on ``floor`` with some fog.
        A house room is one rectangle; a maze room or The Paths (v15) is one rectangle per row run."""
        out = []
        for room in house.rooms.values():
            level = self.levels.get(room.id, 0.0)
            if room.floor == floor and level > 0.0:
                out += [(rect, level) for rect in self.room_rects(house, room)]
        return out

    def room_rects(self, house: HouseMap, room) -> list[pygame.Rect]:
        """World rectangles covering exactly the room's floor tiles (cached per map and room)."""
        key = (id(house), room.id)
        if key not in self._rects:
            t = house.tile_size
            if not room.tiles:                             # house rooms: a plain rectangle
                rects = [pygame.Rect(room.x * t, room.y * t, room.w * t, room.h * t)]
            else:                                          # irregular: merge each row's runs of tiles
                rects = []
                tiles = room.tiles
                for ty in sorted({y for _, y in tiles}):
                    xs = sorted(x for x, y in tiles if y == ty)
                    start = prev = xs[0]
                    for x in xs[1:] + [None]:
                        if x is not None and x == prev + 1:
                            prev = x
                            continue
                        rects.append(pygame.Rect(start * t, ty * t, (prev - start + 1) * t, t))
                        if x is not None:
                            start = prev = x
            self._rects[key] = rects
        return self._rects[key]

    def draw(self, screen: pygame.Surface, house: HouseMap, floor: int, cam: tuple[int, int],
             color: tuple[int, int, int] = FOG_COLOR) -> None:
        """Cover the rooms we can't see (call after the darkness, before the players)."""
        view = screen.get_rect()
        for world, level in self.covers(house, floor):
            rect = world.move(-cam[0], -cam[1]).clip(view)
            if not rect.w or not rect.h:
                continue
            if level >= 1.0:
                screen.fill(color, rect)
                continue
            sheet = self._sheet_for(screen, color)
            sheet.set_alpha(round(255 * level))
            screen.blit(sheet, rect.topleft, pygame.Rect(0, 0, rect.w, rect.h))

    def _sheet_for(self, screen: pygame.Surface, color: tuple[int, int, int]) -> pygame.Surface:
        """A screen-sized plain surface in ``color`` (blitted with a per-surface alpha for fades)."""
        if self._sheet is None or self._sheet.get_size() != screen.get_size():
            self._sheet = pygame.Surface(screen.get_size())
            self._sheet.fill(color)
        elif self._sheet.get_at((0, 0))[:3] != color:
            self._sheet.fill(color)
        return self._sheet
