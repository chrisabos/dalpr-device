"""Per-drive summary that survives power cuts: what was read, what was saved, and why not.

``run`` keeps one small JSON file per start of the service in ``$ALPR_HOME/drives/``, rewritten
(atomically) every few seconds and on every confirmed plate, so pulling the power (ignition off)
loses at most a few seconds. ``python -m device drives`` prints the latest ones with a one-line
verdict, so a drive can be checked afterwards without the system journal.

It holds counts only: frames, confirmed / saved / dropped plates and the reason for each drop,
GPS health, US states driven through, and upload results with the server's reasons. Never plate
text, never positions.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

WRITE_EVERY_S = 10.0
KEEP = 200


class DriveLog:
    def __init__(self, directory: str | os.PathLike, version: str, counters, clock=time.time, keep: int = KEEP,
                 scenes=None):
        self.scenes = scenes  # device/scene.py: its counters go in the summary
        self.dir, self.version, self.counters, self.clock, self.keep = Path(directory), version, counters, clock, keep
        self.started = clock()
        stamp = datetime.fromtimestamp(self.started, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.path = self.dir / f"{stamp}-{os.getpid()}.json"
        self.gps = {"frames_fresh_fix": 0, "frames_no_fix": 0, "frames_stale_fix": 0, "frames_poor_hdop": 0,
                    "first_fix_after_s": None, "hdop_max": None, "sats_used_max": None, "last": None}
        self.states: dict[str, int] = {}
        self.sync = {"cycles": 0, "uploaded": 0, "results": {}, "rejected_reasons": {}, "last_error": None,
                     "last_ok": None}
        self._last_write = 0.0
        self._lock = threading.Lock()  # add_sync runs on the sync thread
        self.ended = None
        self._prune()

    # ---------------------------------------------------------------- inputs
    def gps_tick(self, fix, max_age_s: float, max_hdop: float, sats_used: int | None = None) -> None:
        """Once per camera frame: how healthy was GPS while driving."""
        g = self.gps
        if fix is None:
            g["frames_no_fix"] += 1
        elif fix.age() > max_age_s:
            g["frames_stale_fix"] += 1
        elif fix.hdop is not None and fix.hdop > max_hdop:
            g["frames_poor_hdop"] += 1
        else:
            g["frames_fresh_fix"] += 1
            if g["first_fix_after_s"] is None:
                g["first_fix_after_s"] = round(self.clock() - self.started)
        if fix is not None and fix.hdop is not None:
            g["hdop_max"] = max(g["hdop_max"] or 0.0, round(fix.hdop, 1))
        if sats_used is not None:
            g["sats_used_max"] = max(g["sats_used_max"] or 0, sats_used)
        g["last"] = None if fix is None else {"age_s": round(fix.age(), 1),
                                              "hdop": None if fix.hdop is None else round(fix.hdop, 1),
                                              "has_utc": fix.utc is not None, "sats_used": sats_used}

    def state_tick(self, state: str | None) -> None:
        key = state or "none"
        self.states[key] = self.states.get(key, 0) + 1

    def add_sync(self, summary: dict) -> None:
        with self._lock:
            self._add_sync(summary)

    def _add_sync(self, summary: dict) -> None:
        s = self.sync
        s["cycles"] += 1
        s["uploaded"] += summary.get("sent", 0)
        s["photos_uploaded"] = s.get("photos_uploaded", 0) + summary.get("photos", 0)
        if summary.get("photos_dropped"):
            s["photos_dropped"] = s.get("photos_dropped", 0) + summary["photos_dropped"]
        for k in ("scenes", "scenes_dropped"):
            if summary.get(k):
                s[k] = s.get(k, 0) + summary[k]
        for k in ("training_photos", "training_photos_dropped"):
            if summary.get(k):
                s[k] = s.get(k, 0) + summary[k]
        if summary.get("training_photos_dropped_why"):
            s["training_photos_dropped_why"] = summary["training_photos_dropped_why"]
        for k, v in summary.get("results", {}).items():
            s["results"][k] = s["results"].get(k, 0) + v
        for k, v in summary.get("rejected_reasons", {}).items():
            s["rejected_reasons"][k] = s["rejected_reasons"].get(k, 0) + v
        if summary.get("error"):
            s["last_error"] = {"error": summary["error"], "at": _iso(self.clock())}
        elif summary.get("via"):
            s["last_ok"] = _iso(self.clock())

    # ---------------------------------------------------------------- output
    def snapshot(self, queue: dict | None = None) -> dict:
        c = self.counters
        skipped = dict(c.skipped)
        frame_skips = {k: v for k, v in skipped.items() if k.startswith("frames_")}
        drop_reasons = {k: v for k, v in skipped.items() if not k.startswith("frames_")}
        saved = c.queued + c.duplicate
        d = {"version": self.version, "started": _iso(self.started), "updated": _iso(self.clock()),
             "ended": self.ended, "frames_read": c.frames, "frames_not_read": frame_skips,
             "plates_confirmed": c.confirmed, "plates_saved": c.queued,
             "plates_saved_without_gps_lock": getattr(c, "queued_without_gps_lock", 0), "plates_repeat": c.duplicate,
             "plates_dropped": c.confirmed - saved, "drop_reasons": drop_reasons,
             "drop_examples": dict(getattr(c, "skip_examples", {})),
             "reads_cut_off": getattr(c, "cut_off", 0),
             "photos": {"faces_blurred": getattr(c, "faces_blurred", 0),
                        "not_kept_no_face_check": getattr(c, "photos_no_face_check", 0)},
             "scenes": asdict(self.scenes.counters) if self.scenes else None,
             "gps": self.gps, "frames_by_state": self.states, "upload": self.sync}
        if queue is not None:
            d["queue"] = queue
        d["verdict"] = verdict(d)
        return d

    def write(self, force: bool = False, queue: dict | None = None) -> None:
        now = self.clock()
        if not force and now - self._last_write < WRITE_EVERY_S:
            return
        self._last_write = now
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with self._lock:
                text = json.dumps(self.snapshot(queue), indent=1)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(text)
            os.replace(tmp, self.path)
        except OSError:
            pass  # never let bookkeeping stop plate reading

    def close(self, queue: dict | None = None) -> None:
        self.ended = _iso(self.clock())
        self.write(force=True, queue=queue)

    def _prune(self) -> None:
        try:
            files = sorted(self.dir.glob("*.json"))
        except OSError:
            return
        for f in files[:-self.keep] if len(files) > self.keep else []:
            try:
                f.unlink()
            except OSError:
                pass


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


def verdict(d: dict) -> str:
    """One plain sentence: did this drive save plates, and if not, why not."""
    g = d.get("gps", {})
    gps_frames = sum(g.get(k, 0) for k in ("frames_fresh_fix", "frames_no_fix", "frames_stale_fix", "frames_poor_hdop"))
    no_gps = d.get("frames_not_read", {})
    bad_gps = sum(v for k, v in no_gps.items() if "gps" in k)
    parts = [f"{d['plates_confirmed']} confirmed, {d['plates_saved']} saved"
             + (f" ({d['plates_saved_without_gps_lock']} without a GPS lock, at the last known spot)"
                if d.get("plates_saved_without_gps_lock") else "")
             + (f", {d['plates_repeat']} repeats" if d.get("plates_repeat") else "")
             + (f", {d['plates_dropped']} dropped ({_fmt(d['drop_reasons'])})" if d.get("plates_dropped") else "")]
    if gps_frames and g.get("frames_fresh_fix", 0) == 0:
        parts.append("GPS never had a usable fix: run `python -m device gps-check`")
    elif bad_gps:
        parts.append(f"{bad_gps} frames not read for lack of GPS")
    blocked = no_gps.get("frames_in_blocked_state", 0)
    if blocked:
        parts.append(f"{blocked} frames skipped in or near a blocked state")
    if d.get("reads_cut_off"):
        parts.append(f"{d['reads_cut_off']} reads ignored: plate at the top or bottom of the search area (many of these = check the camera aim)")
    ph = d.get("photos", {})
    if ph.get("not_kept_no_face_check"):
        parts.append(f"{ph['not_kept_no_face_check']} photos not kept: face blurring unavailable (check the install)")
    sc = d.get("scenes") or {}
    if sc.get("failed"):
        parts.append(f"{sc['failed']} full photos not kept: blurring unavailable (check the install)")
    if sc.get("dropped"):
        parts.append(f"{sc['dropped']} full photos skipped: the processor fell behind")
    up = d.get("upload", {})
    if up.get("results"):
        parts.append(f"server: {_fmt(up['results'])}")
    if up.get("rejected_reasons"):
        parts.append(f"rejected because: {_fmt(up['rejected_reasons'])}")
    if up.get("last_error"):
        parts.append(f"last upload error: {up['last_error']['error']}")
    return "; ".join(parts)


def _fmt(d: dict) -> str:
    return ", ".join(f"{k} {v}" for k, v in sorted(d.items(), key=lambda kv: -kv[1]))


def latest(directory: str | os.PathLike, n: int = 5) -> list[dict]:
    out = []
    for f in sorted(Path(directory).glob("*.json"))[-n:]:
        try:
            out.append(json.loads(f.read_text()))
        except (OSError, ValueError):
            continue
    return out
