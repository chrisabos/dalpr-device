"""Miles driven, online/moving/reading hours and plate counts, per day, sent to the server."""
from datetime import datetime, timezone

from device.gps import Fix
from device.metrics import MIN_STEP_M, Metrics, haversine_m
from device.store import Store
from device.sync import Syncer, Transport, Unavailable

DAY = datetime(2026, 12, 19, 15, tzinfo=timezone.utc).timestamp()


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make(tmp_path, mono):
    return Metrics(tmp_path / "metrics.json", clock=lambda: DAY + mono.t, mono=mono)


def fix_at(mono, lat, lon, speed=None, hdop=1.0):
    return Fix(lat, lon, at=mono.t, hdop=hdop, speed_mps=speed)


def drive(m, mono, points, step_s=1.0, speed=None):
    for lat, lon in points:
        mono.t += step_s
        m.tick(fix_at(mono, lat, lon, speed), reading=True)


def test_counts_distance_and_moving_time_while_driving(tmp_path):
    mono = Clock()
    m = make(tmp_path, mono)
    # ~11 m per 0.0001 deg of latitude: 100 steps of 0.0002 deg = ~2.2 km at ~22 m/s
    drive(m, mono, [(33.0 + i * 0.0002, -81.0) for i in range(101)], speed=22.0)
    d = next(iter(m.days.values()))
    assert 2150 < d["meters"] < 2250
    assert d["online_s"] == 100 and d["moving_s"] == 100 and d["reading_s"] == 100


def test_parked_gps_wander_adds_no_miles_or_moving_time(tmp_path):
    mono = Clock()
    m = make(tmp_path, mono)
    wander = [(33.0 + ((i * 7) % 5) * 0.00003, -81.0 + ((i * 3) % 4) * 0.00003) for i in range(600)]
    drive(m, mono, wander, speed=0.3)
    d = next(iter(m.days.values()))
    assert d["meters"] == 0 and d["moving_s"] == 0 and d["online_s"] == 599


def test_moving_without_receiver_speed_follows_counted_steps(tmp_path):
    mono = Clock()
    m = make(tmp_path, mono)
    drive(m, mono, [(33.0 + i * 0.0003, -81.0) for i in range(11)])  # no speed field
    drive(m, mono, [(33.003, -81.0)] * 60)                            # then parked a minute
    d = next(iter(m.days.values()))
    assert 300 < d["meters"] < 360
    assert 35 <= d["moving_s"] <= 45  # 10 s driving + up to 30 s grace


def test_bad_fixes_and_long_gaps_are_not_counted(tmp_path):
    mono = Clock()
    m = make(tmp_path, mono)
    drive(m, mono, [(33.0, -81.0)])
    drive(m, mono, [(33.1, -81.0)])                    # 11 km in 1 s: a bad fix
    mono.t += 1
    m.tick(fix_at(mono, 33.2, -81.0, hdop=20), reading=False)  # imprecise: ignored
    mono.t += 700
    m.tick(fix_at(mono, 33.3, -81.0))                  # back after 11+ minutes: start again
    assert next(iter(m.days.values()))["meters"] == 0


def test_plate_counts_are_per_day_deltas_of_run_counters(tmp_path):
    mono = Clock()
    m = make(tmp_path, mono)
    m.tick(None, confirmed=0, saved=0)
    m.tick(None, confirmed=3, saved=2)
    m.tick(None, confirmed=5, saved=4)
    d = next(iter(m.days.values()))
    assert d["plates_confirmed"] == 5 and d["plates_saved"] == 4


def test_survives_restart_and_only_resends_changed_days(tmp_path):
    mono = Clock()
    m = make(tmp_path, mono)
    drive(m, mono, [(33.0 + i * 0.0003, -81.0) for i in range(5)], speed=30)
    m.write(force=True)
    days = m.unsent()
    assert len(days) == 1 and days[0]["day"] == "2026-12-19" and days[0]["online_s"] == 4
    m.mark_sent(days)
    assert m.unsent() == []
    m2 = make(tmp_path, mono)  # service restarted
    assert m2.totals()["miles"] == m.totals()["miles"] > 0
    assert m2.unsent() == []
    m2.tick(None)
    mono.t += 5
    m2.tick(None)
    assert m2.unsent()[0]["online_s"] == 9


class MetricsTransport(Transport):
    name = "http"

    def __init__(self, fail=None):
        self.sent, self.fail = [], fail

    def available(self):
        return True

    def submit(self, sightings):
        return [{"index": i, "result": "accepted"} for i in range(len(sightings))]

    def send_metrics(self, days):
        if self.fail:
            raise self.fail
        self.sent.append(days)
        return {"ok": True}


def test_syncer_sends_metrics_after_sightings_and_keeps_them_on_failure(tmp_path):
    mono = Clock()
    m = make(tmp_path, mono)
    m.tick(None)
    mono.t += 60
    m.tick(None)
    down = MetricsTransport(fail=Unavailable("no network"))
    Syncer(Store(":memory:"), [down], metrics=m).sync_once()
    assert len(m.unsent()) == 1
    up = MetricsTransport()
    out = Syncer(Store(":memory:"), [up], metrics=m).sync_once()
    assert out["metrics_days"] == 1 and up.sent[0][0]["online_s"] == 60 and m.unsent() == []


def test_old_server_refusal_pauses_metrics_without_an_error(tmp_path):
    mono = Clock()
    m = make(tmp_path, mono)
    m.tick(None)
    mono.t += 10
    m.tick(None)
    t = MetricsTransport(fail=RuntimeError("backend 404"))
    sy = Syncer(Store(":memory:"), [t], metrics=m)
    assert "error" not in sy.sync_once()
    t.fail = None
    sy.sync_once()
    assert t.sent == []  # paused for an hour


def test_haversine():
    assert abs(haversine_m(0, 0, 0, 1) - 111195) < 10
    assert MIN_STEP_M > 0
