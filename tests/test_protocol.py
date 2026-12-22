"""Protocol tests: framing, partial reads, bad frames, validation, seq checks."""
from __future__ import annotations

import json
import socket
import struct

import pytest

from common.protocol import (MAX_PAYLOAD, Connection, ConnectionClosed, ProtocolError,
                             decode_payload, encode_message, make_message, read_frame,
                             recv_exact, recv_msg, send_msg)


class ChunkedSocket:
    """Fake socket whose recv() returns at most ``chunk`` bytes at a time (like a slow TCP stream)."""

    def __init__(self, data: bytes, chunk: int = 1) -> None:
        self.data = data
        self.chunk = chunk
        self.calls = 0

    def recv(self, n: int) -> bytes:
        self.calls += 1
        out, self.data = self.data[:min(n, self.chunk)], self.data[min(n, self.chunk):]
        return out


def frame(payload: bytes) -> bytes:
    return struct.pack("!I", len(payload)) + payload


def raw(obj: object) -> bytes:
    return frame(json.dumps(obj).encode("utf-8"))


GOOD = {"type": "PING", "seq": 1, "ts": 1.5, "data": {"t": 1.5}}


# --- framing -----------------------------------------------------------------
def test_roundtrip_and_header_is_big_endian() -> None:
    data = encode_message(GOOD)
    (length,) = struct.unpack("!I", data[:4])
    assert length == len(data) - 4
    assert recv_msg(ChunkedSocket(data, chunk=4096)) == GOOD


def test_partial_reads_one_byte_at_a_time() -> None:
    sock = ChunkedSocket(encode_message(GOOD), chunk=1)
    assert recv_msg(sock) == GOOD
    assert sock.calls == len(encode_message(GOOD))  # needed one recv per byte


def test_two_messages_in_one_buffer() -> None:
    second = dict(GOOD, seq=2)
    sock = ChunkedSocket(encode_message(GOOD) + encode_message(second), chunk=7)
    assert recv_msg(sock) == GOOD
    assert recv_msg(sock) == second


def test_recv_exact_eof_before_and_during_frame() -> None:
    with pytest.raises(ConnectionClosed):
        recv_exact(ChunkedSocket(b""), 4)
    with pytest.raises(ConnectionClosed, match="mid-frame"):
        recv_exact(ChunkedSocket(b"\x00\x00"), 4)


def test_truncated_payload_raises_connection_closed() -> None:
    data = encode_message(GOOD)[:-3]
    with pytest.raises(ConnectionClosed):
        recv_msg(ChunkedSocket(data, chunk=5))


def test_zero_length_frame() -> None:
    with pytest.raises(ProtocolError, match="zero-length"):
        read_frame(ChunkedSocket(struct.pack("!I", 0)))


def test_oversized_length_rejected_before_reading_payload() -> None:
    sock = ChunkedSocket(struct.pack("!I", MAX_PAYLOAD + 1))  # no payload follows
    with pytest.raises(ProtocolError, match="too large"):
        read_frame(sock)


def test_max_size_payload_is_accepted() -> None:
    payload = b"x" * MAX_PAYLOAD
    assert read_frame(ChunkedSocket(frame(payload), chunk=10_000)) == payload


def test_encode_refuses_oversized_message() -> None:
    with pytest.raises(ProtocolError, match="too large"):
        encode_message(make_message("STATE", 1, {"blob": "x" * MAX_PAYLOAD}))


# --- bad payloads -------------------------------------------------------------
@pytest.mark.parametrize("payload", [b"{not json", b"\xff\xfe\x00", b"[1, 2, 3]", b'"hello"'])
def test_bad_json_or_not_an_object(payload: bytes) -> None:
    with pytest.raises(ProtocolError):
        recv_msg(ChunkedSocket(frame(payload)))


def test_nan_is_rejected() -> None:
    with pytest.raises(ProtocolError):
        decode_payload(b'{"type":"PING","seq":1,"ts":NaN,"data":{}}')


@pytest.mark.parametrize("missing", ["type", "seq", "ts", "data"])
def test_missing_fields(missing: str) -> None:
    msg = {k: v for k, v in GOOD.items() if k != missing}
    with pytest.raises(ProtocolError, match="missing"):
        recv_msg(ChunkedSocket(raw(msg)))


@pytest.mark.parametrize("field,value", [
    ("type", "NOPE"), ("type", 5), ("seq", -1), ("seq", "1"), ("seq", True), ("seq", 1.5),
    ("ts", "now"), ("ts", None), ("data", []), ("data", "x"),
])
def test_wrong_field_types(field: str, value: object) -> None:
    with pytest.raises(ProtocolError):
        recv_msg(ChunkedSocket(raw(dict(GOOD, **{field: value}))))


def test_extra_field_rejected() -> None:
    with pytest.raises(ProtocolError, match="extra"):
        recv_msg(ChunkedSocket(raw(dict(GOOD, evil=1))))


# --- Connection: real sockets and seq numbers -----------------------------------
@pytest.fixture
def pair():
    a, b = socket.socketpair()
    yield a, b
    a.close()
    b.close()


def test_connection_seq_increases(pair) -> None:
    a, b = pair
    sender, receiver = Connection(a), Connection(b)
    assert sender.send("PING", {"t": 1}) == 1
    assert sender.send("PING", {"t": 2}) == 2
    assert receiver.recv()["seq"] == 1
    assert receiver.recv()["seq"] == 2


@pytest.mark.parametrize("seqs", [(1, 1), (5, 3)])
def test_repeated_or_decreasing_seq_rejected(pair, seqs) -> None:
    a, b = pair
    receiver = Connection(b)
    send_msg(a, "PING", seqs[0], {})
    send_msg(a, "PING", seqs[1], {})
    receiver.recv()
    with pytest.raises(ProtocolError, match="seq"):
        receiver.recv()


def test_peer_close_raises_connection_closed(pair) -> None:
    a, b = pair
    a.close()
    with pytest.raises(ConnectionClosed):
        Connection(b).recv()
