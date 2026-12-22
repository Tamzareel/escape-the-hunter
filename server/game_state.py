"""Authoritative game rules: lobby, rounds, roles, hiding, inspections, traps, catches.

No sockets in here. server/server.py calls these methods and sends whatever
they put in the *outbox* (LOBBY, ROUND_START, EVENT, ROUND_END messages).

Every method that depends on time takes ``now`` (a time.monotonic() value), so
the unit tests can drive the clock by hand. All public methods are thread-safe:
reader threads call set_ready / set_input / handle_action while the game-loop
thread calls step / snapshot_for.

Phases:  LOBBY -> COUNTDOWN (3 s) -> ROUND -> LOBBY ...
Roles:   NONE (lobby), HUNTER, SURVIVOR, SPECTATOR (caught)

Reconnect (M3): a player whose connection is lost during a ROUND keeps their slot
for RESUME_WINDOW seconds (``disconnect_player`` / ``resume_player``); everything
about them (role, position, hidden state, traps) is simply left untouched.

Floors (v5): every player, trap and noise has a ``floor`` (0 ground, 1 first).
Sight, catches, inspections, traps and breath checks only work on the same floor;
``ACTION stairs`` moves a player to the other floor after STAIRS_TIME.

v9: one GameState per room (server/server.py keeps them by room code); player ids come from the
server so they are unique across rooms, and the host starts the round (``start_game``).

v6: ``ACTION portal`` teleports a Survivor into a random free hiding spot after
PORTAL_TIME (20 s cooldown); the lobby settings (Hunter choice, round time) are
changed by the host (``set_lobby_settings``) or the admin console.

v16: 1-3 Hunters per round (``hunter_count``, chosen at random or by the host). Everything that
belongs to one Hunter lives on their Player (visit, room cooldowns, abilities, freeze); the rules loop
over ``self.hunters``. ``hunter`` / ``hunter_id`` / ``visit`` / ``room_cooldowns`` = the first Hunter.
"""
from __future__ import annotations

import logging
import math
import random
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from common import config
from common import maze_map
from common.house_map import HouseMap
from common.maps import build_map
from common.logger import get_logger
from common.props import spot_material
from server import visibility

log = get_logger("GAME")

LOBBY, COUNTDOWN, ROUND = "LOBBY", "COUNTDOWN", "ROUND"
NONE, HUNTER, SURVIVOR, SPECTATOR = "NONE", "HUNTER", "SURVIVOR", "SPECTATOR"
HUNTER_WINS, SURVIVORS_WIN, NO_WINNER = "HUNTER", "SURVIVORS", "NONE"  # ROUND_END winner values


class RoomLog(logging.LoggerAdapter):
    """The GAME logger with the room code in front of every line: ``[417] ROUND 1 START ...``."""

    def process(self, msg: Any, kwargs: Any) -> tuple[Any, Any]:
        code = self.extra.get("code") if self.extra else None
        return (f"[{code}] {msg}" if code is not None else msg), kwargs


BUSY_WHILE_CLIMBING = ("hide", "inspect", "trap", "lock", "stairs", "portal", "potion")  # "busy climbing"/"busy teleporting"


@dataclass
class Inspection:
    """An inspection in progress: resolves at ``ends_at``."""

    spot_id: str
    ends_at: float


@dataclass
class BreathCheck:
    """A 'hold your breath' mini-game for a hidden Survivor the Hunter is standing next to."""

    id: int
    started: float               # server time when the check began
    window: tuple[float, float]  # green zone, seconds after the client first sees the check
    deadline: float              # no valid answer by then = failed ("too slow")


@dataclass
class Climb:
    """A player on the stairs: arrives on ``to_floor`` at the staircase's landing at ``ends_at``."""

    stairs_id: str
    to_floor: int
    ends_at: float


@dataclass
class Fall:
    """v10: a Survivor lying in a hole. ``back`` = where they stood just before falling in."""

    hole_id: str
    since: float
    back: tuple[float, float]
    presses: int = 0
    last_press: float = -math.inf


@dataclass
class Teleport:
    """A Survivor stepping through a portal: appears hidden in ``spot_id`` (reserved) at ``ends_at``."""

    portal_id: str
    spot_id: str
    ends_at: float


@dataclass
class Player:
    """Server-side state of one connected player."""

    id: int
    name: str
    x: float
    y: float
    dx: float = 0.0              # latest movement direction from INPUT, length <= 1
    dy: float = 0.0
    aim: float = 0.0             # flashlight direction (radians), from INPUT.aim_angle
    ready: bool = False
    role: str = NONE
    alive: bool = True
    hidden_spot: str | None = None
    pre_hide_pos: tuple[float, float] | None = None
    traps_left: int = 0
    frozen_until: float = 0.0    # monotonic time; Hunter trap freeze
    inspecting: Inspection | None = None
    session_token: str = ""      # secret for RESUME (reconnect)
    connected: bool = True       # False while the slot is held after a lost connection
    disconnected_at: float = 0.0
    last_violation_log: float = -math.inf
    sneak: bool = False          # INPUT.sneak: half speed, silent footsteps (Survivors)
    next_step_at: float = 0.0    # when this player's next footstep noise is due
    bump_grace_until: float = 0.0  # v7: no bump noises until then (just hid / left a spot)
    bump_ready_at: float = 0.0   # v22: no bump (noise or Hunter alert) before this time (BUMP_NOISE_COOLDOWN)
    breath: BreathCheck | None = None  # running breath check (hidden Survivors only)
    next_breath_at: float = 0.0  # no new breath check before this time
    sense_until: float = 0.0     # Hunter ability timers (monotonic times)
    sense_ready_at: float = 0.0
    lantern_until: float = 0.0
    lantern_ready_at: float = 0.0
    locks_left: int = 0          # door locks left this round (Survivors)
    floor: int = 0               # v5: 0 = ground floor, 1 = first floor
    climbing: Climb | None = None  # v5: on the stairs right now
    teleport: Teleport | None = None  # v6: going through a portal right now
    portal_ready_at: float = 0.0  # v6: monotonic time when this player may use a portal again
    fall: Fall | None = None      # v10: lying in a hole right now
    fall_grace_until: float = 0.0  # v10: can't fall again before this (just climbed out)
    is_bot: bool = False          # v12: HELLO.bot (test bots are never warped)
    warp_room: str | None = None  # v12: last room (not doorway) this Survivor stood in
    potions_held: int = 0         # v12: potions carried
    potions_collected: int = 0    # v12: potions picked up this round (max POTIONS_PER_ROUND)
    visit: Visit | None = None    # v16: this Hunter's room visit (their own 2 inspections per room)
    room_cooldowns: dict[str, float] = field(default_factory=dict)  # v11/v16: rooms shut to this Hunter
    cooldown_room: str | None = None  # v11: last room (not door) this Hunter stood in
    unfreeze_pending: bool = False    # v16: send hunter_unfrozen when this Hunter's freeze ends
    view_log_key: tuple | None = None  # DEBUG HUNTER VIEW: last logged view of this Hunter
    torch: bool = True            # v17: INPUT.torch (L): the torch is on (it decides who sees whom)
    wall_scare: bool = False      # v18: a Hunter is right behind the wall (logged WALL HEARTBEAT ON/off)

    @property
    def hidden(self) -> bool:
        """True while inside a hiding spot."""
        return self.hidden_spot is not None

    def reset_abilities(self) -> None:
        """New Hunter: both abilities ready, none running."""
        self.sense_until = self.sense_ready_at = self.lantern_until = self.lantern_ready_at = 0.0

    def public_view(self, house: HouseMap, now: float = 0.0) -> dict[str, Any]:
        """The fields other clients may see about this player in STATE."""
        view = {"id": self.id, "name": self.name, "x": round(self.x, 1), "y": round(self.y, 1),
                "floor": self.floor, "room": house.room_at(self.floor, self.x, self.y),
                "role": self.role, "hidden": self.hidden,
                "connected": self.connected}
        view["aim"] = round(self.aim, 3)      # v17: everyone's torch beam is drawn by whoever sees them
        view["torch"] = self.torch
        if self.role == HUNTER:
            view["lantern"] = now < self.lantern_until  # others draw the wider beam
        if self.teleport is not None:
            view["teleporting"] = True  # whoever sees them draws the portal effect (never the destination)
        if self.fall is not None:
            view["fallen"] = True       # v10: whoever sees them sees them in the hole
        return view


@dataclass
class Trap:
    """A trap placed by a Survivor. Its position is never sent to the Hunter."""

    id: int
    owner_id: int
    x: float
    y: float
    floor: int = 0


@dataclass
class Noise:
    """A short sound in the world (footstep, ...). Who made it is never sent to clients."""

    id: int
    floor: int
    x: float
    y: float
    kind: str                    # "step", "breath", "door", "portal"; v7: "bump", "rattle", "stairs"
    range: float                 # how far it carries through walls (px); 0 = silent
    source_id: int
    source_role: str
    created: float
    material: str | None = None  # v7, bump only: what was bumped (bone, wood, glass...)
    loud: bool | None = None     # v7, bump only: moving normally (True) or sneaking (False)


@dataclass
class Potion:
    """v12: a glowing potion bottle lying on The Maze (public, like a portal)."""

    id: int
    x: float
    y: float


@dataclass
class Visit:
    """The Hunter's current room visit and its inspection budget."""

    room_id: str | None
    inspections_left: int = config.INSPECTIONS_PER_VISIT
    inspected: list[str] = field(default_factory=list)


@dataclass
class RoundStats:
    """Numbers reported in ROUND_END."""

    catches: int = 0
    caught: list[str] = field(default_factory=list)
    traps_placed: int = 0
    traps_triggered: int = 0
    inspections: int = 0
    teleports: int = 0


@dataclass
class Outgoing:
    """A message the server must send: ``to`` = list of player ids, or None for everyone."""

    msg_type: str
    data: dict[str, Any]
    to: list[int] | None = None


class GameState:
    """All players, the house and the round state machine."""

    def __init__(self, house: HouseMap | None = None, round_duration: float = config.ROUND_DURATION,
                 head_start: float = config.HEAD_START, rng: random.Random | None = None,
                 code: int | None = None, next_id: Callable[[], int] | None = None) -> None:
        self.code = code                          # v9: room code (None in unit tests)
        self.room_name = ""                       # v20: the room's name (LOBBY.room_name), set by the server
        self.log = RoomLog(log, {"code": code})
        self._id_source = next_id                 # v9: server-wide ids (unique across rooms)
        self.house = house or HouseMap()
        self.map_name = self.house.map_id                 # v12: "house" or "maze" (LOBBY.settings.map)
        self.settings_floors = self.house.floors if self.map_name == config.MAP_HOUSE else config.DEFAULT_FLOORS
        self.map_seed = self.house.seed if self.map_name == config.MAP_MAZE else 0
        self.potions: dict[int, Potion] = {}              # v12: potions lying on The Maze this round
        self._next_potion_id = 1
        self.round_duration = round_duration
        self.head_start = head_start
        self.settings_duration = round_duration  # v6 lobby setting: the next round's duration (s)
        self.rng = rng or random.Random()
        self.players: dict[int, Player] = {}
        self.traps: dict[int, Trap] = {}
        self.noises: list[Noise] = []
        self._next_noise_id = 1
        self._rattled: dict[str, float] = {}             # v7: door id -> last rattle time
        self._next_breath_id = 1
        self.locks: dict[str, float] = {}                 # door id -> unlock time
        self._door_occupants: dict[str, set[int]] = {}   # who stood in each doorway last tick
        self._last_creak: dict[str, float] = {}
        self._block_logged: dict[tuple[int, str], float] = {}  # v11: (hunter id, door id) -> last ROOM BLOCKED log
        self.phase = LOBBY
        self.tick = 0
        self.round_no = 0
        self.hunter_ids: list[int] = []            # v16: this round's Hunters, in pick order
        self.round_hunter_names: dict[int, str] = {}   # v16: id -> name of every Hunter this round (ROUND_END)
        self.last_hunter_names: set[str] = set()   # names are unique; survives a rejoin with a new id
        self.hunter_rounds: dict[str, int] = {}    # v16: name -> rounds played as Hunter (random rotation)
        self.hunter_count = config.DEFAULT_HUNTERS     # v16 lobby setting: Hunters per round (1-3)
        self.hunter_mode = config.HUNTER_MODE_RANDOM   # v16 lobby setting: "random" or "host"
        self.hunter_picks: list[int] = []          # v16: player ids the host picked ("host" mode)
        self.countdown_ends = 0.0
        self.release_at = 0.0          # end of head start
        self.round_ends = 0.0          # release_at + round_duration
        self.round_started = 0.0
        self.stats = RoundStats()
        self._next_id = 1
        self.survivors_total = 0                  # v9: Survivors at round start (STATE.survivors)
        self._next_trap_id = 1
        self._outbox: list[Outgoing] = []
        self._lock = threading.RLock()
        self._spawns = self.house.spawn_points()
        if not self.map_seed:
            self.map_seed = self.rng.randrange(1, 1_000_000)  # v12: the next maze (used if the host picks it)

    # ======================================================================= helpers
    @property
    def floors(self) -> int:
        """v10: the building size setting (1-3 floors) of the Haunted House (v12: kept while The Maze is picked)."""
        return self.settings_floors

    def set_floors(self, floors: int, by: str, now: float) -> None:
        """v10: rebuild the house with ``floors`` floors (LOBBY/COUNTDOWN only) and put everyone back
        on the ground-floor spawn area, so nobody is left on a floor or staircase that is gone.
        v12: on The Maze the size is only stored for the house."""
        self.settings_floors = floors
        self.log.info("BUILDING by %s: %d floor%s", by, floors, "s" if floors > 1 else "")
        if self.map_name == config.MAP_HOUSE:
            self._rebuild_map()
        self._settings_changed(now)

    def set_map(self, map_name: str, by: str, now: float) -> None:
        """v12: switch this room to the Haunted House or The Maze (LOBBY/COUNTDOWN only)."""
        self.map_name = map_name
        self.log.info("MAP by %s: %s%s", by, map_name,
                      f" (seed {self.map_seed})" if map_name == config.MAP_MAZE else "")
        self._rebuild_map()
        self._settings_changed(now)

    def _rebuild_map(self) -> None:
        """Build the room's map from the settings and put everyone back on its spawn area."""
        self.house = build_map(self.map_name, self.settings_floors, self.map_seed)
        self._spawns = self.house.spawn_points()
        for p in self.players.values():
            p.floor, p.climbing, p.fall, p.teleport = 0, None, None, None
            p.dx = p.dy = 0.0
            p.x, p.y = -1e6, -1e6           # off the map while the spawns are handed out
        for p in self.players.values():
            p.x, p.y = self._pick_spawn()

    def _next_maze(self) -> None:
        """v12: pick the seed of the next maze and build it in the background (warms the cache), so
        swapping it in at round end costs the game loop almost nothing."""
        self._upcoming_seed = self.rng.randrange(1, 1_000_000)
        if self.map_name == config.MAP_MAZE:
            threading.Thread(target=maze_map.generate, args=(self._upcoming_seed,), name="maze-gen",
                             daemon=True).start()

    def _emit(self, msg_type: str, data: dict[str, Any], to: list[int] | None = None) -> None:
        self._outbox.append(Outgoing(msg_type, data, to))

    def _event(self, kind: str, to: list[int] | None = None, **fields: Any) -> None:
        self._emit("EVENT", {"kind": kind, **fields}, to)

    def drain_outbox(self) -> list[Outgoing]:
        """Messages produced since the last call (the server sends them)."""
        with self._lock:
            out, self._outbox = self._outbox, []
            return out

    @property
    def hunters(self) -> list[Player]:
        """v16: this round's Hunters in pick order (a disconnected one with a held slot included)."""
        return [self.players[i] for i in self.hunter_ids if i in self.players]

    @property
    def hunter(self) -> Player | None:
        """The first Hunter, if a round is running (spectators ride along with them)."""
        hunters = self.hunters
        return hunters[0] if hunters else None

    @property
    def hunter_id(self) -> int | None:
        """Id of the first Hunter (None outside a round)."""
        h = self.hunter
        return h.id if h is not None else None

    @property
    def visit(self) -> Visit:
        """The first Hunter's room visit (each Hunter has their own: ``Player.visit``)."""
        h = self.hunter
        return h.visit if h is not None and h.visit is not None else Visit(None)

    @property
    def room_cooldowns(self) -> dict[str, float]:
        """The first Hunter's shut rooms (each Hunter has their own: ``Player.room_cooldowns``)."""
        h = self.hunter
        return h.room_cooldowns if h is not None else {}

    def survivors_alive(self) -> list[Player]:
        """Survivors not yet caught (hidden ones count as alive)."""
        return [p for p in self.players.values() if p.role == SURVIVOR and p.alive]

    def in_head_start(self, now: float) -> bool:
        """True during the first ``head_start`` seconds of a round."""
        return self.phase == ROUND and now < self.release_at

    def hunter_can_act(self, now: float, h: Player | None = None) -> bool:
        """Hunter ``h`` (default: the first) connected, released, not trap-frozen (inspecting still counts
        as able to catch)."""
        h = h if h is not None else self.hunter
        return (h is not None and h.role == HUNTER and h.connected and self.phase == ROUND
                and not self.in_head_start(now) and now >= h.frozen_until)

    def hunter_cone(self, now: float, h: Player | None = None) -> float:
        """Half-angle (radians) of Hunter ``h``'s flashlight (default: the first): wider while their Lantern burns."""
        h = h if h is not None else self.hunter
        angle = config.LANTERN_ANGLE if h is not None and now < h.lantern_until else config.FLASHLIGHT_ANGLE
        return math.radians(angle / 2)

    def find_by_token(self, token: str) -> Player | None:
        """The player owning a session token (connected or with a held slot)."""
        with self._lock:
            if not token:
                return None
            return next((p for p in self.players.values()
                         if secrets.compare_digest(p.session_token, token)), None)

    def names(self) -> list[str]:
        """Every player's name (connected or with a held slot)."""
        with self._lock:
            return [p.name for p in self.players.values()]

    def find_by_name(self, name: str) -> Player | None:
        """Case-insensitive name lookup."""
        with self._lock:
            return next((p for p in self.players.values() if p.name.lower() == name.lower()), None)

    def _spectator_ids(self) -> list[int]:
        return [p.id for p in self.players.values() if p.role == SPECTATOR]

    def _pick_spawn(self) -> tuple[float, float]:
        """Spawn point farthest from every existing player."""
        def nearest(pt: tuple[float, float]) -> float:
            return min((math.dist(pt, (o.x, o.y)) for o in self.players.values() if o.floor == 0),
                       default=math.inf)
        return max(self._spawns, key=nearest)

    # ======================================================================= players
    def add_player(self, name: str, now: float | None = None, bot: bool = False) -> Player:
        """New player: in the lobby, or a SPECTATOR if a round is running. ``bot``: HELLO.bot (v12)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            x, y = self._pick_spawn()
            if self._id_source is not None:
                pid = self._id_source()
            else:
                pid, self._next_id = self._next_id, self._next_id + 1
            player = Player(pid, name, x, y, session_token=secrets.token_hex(8), is_bot=bot)
            if self.phase == ROUND:
                player.role, player.alive = SPECTATOR, False
                self.log.info("SPECTATOR %s joined during round %d", name, self.round_no)
            self.players[player.id] = player
            if self.phase == COUNTDOWN:
                self._cancel_countdown(f"{name} joined")
            self._emit_lobby()
            return player

    def remove_player(self, player_id: int, now: float | None = None, reason: str = "left") -> None:
        """Player left for good: tell everyone, re-check the round (Hunter leaving ends it)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            player = self.players.pop(player_id, None)
            if player is None:
                return
            self.log.info("REMOVED %s: %s", player.name, reason)
            if player.id in self.hunter_picks:   # v16: a picked player left: the host must pick again
                self.hunter_picks.remove(player.id)
                self.log.info("SETTINGS picks=%s (%s left)", self.picked_names(), player.name)
            self._event("leave", player_id=player.id, name=player.name, reason=reason)
            if self.phase == COUNTDOWN:
                self._cancel_countdown(f"{player.name} left")
            elif self.phase == ROUND:
                if player.role == HUNTER and len(self.hunter_ids) > 1:   # v16: the other Hunters go on
                    self.hunter_ids.remove(player.id)
                    self.log.info("HUNTER LEFT %s: round %d goes on with %s", player.name, self.round_no,
                                  [h.name for h in self.hunters])
                elif player.role == HUNTER:
                    self.log.info("HUNTER LEFT %s: ending round %d", player.name, self.round_no)
                    self._end_round(SURVIVORS_WIN, "hunter left", now)
                elif player.role == SURVIVOR and player.alive:
                    self.log.info("SURVIVOR LEFT %s mid-round (%d still free)", player.name,
                                  len(self.survivors_alive()))
                    if not self.survivors_alive() and reason != "slot expired":
                        self._end_round(HUNTER_WINS, "survivors left", now)   # they left; nobody was caught
                    else:
                        self._check_win(now)
            self._emit_lobby()

    # ======================================================================= reconnect
    def disconnect_player(self, player_id: int, now: float | None = None, reason: str = "connection lost") -> bool:
        """Connection lost without BYE. During a round the slot is held (True); otherwise removed."""
        now = time.monotonic() if now is None else now
        with self._lock:
            player = self.players.get(player_id)
            if player is None:
                return False
            if self.phase != ROUND or player.role not in (HUNTER, SURVIVOR) or not player.alive:
                self.remove_player(player_id, now, reason)
                return False
            player.connected = False
            player.disconnected_at = now
            player.dx = player.dy = 0.0
            if player.breath is not None:  # can't answer while offline: cancel, no noise
                self.log.info("BREATH CHECK #%d for %s cancelled: connection lost", player.breath.id, player.name)
                player.breath = None
            self.log.info("SLOT HELD %s (%s, %s%s) for %.0f s: %s", player.name, player.role,
                          f"hidden in {player.hidden_spot}" if player.hidden else "visible",
                          f", {player.traps_left} traps" if player.role == SURVIVOR else "",
                          config.RESUME_WINDOW, reason)
            self._event("player_disconnected", to=self._ids_except(player.id), player_id=player.id,
                        name=player.name, resume_window=config.RESUME_WINDOW)
            return True

    def resume_player(self, player_id: int, now: float | None = None) -> Player | None:
        """RESUME succeeded: the held slot is live again, nothing else changes."""
        now = time.monotonic() if now is None else now
        with self._lock:
            player = self.players.get(player_id)
            if player is None:
                return None
            was_gone = not player.connected
            player.connected = True
            gone_for = now - player.disconnected_at if was_gone else 0.0
            self.log.info("RESUMED %s after %.1f s: role=%s pos=(%.0f, %.0f) floor=%d hidden=%s traps_left=%d",
                          player.name, gone_for, player.role, player.x, player.y, player.floor,
                          player.hidden_spot, player.traps_left)
            self._event("reconnect", to=self._ids_except(player.id), player_id=player.id, name=player.name)
            if player.role == HUNTER and self.phase == ROUND:
                self._send_room_cooldowns(player, now)  # v11: the new connection needs the list again
            return player

    def _ids_except(self, player_id: int) -> list[int]:
        return [p.id for p in self.players.values() if p.id != player_id]

    def _expire_slots(self, now: float) -> bool:
        """Remove players whose slot was held longer than RESUME_WINDOW. True if the round ended."""
        for p in [p for p in self.players.values() if not p.connected]:
            if now - p.disconnected_at < config.RESUME_WINDOW:
                continue
            if p.id in self.hunter_ids:
                return self._hunter_gone(p, now)
            self.remove_player(p.id, now, "slot expired")
            if self.phase != ROUND:
                return True
        return False

    def _hunter_gone(self, hunter: Player, now: float) -> bool:
        """A Hunter disconnected > 30 s: a Survivor takes over if 3+ players remain (and 2+ free Survivors);
        else the round goes on with the other Hunters (v16); with none left it ends."""
        others = [p for p in self.players.values() if p is not hunter and p.connected]
        candidates = [p for p in self.survivors_alive() if p.connected]
        self.log.info("HUNTER GONE %s for %.0f s (%d connected players remain)", hunter.name,
                      now - hunter.disconnected_at, len(others))
        if len(others) >= 3 and len(candidates) >= 2:  # someone must still be left to hunt
            new = self.rng.choice(sorted(candidates, key=lambda p: p.id))
            self.players.pop(hunter.id, None)
            self._event("leave", player_id=hunter.id, name=hunter.name, reason="slot expired")
            if new.hidden:
                self._unhide(new)
            new.climbing = None
            new.teleport = None
            new.fall = None
            self._make_hunter(new)      # v11: their own visit and every room open
            self.hunter_ids[self.hunter_ids.index(hunter.id)] = new.id
            self.round_hunter_names[new.id] = new.name
            self.survivors_total = max(0, self.survivors_total - 1)  # one Survivor became a Hunter
            self.log.info("HUNTER REPLACED %s -> %s", hunter.name, new.name)
            self._event("hunter_replaced", old_hunter_id=hunter.id, old_hunter_name=hunter.name,
                        hunter_id=new.id, hunter_name=new.name)
            self._send_room_cooldowns(new, now)
            return False
        self.players.pop(hunter.id, None)
        self._event("leave", player_id=hunter.id, name=hunter.name, reason="slot expired")
        if len(self.hunter_ids) > 1:        # v16: the other Hunters carry on
            self.hunter_ids.remove(hunter.id)
            self.log.info("HUNTER DROPPED %s: round %d goes on with %s", hunter.name, self.round_no,
                          [h.name for h in self.hunters])
            return False
        self._end_round(SURVIVORS_WIN, "hunter disconnected", now)
        return True

    # ======================================================================= admin
    def force_start(self, now: float | None = None) -> str:
        """Admin /start: start a round now, ready or not."""
        now = time.monotonic() if now is None else now
        with self._lock:
            if self.phase == ROUND:
                return "a round is already running"
            if len(self.players) < config.MIN_PLAYERS:
                return f"need at least {config.MIN_PLAYERS} players"
            if len(self.players) < self.hunter_count + 1:
                return f"{self.hunter_count} Hunters need at least {self.hunter_count + 1} players"
            self.log.info("ADMIN forced round start")
            self._start_round(now, forced=True)
            names = ", ".join(h.name for h in self.hunters) or "?"
            return f"round {self.round_no} started, hunter{'s' if len(self.hunters) > 1 else ''} {names}"

    def force_end(self, now: float | None = None) -> str:
        """Admin /end: end the current round with no winner."""
        now = time.monotonic() if now is None else now
        with self._lock:
            if self.phase != ROUND:
                return "no round running"
            self._end_round(NO_WINNER, "ended by admin", now)
            return "round ended"

    def set_next_hunter(self, value: str, now: float | None = None) -> str:
        """Admin /sethunter <name[,name...]|random> (v16): random mode, or "host" mode with these players
        picked (the Hunter count becomes the number of names). Same rules as the host's lobby setting."""
        now = time.monotonic() if now is None else now
        with self._lock:
            note = " (applies to the next round)" if self.phase == ROUND else ""
            if value.strip().lower() == config.RANDOM_HUNTER:
                self.hunter_mode, self.hunter_picks = config.HUNTER_MODE_RANDOM, []
                self.log.info("ADMIN hunters = %d random", self.hunter_count)
                self._settings_changed(now)
                return ("the next Hunter will be random" if self.hunter_count == 1 else
                        f"the next {self.hunter_count} Hunters will be random") + note
            names = [n.strip() for n in value.split(",") if n.strip()]
            picked: list[Player] = []
            for name in names:
                player = self.find_by_name(name)
                if player is None:
                    return f"no player named {name!r}"
                if player in picked:
                    return f"{player.name} is listed twice"
                picked.append(player)
            if not config.MIN_HUNTERS <= len(picked) <= config.MAX_HUNTERS:
                return "usage: /sethunter [code] <name[,name...]|random> (1-3 names)"
            if len(picked) >= len(self.players):
                return "at least one player must be left as a Survivor"
            self.hunter_mode, self.hunter_count = config.HUNTER_MODE_HOST, len(picked)
            self.hunter_picks = [p.id for p in picked]
            self.log.info("ADMIN hunters = %d host %s", self.hunter_count, self.picked_names())
            self._settings_changed(now)
            who = ", ".join(p.name for p in picked)
            return f"{who} will be the next Hunter{'s' if len(picked) > 1 else ''}{note}"

    def admin_set_hunters(self, value: str, now: float | None = None) -> str:
        """Admin /sethunters <1-3> (v16): how many Hunters the next round has (like the host's row)."""
        now = time.monotonic() if now is None else now
        try:
            count = int(value)
        except ValueError:
            return "usage: /sethunters [code] <1-3>"
        if not config.MIN_HUNTERS <= count <= config.MAX_HUNTERS:
            return "a round has 1-3 Hunters"
        with self._lock:
            if count > self.hunter_count and count >= len(self.players):
                return f"{count} Hunters need at least {count + 1} players"
            self.hunter_count = count
            self.hunter_picks = self.hunter_picks[:count]
            self.log.info("ADMIN hunters = %d %s %s", count, self.hunter_mode, self.picked_names())
            self._settings_changed(now)
            note = " (applies to the next round)" if self.phase == ROUND else ""
            return f"{count} Hunter{'s' if count > 1 else ''} per round{note}"

    def set_round_minutes(self, minutes: str, now: float | None = None) -> str:
        """Admin /settime <minutes>: the round time of the next round (1-15 whole minutes)."""
        now = time.monotonic() if now is None else now
        try:
            value = int(minutes)
        except ValueError:
            return "usage: /settime <minutes> (1-15)"
        seconds = value * 60
        if not config.MIN_ROUND_SECONDS <= seconds <= config.MAX_ROUND_SECONDS:
            return "round time must be 1-15 minutes"
        with self._lock:
            self.settings_duration = float(seconds)
            self.log.info("ADMIN round time = %d s", seconds)
            self._settings_changed(now)
            note = " (applies to the next round)" if self.phase == ROUND else ""
            return f"round time {value} min{note}"

    def admin_set_floors(self, value: str, now: float | None = None) -> str:
        """Admin /setfloors <1-3>: the building size (lobby only, like the host's Building row)."""
        now = time.monotonic() if now is None else now
        try:
            floors = int(value)
        except ValueError:
            return "usage: /setfloors <1-3>"
        if not config.MIN_FLOORS <= floors <= config.MAX_FLOORS:
            return "the building has 1-3 floors"
        with self._lock:
            if self.phase == ROUND:
                return "not during a round (the house can't change under the players)"
            if floors != self.floors:
                self.set_floors(floors, "admin", now)
            return f"building: {floors} floor{'s' if floors > 1 else ''}"

    def admin_set_map(self, value: str, now: float | None = None) -> str:
        """Admin /setmap house|maze (v12, lobby only, like the host's Map row)."""
        now = time.monotonic() if now is None else now
        value = value.strip().lower()
        if value not in config.MAPS:
            return "usage: /setmap [code] house|maze"
        with self._lock:
            if self.phase == ROUND:
                return "not during a round (the map can't change under the players)"
            if value != self.map_name:
                self.set_map(value, "admin", now)
            return f"map: {config.MAP_NAMES[value]}"

    # ======================================================================= lobby settings (v6)
    @property
    def host_id(self) -> int | None:
        """The host: the connected player who joined first (ids only grow, so the lowest id)."""
        connected = [p.id for p in self.players.values() if p.connected]
        return min(connected) if connected else None

    def picked_names(self) -> list[str]:
        """v16: names of the players the host picked as Hunters (pick order; [] in "random" mode)."""
        return [self.players[i].name for i in self.hunter_picks if i in self.players]

    def settings_view(self) -> dict[str, Any]:
        """LOBBY.settings: the Hunter choice (v16: count, mode, picks), the round time, building and map."""
        return {"hunter_count": self.hunter_count, "hunter_mode": self.hunter_mode,
                "hunters": self.picked_names(),
                "duration_s": int(self.settings_duration), "floors": self.floors,
                "map": self.map_name, "map_seed": self.map_seed}

    def _check_hunter_settings(self, data: dict[str, Any]) -> tuple[str | None, int, str, list[int]]:
        """v16: validate the optional hunter_count / hunter_mode / hunters of a LOBBY_SETTINGS.
        Returns (NACK reason or None, count, mode, picked ids) without changing anything."""
        count = data.get("hunter_count", self.hunter_count)
        mode = data.get("hunter_mode", self.hunter_mode)
        names = data.get("hunters")
        if type(count) is not int or not config.MIN_HUNTERS <= count <= config.MAX_HUNTERS:
            return "bad hunter count", 0, "", []
        if not isinstance(mode, str) or mode not in config.HUNTER_MODES:
            return "bad hunter mode", 0, "", []
        if count > self.hunter_count and count >= len(self.players):
            return "not enough players", 0, "", []   # raising it must leave at least one Survivor
        if names is None:
            picks = list(self.hunter_picks)
        else:
            if not isinstance(names, list) or not all(isinstance(n, str) for n in names) or \
                    len({n.lower() for n in names}) != len(names) or len(names) > count:
                return "bad hunters", 0, "", []
            picks = []
            for name in names:
                player = self.find_by_name(name)
                if player is None:
                    return "unknown player", 0, "", []
                picks.append(player.id)
        if mode == config.HUNTER_MODE_RANDOM:
            picks = []          # the server picks: no names to show
        return None, count, mode, picks[:count]

    def set_lobby_settings(self, player_id: int, data: dict[str, Any], now: float | None = None) -> tuple[bool, str]:
        """LOBBY_SETTINGS from a client: (True, detail) for ACK or (False, reason) for NACK."""
        now = time.monotonic() if now is None else now
        duration, floors = data.get("duration_s"), data.get("floors")
        map_name = data.get("map")
        with self._lock:
            player = self.players.get(player_id)
            if player is None:
                return False, "unknown player"
            hunter_reason, count, mode, picks = self._check_hunter_settings(data)
            if isinstance(duration, bool) or \
                    not isinstance(duration, (int, float)) or not math.isfinite(duration):
                reason = "invalid action"
            elif player_id != self.host_id:
                reason = "not host"
            elif self.phase == ROUND:
                reason = "round in progress"
            elif duration != int(duration) or \
                    not config.MIN_ROUND_SECONDS <= duration <= config.MAX_ROUND_SECONDS:
                reason = "bad duration"
            elif floors is not None and (type(floors) is not int or
                                         not config.MIN_FLOORS <= floors <= config.MAX_FLOORS):
                reason = "bad floors"
            elif map_name is not None and map_name not in config.MAPS:
                reason = "bad map"
            elif hunter_reason is not None:
                reason = hunter_reason
            else:
                self.hunter_count, self.hunter_mode, self.hunter_picks = count, mode, picks
                self.settings_duration = float(int(duration))
                self.log.info("SETTINGS by %s: hunters=%d %s %s, duration=%d s", player.name, count, mode,
                              self.picked_names(), int(duration))
                if map_name is not None and map_name != self.map_name:
                    if floors is not None:
                        self.settings_floors = floors
                    self.set_map(map_name, player.name, now)   # also tells everyone
                elif floors is not None and floors != self.floors:
                    self.set_floors(floors, player.name, now)
                else:
                    self._settings_changed(now)
                picked = f" {', '.join(self.picked_names())}" if self.hunter_picks else ""
                return True, (f"{count} hunter{'s' if count > 1 else ''} {mode}{picked}, {int(duration)} s, "
                              f"{self.floors} floor{'s' if self.floors > 1 else ''}, "
                              f"{config.MAP_NAMES[self.map_name]}")
            self.log.info("SETTINGS REFUSED from %s (%s): %s", player.name, data, reason)
            return False, reason

    def _settings_changed(self, now: float) -> None:
        """Tell everyone; a running countdown starts again so nobody starts on settings they didn't see."""
        if self.phase == COUNTDOWN and self._hunter_refusal() is not None:
            self._cancel_countdown(f"settings changed: {self._hunter_refusal()}")   # v16
        elif self.phase == COUNTDOWN:
            self.countdown_ends = now + config.COUNTDOWN_SECONDS
            self.log.info("COUNTDOWN restarted: settings changed")
        if self.phase != ROUND:
            self._emit_lobby(now)

    # ======================================================================= lobby
    def set_ready(self, player_id: int, ready: bool, now: float | None = None) -> bool:
        """READY toggle (v9: it never starts the round by itself; un-readying cancels a countdown).
        False if not allowed now."""
        now = time.monotonic() if now is None else now
        with self._lock:
            player = self.players.get(player_id)
            if player is None or self.phase == ROUND:
                return False
            player.ready = bool(ready)
            self.log.info("READY %s = %s", player.name, player.ready)
            if self.phase == COUNTDOWN and not player.ready:
                self._cancel_countdown(f"{player.name} not ready")
            self._emit_lobby(now)
            return True

    def start_refusal(self, player_id: int | None) -> str | None:
        """Why START from ``player_id`` would be refused right now (None = it would be accepted).
        The order is the one in PROTOCOL.md "Starting a round"."""
        if player_id is None or player_id != self.host_id:
            return "not host"
        if self.phase == ROUND:
            return "round in progress"
        if self.phase == COUNTDOWN:
            return "already starting"
        if len(self.players) < config.MIN_PLAYERS:
            return f"need {config.MIN_PLAYERS} players"
        hunters = self._hunter_refusal()
        if hunters is not None:
            return hunters
        if not all(p.ready for p in self.players.values()):
            return "not everyone ready"
        return None

    def _hunter_refusal(self) -> str | None:
        """v16: why the Hunter settings don't allow a round right now (None = fine)."""
        if len(self.players) < self.hunter_count + 1:
            return "not enough players"      # at least one Survivor must be left
        if self.hunter_mode == config.HUNTER_MODE_HOST and len(self.hunter_picks) != self.hunter_count:
            return "pick hunters"
        return None

    def start_blocker(self) -> str | None:
        """v16 LOBBY.start_blocker: why the host can't start yet, in words for the lobby screen."""
        reason = self.start_refusal(self.host_id)
        n = self.hunter_count
        texts = {"not host": "Waiting for a host", "round in progress": "Round in progress",
                 "already starting": None, f"need {config.MIN_PLAYERS} players":
                 f"Need at least {config.MIN_PLAYERS} players",
                 "not enough players": f"{n} Hunter{'s' if n > 1 else ''} need{'' if n > 1 else 's'} "
                                       f"at least {n + 1} players",
                 "pick hunters": f"Host: pick {n} Hunter{'s' if n > 1 else ''} ({len(self.hunter_picks)} picked)",
                 "not everyone ready": "Waiting for everyone to be ready"}
        return texts.get(reason, reason) if reason is not None else None

    def start_game(self, player_id: int, now: float | None = None) -> tuple[bool, str]:
        """START from the host (v9): (True, detail) for ACK, (False, reason) for NACK."""
        now = time.monotonic() if now is None else now
        with self._lock:
            player = self.players.get(player_id)
            if player is None:
                return False, "unknown player"
            reason = self.start_refusal(player_id)
            if reason is not None:
                self.log.info("START REFUSED from %s: %s", player.name, reason)
                return False, reason
            self.phase = COUNTDOWN
            self.countdown_ends = now + config.COUNTDOWN_SECONDS
            self.log.info("START by %s: round %d in %.0f s (%d players)", player.name, self.round_no + 1,
                          config.COUNTDOWN_SECONDS, len(self.players))
            self._emit_lobby(now)
            return True, f"countdown {config.COUNTDOWN_SECONDS:.0f} s"

    def _cancel_countdown(self, reason: str) -> None:
        self.phase = LOBBY
        self.log.info("COUNTDOWN cancelled: %s", reason)

    def _emit_lobby(self, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        countdown = round(max(0.0, self.countdown_ends - now), 2) if self.phase == COUNTDOWN else None
        self._emit("LOBBY", {
            "players": [{"id": p.id, "name": p.name, "ready": p.ready} for p in self.players.values()],
            "countdown": countdown, "min_players": config.MIN_PLAYERS, "round": self.round_no,
            "host_id": self.host_id, "settings": self.settings_view(),
            "room_code": self.code, "room_name": self.room_name, "can_start": self.start_refusal(self.host_id) is None,
            "start_blocker": self.start_blocker()})

    # ======================================================================= rounds
    def pick_hunters(self) -> list[Player]:
        """v16: this round's ``hunter_count`` Hunters. "host" mode: the picked players. "random" (and an
        admin /start with missing picks): players who weren't Hunters last round first, then those with
        the fewest Hunter rounds, ties at random, so the role rotates."""
        picked = [self.players[i] for i in self.hunter_picks if i in self.players]
        if self.hunter_mode != config.HUNTER_MODE_HOST:
            picked = []
        pool = [p for p in sorted(self.players.values(), key=lambda p: p.id) if p not in picked]
        self.rng.shuffle(pool)
        pool.sort(key=lambda p: (p.name in self.last_hunter_names, self.hunter_rounds.get(p.name, 0)))
        want = min(self.hunter_count, len(self.players) - 1)
        return (picked + pool)[:max(1, want)]

    def _make_hunter(self, h: Player) -> None:
        """Turn ``h`` into a Hunter: no traps or locks, abilities ready, not frozen, their own visit
        (where they stand) and every room open to them."""
        h.role, h.traps_left, h.locks_left = HUNTER, 0, 0
        h.frozen_until, h.inspecting, h.unfreeze_pending = 0.0, None, False
        h.reset_abilities()
        h.visit = Visit(self.house.room_at(h.floor, h.x, h.y))
        h.cooldown_room = h.visit.room_id
        h.room_cooldowns = {}
        h.view_log_key = None
        for trap_id in [t.id for t in self.traps.values() if t.owner_id == h.id]:
            del self.traps[trap_id]  # a Hunter never knows about traps, not even old own ones

    def _start_round(self, now: float, forced: bool = False) -> None:
        refusal = "not enough players" if len(self.players) < config.MIN_PLAYERS else \
            None if forced else self._hunter_refusal()
        if refusal is not None:
            self._cancel_countdown(refusal)
            self._emit_lobby(now)
            return
        hunters = self.pick_hunters()
        self.round_duration = self.settings_duration
        self.phase = ROUND
        self.round_no += 1
        self.hunter_ids = [h.id for h in hunters]
        self.round_hunter_names = {h.id: h.name for h in hunters}
        self.round_started = now
        self.release_at = now + self.head_start
        self.round_ends = self.release_at + self.round_duration
        self.traps.clear()
        self.noises.clear()
        self._clear_doors()
        self.stats = RoundStats()
        for p in self.players.values():
            p.ready, p.alive, p.inspecting, p.frozen_until = False, True, None, 0.0
            p.dx = p.dy = 0.0
            p.breath, p.next_breath_at = None, 0.0
            p.climbing = None
            p.teleport, p.portal_ready_at = None, 0.0
            p.fall, p.fall_grace_until = None, 0.0
            p.potions_held = p.potions_collected = 0
            p.torch = True               # v17: every round starts with the torch on
            p.reset_abilities()
            p.role, p.visit, p.room_cooldowns, p.unfreeze_pending = SURVIVOR, None, {}, False
            p.traps_left = config.TRAPS_PER_SURVIVOR
            p.locks_left = config.LOCKS_PER_SURVIVOR
        self.survivors_total = len(self.players) - len(hunters)
        middle = len(self._spawns) // 2
        for k, hunter in enumerate(hunters):  # middle of the entrance hall, side by side
            hunter.x, hunter.y = self._spawns[(middle + k) % len(self._spawns)]
            hunter.floor = 0
            self._make_hunter(hunter)
            self.hunter_rounds[hunter.name] = self.hunter_rounds.get(hunter.name, 0) + 1
        hunter_list = [{"id": h.id, "name": h.name} for h in hunters]
        for p in self.players.values():
            p.warp_room = self.house.room_at(p.floor, p.x, p.y)
        self._place_potions()
        self._next_maze()   # v12: the next round's maze is built in the background meanwhile
        self.log.info("ROUND %d START: hunters=%s (%s), survivors=%s, duration=%.0f s, head_start=%.0f s",
                      self.round_no, [h.name for h in hunters], self.hunter_mode,
                      [p.name for p in self.players.values() if p.role == SURVIVOR],
                      self.round_duration, self.head_start)
        for p in self.players.values():
            self.log.info("ROLE %s -> %s", p.name, p.role)
            self._emit("ROUND_START", {
                "round": self.round_no, "hunter_id": hunters[0].id, "hunter_name": hunters[0].name,
                "hunters": hunter_list, "your_role": p.role, "duration": self.round_duration, "head_start": self.head_start,
                "floors": self.house.floors, "map": self.map_name, "map_seed": self.map_seed,
            }, to=[p.id])
        self._clear_room_cooldowns(now)  # v11: every round starts with all rooms open

    def _end_round(self, winner: str, reason: str, now: float) -> None:
        hunters = [{"id": i, "name": self.round_hunter_names.get(i)} for i in self.hunter_ids]
        survivors_left = [p.name for p in self.survivors_alive()]
        played = max(0.0, now - self.release_at) if now > self.release_at else 0.0
        data = {"round": self.round_no, "winner": winner, "reason": reason,
                "hunter_id": hunters[0]["id"] if hunters else None,
                "hunter_name": hunters[0]["name"] if hunters else None, "hunters": hunters,
                "stats": {"catches": self.stats.catches, "caught": list(self.stats.caught),
                          "survivors_left": survivors_left, "traps_placed": self.stats.traps_placed,
                          "traps_triggered": self.stats.traps_triggered,
                          "inspections": self.stats.inspections, "duration_played": round(played, 1),
                          "teleports": self.stats.teleports}}
        self.log.info("ROUND %d END: winner=%s reason=%s stats=%s", self.round_no, winner, reason, data["stats"])
        self._emit("ROUND_END", data)
        self._clear_room_cooldowns(now)
        self.potions.clear()
        self.last_hunter_names = {h["name"] for h in hunters if h["name"]}
        self.hunter_ids = []
        self.phase = LOBBY
        self.traps.clear()
        self.noises.clear()
        self._clear_doors()
        for p in self.players.values():
            if p.hidden:
                self._unhide(p)
            p.role, p.alive, p.ready, p.inspecting = NONE, True, False, None
            p.teleport, p.fall = None, None
            p.frozen_until, p.traps_left, p.locks_left = 0.0, 0, 0
            p.visit, p.room_cooldowns, p.unfreeze_pending = None, {}, False
        for p in [p for p in self.players.values() if not p.connected]:  # nothing to resume in the lobby
            self.remove_player(p.id, now, "disconnected")
        self.map_seed = getattr(self, "_upcoming_seed", None) or self.rng.randrange(1, 1_000_000)
        if self.map_name == config.MAP_MAZE:  # v12: a new maze every round (built during the round)
            self.log.info("MAP new maze for the next round (seed %d)", self.map_seed)
            self._rebuild_map()
        self._emit_lobby(now)

    def _check_win(self, now: float) -> bool:
        """Hunter wins when no Survivor is free. Returns True if the round ended."""
        if self.phase == ROUND and not self.survivors_alive():
            self._end_round(HUNTER_WINS, "all survivors caught", now)
            return True
        return False

    # ======================================================================= input
    def set_input(self, player_id: int, data: dict[str, Any]) -> bool:
        """Validate an INPUT payload and store direction + aim. False if invalid."""
        dx, dy = data.get("dx"), data.get("dy")
        for v in (dx, dy):
            if not _is_number(v):
                return False
        dx = max(-1.0, min(1.0, float(dx)))
        dy = max(-1.0, min(1.0, float(dy)))
        length = math.hypot(dx, dy)
        speed_violation = math.hypot(float(data["dx"]), float(data["dy"])) > 1.01  # 1 % slack for rounding
        if length > 1.0:  # diagonal movement is not faster
            dx, dy = dx / length, dy / length
        aim = data.get("aim_angle", 0.0)
        with self._lock:
            player = self.players.get(player_id)
            if player is None:
                return False
            if speed_violation:
                now = time.monotonic()
                if now - player.last_violation_log > 5.0:  # log at most every 5 s per player
                    player.last_violation_log = now
                    self.log.warning("SPEED VIOLATION %s: input vector (%s, %s) longer than 1, normalised",
                                     player.name, data["dx"], data["dy"])
            if player.fall is not None:
                dx = dy = 0.0  # v10: lying in a hole: movement is ignored until they climb out
            player.dx, player.dy = dx, dy
            player.sneak = data.get("sneak") is True  # anything but a real true = not sneaking
            player.torch = data.get("torch", True) is True   # v17: missing = on; anything but true = off
            if _is_number(aim):
                player.aim = float(aim) % (2 * math.pi)
        return True

    def can_move(self, p: Player, now: float) -> bool:
        """Whether the rules allow this player to move right now."""
        if not p.connected or p.climbing is not None or p.teleport is not None or p.fall is not None:
            return False
        if self.phase != ROUND:
            return True
        if p.role == SURVIVOR:
            return p.alive and not p.hidden
        if p.role == HUNTER:
            return self.hunter_can_act(now, p) and p.inspecting is None
        return False  # spectators: free camera is client-side only

    # ======================================================================= actions
    def handle_action(self, player_id: int, data: dict[str, Any], now: float | None = None) -> tuple[bool, str]:
        """Validate and apply an ACTION.

        Returns (True, detail) for an ACK or (False, reason) for a NACK, where
        ``reason`` is one of the codes in PROTOCOL.md ("out of range", ...).
        """
        now = time.monotonic() if now is None else now
        with self._lock:
            player = self.players.get(player_id)
            if player is None:
                return False, "unknown player"
            kind = data.get("kind")
            target = data.get("target")
            handlers = {"hide": self._act_hide, "unhide": self._act_unhide,
                        "inspect": self._act_inspect, "trap": self._act_trap,
                        "breath": lambda p, tg, n: self._act_breath(p, tg, n, data.get("t")),
                        "sense": self._act_sense, "lantern": self._act_lantern, "lock": self._act_lock,
                        "stairs": self._act_stairs, "portal": self._act_portal,
                        "climb_out": self._act_climb_out, "potion": self._act_potion}
            handler = handlers.get(kind) if isinstance(kind, str) else None
            if handler is None:
                ok, reason = False, "unknown action"
            elif target is not None and not isinstance(target, str):
                ok, reason = False, "invalid action"
            elif self.phase != ROUND and kind != "stairs":  # stairs also work in the lobby
                ok, reason = False, "no round running"
            elif player.climbing is not None and kind in BUSY_WHILE_CLIMBING:
                ok, reason = False, "busy climbing"  # nothing else can happen on the stairs
            elif player.teleport is not None and kind in BUSY_WHILE_CLIMBING:
                ok, reason = False, "busy teleporting"
            elif player.fall is not None and kind != "climb_out":
                ok, reason = False, "fallen"  # v10: only climbing out works in a hole
            else:
                ok, reason = handler(player, target, now)
            if ok:
                self.log.info("ACTION %s by %s: %s", kind, player.name, reason)
            else:
                self.log.info("REFUSED %s by %s (target=%s): %s", kind, player.name, target, reason)
            return ok, reason

    def _act_hide(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        if p.role not in (SURVIVOR, SPECTATOR):
            return False, "not allowed for your role"
        if not p.alive:
            return False, "caught"
        if p.hidden:
            return False, "already hidden"
        spot = self.house.spot_by_id(target) if isinstance(target, str) else None
        if spot is None:
            return False, "unknown spot"
        if self.house.spot_distance(spot, p.floor, p.x, p.y) > config.INTERACT_RANGE:
            return False, "out of range"  # also: the spot is on the other floor
        if self._spot_taken(spot.id):
            return False, "spot occupied"
        p.pre_hide_pos = (p.x, p.y)
        p.hidden_spot = spot.id
        p.x, p.y = spot.center
        p.dx = p.dy = 0.0
        p.bump_grace_until = now + config.BUMP_GRACE
        return True, f"hidden in {spot.id}"

    def _spot_taken(self, spot_id: str) -> bool:
        """Someone hides there, or a teleport in progress has reserved it."""
        return any(o.hidden_spot == spot_id or (o.teleport is not None and o.teleport.spot_id == spot_id)
                   for o in self.players.values())

    def _unhide(self, p: Player) -> None:
        if p.pre_hide_pos is not None:
            p.x, p.y = p.pre_hide_pos
        p.hidden_spot, p.pre_hide_pos = None, None
        p.breath = None  # leaving the spot ends any breath check

    def _act_unhide(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        if not p.hidden:
            return False, "not hidden"
        spot = p.hidden_spot
        self._unhide(p)
        p.bump_grace_until = now + config.BUMP_GRACE  # stepping out of a spot is not a bump
        return True, f"left {spot}"

    def _act_inspect(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        if p.role != HUNTER:
            return False, "not allowed for your role"
        if self.in_head_start(now):
            return False, "head start"
        if now < p.frozen_until:
            return False, "frozen"
        if p.inspecting is not None:
            return False, "busy inspecting"
        spot = self.house.spot_by_id(target) if isinstance(target, str) else None
        if spot is None:
            return False, "unknown spot"
        visit = self._visit_of(p)   # v16: every Hunter has their own 2 per room per visit
        if spot.room_id != visit.room_id:
            return False, "wrong room"
        if self.house.spot_distance(spot, p.floor, p.x, p.y) > config.INTERACT_RANGE:
            return False, "out of range"
        if visit.inspections_left <= 0:
            return False, "no inspections left"
        visit.inspections_left -= 1
        visit.inspected.append(spot.id)
        self.stats.inspections += 1
        p.inspecting = Inspection(spot.id, now + config.INSPECT_TIME)
        p.dx = p.dy = 0.0
        return True, (f"inspecting {spot.id} ({visit.inspections_left}/"
                      f"{config.INSPECTIONS_PER_VISIT} left in {visit.room_id})")

    def _visit_of(self, h: Player) -> Visit:
        """Hunter ``h``'s current visit (started where they stand if they have none yet)."""
        if h.visit is None:
            h.visit = Visit(self.house.room_at(h.floor, h.x, h.y))
        return h.visit

    def _act_breath(self, p: Player, target: Any, now: float, t: Any = None) -> tuple[bool, str]:
        """Answer to a breath check: the client's timing ``t`` decides, if the server finds it plausible."""
        if p.role not in (SURVIVOR, SPECTATOR):
            return False, "not allowed for your role"
        if not p.alive:
            return False, "caught"
        if not p.hidden:
            return False, "not hidden"
        check = p.breath
        if check is None or target != str(check.id):
            return False, "no breath check"
        if not _is_number(t):
            return False, "invalid action"
        elapsed = now - check.started  # includes the network delay to the client and back
        if t > elapsed + 0.05 or elapsed - t > config.BREATH_MAX_LAG:
            self.log.warning("BREATH TIMING %s: claimed %.2f s but only %.2f s passed on the server", p.name, t, elapsed)
            return False, "bad timing"
        held = check.window[0] <= t <= check.window[1]
        self._finish_breath(p, held, "held" if held else "missed", now)
        return True, (f"breath held at {t:.2f} s" if held else
                      f"gasped at {t:.2f} s (green {check.window[0]:.2f}-{check.window[1]:.2f})")

    def _finish_breath(self, p: Player, success: bool, reason: str, now: float) -> None:
        """End a breath check; a failure makes a loud noise at the hiding spot."""
        check = p.breath
        p.breath = None
        p.next_breath_at = now + config.BREATH_COOLDOWN
        self.log.info("BREATH %s #%d %s: %s", "HELD" if success else "FAILED", check.id if check else 0, p.name, reason)
        if not success:
            spot = self.house.spot_by_id(p.hidden_spot or "")
            x, y = spot.center if spot else (p.x, p.y)
            self.make_noise(p.floor, x, y, "breath", config.BREATH_NOISE_RANGE, p, now)
        self._event("breath_result", to=[p.id] + self._spectator_ids(), success=success, reason=reason)

    def _update_breath_checks(self, now: float) -> None:
        """Start a check when a Hunter is next to a hidden Survivor's spot; fail it when nobody answered."""
        hunters = [] if self.in_head_start(now) else [h for h in self.hunters if h.connected]
        for s in self.survivors_alive():
            if s.breath is not None:
                if now > s.breath.deadline:
                    self._finish_breath(s, False, "too slow", now)
                continue
            if not (s.hidden and s.connected and hunters) or now < s.next_breath_at:
                continue
            spot = self.house.spot_by_id(s.hidden_spot or "")
            if spot is None:
                continue
            h = min(hunters, key=lambda o: self.house.spot_distance(spot, o.floor, o.x, o.y))
            if self.house.spot_distance(spot, h.floor, h.x, h.y) > config.BREATH_TRIGGER_DISTANCE:
                continue  # too far, or every Hunter is on another floor
            a = self.rng.uniform(*config.BREATH_WINDOW_START)
            s.breath = BreathCheck(self._next_breath_id, now, (round(a, 3), round(a + config.BREATH_WINDOW, 3)),
                                   now + config.BREATH_SWEEP + config.BREATH_MAX_LAG)
            self._next_breath_id += 1
            self.log.info("BREATH CHECK #%d for %s in %s: hunter %.0f px away, green %.2f-%.2f s", s.breath.id,
                          s.name, spot.id, self.house.spot_distance(spot, h.floor, h.x, h.y), *s.breath.window)

    def _ability_refused(self, p: Player, ready_at: float, now: float) -> str | None:
        """Common checks for Hunter abilities; returns a NACK reason or None."""
        if p.role != HUNTER:
            return "not allowed for your role"
        if self.in_head_start(now):
            return "head start"
        if now < ready_at:
            return "cooldown"
        return None

    def _act_sense(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        """Sense: for 2 s the Hunter hears every Survivor noise on the map (60 s cooldown)."""
        refused = self._ability_refused(p, p.sense_ready_at, now)
        if refused:
            return False, refused
        p.sense_until = now + config.SENSE_DURATION
        p.sense_ready_at = now + config.SENSE_COOLDOWN
        self._event("hunter_ability", ability="sense", seconds=config.SENSE_DURATION, hunter_id=p.id)
        return True, f"sensing for {config.SENSE_DURATION:.0f} s, next in {config.SENSE_COOLDOWN:.0f} s"

    def _act_lantern(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        """Lantern: 120-degree cone for 5 s (30 s cooldown from use)."""
        refused = self._ability_refused(p, p.lantern_ready_at, now)
        if refused:
            return False, refused
        p.lantern_until = now + config.LANTERN_DURATION
        p.lantern_ready_at = now + config.LANTERN_COOLDOWN
        self._event("hunter_ability", ability="lantern", seconds=config.LANTERN_DURATION, hunter_id=p.id)
        return True, f"lantern lit for {config.LANTERN_DURATION:.0f} s, next in {config.LANTERN_COOLDOWN:.0f} s"

    def _act_lock(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        """Lock a door for DOOR_LOCK_TIME: solid for everyone and blocks sight (once per round)."""
        if p.role not in (SURVIVOR, SPECTATOR):
            return False, "not allowed for your role"
        if not p.alive:
            return False, "caught"
        if p.hidden:
            return False, "hidden"
        if p.locks_left <= 0:
            return False, "no locks left"
        door = self.house.doors.get(target) if isinstance(target, str) else None
        if door is None:
            return False, "unknown door"
        if self.house.door_distance(door, p.floor, p.x, p.y) > config.INTERACT_RANGE:
            return False, "out of range"  # also: the door is on the other floor
        if door.id in self.locks:
            return False, "door locked"
        if any(self.house.door_distance(door, o.floor, o.x, o.y) < config.PLAYER_RADIUS
               for o in self.players.values() if o.role in (HUNTER, SURVIVOR) and o.alive):
            return False, "door blocked"  # nobody may be shut inside a solid doorway
        self.locks[door.id] = now + config.DOOR_LOCK_TIME
        self.house.set_locked(list(self.locks))
        p.locks_left -= 1
        self._event("door_locked", door_id=door.id, seconds=config.DOOR_LOCK_TIME)
        return True, f"{door.id} locked for {config.DOOR_LOCK_TIME:.0f} s"

    def _update_doors(self, now: float) -> None:
        """Doors creak when someone steps into an empty doorway; locks run out."""
        expired = [d for d, until in self.locks.items() if now >= until]
        for door_id in expired:
            del self.locks[door_id]
            self.log.info("DOOR UNLOCKED %s", door_id)
            self._event("door_unlocked", door_id=door_id)
        if expired:
            self.house.set_locked(list(self.locks))
        occupants: dict[str, set[int]] = {}
        for p in self.players.values():
            if p.role in (HUNTER, SURVIVOR) and p.alive and not p.hidden:
                door = self.house.door_of_tile.get((p.floor, *self.house.tile_of(p.x, p.y)))
                if door is not None:
                    occupants.setdefault(door.id, set()).add(p.id)
        for door_id, ids in occupants.items():
            was_empty = not self._door_occupants.get(door_id)
            if was_empty and now - self._last_creak.get(door_id, -math.inf) >= config.DOOR_CREAK_COOLDOWN:
                opener = self.players[min(ids)]
                carry = config.DOOR_CREAK_RANGE / 2 if (opener.sneak and opener.role == SURVIVOR) else config.DOOR_CREAK_RANGE
                self._last_creak[door_id] = now
                door = self.house.doors[door_id]
                self.make_noise(door.floor, *door.center, "door", carry, opener, now)
        self._door_occupants = occupants

    def _clear_doors(self) -> None:
        self.locks.clear()
        self._door_occupants.clear()
        self._last_creak.clear()
        self.house.set_locked([])

    def _act_trap(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        if p.role not in (SURVIVOR, SPECTATOR):
            return False, "not allowed for your role"
        if not p.alive:
            return False, "caught"
        if p.hidden:
            return False, "hidden"
        if p.traps_left <= 0:
            return False, "no traps left"
        tx, ty = self.house.tile_of(p.x, p.y)
        if self.house.is_solid_tile(p.floor, tx, ty) or self.house.is_door_tile(p.floor, tx, ty) \
                or (p.floor, tx, ty) in self.house.hole_tiles:
            return False, "bad position"
        if any(t.floor == p.floor and math.dist((t.x, t.y), (p.x, p.y)) < config.TRAP_MIN_SPACING
               for t in self.traps.values()):
            return False, "too close to another trap"
        if any(h.floor == p.floor and math.dist((h.x, h.y), (p.x, p.y)) < config.TRAP_MIN_HUNTER_DISTANCE
               for h in self.hunters):
            return False, "too close to the hunter"
        trap = Trap(self._next_trap_id, p.id, p.x, p.y, p.floor)
        self._next_trap_id += 1
        self.traps[trap.id] = trap
        p.traps_left -= 1
        self.stats.traps_placed += 1
        return True, f"trap #{trap.id} at ({p.x:.0f}, {p.y:.0f}) on floor {p.floor}, {p.traps_left} left"

    def _act_stairs(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        """Start climbing: after STAIRS_TIME the player stands on the landing on the other floor."""
        if p.role == SPECTATOR:
            return False, "not allowed for your role"  # ghosts switch floors on their own screen
        if p.hidden:
            return False, "hidden"
        if p.role == HUNTER and self.phase == ROUND:
            if self.in_head_start(now):
                return False, "head start"
            if now < p.frozen_until:
                return False, "frozen"
            if p.inspecting is not None:
                return False, "busy inspecting"
        stairs = self.house.stairs.get(target) if isinstance(target, str) else None
        if stairs is None:
            return False, "unknown stairs"
        if p.floor not in stairs.floors or self.house.stairs_distance(stairs, p.x, p.y) > config.INTERACT_RANGE:
            return False, "out of range"  # v10: also a staircase that doesn't stand on your floor
        to_floor = stairs.other_floor(p.floor)
        if p.role == HUNTER and self.phase == ROUND and not self.hunter_may_be_at(to_floor, *stairs.landing_point, p):
            return False, "room locked"  # v11: no way into a room on cooldown, not even by the stairs
        p.climbing = Climb(stairs.id, to_floor, now + config.STAIRS_TIME)
        p.dx = p.dy = 0.0
        if self.phase == ROUND:  # v7: the stairs creak on the floor being left
            self.make_noise(p.floor, *stairs.center, "stairs", config.STAIRS_NOISE_RANGE, p, now)
        return True, f"climbing {stairs.id} to {config.FLOOR_NAMES[to_floor]}"

    def _act_climb_out(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        """v10: one SPACE press to climb out of a hole; CLIMB_PRESSES quick presses get you out."""
        if p.role != SURVIVOR:
            return False, "not allowed for your role"
        if not p.alive:
            return False, "caught"
        fall = p.fall
        if fall is None:
            return False, "not fallen"
        if now - fall.last_press > config.CLIMB_PRESS_GAP:
            fall.presses = 0  # too slow: start again
        fall.presses += 1
        fall.last_press = now
        if fall.presses < config.CLIMB_PRESSES:
            return True, f"{fall.presses}/{config.CLIMB_PRESSES}"
        p.fall = None
        p.x, p.y = fall.back
        p.fall_grace_until = now + config.CLIMB_GRACE
        p.next_step_at = now + config.FOOTSTEP_INTERVAL
        self.log.info("CLIMBED OUT %s after %.1f s", p.name, now - fall.since)
        return True, "climbed out"

    def _check_fall(self, p: Player, old: tuple[float, float], now: float) -> None:
        """v10: a running Survivor (moving, not sneaking) whose centre comes near a hole falls in."""
        if p.sneak or p.hidden or p.climbing or p.teleport or p.fall or now < p.fall_grace_until:
            return
        hole = self.house.hole_at(p.floor, p.x, p.y, config.HOLE_FALL_RADIUS)
        if hole is None:
            return
        p.fall = Fall(hole.id, now, old)
        p.x, p.y = hole.center
        p.dx = p.dy = 0.0
        self.log.info("FELL %s %s", p.name, hole.id)
        self.make_noise(hole.floor, *hole.center, "fall", config.FALL_NOISE_RANGE, p, now)
        self._event("fell", to=[p.id], hole_id=hole.id, room=hole.room_id, floor=hole.floor,
                    presses=config.CLIMB_PRESSES)

    # --- v12: The Maze: room exit warp and potions (PROTOCOL.md "Room exit warp", "Potions") ---
    def _check_warp(self, p: Player, now: float) -> None:
        """A Survivor who walks out of a maze room comes out at the doorway of a different room."""
        room = self.house.room_at(p.floor, p.x, p.y)
        if room is None or room == p.warp_room:
            return                          # a doorway, or still in the same place
        left, p.warp_room = p.warp_room, room
        if (self.map_name != config.MAP_MAZE or p.is_bot or p.role != SURVIVOR or not p.alive
                or room not in self.house.hallways or left is None or left in self.house.hallways):
            return
        target = self._warp_target(left)
        if target is None:
            return
        door, (x, y) = target
        p.x, p.y = x, y
        p.warp_room = self.house.room_at(p.floor, x, y)
        p.dx = p.dy = 0.0
        p.next_step_at = now + config.FOOTSTEP_INTERVAL
        to_room = next(r for r in door.rooms if r not in self.house.hallways)
        self.log.info("WARP %s %s -> outside %s (%s)", p.name, left, to_room, door.id)
        self._event("warped", to=[p.id], from_room=left, to_room=to_room, door_id=door.id)

    def _warp_target(self, left: str) -> tuple[Any, tuple[float, float]] | None:
        """A doorway of another room and the free point right outside it, >= WARP_MIN_HUNTER_DISTANCE
        from every Hunter (or the farthest one if none is that far)."""
        ground = [h for h in self.hunters if h.floor == 0]
        t = self.house.tile_size
        options = []
        for door in self.house.doors.values():
            if left in door.rooms:
                continue
            outside = self.house.door_outside(door.id)
            if len(outside) != 2 or any(self.house.is_solid_tile(0, tx, ty) or (0, tx, ty) in self.house.hole_tiles
                                        for tx, ty in outside):
                continue
            x = (outside[0][0] + outside[1][0] + 1) / 2 * t
            y = (outside[0][1] + outside[1][1] + 1) / 2 * t
            far = min((math.dist((h.x, h.y), (x, y)) for h in ground), default=math.inf)
            options.append((far, door, (x, y)))
        if not options:
            return None
        safe = [o for o in options if o[0] >= config.WARP_MIN_HUNTER_DISTANCE]
        _, door, point = self.rng.choice(safe) if safe else max(options, key=lambda o: o[0])
        return door, point

    def _place_potions(self) -> None:
        """Round start on The Maze: 2 per Survivor (4-12) on random free tiles, at least 3 tiles apart."""
        self.potions.clear()
        self._next_potion_id = 1
        if self.map_name != config.MAP_MAZE:
            return
        survivors = sum(1 for p in self.players.values() if p.role == SURVIVOR)
        count = min(config.POTIONS_MAX, max(config.POTIONS_MIN, config.POTIONS_PER_SURVIVOR * survivors))
        tiles = list(self.house.potion_tiles())
        self.rng.shuffle(tiles)
        chosen: list[tuple[int, int]] = []
        for tx, ty in tiles:
            if len(chosen) == count:
                break
            if all(max(abs(tx - cx), abs(ty - cy)) >= 3 for cx, cy in chosen):
                chosen.append((tx, ty))
        t = self.house.tile_size
        for tx, ty in chosen:
            potion = Potion(self._next_potion_id, (tx + 0.5) * t, (ty + 0.5) * t)
            self.potions[potion.id] = potion
            self._next_potion_id += 1
        self.log.info("POTIONS %d placed", len(self.potions))

    def _check_potions(self, p: Player, now: float) -> None:
        """A moving Survivor picks up a potion they walk over (2 per round at most; never the Hunter)."""
        if (not self.potions or p.role != SURVIVOR or not p.alive or p.hidden or p.climbing or p.teleport
                or p.fall or p.potions_collected >= config.POTIONS_PER_ROUND):
            return
        for potion in list(self.potions.values()):
            if math.dist((p.x, p.y), (potion.x, potion.y)) > config.POTION_PICKUP_RADIUS:
                continue
            del self.potions[potion.id]
            p.potions_held += 1
            p.potions_collected += 1
            self.log.info("POTION PICKED %s #%d (%d/%d)", p.name, potion.id, p.potions_collected,
                          config.POTIONS_PER_ROUND)
            self._event("potion_picked", to=[p.id], potion_id=potion.id, held=p.potions_held,
                        collected=p.potions_collected, max=config.POTIONS_PER_ROUND)
            return

    def _act_potion(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        """Drink a potion: at once on a free tile of a random other room, away from the Hunter."""
        if p.role != SURVIVOR:
            return False, "not allowed for your role"
        if not p.alive:
            return False, "caught"
        if p.hidden:
            return False, "hidden"
        if p.potions_held <= 0 or self.map_name != config.MAP_MAZE:
            return False, "no potions"
        hunters = self.hunters
        here = self.house.room_at(p.floor, p.x, p.y)
        hunter_rooms = {self.house.room_at(h.floor, h.x, h.y) for h in hunters}
        t = self.house.tile_size
        by_room: dict[str, list[tuple[float, float]]] = {}
        for room_id in self.house.rooms:
            if room_id in self.house.hallways or room_id == here or room_id in hunter_rooms:
                continue
            for tx, ty in self.house.room_floor_tiles(room_id):
                point = ((tx + 0.5) * t, (ty + 0.5) * t)
                if any(h.floor == 0 and math.dist((h.x, h.y), point) < config.POTION_MIN_HUNTER_DISTANCE
                       for h in hunters):
                    continue
                by_room.setdefault(room_id, []).append(point)
        if not by_room:
            return False, "no free room"
        room_id = self.rng.choice(sorted(by_room))
        p.x, p.y = self.rng.choice(by_room[room_id])
        p.warp_room = room_id
        p.dx = p.dy = 0.0
        p.potions_held -= 1
        self.log.info("POTION %s %s -> %s", p.name, here, room_id)
        self._event("potion_teleport", to=[p.id], from_room=here, to_room=room_id, held=p.potions_held)
        return True, f"drank a potion ({p.potions_held} left)"

    def _act_portal(self, p: Player, target: Any, now: float) -> tuple[bool, str]:
        """Step into a portal: after PORTAL_TIME the Survivor is hidden in a random free spot (v6)."""
        if p.role != SURVIVOR:
            return False, "not allowed for your role"  # the Hunter sees portals but can't use them
        if not p.alive:
            return False, "caught"
        if p.hidden:
            return False, "hidden"
        portal = self.house.portals.get(target) if isinstance(target, str) else None
        if portal is None:
            return False, "unknown portal"
        if self.house.portal_distance(portal, p.floor, p.x, p.y) > config.INTERACT_RANGE:
            return False, "out of range"  # also: the portal is on the other floor
        if now < p.portal_ready_at:
            return False, "cooldown"
        spot = self._portal_destination(p)
        if spot is None:
            return False, "no free spot"
        p.teleport = Teleport(portal.id, spot.id, now + config.PORTAL_TIME)  # reserves the spot
        p.portal_ready_at = now + config.PORTAL_COOLDOWN
        p.dx = p.dy = 0.0
        self.stats.teleports += 1
        px, py = portal.center
        self.make_noise(portal.floor, px, py, "portal", config.PORTAL_NOISE_RANGE, p, now)
        return True, f"teleporting from {portal.id}"  # the destination stays secret until arrival

    def _portal_destination(self, p: Player) -> Any:
        """Random room (either floor), then a random spot in it: not the Survivor's room, not the
        Hunters' rooms, free, not being inspected, and far enough from every Hunter on their floor."""
        hunters = self.hunters
        my_room = self.house.room_at(p.floor, p.x, p.y)
        hunter_rooms = {self.house.room_at(h.floor, h.x, h.y) or self._visit_of(h).room_id for h in hunters}
        by_room: dict[str, list[Any]] = {}
        for spot in self.house.spots:
            if spot.room_id == my_room or spot.room_id in hunter_rooms or self._spot_taken(spot.id):
                continue
            if any((h.inspecting is not None and h.inspecting.spot_id == spot.id) or
                   (h.floor == spot.floor and
                    math.dist((h.x, h.y), spot.center) <= config.PORTAL_MIN_HUNTER_DISTANCE) for h in hunters):
                continue
            by_room.setdefault(spot.room_id, []).append(spot)
        if not by_room:
            return None
        room = self.rng.choice(sorted(by_room))
        return self.rng.choice(by_room[room])

    def _update_teleports(self, now: float) -> None:
        """Finish teleports: the Survivor appears hidden in the reserved spot; only they learn where."""
        for p in self.players.values():
            t = p.teleport
            if t is None or now < t.ends_at:
                continue
            p.teleport = None
            spot = self.house.spot_by_id(t.spot_id)
            if spot is None or p.role != SURVIVOR or not p.alive:
                continue
            exits = self.house.approach_points(spot)
            p.pre_hide_pos = exits[0] if exits else spot.center  # where E (unhide) will put them
            p.floor = spot.floor
            p.x, p.y = spot.center
            p.hidden_spot = spot.id
            p.next_breath_at = now + config.BREATH_COOLDOWN  # no breath check the instant they arrive
            self.log.info("PORTAL %s %s -> %s (%s, floor %d)", p.name, t.portal_id, spot.id, spot.room_id, spot.floor)
            self._event("teleported", to=[p.id], portal_id=t.portal_id, spot_id=spot.id, room=spot.room_id,
                        floor=spot.floor, cooldown=config.PORTAL_COOLDOWN)

    def _update_climbs(self, now: float) -> None:
        """Finish climbs: the player appears on the landing of the same stairs on the other floor."""
        for p in self.players.values():
            c = p.climbing
            if c is None or now < c.ends_at:
                continue
            p.climbing = None
            stairs = self.house.stairs[c.stairs_id]
            old_room = self.house.room_at(p.floor, p.x, p.y)
            p.floor = c.to_floor
            p.x, p.y = stairs.landing_point
            p.next_step_at = now + config.FOOTSTEP_INTERVAL  # no footstep the instant you arrive
            self.log.info("STAIRS %s %s -> %s (%s)", p.name, old_room, self.house.room_at(p.floor, p.x, p.y),
                          config.FLOOR_NAMES[p.floor])

    # ======================================================================= simulation
    def step(self, dt: float, now: float | None = None) -> None:
        """Advance the simulation by ``dt`` seconds (called at 20 Hz)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            self.tick += 1
            self._expire_noises(now)
            if self.phase == COUNTDOWN and now >= self.countdown_ends:
                self._start_round(now)
            self._update_climbs(now)
            self._update_teleports(now)
            self._move_players(dt, now)
            if self.phase != ROUND:
                return
            if self._expire_slots(now):
                return
            self._update_visit()
            self._update_room_cooldowns(now)
            self._update_doors(now)
            self._update_breath_checks(now)
            if self._resolve_inspection(now):
                return
            self._check_traps(now)
            self._check_unfreeze(now)
            if self._check_touch_catches(now):
                return
            if now >= self.round_ends:
                winner = SURVIVORS_WIN if self.survivors_alive() else HUNTER_WINS
                self._end_round(winner, "time up", now)

    def _move_players(self, dt: float, now: float) -> None:
        for p in self.players.values():
            if not (p.dx or p.dy) or not self.can_move(p, now):
                continue
            if p.role == HUNTER:
                speed = config.HUNTER_SPEED
            else:
                speed = config.SNEAK_SPEED if p.sneak else config.SURVIVOR_SPEED
            old = (p.x, p.y)
            step = (p.dx * speed * dt, p.dy * speed * dt)
            if p.role == HUNTER and self.phase == ROUND and p.room_cooldowns:
                self._move_hunter(p, step, now)  # v11: rooms on cooldown are shut to him
            else:
                p.x, p.y = self.house.move_circle(p.floor, p.x, p.y, step[0], step[1], config.PLAYER_RADIUS)
            if self.phase != ROUND:
                continue
            blocked = self._blocked_tiles(p, old, step)
            self._rattle_locked_doors(p, blocked, now)
            if p.role == SURVIVOR:
                if (p.x, p.y) != old:
                    self._footstep(p, now)
                self._bump(p, old, blocked, now)
                if (p.x, p.y) != old:
                    self._check_fall(p, old, now)
                    self._check_potions(p, now)
                    self._check_warp(p, now)

    # --- v7 sounds: bumps and rattles (PROTOCOL.md "Noise") ---
    def _blocked_tiles(self, p: Player, old: tuple[float, float], step: tuple[float, float]) -> list[tuple[int, int]]:
        """Solid tiles that stopped this move (per axis, like move_circle tries them)."""
        tiles: list[tuple[int, int]] = []
        x, y = old
        if step[0] and abs(p.x - x) < abs(step[0]) - 1e-9:   # the x part was cut short by a wall
            tiles += self.house.solid_tiles_touching(p.floor, x + step[0], y, config.PLAYER_RADIUS)
        if step[1] and abs(p.y - y) < abs(step[1]) - 1e-9:   # the y part was cut short
            tiles += self.house.solid_tiles_touching(p.floor, p.x, y + step[1], config.PLAYER_RADIUS)
        return tiles

    def _rattle_locked_doors(self, p: Player, blocked: list[tuple[int, int]], now: float) -> None:
        """Pushing against a locked door rattles it (anyone; once per door per RATTLE_COOLDOWN)."""
        for tx, ty in blocked:
            if (p.floor, tx, ty) not in self.house.locked_tiles:
                continue
            door = self.house.door_of_tile.get((p.floor, tx, ty))
            if door is None or now - self._rattled.get(door.id, -1e9) < config.RATTLE_COOLDOWN:
                continue
            self._rattled[door.id] = now
            self.make_noise(p.floor, *door.center, "rattle", config.RATTLE_RANGE, p, now)

    def _bump(self, p: Player, old: tuple[float, float], blocked: list[tuple[int, int]], now: float) -> None:
        """A moving Survivor bumps into furniture or a staircase, or steps onto a prop that makes a sound.
        v22: whatever was hit, at most one bump per Survivor every BUMP_NOISE_COOLDOWN (sliding along a
        table makes one a second), and every bump goes to the Hunters' radars."""
        if p.hidden or p.climbing or p.teleport or now < p.bump_grace_until or now < p.bump_ready_at:
            return
        found = self._bumped_object(p, old, blocked)
        if found is None:
            return
        _key, (x, y), material = found
        p.bump_ready_at = now + config.BUMP_NOISE_COOLDOWN
        loud = not p.sneak
        noise = self.make_noise(p.floor, x, y, "bump", config.BUMP_RANGE if loud else config.BUMP_SNEAK_RANGE,
                                p, now, material=material, loud=loud)
        self._alert_hunter(noise, now)

    def _alert_hunter(self, noise: Noise, now: float) -> None:
        """v13: a bump a Hunter can hear also goes to that Hunter (only Hunters) as EVENT prop_bump,
        for their radar: the noise's blurred position, never who made it. Same floor and in range only
        (v22: Sense doesn't extend it), never in the head start. v16: each Hunter who hears it gets their
        own alert. v22: furniture and stairs bumps too, not just props."""
        if self.in_head_start(now):
            return
        x, y = round(noise.x), round(noise.y)
        for h in self.hunters:
            if not h.connected or visibility.noise_strength(noise, h) <= 0:
                continue
            self.log.info("PROP_BUMP alert to Hunter %s: %s at (%d, %d) floor %d", h.name, noise.material, x, y,
                          noise.floor)
            self._event("prop_bump", to=[h.id], x=x, y=y, floor=noise.floor, material=noise.material,
                        loud=noise.loud)

    def _bumped_object(self, p: Player, old: tuple[float, float],
                       blocked: list[tuple[int, int]]) -> tuple[str, tuple[float, float], str] | None:
        """(key, position, material) of what this move bumped, or None. Walls and doors don't count."""
        for tx, ty in blocked:
            spot = self.house.spot_tiles.get((p.floor, tx, ty))
            if spot is not None:
                return f"spot:{spot.id}", spot.center, spot_material(spot.kind)
            for stairs in self.house.stairs_on(p.floor):
                if stairs.tx <= tx < stairs.tx + stairs.tw and stairs.ty <= ty < stairs.ty + stairs.th:
                    return f"stairs:{stairs.id}", stairs.center, "wood"
        before = self._touched_props(p.floor, *old)
        for prop, material in self._touched_props(p.floor, p.x, p.y):  # v13: the body newly touches a prop
            if all(prop is not b for b, _ in before):
                return f"prop:{prop.floor}:{prop.tx}:{prop.ty}", prop.center, material
        return None

    def _touched_props(self, floor: int, x: float, y: float) -> list[tuple[Any, str]]:
        """Sounding props (with their material) that a body at (x, y) overlaps: the circle against the
        prop's tiles shrunk by PROP_TOUCH_INSET. Only the tiles around the body are looked at."""
        sounding = self.house.sounding_props()   # v12: the map's own props
        t, r, inset = self.house.tile_size, config.PLAYER_RADIUS, config.PROP_TOUCH_INSET
        found: list[tuple[Any, str]] = []
        for ty in range(int((y - r) // t), int((y + r) // t) + 1):
            for tx in range(int((x - r) // t), int((x + r) // t) + 1):
                hit = sounding.get((floor, tx, ty))
                if hit is None or any(hit[0] is f for f, _ in found):
                    continue
                px, py, pw, ph = hit[0].pixel_rect
                left, top, right, bottom = px + inset, py + inset, px + pw - inset, py + ph - inset
                cx, cy = min(max(x, left), right), min(max(y, top), bottom)
                if (x - cx) ** 2 + (y - cy) ** 2 < r * r:
                    found.append(hit)
        return found

    def _footstep(self, p: Player, now: float) -> None:
        """A moving Survivor makes a footstep every FOOTSTEP_INTERVAL; sneaking ones are silent."""
        if now < p.next_step_at:
            return
        p.next_step_at = now + config.FOOTSTEP_INTERVAL
        self.make_noise(p.floor, p.x, p.y, "step", 0.0 if p.sneak else config.FOOTSTEP_RANGE, p, now)

    def make_noise(self, floor: int, x: float, y: float, kind: str, carry: float, source: Player,
                   now: float, material: str | None = None, loud: bool | None = None) -> Noise:
        """Create a noise at (floor, x, y), blurred by NOISE_JITTER so it gives the area, not the exact spot."""
        j = config.NOISE_JITTER
        noise = Noise(self._next_noise_id, floor, x + self.rng.uniform(-j, j), y + self.rng.uniform(-j, j),
                      kind, carry, source.id, source.role, now, material, loud)
        self._next_noise_id += 1
        self.noises.append(noise)
        if kind != "step":  # footsteps are too frequent to log one by one
            self.log.info("NOISE %s%s by %s at (%.0f, %.0f) floor %d, carries %.0f px", kind,
                          f" ({material})" if material else "", source.name, x, y, floor, carry)
        return noise

    def _expire_noises(self, now: float) -> None:
        self.noises = [n for n in self.noises if now - n.created < config.NOISE_TTL]

    # --- v11: Hunter room cooldown (PROTOCOL.md "Hunter room cooldown"; v16: per Hunter) ---
    def _shut_door_tiles(self, floor: int, h: Player) -> set[tuple[int, int]]:
        """(tx, ty) of the doors on ``floor`` that open into a room shut to Hunter ``h``."""
        return self.house.door_tiles_of_rooms(h.room_cooldowns, floor)

    def hunter_may_be_at(self, floor: int, x: float, y: float, h: Player | None = None) -> bool:
        """False if (floor, x, y) is inside a room shut to Hunter ``h`` (default: the first) or in one of
        its doorways. Every way the server places a Hunter goes through this check (walking, stairs landings)."""
        h = h if h is not None else self.hunter
        if h is None or not h.room_cooldowns:
            return True
        if self.house.room_at(floor, x, y) in h.room_cooldowns:
            return False
        return self.house.tile_of(x, y) not in self._shut_door_tiles(floor, h)

    def _move_hunter(self, p: Player, step: tuple[float, float], now: float) -> None:
        """Move Hunter ``p`` with the doors of the rooms shut to them solid, like walls.

        Door tiles their body already overlaps (they just walked out through them) are not solid for
        them, or they would be stuck; instead their centre may never step onto them or into the room."""
        r = config.PLAYER_RADIUS
        shut = self._shut_door_tiles(p.floor, p)
        touching = set(self.house.tiles_touching(p.x, p.y, r, shut))
        x, y = self.house.move_circle(p.floor, p.x, p.y, step[0], step[1], r, shut - touching)
        if not self.hunter_may_be_at(p.floor, x, y, p):          # tried to slip back in: keep what is allowed
            if self.hunter_may_be_at(p.floor, x, p.y, p):
                y = p.y
            elif self.hunter_may_be_at(p.floor, p.x, y, p):
                x = p.x
            else:
                x, y = p.x, p.y
        stopped = abs(x - p.x) + abs(y - p.y) < 0.5 * (abs(step[0]) + abs(step[1]))
        p.x, p.y = x, y
        if stopped:
            self._log_room_block(p, now)

    def _log_room_block(self, p: Player, now: float) -> None:
        """Log ROOM BLOCKED when a Hunter pushes against a shut room's door (throttled per Hunter and door)."""
        near = config.PLAYER_RADIUS + 8
        for room_id in p.room_cooldowns:
            for door in self.house.doors_of_room(room_id):
                if door.floor != p.floor or self.house.door_distance(door, p.floor, p.x, p.y) > near:
                    continue
                if now - self._block_logged.get((p.id, door.id), -1e9) >= config.ROOM_BLOCK_LOG_GAP:
                    self._block_logged[(p.id, door.id)] = now
                    self.log.info("ROOM BLOCKED %s at %s (%s opens in %.1f s)", p.name, door.id, room_id,
                                  p.room_cooldowns[room_id] - now)
                return

    def _update_room_cooldowns(self, now: float) -> None:
        """For every Hunter: expire finished cooldowns and start one when they leave a room (not a hallway)."""
        for h in self.hunters:
            changed = False
            for room_id in [r for r, ends in h.room_cooldowns.items() if now >= ends]:
                del h.room_cooldowns[room_id]
                self.log.info("ROOM OPEN %s (for %s)", room_id, h.name)
                changed = True
            room = self.house.room_at(h.floor, h.x, h.y)  # None on doors: the doorway is not "leaving" yet
            if room is not None and room != h.cooldown_room:
                left, h.cooldown_room = h.cooldown_room, room
                if left is not None and left not in self.house.hallways and left in self.house.rooms:
                    h.room_cooldowns[left] = now + config.HUNTER_ROOM_COOLDOWN
                    self.log.info("ROOM COOLDOWN %s left %s: locked for %g s", h.name, left,
                                  config.HUNTER_ROOM_COOLDOWN)
                    changed = True
            if changed:
                self._send_room_cooldowns(h, now)

    def _clear_room_cooldowns(self, now: float) -> None:
        """Open every room again for every Hunter (round start, round end) and tell them."""
        self._block_logged.clear()
        for h in self.hunters:
            h.room_cooldowns.clear()
            self._send_room_cooldowns(h, now)

    def room_cooldowns_view(self, now: float, h: Player | None = None) -> dict[str, Any]:
        """The EVENT room_cooldowns fields: rooms shut to Hunter ``h`` (default: the first) and when they
        open (server clock)."""
        h = h if h is not None else self.hunter
        rooms = []
        cooldowns = h.room_cooldowns if h is not None else {}
        for room_id, ends in sorted(cooldowns.items(), key=lambda kv: kv[1]):
            room = self.house.rooms[room_id]
            rooms.append({"room": room_id, "floor": room.floor, "ends_at": round(ends, 3),
                          "doors": [d.id for d in self.house.doors_of_room(room_id)]})
        return {"server_time": round(now, 3), "rooms": rooms}

    def _send_room_cooldowns(self, h: Player, now: float) -> None:
        """EVENT room_cooldowns to that Hunter only (other Hunters, Survivors and Spectators never learn of it)."""
        self._event("room_cooldowns", to=[h.id], **self.room_cooldowns_view(now, h))

    def _update_visit(self) -> None:
        """A Hunter's new visit starts when they step into a *different* room (doors don't count)."""
        for h in self.hunters:
            visit = self._visit_of(h)
            room = self.house.room_at(h.floor, h.x, h.y)  # room ids are unique on every floor
            if room is not None and room != visit.room_id:
                self.log.info("VISIT %s left %s, entered %s: %d inspections", h.name, visit.room_id, room,
                              config.INSPECTIONS_PER_VISIT)
                h.visit = Visit(room)

    def _resolve_inspection(self, now: float) -> bool:
        """Finish every Hunter's inspection after 1 s. True if the round ended."""
        for h in self.hunters:
            if h.inspecting is None or now < h.inspecting.ends_at:
                continue
            spot_id = h.inspecting.spot_id
            h.inspecting = None
            occupant = next((p for p in self.players.values() if p.hidden_spot == spot_id), None)
            visit = self._visit_of(h)
            if occupant is None:
                self.log.info("INSPECT EMPTY %s by %s (%d left in %s)", spot_id, h.name,
                              visit.inspections_left, visit.room_id)
                self._event("inspect_empty", to=[h.id] + self._spectator_ids(), spot_id=spot_id,
                            inspections_left=visit.inspections_left)
                continue
            self.log.info("INSPECT FOUND %s in %s by %s", occupant.name, spot_id, h.name)
            self._event("inspect_found", spot_id=spot_id, player_id=occupant.id, name=occupant.name)
            if self._catch(occupant, "inspect", now, h):
                return True
        return False

    def _check_traps(self, now: float) -> None:
        """A trap freezes only the Hunter who stepped on it (v16), for exactly TRAP_FREEZE seconds."""
        for h in self.hunters:
            if not self.hunter_can_act(now, h):
                continue
            for trap in list(self.traps.values()):
                if trap.floor != h.floor or math.dist((trap.x, trap.y), (h.x, h.y)) > config.TRAP_TRIGGER_DISTANCE:
                    continue
                del self.traps[trap.id]
                h.frozen_until = now + config.TRAP_FREEZE
                h.dx = h.dy = 0.0
                h.unfreeze_pending = True
                self.stats.traps_triggered += 1
                owner = self.players.get(trap.owner_id)
                owner_name = owner.name if owner else "?"
                self.log.info("TRAP TRIGGERED #%d (owner %s): %s frozen for %.0f s", trap.id, owner_name,
                              h.name, config.TRAP_FREEZE)
                self._event("trap_triggered", trap_id=trap.id, owner_id=trap.owner_id,
                            owner_name=owner_name, freeze_seconds=config.TRAP_FREEZE,
                            hunter_id=h.id, hunter_name=h.name)
                break  # one trap at a time per Hunter

    def _check_unfreeze(self, now: float) -> None:
        for h in self.hunters:
            if h.unfreeze_pending and now >= h.frozen_until:
                h.unfreeze_pending = False
                self.log.info("HUNTER UNFROZEN %s", h.name)
                self._event("hunter_unfrozen", hunter_id=h.id)

    def _check_touch_catches(self, now: float) -> bool:
        """Any Hunter who can act catches a visible Survivor they touch and see (their own cone)."""
        for h in self.hunters:
            if not self.hunter_can_act(now, h):
                continue
            for s in self.survivors_alive():
                if s.hidden:
                    continue
                if math.dist((s.x, s.y), (h.x, h.y)) <= config.CATCH_DISTANCE and \
                        visibility.hunter_can_see(self.house, h, s, self.hunter_cone(now, h)):
                    if self._catch(s, "touch", now, h):
                        return True
        return False

    def _catch(self, victim: Player, by: str, now: float, hunter: Player | None = None) -> bool:
        """Eliminate a Survivor (caught by ``hunter``, default: the first); they become a spectator.
        True if the round ended."""
        hunter = hunter if hunter is not None else self.hunter
        if victim.hidden:
            self._unhide(victim)
        victim.alive, victim.role = False, SPECTATOR
        victim.dx = victim.dy = 0.0
        victim.climbing = None
        victim.teleport = None  # caught in the portal: the reserved spot is free again
        victim.fall = None      # v10: caught in a hole
        self.stats.catches += 1
        self.stats.caught.append(victim.name)
        left = len(self.survivors_alive())
        self.log.info("CAUGHT %s by %s (%s), %d survivors left", victim.name,
                      hunter.name if hunter else "?", by, left)
        self._event("caught", player_id=victim.id, name=victim.name, victim_name=victim.name, by=by,
                    hunter_id=hunter.id if hunter else None, hunter_name=hunter.name if hunter else None,
                    survivors_left=left)  # to everyone (to=None), critical like every EVENT
        return self._check_win(now)

    # ======================================================================= snapshots
    def _danger_for(self, me: Player) -> float | None:
        """STATE.danger for ``me`` (``visibility.danger_from``). v18: also tracks whether a Hunter is right
        behind the wall (``visibility.behind_the_wall``) and logs WALL HEARTBEAT ON/off when that changes."""
        scare = me.role == SURVIVOR and me.alive and any(
            visibility.behind_the_wall(self.house, me, h) for h in self.hunters)
        if scare != me.wall_scare:
            me.wall_scare = scare
            self.log.info("WALL HEARTBEAT %s %s", "ON" if scare else "off", me.name)
        return visibility.danger_from(me, self.hunters, self.house)

    def snapshot_for(self, player_id: int, now: float | None = None) -> dict[str, Any] | None:
        """STATE payload for one player, filtered by visibility.py."""
        now = time.monotonic() if now is None else now
        with self._lock:
            me = self.players.get(player_id)
            if me is None:
                return None
            visible = visibility.visible_players(self, me, now)
            if me.role == HUNTER:
                self._log_hunter_view(me, visible)
            in_round = self.phase == ROUND
            frozen_left = max(0.0, me.frozen_until - now) if me.role == HUNTER else 0.0
            you = me.public_view(self.house, now)
            you.update({"alive": me.alive, "spot_id": me.hidden_spot, "traps_left": me.traps_left,
                        "locks_left": me.locks_left,
                        "breath": None if me.breath is None else
                        {"id": me.breath.id, "window": list(me.breath.window), "sweep": config.BREATH_SWEEP},
                        "aim": round(me.aim, 3),
                        "climbing": None if me.climbing is None else
                        {"to": me.climbing.to_floor, "left": round(max(0.0, me.climbing.ends_at - now), 2)},
                        "portal_ready_in": round(max(0.0, me.portal_ready_at - now), 1)
                        if me.role == SURVIVOR and in_round else None,
                        "potions": {"held": me.potions_held, "collected": me.potions_collected,
                                    "max": config.POTIONS_PER_ROUND}
                        if me.role == SURVIVOR and in_round and self.map_name == config.MAP_MAZE else None,
                        "fallen": None if me.fall is None else
                        {"hole_id": me.fall.hole_id, "presses": me.fall.presses, "needed": config.CLIMB_PRESSES},
                        "teleporting": None if me.teleport is None else
                        {"portal_id": me.teleport.portal_id, "left": round(max(0.0, me.teleport.ends_at - now), 2)},
                        "inspecting": None if me.inspecting is None else
                        {"spot_id": me.inspecting.spot_id, "left": round(max(0.0, me.inspecting.ends_at - now), 2)}})
            if me.role == HUNTER and in_round:
                visit = self._visit_of(me)   # v16: this Hunter's own budget
                room = {"id": visit.room_id, "inspections_left": visit.inspections_left,
                        "max": config.INSPECTIONS_PER_VISIT, "inspected": list(visit.inspected)}
            else:
                room = {"id": self.house.room_at(me.floor, me.x, me.y), "inspections_left": None,
                        "max": config.INSPECTIONS_PER_VISIT, "inspected": []}
            return {
                "tick": self.tick, "phase": self.phase, "role": me.role,
                "time_left": round(min(self.round_duration, max(0.0, self.round_ends - now)), 1) if in_round else None,
                "head_start_left": round(max(0.0, self.release_at - now), 1) if in_round else 0.0,
                "frozen_until": round(time.time() + frozen_left, 2) if frozen_left > 0 else None,
                "frozen_left": round(frozen_left, 1),
                "you": you,
                "visible_players": self._players_view(me, visible, now),
                "my_traps": visibility.visible_traps(self, me),
                "room": room,
                "danger": self._danger_for(me) if in_round else None,
                "filtered": len(self.players) - len(visible),
                "noises": visibility.audible_noises(self, me, now),
                "abilities": self._abilities_view(me, now) if me.role == HUNTER and in_round else None,
                "locked_doors": [{"id": d, "left": round(max(0.0, until - now), 1)} for d, until in self.locks.items()],
                "survivors": {"left": len(self.survivors_alive()), "total": self.survivors_total} if in_round else None,
                "potions": [{"id": pt.id, "x": round(pt.x, 1), "y": round(pt.y, 1)} for pt in self.potions.values()]
                if in_round else [],
            }

    def _players_view(self, me: Player, visible: list[Player], now: float) -> list[dict[str, Any]]:
        """STATE.visible_players; ghosts also learn which of them a Hunter sees right now (v16: any Hunter)."""
        views = [p.public_view(self.house, now) for p in visible]
        hunters = self.hunters
        if me.role == SPECTATOR and self.phase == ROUND and hunters:
            seen = {p.id for h in hunters for p in visibility.visible_players(self, h, now)}
            for view in views:
                view["seen_by_hunter"] = view["id"] in seen
        return views

    @staticmethod
    def _abilities_view(h: Player, now: float) -> dict[str, dict[str, float]]:
        """Cooldowns for the Hunter's HUD."""
        def one(until: float, ready_at: float) -> dict[str, float]:
            return {"ready_in": round(max(0.0, ready_at - now), 1), "active_left": round(max(0.0, until - now), 1)}
        return {"sense": one(h.sense_until, h.sense_ready_at), "lantern": one(h.lantern_until, h.lantern_ready_at)}

    def _log_hunter_view(self, hunter: Player, visible: list[Player]) -> None:
        """DEBUG: log what the Hunter's STATE contains whenever it changes (demo of filtering)."""
        seen = tuple(sorted(p.name for p in visible if p is not hunter))
        hidden = tuple(sorted(p.name for p in self.survivors_alive() if p.hidden))
        key = (seen, hidden)
        if key != hunter.view_log_key:
            hunter.view_log_key = key
            others = [p.name for p in self.survivors_alive() if not p.hidden and p.name not in seen]
            self.log.debug("HUNTER VIEW %s: sees=%s | filtered out: hidden=%s, outside cone/LOS=%s | traps sent=0",
                           hunter.name, list(seen), list(hidden), others)



def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)
