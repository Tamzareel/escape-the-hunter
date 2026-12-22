"""v12: build the map a room plays on, from its lobby settings (same code on server and client)."""
from __future__ import annotations

from common import config
from common.house_map import HouseMap
from common.maze_map import MazeMap


def build_map(map_name: str, floors: int, seed: int) -> HouseMap:
    """The Haunted House with ``floors`` floors, or The Maze built from ``seed``."""
    if map_name == config.MAP_MAZE:
        return MazeMap(seed)
    return HouseMap(floors)
