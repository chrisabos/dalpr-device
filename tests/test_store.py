from datetime import datetime, timedelta, timezone

import pytest

from device.store import Store

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "q.sqlite3")


def add(store, plate="ABC123", minutes=0, lat=30.2672, lon=-97.7431):
    return store.add(plate, 0.9, NOW + timedelta(minutes=minutes), lat, lon, "TX")


def test_dedupe_same_plate_nearby_within_window(store):
    assert add(store)[0] == "queued"
    assert add(store, minutes=5, lat=30.2675)[0] == "duplicate"
    assert add(store, minutes=11)[0] == "queued"                  # outside 10 min
    assert add(store, minutes=1, lat=30.30)[0] == "queued"        # > 200 m away
    assert add(store, plate="XYZ789")[0] == "queued"              # different plate


def test_requires_timezone(store):
    with pytest.raises(ValueError):
        store.add("ABC123", 0.9, datetime(2026, 1, 1), 30, -97, "TX")


def test_batch_shape_has_no_image_fields(store):
    add(store)
    batch = store.next_batch(10, now=NOW.timestamp())
    assert set(batch[0]) == {"client_report_id", "plate", "confidence", "observed_at", "lat", "lon", "jurisdiction"}
    cols = {r[1]: r[2] for r in store.db.execute("PRAGMA table_info(sightings)")}
    assert "BLOB" not in cols.values() and not any("image" in c for c in cols)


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
