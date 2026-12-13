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
    skipped: dict = field(default_factory=dict)

    def skip(self, why: str):
        self.skipped[why] = self.skipped.get(why, 0) + 1


class Agent:
    def __init__(self, cfg: Config, recognizer: Recognizer, gps: GpsSource, store: Store,
                 geofence: Geofence | None = None, wall_clock=lambda: datetime.now(timezone.utc), led=None):
        self.cfg, self.rec, self.gps, self.store = cfg, recognizer, gps, store
        self.led = led  # status LED: blinks on every confirmed plate (device/led.py)
        self.fence = geofence or Geofence(cfg.blocked_states, cfg.border_buffer_m)
        self.consensus = Consensus(cfg.min_frames, cfg.min_confidence, cfg.track_timeout_s)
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

    def fence_ok(self) -> bool:
        """Cheap pre-check so the camera pipeline doesn't run at all inside a blocked state."""
        fix = self.gps.latest()
        if fix is None:
            return True  # can't tell yet; per-read check below still refuses without a fix
        return self._fence(fix.lat, fix.lon).allowed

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
        confirmed = self.consensus.update(reads, t)
        self.last_frame = {"infer_ms": infer_ms, "detections": self.rec.last_detections, "reads": len(reads),
                           "confirmed": [c.plate for c in confirmed]}
        if confirmed and self.led is not None:
            self.led.confirmed()
        for c in confirmed:
            self.counters.confirmed += 1
            fix = self.gps.latest()
            if fix is None:
                self.counters.skip("no_gps_fix"); continue
            if fix.age() > self.cfg.max_fix_age_s:
                self.counters.skip("stale_gps_fix"); continue
            if fix.hdop is not None and fix.hdop > self.cfg.max_hdop:
                self.counters.skip("poor_gps_precision"); continue
            decision = self._fence(fix.lat, fix.lon)
            if not decision.allowed:
                self.counters.skip("geofenced"); continue
            when = utc_override or self._now_utc(fix)
            if when is None:
                self.counters.skip("no_gps_time"); continue
            result, _ = self.store.add(c.plate, c.confidence, when, fix.lat, fix.lon, decision.state)
            if result == "duplicate":
                self.counters.duplicate += 1
            else:
                self.counters.queued += 1
            log.info("%s %s conf=%.2f %s (%.5f,%.5f)", result, c.plate, c.confidence, decision.state, fix.lat, fix.lon)
            out.append((c.plate, result))
        return out


class Background:
    """Sync and purge loops on a thread, independent of the camera loop."""

    def __init__(self, syncer: Syncer | None, store: Store, sync_interval_s: float, purge_interval_s: float = 3600,
                 clock=None):
        self.syncer, self.store, self.clock = syncer, store, clock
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
                s = self.syncer.sync_once()
                if s["sent"] or s.get("error"):
                    log.info("sync: %s", s)
            self._stop.wait(self.sync_interval)

    def stop(self):
        self._stop.set()
        self._t.join(timeout=5)
