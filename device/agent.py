"""The capture pipeline: frame -> plate reads -> consensus -> GPS + clock + geofence -> queue."""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .config import Config
from .consensus import Consensus
from .geofence import Geofence
from .gps import GpsSource
from .recognizer import Recognizer
from .store import Store
from .sync import Syncer

log = logging.getLogger("alpr.agent")

MAX_CLOCK_SKEW = timedelta(minutes=2)


@dataclass
class Counters:
    frames: int = 0
    confirmed: int = 0
    queued: int = 0
    duplicate: int = 0
    faces_blurred: int = 0          # faces obscured in kept photos (device/faces.py)
    photos_no_face_check: int = 0   # photos not kept because the face check couldn't run
    skipped: dict = field(default_factory=dict)
    skip_examples: dict = field(default_factory=dict)  # reason -> GPS state at the last such drop

    def skip(self, why: str, example: dict | None = None):
        self.skipped[why] = self.skipped.get(why, 0) + 1
        if example is not None:
            self.skip_examples[why] = example


class Agent:
    def __init__(self, cfg: Config, recognizer: Recognizer, gps: GpsSource, store: Store,
                 geofence: Geofence | None = None, wall_clock=lambda: datetime.now(timezone.utc), led=None):
        self.cfg, self.rec, self.gps, self.store = cfg, recognizer, gps, store
        self.led = led  # status LED: blinks on every confirmed plate (device/led.py)
        self.fence = geofence or Geofence(cfg.blocked_states, cfg.border_buffer_m)
        self.consensus = Consensus(cfg.min_frames, cfg.min_confidence, cfg.track_timeout_s,
                                   photos=cfg.save_photos, photo_context=cfg.photo_context)
        self.wall_clock = wall_clock
        self.counters = Counters()
        self._fence_cache: tuple[float, float, object] | None = None
        self._skew_warned = False
        self.last_frame: dict = {}

    def _now_utc(self, fix) -> datetime | None:
        """Sighting time comes from the GPS satellites, not the system clock or an RTC.

        The fix's UTC time plus the (monotonic) time since it arrived. No GPS time, no record.
        """
        t = fix.utc_now()
        if t is not None and not self._skew_warned and abs(t - self.wall_clock()) > MAX_CLOCK_SKEW:
            self._skew_warned = True
            log.warning("system clock is %s off GPS time; using GPS time (is chrony running?)",
                        t - self.wall_clock())
        return t

    def gate(self) -> str | None:
        """Should this frame be read at all? None = yes, else the reason not to.

        Recognition only runs when a confirmed plate could actually be saved: a current GPS fix,
        precise enough, outside every blocked state (and its border buffer). Without a fix there
        is no way to know the device isn't in a blocked state, so nothing is read.
        """
        fix = self.gps.latest()
        if fix is None:
            return "frames_no_gps_fix"
        if fix.age() > self.cfg.max_fix_age_s:
            return "frames_stale_gps_fix"
        if fix.hdop is not None and fix.hdop > self.cfg.max_hdop:
            return "frames_poor_gps_precision"
        if not self._fence(fix.lat, fix.lon).allowed:
            return "frames_in_blocked_state"
        return None

    def fence_ok(self) -> bool:
        """True when a frame may be read (see ``gate``)."""
        return self.gate() is None

    def state_now(self) -> str | None:
        """State of the cached fence decision (for the drive summary), without a new lookup."""
        c = self._fence_cache
        return c[2].state if c else None

    def _fence(self, lat, lon):
        c = self._fence_cache
        if c and abs(c[0] - lat) < 1e-4 and abs(c[1] - lon) < 1e-4:
            return c[2]
        d = self.fence.check(lat, lon)
        self._fence_cache = (lat, lon, d)
        return d

    def process(self, frame, t: float, utc_override: datetime | None = None) -> list[tuple[str, str]]:
        """Run one frame. ``t`` is the source clock in seconds. Returns [(plate, result)]."""
        self.counters.frames += 1
        out = []
        t0 = time.perf_counter()
        reads = self.rec.read(frame)
        infer_ms = (time.perf_counter() - t0) * 1000
        confirmed = self.consensus.update(reads, t, frame)
        self.last_frame = {"infer_ms": infer_ms, "detections": self.rec.last_detections, "reads": len(reads),
                           "confirmed": [c.plate for c in confirmed]}
        dropped = 0
        for c in confirmed:
            self.counters.confirmed += 1
            fix = self.gps.latest()
            why = None
            if fix is None:
                why = "no_gps_fix"
            elif fix.age() > self.cfg.max_fix_age_s:
                why = "stale_gps_fix"
            elif fix.hdop is not None and fix.hdop > self.cfg.max_hdop:
                why = "poor_gps_precision"
            else:
                decision = self._fence(fix.lat, fix.lon)
                if not decision.allowed:
                    why = "geofenced"
                else:
                    when = utc_override or self._now_utc(fix)
                    if when is None:
                        why = "no_gps_time"
            if why:
                dropped += 1
                self.counters.skip(why, None if fix is None else {
                    "fix_age_s": round(fix.age(), 1), "hdop": fix.hdop, "has_utc": fix.utc is not None})
                log.warning("confirmed plate dropped: %s", why)
                continue
            jpeg = None
            if self.cfg.save_photos and c.photo is not None:
                from .faces import FaceCheckUnavailable
                from .photo import make_photo
                try:
                    # Faces are blurred here, before the photo exists anywhere but in memory.
                    jpeg, faces = make_photo(c.photo, c.photo_plate, self.cfg.photo_max_width,
                                             self.cfg.photo_jpeg_quality)
                    if faces:
                        self.counters.faces_blurred += faces
                except FaceCheckUnavailable as e:  # no face check, no photo; the sighting still counts
                    self.counters.photos_no_face_check += 1
                    log.error("photo not kept: %s", e)
                except Exception:  # a photo is a nice-to-have; never lose the sighting over it
                    log.exception("photo encode failed")
            result, _ = self.store.add(c.plate, c.confidence, when, fix.lat, fix.lon, decision.state, photo=jpeg)
            if result == "duplicate":
                self.counters.duplicate += 1
            else:
                self.counters.queued += 1
            log.info("%s %s conf=%.2f %s (%.5f,%.5f)", result, c.plate, c.confidence, decision.state, fix.lat, fix.lon)
            out.append((c.plate, result))
        if self.led is not None:
            # Two quick flashes = saved. One long flash = confirmed but NOT saved (see `device drives`).
            if out:
                self.led.confirmed()
            elif dropped:
                self.led.dropped()
        return out


class Background:
    """Sync and purge loops on a thread, independent of the camera loop."""

    def __init__(self, syncer: Syncer | None, store: Store, sync_interval_s: float, purge_interval_s: float = 3600,
                 clock=None, on_sync=None):
        self.syncer, self.store, self.clock, self.on_sync = syncer, store, clock, on_sync
        self.sync_interval, self.purge_interval = sync_interval_s, purge_interval_s
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._t.start()
        return self

    def _run(self):
        last_purge = 0.0
        while not self._stop.is_set():
            if time.monotonic() - last_purge >= self.purge_interval:
                n = self.store.purge(now=self.clock.now() if self.clock else None)
                if n:
                    log.info("purged %d local sightings", n)
                last_purge = time.monotonic()
            if self.syncer:
                try:
                    s = self.syncer.sync_once()
                except Exception:  # never let one bad cycle end syncing for the rest of the drive
                    log.exception("sync cycle failed")
                    s = {"via": None, "sent": 0, "results": {}, "error": "sync crashed (see journal)"}
                if s["sent"] or s.get("error"):
                    log.info("sync: %s", s)
                if self.on_sync:
                    self.on_sync(s)
            self._stop.wait(self.sync_interval)

    def stop(self):
        self._stop.set()
        self._t.join(timeout=5)
