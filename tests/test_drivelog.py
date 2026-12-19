"""The per-drive summary: confirmed-but-dropped plates and their reasons survive the run."""
import json
import time
from datetime import datetime, timezone

from device.agent import Agent, Counters
from device.config import Config
from device.drivelog import DriveLog, latest
from device.gps import Fix, GpsSource, StaticGps
from device.recognizer import PlateRead, ScriptedRecognizer
from device.store import Store
from device.sync import Syncer, Transport

AUSTIN, LITTLE_ROCK = (30.2672, -97.7431), (34.7465, -92.2896)


class NoFix(GpsSource):
    def latest(self):
        return None


def test_gate_refuses_frames_without_a_usable_fix_or_in_a_blocked_state():
    cfg = Config(upload_without_gps_lock=False)
    store = Store(":memory:")
    rec = ScriptedRecognizer({})
    assert Agent(cfg, rec, NoFix(), store).gate() == "frames_no_gps_fix"
    stale = type("S", (GpsSource,), {"latest": lambda self: Fix(*AUSTIN, at=time.monotonic() - 10, hdop=1)})()
    assert Agent(cfg, rec, stale, store).gate() == "frames_stale_gps_fix"
    assert Agent(cfg, rec, StaticGps(*AUSTIN, hdop=20), store).gate() == "frames_poor_gps_precision"
    assert Agent(cfg, rec, StaticGps(*LITTLE_ROCK), store).gate() == "frames_in_blocked_state"
    a = Agent(cfg, rec, StaticGps(*AUSTIN), store)
    assert a.gate() is None and a.state_now() == "TX"


def test_gate_without_lock_reads_at_last_known_spot_but_not_with_no_spot_at_all():
    cfg = Config()
    store = Store(":memory:")
    rec = ScriptedRecognizer({})
    assert Agent(cfg, rec, NoFix(), store).gate() == "frames_no_gps_fix"
    stale = type("S", (GpsSource,), {"latest": lambda self: Fix(*AUSTIN, at=time.monotonic() - 10, hdop=1)})()
    a = Agent(cfg, rec, stale, store)
    assert a.gate() is None and not a.gps_locked()
    assert Agent(cfg, rec, StaticGps(*AUSTIN, hdop=20), store).gate() is None
    # Last known spot in a blocked state: still blocked.
    old_lr = type("S", (GpsSource,), {"latest": lambda self: Fix(*LITTLE_ROCK, at=time.monotonic() - 10, hdop=1)})()
    assert Agent(cfg, rec, old_lr, store).gate() == "frames_in_blocked_state"


def test_summary_records_drops_and_survives_on_disk(tmp_path):
    rec = ScriptedRecognizer({i: [PlateRead("ABC123", 0.95)] for i in range(3)})
    agent = Agent(Config(), rec, NoFix(), Store(":memory:"))
    d = DriveLog(tmp_path, "test", agent.counters)
    for i in range(3):
        d.gps_tick(None, 3, 5)
        agent.process(None, i * 0.2)
    d.write(force=True)
    [s] = latest(tmp_path)
    assert s["plates_confirmed"] == 1 and s["plates_saved"] == 0 and s["plates_dropped"] == 1
    assert s["drop_reasons"] == {"no_gps_fix": 1}
    assert "GPS never had a usable fix" in s["verdict"] and "no_gps_fix 1" in s["verdict"]
    assert "ABC123" not in json.dumps(s)  # counts only, never plate text


def test_summary_keeps_server_rejection_reasons(tmp_path):
    store = Store(":memory:")
    store.add("ABC123", 0.9, datetime.now(timezone.utc), *AUSTIN, "TX")

    class Rejects(Transport):
        name = "http"

        def available(self):
            return True

        def submit(self, batch):
            return [{"index": i, "result": "rejected", "reason": "collection not permitted in TX"}
                    for i in range(len(batch))]

    s = Syncer(store, [Rejects()]).sync_once()
    assert s["rejected_reasons"] == {"collection not permitted in TX": 1}
    d = DriveLog(tmp_path, "test", Counters())
    d.add_sync(s)
    d.close()
    [snap] = latest(tmp_path)
    assert snap["upload"]["results"] == {"rejected": 1} and snap["ended"]
    assert "collection not permitted in TX 1" in snap["verdict"]


def test_old_summaries_are_pruned(tmp_path):
    for i in range(5):
        (tmp_path / f"2026010{i}T000000Z-1.json").write_text("{}")
    DriveLog(tmp_path, "test", Counters(), keep=3)
    assert len(list(tmp_path.glob("*.json"))) == 3
