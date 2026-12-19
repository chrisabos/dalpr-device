from datetime import datetime, timedelta, timezone

import pytest

from device.agent import Agent
from device.config import Config
from device.gps import Fix, GpsSource, StaticGps
from device.recognizer import PlateRead, ScriptedRecognizer
from device.store import Store

AUSTIN, LITTLE_ROCK = (30.2672, -97.7431), (34.7465, -92.2896)


def make(gps, frames=3, plate="ABC123", conf=0.95, clock=None):
    cfg = Config(min_frames=3, min_confidence=0.8)
    rec = ScriptedRecognizer({i: [PlateRead(plate, conf)] for i in range(frames)})
    store = Store(":memory:")
    kw = {"wall_clock": clock} if clock else {}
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
