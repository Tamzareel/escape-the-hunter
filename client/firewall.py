"""Windows Firewall rules for hosting (v21, client only, no networking).

The first time this game hosts a room it tries to add two inbound "allow" rules for its own .exe on
Private networks (TCP 5555 for the game, UDP 5557 for FIND_ROOM) with ``netsh advfirewall``. Each rule is
checked on its own (``show rule ... verbose``: it must be an enabled inbound allow rule for this .exe, the
right protocol and port, Private only); only a missing or different one is added, an existing one is never
changed or deleted. Adding needs admin rights, which a double-clicked game usually doesn't have: then the player is told, once, to click
"Allow access" on the Windows popup that appears when the room opens. Whether that note was shown is
saved in client_settings.json ("firewall"). From source (python.exe) nothing is changed.
"""
from __future__ import annotations

import json
import ntpath
import subprocess
import sys
from pathlib import Path
from typing import Callable

from client.audio import SETTINGS_FILE
from common import config
from common.logger import get_logger
from common.resources import is_frozen

log = get_logger("FIREWALL")
ADDED, EXISTS, NEED_ADMIN, SKIPPED, FAILED = "added", "exists", "need_admin", "skipped", "failed"
RULE_PREFIX = "Escape the Hunter"
ALLOW_NOTE = ["Windows will now ask whether Escape the Hunter may use the network.",
              "Click \"Allow access\" (tick Private networks), or other players can't find or join your room.",
              "You only need to do this once."]
Runner = Callable[[list[str]], subprocess.CompletedProcess]


def wanted() -> list[tuple[str, int]]:
    """(protocol, port) of the two rules: the game's TCP port and the FIND_ROOM UDP port."""
    return [("TCP", config.DEFAULT_PORT), ("UDP", config.FIND_PORT)]


def rule_name(proto: str, port: int) -> str:
    return f"{RULE_PREFIX} ({proto} {port})"


def add_command(exe: str, proto: str, port: int) -> list[str]:
    """The ``netsh advfirewall firewall add rule`` command for one rule."""
    return ["netsh", "advfirewall", "firewall", "add", "rule", f"name={rule_name(proto, port)}", "dir=in",
            "action=allow", f"program={exe}", f"protocol={proto}", f"localport={port}", "profile=private",
            "enable=yes"]


def rules(exe: str) -> list[list[str]]:
    """The two add commands for ``exe`` (TCP first, then UDP)."""
    return [add_command(exe, proto, port) for proto, port in wanted()]


def show_command(proto: str, port: int) -> list[str]:
    """``verbose`` is needed: only then does netsh print each rule's ``Program:`` line."""
    return ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name(proto, port)}", "verbose"]


def parse_rules(text: str) -> list[dict[str, str]]:
    """The rule blocks of a ``show rule ... verbose`` output as {lowercase label: value}."""
    blocks: list[dict[str, str]] = []
    for line in (text or "").splitlines():
        label, sep, value = line.partition(":")
        if not sep or line.startswith(" "):
            continue
        key = label.strip().lower()
        if key == "rule name":
            blocks.append({})
        if blocks:
            blocks[-1][key] = value.strip()
    return blocks


def _same_path(a: str, b: str) -> bool:
    """Windows paths compared like Windows does (case and slashes don't matter)."""
    return ntpath.normcase(ntpath.normpath(a.strip())) == ntpath.normcase(ntpath.normpath(b.strip()))


def rule_ok(block: dict[str, str], exe: str, proto: str, port: int) -> bool:
    """Is this existing rule the one we want: enabled, inbound, allow, this .exe, proto/port, Private only?"""
    return (_same_path(block.get("program", ""), exe)
            and block.get("enabled", "").lower() == "yes"
            and block.get("direction", "").lower() == "in"
            and block.get("action", "").lower() == "allow"
            and block.get("protocol", "").upper() == proto
            and block.get("localport", "") == str(port)
            and block.get("profiles", "").lower() == "private")


def rule_present(run: Runner, exe: str, proto: str, port: int) -> bool:
    """True if some rule with our name already matches ``rule_ok`` (netsh exits 1 when none has the name)."""
    shown = run(show_command(proto, port))
    return shown.returncode == 0 and any(rule_ok(b, exe, proto, port) for b in parse_rules(shown.stdout))


def _run(cmd: list[str]) -> subprocess.CompletedProcess:
    """Run netsh without a console window flashing up (the game has no console)."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=10,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def ensure_rules(exe: str | None = None, run: Runner = _run, frozen: bool | None = None) -> str:
    """Add whichever of the two allow rules is missing. Returns ADDED (everything missing was added), EXISTS
    (both were there), NEED_ADMIN, SKIPPED (not the .exe / not Windows) or FAILED; every outcome is logged."""
    frozen = is_frozen() if frozen is None else frozen
    if sys.platform != "win32" or not frozen:
        log.info("FIREWALL rules skipped (not the Windows .exe)")
        return SKIPPED
    exe = exe or sys.executable
    try:
        missing = [(proto, port) for proto, port in wanted() if not rule_present(run, exe, proto, port)]
        if not missing:
            log.info("FIREWALL rules already there for %s (TCP %d, UDP %d)", exe, config.DEFAULT_PORT,
                     config.FIND_PORT)
            return EXISTS
        log.info("FIREWALL adding %s for %s", ", ".join(f"{proto} {port}" for proto, port in missing), exe)
        results = [(proto, port, run(add_command(exe, proto, port))) for proto, port in missing]
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("FIREWALL netsh could not run: %s", exc)
        return FAILED
    for proto, port, r in results:
        log.info("FIREWALL add %s %d: %s", proto, port, "ok" if r.returncode == 0 else f"exit {r.returncode}")
    if all(r.returncode == 0 for _, _, r in results):
        log.info("FIREWALL allow rules added for %s (Private)", exe)
        return ADDED
    results = [r for _, _, r in results]       # a rule that failed is still missing, so the next run tries again
    text = " ".join((r.stdout or "") + (r.stderr or "") for r in results).lower()
    if "elevation" in text or "administrator" in text or "access is denied" in text:
        log.info("FIREWALL needs admin rights to add rules: the player is asked to click Allow instead")
        return NEED_ADMIN
    log.warning("FIREWALL netsh failed: %s", text.strip()[:200])
    return FAILED


def note_shown(path: Path = SETTINGS_FILE) -> bool:
    """Was the "click Allow" note already shown on this PC?"""
    try:
        return json.loads(Path(path).read_text(encoding="utf-8")).get("firewall", {}).get("note_shown") is True
    except (OSError, ValueError, AttributeError):
        return False


def remember_note_shown(path: Path = SETTINGS_FILE) -> None:
    """Save that the note was shown (keeps the other sections of client_settings.json)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8")) if Path(path).is_file() else {}
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["firewall"] = {"note_shown": True}
    try:
        Path(path).write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError as exc:
        log.warning("could not save the firewall note flag: %s", exc)


def should_show_note(outcome: str, path: Path = SETTINGS_FILE) -> bool:
    """Show the one-time note when the rules couldn't be added and it wasn't shown before."""
    return outcome in (NEED_ADMIN, FAILED) and not note_shown(path)
