"""Camera tuning: run the bundles of settings the server hands out, in turn, and count how each one does.

The server (dalpr-backend app/tuning.py) compares bundles by the share of found plates that were read
correctly. The camera's part:

* Fetch the bundles when it starts and has internet, then again every 15 minutes while online. They are kept in
  ``$ALPR_HOME/tuning.json``, so a start without internet carries on with the last ones.
* Switch to another bundle after every ``rotate_s`` of reading, in a new random order each time round, so
  every bundle gets its share of each road, speed and light.
* Run each bundle only in its own light: the server tests day and night apart, and ``sun.py`` says which it is.
  Around sunrise and sunset, or with no position, the camera runs its own settings and nothing is counted.
* Count per bundle: plates the first scan found, how many of those were read, how far the others got and how they looked
  (``finds.py``), and time spent. Totals only.
  Each saved plate also carries its bundle's id, so staff reviews can be credited to it.

For ``SETTLE_S`` after a switch nothing is counted, while the shutter, focus and brightness take effect.

Only the settings in ``TUNABLE`` can be changed this way, and only within these limits. The first scan (detector,
search area and views) is not among them, nor is anything about location, blocked states, faces or uploads.
"""
from __future__ import annotations

import json
import logging
import os
import random
import threading
import uuid
from pathlib import Path

log = logging.getLogger("alpr.tuning")

SETTLE_S = 3.0
WRITE_EVERY_S = 10.0
KEEP_COUNTS = 60          # bundles whose totals are kept and sent
LIGHTS = ("day", "night")


def _number(low: float, high: float):
    return lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and low <= v <= high


def _whole(low: int, high: int):
    return lambda v: isinstance(v, int) and not isinstance(v, bool) and low <= v <= high


def _switch(v) -> bool:
    return isinstance(v, bool)


# Setting -> is this value allowed? Must cover SPACE in dalpr-backend app/tuning.py.
TUNABLE = {
    "shutter_us": _whole(100, 4000),
    "night_shutter_us": _whole(100, 8000),
    "target_luma": _number(50, 200),
    "lens_position": _number(0.0, 0.3),
    "ocr_pad": _number(0.0, 0.3),
    "ocr_large_model": _switch,
    "ocr_red_channel": _switch,
    "min_confidence": _number(0.1, 0.95),
    "vote_frames": _whole(1, 20),
    "vote_wait_s": _number(0.1, 10.0),
}


def allowed(settings) -> bool:
    return isinstance(settings, dict) and all(k in TUNABLE and TUNABLE[k](v) for k, v in settings.items())


class Tuner:
    def __init__(self, cfg, path: str | os.PathLike, prepare=None, rng: random.Random | None = None):
        """``prepare(settings) -> bool`` gets the camera ready for a bundle (loads its models) and says whether
        it can run now. It may use the network, so it is only called off the camera loop."""
        self.cfg, self.path, self._prepare = cfg, Path(path), prepare
        self._own = {k: getattr(cfg, k) for k in TUNABLE if hasattr(cfg, k)}  # what a bundle leaves out stays as configured
        self._rng = rng or random.Random()
        self._lock = threading.Lock()   # the sync thread sends and adopts while the camera loop counts
        self.run_id = uuid.uuid4().hex
        self.rotate_s = 180.0
        self.bundles: list[dict] = []
        self.counts: dict[str, dict] = {}
        self.unsupported: list[str] = []
        self._ready: set[str] = set()
        self._order: list[str] = []
        self.light: str | None = None    # "day", "night" or None (neither); set by the run loop
        self.active: str | None = None   # the bundle whose settings are in use
        self._spent = 0.0                # reading time since the last switch
        self._last_write = 0.0
        self._load()

    @property
    def current(self) -> str | None:
        """The bundle to credit now, or None (no bundles, or still settling after a switch)."""
        return self.active if self.active and self._spent >= SETTLE_S else None

    # ---------------------------------------------------------------- camera loop
    def tick(self, dt: float) -> bool:
        """Once per frame that is read, with the reading time since the last one. True if the settings in
        ``cfg`` were changed and the camera has to take them up."""
        with self._lock:
            before = self.current
            self._spent += dt
            if before:
                self._count(before)["seconds"] += dt
            running = {b["id"] for b in self.bundles if b["id"] in self._ready and b["light"] == self.light}
            if self.active in running and (self._spent < self.rotate_s + SETTLE_S or len(running) == 1):
                return False
            if not running:
                return self._use(None) if self.active else False
            self._order = [i for i in self._order if i in running]
            if not self._order:
                self._order = sorted(running)
                self._rng.shuffle(self._order)
                if len(self._order) > 1 and self._order[0] == self.active:
                    self._order.append(self._order.pop(0))
            return self._use(self._order.pop(0))

    def _use(self, bundle_id: str | None) -> bool:
        settings = next((b["settings"] for b in self.bundles if b["id"] == bundle_id), {})
        for k, own in self._own.items():
            setattr(self.cfg, k, settings.get(k, own))
        self.active, self._spent = bundle_id, 0.0
        log.info("settings bundle %s: %s", bundle_id, settings or "defaults")
        return True

    def add(self, bundle_id: str | None, found: int, read: int, steps: dict | None = None) -> None:
        """Plates newly found and newly read with a bundle, and how far finds got (``Finds.steps``).
        None: with no bundle, so not counted."""
        with self._lock:
            if bundle_id and (found or read or steps):
                c = self._count(bundle_id)
                c["found"] += found
                c["read"] += read
                for k, n in (steps or {}).items():
                    c["steps"][k] = c["steps"].get(k, 0) + n

    def _count(self, bundle_id: str) -> dict:
        return self.counts.setdefault(bundle_id, {"found": 0, "read": 0, "seconds": 0.0, "steps": {}})

    # ---------------------------------------------------------------- sync thread
    def report(self) -> dict:
        with self._lock:
            return {"run_id": self.run_id, "by_light": True, "unsupported": list(self.unsupported),
                    "counts": [{"bundle": k, "found": c["found"], "read": min(c["read"], c["found"]),
                                "seconds": int(c["seconds"]), "steps": dict(c["steps"])} for k, c in self.counts.items()]}

    def adopt(self, plan: dict) -> None:
        """Take the server's bundles. Any with a setting or value this version doesn't allow is refused, and one
        that doesn't say which light it is for (from an older server) is left alone."""
        bundles, unsupported = [], []
        for b in plan.get("bundles") or []:
            if b.get("light") not in LIGHTS:
                continue
            if allowed(b.get("settings")):
                bundles.append({"id": str(b["id"]), "light": b["light"], "settings": b["settings"]})
            else:
                unsupported.append(str(b["id"]))
                log.warning("can't run settings bundle %s: %s", b["id"], b.get("settings"))
        with self._lock:
            self.bundles, self.unsupported = bundles, unsupported
            self.rotate_s = min(max(float(plan.get("rotate_s") or 180), 30.0), 3600.0)
            ids = {b["id"] for b in bundles}
            for old in [k for k in self.counts if k not in ids][:-KEEP_COUNTS]:
                del self.counts[old]
        self.prepare()
        self.write(force=True)

    def prepare(self) -> None:
        """Get every bundle ready. One that can't run (its model isn't downloaded
        yet, or it needs a setting this version lacks) sits out until it can."""
        for b in self.bundles:
            if set(b["settings"]) <= set(self._own) and b["id"] not in self._ready and (self._prepare is None or self._prepare(b["settings"])):
                self._ready.add(b["id"])

    # ---------------------------------------------------------------- file
    def write(self, now: float = 0.0, force: bool = False) -> None:
        if not force and now - self._last_write < WRITE_EVERY_S:
            return
        self._last_write = now or self._last_write
        with self._lock:
            text = json.dumps({"run_id": self.run_id, "rotate_s": self.rotate_s, "bundles": self.bundles,
                               "counts": self.counts})
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                tmp = self.path.with_suffix(".tmp")
                tmp.write_text(text)
                os.replace(tmp, self.path)
            except OSError as e:
                log.warning("could not save tuning totals: %s", e)

    def _load(self) -> None:
        try:
            d = json.loads(self.path.read_text())
            counts = {str(k): {"found": int(c["found"]), "read": int(c["read"]), "seconds": float(c["seconds"]),
                               "steps": {str(s): int(n) for s, n in c.get("steps", {}).items()}}
                      for k, c in d["counts"].items()}
            bundles = [b for b in d["bundles"] if b.get("light") in LIGHTS and allowed(b["settings"])]
            run_id, rotate_s = str(d["run_id"]), float(d["rotate_s"])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return
        self.run_id, self.rotate_s, self.bundles, self.counts = run_id, rotate_s, bundles, counts
