# Development roadmap

This page records how Escape the Hunter reached version 1.0.0 and the known limitations of that version.
The ideas at the end are possibilities, not commitments. The protocol history in detail is at the top of
[PROTOCOL.md](PROTOCOL.md).

## How version 1.0.0 was built
| Stage | Protocol | What it added |
|---|---|---|
| Backbone, gameplay, reliability | up to v3 | Length-prefixed JSON over TCP, threaded server, bot swarm; lobby, rounds, roles, hiding spots, inspections, traps, per-player filtered state; reconnect with session tokens, ACK/NACK, rate limits, client interpolation (all in the first commit of the history) |
| Horror features | v4 | Noise, heartbeat, hold-your-breath, Hunter abilities, lockable doors, ghosts |
| The house grows | v5-v6, v10 | Several floors and stairs, portals, lobby settings, 1-3 floors, holes |
| Sound and names | v7-v8 | Positional sound system, unique names, catch announcements |
| Rooms | v9 | Several games per server, 3-digit room codes, host-started rounds |
| Hunter pressure | v11, v13 | Room cooldown for the Hunter, bump alerts and the Hunter radar |
| The Maze | v12, v15 | A second, seeded map with warps and potions; room visibility on it |
| Darker rooms | v14 | Players see only their own room or hallway |
| Several Hunters | v16 | 1-3 Hunters, random rotation or host picks |
| Torch sight | v17-v19 | Sight by torch beam, heartbeat behind walls, two-state heartbeat |
| Wi-Fi rooms | v20-v22 | Hosting inside the game, finding rooms by code (UDP + TCP scan), bump noises |
| Release 1.0.0 | v22 | Windows one-file build, version info, user data folder, log rotation, pinned dependencies |

## Known limitations of 1.0.0
- **Windows only.** Only Windows 11 with Python 3.14 has been tested; no macOS or Linux build exists.
- **The .exe is not code-signed,** so Windows SmartScreen may warn on first start.
- **The room lives on its creator's PC.** If the creator quits, the room closes for everyone.
- **Restricted networks.** Networks with client isolation (many school, public and guest networks) stop
  players from finding each other. The TCP fallback scan covers only the joiner's /24 and port 5555; a room
  that had to use another port is found only by the UDP query.
- **Firewall rules** are added only when the game has administrator rights. The check reads `netsh` output in
  English, so on a Windows in another language existing rules may not be recognised and are added again.
- **Crashes and killed games** send no goodbye: the player's place is held for 30 s. If that player was the
  last free Survivor, the round result then says "all survivors caught" although nobody was caught.
- **No screenshots** are included yet.

## Possible future work (not planned or promised)
- A distinct round-end reason for a last Survivor whose reconnect window expired.
- Language-independent firewall rule detection.
- Testing and packaging on macOS and Linux.
- Screenshots and a short gameplay video for the README.
