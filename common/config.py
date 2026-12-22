"""Shared constants for server, client and bots.

Everything that both sides must agree on (protocol version, tick rate, timeouts,
map scale, speeds) lives here so there is one source of truth.
"""
from __future__ import annotations

# --- Protocol -------------------------------------------------------------
PROTOCOL_VERSION: int = 22          # v22: bumps on any obstacle -> Hunters within 30 tiles (6 sneaking) + radar; no step marks
MAX_PAYLOAD: int = 64 * 1024       # largest JSON payload (bytes) accepted in one frame
HEADER_SIZE: int = 4               # 4-byte big-endian length prefix

# --- Network defaults (overridable with --host / --port) ------------------
DEFAULT_BIND_HOST: str = "0.0.0.0"  # server listens on every network interface
DEFAULT_PORT: int = 5555
LISTEN_BACKLOG: int = 16            # pending TCP connections the OS may queue for accept()

# --- Timing ----------------------------------------------------------------
TICK_RATE: int = 20                 # server simulation + STATE broadcast rate (Hz)
TICK_INTERVAL: float = 1.0 / TICK_RATE
PING_INTERVAL: float = 1.0          # heartbeat period (s), both directions
TIMEOUT: float = 8.0                # peer silent this long = dead (s)
HELLO_TIMEOUT: float = 5.0          # server closes sockets that send no HELLO in time (s)
CONNECT_TIMEOUT: float = 5.0        # client gives up connecting/handshaking after this (s)
STATS_INTERVAL: float = 5.0         # periodic STATS log line (s)

# --- Queues / rate limits ----------------------------------------------------
SEND_QUEUE_SIZE: int = 100          # hard cap of queued outgoing messages per peer
STATE_QUEUE_LIMIT: int = 10         # STATE is only queued while backlog < this (droppable)
INBOUND_STATE_LIMIT: int = 60       # client drops STATE if its game loop falls this far behind
INPUT_RATE_LIMIT: int = 60          # max INPUT messages per second accepted per client
ACTION_RATE_LIMIT: int = 10         # max ACTIONs per second; above this -> NACK "rate limited"
ACTION_DROP_LIMIT: int = 20         # above this many ACTIONs per second -> dropped silently
CLIENT_INPUT_RATE: int = 20         # how often the client sends INPUT (Hz)

# --- Reliability (M3) -------------------------------------------------------------
RESUME_WINDOW: float = 30.0         # server keeps a lost player's slot this long (s)
RECONNECT_BACKOFF: tuple[float, ...] = (1.0, 2.0, 4.0)  # client retry delays; the last one repeats
INTERP_DELAY: float = 0.1           # client renders this far behind the newest snapshot (s)

# --- Finding a room by its code on the same Wi-Fi (v21) ----------------------------------------
FIND_PORT: int = 5557               # UDP: hosts answer FIND_ROOM queries here
FIND_TIMEOUT: float = 6.0           # the joiner gives up after this long (s)
FIND_UDP_SENDS: int = 3             # FIND_ROOM is sent this many times...
FIND_UDP_GAP: float = 1.0           # ...this far apart (s)
FIND_MAX_BYTES: int = 64            # a longer datagram is not a FIND_ROOM / reply
FIND_REPLY_LIMIT: int = 10          # max FIND_ROOM answers per second per sender IP
SCAN_PARALLEL: int = 50             # TCP scan: connects at a time
SCAN_CONNECT_TIMEOUT: float = 0.3   # TCP scan: per-address connect timeout (s)
SCAN_ANSWER_TIMEOUT: float = 1.0    # TCP scan: wait this long for ROOM_ANSWER (s)
ROOM_NAME_MAX_LEN: int = 24

# --- Players -----------------------------------------------------------------
MAX_PLAYERS: int = 8                # per room (v9)
MAX_CONNECTIONS: int = 64           # v9: connected players on the whole server (all rooms + menu)
ROOM_CODE_MIN: int = 100            # v9: room codes are 3 digits, 100-999
ROOM_CODE_MAX: int = 999
NAME_MAX_LEN: int = 16
PLAYER_RADIUS: float = 14.0         # collision circle (px)

# --- Map ---------------------------------------------------------------------
TILE_SIZE: int = 48                 # pixels per tile

# --- Speeds (tiles per second) -----------------------------------------------
# There is no walk / run key: everyone always moves at the run speed, Survivors hold Shift to sneak.
# The Hunter is faster than Survivors in every mode (walk 3.8 > 3.0, run 5.0 > 4.0).
SURVIVOR_SNEAK_TPS: float = 1.5
SURVIVOR_WALK_TPS: float = 3.0      # not selectable in game (kept for tuning)
SURVIVOR_RUN_TPS: float = 4.0
HUNTER_WALK_TPS: float = 3.8        # not selectable in game (kept for tuning)
HUNTER_RUN_TPS: float = 5.0
SURVIVOR_SPEED: float = SURVIVOR_RUN_TPS * TILE_SIZE   # 192 px/s: what the server moves Survivors at
SNEAK_SPEED: float = SURVIVOR_SNEAK_TPS * TILE_SIZE    # 72 px/s
HUNTER_SPEED: float = HUNTER_RUN_TPS * TILE_SIZE       # 240 px/s
MAX_SPEED: float = max(SURVIVOR_SPEED, HUNTER_SPEED)   # fastest anyone moves (bots size their waypoints by it)
MAP_ID: str = "house_v4+maze_v1"    # the maps this version builds (WELCOME.map_id)
FLOOR_NAMES: tuple[str, ...] = ("Ground floor", "First floor", "Second floor")  # index = STATE "floor"
MIN_FLOORS: int = 1                 # v10 building size (LOBBY_SETTINGS "floors")
MAX_FLOORS: int = 3
DEFAULT_FLOORS: int = 2
STAIRS_TIME: float = 0.5            # climbing takes this long; the player stays on the old floor meanwhile (s)
STAIRS_NOISE_STRENGTH: float = 0.15 # other-floor noise heard by the Hunter through a staircase (faint)

# --- Holes (v10) ------------------------------------------------------------------
HOLE_FALL_RADIUS: float = 18.0      # a running Survivor whose centre comes this close to a hole's centre falls in (px)
CLIMB_PRESSES: int = 5              # climb_out presses needed to get out
CLIMB_PRESS_GAP: float = 0.8        # max seconds between two presses, else the count starts again
CLIMB_GRACE: float = 1.5            # after climbing out you can't fall again for this long (s)
FALL_NOISE_RANGE: float = 700.0     # the crash of a fall (px)

# --- Hunter room cooldown (v11) -------------------------------------------------
HUNTER_ROOM_COOLDOWN: float = 10   # a room the Hunter leaves is shut to him for this long (s)
ROOM_BLOCK_LOG_GAP: float = 2.0     # log ROOM BLOCKED at most this often per door (s)

# --- Maps (v12) -------------------------------------------------------------------
MAP_HOUSE: str = "house"            # LOBBY.settings.map values
MAP_MAZE: str = "maze"
MAPS: tuple[str, ...] = (MAP_HOUSE, MAP_MAZE)
DEFAULT_MAP: str = MAP_HOUSE
MAP_NAMES: dict[str, str] = {MAP_HOUSE: "Haunted House", MAP_MAZE: "The Maze"}
MAZE_W, MAZE_H = 58, 40             # The Maze is one level of 58 x 40 tiles
WARP_MIN_HUNTER_DISTANCE: float = 400.0   # a room exit warp lands at least this far from the Hunter (px)
POTIONS_PER_ROUND: int = 2          # a Survivor picks up at most this many potions per round
POTIONS_PER_SURVIVOR: int = 2       # potions placed at round start: this many per Survivor...
POTIONS_MIN, POTIONS_MAX = 4, 12    # ...but at least / at most this many
POTION_PICKUP_RADIUS: float = 24.0  # walk this close to a potion's centre to pick it up (px)
POTION_MIN_HUNTER_DISTANCE: float = 400.0  # a potion teleport lands at least this far from the Hunter (px)

# --- Rounds (M2) ---------------------------------------------------------------
MIN_PLAYERS: int = 2                # a round needs at least this many READY players
COUNTDOWN_SECONDS: float = 3.0      # lobby countdown once everyone is ready
ROUND_DURATION: float = 300.0       # hunting time (s), counted after the head start; --round-duration
HEAD_START: float = 20.0            # Hunter frozen + blind at round start (s); --head-start
MIN_ROUND_SECONDS: int = 60         # lobby settings: shortest round time the host may choose (s)
MAX_ROUND_SECONDS: int = 900        # ... and the longest (15 min)
RANDOM_HUNTER: str = "random"       # lobby settings value meaning "pick the Hunter at random"
HUNTER_MODE_RANDOM: str = "random"  # v16 LOBBY_SETTINGS.hunter_mode: the server picks the Hunters (rotating)
HUNTER_MODE_HOST: str = "host"      # ... or the host picks them from the lobby list
HUNTER_MODES: tuple[str, ...] = (HUNTER_MODE_RANDOM, HUNTER_MODE_HOST)
MIN_HUNTERS: int = 1                # v16 LOBBY_SETTINGS.hunter_count: Hunters per round
MAX_HUNTERS: int = 3
DEFAULT_HUNTERS: int = 1

# --- Rules (M2) -----------------------------------------------------------------
INSPECTIONS_PER_VISIT: int = 2      # Hunter inspections per room per visit
INSPECT_TIME: float = 1.0           # an inspection freezes the Hunter this long (s)
INTERACT_RANGE: float = 40.0        # max distance (px) from player centre to a spot's edge
TRAPS_PER_SURVIVOR: int = 2
TRAP_FREEZE: float = 15.0           # a trap freezes the Hunter for exactly this long (s)
TRAP_TRIGGER_DISTANCE: float = 24.0 # Hunter centre this close to a trap -> triggered (px)
TRAP_MIN_SPACING: float = 24.0      # traps can't be placed closer than this to each other (px)
TRAP_MIN_HUNTER_DISTANCE: float = 48.0  # ...or this close to the Hunter (px)
CATCH_DISTANCE: float = 32.0        # Hunter touching a visible Survivor (centre distance, px)

# --- Vision (M2) ------------------------------------------------------------------
FLASHLIGHT_ANGLE: float = 70.0      # the Hunter's torch: full cone angle (degrees)
SURVIVOR_TORCH_ANGLE: float = 60.0  # v17: a Survivor's torch: full cone angle (degrees)
TORCH_TILES_HOUSE: float = 4.5      # v17: torch beam length on the Haunted House (tiles), every role
TORCH_TILES_MAZE: float = 7.0       # v17: ... and on The Maze
HIDDEN_SEE_HUNTER_TILES: float = 2.5  # v17: a hiding Survivor sees a Hunter this close to the spot, through walls
SURVIVOR_LIGHT_RADIUS: float = 150.0  # Survivors see other Survivors this close (px)
HUNTER_GLOW_RADIUS: float = 60.0    # client visual only: small light around the Hunter
LOS_STEP: float = 6.0               # ray-march step for line-of-sight checks (px)
POUNDING_RANGE: float = 160.0       # v19: px, same floor: the heartbeat pounds (danger 1.0); same as old danger >= 0.75
WALL_DANGER_REACH: float = 4.0 * TILE_SIZE   # v18: both within this of a tile of the other one's room (~3 tiles from the wall)

# --- Noise (M3 horror) ---------------------------------------------------------------
FOOTSTEP_INTERVAL: float = 0.35     # a moving Survivor makes one footstep this often (s)
FOOTSTEP_RANGE: float = 420.0       # running footsteps carry this far, through walls (px)
NOISE_TTL: float = 0.6              # a noise is kept (and sent in STATE) this long (s)
NOISE_JITTER: float = 12.0          # noise positions are blurred by up to this much (px)
MIN_NOISE_STRENGTH: float = 0.15    # quietest strength reported for a noise that is heard

# --- Hold your breath (M3 horror) ---------------------------------------------------------
BREATH_TRIGGER_DISTANCE: float = 72.0  # Hunter this close to your spot's edge starts a check (px)
BREATH_SWEEP: float = 1.6           # the marker crosses the bar in this many seconds
BREATH_WINDOW: float = 0.3          # width of the green zone (s)
BREATH_WINDOW_START: tuple[float, float] = (0.5, 1.2)  # the green zone starts at a random time in here
BREATH_MAX_LAG: float = 1.0         # answers may arrive this much later than they were pressed (s)
BREATH_COOLDOWN: float = 5.0        # after a check, the next one for that Survivor waits this long (s)
BREATH_NOISE_RANGE: float = 520.0   # a failed check (gasp) carries this far (px)

# --- Hunter abilities (M3 horror) -------------------------------------------------------------
SENSE_COOLDOWN: float = 60.0        # Q: once per minute
SENSE_DURATION: float = 2.0         # the Hunter hears every Survivor noise this long (s)
SENSE_STRENGTH: float = 0.25        # minimum strength of a noise heard through Sense
LANTERN_COOLDOWN: float = 30.0      # R: counted from when it was lit
LANTERN_DURATION: float = 5.0       # wider cone this long (s)
LANTERN_ANGLE: float = 120.0        # full cone angle while the Lantern burns (degrees)

# --- Doors (M3 horror) -------------------------------------------------------------------------
DOOR_CREAK_RANGE: float = 600.0     # stepping into a doorway creaks this far (half when sneaking) (px)
DOOR_CREAK_COOLDOWN: float = 1.5    # one door creaks at most this often (s)
DOOR_LOCK_TIME: float = 5.0         # a locked door stays shut this long (s)
LOCKS_PER_SURVIVOR: int = 1         # door locks per Survivor per round

# --- Portals (v6) ---------------------------------------------------------------------------------
PORTAL_COOLDOWN: float = 20.0       # per player, counted from use (s)
PORTAL_TIME: float = 1.0            # teleport effect: the Survivor stays at the portal this long (s)
PORTAL_NOISE_RANGE: float = 600.0   # the hum at the departure portal carries this far (px)

# --- v7 sound system: bump / rattle / stairs noises (rules in PROTOCOL.md "Noise") ---
BUMP_HEARING_TILES: float = 30.0    # v22: Hunters on the same floor within this many tiles hear a bump
BUMP_SNEAK_HEARING_TILES: float = 6.0  # v22: ... when the Survivor was sneaking
BUMP_RANGE: float = BUMP_HEARING_TILES * TILE_SIZE              # 1440 px (loudness 1 - distance / range)
BUMP_SNEAK_RANGE: float = BUMP_SNEAK_HEARING_TILES * TILE_SIZE  # 288 px
BUMP_NOISE_COOLDOWN: float = 1.0    # v22: one bump (noise + radar alert) per Survivor this often, whatever was hit (s)
BUMP_GRACE: float = 0.5             # no bumps this long after hide / unhide (s)
PROP_TOUCH_INSET: float = 10.0      # v13: the body touches a prop when it overlaps its tiles shrunk by this (px)
OWN_BUMP_STRENGTH: float = 0.5      # v13: how loud a Survivor hears their own bump (0..1)
RATTLE_RANGE: float = 400.0         # pushing against a locked door rattles it this far (px)
RATTLE_COOLDOWN: float = 1.0        # one rattle per door this often (s)
STAIRS_NOISE_RANGE: float = 400.0   # starting a climb creaks the stairs this far (px)
PORTAL_MIN_HUNTER_DISTANCE: float = 400.0  # a destination spot on the Hunter's floor is farther than this (px)

# --- Client window -------------------------------------------------------------
SCREEN_WIDTH: int = 1280
SCREEN_HEIGHT: int = 720
FPS: int = 60
