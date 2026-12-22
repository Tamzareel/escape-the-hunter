# Escape the Hunter Protocol v22

v22 = bump noises and no footstep marks (no new messages or fields). Any non-wall obstacle a moving Survivor
bumps (hiding-spot furniture such as a table, stairs, decorative props) makes a `bump` noise, at most **one per
Survivor every 1.0 s** (`BUMP_NOISE_COOLDOWN`). Who hears it:
- the **Survivor who made it** always hears their own bump (strength 0.5, while on that floor);
- each **Hunter** hears it only on the **same floor** within **30 tiles** (1440 px; 6 tiles = 288 px while
  sneaking), never via the stairs, never extended by Sense, and not during the head start; every Hunter who
  hears it also gets `EVENT prop_bump` (his radar dot) with x, y, floor; its timestamp is the envelope's `ts`;
- other Survivors never hear it.

`step` noises are only sent while that Hunter's Sense runs, so a Hunter no longer sees footstep ripples in
normal play (see "Noise").

v21 = rooms are found by their 3-digit code again, without IP addresses: the lobby shows "Room code: 482", a
joiner types the code and the game finds the PC hosting it on the Wi-Fi in two ways at once (UDP `FIND_ROOM`
broadcast on every adapter's subnet, and a TCP scan of the joiner's /24 with `ROOM_QUERY` / `ROOM_ANSWER`;
see "Finding a room by code"). New handshake alternative `ROOM_QUERY` (answered by `ROOM_ANSWER`, then closed).
v20's room list and its periodic UDP announcements were removed; UDP 5557 now carries only `FIND_ROOM` queries.

v20 = rooms on the same Wi-Fi, no IP addresses: the player who creates a room runs the server inside their
own game (see "Hosting a room"). `CREATE_ROOM.name` (the room's name), `ROOM_JOINED.room_name` and
`LOBBY.room_name`; new server message `ROOM_CLOSED` (the host left, the room is gone); ROOM_ERROR reason
`bad room name`. The server only accepts TCP connections from local network addresses (see "Local network
only"). (Its room announcements and v3's discovery messages were later removed; see v21.)

v19 = a two-state heartbeat: `STATE.danger` is only `0.0` (calm) or `1.0` (pounding). Pounding when a Hunter
is on the same floor within `POUNDING_RANGE` = 160 px (the old `danger >= 0.75`), walls ignored, or when the
v18 wall rule fires; calm in every other case (another floor is always calm). No new fields; the
version is bumped because the meaning of `danger` changed (the 0..1 ramp and its fast/racing stages are gone).

v18 = the heartbeat behind the wall: `STATE.danger` is `1.0` at once (pounding, no ramp) when a Hunter is in the
neighbouring room/hallway (a different region on the same floor) and both of them are near the wall or door
between their rooms (each within `WALL_DANGER_REACH` = 4 tiles of a tile of the other one's room, walls
ignored). No new fields; the version is bumped because the meaning of `danger` changed.

v17 = torch-based sight: `INPUT.torch` (L, on/off, for both roles); a Hunter sees a Survivor only inside
their own torch beam with line of sight; a Survivor who is not hiding sees a Hunter only inside their own
torch beam with line of sight (torch off = never); a hiding Survivor sees a Hunter in the same room or
within 2.5 tiles of the spot, through walls. Torch beam length: 4.5 tiles on the Haunted House, 7 tiles
on The Maze (Hunter 70°/120° Lantern, Survivor 60°). `aim` and `torch` are now sent for every player in
`visible_players[]` and in `you`.

v16 = 1–3 Hunters: `LOBBY_SETTINGS.hunter_count` (1, 2 or 3), `hunter_mode` (`"random"` or `"host"`) and
`hunters` (the host's picks) replace `hunter`; `LOBBY.settings` shows them, `LOBBY.start_blocker` says
why the round can't start yet; START NACK reasons `not enough players` and `pick hunters`;
`ROUND_START.hunters` / `ROUND_END.hunters`; `trap_triggered` and `hunter_ability` carry `hunter_id`.
Each Hunter has their own inspections, room cooldowns, abilities and freeze; Hunters always see each
other. See "Several Hunters".

v15 = room visibility on The Maze too (no new fields): the maze's rooms and The Paths (`maze_paths`) are
regions like the house's rooms and hallway. The client draws The Maze near-black, lit only by torches and a
small round light around the player that walls stop (client only, no rule change).

v14 = room visibility on the Haunted House (no new fields): during a ROUND the Hunter and Survivors only
receive players in the same room or hallway (a doorway counts as both of its sides); the house is much
darker and the client hides the inside of every other room (fog of war). The Maze is unchanged.

v13 = prop-bump alerts: `EVENT prop_bump` (Hunter only, drawn on his radar); a prop bump fires when the
body touches the prop (v22: the limit is now one bump per Survivor per 1.0 s, see v22); materials `chain`
and `stone`; a Survivor hears their own bump at strength 0.5.

v12 = a second map, The Maze: `LOBBY_SETTINGS.map`, `LOBBY.settings.map` / `map_seed`,
`ROUND_START.map` / `map_seed`; the room exit warp (`EVENT warped`); potions (`STATE.potions`,
`you.potions`, `EVENT potion_picked`, `ACTION potion`, `EVENT potion_teleport`); NACK reasons
`bad map`, `no potions`, `no free room`; `HELLO.bot` (bots are never warped).

v11 = Hunter room cooldown: a room the Hunter leaves is shut to him for 10 s (`HUNTER_ROOM_COOLDOWN`);
`EVENT room_cooldowns` (Hunter only); NACK reason `room locked`.

v10 = building size and holes: the host picks 1, 2 or 3 floors (`LOBBY_SETTINGS.floors`,
`LOBBY.settings.floors`, `ROUND_START.floors`, map `house_v4`); stairs only in the hallways and each
staircase links one pair of floors; holes in the floor (`ACTION climb_out`, `EVENT fell`, `you.fallen`,
`visible_players[].fallen`, noise kind `fall`).

v9 = rooms: after WELCOME a player creates a room (`CREATE_ROOM`, the server picks a free 3-digit code) or
joins one by code (`JOIN_ROOM`); every room is its own game. `ROOM_JOINED` / `ROOM_ERROR` / `LEAVE_ROOM` /
`ROOM_LEFT`; the host starts the round with `START` (no more automatic start when everyone is ready);
LOBBY gains `room_code` and `can_start`; STATE gains `survivors`; names are unique per room.

v8 = names: a taken name is numbered instead of rejected (`Sam` → `Sam2`), WELCOME carries the final
`name`; EVENT `caught` carries `victim_name` and `hunter_name` (shown to everyone as a toast + kill feed).

v7 = sound system: `bump`, `rattle` and `stairs` noises; decorative props shared with the server
(`common/props.py`); client-side sounds are documented under "Sounds".

v6 = lobby settings (`LOBBY_SETTINGS`, host), portals (`ACTION portal`), side doors and 5–6 spots per
room (map `house_v3`).

v5 = two-storey house (`floor` on positions, noises and traps; `ACTION stairs`; map `house_v2`).

v4 = horror features (noise, danger, hold your breath, Hunter abilities, doors, spectator ghosts).

v3 = reliability (RESUME + session tokens, ACK/NACK, rate limits, UDP discovery; the discovery
was replaced in v20 and again in v21).

v2 = core gameplay (lobby, rounds, roles, actions, per-player filtered STATE).

A HELLO or RESUME whose `version` differs from the server's is answered with
`REJECT "version mismatch (server 22, client <n>)"`.

## Framing (TCP)
```
[4 bytes: payload length, big-endian unsigned int][payload: UTF-8 JSON]
```
Maximum payload size is 64 KB. Zero or oversized lengths, invalid JSON, or missing fields
cause a `ProtocolError`, and the connection is closed.

## Envelope
```json
{"type": "ACTION", "seq": 42, "ts": 1765526400.123, "data": { ... }}
```
- `seq`: per-connection counter that increases strictly (each side starts at 1). The receiver rejects repeats
  or decreases with a `ProtocolError`.
- `ts`: sender wall-clock time (logs, RTT). Must be a finite number.
- `type` must be one of the message types listed in this document; `data` must be a JSON object.
  The envelope has exactly these four keys.

## Handshake
The first message on a new connection is either HELLO (new player) or RESUME (reconnect), or v21's
ROOM_QUERY (a code lookup, see "Finding a room by code"):
```
client → HELLO   {name, version, bot?}
       | RESUME  {session_token, version}
server → WELCOME {player_id, name, session_token, map_id, tick_rate, phase, resumed, resume_window,
                  room_code}
       | REJECT  {reason}     (see the reasons below)
```
REJECT reasons (the exact `reason` text):
- `version mismatch (server 22, client <n>)`
- `server full (64 players)`: the server already has 64 connections (each room holds 8, see "Rooms")
- `bad name (<the name rule>; not 'random')` (HELLO only)
- `unknown or expired session` (RESUME only)
- `expected HELLO or RESUME, got <type>`: the first message was some other type
v9: a HELLO only connects you to the server: WELCOME has `phase: "MENU"`, `room_code: null`,
`player_id: null` and `session_token: null`, and you are in no game yet. Next comes `CREATE_ROOM` or
`JOIN_ROOM` (see "Rooms"); the player id and session token arrive in `ROOM_JOINED`.
A RESUME answers with the room you were in: `room_code`, `player_id`, `session_token` and the room's `phase`.
- `session_token`: 16 hex chars, random, secret; given in every WELCOME (the same token again after
  a RESUME). Whoever holds it can take over the player, so it is never logged in full.
- `map_id`: `"house_v4+maze_v1"`: the map versions this server builds. The client builds the same maps
  (`common/house_map.py`, `common/maze_map.py`); a map is never sent, only its settings (`map`,
  `floors`, `map_seed` in `LOBBY.settings` and `ROUND_START`).
- `bot` (HELLO, v12, optional, default `false`): `true` marks a test bot (`tools/bot_swarm.py`). The only
  rule that looks at it is the room exit warp: bots are never warped (see "Room exit warp"). It is kept
  over a RESUME and logged (`JOIN Bot3 room 417 (bot)`).
- `resumed`: `true` if this WELCOME continues an existing player (same `player_id`, role, position,
  floor, hidden state, traps); `false` for a new player. `resume_window`: seconds the server keeps a lost
  player's slot (30).
- `name` (HELLO): trimmed, then 1–16 characters of ASCII letters, digits, space, `_` or `-`.
  v6: `random` (any case) is refused as `bad name` (it means "random Hunter" in the lobby settings).
  The client checks the same rule before sending (`common/names.py`); the server checks it again.
- `name` (WELCOME): the cleaned name. v9: the final name comes in `ROOM_JOINED.name`: names are unique
  **per room**, case-insensitive, including players whose slot is held for a RESUME. A taken name gets the
  lowest free number appended (`Sam` → `Sam2`, `Sam3`…), the base shortened if needed to stay within 16
  characters. Logged as `JOIN Sam2 room 417 (asked for 'Sam')`. A RESUME keeps the old name.
- `phase`: `"MENU"` (v9, in no room), `"LOBBY"`, `"COUNTDOWN"` or `"ROUND"`. v9: joining a room during a
  ROUND is refused (`ROOM_ERROR "game already started"`), so nobody joins as a SPECTATOR any more.
- A REJECT is followed by the server closing the socket.
After 5 s with no HELLO/RESUME, the server closes the socket. See "Reconnect" below.

## Client → Server
| type | data | notes |
|---|---|---|
| HELLO | name, version | first message only (new player) |
| RESUME | session_token, version | first message only (reconnect) |
| ROOM_QUERY | code, version | v21, first message only: "is room `code` on this server?" Answered with `ROOM_ANSWER`, then the server closes the connection |
| INPUT | dx, dy, aim_angle, sneak, torch | client sends 20/s; **max 60/s**, extra INPUTs are ignored and logged. `aim_angle` (radians) points the player's torch (Hunter and Survivor, v17). `torch` (v17, bool, L): the torch is on; only a literal `false` turns it off (missing = on). See "Torch sight". `sneak` (bool, Shift): a sneaking Survivor moves at 1.5 tiles/s instead of 4 and its footsteps are silent (see "Noise" and "Speeds") |
| ACTION | action_id, kind, target?, t? | critical. `action_id`: positive integer, unique per client. kind: `hide` (target = spot_id), `unhide`, `inspect` (target = spot_id), `trap`, `breath` (target = breath check id, `t` = seconds, see "Hold your breath"), `sense`, `lantern` (Hunter abilities), `lock` (target = door id), `stairs` (target = staircase id, v5), `portal` (target = portal id, v6), `climb_out` (v10, no target), `potion` (v12, no target). **Max 10/s**: extra ACTIONs get `NACK "rate limited"`, beyond 20/s they are dropped silently (logged) |
| CREATE_ROOM | name? | v9, only while in no room. Answered with `ROOM_JOINED` (you are the host) or `ROOM_ERROR`. v20: `name` = the room's name (see "Room names"; missing or empty = `Room 417`) |
| JOIN_ROOM | code | v9, only while in no room. `code`: integer 100–999. Answered with `ROOM_JOINED` or `ROOM_ERROR` |
| LEAVE_ROOM | (empty) | v9, back to the menu (the connection stays open). Answered with `ROOM_LEFT` |
| START | action_id | v9, **host only**, LOBBY only: starts the 3 s countdown. ACK/NACK with `kind: "start"`, counts toward the ACTION rate limit. See "Starting a round" |
| LOBBY_SETTINGS | action_id, duration_s, floors?, map?, hunter_count?, hunter_mode?, hunters? | v6, **host only**, LOBBY/COUNTDOWN only. v16: `hunter_count` 1–3, `hunter_mode` `"random"`/`"host"`, `hunters` = list of picked player names (each optional, omitted = unchanged; v6's `hunter` is gone); `duration_s`: round time in whole seconds, 60–900; `floors` (v10, optional, omitted = unchanged): building size 1, 2 or 3; `map` (v12, optional, omitted = unchanged): `"house"` or `"maze"`. Answered with ACK/NACK (`kind: "lobby_settings"`), counts toward the ACTION rate limit. See "Lobby settings" |
| READY | ready: bool | LOBBY/COUNTDOWN only; ignored during a round or while in no room. v9: does not start anything by itself |
| PING | t | every 1 s (heartbeat) |
| PONG | t (echo of the server's PING.t) | answer to a server PING |
| BYE | reason | graceful leave |

## Server → Client
| type | data | notes |
|---|---|---|
| WELCOME / REJECT | see above | |
| ROOM_ANSWER | code, found, version | v21: the answer to ROOM_QUERY (`found`: true only if room `code` is open here and `version` matches ours; `version` = the server's). The server closes the socket right after it |
| ROOM_JOINED | code, room_name, player_id, name, session_token, phase, created | v9, critical: you are in room `code` (`created`: you made it and are the host). v20: `room_name`. A LOBBY follows |
| ROOM_ERROR | request (`create`/`join`), code, reason | v9, critical: the CREATE_ROOM / JOIN_ROOM was refused; you stay in the menu. Reasons under "Rooms" |
| ROOM_LEFT | code, reason | v9, critical: you are back in the menu (`reason`: `left`) |
| ROOM_CLOSED | code, reason | v20, critical: the room is gone (`reason`: `host left`). Sent to everyone still in the room when its host stops the server, just before the BYE; the client shows "The host left the room" and goes back to its Rooms screen |
| LOBBY | players[{id, name, ready}], countdown, min_players, round, host_id, settings, room_code, room_name, can_start, start_blocker | critical; sent to the room on every lobby change (v6: `host_id`, `settings`; v9: `room_code`, `can_start`; v16: `start_blocker`; v20: `room_name`) |
| ROUND_START | round, hunter_id, hunter_name, hunters, your_role, duration, head_start | critical, one per player (roles differ). v16: `hunters` = every Hunter; `hunter_id`/`hunter_name` = the first of them |
| STATE | see "STATE fields" | 20 Hz, **filtered per player**, droppable if the client lags |
| ACK | action_id, kind, detail | the ACTION (or LOBBY_SETTINGS / START) was accepted; `detail` is a human-readable summary |
| NACK | action_id, kind, reason | the ACTION was refused; `reason` is one of the codes below |
| EVENT | kind + fields | see "EVENT kinds"; critical |
| ROUND_END | round, winner (`HUNTER`/`SURVIVORS`/`NONE`), reason, hunter_id, hunter_name, hunters, stats | critical; followed by LOBBY. `NONE` only when an admin ends the round |
| PING | t | every 1 s per client; the server measures RTT from the PONG |
| PONG | t (echo of PING.t) | RTT = now − t |
| BYE | reason | `server shutdown` or `kicked by admin`; the client does **not** reconnect after a BYE |

### Heartbeat
PING/PONG works in **both directions**: each side sends `PING {t: own wall clock}` every 1 s and
the other side echoes it in `PONG`. Both sides compute RTT from their own clock. Any received
message counts as "alive"; a peer silent for **8 s** is dropped (server) or reported dead (client).

## Rooms (v9, server-side)
```
connect: HELLO -> WELCOME (phase MENU)
MENU --CREATE_ROOM--> ROOM_JOINED {code: 417, created: true}  (you are the host)
MENU --JOIN_ROOM {code: 417}--> ROOM_JOINED {code: 417, created: false} | ROOM_ERROR {reason}
in a room --LEAVE_ROOM--> ROOM_LEFT, back to MENU (BYE or a lost connection in the lobby also leave the room)
```
- **Codes:** a new room gets a random free code from 100 to 999 (`ROOM 417 created by Alice`). When the
  room has no players left (none connected and no slot held for a RESUME), it is closed and its code
  is free again (`ROOM 417 closed (empty)`).
- **Separate games:** each room has its own players, lobby, settings, round, traps, noises and STATE. LOBBY,
  ROUND_START, STATE, EVENT, ACK/NACK and ROUND_END only go to players in the same room. All rooms are
  simulated by the same 20 Hz game loop.
- **Limits:** 8 players per room, 64 connections on the server.
- `ROOM_ERROR.reason`:
  - `room not found`: no room has this code
  - `room full`: the room already has 8 players (slots held for a RESUME count)
  - `game already started`: the room is in a ROUND (joining during the COUNTDOWN is allowed and
    cancels it, as before)
  - `bad code`: `code` is not an integer from 100 to 999
  - `already in a room`: send LEAVE_ROOM first
  - `no free room codes`: all 900 codes are in use
  - `bad room name` (v20): `CREATE_ROOM.name` breaks the rule under "Room names"
- `ROOM_ERROR.code`: the code that was asked for (`null` for `create`).
- **Host:** the connected player with the lowest player id, i.e. the connected player who joined the room
  first (the creator first). A player whose connection is lost is skipped while their slot is held, and is
  host again after a RESUME if their id is still the lowest. When the host changes, a new LOBBY goes to
  the room. (A room hosted inside the game is closed when its creator leaves, see "Hosting a room".)
- After LEAVE_ROOM (lobby or round) the player is removed from the room exactly like a BYE (EVENT
  `leave`, reason `left room`): a Hunter leaving mid-round ends it, and nothing is held for a RESUME.
  CREATE_ROOM / JOIN_ROOM / LEAVE_ROOM in the wrong state are answered with ROOM_ERROR or ignored (logged).
- Messages that need a room (INPUT, ACTION, READY, START, LOBBY_SETTINGS) are ignored and logged while
  in no room.

## Round flow
```
LOBBY --(host sends START: everyone READY, at least 2)--> COUNTDOWN (3 s) --> ROUND --(win/time up/last Hunter left)--> LOBBY
          ^-- anyone un-readies, joins or leaves: countdown cancelled --'
```

### Starting a round (v9)
- READY only marks a player as ready; the round starts when the **host** sends `START {action_id}`.
- The server checks, in this order (NACK reason): sender is the host (`not host`), phase is LOBBY
  (`round in progress` during a ROUND, `already starting` during the COUNTDOWN), at least 2 players
  (`need 2 players`), v16: at least `hunter_count` + 1 players, so at least one Survivor is left
  (`not enough players`), v16: in `"host"` mode exactly `hunter_count` players picked (`pick hunters`),
  every player in the room is READY, the host too (`not everyone ready`).
- ACK detail: `countdown 3 s`. The COUNTDOWN then works as before (cancelled when someone un-readies,
  joins or leaves; restarted by a settings change).
- `LOBBY.can_start`: `true` when those checks would pass right now, so every client can show the Start
  button locked or unlocked exactly as the server will judge it. v16: `LOBBY.start_blocker` is the
  readable reason when it is `false` (`null` when the round can start), e.g. `"2 Hunters need at least
  3 players"`, `"Host: pick 2 Hunters (1 picked)"`, `"Waiting for everyone to be ready"`.
- At COUNTDOWN end the server picks the Hunters from the lobby settings (v16, see "Several Hunters"):
  `"host"` mode = the picked players; `"random"` = `hunter_count` random players, rotating: players who
  were not Hunters last round come first, then those with the fewest Hunter rounds so far, ties broken
  at random (with 1 Hunter this means never the previous Hunter if another player exists). Everyone
  else is a SURVIVOR. If the checks above no longer pass then (someone left) the countdown is
  cancelled. Each player gets their own `ROUND_START`.
- v6: `duration` comes from the lobby settings (`settings.duration_s`).
- `head_start` (20 s): the Hunters are frozen and see no Survivors; Survivors move, hide and place traps.
- `duration` (300 s, configurable) starts counting **after** the head start.
- After `ROUND_END` everyone is back in the lobby with `ready = false`.

### LOBBY data
```json
{"players": [{"id": 1, "name": "Alice", "ready": true}, ...],
 "countdown": 2.4, "min_players": 2, "round": 3,
 "host_id": 1, "settings": {"hunter_count": 2, "hunter_mode": "host", "hunters": ["Bob"],
                            "duration_s": 300, "floors": 2, "map": "maze", "map_seed": 48213},
 "room_code": 417, "can_start": false, "start_blocker": "Host: pick 2 Hunters (1 picked)"}
```
`players`: only the players of this room, in join order.
`countdown` is the seconds left before the round starts (`null` when not counting down).
`host_id` (v6): the player who may change the settings (`null` if nobody is connected).
`settings` (v6): the round time in seconds; v16: `hunter_count` (1–3, default 1), `hunter_mode`
(`"random"`, the default, or `"host"`) and `hunters` (the names the host picked, in pick order; always
`[]` in `"random"` mode), so every player sees the choice and who was picked;
v10: `floors`, the building size (1, 2 or 3; default 2). Every client builds the same house from it.
v12: `map` = `"house"` (Haunted House, the default) or `"maze"` (The Maze); `map_seed` = the seed the
next round's maze is built from (always present; only used by The Maze). `floors` only applies to the
Haunted House; The Maze is always one level.

### Lobby settings (v6, server-side)
- **Host:** the connected player who joined the room first (lowest id; see "Rooms"). When the host leaves,
  the next connected player in join order becomes host and a new LOBBY is sent. The server console can always change the
  settings (`/sethunter <code> <name[,name...]|random>`, `/sethunters <code> <1-3>`, `/settime <code>
  <minutes>`; the code may be left out while only one room exists).
- `LOBBY_SETTINGS {action_id, duration_s, floors?, map?, hunter_count?, hunter_mode?, hunters?}` replaces
  the settings it carries (optional fields omitted = unchanged). The whole message is checked first and
  applied only if every field is valid. NACK reasons:
  `not host` (sender isn't the host), `round in progress` (phase ROUND), `bad duration` (not an integer
  or outside 60–900), `bad floors` (v10: not the integer 1, 2 or 3), `bad map` (v12: not `"house"` or
  `"maze"`), v16: `bad hunter count` (not the integer 1, 2 or 3), `bad hunter mode` (not `"random"` or
  `"host"`), `not enough players` (raising `hunter_count` to N needs at least N + 1 players in the room, so
  one Survivor is always left; lowering it is always allowed), `bad hunters` (`hunters` is not a list of
  names, has a name twice, or more names than `hunter_count`), `unknown player` (a name in `hunters` is not a
  player in the room, case-insensitive), `invalid action` (wrong field types).
- **Map (v12):** a change of `map` rebuilds the room's map right away (`common/maps.py`
  `build_map(map, floors, map_seed)`) and puts everyone back on its spawn area (the entrance hall, or the
  clearing in the middle of The Maze). A `floors` change while The Maze is picked is stored for the house
  and changes nothing now. Logged `MAP by <name>: maze (seed 48213)`. Admin: `/setmap [code] house|maze`.
- **A new maze every round (v12):** when a round ends the server picks a new `map_seed`. On The Maze the
  room's maze is rebuilt from it in the lobby (everyone respawns in the clearing), so every client has
  built it before the next round starts. The seed only comes from the server.
- **Building size (v10):** a change of `floors` makes the server rebuild the room's house right away
  (`common/house_map.py`, `HouseMap(floors)`); everyone is put back on the spawn area in the entrance hall
  (ground floor) and any climb is cancelled, so nobody is left on a floor or a staircase that no longer
  exists. Logged `BUILDING by <name>: 3 floors`. Admin: `/setfloors [code] <1-3>`.
- An accepted change is logged (`SETTINGS by <name>: hunters=2 host [Bob], duration=... s`) and a new LOBBY goes to
  everyone. A change during COUNTDOWN restarts the countdown (3 s) so nobody starts on settings they
  didn't see.
- **Hunter choice (v16):** the mode, the count and the picks stay until the host changes them (no more
  "one round only"). Switching to `"random"` clears the picks. Lowering `hunter_count` below the number of
  picks keeps the first ones. A picked player who leaves the room is removed from the picks (the round is
  then locked with `pick hunters` until the host picks again). `duration_s` stays until changed.
  Defaults: 1 Hunter, `random`, and the server's `--round-duration` (300 s).
- Client presets (v9): 2, 3, 5, 7 and 10 min. v10: the Building row offers 1, 2 and 3 floors. The server still accepts any whole number of seconds
  from 60 to 900 (the admin console's `/settime` uses whole minutes).

### ROUND_START data
```json
{"round": 3, "hunter_id": 2, "hunter_name": "Bob", "hunters": [{"id": 2, "name": "Bob"}, {"id": 5, "name": "Eve"}],
 "your_role": "SURVIVOR", "duration": 300, "head_start": 20, "floors": 2, "map": "house", "map_seed": 48213}
```
`hunters` (v16): every Hunter of this round in pick order; `hunter_id` / `hunter_name` = the first one.
`map`, `map_seed` (v12): the map of this round (the same as `LOBBY.settings`); on The Maze `floors` is 1.
`floors` (v10): the building size of this round (the same as `LOBBY.settings.floors` at the start).
`your_role`: `HUNTER` or `SURVIVOR` (nobody can join during a ROUND, so nobody starts a round as a
Spectator; a caught Survivor becomes a `SPECTATOR` later in STATE).

### ROUND_END data
```json
{"round": 3, "winner": "SURVIVORS", "reason": "time up", "hunter_id": 2, "hunter_name": "Bob",
 "hunters": [{"id": 2, "name": "Bob"}, {"id": 5, "name": "Eve"}], "stats": {"catches": 1, "caught": ["Alice"], "survivors_left": ["Carol"],
           "traps_placed": 3, "traps_triggered": 1, "inspections": 6, "duration_played": 301.2}}
```
`reason`: `all survivors caught`, `survivors left` (the last free Survivor left the room or quit the game,
e.g. BYE, LEAVE_ROOM or an admin kick; the Hunters win, nobody was caught), `time up`, `hunter left`,
`hunter disconnected` (v16: the last Hunter left or timed out), `ended by admin`. A Survivor whose held slot
expires is still reported as `all survivors caught`. `winner` `HUNTER` = the Hunters (all of them) won.
v16: `hunters` = every Hunter at round end (a replaced one is not listed).
v6: `stats.teleports` counts portal uses this round.

## Several Hunters (v16, server-side)
- The host picks **1, 2 or 3 Hunters** (`hunter_count`) and how they are chosen (`hunter_mode`):
  `"random"` (the server picks at round start, rotating, see "Starting a round") or `"host"` (the host
  picks exactly that many players from the lobby list; `LOBBY.settings.hunters` shows the picks to
  everyone). Everyone who isn't a Hunter is a Survivor; there is always at least one Survivor (the
  server refuses a count or a START that would leave none). Only the host can change it; the server
  checks every field.
- **Each Hunter on their own:** their own flashlight cone (`aim`), their own **2 inspections per room per
  visit** (a visit resets only when *that* Hunter leaves and re-enters the room; `STATE.room` shows their
  own budget), their own Sense and Lantern cooldowns (`STATE.abilities`), their own room cooldowns
  (`EVENT room_cooldowns` to them only), and their own freeze: a trap freezes only the Hunter who
  stepped on it, for exactly 15 s, while the others keep hunting. Any Hunter can catch by inspection or by
  touch (with their own cone).
- **Hunters see each other:** each Hunter's STATE always contains every other Hunter (position, `aim`,
  `lantern`), on any floor and in any room. They never receive hidden Survivors, trap positions or the
  owner of a noise; each hears noises and gets `prop_bump` alerts on their own (`prop_bump` goes to every
  Hunter who can hear that bump). Survivors see a Hunter by the usual rules.
- Survivors: `danger` pounds (1.0) when **any** Hunter meets the rule in "STATE fields" (`danger`). A trap can't be placed within 48 px of any
  Hunter; portal and potion destinations and the maze warp keep away from every Hunter and their rooms;
  a breath check starts when any Hunter stands next to the spot.
- Spectators ride along with the first Hunter (sound) and `seen_by_hunter` = seen by **any** Hunter.
- **Win:** the Hunters win when every Survivor is caught; the Survivors win when at least one is left
  when the timer hits 0. A Hunter who leaves or times out doesn't end the round while another Hunter is
  left (see "Slot expiry").
- Logged: `ROUND n START: hunters=[Bob, Eve]`, `ROLE <name> -> HUNTER`, per-Hunter `VISIT`, `TRAP TRIGGERED
  ... <hunter> frozen`, `CAUGHT <victim> by <hunter>`.

## ACTION rules (validated on the server)
Every ACTION is answered with exactly one ACK or NACK carrying the same `action_id`.
Every distance check below ("within 40 px") also requires the **same floor**: a spot, door or
staircase on the other floor is `out of range`. While a player climbs the stairs (0.5 s),
`hide`, `inspect`, `trap`, `lock`, `stairs` and `portal` are refused with `busy climbing`; while a Survivor
teleports (1 s, v6) the same actions are refused with `busy teleporting`; while a Survivor lies in a hole
(v10) they are refused with `fallen` (only `climb_out` works).
| kind | who | conditions (NACK reason if broken) | effect |
|---|---|---|---|
| `hide` | alive, visible Survivor | ROUND, head start included (`no round running`); Survivor (`not allowed for your role`), not caught (`caught`), not hidden (`already hidden`); spot exists (`unknown spot`) within 40 px (`out of range`) and free (`spot occupied`) | Survivor is placed in the spot, cannot move, INPUT ignored |
| `unhide` | hidden Survivor | hidden (`not hidden`) | back to where they stood before hiding |
| `inspect` | Hunter | Hunter (`not allowed for your role`); after head start (`head start`); not trap-frozen (`frozen`); not already inspecting (`busy inspecting`); spot exists (`unknown spot`), in the visit's room (`wrong room`), within 40 px (`out of range`); `inspections_left > 0` (`no inspections left`) | Hunter frozen 1 s, then `inspect_found` + `caught` or `inspect_empty` |
| `breath` | hidden Survivor with a breath check | Survivor (`not allowed for your role`), not caught (`caught`), hidden (`not hidden`); a check is running and `target` is its id as a string (`no breath check`); `t` is a number (`invalid action`) that the server finds plausible (`bad timing`, see "Hold your breath") | ACK, then `EVENT breath_result` with the outcome |
| `sense` | Hunter | Hunter (`not allowed for your role`); after head start (`head start`); off cooldown (`cooldown`) | for 2 s the Hunter hears every Survivor noise on their floor; cooldown 60 s; `EVENT hunter_ability` |
| `lantern` | Hunter | Hunter (`not allowed for your role`); after head start (`head start`); off cooldown (`cooldown`) | flashlight cone 120° instead of 70° for 5 s; cooldown 30 s (counted from use); `EVENT hunter_ability` |
| `lock` | alive, visible Survivor | Survivor (`not allowed for your role`), not caught (`caught`), not hidden (`hidden`); has a lock left, 1 per round (`no locks left`); door exists (`unknown door`) within 40 px of its tiles (`out of range`); not locked already (`door locked`); nobody standing in the doorway (`door blocked`) | the door is shut for 5 s; `EVENT door_locked`, later `door_unlocked` |
| `trap` | alive, visible Survivor | Survivor (`not allowed for your role`), not caught (`caught`), not hidden (`hidden`); `traps_left > 0` (`no traps left`); not on a wall, spot or door tile (`bad position`); not within 24 px of another trap (`too close to another trap`) or 48 px of the Hunter (`too close to the hunter`) | trap placed at the Survivor's position and floor |
| `portal` (v6) | alive, visible Survivor | ROUND, head start included (`no round running`); Survivor (`not allowed for your role`), not caught (`caught`), not hidden (`hidden`), not climbing/teleporting (`busy climbing` / `busy teleporting`); portal exists (`unknown portal`) within 40 px on the player's floor (`out of range`); the player's portal cooldown is over (`cooldown`); at least one destination spot exists (`no free spot`, see "Portals") | a `portal` noise at the portal; the Survivor stays at the portal for **1 s** (INPUT ignored, still visible and catchable), then appears **hidden** in the chosen spot; `EVENT teleported` to that Survivor only; cooldown 20 s from use |
| `stairs` (v5) | alive Hunter or Survivor; in the lobby anyone | **any phase** (the only ACTION also allowed in LOBBY/COUNTDOWN, so players can explore); not a Spectator (`not allowed for your role`, ghosts change floor on their own screen), not hidden (`hidden`); Hunter: after head start (`head start`), not trap-frozen (`frozen`), not inspecting (`busy inspecting`); staircase exists (`unknown stairs`) within 40 px on the player's floor (`out of range`); v11 Hunter: the landing is not in a room on cooldown (`room locked`, see "Hunter room cooldown") | the player climbs for **0.5 s**: INPUT is ignored and they stay visible and catchable on the old floor; then they stand on the staircase's landing on the other floor (`you.climbing` shows the progress) |
| `climb_out` (v10) | Survivor in a hole | ROUND (`no round running`); Survivor (`not allowed for your role`), not caught (`caught`), fallen (`not fallen`) | one press counted (ACK detail `2/5`); a press more than **0.8 s** after the previous one starts again at `1/5`. The 5th press puts the Survivor back where they stood just before falling (ACK detail `climbed out`). See "Holes" |
| `potion` (v12) | Survivor carrying a potion, The Maze | ROUND, head start included (`no round running`); Survivor (`not allowed for your role`), not caught (`caught`), not hidden (`hidden`), not climbing/teleporting/fallen (`busy climbing` / `busy teleporting` / `fallen`); carries a potion (`no potions`); a destination exists (`no free room`) | one potion used; the Survivor is placed at once on a free floor tile of a random room (see "Potions"); `EVENT potion_teleport` to that Survivor only |

Other NACK reasons: `unknown action` (bad `kind`), `invalid action` (bad `target` type), `rate limited`,
`not in a room` (the player left the room before the ACTION, START or LOBBY_SETTINGS was handled).
A hide on a spot reserved by a teleport in progress gets `spot occupied`.
An ACTION without a valid `action_id` cannot be answered: it is logged and ignored.

### Server-side validation
- **Flood limit:** a joined client may send at most **200 messages per second** in total (all types,
  `TOTAL_MSG_LIMIT` in `server/server.py`). Extra messages are ignored; the first violation each second is
  logged (`RATE LIMIT ... more than 200 messages/s`) and counted in STATS. The per-type limits (INPUT 60/s,
  ACTION 10/s, dropped beyond 20/s) apply on top of it.
- INPUT: `dx`, `dy` must be finite numbers; clients normalise diagonals. A vector longer than 1.01
  (1 % slack for rounding) is a **speed violation**: logged,
  then normalised. Movement is always `direction × server speed × dt`, so a client cannot move faster.
- **Speeds** (server-side, `common/config.py`, tiles of 48 px per second): there is no walk or run
  key, everyone always moves at the run speed. Survivor **4.0** (192 px/s), sneaking **1.5** (72 px/s);
  Hunter **5.0** (240 px/s): faster than Survivors in every mode, so a seen Survivor cannot outrun him.
  The walk speeds (Survivor 3.0, Hunter 3.8) are in the config for tuning but no input selects them.
- v10: a Survivor in a hole cannot move: INPUT is ignored (and their `dx`, `dy` set to 0) until they climb out.
- Range (40 px), inspection count (2 per visit), trap count (2 per round), roles and phases are all
  checked on the server for every ACTION. Violations are logged and answered with NACK; they never
  crash or disconnect the client.

- **Visits:** the visit room is the last *room* tile the Hunter stood on (door tiles don't count).
  Entering a different room starts a new visit with 2 inspections. Leaving and re-entering a room
  is a new visit; the counter never resets inside one visit. Room ids are unique across both
  floors, so taking the stairs always leaves the room (coming back down is a new visit).
  v6: going through a side door straight into the neighbouring room is a new visit too.
- v11 **Room cooldown:** see "Hunter room cooldown". A Hunter blocked at a doorway keeps his visit
  counter: he never entered, so no new visit starts.
- An inspection uses up one of the visit's inspections when it starts.
- Refused actions are logged on the server with their reason (`NACK ...`).
- **Catch by touch:** a Survivor who is visible to the Hunter (see below, so on the same floor) and
  within 32 px of the Hunter is caught. A trap-frozen Hunter cannot catch.
- **Traps:** when the Hunter comes within 24 px of a trap **on the same floor**, the trap is used up
  and the Hunter is frozen for exactly 15 s. Trap spacing (24 px) and "too close to the hunter"
  (48 px) also only count on the same floor.

## STATE fields
```json
{"tick": 1234, "phase": "ROUND", "role": "HUNTER",
 "time_left": 212.4, "head_start_left": 0.0,
 "frozen_until": 1765526415.5, "frozen_left": 9.3,
 "you": {"id": 2, "name": "Bob", "x": 912.0, "y": 624.0, "floor": 0, "room": "entrance_hall",
         "role": "HUNTER", "alive": true, "hidden": false, "connected": true, "spot_id": null,
         "traps_left": 0, "aim": 1.57, "torch": true, "lantern": false,
         "inspecting": {"spot_id": "kitchen_cupboard_1", "left": 0.4},
         "breath": null, "locks_left": 1, "climbing": null,
         "portal_ready_in": null, "teleporting": null, "fallen": null, "potions": null},
 "visible_players": [{"id": 2, "name": "Bob", "x": 912.0, "y": 624.0, "floor": 0,
                      "room": "entrance_hall", "role": "HUNTER", "hidden": false, "connected": true,
                      "aim": 1.57, "torch": true, "lantern": false}, ...],
 "my_traps": [{"id": 7, "x": 400.0, "y": 600.0, "floor": 1, "owner_id": 3}],
 "room": {"id": "kitchen", "inspections_left": 1, "max": 2, "inspected": ["kitchen_cupboard_1"]},
 "danger": null, "filtered": 3, "net": {"dropped_snapshots": 0},
 "noises": [{"id": 812, "x": 1210, "y": 455, "floor": 0, "strength": 0.62, "kind": "step",
             "via_stairs": false},
            {"id": 813, "x": 980, "y": 610, "floor": 0, "strength": 1.0, "kind": "bump",
             "via_stairs": false, "material": "bone", "loud": true}],
 "abilities": {"sense": {"ready_in": 41.5, "active_left": 0.0},
               "lantern": {"ready_in": 0.0, "active_left": 0.0}},
 "locked_doors": [{"id": "door_entrance_hall_kitchen", "left": 3.2}],
 "survivors": {"left": 2, "total": 3},
 "potions": []}
```
- `potions` (v12, everyone): the potions still lying on the map (`[]` on the Haunted House and outside
  a ROUND). Part of the map, like portals: the Hunter sees them too.
- `you.potions` (v12): Survivors on The Maze only (else `null`): potions carried (`held`), picked up this
  round (`collected`) and the limit (`max`, 2). Shown as a potion icon with a count on the HUD.
- `survivors` (v9, everyone, `null` outside a ROUND): Survivors still free and Survivors at round start
  in this room. Public: the same count is already in every EVENT `caught` (`survivors_left`); it never
  says who or where. Shown as skull icons on the HUD.
- `floor` (v5) on `you`, `visible_players[]`, `my_traps[]` and `noises[]`: `0` = ground floor,
  `1` = first floor, `2` = second floor (v10, only in a 3-floor building). `x`, `y` are in the same pixel coordinates on both floors (the floors are
  stacked, so a staircase has the same `x`, `y` upstairs and downstairs).
- `you.climbing` (v5): `{"to": 1, "left": 0.3}` while this player is on the stairs (`to` = floor
  they arrive on, `left` = seconds), else `null`. The client fades the screen during it.
- `you.portal_ready_in` (v6): Survivors only (else `null`): seconds until this player can use a portal
  again (0 = ready). Shown on the HUD.
- `you.teleporting` (v6): `{"portal_id": "portal_hallway_west", "left": 0.6}` during the 1 s teleport,
  else `null`. The destination is **not** in it (it is only sent in `EVENT teleported` on arrival).
- `you.fallen` (v10): `{"hole_id": "hole_kitchen", "presses": 2, "needed": 5}` while this Survivor lies
  in a hole (`presses` = SPACE presses counted so far), else `null`. The client shows the climb-out bar.
- `visible_players[].fallen` (v10): `true` while that Survivor lies in a hole (only present then). It
  follows the normal visibility rules: whoever can see the Survivor sees them in the hole.
- `visible_players[].teleporting` (v6): `true` while that player is teleporting (only present then), so
  whoever sees them can draw the effect.
- `visible_players[].connected`: `false` while that player's connection is lost (slot held).
- `visible_players[].seen_by_hunter` (v4, **Spectators only**): `true` if this player is in the
  Hunter's own STATE this tick. Ghosts use it to watch "through the Hunter's eyes" without the
  client computing any visibility itself.
- `filtered`: how many players exist that are **not** in this STATE (removed by visibility rules);
  shown in the F3 network HUD.
- `net.dropped_snapshots`: STATE messages the server dropped for this client because its send
  queue was backed up (since it connected).
- `phase`: `LOBBY`, `COUNTDOWN`, `ROUND`. `role`: `NONE` (lobby), `HUNTER`, `SURVIVOR`, `SPECTATOR`.
- `time_left`: seconds of round time left (`null` outside a round); `head_start_left`: seconds of
  head start left (0 after it).
- `frozen_until`: server wall-clock time when the Hunter's trap freeze ends (`null` if not frozen).
  Laptop clocks differ, so clients should display `frozen_left` (seconds) instead.
- `you.inspecting`: the inspection in progress (`null` otherwise). `you.aim` is the stored aim angle;
  `you.torch` (v17) whether the server has your torch on. `you` also carries the same `connected` field
  as `visible_players[]`, and `lantern` for a Hunter. The example is a Hunter on the Haunted House, so
  `portal_ready_in` and `potions` (Survivor-only fields) are `null` and `STATE.potions` is `[]`
  (potions exist only on The Maze: `[{"id": 3, "x": 1500.0, "y": 960.0}, ...]`).
- `you.breath` (v4): the running breath check of this hidden Survivor, else `null`:
  `{"id": 4, "window": [0.82, 1.12], "sweep": 1.6}`. Only that Survivor ever receives it.
- `visible_players` always includes the receiver (when alive). v17: `aim` and `torch` are present for
  every player (clients draw each visible player's torch beam); `lantern` (v4: Lantern active, draw the
  120° cone) only for Hunters.
- `abilities` (v4, Hunter only, else `null`): seconds until each ability can be used again
  (`ready_in`, 0 = ready) and how long it still runs (`active_left`).
- `locked_doors` (v4, everyone): doors that are locked right now and the seconds left.
  `you.locks_left`: door locks this Survivor can still use this round (0 or 1).
- `my_traps`: Survivor = their own unused traps; Spectator = all traps; Hunter = always `[]`.
- `room`: for the Hunter, the current visit (`inspections_left` of `max` 2, spots already
  inspected). For everyone else `{"id": <current room>, "inspections_left": null, ...}`.
- `danger` (v4, alive Survivors only, else `null`; replaces v3's `hunter_distance` bucket): the heartbeat,
  for the heart on the HUD, the heartbeat sound and the red vignette. **v19: only two values.**
  `1.0` = **pounding**: a Hunter is on the same floor within `POUNDING_RANGE` = 160 px (about 3.3 tiles; the
  same distance where the old ramp reached 0.75), walls ignored, **or** the v18 wall rule below fires.
  `0.0` = **calm**: every other case, including any Hunter on another floor. With several Hunters, any one of
  them can make it pound. It never contains the Hunter's position; a hidden Survivor gets it too.
  (Before v19 it was `1 − distance / 640` in steps of 0.05, shown as calm/fast/racing/pounding.)
  **v18 behind the wall:** if a Hunter is in the *neighbouring* room or hallway (his `regions_at` and the
  Survivor's don't overlap, both non-empty, same floor) and **both** are near the wall or door between them,
  `danger` is `1.0` straight away (the client's "pounding", no ramp). "Near" = some tile of the other one's
  room (a doorway tile counts for both of its rooms) has its centre within `WALL_DANGER_REACH` = 4 tiles
  (192 px) of you, walls ignored, so about 3 tiles from the wall (`visibility.near_region` /
  `behind_the_wall`). Every other case (same room, a shared doorway, other floor, either of them further
  away) uses the distance rule above. The server logs `WALL HEARTBEAT ON <name>` / `WALL HEARTBEAT off <name>`
  when it starts/stops for a Survivor. The client beats softly every 1.2 s when calm and loudly every 0.65 s
  when pounding, and plays a beat at once when `danger` goes from calm to pounding.
- `noises[]`: the noises this player can hear right now, see "Noise". Never contains player ids.

## Visibility rules for STATE (server-side, `server/visibility.py`)
- **Lobby / countdown:** everyone sees everyone.
- **Floors (v5):** during a ROUND the Hunter and Survivors only ever receive players **on their own
  floor** (a player climbing the stairs is still on the old floor until they arrive). Walls, cones
  and line of sight are per floor.
- **Hunter receives:** themselves, plus Survivors that are *not hidden* AND inside **their own torch beam**
  (v17: 70°, or 120° while their Lantern burns; as long as the map's torch, see "Torch sight") with line
  of sight (rays blocked by wall tiles; doors and furniture don't block). Torch off (v17): no Survivors at
  all. No Survivors during the head start. Never trap positions, never hidden Survivors.
  v16: every other Hunter, always (any room, any floor, also in the head start): Hunters see each other.
  A Hunter never receives what another Hunter's torch shows.
- **Survivor receives:** themselves, other non-hidden Survivors within their light radius (150 px)
  with line of sight, their own traps, and the `danger` value. Hidden Survivors are invisible to other
  Survivors too. Hunters (v17, replaces "in line of sight within 640 px"):
  - **not hiding:** a Hunter only inside **their own torch beam** (60°, the map's torch length) with line
    of sight. Torch off: never.
  - **hiding (in a spot):** a Hunter in **the same room** as the spot (a real room, not a hallway or The
    Paths), or within **2.5 tiles** (120 px, `HIDDEN_SEE_HUNTER_TILES`) of the spot, **through walls**, on
    the same floor. No torch needed (the torch setting doesn't matter while hidden).
- **Rooms (v14 Haunted House, v15 The Maze too; ROUND only):** every Hunter and Survivor has a *region*: the room
  or hallway they stand in (`HouseMap.room_at`), or both rooms/hallway of the door whose doorway tile
  they stand on. Another Hunter or Survivor is sent to them only if the two share a region **and** the
  rule above (cone / light radius / line of sight) also passes. v17 exception: a hiding Survivor's rule
  (same room or 2.5 tiles through walls) ignores regions. So from a hallway nobody inside a room
  is ever sent, even in the cone through an open door; from inside a room nobody in a neighbouring
  room is sent, through a doorway or a side door. Same rule for the Hunter and Survivors. Not
  affected: noises (and the Hunter's `prop_bump` alerts), `danger`, catches, inspections, traps, the
  lobby and countdown, Spectators, the warp and potions. v15: on The Maze every room is a region and
  everything outside the rooms (`maze_paths`) is one region, like a hallway; a maze doorway counts as both
  its room and the paths. `seen_by_hunter` follows the Hunter's rule, so ghosts
  riding along see only his region. The client draws the inside of every room outside your region(s)
  as dark (fog of war) and fades it in or out (~0.35 s) when you enter or leave; walls, doors and
  doorways stay visible.
- **Spectator (ghost) receives:** everything (all players with their `hidden` flag, all traps, other
  ghosts), each player marked with `seen_by_hunter`, and the noises the Hunter hears. Survivors and
  the Hunter never receive spectators. By default the ghost client follows the Hunter (and the
  Hunter's floor) and shows only what the Hunter sees (`seen_by_hunter`); Tab switches to a free
  camera that shows everything on one floor, and Page Up / Page Down switch that floor.

## Torch sight (v17, server-side)
- Every Hunter and Survivor has a torch: `INPUT.aim_angle` aims it (mouse), `INPUT.torch` switches it (L,
  default on, reset to on at round start). The server keeps both on the Player (`aim`, `torch`).
- **Beam length** = the map's torch length: **4.5 tiles (216 px) on the Haunted House, 7 tiles (336 px) on
  The Maze** (`config.TORCH_TILES_HOUSE` / `TORCH_TILES_MAZE`, `HouseMap.torch_range`). Width: Hunter 70°
  (120° while the Lantern burns), Survivor 60° (`SURVIVOR_TORCH_ANGLE`). Line of sight: wall tiles block,
  doors and furniture don't.
- The beam is what decides sight between the roles (see "Visibility rules"); touch catches use the Hunter's
  beam as before, so a Hunter with the torch off catches nobody by touch (inspections still work).
- Clients draw their own beam and the beams of the players they receive, with the same lengths and angles.
  The client-side flicker of a Survivor's torch is only a look: the server counts the torch as on.

## Noise (v4, server-side)
Noises are short-lived sounds the server creates during a ROUND. Each one is kept for **0.6 s** and
sent in the `noises` list of every STATE whose receiver can hear it, so a dropped STATE loses nothing.
```json
{"id": 812, "x": 1210, "y": 455, "floor": 0, "strength": 0.62, "kind": "step", "via_stairs": false}
```
- `id`: a noise counter (not a player id), so the client draws each ripple once even though it is in
  several STATEs. `x`, `y`: the source blurred by up to ±12 px. `strength`: 0..1, how loud it is
  where the listener stands. `kind`: `step`, `breath`, `door`, `portal` (v6), `bump`, `rattle`, `stairs` (v7)
  or `fall` (v10).
  `material` and `loud` are only present on `bump`. `floor` (v5): where the ripple is
  drawn. `via_stairs` (v5): `true` for a muffled noise from the other floor (see below).
- Noises are **non-critical**: they live in STATE, which may be dropped; the client uses them for
  ripples and positional sounds only (see "Sounds").
- **No player ids, names or roles** are ever sent with a noise: the listener learns *where*, not *who*.
- **Footsteps:** a Survivor who actually moves makes a `step` every 0.35 s. Running (not sneaking)
  carries **420 px** through walls. Sneaking (`INPUT.sneak`) moves at 72 px/s instead of 192 and its
  steps are silent (range 0). Hidden Survivors don't move, so they make no steps. **v22:** a `step` is
  only sent to a Hunter while their **Sense** runs (and to the ghosts while the first Hunter's does): in
  normal play nobody receives footstep positions, so no footstep marks are drawn.
- **Bump (v7, v22):** a moving Survivor (pressing a direction; not hidden, not climbing or teleporting,
  and not within 0.5 s of `hide`/`unhide`) makes a `bump` when the server stops them against a hiding
  spot's furniture (a table, a wardrobe...) or a staircase, or (v13) when their body first touches a
  decorative prop that makes a sound (the prop's tiles shrunk by 10 px; see "Decorative props"). Walls and
  doors never bump. It is placed at that object. `material`: `bone`, `soft`, `wood`, `glass`, `cardboard`,
  `porcelain`, `metal`, `cloth`, `chain` or `stone` (v13). v22: it carries **1440 px = 30 tiles**
  (`BUMP_HEARING_TILES`, `loud: true`), or **288 px = 6 tiles** while sneaking (`loud: false`), and there is at most **one bump
  per Survivor every 1.0 s** (`BUMP_NOISE_COOLDOWN`), whatever was bumped, so sliding along a table makes
  one bump a second. Who hears it:
  - the **Survivor who made it**: always, at strength **0.5** (`OWN_BUMP_STRENGTH`), whatever the distance,
    as long as they are on the bump's floor (also during the head start);
  - each **Hunter on the same floor within that range** (through walls), with the normal strength
    `1 − distance / range` (at least 0.15), not during the head start; v22: **never** up/down a
    staircase, and Sense does not extend the range;
  - nobody else: other Survivors never hear it (ghosts hear what the first Hunter hears).
- **Prop-bump alert (v13, v22):** every bump a Hunter hears (same floor, in range, not during the head
  start) is also sent to **that Hunter only** as a reliable `EVENT prop_bump` at the noise's (blurred)
  position. His client shows it as a red dot on his radar that fades over 3 s. v22: furniture and stairs
  bumps send it too (before v22 only decorative props did).
- **Rattle (v7):** anyone pushing against a locked door makes a `rattle` at the door that carries
  **400 px**, heard by everyone in range; at most once per door per second.
- **Stairs (v7):** starting a climb makes a `stairs` noise at the staircase on the floor being left,
  carrying **400 px**, heard by everyone in range (the climber too).
- **Fall (v10):** a Survivor falling into a hole makes a `fall` noise at the hole that carries **700 px**.
  It is a Survivor noise like footsteps: the Hunter hears it through walls by range (and faintly up/down a
  staircase), Sense makes no difference to it, other Survivors don't hear it. The faller learns about it
  from `EVENT fell` instead.
- **Who hears what:** the Hunter hears Survivor noises within their range, through walls, with
  `strength = 1 − distance / range` (at least 0.15). **Door creaks**, **portal hums** (v6), **rattles** and
  **stairs** (v7) are heard by everyone within range (Hunter and Survivors, including whoever made them).
  A Survivor also hears their **own bumps** (strength 0.5, see "Bump"). Survivors hear nothing else.
- **Portal (v6):** using a portal makes a `portal` noise at the **departure** portal that carries
  **600 px**. Arrival is silent.
  During the head start the Hunter hears nothing. Spectators hear what the Hunter hears.
- **Sense** (Hunter ability): while it runs, the Hunter hears *every* Survivor noise **on their
  floor**, whatever the range, including silent sneaking steps, with a strength of at least 0.25.
  v22: except bumps (range rule only) and falls (loud enough already).
- **Floors (v5):** all of the above only works on the same floor. The one exception: a Survivor
  noise on the other floor reaches the **Hunter** (and so the ghosts) up or down a staircase if
  `distance(source, staircase) + distance(staircase, Hunter) ≤ range`. v10: only a floor right above or
  below (a staircase links exactly those two floors); nothing is heard two floors away. It is sent **at that
  staircase** (its centre, `floor` = the Hunter's floor), with a fixed faint strength of
  **0.15** and `via_stairs: true`: the Hunter learns "someone is up/down there, near these stairs",
  never where. Sense does not change this. Survivors never hear the other floor. v22: bumps never come
  through the stairs, and steps only while Sense runs.

## Decorative props (v7, shared)
`common/props.py` holds the decorative props (counters, rugs, lamps...) and the haunted decoration
(skeletons, glass, chains...), placed by a fixed seed, so the server and every client have the same
layout. Props never block movement or sight and are never hiding spots. Their only effect on the game
is the `bump` noise above (v13: and the Hunter's `prop_bump` alert). Silent props: blood, handprints,
cobwebs, rugs and wall pieces. v13: chains are `chain`, maze rubble is `stone`.

## Sounds (client only, no wire messages)
The client plays sounds only from what it already receives: `noises[]` (positional: volume by
distance, left/right pan by direction, muffled when `via_stairs`), EVENTs (`caught`, `trap_triggered`,
`teleported`, `inspect_found`/`inspect_empty`), ACK/NACK, LOBBY.countdown, ROUND_START/ROUND_END, and
its own STATE (`you`, `danger`, whether the Hunter is in `visible_players`). Nothing about sound is
ever sent to the server. Survivors' footsteps make **no sound**: a `step` noise (v22: only received
while Sense runs) is only drawn as a ripple; the client plays nothing for it and no own-footstep sounds. The Hunter's
heavy steps are a client sound for Survivors who see him or whose `danger` is changing.
v10 (still client only): `EVENT fell` plays a crash and a groan for the faller; a `fall` noise plays the
crash where the Hunter hears it. Menus and the room lobby play their own menu track and crossfade (2 s)
to the in-game music at `ROUND_START`, and back at `ROUND_END` or on leaving the room. Button sounds
(hover, press, back, error) follow the SFX volume.
v12 (client only): The Maze plays its own ambience (wind, distant howls, dripping water, creaking wood)
under the same in-game music; `EVENT warped` plays a whoosh with a quick dark fade, potions a pick-up
chime and a drink sound.
v13 (client only): the Hunter's HUD has a small round radar (top right) that shows nothing but
`prop_bump` blips: a red dot at the bump's spot relative to him, pulsing and fading over 3 s (v22: the rim
is the 30-tile bump range, drawn on a square-root scale so near dots don't bunch in the centre). It never
shows live positions; Survivors and Spectators have no radar. `prop_bump` plays no sound of its own
(the `bump` noise already does); `bump_chain` and `bump_stone` are new sounds.

## Floors and stairs (v5, v10: 1–3 floors, server-side)
The house (`common/house_map.py`, map `house_v4`) has 1, 2 or 3 floors of 44 × 30 tiles (48 px), stacked
on the same coordinates (`floors` in the lobby settings; default 2). A smaller building is the bigger one
with the top floors left out, so ids and positions never change with the size. Every room, hiding spot,
door, hole and trap belongs to exactly one floor; room and spot ids are unique across the whole house, so
an id alone says which floor it is on.

| floor | rooms (id) |
|---|---|
| 0 Ground floor | `entrance_hall`, `living_room`, `kitchen`, `dining_room`, `bathroom`, `storage_room`, `garage` |
| 1 First floor | `hallway`, `master_bedroom`, `kids_bedroom`, `guest_bedroom`, `upstairs_bathroom`, `study`, `attic_access` |
| 2 Second floor (v10) | `upper_hallway`, `library`, `top_bathroom`, `nursery`, `old_chapel`, `dusty_bedroom`, `storeroom` |

Each room has **5–6** hiding spots (v6; `<room>_<kind>_<n>`, e.g. `kitchen_fridge_side_1`): 40 per floor.
Kinds that fit the room: `bed`, `under_bed`, `wardrobe`, `broken_closet`, `curtain`, `bathtub`,
`shower_curtain`, `cupboard`, `sofa`, `desk`, `bookshelf`, `boxes`, `coffin`, `dresser`, and so on (the
client draws each kind; unknown kinds fall back to a crate).

## Portals (v6, server-side)
- 2 portals in each hallway, one at each end corner: `portal_entrance_hall_west`,
  `portal_entrance_hall_east` (ground floor), `portal_hallway_west`, `portal_hallway_east` (first floor),
  v10: `portal_upper_hallway_west`, `portal_upper_hallway_east` (second floor). Only the portals and
  destination spots of the floors in the building exist (2, 4 or 6 portals).
  A portal is a 1-tile floor marker: it does not block movement or sight. Everyone (the Hunter too) sees
  where portals are, because they are part of the map; only Survivors can use them.
- **Destination**, chosen by the server when the portal is used: a random room on **any floor of the
  building**, then
  a random hiding spot in it, such that the room is not the Survivor's current room and not the room the
  Hunter is in; the spot is not occupied, not reserved by another teleport, not being inspected; and, on
  the Hunter's floor, it is more than **400 px** from the Hunter. The spot is reserved for the 1 s
  teleport.
- After 1 s the Survivor is in that spot, **hidden** (exactly as after `hide`; `unhide` puts them on a free
  tile next to the spot). If they are caught during the 1 s the teleport is cancelled and the reservation is
  dropped. A disconnect doesn't stop a teleport that has started.
- Cooldown: **20 s per player**, from the moment of use; reset at round start.
- Logged: `PORTAL <name> <portal> -> <spot> (<room>, floor <n>)`.

- **Staircases (v10):** stairs stand **only in the hallways** (`entrance_hall`, `hallway`,
  `upper_hallway`), never in a room, and only in the middle part of the hallway: neither the stairs nor
  the tiles beside them are across a wall from a **corner room** (living room, kitchen, garage, storage
  room and the rooms above them). Each pair of floors that touch is linked by **2** staircases:
  `stairs_0_west`, `stairs_0_east` (ground ↔ first floor) and, in a 3-floor building, `stairs_1_west`,
  `stairs_1_east` (first ↔ second floor). A 1-floor building has no stairs. A staircase is solid
  furniture at the same `x`, `y` on its two floors only; it does not block sight. Each end has a
  **landing** (a free floor tile next to it) where a climber arrives; stairs never block a doorway.
- `ACTION stairs` (see the table above) takes 0.5 s, then puts the player on the landing of the
  same staircase on its other floor (up from its lower floor, down from its upper floor). The server logs `STAIRS <name> <room> -> <room>`.
- Players spawn in the entrance hall (ground floor); the Hunter starts each round there.
- Other-floor noise (v10): the distance between floors goes through the stairs, and only a floor right
  above or below counts (see "Noise"). `danger` does not cross floors: since v19 a Hunter on another floor
  always means calm (0.0).
- A disconnected player keeps their floor; a climb that was running finishes normally.

## Holes (v10, server-side)
- About half of the rooms have **one hole** in the floor, 1 tile, near the middle of the room
  (`common/house_map.py` `HOLE_ROOMS`, placed by `HouseMap._place_holes`: id `hole_<room>`): never in a bathroom or hallway, never on a hiding
  spot, staircase or portal, and at least 2 tiles from every door so it never blocks a doorway. A hole is
  part of the map, like a portal: everyone sees where it is; it does not block movement or sight.
- **Falling:** only a Survivor who is *running* (moving, not sneaking) falls in, when their centre comes
  within **18 px** of the hole's centre during a ROUND (head start included). Sneaking Survivors cross the
  edge safely and the **Hunter never falls**. Nobody falls in the lobby, while hidden, climbing or
  teleporting, or within 1.5 s of climbing out.
- On a fall the server: puts the Survivor at the hole's centre and stops them (INPUT ignored), makes a
  `fall` noise (see "Noise"), sends `EVENT fell` to that Survivor only and logs `FELL <name> hole_<room>`.
- **Climbing out:** 5 quick `ACTION climb_out` presses (SPACE), each within 0.8 s of the previous one.
  The Survivor then stands where they were just before the fall. Until then they stay visible and can be
  caught by touch as usual (the Hunter does not need to see the hole, only the Survivor).
- A hole never moves anyone to another floor. `ROUND_END`, a catch or a new round clear the fall; a
  disconnected Survivor stays in the hole (RESUME keeps it).

## Hunter room cooldown (v11, server-side)
- When the Hunter leaves a room (the last room he stood on changes to a hallway or another room; door
  tiles don't count), that room is **shut to him for 10 s** (`HUNTER_ROOM_COOLDOWN` in
  `common/config.py`), measured in server time. Each room has its own timer. Only in a ROUND (head start
  included); hallways (`entrance_hall`, `hallway`, `upper_hallway`) and stairs never get one.
- While a room is shut, its door tiles are solid **for the Hunter only**: he stops at the doorway as at a
  wall, side doors included, and his centre can never enter that room. Survivors (people and bots) are
  never blocked. A bot Hunter follows the same rule as a person.
- No other way in: portals are Survivor-only, and a staircase whose landing lies in a shut room
  refuses the Hunter's `ACTION stairs` with `room locked` (no current map does this). Survivor portal
  destinations are not affected.
- Cleared at round start, at round end and when a new Hunter replaces a disconnected one.
- v16: **per Hunter**: each Hunter has their own list (a room Bob left is shut to Bob only) and gets
  their own `EVENT room_cooldowns`.
- Logged: `ROOM COOLDOWN <hunter> left <room>: locked for 10 s`, `ROOM OPEN <room>`,
  `ROOM BLOCKED <hunter> at <door>` (at most once per 2 s per door).

## The Maze (v12, server-side)
- `map: "maze"` builds `common/maze_map.py` `MazeMap(map_seed)`: one level of 58 × 40 tiles (48 px),
  `floor` is always 0. Winding paths (2 tiles wide, with loops) lead to **10–12 rooms** spread over the
  area. Each room is an irregular shape (L, T, cross, crooked polygon, round cave...) made of tiles, with
  1–2 doorways (`Door`s: they creak and can be locked like house doors). Room ids are `maze_<name>`
  (e.g. `maze_bone_pit`); everything outside the rooms is `maze_paths`, which counts as a hallway.
  Everyone spawns in the clearing in the middle.
- The same seed always builds the same maze, on the server and every client. The generator checks that
  every room, doorway, path tile and hiding spot can be reached from the clearing; if not, it tries
  `seed + 1`, and so on.
- Hiding spots: 2–4 in each room and a few along the paths, kinds `crate`, `stacked_boxes`,
  `broken_wardrobe`, `overturned_table`, `barrel`, `rusty_locker`, `rubble_pile`, ids
  `<room>_<kind>_<n>`. They follow the normal hiding and inspection rules (a Hunter visit to
  `maze_paths` covers the spots along the paths).
- About half the rooms have a hole (same rule as the house). No portals and no stairs: `ACTION portal`
  and `ACTION stairs` get `unknown portal` / `unknown stairs`.
- Every other rule works the same on both maps: visits and inspections, the Hunter room cooldown,
  catching, traps, locks, breath checks, noise, abilities, falling, and (v15) room visibility (see
  "Visibility rules": from the paths nobody inside a room is sent, from a room nobody outside it).

## Room exit warp (v12, The Maze only, server-side)
- When a Survivor's room changes from a maze room to `maze_paths` (they walked out through a doorway)
  during a ROUND (head start included), the server moves them **at once** to the path tile just outside a
  doorway of a **different** room: a free floor tile (not a wall, hiding spot, hole or doorway), at least
  **400 px** from the Hunter (`WARP_MIN_HUNTER_DISTANCE`); if no doorway is that far, the one farthest
  from the Hunter. Standing outside a room never warps again.
- `EVENT warped` goes to that Survivor only. No noise; the Hunter only sees them vanish if they were in
  his view. Logged `WARP <name> <from room> -> outside <to room> (<door>)`.
- The Hunter is never warped, and neither are bots (`HELLO.bot`); they leave rooms normally.

## Potions (v12, The Maze only, server-side)
- At ROUND start the server places **2 per Survivor** (at least 4, at most 12) potions on random free
  floor tiles, on the paths and in rooms (not on spots, doorways, holes or in the spawn clearing). Ids
  count from 1 per round. They are in every STATE (`potions`) until picked up, and never come back.
- **Pick-up:** a Survivor (caught, hidden, climbing, teleporting or fallen ones can't) whose centre comes
  within **24 px** picks it up, if they have picked up fewer than **2 this round** (`POTIONS_PER_ROUND`);
  otherwise they walk over it. The Hunter never picks potions up. `EVENT potion_picked` to that
  Survivor; logged `POTION PICKED <name> #<id> (1/2)`.
- **Drink:** `ACTION potion` (key Q). The Survivor is placed at once on a free floor tile of a random
  room: not their current room, not the Hunter's room, at least 400 px from the Hunter, not a hiding spot,
  hole or doorway. `EVENT potion_teleport` to that Survivor only; logged
  `POTION <name> <room> -> <room>`. No noise.
- Held and collected potions reset at round start.

## Doors (v4, server-side)
- The doors are pairs of door tiles from `common/house_map.py`, **10 per floor** (10, 20 or 30 doors in a
  1-, 2- or 3-floor building). Their ids name the two rooms they join, sorted:
  ground floor `door_entrance_hall_living_room`, `door_dining_room_entrance_hall`,
  `door_entrance_hall_kitchen`, `door_entrance_hall_garage`, `door_bathroom_entrance_hall`,
  `door_entrance_hall_storage_room`, `door_dining_room_living_room`, `door_dining_room_kitchen`;
  first floor `door_hallway_master_bedroom`, `door_hallway_upstairs_bathroom`,
  `door_hallway_kids_bedroom`, `door_guest_bedroom_hallway`, `door_hallway_study`,
  `door_attic_access_hallway`, `door_master_bedroom_upstairs_bathroom`, `door_guest_bedroom_study`.
- **Side doors (v6):** rooms next to each other on the same side of a hallway are joined directly:
  new in v6 are `door_bathroom_garage`, `door_bathroom_storage_room` (ground floor),
  `door_kids_bedroom_upstairs_bathroom` and `door_attic_access_study` (first floor). They creak, can be
  locked and count for visits like every other door.
- Second floor (v10, 3-floor building only): `door_dusty_bedroom_old_chapel`, `door_dusty_bedroom_storeroom`,
  `door_dusty_bedroom_upper_hallway`, `door_library_top_bathroom`, `door_library_upper_hallway`,
  `door_nursery_top_bathroom`, `door_nursery_upper_hallway`, `door_old_chapel_upper_hallway`,
  `door_storeroom_upper_hallway`, `door_top_bathroom_upper_hallway`.
- **Creak:** when someone steps into an empty doorway (Hunter or Survivor), the door opens with a
  `door` noise at its centre that carries **600 px** (300 px if that Survivor is sneaking). A door
  creaks at most once every 1.5 s.
- **Lock:** each Survivor can lock one door per round (`ACTION lock`). For **5 s** the door is solid
  for everyone and blocks sight like a wall. Then it unlocks by itself.

## Hold your breath (v4, server-side)
- When the released, connected Hunter comes within **72 px** of the spot a connected Survivor hides
  in (on the same floor), the server starts a **breath check** for that Survivor and puts it in their `you.breath`.
- The client shows a marker sweeping from 0 to `sweep` (1.6 s) seconds, measured from the moment it
  first sees this check id, and a green zone `window` = [a, a + 0.3] with a random a in [0.5, 1.2].
- The player presses Space: the client sends `ACTION breath {target: "<id>", t: <seconds since it
  saw the check>}`. The timing is measured on the client so that Wi-Fi delay doesn't punish anyone.
- **The server decides.** With `elapsed` = server time since the check started (it includes the
  network delay both ways), `t` is plausible only if `t ≤ elapsed + 0.05` (not from the future) and
  `elapsed − t ≤ 1.0` (at most 1 s of lag). Implausible → `NACK "bad timing"` (the check keeps running).
  Plausible: success if `a ≤ t ≤ a + 0.3`, otherwise a fail.
- No valid answer within `sweep + 1.0` s → fail (`too slow`).
- A fail makes a `breath` noise at the spot (carries **520 px**, heard by the Hunter like any noise).
  Either way the result is `EVENT breath_result` and the next check for this Survivor can start
  5 s later. Leaving the spot, being caught or losing the connection cancels a check (no noise).

## EVENT kinds
| kind | fields | sent to |
|---|---|---|
| `join` | player_id, name | everyone else |
| `leave` | player_id, name, reason (`bye`, `timeout`, `connection lost`, ...) | everyone |
| `caught` | player_id, name, victim_name (v8, = name), by (`touch`/`inspect`), hunter_id, hunter_name (v8; v16: the Hunter who caught them), survivors_left | **everyone**, incl. Spectators and the victim; critical (never dropped) |
| `inspect_found` | spot_id, player_id, name | everyone |
| `inspect_empty` | spot_id, inspections_left | the inspecting Hunter and Spectators |
| `trap_triggered` | trap_id, owner_id, owner_name, freeze_seconds (15), hunter_id, hunter_name (v16: who stepped on it, only they are frozen) | everyone (no position) |
| `hunter_unfrozen` | hunter_id | everyone |
| `player_disconnected` | player_id, name, resume_window | everyone else (connection lost, slot held) |
| `reconnect` | player_id, name | everyone else (RESUME succeeded) |
| `door_locked` | door_id, seconds (5) | everyone |
| `door_unlocked` | door_id | everyone |
| `hunter_ability` | ability (`sense`/`lantern`), seconds, hunter_id (v16) | everyone (Survivors get a warning) |
| `breath_result` | success (bool), reason (`held`, `missed`, `too slow`) | that Survivor and Spectators |
| `hunter_replaced` | old_hunter_id, old_hunter_name, hunter_id, hunter_name | everyone (a Hunter gone > 30 s) |
| `teleported` (v6) | portal_id, spot_id, room, floor, cooldown (20) | **that Survivor only** (on arrival) |
| `fell` (v10) | hole_id, room, floor, presses (5) | **that Survivor only** (the Hunter learns of it only through the `fall` noise) |
| `warped` (v12) | from_room, to_room, door_id | **that Survivor only**: walked out of a maze room and came out at another room's doorway |
| `potion_picked` (v12) | potion_id, held, collected, max (2) | **that Survivor only** |
| `potion_teleport` (v12) | from_room, to_room, held | **that Survivor only**: drank a potion |
| `prop_bump` (v13) | x, y, floor, material, loud | **Hunters only** (v16: each Hunter who can hear it): a Survivor bumped something he can hear (v22: furniture, stairs or a decorative prop; never Survivors or Spectators) |
| `room_cooldowns` (v11) | server_time, rooms[{room, floor, doors[door ids], ends_at}] | **that Hunter only** (v16: each Hunter gets their own list); sent whenever the list changes (a room added or expired, cleared at round start/end, the Hunter replaced) and again after the Hunter's RESUME. `ends_at` and `server_time` are server clock seconds: the client counts down `ends_at − server_time` from when it received the event. Survivors and Spectators never get it |

`leave` reasons now include `slot expired` (no RESUME within 30 s) and `kicked`.

Names in STATE follow the visibility rules: a hidden Survivor is never in the Hunter's STATE, so the
Hunter never receives their name there (only in LOBBY, ROUND_END and `caught`, which are public).

## Reconnect
- A player whose connection breaks **without BYE** (reset, EOF, 8 s heartbeat timeout) during a
  ROUND keeps their slot for **30 s**: same `player_id`, role, position, hidden state, traps,
  inspections. Everyone else gets `EVENT player_disconnected`.
- While disconnected the player stays where they were and cannot act. A hidden Survivor **stays
  hidden** (and out of the Hunter's STATE). A disconnected Hunter cannot catch, inspect or trigger
  traps; the round timer keeps running.
- In LOBBY/COUNTDOWN there is nothing to keep: the player is removed at once (a RESUME then gets
  `REJECT "unknown or expired session"` and the client falls back to HELLO with the same name).
- After BYE (either side) the slot is released immediately and the client does not reconnect.
- **Graceful quit (client, no wire change):** a client that quits sends `BYE`, then half-closes its socket
  (`shutdown(SHUT_WR)`: a TCP FIN right after the BYE bytes) and keeps reading, discarding whatever still
  arrives, until the server closes its side (the server closes as soon as it reads a BYE). Only then does it
  close the socket; it waits at most **1 s** in total (`client/network.py` `BYE_TIMEOUT`). Closing at once
  with STATE still unread would make Windows reset the connection, and a reset can destroy a BYE the server
  hasn't read yet, so the quit would look like a lost connection (slot held 30 s).
- **Client:** when the link breaks it shows "Reconnecting..." and retries after 1, 2, 4, 4, 4... s
  until 30 s have passed since the loss. Each try opens a new TCP connection and sends RESUME
  (sequence numbers restart at 1 on the new connection). On `REJECT "unknown or expired session"`
  it sends HELLO with the same name instead (v8: if the old slot is still held, that name comes back
  numbered). v9: after that fresh HELLO the client sends `JOIN_ROOM` with the code it was in; on
  `ROOM_ERROR` it goes back to the Create / Join screen and shows the reason.
- v9: a RESUME finds the player in whichever room holds the token; WELCOME then carries that
  `room_code`. Players without a room have nothing to resume.
- If a RESUME arrives while the server still holds the old connection open (it has not noticed the
  loss yet), the old connection is closed and replaced; this is logged as `SUPERSEDED`.
- **Slot expiry:** after 30 s the player is removed (`leave`, reason `slot expired`) and the win
  condition is re-checked. If the expired player is a **Hunter**: when at least 3 connected players
  remain besides them and at least 2 connected free Survivors (so one is still left to hunt), a random
  connected free Survivor becomes a Hunter in their place (`EVENT hunter_replaced`; their own traps are
  removed; their visit counter and room cooldowns start fresh); otherwise, if other Hunters are still in
  the round, the round goes on without them (v16); otherwise the round ends with
  `winner SURVIVORS, reason "hunter disconnected"`. A Hunter who leaves (BYE) is never replaced: the round
  goes on while another Hunter is left, else it ends with `reason "hunter left"`.

## Room names (v20)
`CREATE_ROOM.name`: trimmed, then 1–24 characters of ASCII letters, digits, space, `_`, `-`, `'`, `!` or `?`
(`common/names.py`, `clean_room_name`; the client checks it too). A missing or empty name becomes
`Room <code>`. Names don't have to be unique. v21: the game no longer asks for a room name and its client
sends `CREATE_ROOM` without one, so rooms created in the game are named `Room <code>`; the server still accepts
and checks a name (e.g. from a test client).

## Hosting a room (v20, client + server)
There is one program, `EscapeTheHunter.exe`. **Create Room** starts the normal `GameServer`
(`server/server.py`, the same code as `python -m server.server`) inside the creator's game, on a
background thread (`client/hosting.py`): it binds `0.0.0.0:5555` (if 5555 is taken, any free port the
system gives it), runs its 20 Hz loop and answers `FIND_ROOM` queries on UDP 5557. On another port the room
can only be found by the UDP query (its `ROOM_HERE` carries the real port); the TCP scan only tries 5555. The creator's client then connects to it over TCP like
everyone else, at this PC's LAN address (never a typed or hardcoded address), and sends `CREATE_ROOM`: the
creator is the room's host. v21: the room gets a random free code from 100 to 999 (unique on that server) and
the lobby shows it big: "Room code: 482". Players tell each other the code.
- **Join Room** (v21): type the 3-digit code (digits only) and press Join. The game finds the host by code
  (below), connects to the address that answered and sends `JOIN_ROOM {code}`. No address is shown.
- When the creator leaves the room or quits, their game stops the server: everyone still in the room gets
  `ROOM_CLOSED {code, reason: "host left"}`, then `BYE "server shutdown"`, and the server's threads end.
  The others go back to their Rooms screen. (If the creator's PC vanishes without that, the others see a
  lost connection, as before.)
- **Firewall (v21, client only, `client/firewall.py`):** only the packaged Windows .exe does this; running from
  source changes nothing. It runs on the first Create Room of each program run (once the PC has a network
  address; joining never runs it). The game wants two rules, `Escape the Hunter (TCP 5555)` and
  `Escape the Hunter (UDP 5557)`, and checks each one **separately** with
  `netsh advfirewall firewall show rule name="<rule name>" verbose` (only `verbose` prints a rule's
  `Program:` line). An existing rule with that name counts only if it is enabled, inbound (`In`), `Allow`,
  for this .exe's path (case-insensitive), with the right protocol and local port, and its profile is exactly
  `Private`; one matching rule is enough if several share the name. Each rule that is missing or doesn't match
  is added (`netsh advfirewall firewall add rule name=... dir=in action=allow program=<exe> protocol=<TCP|UDP>
  localport=<port> profile=private enable=yes`); existing rules are never changed or deleted, so a
  non-matching one stays next to the new one. Each netsh call has a 10 s timeout. Results: both already
  there -> nothing added; every missing rule added; or a failure. A rule that couldn't be added is still
  missing on the next run, so it is tried again then. Adding rules needs administrator rights, and the game
  never asks for them itself. If adding fails (not an administrator, or any other error, including netsh
  not running), the game shows its own "Windows Firewall" note once, before the room opens. The note reads:
  "Windows will now ask whether Escape the Hunter may use the network. Click "Allow access" (tick Private
  networks), or other players can't find or join your room. You only need to do this once." That the note
  was shown is remembered in `client_settings.json` (`"firewall": {"note_shown": true}`), so it is not shown
  again. Whether Windows actually shows its own prompt is up to Windows. Every check, add and outcome is
  logged (`FIREWALL` logger). The rule labels are read in English, so on a Windows in another language an
  existing rule may not be recognised and is simply added again. Only the decision logic is covered by tests
  (with a simulated netsh); adding real rules with administrator rights has not been tested.
- `python -m server.server` still runs a standalone server for development (it answers `FIND_ROOM` and
  `ROOM_QUERY` too; bots join it with `--host`).

## Local network only (v20, server-side)
Right after `accept()` the server checks the peer's IPv4 address. Only private LAN addresses
(`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`) and `127.0.0.1` are served; anything else is closed at
once, before any message, and logged (`REFUSED 8.8.8.8:51234: not a local network address`). The same
rule applies to `FIND_ROOM` datagrams (ignored and logged). `common/netinfo.is_lan_address` holds the rule.

## Finding a room by code (v21)
The joiner runs **both** searches at once (`client/discovery.py`, `RoomFinder`) and uses whichever finds the
room first; it gives up after **6 s**.

**a. UDP query (port 5557).** For every network adapter (IPv4 address + subnet mask, loopback and 169.254.x
skipped) the joiner opens a UDP socket bound to that adapter's address and sends one ASCII datagram to the
adapter's **subnet broadcast address** (address | ~mask, e.g. 192.168.1.255) and to 255.255.255.255; it repeats
this 3 times, 1 s apart (UDP may drop a datagram):
```
joiner -> broadcast:5557   FIND_ROOM 482 22          (code, protocol version)
host   -> joiner (unicast) ROOM_HERE 482 5555 22     (code, TCP game port, host's version)
                         | NO_ROOM 482 22            (no open room 482 here, or another version)
```
- The host's `FindRoomResponder` (`server/discovery.py`) listens on `0.0.0.0:5557` (`SO_REUSEADDR`, so two
  hosting games on one PC both hear queries) and replies straight to the sender's address and port.
- It ignores malformed datagrams, non-LAN senders, and more than 10 queries per second per sender IP.
  `ROOM_HERE` is only sent when the room is open there and the versions match; otherwise `NO_ROOM` (with the
  host's version, so the joiner can say "another version").

**b. TCP scan (fallback for routers that drop broadcasts).** For each of its own LAN addresses the joiner tries
TCP port 5555 on every address of that /24 (x.y.z.1 to x.y.z.254, its own address included), 50 at a time, with
a 300 ms connect timeout. On a connection it sends a normal frame `ROOM_QUERY {code, version}` as the first
message; a game server answers `ROOM_ANSWER {code, found, version}` (1 s read timeout) and closes. Anything
else on port 5555 is ignored.

**Result** (first one wins; the others are cancelled):
- `ROOM_HERE` / `found: true` -> connect to that address (UDP: the reply's sender; TCP: the scanned address)
  and the given port, `HELLO`, `JOIN_ROOM {code}`.
- Only "no" answers by the end -> "No room with code 482 on this Wi-Fi." (a "no" from another version ->
  "Room 482 is on a different version of the game.")
- No answer at all -> "Couldn't reach any room. On BOTH laptops, allow EscapeTheHunter through Windows
  Firewall for Private networks, and make sure the Wi-Fi is set to Private, not Public."
- The search ends early once the scan is done and the UDP queries have had 1 s after the last send.

**Logs:** joiner (`FIND`): `FIND 482: adapters 192.168.1.23/255.255.255.0`, `FIND 482: UDP query 1/3 sent to
192.168.1.255 via 192.168.1.23`, `FIND 482: UDP reply ROOM_HERE from 192.168.1.40 (port 5555)`,
`FIND 482: TCP scan 192.168.1.0/24 (254 addresses)`, `FIND 482: scan hit 192.168.1.40:5555 -> found`,
`FIND 482: scan done (2 hits, 1.6 s)`, `FIND 482: FOUND at 192.168.1.40:5555 via udp after 0.21 s` /
`FIND 482: NOT FOUND (...)` / `FIND 482: NO ANSWER`. Host: `FIND_ROOM 482 from 192.168.1.23:50211 -> ROOM_HERE
5555`, `ROOM_QUERY 482 from 192.168.1.23:50300 -> found`.

## Rules
- Any new message type or field is added here **before** it is implemented.
- Every message type is logged on send/receive, except INPUT/STATE, which are summarised in periodic STATS.
  ACK/NACK, RESUME, reconnects, rate-limit and validation violations are always logged.
  v9: room lines: `ROOM 417 created by Alice`, `JOIN Bob room 417`, `ROOM ERROR join 999 from Carol: room
  not found`, `LEAVE ROOM 417 Bob`, `ROOM 417 closed (empty)`, `START by Alice room 417`; STATS add `rooms=N`
  and every game log line names its room (`[417]`).
  v10: `BUILDING by Alice: 3 floors`, `FELL Bob hole_kitchen`, `CLIMBED OUT Bob after 2.1 s`.
  v11: `ROOM COOLDOWN Bob left kitchen: locked for 10 s`, `ROOM OPEN kitchen`,
  `ROOM BLOCKED Bob at door_entrance_hall_kitchen`.
  v12: `MAP by Alice: maze (seed 48213)`, `WARP Bob maze_bone_pit -> outside maze_old_well
  (door_maze_old_well_maze_paths)`, `POTION PICKED Bob #3 (1/2)`, `POTION Bob maze_paths -> maze_ruined_mill`.
  PING/PONG are logged at DEBUG level only (use `--debug`); their result appears as RTT in STATS.
  With `--debug` the server also logs each change in what the Hunter's STATE contains (`HUNTER VIEW`).
- Local-only pseudo-messages inside the client (e.g. `_DISCONNECTED`) start with `_` and never go on the wire.
