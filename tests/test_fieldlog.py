import csv
import time
from datetime import datetime, timedelta, timezone

from device.fieldlog import FieldLog, report
from device.gps import Fix


def test_log_has_no_plate_text_and_report_summarises(tmp_path):
    p = tmp_path / "drive.csv"
    log = FieldLog(str(p))
    t0 = datetime(2026, 12, 2, 15, 0, tzinfo=timezone.utc)
    for i in range(50):
        fix = Fix(30.2672 + i * 0.0001, -97.7431, time.monotonic(), None, 1.0, 8.0)  # ~18 mph
        conf = ["7ABC123"] if i == 10 else (["7ABC123"] if i == 40 else [])
        log.write(fix=fix, infer_ms=120, detections=1 if i % 2 else 0, reads=1 if i % 4 == 1 else 0,
                  confirmed=conf, gain=4.0, luma=100, utc=t0 + timedelta(seconds=i * 0.2))
    log.close()
    text = p.read_text()
    assert "7ABC123" not in text
    rows = list(csv.DictReader(open(p)))
    assert rows[10]["confirmed_ids"] == rows[40]["confirmed_ids"] != ""  # same car matchable
    r = report(str(p))
    assert r["frames"] == 50 and r["confirmed_plates"] == 2 and r["detections"] == 25
    assert r["valid_reads_pct_of_detections"] == 52.0
    assert r["infer_ms_p50"] == 120 and 0.5 < r["km"] < 0.6
    assert r["by_speed"]["15-30 mph"]["confirmed"] == 2


def test_agent_reports_frame_stats():
    from device.agent import Agent
    from device.config import Config
    from device.gps import StaticGps
    from device.recognizer import PlateRead, ScriptedRecognizer
    from device.store import Store
    rec = ScriptedRecognizer({0: [PlateRead("ABC123", 0.9)], 1: [PlateRead("ABC123", 0.9)],
                              2: [PlateRead("ABC123", 0.9)]})
    a = Agent(Config(min_frames=3), rec, StaticGps(30.2672, -97.7431), Store(":memory:"))
    a.process(None, 0.0)
    assert a.last_frame["detections"] == 1 and a.last_frame["confirmed"] == []
    a.process(None, 0.2); a.process(None, 0.4)
    assert a.last_frame["confirmed"] == ["ABC123"] and a.last_frame["infer_ms"] >= 0


def test_agent_confirms_a_one_frame_plate_after_the_vote_wait():
    from device.agent import Agent
    from device.config import Config
    from device.gps import StaticGps
    from device.recognizer import PlateRead, ScriptedRecognizer
    from device.store import Store
    rec = ScriptedRecognizer({0: [PlateRead("ABC123", 0.9)], 6: [PlateRead("ABC123", 0.9)]})
    a = Agent(Config(), rec, StaticGps(30.2672, -97.7431), Store(":memory:"))
    for i in range(5):
        a.process(None, i * 0.2)
        assert a.last_frame["confirmed"] == []  # still waiting for more reads to vote
    a.process(None, 1.0)
    assert a.last_frame["confirmed"] == ["ABC123"]
    a.process(None, 1.2)
    assert a.last_frame["confirmed"] == []  # one read per pass
