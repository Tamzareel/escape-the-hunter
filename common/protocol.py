"""Wire protocol: length-prefixed UTF-8 JSON frames over TCP (see PROTOCOL.md).

Frame layout::

    [4 bytes: payload length, big-endian unsigned int][payload: UTF-8 JSON]

Payload (the *envelope*)::

    {"type": "INPUT", "seq": 42, "ts": 1765526400.123, "data": {...}}

TCP is a byte *stream*, not a message stream: one ``recv()`` may return half a
message or two messages glued together. The length prefix tells us exactly how
many bytes belong to the next message, and ``recv_exact`` keeps reading until it
has them all.
"""
from __future__ import annotations

import json
import math
import socket
import struct
import threading
import time
from typing import Any

from common import config

Message = dict[str, Any]

HEADER = struct.Struct("!I")  # "!" = network byte order (big-endian), "I" = unsigned 32-bit int
MAX_PAYLOAD: int = config.MAX_PAYLOAD
ENVELOPE_KEYS = frozenset({"type", "seq", "ts", "data"})

# Every message type defined in PROTOCOL.md (some are only used from M2/M3 on).
MESSAGE_TYPES = frozenset({
    "HELLO", "RESUME", "WELCOME", "REJECT", "INPUT", "ACTION", "READY", "PING", "PONG", "BYE",
    "LOBBY", "ROUND_START", "STATE", "ACK", "NACK", "EVENT", "ROUND_END", "LOBBY_SETTINGS",
    "CREATE_ROOM", "JOIN_ROOM", "LEAVE_ROOM", "START", "ROOM_JOINED", "ROOM_ERROR", "ROOM_LEFT",  # v9 rooms
    "ROOM_CLOSED",                                                                  # v20
    "ROOM_QUERY", "ROOM_ANSWER",                                                    # v21 (code lookup)
})


class ProtocolError(Exception):
    """The peer sent bytes that break the protocol; the connection must be closed."""


class ConnectionClosed(ConnectionError):
    """The peer closed the TCP connection (recv returned 0 bytes)."""


def _reject_constant(name: str) -> Any:
    """json.loads hook: refuse NaN / Infinity, which are not valid JSON."""
    raise ProtocolError(f"non-finite number {name!r} in JSON")


def validate_message(msg: Any) -> Message:
    """Check that ``msg`` is a well-formed envelope and return it.

    Raises ProtocolError if a field is missing, extra or has the wrong type.
    """
    if not isinstance(msg, dict):
        raise ProtocolError("envelope must be a JSON object")
    keys = set(msg.keys())
    if keys != ENVELOPE_KEYS:
        missing = ENVELOPE_KEYS - keys
        extra = keys - ENVELOPE_KEYS
        raise ProtocolError(f"bad envelope keys (missing={sorted(missing)}, extra={sorted(extra)})")
    msg_type, seq, ts, data = msg["type"], msg["seq"], msg["ts"], msg["data"]
    if not isinstance(msg_type, str) or msg_type not in MESSAGE_TYPES:
        raise ProtocolError(f"unknown message type {msg_type!r}")
    # bool is a subclass of int in Python, so exclude it explicitly.
    if not isinstance(seq, int) or isinstance(seq, bool) or seq < 0:
        raise ProtocolError(f"seq must be a non-negative integer, got {seq!r}")
    if not isinstance(ts, (int, float)) or isinstance(ts, bool) or not math.isfinite(ts):
        raise ProtocolError(f"ts must be a finite number, got {ts!r}")
    if not isinstance(data, dict):
        raise ProtocolError("data must be a JSON object")
    return msg


def make_message(msg_type: str, seq: int, data: dict[str, Any] | None = None,
                 ts: float | None = None) -> Message:
    """Build an envelope dict with the current wall-clock time as ``ts``."""
    return {"type": msg_type, "seq": seq, "ts": time.time() if ts is None else ts,
            "data": {} if data is None else data}


def encode_message(msg: Message) -> bytes:
    """Validate ``msg`` and turn it into one frame: 4-byte length + JSON bytes."""
    validate_message(msg)
    try:
        # Compact separators keep frames small; allow_nan=False keeps output valid JSON.
        payload = json.dumps(msg, separators=(",", ":"), allow_nan=False).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ProtocolError(f"message is not JSON-serialisable: {exc}") from exc
    if len(payload) > MAX_PAYLOAD:
        raise ProtocolError(f"payload too large ({len(payload)} > {MAX_PAYLOAD} bytes)")
    return HEADER.pack(len(payload)) + payload  # prefix the payload with its length


def decode_payload(payload: bytes) -> Message:
    """Parse the JSON bytes of one frame into a validated envelope."""
    try:
        text = payload.decode("utf-8")  # the protocol is UTF-8 only
        msg = json.loads(text, parse_constant=_reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"invalid payload: {exc}") from exc
    return validate_message(msg)


def recv_exact(sock: socket.socket, n: int) -> bytes:
    """Read exactly ``n`` bytes, looping over partial reads.

    Raises ConnectionClosed if the peer closes the connection first.
    """
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))  # blocks until *some* bytes arrive (maybe fewer than asked)
        if not chunk:  # 0 bytes = the peer closed its side of the TCP connection (FIN)
            if buf:
                raise ConnectionClosed(f"connection closed mid-frame ({len(buf)}/{n} bytes)")
            raise ConnectionClosed("connection closed by peer")
        buf += chunk  # keep what we got and ask again for the rest
    return bytes(buf)


def read_frame(sock: socket.socket) -> bytes:
    """Read one length-prefixed frame and return its payload bytes."""
    header = recv_exact(sock, HEADER.size)  # first the 4-byte length prefix
    (length,) = HEADER.unpack(header)       # decode big-endian unsigned int
    if length == 0:
        raise ProtocolError("zero-length frame")
    if length > MAX_PAYLOAD:  # refuse before allocating: protects us from memory abuse
        raise ProtocolError(f"frame too large ({length} > {MAX_PAYLOAD} bytes)")
    return recv_exact(sock, length)        # then exactly `length` payload bytes


def recv_msg(sock: socket.socket) -> Message:
    """Read and decode one message from a blocking socket (no seq check)."""
    return decode_payload(read_frame(sock))


def send_msg(sock: socket.socket, msg_type: str, seq: int,
             data: dict[str, Any] | None = None) -> None:
    """Encode one message and send all its bytes."""
    frame = encode_message(make_message(msg_type, seq, data))
    sock.sendall(frame)  # sendall loops internally until every byte is handed to the OS


class Connection:
    """One TCP connection speaking the protocol, with per-direction sequence numbers.

    ``send`` is thread-safe (a lock keeps frames from interleaving on the wire).
    ``recv`` must be called from a single reader thread; it enforces strictly
    increasing ``seq`` from the peer.
    """

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self._send_lock = threading.Lock()
        self._next_seq = 1        # our outgoing counter
        self._last_peer_seq = 0   # highest seq received from the peer so far

    def send(self, msg_type: str, data: dict[str, Any] | None = None) -> int:
        """Send one message; returns the seq it was sent with."""
        with self._send_lock:  # only one thread may write a frame at a time
            seq = self._next_seq
            send_msg(self.sock, msg_type, seq, data)  # may block until the OS accepts the bytes
            self._next_seq += 1
            return seq

    def recv(self) -> Message:
        """Receive one message and check that its seq strictly increases."""
        msg = recv_msg(self.sock)
        if msg["seq"] <= self._last_peer_seq:
            raise ProtocolError(f"seq {msg['seq']} is not greater than previous {self._last_peer_seq}")
        self._last_peer_seq = msg["seq"]
        return msg

    def close(self) -> None:
        """Shut down both directions and release the socket (safe to call twice)."""
        try:
            self.sock.shutdown(socket.SHUT_RDWR)  # wakes up any thread blocked in recv/send
        except OSError:
            pass  # already closed or never connected
        self.sock.close()  # free the OS file descriptor
