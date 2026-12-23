"""Miles driven and hours online, kept per day and sent to the backend.

``run`` ticks this once per camera frame. It keeps running totals per day:

* ``meters``: distance driven, from GPS. Only fresh, precise fixes count, and only once the car has
  moved ``MIN_STEP_M`` from the last counted point, so a parked car's GPS wander adds nothing. A jump
  faster than ``MAX_SPEED_MPS`` (a bad fix) is not counted, and nor is a gap with no fix longer than
  ``MAX_GAP_S`` (the route in between is unknown).
* ``online_s``: seconds the camera service was running.
* ``moving_s``: of those, seconds spent driving: the car was moving (GPS speed of at least
  ``MOVING_MPS``) or in a short stop such as a red light. A stop counts once the car has driven
  ``RESUME_M`` away from it, if it lasted no more than ``max_stop_s``. A longer stop counts as parked,
  all of it, so a camera left running in a parked car shows online hours with no driving hours.
* ``reading_s``: seconds plates were being read (GPS fix good, outside blocked states).
* ``plates_confirmed`` / ``plates_saved``: plates read for sure, and kept for upload. Per hour of
  reading, these show how well capture is working.

Totals only: never positions. They live in ``$ALPR_HOME/metrics.json`` (rewritten atomically every few
seconds, so pulling the power loses at most that much) and go to ``POST /v1/device/metrics`` after the
sightings. The server keeps the larger of what it has and what it is sent for each day, so resending
is harmless and nothing is lost if an upload fails.

The server's answer carries the time zone days are counted in, so a day ends at local midnight, and
``max_stop_s``. Both are kept in the file. Until a server sends a time zone, days are UTC days.
"""
from __future__ import annotations

import json
import math
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

MIN_STEP_M = 20.0        # ignore GPS wander below this while parked or crawling
MAX_SPEED_MPS = 70.0     # ~157 mph: anything faster between two fixes is a bad fix
MAX_GAP_S = 600.0        # longer without a usable fix: don't guess the distance in between
MOVING_MPS = 2.2         # 5 mph
MOVED_RECENTLY_S = 30.0  # no speed from the receiver: moving if a step was counted this recently
MAX_STOP_S = 300.0       # a stop up to this long is part of the drive (the server can change it)
RESUME_M = 50.0          # a stop is over once the car is this far away: GPS wander while parked isn't
MAX_TICK_S = 120.0       # a longer pause between frames counts as this much online time at most
WRITE_EVERY_S = 10.0
KEEP_DAYS = 400          # days kept on the device
SEND_DAYS = 14           # at most this many changed days per upload
METERS_PER_MILE = 1609.344
FIELDS = ("meters", "online_s", "moving_s", "reading_s", "plates_confirmed", "plates_saved")


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371008.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


class Metrics:
    def __init__(self, path: str | os.PathLike, max_fix_age_s: float = 3.0, max_hdop: float = 5.0,
                 clock=time.time, mono=time.monotonic):
        """``clock`` gives UTC seconds (pass ``GpsClock.now`` so days follow satellite time);
        ``mono`` is for elapsed time."""
        self.path, self.max_fix_age_s, self.max_hdop = Path(path), max_fix_age_s, max_hdop
        self.clock, self.mono = clock, mono
        self.days: dict[str, dict] = {}
        self.acked: dict[str, list] = {}
        self.max_stop_s = MAX_STOP_S
        self.timezone: str | None = None  # IANA name from the server; None: UTC days
        self._tz = timezone.utc
        self._stop = None        # [(lat, lon) or None, seconds] of the stop the car is in
        self._was_moving = False
        self._last_pos = None    # (lat, lon) of the last good fix
        self._anchor = None      # (lat, lon, mono time) of the last counted point
        self._last_fix_at = None
        self._last_tick = None
        self._last_step = None    # mono time a distance step was last counted
        self._plates = None       # (confirmed, saved) run counters at the last tick
        self._last_write = 0.0
        self._lock = threading.Lock()  # the sync thread reads while the camera loop ticks
        self._load()

    # ---------------------------------------------------------------- inputs
    def tick(self, fix=None, reading: bool = False, confirmed: int | None = None, saved: int | None = None) -> None:
        """Once per camera frame: the latest GPS fix (or None), whether plates are being read, and the
        run's running totals of confirmed and saved plates (agent.counters)."""
        now = self.mono()
        with self._lock:
            day = self._day()
            self._move(fix, day, now)
            if self._last_tick is not None:
                dt = min(max(now - self._last_tick, 0.0), MAX_TICK_S)
                day["online_s"] += dt
                self._drive(fix, day, dt, now)
                if reading:
                    day["reading_s"] += dt
            self._last_tick = now
            if confirmed is not None and saved is not None:
                if self._plates is not None:
                    day["plates_confirmed"] += max(confirmed - self._plates[0], 0)
                    day["plates_saved"] += max(saved - self._plates[1], 0)
                self._plates = (confirmed, saved)

    def _drive(self, fix, day: dict, dt: float, now: float) -> None:
        """Count moving time now, and a short stop once the car has driven away from it."""
        moving, pos = self._moving(fix, now), (fix.lat, fix.lon) if self._fresh(fix) else None
        if moving:
            day["moving_s"] += dt
        elif self._stop is not None:
            self._stop[1] += dt
        elif self._was_moving:
            self._stop = [pos or self._last_pos, dt]
        if self._stop is not None and pos is not None:
            if self._stop[0] is None:
                self._stop[0] = pos
            elif moving and haversine_m(*self._stop[0], *pos) >= RESUME_M:
                if self._stop[1] <= self.max_stop_s:
                    day["moving_s"] += self._stop[1]
                self._stop = None
        self._was_moving = moving
        self._last_pos = pos or self._last_pos

    def configure(self, answer) -> None:
        """Take the time zone and longest stop from the server's answer. Anything unusable is ignored."""
        if not isinstance(answer, dict):
            return
        zone, stop = answer.get("timezone"), answer.get("max_stop_s")
        with self._lock:
            if isinstance(zone, str):
                try:
                    self._tz, self.timezone = ZoneInfo(zone), zone
                except (OSError, ValueError, KeyError):  # unknown name, or no time zone data on this system
                    pass
            if isinstance(stop, (int, float)) and not isinstance(stop, bool) and 0 <= stop <= 3600:
                self.max_stop_s = float(stop)

    def _fresh(self, fix) -> bool:
        return (fix is not None and self.mono() - fix.at <= self.max_fix_age_s
                and (fix.hdop is None or fix.hdop <= self.max_hdop))

    def _moving(self, fix, now: float) -> bool:
        if self._fresh(fix) and fix.speed_mps is not None:
            return fix.speed_mps >= MOVING_MPS
        return self._last_step is not None and now - self._last_step <= MOVED_RECENTLY_S

    def _move(self, fix, day: dict, now: float) -> None:
        if fix is None or fix.at == self._last_fix_at:
            return
        self._last_fix_at = fix.at
        if not self._fresh(fix):
            return
        if self._anchor is None:
            self._anchor = (fix.lat, fix.lon, fix.at)
            return
        lat, lon, at = self._anchor
        dt = fix.at - at
        d = haversine_m(lat, lon, fix.lat, fix.lon)
        if dt > MAX_GAP_S or (dt > 0 and d / dt > MAX_SPEED_MPS) or dt <= 0:
            self._anchor = (fix.lat, fix.lon, fix.at)  # start again from here, count nothing
            return
        if d >= MIN_STEP_M:
            day["meters"] += d
            self._anchor = (fix.lat, fix.lon, fix.at)
            if d / dt >= MOVING_MPS:
                self._last_step = now

    def _day(self) -> dict:
        key = datetime.fromtimestamp(self.clock(), self._tz).date().isoformat()
        return self.days.setdefault(key, {f: 0.0 if f.endswith("_s") or f == "meters" else 0 for f in FIELDS})

    # ---------------------------------------------------------------- output
    def totals(self) -> dict:
        with self._lock:
            t = {f: sum(d[f] for d in self.days.values()) for f in FIELDS}
        return {"miles": round(t["meters"] / METERS_PER_MILE, 1), "hours_online": round(t["online_s"] / 3600, 1),
                "hours_moving": round(t["moving_s"] / 3600, 1), "hours_reading": round(t["reading_s"] / 3600, 1),
                "plates_confirmed": t["plates_confirmed"], "plates_saved": t["plates_saved"], "days": len(self.days)}

    @staticmethod
    def _wire(day: str, v: dict) -> dict:
        return {"day": day, "meters": round(v["meters"], 1),
                **{f: int(v[f]) for f in FIELDS if f != "meters"}}

    def unsent(self) -> list[dict]:
        """Days that changed since the server last took them, newest last."""
        with self._lock:
            out = [w for w in (self._wire(k, v) for k, v in sorted(self.days.items()))
                   if self.acked.get(w["day"]) != [w[f] for f in FIELDS]]
        return out[-SEND_DAYS:]

    def mark_sent(self, days: list[dict]) -> None:
        with self._lock:
            for d in days:
                self.acked[d["day"]] = [d[f] for f in FIELDS]
        self.write(force=True)

    def write(self, force: bool = False) -> None:
        now = self.mono()
        if not force and now - self._last_write < WRITE_EVERY_S:
            return
        self._last_write = now
        with self._lock:
            keep = sorted(self.days)[-KEEP_DAYS:]
            self.days = {k: self.days[k] for k in keep}
            self.acked = {k: v for k, v in self.acked.items() if k in self.days}
            text = json.dumps({"version": 1, "timezone": self.timezone, "max_stop_s": self.max_stop_s, "days": self.days, "acked": self.acked}, indent=1)
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(text)
            os.replace(tmp, self.path)
        except OSError:
            pass  # never let bookkeeping stop plate reading

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return
        self.configure(data)
        for k, v in (data.get("days") or {}).items():
            try:
                self.days[str(k)] = {f: (float if f.endswith("_s") or f == "meters" else int)(v.get(f, 0))
                                     for f in FIELDS}
            except (KeyError, TypeError, ValueError):
                continue
        self.acked = {k: v for k, v in (data.get("acked") or {}).items() if isinstance(v, list)}


def read_totals(path: str | os.PathLike) -> dict | None:
    """Totals from the file, for ``python -m device status`` (no service needed)."""
    p = Path(path)
    if not p.exists():
        return None
    return Metrics(p).totals()
