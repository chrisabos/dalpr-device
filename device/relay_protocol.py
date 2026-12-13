"""Phone relay protocol (device <-> companion app).

The device never gets internet from the phone in this mode. Instead it hands batches to
the contributor's companion app, which uploads them to ``POST /v1/sightings`` using the
app's own login for the *same* contributor account and returns the per-item results.
The contributor API key never crosses the Bluetooth link.

Messages are JSON objects. Over BLE they are split into chunks that fit one GATT write:

    chunk = [flags:1][msg_id:2 big-endian][payload...]
    flags bit0 = last chunk of this message

Message types:
    device -> phone  {"type":"hello","proto":1,"device_id":..,"pending":N}
    device -> phone  {"type":"batch","batch_id":..,"sightings":[SightingIn...]}
    phone  -> device {"type":"results","batch_id":..,"results":[{"index","result","reason"}...]}
    phone  -> device {"type":"error","batch_id":..,"code":"offline"|"auth"|"server","message":..}
"""
from __future__ import annotations

import json
import struct

PROTO_VERSION = 1
HEADER = struct.Struct(">BH")
FLAG_LAST = 0x01

# GATT layout for the real BLE peripheral (see docs/PHONE_PROTOCOL.md).
SERVICE_UUID = "6a1b0001-5c3e-4f7a-9c1e-0a1b2c3d4e5f"
TX_CHAR_UUID = "6a1b0002-5c3e-4f7a-9c1e-0a1b2c3d4e5f"  # notify: device -> phone
RX_CHAR_UUID = "6a1b0003-5c3e-4f7a-9c1e-0a1b2c3d4e5f"  # write:  phone -> device


def encode(msg: dict, msg_id: int, mtu_payload: int = 180) -> list[bytes]:
    body = json.dumps(msg, separators=(",", ":")).encode()
    size = mtu_payload - HEADER.size
    if size <= 0:
        raise ValueError("mtu too small")
    parts = [body[i:i + size] for i in range(0, len(body), size)] or [b""]
    return [HEADER.pack(FLAG_LAST if i == len(parts) - 1 else 0, msg_id & 0xFFFF) + p
            for i, p in enumerate(parts)]


class Reassembler:
    """Feed chunks in order; returns a decoded message when its last chunk arrives."""

    def __init__(self, max_bytes: int = 2_000_000):
        self.buf: dict[int, bytearray] = {}
        self.max_bytes = max_bytes

    def feed(self, chunk: bytes) -> dict | None:
        flags, msg_id = HEADER.unpack_from(chunk)
        b = self.buf.setdefault(msg_id, bytearray())
        b.extend(chunk[HEADER.size:])
        if len(b) > self.max_bytes:
            del self.buf[msg_id]
            raise ValueError("message too large")
        if flags & FLAG_LAST:
            del self.buf[msg_id]
            return json.loads(bytes(b))
        return None


# --- stream framing used by the TCP dev link (and by any byte-stream transport) ---
def write_stream(sock, chunks: list[bytes]) -> None:
    for c in chunks:
        sock.sendall(struct.pack(">H", len(c)) + c)


def read_chunk(sock) -> bytes | None:
    hdr = _recv_exact(sock, 2)
    if hdr is None:
        return None
    (n,) = struct.unpack(">H", hdr)
    return _recv_exact(sock, n)


def _recv_exact(sock, n: int) -> bytes | None:
    buf = b""
    while len(buf) < n:
        part = sock.recv(n - len(buf))
        if not part:
            return None
        buf += part
    return buf
