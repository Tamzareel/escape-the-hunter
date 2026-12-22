"""Decorative props on the client: the shared layout from common/props.py plus client-only light.

The props themselves (where they are, which kinds) live in common/props.py since v7, because the
server needs them for bump noises. This module adds what only the client cares about: lamps and
candles light a small flickering pool in the dark.
"""
from __future__ import annotations

from common.props import (  # noqa: F401  (re-exported for the renderer, main and tests)
    AGAINST_WALL, CORNER_KINDS, FLAT_KINDS, HAUNT_KINDS, HAUNT_SEED, OBJECT_KINDS, PROPS, ROOM_HAUNTS,
    WALL_KINDS, WIDE_KINDS, Prop, _generate_haunts, candles_on, haunts, haunts_on, lamps_on,
    portraits_on, props_on)

LAMP_LIGHT_RADIUS = 110   # px of warm light around each lamp (client-only atmosphere)
CANDLE_LIGHT_RADIUS = 72  # px of flickering light around a candle cluster
