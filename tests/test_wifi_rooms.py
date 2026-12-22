"""v20/v21: rooms on the same Wi-Fi, found by their 3-digit code, no IP addresses (PROTOCOL.md "Finding a
room by code", "Local network only", "Hosting a room"): code generation, the FIND_ROOM / ROOM_HERE / NO_ROOM
datagrams, ROOM_QUERY / ROOM_ANSWER over TCP, the subnet address lists, the RoomFinder over real sockets,
the hosted server (ROOM_CLOSED), the firewall helper and the Join screen pieces."""
from __future__ import annotations

import os
import queue
import random
import socket
import subprocess
import threading
from types import SimpleNamespace

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
import pygame  # noqa: E402

from client import firewall  # noqa: E402
from client.discovery import FOUND, NO_ANSWER, NOT_FOUND, OTHER_VERSION, FindResult, RoomFinder  # noqa: E402
from client.hosting import HostedRoom  # noqa: E402
from client.network import DISCONNECTED, NetworkClient  # noqa: E402
from client.rooms_screen import NO_ANSWER_TEXT, CodeBox, JoinCodeScreen, find_error_text, wait_joined  # noqa: E402
from common import config  # noqa: E402
from common.findroom import (FindReply, find_query, no_room, parse_code_text, parse_find_query,  # noqa: E402
                             parse_find_reply, pick_room_code, room_here, valid_code)
from common.netinfo import (broadcast_address, is_lan_address, scan_targets, subnet_broadcasts,  # noqa: E402
                            usable_adapter)
from common.protocol import Connection  # noqa: E402
from server.discovery import FindRoomResponder  # noqa: E402
from server.server import GameServer  # noqa: E402
from tests.test_reliability import HOST, client, log, next_msg, server, wait_for  # noqa: E402,F401 (fixture)

pytestmark = pytest.mark.skipif(not is_lan_address(HOST), reason="this PC has no private LAN address")
V = config.PROTOCOL_VERSION


# --- room codes ---------------------------------------------------------------------------------------
def test_pick_room_code_is_random_free_and_three_digits() -> None:
    rng = random.Random(7)
    taken: set[int] = set()
    for _ in range(300):
        code = pick_room_code(taken, rng)
        assert code is not None and 100 <= code <= 999 and code not in taken
        taken.add(code)
    assert pick_room_code(set(range(100, 1000)), rng) is None              # all 900 in use
    assert pick_room_code(set(range(100, 1000)) - {555}, rng) == 555
    assert len({pick_room_code(set(), random.Random(s)) for s in range(40)}) > 20   # really random


def test_codes_are_unique_on_one_server(server) -> None:
    nets = [client(server, f"P{i}") for i in range(12)]
    codes = [n.room_code for n in nets]
    assert len(set(codes)) == 12 and all(valid_code(c) for c in codes)
    for n in nets:
        n.close()


def test_code_text_and_valid_code() -> None:
    assert parse_code_text("482") == 482
    for bad in ("", "48", "4821", "099", "abc", "4 2", "\u0664\u0668\u0662", "-12"):
        assert parse_code_text(bad) is None, bad
    assert valid_code(100) and valid_code(999) and not valid_code(99) and not valid_code(True)
    assert not valid_code("482")


# --- the UDP messages ---------------------------------------------------------------------------------
def test_find_room_messages_roundtrip() -> None:
    assert find_query(482) == f"FIND_ROOM 482 {V}".encode()
    assert parse_find_query(find_query(482)) == (482, V)
    assert parse_find_query(b"FIND_ROOM 482 7") == (482, 7)                # another version still parses
    assert room_here(482, 5555) == f"ROOM_HERE 482 5555 {V}".encode()
    assert parse_find_reply(room_here(482, 5555)) == FindReply(482, True, 5555, V)
    assert parse_find_reply(no_room(482)) == FindReply(482, False, None, V)


@pytest.mark.parametrize("data", [b"", b"FIND_ROOM", b"FIND_ROOM 48 21", b"FIND_ROOM 1000 21", b"FIND_ROOM abc 21",
                                  b"FIND_ROOM 482", b"FIND_ROOM 482 21 extra", b"find_room 482 21",
                                  b"FIND_ROOM 482 x", b"\xff\xfe", b"FIND_ROOM 482 " + b"9" * 80])
def test_bad_find_queries_are_ignored(data: bytes) -> None:
    assert parse_find_query(data) is None


@pytest.mark.parametrize("data", [b"ROOM_HERE 482 21", b"ROOM_HERE 482 0 21", b"ROOM_HERE 482 70000 21",
                                  b"NO_ROOM 482", b"ROOM_HERE 99 5555 21", b"HELLO", b"", b"NO_ROOM 482 21 x"])
def test_bad_find_replies_are_ignored(data: bytes) -> None:
    assert parse_find_reply(data) is None


class FakeUdp:
    def __init__(self) -> None:
        self.sent: list[tuple[bytes, tuple[str, int]]] = []

    def sendto(self, data: bytes, addr: tuple[str, int]) -> None:
        self.sent.append((data, addr))


def test_responder_answers_here_no_room_and_other_versions() -> None:
    responder = FindRoomResponder(lambda code: code == 482, lambda: 5555, port=0)
    responder._sock = FakeUdp()                                           # type: ignore[assignment]
    asker = ("192.168.1.23", 50211)
    assert responder.handle(find_query(482), asker) == room_here(482, 5555)
    assert responder.handle(find_query(483), asker) == no_room(483)
    assert responder.handle(f"FIND_ROOM 482 {V - 1}".encode(), asker) == no_room(482)   # tells its own version
    assert responder.handle(find_query(482), ("8.8.8.8", 1)) is None       # not the LAN: no answer at all
    assert responder.handle(b"junk", asker) is None
    assert [addr for _, addr in responder._sock.sent] == [asker] * 3      # straight back to the asker


def test_responder_rate_limit() -> None:
    responder = FindRoomResponder(lambda code: True, lambda: 5555, port=0)
    responder._sock = FakeUdp()                                           # type: ignore[assignment]
    answers = [responder.handle(find_query(482), ("10.0.0.9", 4000)) for _ in range(config.FIND_REPLY_LIMIT + 5)]
    assert sum(a is not None for a in answers) == config.FIND_REPLY_LIMIT


# --- ROOM_QUERY / ROOM_ANSWER over TCP ------------------------------------------------------------------
def room_query(srv: GameServer, code: object, version: int = V) -> dict:
    with socket.create_connection((HOST, srv.port), timeout=3) as sock:
        conn = Connection(sock)
        conn.send("ROOM_QUERY", {"code": code, "version": version})
        answer = conn.recv()
        assert answer["type"] == "ROOM_ANSWER"
        assert sock.recv(1) == b""                                         # the server closes right after
        return answer["data"]


def test_room_query_answers_yes_or_no_then_closes(server) -> None:
    host = client(server, "Alice")
    code = host.room_code
    assert room_query(server, code) == {"code": code, "found": True, "version": V}
    other = 101 if code != 101 else 102
    assert room_query(server, other) == {"code": other, "found": False, "version": V}
    assert room_query(server, code, version=V - 1)["found"] is False      # another version: never found
    assert room_query(server, "482")["found"] is False and room_query(server, "482")["code"] is None
    assert server.client_count() == 1                                      # queries never become players
    host.close()


# --- subnet address lists ------------------------------------------------------------------------------
@pytest.mark.parametrize("ip, mask, bcast", [("192.168.1.23", "255.255.255.0", "192.168.1.255"),
                                              ("10.4.7.200", "255.255.252.0", "10.4.7.255"),
                                              ("10.4.5.1", "255.255.252.0", "10.4.7.255"),
                                              ("172.20.3.4", "255.255.0.0", "172.20.255.255"),
                                              ("192.168.0.130", "255.255.255.128", "192.168.0.255")])
def test_broadcast_address(ip: str, mask: str, bcast: str) -> None:
    assert broadcast_address(ip, mask) == bcast


def test_subnet_broadcasts_skip_unusable_adapters_and_repeats() -> None:
    nets = [("192.168.1.23", "255.255.255.0"), ("127.0.0.1", "255.0.0.0"), ("169.254.3.9", "255.255.0.0"),
            ("10.0.0.5", "255.255.255.255"), ("192.168.1.23", "255.255.255.0"), ("10.4.5.1", "255.255.252.0")]
    assert subnet_broadcasts(nets) == [("192.168.1.23", "192.168.1.255"), ("10.4.5.1", "10.4.7.255")]
    assert not usable_adapter("0.0.0.0", "0.0.0.0") and not usable_adapter("nope", "255.255.255.0")


def test_scan_targets_cover_each_slash_24_once() -> None:
    targets = scan_targets(["192.168.1.23", "192.168.1.77", "10.0.0.5"])
    assert len(targets) == 2 * 254 and len(set(targets)) == len(targets)
    assert targets[0] == "192.168.1.1" and "192.168.1.254" in targets and "192.168.1.23" in targets
    assert "192.168.1.0" not in targets and "192.168.1.255" not in targets
    assert scan_targets([]) == [] and scan_targets(["bad"]) == []


# --- RoomFinder over real sockets --------------------------------------------------------------------
@pytest.fixture
def lan_server():
    """A server that also answers FIND_ROOM (on a free UDP port) with one room in it."""
    srv = GameServer("0.0.0.0", 0, find_port=0)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    assert srv.ready.wait(5)
    host = client(srv, "Alice")
    yield srv, host.room_code
    host.close()
    srv.stop()
    thread.join(5)


NETS = [(HOST, "255.255.255.0")]


def test_finder_finds_the_room_by_udp(lan_server) -> None:
    srv, code = lan_server
    finder = RoomFinder(code, find_port=srv._finder.port, game_port=srv.port, nets=NETS, scan=False)
    finder.start()
    result = finder.wait()
    assert result is not None and (result.status, result.port, result.via) == (FOUND, srv.port, "udp")
    assert is_lan_address(result.host or "")


def test_finder_finds_the_room_by_tcp_scan(lan_server) -> None:
    srv, code = lan_server
    finder = RoomFinder(code, game_port=srv.port, nets=NETS, udp=False, scan_list=["10.255.255.1", HOST])
    finder.start()
    result = finder.wait()
    assert result is not None and (result.status, result.host, result.port, result.via) == (FOUND, HOST, srv.port,
                                                                                           "tcp")


def test_finder_unknown_code_and_nothing_answering(lan_server) -> None:
    srv, code = lan_server
    wrong = 101 if code != 101 else 102
    finder = RoomFinder(wrong, find_port=srv._finder.port, game_port=srv.port, nets=NETS, scan_list=[HOST])
    finder.start()
    assert finder.wait().status == NOT_FOUND                                # type: ignore[union-attr]
    with socket.socket() as closed:                                         # a port nobody listens on
        closed.bind(("0.0.0.0", 0))
        dead_port = closed.getsockname()[1]
    finder = RoomFinder(code, find_port=dead_port, game_port=dead_port, nets=NETS, scan_list=[HOST], timeout=4.0)
    finder.start()
    assert finder.wait().status == NO_ANSWER                                # type: ignore[union-attr]


def test_find_errors_are_the_promised_sentences() -> None:
    assert find_error_text(FindResult(NOT_FOUND), 482) == "No room with code 482 on this Wi-Fi."
    assert find_error_text(FindResult(NO_ANSWER), 482) == NO_ANSWER_TEXT == (
        "Couldn't reach any room. On BOTH laptops, allow EscapeTheHunter through Windows Firewall for Private "
        "networks, and make sure the Wi-Fi is set to Private, not Public.")
    assert "different version" in find_error_text(FindResult(OTHER_VERSION), 482)


# --- LAN-only check ----------------------------------------------------------------------------------
@pytest.mark.parametrize("ip", ["192.168.0.1", "192.168.255.254", "10.0.0.1", "10.255.255.255", "172.16.0.1",
                                "172.31.255.255", "127.0.0.1"])
def test_lan_addresses_are_allowed(ip: str) -> None:
    assert is_lan_address(ip)


@pytest.mark.parametrize("ip", ["8.8.8.8", "172.15.255.255", "172.32.0.1", "192.169.0.1", "11.0.0.1",
                                "127.0.0.2", "169.254.10.1", "100.64.0.1", "0.0.0.0", "255.255.255.255",
                                "::1", "fe80::1", "localhost", "", "192.168.1", "999.1.1.1", "192.168.1.1 "])
def test_everything_else_is_refused(ip: str) -> None:
    assert not is_lan_address(ip)


def test_server_closes_connections_from_outside_the_lan(server, monkeypatch) -> None:
    import server.server as server_module
    monkeypatch.setattr(server_module, "is_lan_address", lambda ip: False)   # pretend we are on the internet
    with socket.create_connection((HOST, server.port), timeout=3) as sock:
        sock.settimeout(3)
        assert sock.recv(1) == b""                     # closed at once, before any message
    assert server.client_count() == 0


# --- hosting inside the game ---------------------------------------------------------------------------
def test_hosted_room_tells_everyone_when_the_host_leaves() -> None:
    hosted = HostedRoom("Alice", port=0, find_port=None, head_start=0.3)
    port = hosted.start()
    assert hosted.running
    host = NetworkClient(HOST, port, "Alice", log)
    host.connect()
    host.create_room()
    code = host.wait_for_room()
    guest = NetworkClient(HOST, port, "Bob", log)
    guest.connect()
    guest.join_room(code)
    assert guest.wait_for_room() == code
    assert next_msg(guest, "LOBBY")["room_code"] == code                   # the lobby shows "Room code: <code>"
    host.close("quit")
    hosted.stop("host left")
    assert next_msg(guest, "ROOM_CLOSED") == {"code": code, "reason": "host left"}
    assert "server shutdown" in next_msg(guest, DISCONNECTED)["reason"]
    assert not hosted.running
    guest.close()


def test_hosted_room_uses_another_port_when_5555_is_taken() -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as busy:
        busy.bind(("0.0.0.0", 0))
        busy.listen(1)
        taken = busy.getsockname()[1]
        hosted = HostedRoom("Alice", port=taken, find_port=None)
        try:
            assert hosted.start() != taken
        finally:
            hosted.stop()


# --- firewall ----------------------------------------------------------------------------------------
EXE = r"C:\Games\EscapeTheHunter.exe"
ADMIN_TEXT = "The requested operation requires elevation (Run as administrator)."
TCP, UDP = ("TCP", config.DEFAULT_PORT), ("UDP", config.FIND_PORT)


def rule_block(proto: str, port: int, program: str = EXE, profiles: str = "Private") -> str:
    """One rule as ``netsh advfirewall firewall show rule ... verbose`` prints it (Windows lowercases paths)."""
    return (f"\nRule Name:                            Escape the Hunter ({proto} {port})\n"
            f"{'-' * 70}\nEnabled:                              Yes\nDirection:                            In\n"
            f"Profiles:                             {profiles}\nGrouping:                             \n"
            f"LocalIP:                              Any\nRemoteIP:                             Any\n"
            f"Protocol:                             {proto}\nLocalPort:                            {port}\n"
            f"RemotePort:                           Any\nEdge traversal:                       No\n"
            f"Program:                              {program.lower()}\n"
            f"InterfaceTypes:                       Any\nAction:                               Allow\n")


def fake_netsh(existing: dict | None = None, fail_add: dict | None = None):
    """A fake netsh with state: ``existing`` = {(proto, port): show output}; ``fail_add`` = {(proto, port): text}.
    A successful add makes that rule exist (correctly) for later show commands."""
    rules = dict(existing or {})
    fail_add = fail_add or {}
    calls: list[list[str]] = []

    def run(cmd: list[str]) -> subprocess.CompletedProcess:
        calls.append(cmd)
        if cmd[3] == "show":
            key = next(k for k in (TCP, UDP) if cmd[5] == f"name=Escape the Hunter ({k[0]} {k[1]})")
            assert cmd[-1] == "verbose"                      # without it netsh never prints Program:
            text = rules.get(key)
            if text is None:
                return subprocess.CompletedProcess(cmd, 1, "\nNo rules match the specified criteria.\n", "")
            return subprocess.CompletedProcess(cmd, 0, text + "Ok.\n", "")
        key = next(k for k in (TCP, UDP) if f"protocol={k[0]}" in cmd and f"localport={k[1]}" in cmd)
        if key in fail_add:
            return subprocess.CompletedProcess(cmd, 1, fail_add[key], "")
        rules[key] = rule_block(*key, program=cmd[cmd.index("dir=in") + 2].removeprefix("program="))
        return subprocess.CompletedProcess(cmd, 0, "Ok.\n", "")
    return run, calls


def added(calls: list[list[str]]) -> list[tuple[str, int]]:
    return [k for c in calls if c[3] == "add" for k in (TCP, UDP)
            if f"protocol={k[0]}" in c and f"localport={k[1]}" in c]


@pytest.mark.skipif(os.name != "nt", reason="netsh is Windows only")
def test_firewall_skipped_from_source() -> None:
    run, calls = fake_netsh()
    assert firewall.ensure_rules(EXE, run, frozen=False) == firewall.SKIPPED and calls == []


@pytest.mark.skipif(os.name != "nt", reason="netsh is Windows only")
def test_firewall_both_rules_exist() -> None:
    run, calls = fake_netsh({TCP: rule_block(*TCP), UDP: rule_block(*UDP)})
    assert firewall.ensure_rules(EXE, run, frozen=True) == firewall.EXISTS
    assert added(calls) == [] and len(calls) == 2                       # both checked, nothing added


@pytest.mark.skipif(os.name != "nt", reason="netsh is Windows only")
def test_firewall_both_rules_missing() -> None:
    run, calls = fake_netsh()
    assert firewall.ensure_rules(EXE, run, frozen=True) == firewall.ADDED
    adds = [c for c in calls if c[3] == "add"]
    assert added(calls) == [TCP, UDP]
    assert all(f"program={EXE}" in c and "profile=private" in c and "dir=in" in c and "action=allow" in c
               for c in adds)
    assert firewall.ensure_rules(EXE, run, frozen=True) == firewall.EXISTS     # next run: nothing to do


@pytest.mark.skipif(os.name != "nt", reason="netsh is Windows only")
def test_firewall_tcp_exists_udp_missing() -> None:
    run, calls = fake_netsh({TCP: rule_block(*TCP)})
    assert firewall.ensure_rules(EXE, run, frozen=True) == firewall.ADDED
    assert added(calls) == [UDP]                                        # the TCP rule is kept as it is


@pytest.mark.skipif(os.name != "nt", reason="netsh is Windows only")
def test_firewall_udp_exists_tcp_missing() -> None:
    run, calls = fake_netsh({UDP: rule_block(*UDP)})
    assert firewall.ensure_rules(EXE, run, frozen=True) == firewall.ADDED
    assert added(calls) == [TCP]


@pytest.mark.skipif(os.name != "nt", reason="netsh is Windows only")
def test_firewall_one_add_fails_and_is_retried_next_run() -> None:
    run, calls = fake_netsh(fail_add={UDP: ADMIN_TEXT})
    assert firewall.ensure_rules(EXE, run, frozen=True) == firewall.NEED_ADMIN
    assert added(calls) == [TCP, UDP]
    calls.clear()
    assert firewall.ensure_rules(EXE, run, frozen=True) == firewall.NEED_ADMIN
    assert added(calls) == [UDP]                                        # TCP now exists; UDP is tried again
    run, _ = fake_netsh(fail_add={TCP: "Some other netsh error."})
    assert firewall.ensure_rules(EXE, run, frozen=True) == firewall.FAILED


@pytest.mark.skipif(os.name != "nt", reason="netsh is Windows only")
def test_firewall_wrong_rules_get_a_correct_one_added() -> None:
    other_exe = r"D:\Old\EscapeTheHunter.exe"
    run, calls = fake_netsh({TCP: rule_block(*TCP, program=other_exe),     # another copy of the game
                             UDP: rule_block(*UDP, profiles="Private,Public")})
    assert firewall.ensure_rules(EXE, run, frozen=True) == firewall.ADDED
    assert added(calls) == [TCP, UDP] and not any(c[3] in ("delete", "set") for c in calls)
    # several rules with the same name: one correct one is enough
    run, calls = fake_netsh({TCP: rule_block(*TCP, program=other_exe) + rule_block(*TCP), UDP: rule_block(*UDP)})
    assert firewall.ensure_rules(EXE, run, frozen=True) == firewall.EXISTS and added(calls) == []


def test_firewall_parses_verbose_output() -> None:
    blocks = firewall.parse_rules(rule_block(*TCP) + "Ok.\n")
    assert len(blocks) == 1 and blocks[0]["program"] == EXE.lower() and blocks[0]["localport"] == "5555"
    assert firewall.rule_ok(blocks[0], EXE, *TCP)                       # path case doesn't matter
    assert not firewall.rule_ok(blocks[0], EXE, *UDP)
    assert firewall.parse_rules("No rules match the specified criteria.") == []


def test_firewall_note_is_shown_once(tmp_path) -> None:
    path = tmp_path / "client_settings.json"
    path.write_text('{"player": {"name": "Ann"}}', encoding="utf-8")
    assert firewall.should_show_note(firewall.NEED_ADMIN, path)
    assert not firewall.should_show_note(firewall.ADDED, path)
    firewall.remember_note_shown(path)
    assert not firewall.should_show_note(firewall.NEED_ADMIN, path)
    assert '"name": "Ann"' in path.read_text(encoding="utf-8")              # other settings kept


# --- the Join screen ----------------------------------------------------------------------------------
@pytest.fixture
def ui():
    pygame.init()
    screen = pygame.display.set_mode((config.SCREEN_WIDTH, config.SCREEN_HEIGHT))
    return SimpleNamespace(screen=screen, sound=lambda n: None, frame=lambda: 0.0,
                           background=lambda now, dim=0, shadow=False: None)


def test_code_box_takes_three_digits_only() -> None:
    box = CodeBox()
    assert not box.type("ab!") and box.text == ""
    assert box.type("4x8") and box.text == "48" and box.value() is None
    box.type("29")
    assert box.text == "482" and box.value() == 482
    box.backspace()
    assert box.value() is None
    zero = CodeBox()
    zero.type("099")
    assert zero.value() is None


def test_join_screen_returns_the_typed_code(ui) -> None:
    screen = JoinCodeScreen(ui)
    key = lambda k: pygame.event.Event(pygame.KEYDOWN, key=k, mod=0)      # noqa: E731
    assert screen._on_event(pygame.event.Event(pygame.TEXTINPUT, text="48")) is None
    assert screen._on_event(key(pygame.K_RETURN)) is None and "3-digit" in screen.error
    screen._on_event(pygame.event.Event(pygame.TEXTINPUT, text="2"))
    assert screen._on_event(key(pygame.K_RETURN)) == 482
    screen._draw(0.0)
    join = screen.buttons.buttons[0]
    assert join.enabled and screen._on_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1,
                                                                pos=join.rect.center)) == 482
    assert screen._on_event(key(pygame.K_ESCAPE)) == "back"


def test_wait_joined_leaves_what_follows_for_the_game(ui) -> None:
    net = SimpleNamespace(inbound=queue.Queue())
    lobby = {"type": "LOBBY", "data": {}}
    net.inbound.put({"type": "ROOM_JOINED", "data": {"code": 482, "created": False}})
    net.inbound.put(lobby)
    assert wait_joined(ui, net, "Joining room 482") is None and net.inbound.get_nowait() is lobby
    net.inbound.put({"type": "ROOM_ERROR", "data": {"request": "join", "code": 482, "reason": "room full"}})
    assert "full" in wait_joined(ui, net, "Joining room 482")
    assert wait_joined(ui, net, "Joining room 482", timeout=0.05) == "The room did not answer. Try again."
