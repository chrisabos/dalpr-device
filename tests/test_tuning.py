import json
import random
import re
from datetime import datetime

import numpy as np
import pytest

from device import sun
from device.config import Config
from device.sync import Syncer, Unavailable
from device.tuning import SETTLE_S, Tuner, allowed

PLAN = {"rotate_s": 60, "bundles": [{"id": "best", "light": "day", "settings": {}},
                                    {"id": "fast", "light": "day", "settings": {"shutter_us": 500}},
                                    {"id": "low", "light": "day", "settings": {"min_confidence": 0.3}}]}


def tuner(tmp_path, cfg=None, plan=PLAN, **kw):
    t = Tuner(cfg or Config(), tmp_path / "tuning.json", rng=random.Random(1), **kw)
    t.light = "day"
    if plan:
        t.adopt(plan)
    return t


def test_rotates_through_every_bundle_with_equal_time(tmp_path):
    cfg = Config()
    t = tuner(tmp_path, cfg)
    order = []
    for _ in range(6 * 63 * 2):
        if t.tick(0.5):
            order.append(t.active)
            want = next(b["settings"] for b in PLAN["bundles"] if b["id"] == t.active)
            assert cfg.shutter_us == want.get("shutter_us", 1000)       # and the last bundle's change is undone
            assert cfg.min_confidence == want.get("min_confidence", 0.7)
            assert t.current is None                                    # nothing counts until it settles
    assert set(order[:3]) == set(order[3:6]) == {"best", "fast", "low"} and order[2] != order[3]
    secs = [c["seconds"] for c in t.counts.values()]
    assert len(secs) == 3 and max(secs) - min(secs) <= 1 and max(secs) == pytest.approx(120, abs=2)


def test_counts_go_to_the_bundle_and_survive_a_restart(tmp_path):
    t = tuner(tmp_path)
    t.tick(0.1)
    t.tick(SETTLE_S)
    t.add(t.current, 5, 2, {"dark.unread": 3})
    t.add(t.current, 0, 0, {"dark.unread": 1, "kept": 2})
    t.add(None, 9, 9, {"kept": 9})
    t.write(force=True)
    again = tuner(tmp_path, plan=None)
    assert again.run_id == t.run_id and again.bundles == PLAN["bundles"]
    c, = again.report()["counts"]
    assert (c["bundle"], c["found"], c["read"]) == (t.active, 5, 2) and c["steps"] == {"dark.unread": 4, "kept": 2}
    assert set(json.loads((tmp_path / "tuning.json").read_text())) == {"run_id", "rotate_s", "bundles", "counts"}


@pytest.mark.parametrize("bad", [
    {"blocked_states": []}, {"backend_url": "http://evil"}, {"retention_days": 999}, {"detector_conf": 0.1},
    {"roi": [0, 0, 1, 1]}, {"save_photos": False}, {"shutter_us": 1_000_000}, {"shutter_us": "500"},
    {"shutter_us": True}, {"ocr_large_model": 1}, {"min_confidence": 0}, ["shutter_us"], None])
def test_only_listed_settings_within_limits_are_taken(tmp_path, bad):
    assert not allowed(bad)
    t = tuner(tmp_path, plan={"bundles": [{"id": "ok", "light": "day", "settings": {}}, {"id": "bad", "light": "day", "settings": bad}]})
    assert [b["id"] for b in t.bundles] == ["ok"] and t.report()["unsupported"] == ["bad"]


def test_a_bundle_that_is_not_ready_sits_out(tmp_path):
    plan = {"bundles": [{"id": "a", "light": "day", "settings": {}}, {"id": "big", "light": "day", "settings": {"ocr_large_model": True}}]}
    ready = {"big": False}
    t = tuner(tmp_path, plan=plan, prepare=lambda s: not s.get("ocr_large_model") or ready["big"])
    for _ in range(1000):
        t.tick(1.0)
        assert t.active == "a"
    ready["big"] = True
    t.prepare()
    used = set()
    for _ in range(1000):
        t.tick(1.0)
        used.add(t.active)
    assert used == {"a", "big"}


def test_no_bundles_means_the_cameras_own_settings(tmp_path):
    cfg = Config(shutter_us=700)
    t = tuner(tmp_path, cfg, plan={"bundles": [{"id": "x", "light": "day", "settings": {"shutter_us": 250}}]})
    assert t.tick(1.0) and cfg.shutter_us == 250
    t.adopt({"bundles": []})
    assert t.tick(1.0) and cfg.shutter_us == 700 and t.current is None
    assert not t.tick(1.0)


class Server:
    name = "http"

    def __init__(self, error=None):
        self.reports, self.error = [], error

    def available(self):
        return True

    def tune(self, report):
        self.reports.append(report)
        if self.error:
            raise self.error
        return PLAN


class NoQueue:
    def next_batch(self, *a, **k):
        return []


def test_bundles_are_fetched_at_the_first_sync_then_now_and_then(tmp_path, monkeypatch):
    clock = {"t": 1000.0}
    monkeypatch.setattr("device.sync.time.monotonic", lambda: clock["t"])
    server, t = Server(), tuner(tmp_path, plan=None)
    s = Syncer(NoQueue(), [server], photos_per_sync=0, tuner=t)
    s.sync_once()
    s.sync_once()
    assert len(server.reports) == 1 and len(t.bundles) == 3
    clock["t"] += 901
    s.sync_once()
    assert len(server.reports) == 2


@pytest.mark.parametrize("error, wait", [(Unavailable("down"), 0), (RuntimeError("404"), 3600)])
def test_a_server_that_cannot_tune_does_not_stop_uploads(tmp_path, monkeypatch, error, wait):
    clock = {"t": 1000.0}
    monkeypatch.setattr("device.sync.time.monotonic", lambda: clock["t"])
    server = Server(error)
    s = Syncer(NoQueue(), [server], photos_per_sync=0, tuner=tuner(tmp_path, plan=None))
    assert "error" not in s.sync_once()
    clock["t"] += wait + 1
    s.sync_once()
    assert len(server.reports) == 2 and not s.auth_failed


def test_each_light_has_its_own_bundles_and_twilight_has_none(tmp_path):
    cfg = Config()
    t = tuner(tmp_path, cfg, plan={"bundles": PLAN["bundles"] + [
        {"id": "dark", "light": "night", "settings": {"shutter_us": 2000}}, {"id": "old server", "settings": {}}]})
    assert t.report()["by_light"] is True and "old server" not in [b["id"] for b in t.bundles]

    def used(light):
        t.light, seen = light, set()
        for _ in range(900):
            t.tick(1.0)
            seen.add(t.active)
        return seen
    assert used("day") == {"best", "fast", "low"}
    assert used(None) == {None} and cfg.shutter_us == 1000 and t.current is None
    assert used("night") == {"dark"} and cfg.shutter_us == 2000
    assert used("day") == {"best", "fast", "low"}


@pytest.mark.parametrize("when, lat, lon, want", [   # sun times for Augusta GA on Dec 24: up 7:28, down 17:25 EST
    ("2026-12-24T17:26", 33.47, -81.97, 33.1),        # solar noon: 90 - 33.47 - 23.4
    ("2026-06-21T12:00", 0.0, 0.0, 66.6),
])
def test_sun_height(when, lat, lon, want):
    assert sun.elevation(datetime.fromisoformat(when + "+00:00"), lat, lon) == pytest.approx(want, abs=0.5)


@pytest.mark.parametrize("when, want", [
    ("2026-12-24T12:28", None), ("2026-12-24T13:15", "day"), ("2026-12-24T21:45", "day"), ("2026-12-24T22:25", None),
    ("2026-12-24T23:10", "night"), ("2026-12-24T05:00", "night"), ("2026-12-24T11:30", "night"), ("2026-07-04T00:15", "day")])
def test_day_and_night_in_georgia(when, want):
    assert sun.light(datetime.fromisoformat(when + "+00:00"), 33.47, -81.97) == want


def test_the_camera_loop_credits_each_bundle(tmp_path, monkeypatch):
    """The real run loop: plates found and read while driving end up under the bundle in use."""
    import device.capture as capture
    import device.recognizer as recognizer
    import device.sync as sync
    from device.__main__ import main
    from device.recognizer import PlateRead, ScriptedRecognizer
    from device.store import Store

    clock = {"t": 1000.0}
    monkeypatch.setattr("time.monotonic", lambda: clock["t"])
    shutters, tuned = [], []

    class Src:
        gain = None

        def frames(self):
            for i in range(800):                       # 400 s, a new car every 10 s
                clock["t"] += 0.5
                yield clock["t"], np.zeros((480, 640, 3), np.uint8), (0, 0, 640, 480)

        def set_lens(self, *_):
            pass

        def tune(self, cfg):
            shutters.append(cfg.shutter_us)

        def close(self):
            pass

    class Rec(ScriptedRecognizer):
        n = 0

        def read(self, frame):
            Rec.n += 1
            car, step = divmod(Rec.n, 20)
            boxes = [(200, 200, 260, 230)] if step < 6 else []
            self.last_boxes, self.last_detections = boxes, len(boxes)
            return [PlateRead(f"CAR{car:04d}"[::-1], 0.9, boxes[0])] if boxes and car % 2 else []

        def prepare_large(self):
            return True

        def tune(self, cfg):
            tuned.append(cfg.min_confidence)

    monkeypatch.setattr(capture, "open_source", lambda *a, **k: Src())
    monkeypatch.setattr(recognizer, "FastAlprRecognizer", lambda *a, **k: Rec({}))
    monkeypatch.setattr(sync.HttpTransport, "available", lambda self: False)
    monkeypatch.setenv("ALPR_HOME", str(tmp_path))
    monkeypatch.setenv("ALPR_LED_PIN", "-1")
    cfg_path = tmp_path / "c.json"
    cfg_path.write_text(json.dumps({"home": str(tmp_path), "save_photos": False, "side_views": False}))
    monkeypatch.setattr(sun, "light", lambda utc, lat, lon: "day")
    Tuner(Config(), tmp_path / "tuning.json").adopt(PLAN)
    main(["--config", str(cfg_path), "run", "--source", "0", "--sim-gps", "demo/route.csv"])

    d = json.loads((tmp_path / "tuning.json").read_text())["counts"]
    assert set(d) == {"best", "fast", "low"} and set(shutters) == {500, 1000} and set(tuned) == {0.3, 0.7}
    found, read = sum(c["found"] for c in d.values()), sum(c["read"] for c in d.values())
    assert 34 <= found <= 44 and 0.35 <= read / found <= 0.65     # every other car could be read
    steps = {}
    for c in d.values():
        for k, n in c["steps"].items():
            steps[k] = steps.get(k, 0) + n
    assert read - 3 <= steps.pop("kept") <= read    # a car seen on both sides of a switch is saved once
    assert set(steps) == {"dark.unread", "dark.read"}   # the test picture is black
    assert steps["dark.read"] == read and sum(steps.values()) == found
    assert sum(c["seconds"] for c in d.values()) == pytest.approx(400 - 3 * len(shutters), abs=8)
    rows = Store(tmp_path / "queue.sqlite3").all()
    assert rows and {r["bundle"] for r in rows} - {None} <= set(d)
    assert sum(r["bundle"] is not None for r in rows) == pytest.approx(read, abs=3)


def test_every_setting_the_server_tries_is_allowed():
    """The two lists live in two repositories; this checks them when both are checked out."""
    from pathlib import Path
    f = Path(__file__).resolve().parents[2] / "dalpr-backend" / "app" / "tuning.py"
    if not f.exists():
        pytest.skip("dalpr-backend not found next to dalpr-device")
    ns: dict = {}
    for block in re.findall(r"^SPACES? ?(?::[^=]*)?= \{.*?^\}|^FIXED = \{.*?\}$", f.read_text(), re.S | re.M):
        exec(block, ns)
    for name, value in ns.get("FIXED", {}).items():     # sent with every bundle
        assert value == getattr(Config(), name) and allowed({name: value}), name
    assert "FIXED" in ns
    for name, (values, default) in {**ns["SPACE"], **ns["SPACES"]["night"]}.items():
        assert default == getattr(Config(), name, default) and default in values, name
        assert all(allowed({name: v}) for v in values), name
