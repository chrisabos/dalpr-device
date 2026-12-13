"""Stand-in for the phone companion app's relay role.

Connects to the device's relay link, receives sighting batches, uploads them to the
backend with the *app's* contributor login, and returns the backend's per-item results.
A real app does the same over BLE (see docs/PHONE_PROTOCOL.md).

    python -m phone_companion.relay_sim --device 127.0.0.1:8765 --backend http://localhost:8000 --api-key alpr_...
"""
from __future__ import annotations

import argparse
import logging
import socket
import time

from device import relay_protocol as rp
from device.sync import AuthError, HttpTransport, Unavailable

log = logging.getLogger("phone")


def handle(msg: dict, upstream: HttpTransport) -> dict:
    if msg.get("type") != "batch":
        return {"type": "error", "batch_id": msg.get("batch_id"), "code": "unsupported", "message": msg.get("type")}
    bid = msg["batch_id"]
    try:
        return {"type": "results", "batch_id": bid, "results": upstream.submit(msg["sightings"])}
    except AuthError as e:
        return {"type": "error", "batch_id": bid, "code": "auth", "message": str(e)}
    except Unavailable as e:
        return {"type": "error", "batch_id": bid, "code": "offline", "message": str(e)}
    except Exception as e:  # noqa: BLE001
        return {"type": "error", "batch_id": bid, "code": "server", "message": str(e)}


def serve_connection(sock: socket.socket, upstream: HttpTransport, mtu: int = 180, stop=None) -> None:
    ra, msg_id = rp.Reassembler(), 0
    while stop is None or not stop.is_set():
        chunk = rp.read_chunk(sock)
        if chunk is None:
            return
        msg = ra.feed(chunk)
        if msg is None:
            continue
        msg_id += 1
        reply = handle(msg, upstream)
        log.info("batch %s -> %s", msg.get("batch_id"), reply["type"])
        rp.write_stream(sock, rp.encode(reply, msg_id, mtu))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="127.0.0.1:8765")
    ap.add_argument("--backend", default="http://localhost:8000")
    ap.add_argument("--api-key", required=True, help="the contributor's key, held by the phone app")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s phone %(message)s")
    host, port = a.device.rsplit(":", 1)
    upstream = HttpTransport(a.backend, a.api_key)
    while True:
        try:
            with socket.create_connection((host, int(port))) as s:
                log.info("connected to device %s", a.device)
                serve_connection(s, upstream)
        except OSError as e:
            log.info("device not reachable (%s); retrying", e)
        time.sleep(1)


if __name__ == "__main__":
    main()
