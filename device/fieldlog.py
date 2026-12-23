"""Field-test logging: how well is the device reading plates on a real drive?

``python -m device run ... --field-log drive.csv`` writes one row per processed frame:
time, position, speed, inference time, how many plates were detected, how many gave a
valid read, how many were confirmed, plus camera gain and brightness. Plate text is never
written here: a confirmed read is logged as a short salted hash, so repeat reads of one car
can be matched without the log becoming a plate list. Delete the log after analysis.

``python -m device fieldreport drive.csv`` summarises it.
"""
from __future__ import annotations

import csv
import hashlib
import os
import statistics
from collections import defaultdict
from datetime import datetime, timezone

from .geo import haversine_m

FIELDS = ["utc", "lat", "lon", "speed_mps", "infer_ms", "detections", "reads", "confirmed",
          "confirmed_ids", "gain", "luma", "focus_m", "zoom", "view"]


class FieldLog:
    def __init__(self, path: str):
        self._salt = os.urandom(8)
        new = not os.path.exists(path)
        self._f = open(path, "a", newline="")
        self._w = csv.DictWriter(self._f, FIELDS)
        if new:
            self._w.writeheader()

    def plate_id(self, plate: str) -> str:
        return hashlib.sha256(self._salt + plate.encode()).hexdigest()[:8]

    def write(self, *, fix, infer_ms: float, detections: int, reads: int, confirmed: list[str],
              gain: float | None, luma: float | None, utc: datetime | None = None,
              focus_m: float | None = None, zoom: float | None = None, view: str = ""):
        self._w.writerow({
            "utc": (utc or datetime.now(timezone.utc)).isoformat(timespec="milliseconds"),
            "lat": f"{fix.lat:.6f}" if fix else "", "lon": f"{fix.lon:.6f}" if fix else "",
            "speed_mps": f"{fix.speed_mps:.1f}" if fix and fix.speed_mps is not None else "",
            "infer_ms": f"{infer_ms:.0f}", "detections": detections, "reads": reads,
            "confirmed": len(confirmed), "confirmed_ids": " ".join(self.plate_id(p) for p in confirmed),
            "gain": f"{gain:.2f}" if gain is not None else "", "luma": f"{luma:.0f}" if luma is not None else "",
            "focus_m": f"{focus_m:.1f}" if focus_m is not None else "", "zoom": f"{zoom:.2f}" if zoom is not None else "",
            "view": view})

    def close(self):
        self._f.close()


SPEED_BANDS = [("parked/crawl <5 mph", 0, 2.2), ("5-15 mph", 2.2, 6.7), ("15-30 mph", 6.7, 13.4),
               ("30-45 mph", 13.4, 20.1), ("45+ mph", 20.1, 1e9)]


def report(path: str) -> dict:
    rows = list(csv.DictReader(open(path)))
    if not rows:
        return {"frames": 0}
    t = [datetime.fromisoformat(r["utc"]) for r in rows]
    secs = max((t[-1] - t[0]).total_seconds(), 1e-9)
    infer = [float(r["infer_ms"]) for r in rows]
    dist = 0.0
    pts = [(float(r["lat"]), float(r["lon"])) for r in rows if r["lat"]]
    for a, b in zip(pts, pts[1:]):
        d = haversine_m(*a, *b)
        dist += d if d < 500 else 0  # ignore GPS jumps
    det_frames = sum(1 for r in rows if int(r["detections"]))
    dets = sum(int(r["detections"]) for r in rows)
    reads = sum(int(r["reads"]) for r in rows)
    confirmed = sum(int(r["confirmed"]) for r in rows)
    bands: dict = defaultdict(lambda: {"frames": 0, "detections": 0, "confirmed": 0, "metres": 0.0})
    prev = None
    for r in rows:
        sp = float(r["speed_mps"]) if r["speed_mps"] else None
        name = next((n for n, lo, hi in SPEED_BANDS if sp is not None and lo <= sp < hi), "unknown speed")
        b = bands[name]
        b["frames"] += 1
        b["detections"] += int(r["detections"])
        b["confirmed"] += int(r["confirmed"])
        if prev and r["lat"] and prev["lat"]:
            d = haversine_m(float(prev["lat"]), float(prev["lon"]), float(r["lat"]), float(r["lon"]))
            b["metres"] += d if d < 500 else 0
        prev = r
    # Which focus distances actually produced plates (logs from before 0.3.1 have no focus_m).
    focus: dict = defaultdict(lambda: {"frames": 0, "detections": 0, "confirmed": 0})
    for r in rows:
        if r.get("focus_m"):
            f = focus[f"{float(r['focus_m']):.0f} m"]
            f["frames"] += 1
            f["detections"] += int(r["detections"])
            f["confirmed"] += int(r["confirmed"])
    gains = [float(r["gain"]) for r in rows if r["gain"]]
    return {
        "frames": len(rows),
        "minutes": round(secs / 60, 1),
        "km": round(dist / 1000, 2),
        "fps": round(len(rows) / secs, 1),
        "infer_ms_p50": round(statistics.median(infer)),
        "infer_ms_p95": round(sorted(infer)[int(0.95 * (len(infer) - 1))]),
        "frames_with_plate_pct": round(100 * det_frames / len(rows), 1),
        "detections": dets,
        "valid_reads_pct_of_detections": round(100 * reads / dets, 1) if dets else None,
        "confirmed_plates": confirmed,
        "confirmed_per_km": round(confirmed / (dist / 1000), 1) if dist > 50 else None,
        "by_speed": {k: {**v, "metres": round(v["metres"])} for k, v in bands.items()},
        "by_focus": dict(sorted(focus.items(), key=lambda kv: float(kv[0].split()[0]))),
        # If gain sat at max_gain for long stretches, it was too dark for the shutter (dusk/night).
        "gain_p50": statistics.median(gains) if gains else None,
        "gain_max": max(gains) if gains else None,
    }
