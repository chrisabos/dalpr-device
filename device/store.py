"""Local SQLite queue of confirmed sightings.

* Sightings are text: plate, confidence, UTC time, lat/lon, state.
* Photos (one small picture of the vehicle per sighting, see ``photo.py``) sit in their own
  ``photos`` table until uploaded, then are deleted. Only the newest photo of a plate is kept:
  queuing a new one drops any older one of the same plate that hasn't been sent. A photo whose
  sighting the server didn't accept, or that couldn't be uploaded within ``server_max_age_days``,
  is deleted too. Full photos (``scene.py``) follow the same rules in their own ``scenes`` table.
  Video is never stored.
* Training photos (whole pictures, off by default, see ``training.py``) sit in ``training_photos``
  until uploaded, then are deleted. They hold no plate or position.
* Repeat reads (same plate within ``dedupe_window_s`` and ``dedupe_radius_m``) are dropped
  here, so the device doesn't upload what the backend would mark ``duplicate``.
* Each row's id is a UUID used as the backend's ``client_report_id``, so a retried upload
  is idempotent even if the first attempt's response was lost.
* ``purge`` deletes everything older than the retention window (21 days), sent or not,
  and deletes uploaded rows as soon as they're no longer needed for dedupe.
  ``secure_delete`` overwrites deleted rows on disk.
"""
from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .geo import haversine_m

# The backend's reason when it already has a sighting with this client_report_id (app/services.py there).
# Its other "duplicate" means a different sighting of the same plate nearby.
ALREADY_SUBMITTED = "client_report_id already submitted"

SCHEMA = """
CREATE TABLE IF NOT EXISTS sightings (
    id            TEXT PRIMARY KEY,          -- client_report_id
    plate         TEXT NOT NULL,
    confidence    REAL,
    observed_at   TEXT NOT NULL,             -- ISO-8601 UTC
    observed_ts   REAL NOT NULL,             -- unix seconds, for range queries
    lat           REAL NOT NULL,
    lon           REAL NOT NULL,
    jurisdiction  TEXT NOT NULL,
    gps_locked    INTEGER NOT NULL DEFAULT 1,  -- 0: no lock, lat/lon is the last known coordinate
    gps_fix_age_s REAL,                      -- age of that coordinate when the plate was seen
    bundle        TEXT,                      -- settings it was read with (device/tuning.py)
    look          TEXT,                      -- clear, small, dark, washed or blurred (device/looks.py)
    status        TEXT NOT NULL DEFAULT 'pending',  -- pending|sent|rejected|expired
    attempts      INTEGER NOT NULL DEFAULT 0,
    server_result TEXT,
    server_reason TEXT,
    sent_ts       REAL,
    server_id     TEXT                       -- backend sighting id, once accepted
);
CREATE INDEX IF NOT EXISTS ix_plate_ts ON sightings(plate, observed_ts);
CREATE INDEX IF NOT EXISTS ix_status_ts ON sightings(status, observed_ts);
CREATE TABLE IF NOT EXISTS photos (
    id          TEXT PRIMARY KEY,            -- = sightings.id (client_report_id)
    plate       TEXT NOT NULL,
    jpeg        BLOB NOT NULL,               -- a PNG since 0.22.0 (photo.py)
    created_ts  REAL NOT NULL,               -- = observed_ts of the sighting
    server_id   TEXT,                        -- backend sighting id, once the sighting was accepted
    plate_box   TEXT                         -- where the plate is in the photo (photo.plate_box_header)
);
CREATE INDEX IF NOT EXISTS ix_photos_ready ON photos(server_id);
CREATE TABLE IF NOT EXISTS scenes (          -- full photos (device/scene.py), kept by the same rules
    id          TEXT PRIMARY KEY,
    plate       TEXT NOT NULL,
    jpeg        BLOB NOT NULL,
    created_ts  REAL NOT NULL,
    server_id   TEXT,
    plate_box   TEXT
);
CREATE TABLE IF NOT EXISTS training_photos (
    id          TEXT PRIMARY KEY,            -- random upload key, so a retry isn't stored twice
    jpeg        BLOB NOT NULL,
    state       TEXT NOT NULL,               -- for that state's rules; the server doesn't keep it
    info        TEXT,                        -- JSON: light, picture settings, plates found (training.py)
    created_ts  REAL NOT NULL                -- for the retention purge; never sent
);
"""

MAX_SCENES = 2000  # waiting to be sent, about 400 MB; past this the oldest go

DAY = 86_400


class Store:
    def __init__(self, path: str | Path, *, retention_days: int = 21, server_max_age_days: int = 3,
                 dedupe_window_s: int = 600, dedupe_radius_m: float = 200.0):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.retention_s = retention_days * DAY
        self.server_max_age_s = server_max_age_days * DAY
        self.window_s, self.radius_m = dedupe_window_s, dedupe_radius_m
        self._lock = threading.Lock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")      # survives power cuts (ignition off)
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript(SCHEMA)
        # Queues made before 0.10.0 lack the GPS lock columns.
        have = {r[1] for r in self.db.execute("PRAGMA table_info(sightings)")}
        if "gps_locked" not in have:
            self.db.execute("ALTER TABLE sightings ADD COLUMN gps_locked INTEGER NOT NULL DEFAULT 1")
        if "gps_fix_age_s" not in have:
            self.db.execute("ALTER TABLE sightings ADD COLUMN gps_fix_age_s REAL")
        if "bundle" not in have:  # before 0.15.0
            self.db.execute("ALTER TABLE sightings ADD COLUMN bundle TEXT")
        if "look" not in have:  # before 0.21.0
            self.db.execute("ALTER TABLE sightings ADD COLUMN look TEXT")
        if "server_id" not in have:  # before full photos
            self.db.execute("ALTER TABLE sightings ADD COLUMN server_id TEXT")
        if "plate_box" not in {r[1] for r in self.db.execute("PRAGMA table_info(photos)")}:
            self.db.execute("ALTER TABLE photos ADD COLUMN plate_box TEXT")

    # ------------------------------------------------------------------ write
    def add(self, plate: str, confidence: float | None, observed_at: datetime, lat: float, lon: float,
            jurisdiction: str, photo: bytes | None = None, *, gps_locked: bool = True,
            gps_fix_age_s: float | None = None, plate_box: str | None = None,
            bundle: str | None = None, look: str | None = None) -> tuple[str, str | None]:
        """Returns (result, id). result is 'queued' or 'duplicate' (a duplicate's photo is dropped)."""
        if observed_at.tzinfo is None:
            raise ValueError("observed_at must be timezone-aware")
        ts = observed_at.timestamp()
        with self._lock:
            for row in self.db.execute(
                    "SELECT id, lat, lon FROM sightings WHERE plate=? AND observed_ts BETWEEN ? AND ?",
                    (plate, ts - self.window_s, ts + self.window_s)):
                if haversine_m(lat, lon, row["lat"], row["lon"]) <= self.radius_m:
                    return "duplicate", row["id"]
            sid = str(uuid.uuid4())
            self.db.execute(
                "INSERT INTO sightings(id, plate, confidence, observed_at, observed_ts, lat, lon, jurisdiction,"
                " gps_locked, gps_fix_age_s, bundle, look) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (sid, plate, confidence, observed_at.astimezone(timezone.utc).isoformat(), ts,
                 round(lat, 6), round(lon, 6), jurisdiction, 1 if gps_locked else 0, gps_fix_age_s, bundle, look))
            if photo:
                # Only the latest photo of a plate: older unsent ones of the same plate go.
                self.db.execute("DELETE FROM photos WHERE plate=? AND created_ts <= ?", (plate, ts))
                newer = self.db.execute("SELECT 1 FROM photos WHERE plate=? AND created_ts > ?",
                                        (plate, ts)).fetchone()
                if not newer:
                    self.db.execute("INSERT INTO photos(id, plate, jpeg, created_ts, plate_box) VALUES (?,?,?,?,?)",
                                    (sid, plate, sqlite3.Binary(photo), ts, plate_box))
            return "queued", sid

    # ------------------------------------------------------------------ sync
    def next_batch(self, limit: int, now: float | None = None) -> list[dict]:
        """Oldest pending sightings, in backend ``SightingIn`` shape (plus ``client_report_id``)."""
        now = time.time() if now is None else now
        with self._lock:
            # The backend refuses sightings older than its max age; stop trying to send them.
            self.db.execute("UPDATE sightings SET status='expired' WHERE status='pending' AND observed_ts < ?",
                            (now - self.server_max_age_s,))
            rows = self.db.execute(
                "SELECT * FROM sightings WHERE status='pending' ORDER BY observed_ts LIMIT ?", (limit,)).fetchall()
        return [{"client_report_id": r["id"], "plate": r["plate"], "confidence": r["confidence"],
                 "observed_at": r["observed_at"], "lat": r["lat"], "lon": r["lon"],
                 "jurisdiction": r["jurisdiction"], "gps_locked": bool(r["gps_locked"]),
                 "gps_fix_age_s": r["gps_fix_age_s"], "bundle": r["bundle"], "look": r["look"]} for r in rows]

    def apply_results(self, batch: list[dict], results: list[dict], now: float | None = None) -> dict:
        """Map the backend's per-item results back onto the queue."""
        now = time.time() if now is None else now
        counts: dict[str, int] = {}
        by_index = {r["index"]: r for r in results}
        with self._lock:
            self.db.execute("BEGIN")
            for i, item in enumerate(batch):
                r = by_index.get(i)
                if r is None:   # not answered: leave pending, count the attempt
                    self.db.execute("UPDATE sightings SET attempts=attempts+1 WHERE id=?", (item["client_report_id"],))
                    continue
                result = r["result"]
                counts[result] = counts.get(result, 0) + 1
                status = "rejected" if result == "rejected" else "sent"
                # A replay: the server saved this very sighting earlier but its reply never got here (timeout,
                # Wi-Fi dropped), so it was sent again. The server still has no photo for it.
                replay = result == "duplicate" and r.get("reason") == ALREADY_SUBMITTED
                if (result in ("accepted", "flagged") or replay) and r.get("sighting_id"):
                    for table in ("photos", "scenes", "sightings"):
                        self.db.execute(f"UPDATE {table} SET server_id=? WHERE id=?",
                                        (r["sighting_id"], item["client_report_id"]))
                else:  # rejected, or a duplicate of a different sighting of this plate: no photo needed
                    for table in ("photos", "scenes"):
                        self.db.execute(f"DELETE FROM {table} WHERE id=?", (item["client_report_id"],))
                self.db.execute(
                    "UPDATE sightings SET status=?, server_result=?, server_reason=?, sent_ts=?, attempts=attempts+1"
                    " WHERE id=?", (status, result, r.get("reason"), now, item["client_report_id"]))
            self.db.execute("COMMIT")
        return counts

    def mark_attempt_failed(self, batch: list[dict]) -> None:
        with self._lock:
            self.db.executemany("UPDATE sightings SET attempts=attempts+1 WHERE id=?",
                                [(b["client_report_id"],) for b in batch])

    # ------------------------------------------------------------------ photos
    def add_scene(self, sighting_id: str, jpeg: bytes, plate_box: str | None = None) -> bool:
        """Queue the full photo of a sighting added earlier. False if it isn't wanted any more: the
        sighting is gone or was refused, or a newer one of the plate has a full photo."""
        with self._lock:
            s = self.db.execute("SELECT plate, observed_ts, status, server_id FROM sightings WHERE id=?",
                                (sighting_id,)).fetchone()
            if s is None or (s["server_id"] is None and s["status"] != "pending"):
                return False
            if self.db.execute("SELECT 1 FROM scenes WHERE plate=? AND created_ts > ?",
                               (s["plate"], s["observed_ts"])).fetchone():
                return False
            self.db.execute("DELETE FROM scenes WHERE plate=?", (s["plate"],))
            self.db.execute("INSERT INTO scenes(id, plate, jpeg, created_ts, server_id, plate_box) VALUES (?,?,?,?,?,?)",
                            (sighting_id, s["plate"], sqlite3.Binary(jpeg), s["observed_ts"], s["server_id"], plate_box))
            self.db.execute("DELETE FROM scenes WHERE id NOT IN"
                            " (SELECT id FROM scenes ORDER BY created_ts DESC LIMIT ?)", (MAX_SCENES,))
            return True

    def next_scenes(self, limit: int) -> list[dict]:
        """Like ``next_photos``, for full photos."""
        return self._next("scenes", limit)

    def next_photos(self, limit: int) -> list[dict]:
        """Photos whose sighting the server accepted, oldest first: {id, server_id, jpeg, plate_box}."""
        return self._next("photos", limit)

    def _next(self, table: str, limit: int) -> list[dict]:
        with self._lock:
            rows = self.db.execute(f"SELECT id, server_id, jpeg, plate_box FROM {table} WHERE server_id IS NOT NULL"
                                   " ORDER BY created_ts LIMIT ?", (limit,)).fetchall()
        return [{"id": r["id"], "server_id": r["server_id"], "jpeg": bytes(r["jpeg"]),
                 "plate_box": r["plate_box"]} for r in rows]

    def photos_ready(self) -> int:
        """Photos of both kinds whose sighting the server accepted, still to upload."""
        with self._lock:
            return sum(self.db.execute(f"SELECT COUNT(*) FROM {t} WHERE server_id IS NOT NULL").fetchone()[0]
                       for t in ("photos", "scenes"))

    def photo_done(self, photo_id: str) -> None:
        """Uploaded, or refused for good: delete it either way."""
        with self._lock:
            self.db.execute("DELETE FROM photos WHERE id=?", (photo_id,))

    def scene_done(self, photo_id: str) -> None:
        with self._lock:
            self.db.execute("DELETE FROM scenes WHERE id=?", (photo_id,))

    def photo_ids(self) -> list[str]:
        with self._lock:
            return [r[0] for r in self.db.execute("SELECT id FROM photos ORDER BY created_ts")]

    # ------------------------------------------------------------------ training photos
    def add_training_photo(self, jpeg: bytes, state: str, now: float, max_queued: int, info: str | None = None) -> None:
        with self._lock:
            self.db.execute("INSERT INTO training_photos(id, jpeg, state, created_ts, info) VALUES (?,?,?,?,?)",
                            (str(uuid.uuid4()), sqlite3.Binary(jpeg), state, now, info))
            self.db.execute("DELETE FROM training_photos WHERE id NOT IN"
                            " (SELECT id FROM training_photos ORDER BY rowid DESC LIMIT ?)", (max_queued,))

    def next_training_photo(self) -> dict | None:
        """The oldest one waiting: {id, state, info, jpeg}. One at a time, as they are large."""
        with self._lock:
            r = self.db.execute("SELECT id, state, info, jpeg FROM training_photos ORDER BY rowid LIMIT 1").fetchone()
        return None if r is None else {"id": r["id"], "state": r["state"], "info": r["info"], "jpeg": bytes(r["jpeg"])}

    def training_photo_done(self, photo_id: str) -> None:
        """Uploaded, or refused for good: delete it either way."""
        with self._lock:
            self.db.execute("DELETE FROM training_photos WHERE id=?", (photo_id,))

    # ------------------------------------------------------------------ retention
    def purge(self, now: float | None = None) -> int:
        """Delete sightings past retention (any status) and finished ones no longer needed for dedupe."""
        now = time.time() if now is None else now
        with self._lock:
            cur = self.db.execute(
                "DELETE FROM sightings WHERE observed_ts < ?"
                " OR (status IN ('sent','rejected','expired') AND observed_ts < ?)",
                (now - self.retention_s, now - self.window_s))
            n = cur.rowcount
            # Photos: past the server's age limit (it would refuse them), or their sighting will never
            # be sent (expired / purged before upload).
            p = sum(self.db.execute(
                f"DELETE FROM {table} WHERE created_ts < ? OR (server_id IS NULL AND id NOT IN"
                " (SELECT id FROM sightings WHERE status='pending'))",
                (now - self.server_max_age_s,)).rowcount for table in ("photos", "scenes"))
            p += self.db.execute("DELETE FROM training_photos WHERE created_ts < ?", (now - self.retention_s,)).rowcount
        if n or p:
            self.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        return n

    # ------------------------------------------------------------------ info
    def stats(self) -> dict:
        with self._lock:
            rows = self.db.execute("SELECT status, COUNT(*) n FROM sightings GROUP BY status").fetchall()
            oldest = self.db.execute("SELECT MIN(observed_at) FROM sightings").fetchone()[0]
            photos, scenes, training = (self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                                        for t in ("photos", "scenes", "training_photos"))
        return {**{r["status"]: r["n"] for r in rows}, "oldest": oldest, "photos_waiting": photos,
                "scenes_waiting": scenes, "training_photos_waiting": training}

    def all(self) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM sightings ORDER BY observed_ts")]

    def close(self) -> None:
        self.db.close()
