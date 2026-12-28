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

Photos go after the sightings, over HTTPS only (``PUT /v1/sightings/{id}/photo``): the BLE
relay is too slow for images, so when only the phone relay is up they wait for WiFi/hotspot.
Full photos (``device/scene.py``) follow, the same way (``PUT /v1/sightings/{id}/scene``).
Daily miles driven and hours online (``device/metrics.py``) go after those, the same way
(``POST /v1/device/metrics``). Then the counts per settings bundle are sent and the bundles to run come
back (``POST /v1/device/tuning``, ``device/tuning.py``). Training photos (``device/training.py``), when
turned on, go last.
"""
from __future__ import annotations

import json
import logging
import socket
import threading
import time
import urllib.error
import urllib.request

from . import relay_protocol as rp
from .store import Store

log = logging.getLogger("alpr.sync")

TUNING_EVERY_S = 900.0


class Unavailable(Exception):
    """Path is down right now; try again later."""


class AuthError(Exception):
    """API key rejected; needs re-registration."""


class Refused(RuntimeError):
    """The backend answered with a 4xx that a retry won't change."""

    def __init__(self, code: int, message: str):
        super().__init__(f"backend {code}: {message}")
        self.code = code


class Transport:
    name = "transport"

    def available(self) -> bool:  # pragma: no cover - interface
        raise NotImplementedError

    def submit(self, sightings: list[dict]) -> list[dict]:  # pragma: no cover - interface
        raise NotImplementedError


class HttpTransport(Transport):
    name = "http"

    def __init__(self, base_url: str, api_key, timeout: float = 15.0, opener=None):
        """``api_key`` is the key, or a function that reads it (so a camera paired while the service
        runs starts uploading without a restart)."""
        self.base = base_url.rstrip("/")
        self._key = api_key
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen

    @property
    def api_key(self) -> str | None:
        return self._key() if callable(self._key) else self._key

    def _request(self, method: str, path: str, body: dict | None = None, timeout: float | None = None,
                 raw: bytes | None = None, content_type: str = "application/json", headers: dict | None = None):
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Content-Type", content_type)
        for name, value in (headers or {}).items():
            req.add_header(name, value)
        key = self.api_key
        if key:
            req.add_header("X-API-Key", key)
        try:
            with self._open(req, timeout=timeout or self.timeout) as resp:
                return json.loads(resp.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code in (401, 403):
                raise AuthError(f"backend refused key ({e.code})") from e
            if e.code >= 500 or e.code == 429:
                raise Unavailable(f"backend {e.code}") from e
            raise Refused(e.code, repr(e.read()[:300])) from e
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

    def upload_photo(self, server_id: str, photo: bytes, plate_box: str | None = None) -> dict:
        """``plate_box`` tells the server's own face check where the plate is, so it keeps it sharp.

        Raises Unavailable/AuthError like submit; RuntimeError for a refusal that won't change.
        """
        def put(photo, kind):
            return self._request("PUT", f"/v1/sightings/{server_id}/photo", raw=photo, content_type=kind,
                                 headers={"X-Plate-Box": plate_box} if plate_box else None)
        from .photo import PNG, as_jpeg

        if not photo.startswith(PNG):  # queued before 0.22.0, or photo_lossless is off
            return put(photo, "image/jpeg")
        try:
            return put(photo, "image/png")
        except Refused as e:
            if e.code != 415:
                raise
            return put(as_jpeg(photo), "image/jpeg")  # a server that doesn't take PNGs yet

    def upload_scene(self, server_id: str, jpeg: bytes, plate_box: str | None = None) -> dict:
        """The full photo of a sighting (device/scene.py). Raises like ``upload_photo``."""
        return self._request("PUT", f"/v1/sightings/{server_id}/scene", raw=jpeg, content_type="image/jpeg",
                             headers={"X-Plate-Box": plate_box} if plate_box else None)
    def upload_training_photo(self, photo_id: str, state: str, jpeg: bytes, info: str | None = None) -> dict:
        """{"result": "stored" | "already_stored" | "not_kept", "reason"}. Raises like submit."""
        return self._request("POST", "/v1/training/frames", raw=jpeg, content_type="image/jpeg",
                             headers={"X-Upload-Key": photo_id, "X-Captured-In": state,
                                      **({"X-Frame-Info": info} if info else {})}, timeout=60)

    def send_metrics(self, days: list[dict]) -> dict:
        """Per-day miles and online time (device/metrics.py). Raises like submit."""
        return self._request("POST", "/v1/device/metrics", {"days": days})

    def tune(self, report: dict) -> dict:
        """Counts per settings bundle out, bundles to run back (device/tuning.py). Raises like submit."""
        return self._request("POST", "/v1/device/tuning", report)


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
    def __init__(self, store: Store, transports: list[Transport], batch_size: int = 200, clock=None,
                 photos_per_sync: int = 50, led=None, metrics=None, training_per_sync: int = 20, tuner=None):
        self.store, self.transports, self.batch_size = store, transports, batch_size
        self.led = led  # status LED: flashes fast while data is going out (device/led.py)
        self.photos_per_sync = photos_per_sync
        self.clock = clock  # GpsClock or None (system clock)
        self.auth_failed = False
        self.metrics = metrics  # device/metrics.py: daily miles and online hours
        self._metrics_paused_until = 0.0
        self.tuner = tuner  # device/tuning.py: settings bundles
        self._tuning_next = 0.0
        self.training_per_sync = training_per_sync
        self._training_paused_until = 0.0

    def sync_once(self) -> dict:
        """Drain the queue through the first available path. Returns a summary."""
        try:
            return self._sync_once()
        finally:
            if self.led is not None:
                self.led.uploading(False)

    def _busy(self):
        if self.led is not None:
            self.led.uploading(True)

    def _sync_once(self) -> dict:
        summary: dict = {"via": None, "sent": 0, "results": {}}
        if self.auth_failed:
            summary["error"] = "auth"
            return summary
        for t in self.transports:
            if not t.available():
                continue
            summary["via"] = t.name
            while batch := self.store.next_batch(self.batch_size, now=self.clock.now() if self.clock else None):
                self._busy()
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
                # Rejected rows are purged soon after (they hold plate text); keep why, for `device drives`.
                for r in results:
                    if r.get("result") == "rejected":
                        why = str(r.get("reason") or "unknown")[:120]
                        reasons = summary.setdefault("rejected_reasons", {})
                        reasons[why] = reasons.get(why, 0) + 1
                        log.warning("server rejected a sighting: %s", why)
                summary["sent"] += len(batch)
            else:
                self._upload_photos(t, summary)
                self._send_metrics(t, summary)
                self._tune(t, summary)
                self._upload_training(t, summary)
                return summary  # queue drained
        return summary

    def _upload_photos(self, t: Transport, summary: dict) -> None:
        """Plate photos first, then the larger full photos."""
        if not hasattr(t, "upload_photo") or self.photos_per_sync <= 0:
            return
        if self._upload(t.upload_photo, self.store.next_photos, self.store.photo_done, "photos", summary):
            self._upload(t.upload_scene, self.store.next_scenes, self.store.scene_done, "scenes", summary)

    def _upload(self, send, waiting, done, name: str, summary: dict) -> bool:
        """Send up to ``photos_per_sync`` photos of one kind. False if the connection failed."""
        for p in waiting(self.photos_per_sync):
            self._busy()
            try:
                send(p["server_id"], p["jpeg"], p["plate_box"])
            except Unavailable as e:
                log.info("photo upload paused: %s", e)
                return False
            except AuthError as e:
                log.error("auth failed: %s", e)
                self.auth_failed = True
                summary["error"] = "auth"
                return False
            except Exception as e:  # 404 purged / 409 newer photo exists / 413 too big: won't change
                log.warning("photo refused, dropping it: %s", e)
                done(p["id"])
                summary[f"{name}_dropped"] = summary.get(f"{name}_dropped", 0) + 1
                continue
            done(p["id"])
            summary[name] = summary.get(name, 0) + 1
        return True

    def _upload_training(self, t: Transport, summary: dict) -> None:
        if not hasattr(t, "upload_training_photo") or self.auth_failed:
            return
        if time.monotonic() < self._training_paused_until:
            return
        for _ in range(self.training_per_sync):
            p = self.store.next_training_photo()
            if p is None:
                return
            self._busy()
            try:
                r = t.upload_training_photo(p["id"], p["state"], p["jpeg"], p["info"])
            except Unavailable as e:
                log.info("training photo upload paused: %s", e)
                return
            except AuthError as e:
                log.error("auth failed: %s", e)
                self.auth_failed = True
                summary["error"] = "auth"
                return
            except Refused as e:
                if e.code == 404:  # a server that doesn't take training photos yet: keep them, try again in an hour
                    log.warning("server doesn't take training photos yet, retrying in an hour")
                    self._training_paused_until = time.monotonic() + 3600
                    return
                r = {"result": "not_kept", "reason": str(e)}
            self.store.training_photo_done(p["id"])
            if r.get("result") == "not_kept":
                log.warning("server didn't keep a training photo: %s", r.get("reason"))
                summary["training_photos_dropped"] = summary.get("training_photos_dropped", 0) + 1
                summary["training_photos_dropped_why"] = str(r.get("reason"))[:120]
            else:
                summary["training_photos"] = summary.get("training_photos", 0) + 1

    def _send_metrics(self, t: Transport, summary: dict) -> None:
        if self.metrics is None or not hasattr(t, "send_metrics") or self.auth_failed:
            return
        if time.monotonic() < self._metrics_paused_until:
            return
        days = self.metrics.unsent()
        if not days:
            return
        try:
            answer = t.send_metrics(days)
        except Unavailable as e:
            log.info("metrics upload paused: %s", e)
            return
        except AuthError as e:
            log.error("auth failed: %s", e)
            self.auth_failed = True
            summary["error"] = "auth"
            return
        except Exception as e:  # e.g. a server too old to take metrics: try again in an hour
            log.warning("server refused metrics, retrying in an hour: %s", e)
            self._metrics_paused_until = time.monotonic() + 3600
            return
        self.metrics.configure(answer)
        self.metrics.mark_sent(days)
        summary["metrics_days"] = len(days)

    def _tune(self, t: Transport, summary: dict) -> None:
        if self.tuner is None or not hasattr(t, "tune") or self.auth_failed or time.monotonic() < self._tuning_next:
            return
        try:
            self.tuner.adopt(t.tune(self.tuner.report()))
        except Unavailable as e:
            log.info("tuning paused: %s", e)
            return
        except AuthError as e:
            log.error("auth failed: %s", e)
            self.auth_failed = True
            summary["error"] = "auth"
            return
        except Exception as e:  # e.g. a server too old for tuning: try again in an hour
            log.warning("server refused tuning, retrying in an hour: %s", e)
            self._tuning_next = time.monotonic() + 3600
            return
        self._tuning_next = time.monotonic() + TUNING_EVERY_S
