"""Headless bots for load tests and demos: each bot is a real TCP client on its own thread.

Bots use exactly the same protocol as the pygame client (client/network.py):
  * Rooms (v9): ``--room 417`` joins your room. Without it the bots split into ``--rooms N``
    groups; the first bot of each group creates a room (the code is logged) and the others join
    it by code. A bot that is the host presses START once LOBBY.can_start says everyone is ready.
  * Lobby: wander and press READY.
  * Survivor: drop traps along the way, walk (BFS on the tile grid) to a random
    hiding spot and hide; sometimes leave later and hide somewhere else.
  * Hunter: after the head start, go room to room, inspect 2 spots per visit,
    deliberately try a 3rd (the server must refuse it), chase anyone in sight,
    walk toward noises it hears (STATE.noises), use Sense while searching and the
    Lantern when it spots someone.
  * Survivors sneak (silent, slow) while they can see the Hunter, and answer breath
    checks (hitting the green zone ~75% of the time). A Survivor who sees the Hunter
    next to a door locks it (once per round).
  * Two floors (v5): BFS runs on the bot's own floor. A goal on the other floor means
    "walk to the nearest staircase landing, send ACTION stairs, then plan again".
    The Hunter also climbs toward a faint noise it hears through the stairs.
  * Portals (v6): some Survivors walk to the nearest hallway portal and jump (ACTION portal),
    either at round start or when they leave a hiding spot; they land hidden somewhere random.
  * Lobby settings (v6, --chaos only): bots now and then send LOBBY_SETTINGS, the host with
    valid values and sometimes bad ones, others too, so every NACK reason shows up in the logs.
  * Room cooldown (v11): a Hunter bot follows the same rule as a person: it keeps the rooms from
    EVENT room_cooldowns, never plans a shut room and paths around its doors. Survivor bots are never blocked.
  * Building size (v10): each bot builds its house from LOBBY.settings.floors / ROUND_START.floors.
    ``--floors 3`` makes the host bot pick that size; ``--floors 1,2,3`` gives each room its own.
    Stairs are taken floor by floor toward the goal.
  * Holes (v10): a running Survivor can fall in (roamers sometimes run across one on purpose);
    the bot then mashes ACTION climb_out (SPACE).
  * The Maze (v12): bots send HELLO.bot, so the server never warps them out of a room (they leave
    rooms normally). Each bot builds the room's map from LOBBY / ROUND_START (map, floors, map_seed);
    ``--maps house,maze`` gives each room group its map (the host bot picks it). Survivors walk to
    a potion within reach, pick it up and drink it (ACTION potion) when they see the Hunter.

    python -m tools.bot_swarm --host 192.168.0.105 --port 5555 --count 5
    python -m tools.bot_swarm --host 192.168.0.105 --count 4 --room 417      # join your room 417
    python -m tools.bot_swarm --host 192.168.0.105 --count 8 --rooms 2       # two rooms of 4 bots
    python -m tools.bot_swarm --host 192.168.0.105 --count 4 --hang-after 6   # bot 1 freezes -> server timeout
    python -m tools.bot_swarm --host 192.168.0.105 --bots 8 --chaos           # random drops + RESUME
    python -m tools.bot_swarm --host 192.168.0.105 --bots 9 --rooms 3 --floors 1,2,3 --chaos
    python -m tools.bot_swarm --host 192.168.0.105 --bots 8 --rooms 2 --maps house,maze --chaos

--chaos: every 8-25 s each bot loses its connection for 2-6 s (70% a hard close the
server sees at once, 30% a silent stall like Wi-Fi dropping) and then reconnects with
RESUME. NACKs from the server steer the bots (e.g. "spot occupied" -> pick another).
In the lobby, chaos bots also leave the room now and then and rejoin it by code 1-3 s later,
sometimes trying a wrong code first (the server answers ROOM_ERROR "room not found").
"""
from __future__ import annotations

import argparse
import math
import random
import signal
import threading
import time
from collections import deque
from typing import Any

from common import config
from common.house_map import HidingSpot, HouseMap
from common.maps import build_map
from common.logger import get_logger, setup_logging
from common.protocol import ProtocolError
from client.network import DISCONNECTED, RECONNECTED, RECONNECTING, NetworkClient, RoomRefused, ServerRejected

Point = tuple[float, float]
CLIMB_GAP = 0.15    # s between two climb_out presses (fast, but under the 10 actions/s limit)


def bfs_path(house: HouseMap, floor: int, start: Point, goals: list[Point],
             avoid: set[tuple[int, int]] | frozenset = frozenset()) -> list[Point] | None:
    """Shortest 4-neighbour tile path on ``floor`` from ``start`` to any goal; returns tile-centre waypoints.
    ``avoid``: more tiles to treat as solid (v11: the doors of rooms shut to a Hunter bot)."""
    t = house.tile_size
    s = house.tile_of(*start)
    goal_tiles = {house.tile_of(*g) for g in goals}
    prev: dict[tuple[int, int], tuple[int, int] | None] = {s: None}
    todo = deque([s])
    while todo:
        cur = todo.popleft()
        if cur in goal_tiles:
            path = []
            while cur is not None:
                path.append(((cur[0] + 0.5) * t, (cur[1] + 0.5) * t))
                cur = prev[cur]
            return path[::-1][1:]  # drop the start tile
        x, y = cur
        for nxt in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if nxt not in prev and not house.is_solid_tile(floor, *nxt) and nxt not in avoid:
                prev[nxt] = cur
                todo.append(nxt)
    return None


class RoomSlot:
    """The room a group of bots plays in (v9): a fixed code (--room), or the code the group's
    first bot gets from CREATE_ROOM, shared with the others through an Event."""

    def __init__(self, code: int | None = None) -> None:
        self.code = code
        self.known = threading.Event()
        if code is not None:
            self.known.set()

    def publish(self, code: int) -> None:
        self.code = code
        self.known.set()


class Bot:
    """One bot: a NetworkClient plus a small per-role state machine."""

    def __init__(self, index: int, host: str, port: int, prefix: str, stop: threading.Event,
                 hang_after: float | None, chaos: bool = False, slot: RoomSlot | None = None,
                 creator: bool = False, floors: int | None = None, map_name: str | None = None,
                 hunters: int | None = None) -> None:
        self.name = f"{prefix}{index}"
        self.log = get_logger(f"{prefix.upper()}{index:02d}")
        self.net = NetworkClient(host, port, self.name, self.log, bot=True)   # v12: HELLO.bot (never warped)
        self.stop = stop
        self.hang_after = hang_after
        self.rng = random.Random()
        self.state: dict[str, Any] | None = None
        self.ready = False
        self.next_ready = 0.0
        self.path: list[Point] = []
        self.wander_dir = (0.0, 0.0)
        self.next_turn = 0.0
        self.last_pos: Point | None = None
        self.last_move = 0.0
        self.chaos = chaos
        self.next_chaos = math.inf
        self.offline = False
        self.outages = 0
        self.lobby: dict[str, Any] | None = None
        self.next_settings = time.monotonic() + self.rng.uniform(3, 10)
        self.slot = slot or RoomSlot()
        self.creator = creator              # creates the group's room instead of joining it
        self.next_start = 0.0
        self.rejoin_at = math.inf           # chaos: when to join the room again after LEAVE_ROOM
        self.bad_code_sent = False
        self.next_leave = time.monotonic() + self.rng.uniform(20, 60)
        self.house: HouseMap = HouseMap()   # v10/v12: rebuilt when the room's map, size or maze changes
        self.want_floors = floors           # --floors: the size this bot picks when it is the host
        self.want_map = map_name            # --maps: the map this bot picks when it is the host
        self.want_hunters = hunters         # --hunters (v16): Hunters per round this bot picks as the host
        self.next_floors_try = 0.0
        self.climb_sent = 0.0
        self._reset_round()
        self.thread = threading.Thread(target=self.run, name=f"bot-{self.name}", daemon=True)

    def _reset_round(self) -> None:
        self.target_spot: HidingSpot | None = None
        self.next_trap = math.inf
        self.relocate_at = math.inf
        self.roam_until = 0.0          # "roamer" survivors wander in the open before hiding
        self.hide_sent = 0.0
        self.room_plan: list[HidingSpot] = []
        self.plan_room: str | None = None
        self.inspect_sent = 0.0
        self.chase_repath = 0.0
        self.next_listen = 0.0
        self.sneak = False
        self.breath_plan: dict[str, Any] | None = None   # {id, send_at, t, sent}
        self.ability_sent = 0.0
        self.lock_sent = 0.0
        self.stairs_sent = 0.0
        self.climb_to: str | None = None   # Hunter: stairs to take after hearing something through them
        self.use_portal = False            # Survivor: walk to a portal and jump instead of hiding nearby
        self.portal_sent = 0.0
        self.potion_sent = 0.0             # v12 Survivor: last ACTION potion
        self.potion_target: Point | None = None
        self.shut: dict[str, float] = {}   # v11 Hunter: room -> local time it opens again
        self.path = []

    # --- main loop ---------------------------------------------------------------------
    def run(self) -> None:
        """Bot main loop (runs on its own thread)."""
        try:
            self.net.connect()
        except ServerRejected as exc:
            self.log.error("rejected: %s", exc.reason)
            return
        except (OSError, ProtocolError) as exc:
            self.log.error("cannot connect: %s", exc)
            return
        if not self._enter_room():
            self.net.close("no room")
            return
        started = time.monotonic()
        if self.chaos:
            self.next_chaos = started + self.rng.uniform(8, 25)
        while not self.stop.is_set():
            if not self._drain_inbound():
                return  # disconnected by the server
            now = time.monotonic()
            if self.hang_after is not None and now - started >= self.hang_after:
                self.net.freeze()  # stop talking to the server without closing the socket
                return
            if now >= self.rejoin_at:
                self._rejoin(now)
            if self.chaos and now >= self.next_chaos and not self.offline:
                self.outages += 1
                self.net.simulate_outage(self.rng.uniform(2, 6), silent=self.rng.random() < 0.3)
                self.next_chaos = now + self.rng.uniform(8, 25)
            if self.state is not None and not self.offline:
                dx, dy, aim = self._think(now)
                self.net.send_input(round(dx, 3), round(dy, 3), round(aim % (2 * math.pi), 3), self.sneak)
            time.sleep(1.0 / config.CLIENT_INPUT_RATE)
        self.net.close("bot swarm stopped")

    # --- rooms (v9) -------------------------------------------------------------------------
    def _enter_room(self) -> bool:
        """Create the group's room (first bot) or wait for its code and join it."""
        try:
            if self.creator and self.slot.code is None:
                self.net.create_room()
                self.slot.publish(self.net.wait_for_room())
                self.log.info("ROOM CODE %d created: others join with --room %d", self.slot.code, self.slot.code)
                return True
            if not self.slot.known.wait(15):
                self.log.error("no room code to join")
                return False
            self.net.join_room(self.slot.code)
            self.log.info("joined room %d", self.net.wait_for_room())
            return True
        except (RoomRefused, TimeoutError) as exc:
            self.log.error("cannot enter a room: %s", exc)
            return False

    def _leave_for_a_while(self, now: float) -> None:
        """Chaos: LEAVE_ROOM now, join again by code 1-3 s later."""
        self.log.info("chaos: leaving room %s for a moment", self.net.room_code)
        self.net.leave_room()
        self.state, self.lobby, self.ready = None, None, False
        self.rejoin_at = now + self.rng.uniform(1, 3)
        self.bad_code_sent = self.rng.random() < 0.6     # only sometimes try a wrong code first
        self.next_leave = now + self.rng.uniform(30, 80)

    def _rejoin(self, now: float) -> None:
        self.rejoin_at = math.inf
        if self.net.room_code is not None or self.offline:
            return
        if not self.bad_code_sent:  # a wrong code first: the server must answer ROOM_ERROR
            self.bad_code_sent = True
            wrong = next(c for c in range(config.ROOM_CODE_MAX, config.ROOM_CODE_MIN - 1, -1) if c != self.slot.code)
            self.net.join_room(wrong)
            return
        self.net.join_room(self.slot.code)

    def _on_room_error(self, data: dict[str, Any]) -> None:
        """A wrong code: now the right one. Our room is gone or started: make a new one later."""
        if data.get("code") != self.slot.code:
            self.rejoin_at = time.monotonic() + 0.2
        elif data.get("reason") == "room not found":
            self.log.info("room %s is gone: creating a new one", self.slot.code)
            self.net.create_room()
        else:  # full / already started: try again in a while
            self.rejoin_at = time.monotonic() + 5.0

    def _drain_inbound(self) -> bool:
        """Consume queued messages. False if disconnected."""
        while not self.net.inbound.empty():
            msg: dict[str, Any] = self.net.inbound.get_nowait()
            kind, data = msg["type"], msg["data"]
            if kind == DISCONNECTED:
                self.log.warning("gave up: %s", data.get("reason"))
                return False
            if kind == RECONNECTING:
                self.offline = True
            elif kind == RECONNECTED:
                self.offline = False
                self.path = []
            elif kind == "NACK":
                self._on_nack(data)
            elif kind == "ROOM_ERROR":
                self._on_room_error(data)
            elif kind == "ROOM_JOINED":
                if data.get("created"):  # we made a new room after ours was gone
                    self.slot.publish(data["code"])
                self.ready, self.lobby = False, None
            elif kind == "ROOM_LEFT":
                self.state = None
            elif kind == "STATE":
                self.state = data
                self.house.set_locked([d["id"] for d in data.get("locked_doors", [])])  # BFS avoids locked doors
            elif kind == "LOBBY":
                self.lobby = data
                s = data.get("settings") or {}
                self._use_map(s.get("map", self.house.map_id), s.get("floors", self.house.floors),
                              s.get("map_seed", self.house.seed))
                self.ready = any(p["id"] == self.net.player_id and p["ready"] for p in data["players"])
            elif kind == "EVENT" and data.get("kind") == "fell":
                self.log.info("fell into %s, climbing out", data.get("hole_id"))
                self.path = []
            elif kind == "EVENT" and data.get("kind") == "room_cooldowns":  # v11: we are the Hunter
                now = time.monotonic()
                self.shut = {r["room"]: now + r["ends_at"] - data["server_time"] for r in data.get("rooms", [])}
                if self.shut:
                    self.log.info("rooms shut to me: %s", sorted(self.shut))
            elif kind == "EVENT" and data.get("kind") == "prop_bump":   # v13: we are the Hunter (radar blip)
                self.log.info("prop_bump at (%s, %s) floor %s: %s", data.get("x"), data.get("y"), data.get("floor"),
                              data.get("material"))
            elif kind == "EVENT" and data.get("kind") in ("potion_picked", "potion_teleport", "warped"):
                self.log.info("%s: %s", data["kind"], {k: v for k, v in data.items() if k != "kind"})
                self.potion_target = None
                if data["kind"] != "potion_picked":            # somewhere else now: plan again
                    self.target_spot, self.path = None, []
            elif kind == "EVENT" and data.get("kind") == "teleported":
                self.log.info("portal %s -> hidden in %s", data["portal_id"], data["spot_id"])
                self.use_portal, self.target_spot, self.path = False, None, []
            elif kind == "ROUND_START":
                self._use_map(data.get("map", self.house.map_id), data.get("floors", self.house.floors),
                              data.get("map_seed", self.house.seed))
                self._reset_round()
                now = time.monotonic()
                if data["your_role"] == "SURVIVOR":
                    self.next_trap = now + self.rng.uniform(1.0, 4.0)
                    if self.rng.random() < 0.4:
                        self.roam_until = now + data["head_start"] + self.rng.uniform(5, 25)
                        self.log.info("roaming in the open until %.0f s after release",
                                      self.roam_until - now - data["head_start"])
                    if self.rng.random() < 0.4:
                        self.relocate_at = now + data["head_start"] + self.rng.uniform(15, 40)
                    self.use_portal = bool(self.house.portals) and self.rng.random() < 0.35   # none on The Maze
            elif kind == "ROUND_END":
                self._reset_round()
                self.next_ready = time.monotonic() + self.rng.uniform(1.0, 3.0)
        return True

    def _use_map(self, map_name: Any, floors: Any, seed: Any) -> None:
        """v10/v12: build the map the server says this room has: the house of 1-3 floors, or the
        maze of that seed (the same generator as the server)."""
        if map_name not in config.MAPS or not isinstance(floors, int) or not isinstance(seed, int) or \
                not config.MIN_FLOORS <= floors <= config.MAX_FLOORS:
            return
        if map_name == config.MAP_MAZE:
            if self.house.map_id == map_name and self.house.seed == seed:
                return
        elif self.house.map_id == map_name and self.house.floors == floors:
            return
        self.house = build_map(map_name, floors, seed)
        self.path, self.target_spot, self.room_plan = [], None, []
        self.log.info("map: %s", f"maze (seed {seed})" if map_name == config.MAP_MAZE else f"house, {floors} floor(s)")

    def _on_nack(self, data: dict[str, Any]) -> None:
        """Use the server's reason instead of guessing."""
        if data.get("kind") == "hide" and data.get("reason") in ("spot occupied", "out of range", "unknown spot"):
            self.target_spot, self.hide_sent = None, 0.0  # pick another spot right away
        elif data.get("kind") == "trap" and data.get("reason") == "no traps left":
            self.next_trap = math.inf
        elif data.get("kind") == "stairs":
            self.path, self.climb_to = [], None  # re-plan from where we really are
        elif data.get("kind") == "portal":
            self.use_portal, self.path = False, []  # cooldown / no free spot / out of range: just hide

    def _think(self, now: float) -> tuple[float, float, float]:
        """Decide this tick's movement (dx, dy, aim) and send any ACTIONs."""
        st = self.state
        assert st is not None
        me = st["you"]
        pos = (me["x"], me["y"])
        if self.last_pos is None or math.dist(pos, self.last_pos) > 1.0:
            self.last_pos, self.last_move = pos, now
        if me.get("climbing") or me.get("teleporting"):
            return 0.0, 0.0, me.get("aim", 0.0)  # on the stairs / in a portal: INPUT is ignored anyway
        if me.get("fallen"):                     # v10: in a hole: mash SPACE (climb_out) until out
            if now - self.climb_sent >= CLIMB_GAP:
                self.net.send_action("climb_out")
                self.climb_sent = now
            return 0.0, 0.0, me.get("aim", 0.0)
        if st["phase"] != "ROUND":
            self._pick_building(now)
            if self.chaos and st["phase"] == "LOBBY" and now >= self.next_settings:
                self._fiddle_settings(now)
            if self.chaos and st["phase"] == "LOBBY" and now >= self.next_leave:
                self._leave_for_a_while(now)
                return 0.0, 0.0, 0.0
            if not self.ready and now >= self.next_ready:
                self.net.send_ready(True)
                self.next_ready = now + 3.0  # don't spam if the LOBBY update is slow
            lobby = self.lobby or {}
            if lobby.get("can_start") and lobby.get("host_id") == self.net.player_id and now >= self.next_start:
                self.log.info("everyone is ready: START")
                self.net.send_start()        # v9: only the host starts the round
                self.next_start = now + 2.0
            return self._wander(now)
        if st["role"] == "SURVIVOR" and me["alive"]:
            return self._survivor(now, st, me, pos)
        if st["role"] == "HUNTER":
            return self._hunter(now, st, me, pos)
        return 0.0, 0.0, 0.0  # spectator

    # --- survivor ------------------------------------------------------------------------
    def _survivor(self, now: float, st: dict, me: dict, pos: Point) -> tuple[float, float, float]:
        # Hunter in sight or the heartbeat is pounding (v19: danger is 0.0 or 1.0): be quiet
        self.sneak = any(p["role"] == "HUNTER" for p in st["visible_players"]) or (st.get("danger") or 0) >= 0.5
        if me["hidden"]:
            self._hold_breath(now, me.get("breath"))
            if now >= self.relocate_at:
                self.relocate_at = math.inf
                self.log.info("leaving %s to find a better spot", me["spot_id"])
                self.net.send_action("unhide")
                self.target_spot, self.path = None, []
                self.use_portal = self.rng.random() < 0.5
            return 0.0, 0.0, 0.0
        floor = me.get("floor", 0)
        if self.sneak and me.get("locks_left", 0) > 0 and now - self.lock_sent > 1.0:  # Hunter close: shut a door
            door = self.house.nearest_door(floor, pos[0], pos[1], config.INTERACT_RANGE)
            if door and self.house.door_distance(door, floor, *pos) > config.PLAYER_RADIUS and \
                    door.id not in {d["id"] for d in st.get("locked_doors", [])}:
                self.log.info("locking %s", door.id)
                self.net.send_action("lock", door.id)
                self.lock_sent = now
        if me["traps_left"] > 0 and now >= self.next_trap:
            self.net.send_action("trap")
            self.next_trap = now + self.rng.uniform(3.0, 8.0)
        if now < self.roam_until:
            if self.path:
                return self._follow(now, pos)
            holes = [h.center for h in self.house.holes.values() if h.floor == floor]
            if holes and self.rng.random() < 0.02:   # v10: roamers sometimes run right across a hole
                self.path = bfs_path(self.house, floor, pos, [self.rng.choice(holes)]) or []
                if self.path:
                    self.log.info("running across a hole")
                    return self._follow(now, pos)
            return self._wander(now)
        potions = me.get("potions")                    # v12: only on The Maze
        if potions:
            if potions["held"] > 0 and self.sneak and now - self.potion_sent > 2.0:
                self.log.info("the Hunter is near: drinking a potion")
                self.net.send_action("potion")
                self.potion_sent = now
                return 0.0, 0.0, 0.0
            move = self._grab_potion(now, st, potions, pos, floor)
            if move is not None:
                return move
        if self.use_portal and not (me.get("portal_ready_in") or 0):
            return self._go_through_portal(now, me, pos, floor)
        if self.target_spot is None:
            self.target_spot = self.rng.choice(self.house.spots)
            self.path = self._plan_to(me, pos, self.target_spot.floor, self.house.approach_points(self.target_spot))
            self.log.info("heading for %s (%s)", self.target_spot.id, config.FLOOR_NAMES[self.target_spot.floor])
        if self.path:
            return self._follow(now, pos)
        if self.target_spot.floor != floor:  # at the landing: go up/down, then plan again
            if not self._take_stairs(now, pos, floor, toward=self.target_spot.floor):
                # v10: two floors away, the next staircase is elsewhere in this hallway
                self.path = self._plan_to(me, pos, self.target_spot.floor,
                                          self.house.approach_points(self.target_spot))
                if not self.path:
                    self.target_spot = None
            return 0.0, 0.0, 0.0
        if self.house.spot_distance(self.target_spot, floor, *pos) <= config.INTERACT_RANGE:
            if now - self.hide_sent > 1.5:
                if self.hide_sent:  # a previous hide request didn't work (occupied): try another spot
                    self.log.info("%s seems taken, picking another", self.target_spot.id)
                    self.target_spot, self.hide_sent = None, 0.0
                else:
                    self.net.send_action("hide", self.target_spot.id)
                    self.hide_sent = now
            return 0.0, 0.0, 0.0
        self.path = bfs_path(self.house, floor, pos, self.house.approach_points(self.target_spot)) or []
        if not self.path:
            self.target_spot = None  # can't get there (locked door?): pick another
        return 0.0, 0.0, 0.0

    def _grab_potion(self, now: float, st: dict, potions: dict, pos: Point,
                     floor: int) -> tuple[float, float, float] | None:
        """v12: walk to a potion within ~10 tiles (walking over it picks it up); None if not going for one."""
        if potions["collected"] >= potions["max"]:
            return None
        if self.potion_target is not None:
            if any(math.dist(self.potion_target, (p["x"], p["y"])) < 1 for p in st.get("potions", [])) and self.path:
                return self._follow(now, pos)
            self.potion_target, self.path = None, []       # someone took it, or we are there
        near = [(p["x"], p["y"]) for p in st.get("potions", []) if math.dist(pos, (p["x"], p["y"])) < 10 * config.TILE_SIZE]
        if not near:
            return None
        goal = min(near, key=lambda q: math.dist(pos, q))
        path = bfs_path(self.house, floor, pos, [goal])
        if not path:
            return None
        self.potion_target, self.path, self.target_spot = goal, path, None
        self.log.info("going for a potion at (%d, %d)", *goal)
        return self._follow(now, pos)

    def _go_through_portal(self, now: float, me: dict, pos: Point, floor: int) -> tuple[float, float, float]:
        """Walk to the nearest portal on this floor and jump (the server picks where we land)."""
        portal = self.house.nearest_portal(floor, pos[0], pos[1], config.INTERACT_RANGE)
        if portal is not None:
            if now - self.portal_sent > 1.5:
                self.log.info("jumping into %s", portal.id)
                self.net.send_action("portal", portal.id)
                self.portal_sent = now
            return 0.0, 0.0, 0.0
        if self.path:
            return self._follow(now, pos)
        portals = [p.center for p in self.house.portals.values() if p.floor == floor]
        self.path = bfs_path(self.house, floor, pos, portals) or []
        if not self.path:
            self.use_portal = False  # can't get there (locked door?): hide normally
        return 0.0, 0.0, 0.0

    def _pick_building(self, now: float) -> None:
        """--floors / --maps: the host bot sets the building size and map it was given (once the
        server agrees, done)."""
        lobby = self.lobby or {}
        if (self.want_floors is None and self.want_map is None and self.want_hunters is None) \
                or lobby.get("host_id") != self.net.player_id or now < self.next_floors_try:
            return
        settings = lobby.get("settings") or {}
        floors = self.want_floors if self.want_floors is not None and settings.get("floors") != self.want_floors \
            else None
        map_name = self.want_map if self.want_map is not None and settings.get("map") != self.want_map else None
        hunters = self.want_hunters if self.want_hunters is not None and \
            settings.get("hunter_count") != self.want_hunters and \
            len(lobby.get("players", [])) > self.want_hunters else None   # v16: wait until a Survivor is left
        if floors is None and map_name is None and hunters is None:
            return
        self.next_floors_try = now + 2.0
        self.log.info("settings -> floors %s, map %s, hunters %s", floors, map_name, hunters)
        # the lobby takes whole minutes (1-15); a server started with e.g. --round-duration 45 has 45 s now
        minutes = min(15, max(1, round(settings.get("duration_s", config.ROUND_DURATION) / 60)))
        self.net.send_lobby_settings(minutes * 60, floors, map_name, hunter_count=hunters,
                                     hunter_mode=config.HUNTER_MODE_RANDOM if hunters is not None else None)

    def _fiddle_settings(self, now: float) -> None:
        """--chaos: send LOBBY_SETTINGS now and then (mostly valid from the host, sometimes bad)."""
        self.next_settings = now + self.rng.uniform(10, 25)
        lobby = self.lobby or {}
        names = [p["name"] for p in lobby.get("players", [])]
        duration = self.rng.choice([60, 90, 120, 5] if self.rng.random() < 0.2 else [60, 90, 120])
        host = lobby.get("host_id") == self.net.player_id
        if host or self.rng.random() < 0.3:  # non-hosts try too: the server must say "not host"
            floors = map_name = count = mode = picks = None
            if self.want_hunters is None and self.rng.random() < 0.3:  # v16: Hunter count / mode / picks
                count = self.rng.choice([1, 2, 3, 0, 4] if self.rng.random() < 0.2 else [1, 1, 2, 3])
                mode = self.rng.choice(list(config.HUNTER_MODES) + (["vote"] if self.rng.random() < 0.1 else []))
                if mode == config.HUNTER_MODE_HOST and names:
                    picks = self.rng.sample(names, min(len(names), max(1, count if count in (1, 2, 3) else 1)))
                    if self.rng.random() < 0.1:
                        picks = picks + ["Nobody"]   # rarely a bad pick: NACK
            if self.want_floors is None and self.rng.random() < 0.25:   # v10: sometimes a new size, rarely a bad one
                floors = self.rng.choice([1, 2, 3, 3, 0, 4] if self.rng.random() < 0.2 else [1, 2, 3])
            if self.want_map is None and self.rng.random() < 0.2:      # v12: sometimes the other map, rarely a bad one
                map_name = self.rng.choice(["castle"] if self.rng.random() < 0.2 else list(config.MAPS))
            self.log.info("lobby settings: hunters=%s %s %s duration=%d s floors=%s map=%s (%s)", count, mode, picks,
                          duration, floors, map_name, "host" if host else "not host")
            self.net.send_lobby_settings(duration, floors, map_name, count, mode, picks)

    def _hold_breath(self, now: float, check: dict | None) -> None:
        """Answer a breath check like a human would: press after t seconds, usually in the green."""
        if check is None:
            return
        if self.breath_plan is None or self.breath_plan["id"] != check["id"]:
            lo, hi = check["window"]
            if self.rng.random() < 0.75:
                t = self.rng.uniform(lo, hi)
            else:  # too early or too late
                t = self.rng.choice([self.rng.uniform(0.1, lo - 0.05), min(check["sweep"], hi + 0.15)])
            self.breath_plan = {"id": check["id"], "send_at": now + t, "t": t, "sent": False}
        plan = self.breath_plan
        if not plan["sent"] and now >= plan["send_at"]:
            plan["sent"] = True
            self.net.send_action("breath", str(plan["id"]), t=round(plan["t"], 3))

    # --- hunter ----------------------------------------------------------------------------
    def _hunter(self, now: float, st: dict, me: dict, pos: Point) -> tuple[float, float, float]:
        if st["head_start_left"] > 0 or st["frozen_left"] > 0 or me.get("inspecting"):
            return 0.0, 0.0, me.get("aim", 0.0)
        floor = me.get("floor", 0)
        prey = [p for p in st["visible_players"] if p["role"] == "SURVIVOR" and not p["hidden"]]
        self._use_abilities(now, st.get("abilities") or {}, bool(prey))
        if prey:
            target = min(prey, key=lambda p: math.dist(pos, (p["x"], p["y"])))
            tpos = (target["x"], target["y"])
            aim = math.atan2(tpos[1] - pos[1], tpos[0] - pos[0])
            if math.dist(pos, tpos) < 2.5 * config.TILE_SIZE:  # close: run straight at them
                self.path = []
                return math.cos(aim), math.sin(aim), aim
            if now >= self.chase_repath or not self.path:
                self.log.info("chasing %s", target["name"])
                self.path = bfs_path(self.house, floor, pos, [tpos], self._avoid(floor, now)) or []
                self.chase_repath = now + 0.5
            dx, dy, _ = self._follow(now, pos)
            return dx, dy, aim
        self._listen(now, st, floor, pos)
        if not self.room_plan:
            self._plan_next_room(st)
        if self.path:
            return self._follow(now, pos)
        if self.climb_to is not None:  # heard something on the other floor: up/down the stairs
            stairs_id, self.climb_to = self.climb_to, None
            if self._take_stairs(now, pos, floor, stairs_id=stairs_id):
                self.room_plan = []  # new floor, new plan
                return 0.0, 0.0, me.get("aim", 0.0)
        spot = self.room_plan[0]
        aim = math.atan2(spot.center[1] - pos[1], spot.center[0] - pos[0])
        if spot.floor != floor:
            self.path = self._plan_to(me, pos, spot.floor, self.house.approach_points(spot))
            if not self.path and not self._take_stairs(now, pos, floor, toward=spot.floor):
                self.room_plan.pop(0)
            return 0.0, 0.0, aim
        if self.house.spot_distance(spot, floor, *pos) > config.INTERACT_RANGE:
            self.path = bfs_path(self.house, floor, pos, self.house.approach_points(spot),
                                 self._avoid(floor, now)) or []
            if not self.path:
                self.room_plan.pop(0)
            return 0.0, 0.0, aim
        if now - self.inspect_sent > 1.6:  # inspection takes 1 s; give the server time to answer
            left = st["room"]["inspections_left"]
            self.log.info("inspecting %s (%s/2 left in %s)", spot.id, left, st["room"]["id"])
            self.net.send_action("inspect", spot.id)
            self.inspect_sent = now
            self.room_plan.pop(0)
            if left == 0:  # that was the deliberate 3rd try (refused): move on
                self.room_plan = []
        return 0.0, 0.0, aim

    def _listen(self, now: float, st: dict, floor: int, pos: Point) -> None:
        """Heard something loud: detour to look, then resume the plan (at most every 6 s).

        A noise heard through the stairs (``via_stairs``) is placed on the staircase itself:
        walk to its landing and climb to the other floor.
        """
        loud = [n for n in st["noises"] if n["strength"] >= 0.35 or n["kind"] != "step" or n.get("via_stairs")]
        if not loud or now < self.next_listen:
            return
        loudest = max(loud, key=lambda n: n["strength"])
        if loudest.get("via_stairs"):
            stairs = self.house.nearest_stairs(floor, loudest["x"], loudest["y"], config.TILE_SIZE)
            path = bfs_path(self.house, floor, pos, [stairs.landing_point]) if stairs else None
            if path is not None and stairs is not None:
                self.log.info("heard something through %s, going %s", stairs.id,
                              "up" if stairs.other_floor(floor) > floor else "down")
                self.path, self.climb_to = path, stairs.id
                self.next_listen = now + 6.0
            return
        path = bfs_path(self.house, floor, pos, [(loudest["x"], loudest["y"])])
        if path:
            self.log.info("heard a %s (strength %.2f), investigating", loudest["kind"], loudest["strength"])
            self.path = path
            self.next_listen = now + 6.0

    def _use_abilities(self, now: float, abilities: dict, prey: bool) -> None:
        """Sense now and then while searching; Lantern when a Survivor is in sight (server checks cooldowns)."""
        if now - self.ability_sent < 1.5:  # wait for STATE to show the new cooldown
            return
        if abilities.get("sense", {}).get("ready_in", 1) <= 0 and not prey and self.rng.random() < 0.03:
            self.net.send_action("sense")
            self.ability_sent = now
        elif abilities.get("lantern", {}).get("ready_in", 1) <= 0 and (prey or self.rng.random() < 0.005):
            self.net.send_action("lantern")
            self.ability_sent = now

    def _avoid(self, floor: int, now: float) -> set[tuple[int, int]]:
        """v11: door tiles of the rooms shut to us (the server would stop us there anyway)."""
        shut = [r for r, ends in self.shut.items() if ends > now]
        return self.house.door_tiles_of_rooms(shut, floor) if shut else set()

    def _plan_next_room(self, st: dict) -> None:
        here = st["room"]["id"]
        now = time.monotonic()
        rooms = [r for r in self.house.rooms if r != here and r != self.plan_room
                 and self.shut.get(r, 0.0) <= now]   # v11: skip rooms shut to us
        if not rooms:                                    # (only possible in a tiny building)
            rooms = [r for r in self.house.rooms if r != here] or list(self.house.rooms)
        same_floor = [r for r in rooms if self.house.rooms[r].floor == st["you"].get("floor", 0)]
        if same_floor and self.rng.random() < 0.7:  # mostly search this floor, sometimes change floors
            rooms = same_floor
        self.plan_room = self.rng.choice(rooms)
        spots = [s for s in self.house.spots if s.room_id == self.plan_room]
        self.rng.shuffle(spots)
        self.room_plan = spots[:3]  # 2 allowed + 1 extra to prove the server refuses it
        self.log.info("searching %s: %s", self.plan_room, [s.id for s in self.room_plan])

    # --- movement helpers ---------------------------------------------------------------
    def _plan_to(self, me: dict, pos: Point, floor: int, goals: list[Point]) -> list[Point]:
        """Path to ``goals`` on ``floor``; on another floor, to a landing of stairs going that way first."""
        here = me.get("floor", 0)
        avoid = self._avoid(here, time.monotonic())
        if floor == here:
            return bfs_path(self.house, here, pos, goals, avoid) or []
        step = 1 if floor > here else -1
        landings = [s.landing_point for s in self.house.stairs_between(here, here + step)]
        if not landings:
            return []
        if self.rng.random() < 0.4:  # sometimes the other staircase, not just the nearest one
            landings = [self.rng.choice(landings)]
        return bfs_path(self.house, here, pos, landings, avoid) or []

    def _take_stairs(self, now: float, pos: Point, floor: int, toward: int | None = None,
                     stairs_id: str | None = None) -> bool:
        """Send ACTION stairs if a staircase (going ``toward`` that floor, or ``stairs_id``) is in reach
        (at most once a second). False if none is."""
        stairs = None
        for s in self.house.stairs_on(floor):
            if stairs_id is not None and s.id != stairs_id:
                continue
            if toward is not None and (s.other_floor(floor) - floor) * (toward - floor) <= 0:
                continue
            if self.house.stairs_distance(s, *pos) <= config.INTERACT_RANGE:
                stairs = s
        if stairs is None:
            return False
        if now - self.stairs_sent > 1.0:  # the server answers ACK/NACK; STATE shows the climb
            self.log.info("taking %s", stairs.id)
            self.net.send_action("stairs", stairs.id)
            self.stairs_sent = now
        return True

    def _follow(self, now: float, pos: Point) -> tuple[float, float, float]:
        """Walk toward the next waypoint; re-plan if stuck for 1.5 s."""
        while self.path and math.dist(pos, self.path[0]) < ARRIVE_PX:
            self.path.pop(0)
        if not self.path:
            return 0.0, 0.0, 0.0
        if now - self.last_move > 1.5:
            self.path, self.last_move = [], now
            self.target_spot = None
            return 0.0, 0.0, 0.0
        tx, ty = self.path[0]
        aim = math.atan2(ty - pos[1], tx - pos[0])
        return math.cos(aim), math.sin(aim), aim

    def _wander(self, now: float) -> tuple[float, float, float]:
        stuck = now - self.last_move > 0.5
        if now >= self.next_turn or stuck:
            angle = self.rng.uniform(0, 2 * math.pi)
            self.wander_dir = (math.cos(angle), math.sin(angle))
            self.next_turn = now + self.rng.uniform(1, 3)
            self.last_move = now
        return self.wander_dir[0], self.wander_dir[1], math.atan2(self.wander_dir[1], self.wander_dir[0])


# A waypoint counts as reached within one tick of movement at the fastest speed (12 px at 240 px/s),
# so a fast bot can't overshoot it and jiggle back and forth around it.
ARRIVE_PX = max(6.0, config.MAX_SPEED * config.TICK_INTERVAL)


def _raise_interrupt(signum: int, frame: object) -> None:
    """Turn Ctrl+Break (Windows) into the same clean shutdown as Ctrl+C."""
    raise KeyboardInterrupt


def main() -> None:
    """Start N bots and run until Ctrl+C or --duration."""
    parser = argparse.ArgumentParser(description="Escape the Hunter bot swarm")
    parser.add_argument("--host", required=True, help="server IP (e.g. 192.168.0.105)")
    parser.add_argument("--port", type=int, default=config.DEFAULT_PORT)
    parser.add_argument("--count", "--bots", dest="count", type=int, default=5, help="number of bots")
    parser.add_argument("--chaos", action="store_true",
                        help="randomly drop and reconnect (RESUME) bots to test reliability")
    parser.add_argument("--prefix", default="Bot", help="bot name prefix (use different ones per swarm)")
    parser.add_argument("--room", type=int, default=None, help="join this room code (v9) instead of creating rooms")
    parser.add_argument("--rooms", type=int, default=1, help="without --room: split the bots over this many new rooms")
    parser.add_argument("--floors", default=None,
                        help="v10 building size the host bot picks: 3, or one per room like 1,2,3")
    parser.add_argument("--maps", default=None,
                        help="v12 map the host bot picks: maze, or one per room like house,maze")
    parser.add_argument("--hunters", default=None,
                        help="v16 Hunters per round the host bot picks (random mode): 2, or one per room like 1,2,3")
    parser.add_argument("--duration", type=float, default=0, help="seconds to run (0 = until Ctrl+C)")
    parser.add_argument("--hang-after", type=float, default=None,
                        help="bot 1 freezes after this many seconds (tests the server's 8 s timeout)")
    parser.add_argument("--log-file", default=None)
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    setup_logging(args.log_file, args.debug)
    log = get_logger("SWARM")
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _raise_interrupt)

    stop = threading.Event()
    groups = 1 if args.room is not None else max(1, args.rooms)
    slots = [RoomSlot(args.room) for _ in range(groups)]
    sizes = [int(f) for f in args.floors.split(",")] if args.floors else [None]
    maps = [m.strip() for m in args.maps.split(",")] if args.maps else [None]
    counts = [int(h) for h in args.hunters.split(",")] if args.hunters else [None]
    bots = [Bot(i + 1, args.host, args.port, args.prefix, stop, args.hang_after if i == 0 else None, args.chaos,
                slots[i % groups], creator=args.room is None and i < groups,
                floors=sizes[(i % groups) % len(sizes)], map_name=maps[(i % groups) % len(maps)],
                hunters=counts[(i % groups) % len(counts)])
            for i in range(args.count)]
    log.info("starting %d bots against %s:%d (%s)", args.count, args.host, args.port,
             f"room {args.room}" if args.room is not None else f"{groups} new room(s)")
    for bot in bots:
        bot.thread.start()
        time.sleep(0.1)  # stagger connections a little
    try:
        end = time.monotonic() + args.duration if args.duration > 0 else math.inf
        while time.monotonic() < end and any(b.thread.is_alive() for b in bots):
            time.sleep(0.2)
    except KeyboardInterrupt:
        log.info("Ctrl+C: stopping bots")
    stop.set()
    for bot in bots:
        bot.thread.join(timeout=2.0)
    log.info("all bots stopped (chaos outages: %d, reconnects: %d)", sum(b.outages for b in bots),
             sum(b.net.reconnects for b in bots))


if __name__ == "__main__":
    main()
