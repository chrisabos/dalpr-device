"""The capture pipeline: frame -> plate reads -> consensus -> GPS + clock + geofence -> queue."""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .capture import cut
from .config import Config
from .consensus import Consensus
from .finds import Finds
from .geofence import Geofence
from .gps import GpsSource
from .looks import look
from .photo import cut_off
from .recognizer import Recognizer
from .scene import Picture, SceneMaker
from .store import Store
from .sync import Syncer

log = logging.getLogger("alpr.agent")

MAX_CLOCK_SKEW = timedelta(minutes=2)
LAST_FIX_SAVE_EVERY_S = 30.0


@dataclass(frozen=True)
class Position:
    """Where a plate was seen, as well as the device knows.

    ``locked`` is True with a fresh, precise fix. Without one the position is the latest
    coordinate the device had (this run's last fix, else the one saved before the last restart)
    and ``fix_age_s`` says how old that coordinate was at the time of the picture.
    """
    lat: float
    lon: float
    locked: bool
    fix_age_s: float | None
    utc_now: datetime | None    # current satellite time, when this run's GPS has given one


@dataclass(frozen=True)
class Where:
    """Time and place of a frame, or why a plate read in it can't be saved."""
    why: str | None
    gps_state: dict | None = None  # for the skip counters
    pos: Position | None = None
    state: str | None = None
    when: datetime | None = None
    bundle: str | None = None    # settings the frame was read with (device/tuning.py)
    picture: Picture | None = None  # the frame, for its photos (device/scene.py)

    def keep(self) -> None:
        """This frame gave a car's best read so far (called by ``Consensus``)."""
        if self.picture is not None and self.why is None:
            self.picture.keep()


@dataclass
class Counters:
    frames: int = 0
    confirmed: int = 0
    queued: int = 0
    queued_without_gps_lock: int = 0   # saved with the last known coordinate, flagged gps_locked=false
    duplicate: int = 0
    cut_off: int = 0                # reads dropped because the plate touched the top or bottom of the ROI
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
                 geofence: Geofence | None = None, wall_clock=lambda: datetime.now(timezone.utc), led=None,
                 last_fix_path: str | os.PathLike | None = None, utc_clock=None,
                 scenes: SceneMaker | None = None):
        self.cfg, self.rec, self.gps, self.store = cfg, recognizer, gps, store
        # Time for a sighting taken with no satellite time this run: GPS-corrected clock if given.
        self.utc_clock = utc_clock or wall_clock
        # Last good fix, kept on disk so a restart without a lock still knows where it last was.
        self.last_fix_path = Path(last_fix_path) if last_fix_path else None
        self._saved = self._load_last_fix()
        self._saved_at = float("-inf")  # not 0: monotonic() can be small right after boot
        self.scenes = scenes  # makes the full photos; None = plate photos only
        self.led = led  # status LED: blinks on every confirmed plate (device/led.py)
        self.fence = geofence or Geofence(cfg.blocked_states, cfg.border_buffer_m)
        self.consensus = Consensus(cfg.min_frames, cfg.min_confidence, cfg.track_timeout_s,
                                   photos=cfg.save_photos, photo_context=cfg.photo_context,
                                   vote_frames=cfg.vote_frames, vote_wait_s=cfg.vote_wait_s)
        self.finds = Finds(cfg.track_timeout_s)
        self.bundle: str | None = None  # id of the settings bundle in use, when it should get the credit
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

        Recognition only runs when a confirmed plate could actually be saved: outside every blocked
        state (and its border buffer). With a fresh, precise fix that is judged from the fix. Without
        a lock (``upload_without_gps_lock``) it is judged from the last known coordinate, and the
        sighting is flagged; with no coordinate at all there is no way to know the device isn't in
        a blocked state, so nothing is read.
        """
        fix = self.gps.latest()
        if not self.cfg.upload_without_gps_lock or (fix is None and self._saved is None):
            why = self._lock_problem(fix)
            if why:
                return "frames_" + why
        pos = self.position()
        if pos is None:
            return "frames_no_gps_fix"
        if not self._fence(pos.lat, pos.lon).allowed:
            return "frames_in_blocked_state"
        return None

    def gps_locked(self) -> bool:
        """True with a fresh, precise fix (frames read without one are flagged)."""
        return self._lock_problem(self.gps.latest()) is None

    def _lock_problem(self, fix) -> str | None:
        if fix is None:
            return "no_gps_fix"
        if fix.age() > self.cfg.max_fix_age_s:
            return "stale_gps_fix"
        if fix.hdop is not None and fix.hdop > self.cfg.max_hdop:
            return "poor_gps_precision"
        return None

    def position(self) -> Position | None:
        """Best position right now: the fix when locked, else the latest coordinate the device had."""
        fix = self.gps.latest()
        if fix is not None and self._lock_problem(fix) is None:
            self._remember(fix)
            return Position(fix.lat, fix.lon, True, round(fix.age(), 1), fix.utc_now())
        if fix is not None:  # this run's last fix: stale, or not precise enough
            return Position(fix.lat, fix.lon, False, round(fix.age(), 1), fix.utc_now())
        s = self._saved
        if s is None:
            return None
        age = None
        if s.get("utc"):
            try:
                age = max(0.0, round((self.utc_clock() - datetime.fromisoformat(s["utc"])).total_seconds(), 1))
            except (TypeError, ValueError):
                age = None
        return Position(s["lat"], s["lon"], False, age, None)

    def _remember(self, fix) -> None:
        """Keep the last good fix in memory, and on disk every ``LAST_FIX_SAVE_EVERY_S``."""
        utc = fix.utc_now() or self.utc_clock()
        self._saved = {"lat": fix.lat, "lon": fix.lon, "utc": utc.isoformat()}
        if self.last_fix_path is None or time.monotonic() - self._saved_at < LAST_FIX_SAVE_EVERY_S:
            return
        self._saved_at = time.monotonic()
        try:
            self.last_fix_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.last_fix_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._saved))
            os.replace(tmp, self.last_fix_path)
        except OSError as e:
            log.warning("could not save last GPS fix: %s", e)

    def _load_last_fix(self) -> dict | None:
        if self.last_fix_path is None:
            return None
        try:
            d = json.loads(self.last_fix_path.read_text())
            lat, lon = float(d["lat"]), float(d["lon"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            return None
        return {"lat": lat, "lon": lon, "utc": d.get("utc")}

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

    def _where(self, utc_override: datetime | None = None, picture: Picture | None = None) -> Where:
        """Judge GPS, geofence and time for the frame just read."""
        fix = self.gps.latest()
        why, pos, state, when = None, None, None, None
        if not self.cfg.upload_without_gps_lock:
            why = self._lock_problem(fix)
        if why is None:
            pos = self.position()
            if pos is None:
                why = "no_gps_fix"
            else:
                decision = self._fence(pos.lat, pos.lon)
                state = decision.state
                if not decision.allowed:
                    why = "geofenced"
                elif utc_override is not None:
                    when = utc_override
                elif pos.locked:
                    when = self._now_utc(fix)
                    if when is None:
                        why = "no_gps_time"
                else:
                    # No lock: satellite time if this run has had it, else the (GPS-corrected) clock.
                    when = pos.utc_now or self.utc_clock()
        gps_state = None if why is None or fix is None else {
            "fix_age_s": round(fix.age(), 1), "hdop": fix.hdop, "has_utc": fix.utc is not None}
        return Where(why, gps_state, pos, state, when, self.bundle, picture)

    def process(self, frame, t: float, utc_override: datetime | None = None, view=None,
                area=None) -> list[tuple[str, str]]:
        """Run one frame. ``t`` is the source clock in seconds. Returns [(plate, result)].

        Plates are read only in ``view``, a pixel rect (x, y, w, h) of ``frame`` (default: all of
        it); photos may use the rest of ``frame``. ``area`` is everything the views cover between
        them. A plate cut by the edge of ``view`` is not used: another view or frame shows it whole.
        If it was at the top or bottom of ``area`` it is counted, as that hints at a badly aimed camera.
        """
        self.counters.frames += 1
        if frame is not None:
            view = view or (0, 0, frame.shape[1], frame.shape[0])
            area = area or view
        t0 = time.perf_counter()
        reads = self.rec.read(frame if frame is None else cut(frame, view))
        infer_ms = (time.perf_counter() - t0) * 1000
        boxes = list(self.rec.last_boxes)
        if frame is not None:
            x, y = view[:2]
            boxes = [(b[0] + x, b[1] + y, b[2] + x, b[3] + y) for b in boxes]
            found = boxes  # every plate in view, also those cut off by its edge
            boxes = [b for b in boxes if not cut_off(b, view)]
            reads = [r if r.box is None else replace(r, box=(r.box[0] + x, r.box[1] + y, r.box[2] + x, r.box[3] + y))
                     for r in reads]
            cut_reads = [r for r in reads if cut_off(r.box, view)]
            self.counters.cut_off += sum(cut_off(r.box, area, sides=False) for r in cut_reads)
            reads = [r for r in reads if r not in cut_reads]
        # Voting can save a plate a moment after it was read, so the place and time are taken now.
        picture = None
        if reads and frame is not None and self.cfg.save_photos:
            picture = Picture(frame, found, {r.text: r.box for r in reads if r.box is not None},
                              self.cfg.scene_max_width if self.scenes is not None else 0)
        where = self._where(utc_override, picture) if reads else None
        texts = {r.box: r.text for r in reads}
        self.finds.update([(b, texts.get(b)) for b in boxes], t, None if frame is None else {
            b: look(cut(frame, (b[0], b[1], b[2] - b[0], b[3] - b[1]))) for b in boxes})
        confirmed = self.consensus.update(reads, t, frame, context=where)
        if picture is not None:
            picture.release()
        self.last_frame = {"infer_ms": infer_ms, "detections": self.rec.last_detections, "reads": len(reads),
                           "confirmed": [c.plate for c in confirmed]}
        return self._save(confirmed)

    def flush(self) -> list[tuple[str, str]]:
        """Save plates still waiting for more frames. Call when reading pauses or stops."""
        return self._save(self.consensus.flush())

    def tune(self) -> None:
        """The settings in ``cfg`` changed (device/tuning.py). Call ``flush`` first."""
        self.rec.tune(self.cfg)
        self.consensus.tune(self.cfg)

    def start_over(self) -> list[tuple[str, str]]:
        """Save what can be saved, then treat every car still in view as new, so that each car counts
        for one settings bundle only."""
        out = self.flush()
        self.consensus.tracks = []
        self.finds.reset()
        return out

    def _save(self, confirmed) -> list[tuple[str, str]]:
        out = []
        dropped = 0
        for c in confirmed:
            self.counters.confirmed += 1
            looked = self.finds.saved(c.plate)
            where, pos = c.context, c.context.pos
            if where.why:
                dropped += 1
                self.counters.skip(where.why, where.gps_state)
                log.warning("confirmed plate dropped: %s", where.why)
                continue
            jpeg = plate_box = None
            picture = where.picture
            if self.cfg.save_photos and c.photo is not None:
                from .faces import FaceCheckUnavailable
                from .photo import make_photo, plate_box_header
                try:
                    # Faces are blurred here, before the photo exists anywhere but in memory.
                    jpeg, faces = make_photo(c.photo, c.photo_plate, self.cfg.photo_max_width,
                                             self.cfg.photo_jpeg_quality,
                                             picture.others_in_crop(c.plate, self.cfg.photo_context) if picture else (),
                                             self.cfg.photo_lossless)
                    plate_box = plate_box_header(c.photo_plate, c.photo)
                    if faces:
                        self.counters.faces_blurred += faces
                except FaceCheckUnavailable as e:  # no face check, no photo; the sighting still counts
                    self.counters.photos_no_face_check += 1
                    log.error("photo not kept: %s", e)
                except Exception:  # a photo is a nice-to-have; never lose the sighting over it
                    log.exception("photo encode failed")
            result, sid = self.store.add(c.plate, c.confidence, where.when, pos.lat, pos.lon, where.state, photo=jpeg,
                                         gps_locked=pos.locked, gps_fix_age_s=pos.fix_age_s, plate_box=plate_box,
                                         bundle=where.bundle, look=looked)
            if result == "duplicate":
                self.counters.duplicate += 1
            else:
                self.counters.queued += 1
                if self.scenes is not None and picture is not None and picture.small is not None:
                    self.scenes.add(sid, c.plate, picture)
                self.finds.steps["kept"] += 1
                if not pos.locked:
                    self.counters.queued_without_gps_lock += 1
            log.info("%s %s conf=%.2f %s (%.5f,%.5f)%s", result, c.plate, c.confidence, where.state, pos.lat,
                     pos.lon, "" if pos.locked else f" NO GPS LOCK, last fix {pos.fix_age_s} s old")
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
