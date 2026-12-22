from datetime import datetime, timedelta, timezone

import pytest

from device.agent import Agent
from device.config import Config
from device.gps import Fix, GpsSource, StaticGps
from device.recognizer import PlateRead, ScriptedRecognizer
from device.store import Store

AUSTIN, LITTLE_ROCK = (30.2672, -97.7431), (34.7465, -92.2896)


def make(gps, frames=3, plate="ABC123", conf=0.95, clock=None, **cfg_kw):
    cfg_kw.setdefault("upload_without_gps_lock", False)
    last_fix_path = cfg_kw.pop("last_fix_path", None)
    cfg = Config(min_frames=3, min_confidence=0.8, **cfg_kw)
    rec = ScriptedRecognizer({i: [PlateRead(plate, conf)] for i in range(frames)})
    store = Store(":memory:")
    kw = {"wall_clock": clock} if clock else {}
    if last_fix_path:
        kw["last_fix_path"] = last_fix_path
    return Agent(cfg, rec, gps, store, **kw), store


def run(agent, n=3):
    out = []
    for i in range(n):
        out += agent.process(None, i * 0.2)
    return out


def test_confirmed_read_is_queued_with_state():
    agent, store = make(StaticGps(*AUSTIN))
    assert run(agent) == [("ABC123", "queued")]
    [row] = store.all()
    assert row["jurisdiction"] == "TX" and row["status"] == "pending" and row["confidence"] == 0.95


def test_not_recorded_in_blocked_state():
    agent, store = make(StaticGps(*LITTLE_ROCK))
    assert run(agent) == [] and store.all() == []
    assert agent.counters.skipped == {"geofenced": 1}
    assert not agent.fence_ok()


class NoFix(GpsSource):
    def latest(self):
        return None


class Stale(GpsSource):
    def latest(self):
        return Fix(*AUSTIN, at=0.0, hdop=1.0)


@pytest.mark.parametrize("gps,why", [(NoFix(), "no_gps_fix"), (Stale(), "stale_gps_fix"),
                                     (StaticGps(*AUSTIN, hdop=20), "poor_gps_precision")])
def test_not_recorded_without_good_fix(gps, why):
    agent, store = make(gps)
    run(agent)
    assert store.all() == [] and agent.counters.skipped == {why: 1}


def test_not_recorded_without_gps_time_even_if_system_clock_is_fine():
    class NoTime(GpsSource):
        def latest(self):
            import time
            return Fix(*AUSTIN, at=time.monotonic(), utc=None, hdop=1)
    agent, store = make(NoTime())
    run(agent)
    assert store.all() == [] and agent.counters.skipped == {"no_gps_time": 1}


def test_sighting_time_comes_from_gps_not_system_clock():
    import time
    gps_utc = datetime(2026, 12, 1, 15, 30, 0, 250000, tzinfo=timezone.utc)

    class Sat(GpsSource):
        def latest(self):
            return Fix(*AUSTIN, at=time.monotonic(), utc=gps_utc, hdop=1)
    # System clock is years off (no RTC battery, no network): GPS time still wins.
    agent, store = make(Sat(), clock=lambda: datetime(2020, 1, 1, tzinfo=timezone.utc))
    run(agent)
    [row] = store.all()
    got = datetime.fromisoformat(row["observed_at"])
    assert gps_utc <= got < gps_utc + timedelta(seconds=1)


def test_low_confidence_not_recorded():
    agent, store = make(StaticGps(*AUSTIN), conf=0.5)
    run(agent)
    assert store.all() == []


# --- no GPS lock: still saved, at the last known coordinate, flagged ---

class Moving(GpsSource):
    """A fix whose age and precision the test controls."""
    def __init__(self, lat, lon, age=0.0, hdop=1.0, utc=None):
        import time
        self.f = Fix(lat, lon, at=time.monotonic() - age, utc=utc, hdop=hdop)

    def latest(self):
        return self.f


def test_stale_fix_saves_last_coordinate_flagged():
    gps_utc = datetime(2026, 12, 1, 15, 30, tzinfo=timezone.utc)
    agent, store = make(Moving(*AUSTIN, age=40, utc=gps_utc), upload_without_gps_lock=True)
    assert run(agent) == [("ABC123", "queued")]
    [row] = store.all()
    assert row["gps_locked"] == 0 and 39 <= row["gps_fix_age_s"] <= 42
    assert (row["lat"], row["lon"]) == AUSTIN and row["jurisdiction"] == "TX"
    # Time still from the satellites: the old fix's UTC plus time since it arrived.
    got = datetime.fromisoformat(row["observed_at"])
    assert gps_utc + timedelta(seconds=39) <= got <= gps_utc + timedelta(seconds=42)
    assert agent.counters.queued_without_gps_lock == 1 and agent.counters.skipped == {}


def test_poor_precision_saves_flagged():
    agent, store = make(StaticGps(*AUSTIN, hdop=20), upload_without_gps_lock=True)
    assert run(agent) == [("ABC123", "queued")]
    assert store.all()[0]["gps_locked"] == 0


def test_good_fix_is_flagged_locked():
    agent, store = make(StaticGps(*AUSTIN), upload_without_gps_lock=True)
    run(agent)
    assert store.all()[0]["gps_locked"] == 1 and agent.counters.queued_without_gps_lock == 0


def test_no_fix_ever_still_drops():
    agent, store = make(NoFix(), upload_without_gps_lock=True)
    run(agent)
    assert store.all() == [] and agent.counters.skipped == {"no_gps_fix": 1}


def test_stale_fix_in_blocked_state_is_not_saved():
    agent, store = make(Moving(*LITTLE_ROCK, age=60), upload_without_gps_lock=True)
    run(agent)
    assert store.all() == [] and agent.counters.skipped == {"geofenced": 1}


def test_last_fix_survives_restart(tmp_path):
    path = tmp_path / "last_fix.json"
    gps_utc = datetime.now(timezone.utc) - timedelta(minutes=5)
    a, _ = make(Moving(*AUSTIN, utc=gps_utc), upload_without_gps_lock=True, last_fix_path=path)
    assert a.gate() is None and a.gps_locked() and path.exists()
    # Restarted with no fix at all yet: uses the saved spot, flagged, with its age.
    agent, store = make(NoFix(), upload_without_gps_lock=True, last_fix_path=path)
    assert agent.gate() is None
    assert run(agent) == [("ABC123", "queued")]
    [row] = store.all()
    assert row["gps_locked"] == 0 and (row["lat"], row["lon"]) == AUSTIN
    assert 290 <= row["gps_fix_age_s"] <= 320


# --- voting delays the save by a moment; time and place stay those of the frame ---

def test_plate_is_saved_where_it_was_read_not_where_the_vote_ended():
    class Drive(GpsSource):
        at = AUSTIN

        def latest(self):
            import time
            return Fix(*self.at, at=time.monotonic(), utc=datetime.now(timezone.utc), hdop=1)
    for first, then, expected in ((AUSTIN, LITTLE_ROCK, ["TX"]), (LITTLE_ROCK, AUSTIN, [])):
        gps, store = Drive(), Store(":memory:")
        agent = Agent(Config(), ScriptedRecognizer({0: [PlateRead("ABC123", 0.95)]}), gps, store)
        gps.at = first
        assert agent.process(None, 0.0) == []
        gps.at = then
        agent.flush()
        assert [r["jurisdiction"] for r in store.all()] == expected
        assert agent.flush() == []
