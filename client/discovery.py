"""Finding the PC that hosts room <code> on the Wi-Fi (v21, PROTOCOL.md "Finding a room by code").

``RoomFinder`` runs two searches at the same time and keeps whichever finds the room first:

a. UDP: for every network adapter, a socket bound to that adapter's address broadcasts
   ``FIND_ROOM 482 21`` to the adapter's subnet broadcast address (e.g. 192.168.1.255) and to
   255.255.255.255, three times 1 s apart. Hosts reply ``ROOM_HERE 482 5555 21`` or ``NO_ROOM 482 21``.
b. TCP scan (for routers that drop broadcasts): try port 5555 on every address of our /24, 50 at a time
   with a 300 ms connect timeout, send ``ROOM_QUERY {code, version}``, read ``ROOM_ANSWER``.

Everything runs on background threads; the Join screen only polls ``done`` / ``result`` (pygame never
touches these sockets). No address is shown to the player: the result goes straight into NetworkClient.
"""
from __future__ import annotations

import queue
import selectors
import socket
import threading
import time
from dataclasses import dataclass

from common import config
from common.findroom import find_query, parse_find_reply
from common.logger import get_logger
from common.netinfo import Adapter, adapters, scan_targets, subnet_broadcasts
from common.protocol import Connection, ProtocolError

log = get_logger("FIND")
FOUND, NOT_FOUND, OTHER_VERSION, NO_ANSWER = "found", "not_found", "other_version", "no_answer"


@dataclass(frozen=True)
class FindResult:
    """How the search ended. ``host``/``port`` are set when ``status`` is FOUND."""

    status: str
    host: str | None = None
    port: int | None = None
    via: str = ""            # "udp" or "tcp"
    seconds: float = 0.0


class RoomFinder:
    """Search for room ``code`` on the LAN in the background. ``start()``, then poll ``done``."""

    def __init__(self, code: int, find_port: int = config.FIND_PORT, game_port: int = config.DEFAULT_PORT,
                 timeout: float = config.FIND_TIMEOUT, nets: list[Adapter] | None = None,
                 udp: bool = True, scan: bool = True, scan_list: list[str] | None = None) -> None:
        self.code = code
        self.find_port = find_port
        self.game_port = game_port
        self.timeout = timeout
        self.nets = nets                      # None = this PC's adapters (tests pass their own)
        self.use_udp, self.use_scan = udp, scan
        self.scan_list = scan_list            # None = our /24s (tests pass a short list)
        self.result: FindResult | None = None
        self._stop = threading.Event()        # set when found, cancelled or timed out
        self._lock = threading.Lock()
        self._found: tuple[str, int, str] | None = None
        self._no: set[str] = set()            # hosts that said "not here" (same version)
        self._other_version: set[str] = set() # hosts of another version
        self._udp_done = threading.Event()
        self._scan_done = threading.Event()
        self._started = 0.0

    # --- public ------------------------------------------------------------------------------------
    def start(self) -> None:
        self._started = time.monotonic()
        nets = self.nets if self.nets is not None else adapters()
        log.info("FIND %d: adapters %s", self.code, ", ".join(f"{ip}/{mask}" for ip, mask in nets) or "none")
        if self.use_udp:
            threading.Thread(target=self._udp, args=(nets,), name="find-udp", daemon=True).start()
        else:
            self._udp_done.set()
        if self.use_scan:
            targets = self.scan_list if self.scan_list is not None else scan_targets([ip for ip, _ in nets])
            threading.Thread(target=self._scan, args=(targets,), name="find-scan", daemon=True).start()
        else:
            self._scan_done.set()
        threading.Thread(target=self._wait, name="find-wait", daemon=True).start()

    @property
    def done(self) -> bool:
        return self.result is not None

    def cancel(self) -> None:
        self._stop.set()

    def wait(self, timeout: float | None = None) -> FindResult | None:
        """Block until finished (tests and the smoke test; the menu polls ``done`` instead)."""
        deadline = time.monotonic() + (timeout if timeout is not None else self.timeout + 3)
        while self.result is None and time.monotonic() < deadline:
            time.sleep(0.02)
        return self.result

    # --- bookkeeping ---------------------------------------------------------------------------------
    def _answer(self, host: str, found: bool, port: int | None, version: int, via: str) -> None:
        """Record one host's answer; the first "found" stops the whole search."""
        with self._lock:
            if found and port is not None and version == config.PROTOCOL_VERSION:
                if self._found is None:
                    self._found = (host, port, via)
                    self._stop.set()
            elif version != config.PROTOCOL_VERSION:
                self._other_version.add(host)
            else:
                self._no.add(host)         # a set: 3 UDP sends x 2 addresses + the scan = one host

    def _wait(self) -> None:
        """Finish when found, when both searches are over, or after ``timeout`` seconds."""
        deadline = self._started + self.timeout
        while not self._stop.is_set() and time.monotonic() < deadline:
            if self._udp_done.is_set() and self._scan_done.is_set():
                break
            time.sleep(0.02)
        self._stop.set()
        seconds = time.monotonic() - self._started
        with self._lock:
            found, no, other = self._found, len(self._no), len(self._other_version)
        if found is not None:
            host, port, via = found
            log.info("FIND %d: FOUND at %s:%d via %s after %.2f s", self.code, host, port, via, seconds)
            self.result = FindResult(FOUND, host, port, via, seconds)
        elif no:
            log.info("FIND %d: NOT FOUND (%d hosts said no, %.1f s)", self.code, no, seconds)
            self.result = FindResult(NOT_FOUND, seconds=seconds)
        elif other:
            log.info("FIND %d: only hosts of another version answered (%d, %.1f s)", self.code, other, seconds)
            self.result = FindResult(OTHER_VERSION, seconds=seconds)
        else:
            log.warning("FIND %d: NO ANSWER from any host (%.1f s)", self.code, seconds)
            self.result = FindResult(NO_ANSWER, seconds=seconds)

    # --- a. UDP query ---------------------------------------------------------------------------------
    def _udp(self, nets: list[Adapter]) -> None:
        sel = selectors.DefaultSelector()       # wait on every adapter's socket at once
        sockets: list[tuple[socket.socket, list[str]]] = []
        try:
            for ip, bcast in subnet_broadcasts(nets):
                sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)   # allow sending to broadcast addresses
                try:
                    sock.bind((ip, 0))          # leave through this adapter; replies come back to this port
                except OSError as exc:
                    log.warning("FIND %d: cannot use adapter %s: %s", self.code, ip, exc)
                    sock.close()
                    continue
                sock.setblocking(False)
                sel.register(sock, selectors.EVENT_READ)
                sockets.append((sock, [bcast, "255.255.255.255"]))
            if not sockets:
                log.warning("FIND %d: no network adapter for the UDP query", self.code)
                return
            query = find_query(self.code)
            next_send, sent = time.monotonic(), 0
            last_send_at = 0.0
            while not self._stop.is_set():
                now = time.monotonic()
                if sent < config.FIND_UDP_SENDS and now >= next_send:
                    sent += 1
                    for sock, targets in sockets:
                        for target in targets:
                            try:
                                sock.sendto(query, (target, self.find_port))
                                log.info("FIND %d: UDP query %d/%d sent to %s via %s", self.code, sent,
                                         config.FIND_UDP_SENDS, target, sock.getsockname()[0])
                            except OSError as exc:
                                log.warning("FIND %d: UDP query to %s via %s failed: %s", self.code, target,
                                            sock.getsockname()[0], exc)
                    last_send_at, next_send = now, now + config.FIND_UDP_GAP
                if sent >= config.FIND_UDP_SENDS and now - last_send_at >= config.FIND_UDP_GAP:
                    break                       # 1 s after the last query: replies would be here by now
                for key, _ in sel.select(timeout=0.05):
                    self._read_udp(key.fileobj)     # type: ignore[arg-type]
        finally:
            for sock, _ in sockets:
                sel.unregister(sock)
                sock.close()
            sel.close()
            self._udp_done.set()

    def _read_udp(self, sock: socket.socket) -> None:
        try:
            data, sender = sock.recvfrom(config.FIND_MAX_BYTES + 1)
        except OSError:
            return
        reply = parse_find_reply(data)
        if reply is None or reply.code != self.code:
            log.info("FIND %d: UDP ignored %r from %s", self.code, data[:40], sender[0])
            return
        log.info("FIND %d: UDP reply %s from %s (port %s, v%d)", self.code, "ROOM_HERE" if reply.found else "NO_ROOM",
                 sender[0], reply.port, reply.version)
        self._answer(sender[0], reply.found, reply.port, reply.version, "udp")

    # --- b. TCP scan ----------------------------------------------------------------------------------
    def _scan(self, targets: list[str]) -> None:
        started = time.monotonic()
        log.info("FIND %d: TCP scan of %d addresses on port %d (%d at a time, %.0f ms timeout)", self.code,
                 len(targets), self.game_port, config.SCAN_PARALLEL, config.SCAN_CONNECT_TIMEOUT * 1000)
        work: queue.Queue[str] = queue.Queue()
        for ip in targets:
            work.put(ip)
        hits: list[str] = []
        workers = [threading.Thread(target=self._scan_worker, args=(work, hits), daemon=True)
                   for _ in range(min(config.SCAN_PARALLEL, len(targets)))]
        for w in workers:
            w.start()
        for w in workers:
            w.join()
        log.info("FIND %d: scan done (%d hits, %.1f s)", self.code, len(hits), time.monotonic() - started)
        self._scan_done.set()

    def _scan_worker(self, work: queue.Queue[str], hits: list[str]) -> None:
        while not self._stop.is_set():
            try:
                ip = work.get_nowait()
            except queue.Empty:
                return
            answer = self._ask(ip)
            if answer is not None:
                hits.append(ip)
                found, version = answer
                log.info("FIND %d: scan hit %s:%d -> %s (v%d)", self.code, ip, self.game_port,
                         "found" if found else "not here", version)
                self._answer(ip, found, self.game_port, version, "tcp")

    def _ask(self, ip: str) -> tuple[bool, int] | None:
        """ROOM_QUERY one address: (found, version), or None if no game server answered there."""
        try:
            sock = socket.create_connection((ip, self.game_port), timeout=config.SCAN_CONNECT_TIMEOUT)
        except OSError:
            return None                           # nothing listening (or too slow): not a host
        conn = Connection(sock)
        try:
            sock.settimeout(config.SCAN_ANSWER_TIMEOUT)
            conn.send("ROOM_QUERY", {"code": self.code, "version": config.PROTOCOL_VERSION})
            reply = conn.recv()
        except (OSError, ProtocolError):
            return None                           # something else lives on that port
        finally:
            conn.close()
        data = reply["data"]
        if reply["type"] != "ROOM_ANSWER" or not isinstance(data.get("version"), int):
            return None
        return data.get("found") is True, data["version"]
