from datetime import datetime, timedelta, timezone

import pytest

from device.store import Store

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "q.sqlite3")


def add(store, plate="ABC123", minutes=0, lat=30.2672, lon=-97.7431, photo=None):
    return store.add(plate, 0.9, NOW + timedelta(minutes=minutes), lat, lon, "TX", photo=photo)


def test_dedupe_same_plate_nearby_within_window(store):
    assert add(store)[0] == "queued"
    assert add(store, minutes=5, lat=30.2675)[0] == "duplicate"
    assert add(store, minutes=11)[0] == "queued"                  # outside 10 min
    assert add(store, minutes=1, lat=30.30)[0] == "queued"        # > 200 m away
    assert add(store, plate="XYZ789")[0] == "queued"              # different plate


def test_requires_timezone(store):
    with pytest.raises(ValueError):
        store.add("ABC123", 0.9, datetime(2026, 1, 1), 30, -97, "TX")


def test_batch_shape_is_text_only(store):
    """Photos travel separately (PUT .../photo), never inside the sighting batch or the phone relay."""
    add(store, photo=b"jpeg")
    batch = store.next_batch(10, now=NOW.timestamp())
    assert set(batch[0]) == {"client_report_id", "plate", "confidence", "observed_at", "lat", "lon", "jurisdiction",
                             "gps_locked", "gps_fix_age_s", "bundle", "look"}
    assert batch[0]["gps_locked"] is True
    cols = {r[1]: r[2] for r in store.db.execute("PRAGMA table_info(sightings)")}
    assert "BLOB" not in cols.values() and not any("image" in c or "photo" in c for c in cols)


def test_photo_waits_for_acceptance_then_is_deleted_after_upload(store):
    _, sid = add(store, photo=b"jpeg")
    assert store.next_photos(10) == []                      # sighting not accepted yet
    batch = store.next_batch(10, now=NOW.timestamp())
    store.apply_results(batch, [{"index": 0, "result": "accepted", "sighting_id": "srv1"}], now=NOW.timestamp())
    [p] = store.next_photos(10)
    assert p == {"id": sid, "server_id": "srv1", "jpeg": b"jpeg", "plate_box": None}
    # The sent sighting row is purged after the dedupe window; the photo waits for upload.
    store.purge(now=(NOW + timedelta(minutes=11)).timestamp())
    assert store.next_photos(10)
    store.photo_done(sid)
    assert store.photo_ids() == []


def test_photo_dropped_when_server_refuses_or_has_it(store):
    add(store, photo=b"a"); add(store, plate="DUP1", photo=b"b")
    batch = store.next_batch(10, now=NOW.timestamp())
    store.apply_results(batch, [{"index": 0, "result": "rejected", "reason": "GA"},
                                {"index": 1, "result": "duplicate", "sighting_id": "x"}], now=NOW.timestamp())
    assert store.photo_ids() == []


def test_photo_kept_when_the_server_already_had_this_very_sighting(store):
    """The reply to the first upload was lost, so the retry is answered "duplicate": still send the photo."""
    _, sid = add(store, photo=b"jpeg")
    batch = store.next_batch(10, now=NOW.timestamp())
    store.mark_attempt_failed(batch)
    store.apply_results(batch, [{"index": 0, "result": "duplicate", "sighting_id": "srv1",
                                 "reason": "client_report_id already submitted"}], now=NOW.timestamp())
    assert store.next_photos(10) == [{"id": sid, "server_id": "srv1", "jpeg": b"jpeg", "plate_box": None}]
    assert store.next_batch(10, now=NOW.timestamp()) == []


def test_only_latest_photo_per_plate(store):
    _, first = add(store, photo=b"old")
    _, second = add(store, minutes=15, photo=b"new")          # outside dedupe window: a new sighting
    assert store.photo_ids() == [second]
    _, third = add(store, plate="XYZ789", photo=b"other")
    assert set(store.photo_ids()) == {second, third}


def test_duplicate_sighting_keeps_no_photo(store):
    _, sid = add(store, photo=b"a")
    assert add(store, minutes=2, photo=b"b") == ("duplicate", sid)
    assert store.photo_ids() == [sid]


def test_unsent_photo_purged_with_expired_sighting(store):
    add(store, photo=b"a")
    store.next_batch(10, now=(NOW + timedelta(days=4)).timestamp())   # sighting expires
    store.purge(now=(NOW + timedelta(days=4)).timestamp())
    assert store.photo_ids() == []


def test_apply_results_and_purge_sent(store):
    add(store); add(store, plate="BAD1")
    batch = store.next_batch(10, now=NOW.timestamp())
    store.apply_results(batch, [{"index": 0, "result": "accepted"},
                                {"index": 1, "result": "rejected", "reason": "x"}], now=NOW.timestamp())
    st = store.stats()
    assert st["sent"] == 1 and st["rejected"] == 1
    assert store.next_batch(10, now=NOW.timestamp()) == []
    # finished rows are kept only as long as dedupe needs them
    assert store.purge(now=(NOW + timedelta(minutes=5)).timestamp()) == 0
    assert store.purge(now=(NOW + timedelta(minutes=11)).timestamp()) == 2


def test_unanswered_items_stay_pending(store):
    add(store); add(store, plate="DEF456")
    batch = store.next_batch(10, now=NOW.timestamp())
    store.apply_results(batch, [{"index": 0, "result": "accepted"}], now=NOW.timestamp())
    assert [b["plate"] for b in store.next_batch(10, now=NOW.timestamp())] == ["DEF456"]


def test_old_pending_expire_then_retention_purges_everything(store):
    add(store)
    assert store.next_batch(10, now=(NOW + timedelta(days=4)).timestamp()) == []
    assert store.stats()["expired"] == 1
    s2 = Store(":memory:", retention_days=21, server_max_age_days=30)
    s2.add("ABC123", 0.9, NOW, 30, -97, "TX")
    assert s2.purge(now=(NOW + timedelta(days=20)).timestamp()) == 0
    assert s2.purge(now=(NOW + timedelta(days=21, seconds=1)).timestamp()) == 1  # even though never sent
    assert s2.all() == []


def test_survives_reopen(tmp_path):
    p = tmp_path / "q.sqlite3"
    s = Store(p); s.add("ABC123", 0.9, NOW, 30, -97, "TX"); s.close()
    assert len(Store(p).all()) == 1


def test_no_gps_lock_flag_travels_with_the_sighting(store):
    store.add("XYZ789", 0.9, NOW, 30.2672, -97.7431, "TX", gps_locked=False, gps_fix_age_s=42.5)
    [b] = store.next_batch(10, now=NOW.timestamp())
    assert b["gps_locked"] is False and b["gps_fix_age_s"] == 42.5


def test_old_queue_gets_the_gps_lock_columns(tmp_path):
    import sqlite3
    path = tmp_path / "q.sqlite3"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE sightings (id TEXT PRIMARY KEY, plate TEXT NOT NULL, confidence REAL,"
               " observed_at TEXT NOT NULL, observed_ts REAL NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL,"
               " jurisdiction TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL"
               " DEFAULT 0, server_result TEXT, server_reason TEXT, sent_ts REAL)")
    db.execute("INSERT INTO sightings(id, plate, confidence, observed_at, observed_ts, lat, lon, jurisdiction)"
               " VALUES ('a', 'OLD1', 0.9, ?, ?, 30.2, -97.7, 'TX')", (NOW.isoformat(), NOW.timestamp()))
    db.commit(); db.close()
    s = Store(path)
    [b] = s.next_batch(10, now=NOW.timestamp())
    assert b["gps_locked"] is True and b["gps_fix_age_s"] is None


def test_queue_from_before_plate_boxes_still_works(tmp_path):
    path = tmp_path / "q.db"
    s = Store(path)
    add(s, photo=b"old")
    [(photo_id, plate, jpeg, ts)] = [tuple(r) for r in s.db.execute("SELECT id, plate, jpeg, created_ts FROM photos")]
    s.db.executescript("""DROP TABLE photos;
CREATE TABLE photos (
    id          TEXT PRIMARY KEY,            -- = sightings.id (client_report_id)
    plate       TEXT NOT NULL,
    jpeg        BLOB NOT NULL,
    created_ts  REAL NOT NULL,               -- = observed_ts of the sighting
    server_id   TEXT                         -- backend sighting id, once the sighting was accepted
);""")
    s.db.execute("INSERT INTO photos(id, plate, jpeg, created_ts) VALUES (?,?,?,?)", (photo_id, plate, jpeg, ts))
    s.db.close()
    s = Store(path)
    add(s, plate="NEW1", photo=b"new")
    batch = s.next_batch(10, now=NOW.timestamp())
    s.apply_results(batch, [{"index": i, "result": "accepted", "sighting_id": f"s{i}"} for i in range(2)],
                    now=NOW.timestamp())
    assert [(p["jpeg"], p["plate_box"]) for p in s.next_photos(10)] == [(b"old", None), (b"new", None)]
