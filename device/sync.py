"""Upload queued sightings when a network path appears.

Two paths, tried in order each cycle:

1. ``HttpTransport`` - direct HTTPS to the backend. This covers home WiFi *and* phone
   tethering (WiFi hotspot or Bluetooth PAN), since both just look like a network route.
   Reachability is a cheap ``GET /health`` first.
2. ``PhoneRelayTransport`` - the companion app is connected over BLE (or the TCP dev link)
   and uploads batches on the device's behalf (see ``relay_protocol``).

Errors are classified so the queue is never corrupted: a network failure leaves the batch
pending (retried later, idempotent via ``client_report_id``); an auth failure stops sync
until the device is re-registered.
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import urllib.error
import urllib.request

from . import relay_protocol as rp
from .store import Store

log = logging.getLogger("alpr.sync")


class Unavailable(Exception):
    """Path is down right now; try again later."""


class AuthError(Exception):
    """API key rejected; needs re-registration."""


class Transport:
    name = "transport"

    def available(self) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def submit(self, sightings: list[dict]) -> list[dict]:  # pragma: no cover - interface
        raise NotImplementedError


class HttpTransport(Transport):
    name = "http"

    def __init__(self, base_url: str, api_key: str | None, timeout: float = 15.0, opener=None):
        self.base = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen

    def _request(self, method: str, path: str, body: dict | None = None, timeout: float | None = None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.api_key:
            req.add_header("X-API-Key", self.api_key)
        try:
            with self._open(req, timeout=timeout or self.timeout) as resp:
                return json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise AuthError(f"backend refused key ({e.code})") from e
            if e.code >= 500 or e.code == 429:
                raise Unavailable(f"backend {e.code}") from e
            raise RuntimeError(f"backend {e.code}: {e.read()[:300]!r}") from e
        except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as e:
            raise Unavailable(str(e)) from e

    def available(self) -> bool:
        if not self.api_key:
            return False
        try:
            self._request("GET", "/health", timeout=3)
            return True
        except Exception:
            return False

    def submit(self, sightings: list[dict]) -> list[dict]:
        return self._request("POST", "/v1/sightings", {"sightings": sightings})


class RelayServer:
    """Device side of the phone link, over TCP (dev stand-in for the BLE GATT service).

    Listens for one phone at a time. ``bless``-based BLE peripheral in ``ble_peripheral.py``
    exposes the same message protocol over GATT.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 0, device_id: str = "", mtu_payload: int = 180):
        self.device_id, self.mtu = device_id, mtu_payload
        self._srv = socket.create_server((host, port))
        self.port = self._srv.getsockname()[1]
        self._conn: socket.socket | None = None
        self._lock = threading.Lock()
        self._msg_id = 0
        self._stop = threading.Event()
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def _accept_loop(self):
        self._srv.settimeout(0.5)
        while not self._stop.is_set():
            try:
                conn, _ = self._srv.accept()
            except (socket.timeout, OSError):
                continue
            with self._lock:
                if self._conn:
                    self._conn.close()
                self._conn = conn
            log.info("phone connected")

    @property
    def connected(self) -> bool:
        return self._conn is not None

    def request(self, msg: dict, timeout: float = 30.0) -> dict:
        with self._lock:
            conn = self._conn
            if conn is None:
                raise Unavailable("no phone connected")
            self._msg_id += 1
            try:
                conn.settimeout(timeout)
                rp.write_stream(conn, rp.encode(msg, self._msg_id, self.mtu))
                ra = rp.Reassembler()
                while True:
                    chunk = rp.read_chunk(conn)
                    if chunk is None:
                        raise ConnectionError("phone disconnected")
                    reply = ra.feed(chunk)
                    if reply is not None:
                        return reply
            except (OSError, ConnectionError, ValueError) as e:
                conn.close()
                self._conn = None
                raise Unavailable(f"phone link: {e}") from e

    def close(self):
        self._stop.set()
        self._srv.close()
        if self._conn:
            self._conn.close()


class PhoneRelayTransport(Transport):
    name = "phone"

    def __init__(self, server: RelayServer):
        self.server = server
        self._batch = 0

    def available(self) -> bool:
        return self.server.connected

    def submit(self, sightings: list[dict]) -> list[dict]:
        self._batch += 1
        bid = f"b{self._batch}"
        reply = self.server.request({"type": "batch", "batch_id": bid, "sightings": sightings})
        if reply.get("type") == "results" and reply.get("batch_id") == bid:
            return reply["results"]
        if reply.get("type") == "error" and reply.get("code") == "auth":
            raise AuthError(reply.get("message", "phone app not signed in"))
        raise Unavailable(f"phone could not upload: {reply.get('code')} {reply.get('message', '')}")


class Syncer:
    def __init__(self, store: Store, transports: list[Transport], batch_size: int = 200, clock=None):
        self.store, self.transports, self.batch_size = store, transports, batch_size
        self.clock = clock  # GpsClock or None (system clock)
        self.auth_failed = False

    def sync_once(self) -> dict:
        """Drain the queue through the first available path. Returns a summary."""
        summary: dict = {"via": None, "sent": 0, "results": {}}
        if self.auth_failed:
            summary["error"] = "auth"
            return summary
        for t in self.transports:
            if not t.available():
                continue
            summary["via"] = t.name
            while batch := self.store.next_batch(self.batch_size, now=self.clock.now() if self.clock else None):
                try:
                    results = t.submit(batch)
                except Unavailable as e:
                    log.info("%s unavailable mid-sync: %s", t.name, e)
                    self.store.mark_attempt_failed(batch)
                    break
                except AuthError as e:
                    log.error("auth failed: %s", e)
                    self.auth_failed = True
                    summary["error"] = "auth"
                    return summary
                except Exception as e:  # unexpected 4xx etc: keep data, surface the error
                    log.exception("%s upload failed", t.name)
                    self.store.mark_attempt_failed(batch)
                    summary["error"] = str(e)
                    return summary
                for k, v in self.store.apply_results(batch, results).items():
                    summary["results"][k] = summary["results"].get(k, 0) + v
                summary["sent"] += len(batch)
            else:
                return summary  # queue drained
        return summary
