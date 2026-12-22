"""Server-side vision: flashlight cone, line of sight and per-player filtering.

This decides *what each client is allowed to know*. The Hunter's STATE never
contains hidden Survivors, Survivors outside the cone, or traps, so a modified
client cannot cheat ("wallhack"): the data simply never reaches it.

Rules (PROTOCOL.md, "Visibility rules"):
  * lobby/countdown: everyone sees everyone.
  * Hunter: self + non-hidden Survivors inside their own torch beam with line of sight
    (v17: torch off = no Survivors); nobody during the head start; never traps; other Hunters always.
  * Survivor: self + non-hidden Survivors within the light radius with line of sight; own traps.
    v17 Hunters: not hiding = only inside their own torch beam with line of sight (torch off = never);
    hiding = a Hunter in the spot's room or within 2.5 tiles of the spot, through walls.
  * Torch beam (v17): the map's length (4.5 tiles house, 7 maze), Hunter 70 deg (Lantern 120), Survivor 60.
  * Spectator: everything.
  * Hearing (noises): position + strength only, never who made the noise.
  * Rooms (v14, house only): Hunter and Survivors only receive players who share a region
    with them (same room or hallway; a doorway counts as both sides). Hearing is not affected.
  * Floors (v5): Hunter and Survivors only see and hear their own floor; the one exception
    is a faint Survivor noise that reaches the Hunter through a staircase (v10: only from the
    floor right above or below).
"""
from __future__ import annotations

import math
from typing import TYPE_CHECKING, Any

from common import config
from common.house_map import HouseMap, Staircase

if TYPE_CHECKING:  # only for type hints; avoids a circular import at runtime
    from server.game_state import GameState, Noise, Player

HALF_CONE = math.radians(config.FLASHLIGHT_ANGLE / 2)
SURVIVOR_HALF_CONE = math.radians(config.SURVIVOR_TORCH_ANGLE / 2)   # v17
HOUSE_TORCH_RANGE = config.TORCH_TILES_HOUSE * config.TILE_SIZE      # v17: 216 px


def angle_diff(a: float, b: float) -> float:
    """Smallest absolute difference between two angles (radians), in [0, pi]."""
    return abs((a - b + math.pi) % (2 * math.pi) - math.pi)


def in_cone(ox: float, oy: float, aim: float, tx: float, ty: float,
            half_angle: float = HALF_CONE, max_range: float = HOUSE_TORCH_RANGE) -> bool:
    """True if point T is inside the cone at O pointing along ``aim`` (ignores walls)."""
    dx, dy = tx - ox, ty - oy
    dist = math.hypot(dx, dy)
    if dist > max_range:
        return False
    if dist < 1e-6:
        return True
    return angle_diff(math.atan2(dy, dx), aim) <= half_angle


def in_torch_beam(house: HouseMap, viewer: "Player", target: "Player", half_angle: float) -> bool:
    """v17: ``target`` is inside ``viewer``'s switched-on torch beam (the map's length) with line of sight
    on the same floor. Walls block; doors and furniture don't."""
    if not viewer.torch or target.floor != viewer.floor:
        return False
    return (in_cone(viewer.x, viewer.y, viewer.aim, target.x, target.y, half_angle, house.torch_range)
            and house.line_of_sight(viewer.floor, viewer.x, viewer.y, target.x, target.y))


def hunter_can_see(house: HouseMap, hunter: "Player", target: "Player", half_angle: float = HALF_CONE) -> bool:
    """Rule 1 (v17): a Hunter sees a non-hidden target only inside their own torch beam with line of sight.

    ``half_angle`` is wider while the Lantern burns (GameState.hunter_cone). Torch off: nothing.
    """
    return not target.hidden and in_torch_beam(house, hunter, target, half_angle)


def survivor_sees_hunter(house: HouseMap, viewer: "Player", hunter: "Player") -> bool:
    """Rules 2 and 3 (v17): what a Survivor knows about a Hunter.

    Not hiding: only inside the Survivor's own torch beam with line of sight (torch off = never).
    Hiding: the Hunter is in the spot's room (a real room, not a hallway) or within 2.5 tiles of the
    spot, through walls, on the same floor; no torch needed.
    """
    if hunter.floor != viewer.floor:
        return False
    if not viewer.hidden:
        return in_torch_beam(house, viewer, hunter, SURVIVOR_HALF_CONE)
    spot = house.spot_by_id(viewer.hidden_spot or "")
    if spot is None:
        return False
    if spot.room_id not in house.hallways and spot.room_id in house.regions_at(hunter.floor, hunter.x, hunter.y):
        return True                                       # same room (a doorway counts as both sides)
    near = config.HIDDEN_SEE_HUNTER_TILES * config.TILE_SIZE
    return house.spot_distance(spot, hunter.floor, hunter.x, hunter.y) <= near


def survivor_can_see(house: HouseMap, viewer: "Player", target: "Player") -> bool:
    """What an alive Survivor sees: Hunters by the torch / hiding rules (``survivor_sees_hunter``),
    nearby non-hidden Survivors in their light with line of sight."""
    if target.role == "HUNTER":
        return survivor_sees_hunter(house, viewer, target)
    if target.hidden or target.floor != viewer.floor:
        return False
    dist = math.hypot(target.x - viewer.x, target.y - viewer.y)
    return dist <= config.SURVIVOR_LIGHT_RADIUS and \
        house.line_of_sight(viewer.floor, viewer.x, viewer.y, target.x, target.y)


def same_region(house: HouseMap, a: "Player", b: "Player") -> bool:
    """v14: a and b share a room or hallway (a doorway counts as both of its sides). Always true on
    maps without room visibility (The Maze)."""
    if not house.room_fog:
        return True
    return bool(house.regions_at(a.floor, a.x, a.y) & house.regions_at(b.floor, b.x, b.y))


def visible_players(game: "GameState", viewer: "Player", now: float) -> list["Player"]:
    """The players whose data ``viewer`` may receive this tick (viewer included if alive)."""
    everyone = list(game.players.values())
    if game.phase != "ROUND" or viewer.role == "SPECTATOR":
        return everyone
    alive = [p for p in everyone if p.role in ("HUNTER", "SURVIVOR") and p.alive and p is not viewer]
    in_play = [p for p in alive if same_region(game.house, viewer, p)]   # v14: rooms hide each other
    if viewer.role == "HUNTER":
        mates = [p for p in everyone if p.role == "HUNTER" and p is not viewer]  # v16: Hunters always see each other
        if game.in_head_start(now):
            return [viewer] + mates  # no Survivors during the head start
        half = game.hunter_cone(now, viewer)   # their own torch only
        return [viewer] + mates + [p for p in in_play if p.role == "SURVIVOR"
                                   and hunter_can_see(game.house, viewer, p, half)]
    # Survivor (v17: a hiding Survivor senses Hunters through walls, regions don't apply to that)
    hunters = [p for p in alive if p.role == "HUNTER" and
               (viewer.hidden or same_region(game.house, viewer, p)) and survivor_sees_hunter(game.house, viewer, p)]
    others = [p for p in in_play if p.role == "SURVIVOR" and survivor_can_see(game.house, viewer, p)]
    return [viewer] + hunters + others


def visible_traps(game: "GameState", viewer: "Player") -> list[dict[str, Any]]:
    """Trap positions ``viewer`` may receive: never for the Hunter."""
    if viewer.role == "HUNTER":
        return []
    traps = game.traps.values()
    if viewer.role != "SPECTATOR":
        traps = [t for t in traps if t.owner_id == viewer.id]
    return [{"id": t.id, "x": round(t.x, 1), "y": round(t.y, 1), "floor": t.floor, "owner_id": t.owner_id}
            for t in traps]


EVERYONE_HEARS = ("door", "portal", "rattle", "stairs")  # noise kinds Survivors hear too


def noise_strength(noise: "Noise", listener: "Player", sensing: bool = False) -> float:
    """How loud ``noise`` is for ``listener`` (0 = can't hear it). Rules: PROTOCOL.md "Noise".

    ``sensing``: the Hunter's Sense ability is running, so every Survivor noise is heard.
    Only noises on the listener's floor count here (see ``heard_via_stairs`` for the other floor).
    """
    if noise.floor != listener.floor:
        return 0.0
    from_survivor = noise.source_role == "SURVIVOR"
    if noise.kind == "bump" and noise.source_id == listener.id:
        return config.OWN_BUMP_STRENGTH  # you always hear your own bump, quieter (v13; nobody else learns anything)
    if noise.kind in EVERYONE_HEARS:
        if listener.role not in ("HUNTER", "SURVIVOR"):
            return 0.0  # door creaks, portal hums, rattles, stairs: everyone in range, even whoever made them
    elif listener.role != "HUNTER" or not from_survivor:
        return 0.0  # steps, breath and bumps: only the Hunter hears them (from Survivors)
    if noise.kind == "step" and not sensing:
        return 0.0  # v22: footstep positions only reach a Hunter while their Sense runs (no footstep marks)
    dist = math.hypot(noise.x - listener.x, noise.y - listener.y)
    normal = 0.0
    if noise.range > 0 and dist <= noise.range:  # walls don't matter for sound
        normal = max(config.MIN_NOISE_STRENGTH, 1.0 - dist / noise.range)
    if sensing and from_survivor and listener.role == "HUNTER" and noise.kind not in ("fall", "bump"):
        return max(normal, config.SENSE_STRENGTH)  # v10: a fall is loud enough already; v22: bumps go by range
    return normal


def heard_via_stairs(house: HouseMap, noise: "Noise", listener: "Player", sensing: bool = False) -> Staircase | None:
    """A Survivor noise on the floor right above or below reaches the Hunter up/down a staircase if
    distance(source, stairs) + distance(stairs, Hunter) <= its range. Returns that staircase.
    v10: never from two floors away. v22: never a bump; a step only while the Hunter's Sense runs."""
    if abs(noise.floor - listener.floor) != 1 or listener.role != "HUNTER" or noise.source_role != "SURVIVOR":
        return None
    if noise.kind == "bump" or (noise.kind == "step" and not sensing):
        return None
    if noise.range <= 0:
        return None  # sneaking steps are silent everywhere
    dist, stairs = house.via_stairs_distance(noise.floor, noise.x, noise.y, listener.floor, listener.x, listener.y)
    return stairs if dist <= noise.range else None


def audible_noises(game: "GameState", viewer: "Player", now: float) -> list[dict[str, Any]]:
    """STATE.noises for ``viewer``: position + strength + kind only, never who made the noise."""
    if game.phase != "ROUND":
        return []
    listener = game.hunter if viewer.role == "SPECTATOR" else viewer  # ghosts hear what the (first) Hunter hears
    if listener is None or (listener.role == "HUNTER" and game.in_head_start(now)):
        return []
    sensing = listener.role == "HUNTER" and now < listener.sense_until
    heard = []
    for n in game.noises:
        strength = noise_strength(n, listener, sensing)
        if strength > 0:
            heard.append(_noise_view(n, round(n.x), round(n.y), n.floor, round(strength, 2), False))
            continue
        stairs = heard_via_stairs(game.house, n, listener, sensing)
        if stairs is not None:  # muffled, and placed at the stairs: "someone is up/down there"
            x, y = stairs.center
            heard.append(_noise_view(n, round(x), round(y), listener.floor, config.STAIRS_NOISE_STRENGTH, True))
    return heard


def _noise_view(n: "Noise", x: int, y: int, floor: int, strength: float, via_stairs: bool) -> dict[str, Any]:
    """One STATE.noises entry: where, how loud, what kind; never who."""
    view = {"id": n.id, "x": x, "y": y, "floor": floor, "strength": strength, "kind": n.kind,
            "via_stairs": via_stairs}
    if n.kind == "bump":  # v7: what was bumped (the client picks the sound) and how hard
        view["material"], view["loud"] = n.material, n.loud
    return view


def danger_level(viewer: "Player", hunter: "Player | None", house: HouseMap) -> float | None:
    """v19 heartbeat for an alive Survivor: 1.0 = pounding, 0.0 = calm (None for everyone else).

    Pounding when the Hunter is on the same floor within POUNDING_RANGE (walls ignored: you *feel* him),
    or when ``behind_the_wall`` (v18: neighbouring room/hallway, both near the wall or door between them).
    Only this number is sent, never the Hunter's position. Another floor is always calm.
    """
    if hunter is None or viewer.role != "SURVIVOR" or not viewer.alive:
        return None
    if behind_the_wall(house, viewer, hunter):   # v18: the Hunter is right behind the wall
        return 1.0
    close = (hunter.floor == viewer.floor
             and math.hypot(hunter.x - viewer.x, hunter.y - viewer.y) <= config.POUNDING_RANGE)
    return 1.0 if close else 0.0


def near_region(house: HouseMap, floor: int, x: float, y: float, regions: frozenset[str],
                reach: float = config.WALL_DANGER_REACH) -> bool:
    """v18: is any tile whose centre is within ``reach`` of (x, y) part of one of ``regions``? Walls are
    ignored (a tile behind a wall counts), so this means "close to that room, wall or not"."""
    t = house.tile_size
    for ty in range(int((y - reach) // t), int((y + reach) // t) + 1):
        for tx in range(int((x - reach) // t), int((x + reach) // t) + 1):
            cx, cy = (tx + 0.5) * t, (ty + 0.5) * t
            if math.hypot(cx - x, cy - y) <= reach and house.regions_at(floor, cx, cy) & regions:
                return True
    return False


def behind_the_wall(house: HouseMap, viewer: "Player", hunter: "Player") -> bool:
    """v18: the Hunter is in the neighbouring room/hallway (a different region on the same floor) and both of
    them are near the wall or door between their rooms (each within WALL_DANGER_REACH of a tile of the
    other one's room). Same room (overlapping regions, e.g. a doorway) = False: the normal heartbeat."""
    if viewer.floor != hunter.floor:
        return False
    mine = house.regions_at(viewer.floor, viewer.x, viewer.y)
    his = house.regions_at(hunter.floor, hunter.x, hunter.y)
    if not mine or not his or mine & his:
        return False
    return (near_region(house, viewer.floor, viewer.x, viewer.y, his)
            and near_region(house, hunter.floor, hunter.x, hunter.y, mine))


def danger_from(viewer: "Player", hunters: "list[Player]", house: HouseMap) -> float | None:
    """v16: the heartbeat for several Hunters: pounding (1.0) if any of them makes it pound (v19)."""
    levels = [d for d in (danger_level(viewer, h, house) for h in hunters) if d is not None]
    return max(levels, default=None)
