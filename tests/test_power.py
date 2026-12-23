from datetime import datetime, timezone

from device.config import Config
from device.power import GpioSense, LiFePO4weredSense, NullSense, ParkWatch, drain, open_sense, poweroff, work_left
from device.store import Store


class FakeSense:
    def __init__(self, on=True):
        self.on = on

    def car_on(self):
        return self.on

    def close(self):
        pass


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def store_with(n):
    s = Store(":memory:")
    for i in range(n):
        s.add(f"ABC{i:03d}", 0.9, datetime.now(timezone.utc), 30.2672 + i * 0.01, -97.7431, "TX")
    return s


class FakeSyncer:
    """Sends `per_call` sightings each cycle, or nothing while `down`."""

    def __init__(self, store, per_call=2, down=False):
        self.store, self.per_call, self.down, self.calls = store, per_call, down, 0

    def sync_once(self):
        self.calls += 1
        if self.down:
            return {"via": None, "sent": 0, "results": {}}
        batch = self.store.next_batch(self.per_call)
        self.store.apply_results(batch, [{"index": i, "result": "accepted", "id": f"s{i}"} for i in range(len(batch))])
        return {"via": "http", "sent": len(batch), "results": {}}


def test_quick_power_blips_do_not_park():
    c, s = Clock(), FakeSense(on=False)
    w = ParkWatch(s, grace_s=20, clock=c)
    assert not w.parked()
    c.t = 15
    assert not w.parked()
    s.on = True
    assert not w.parked()          # cranking / quick stop: back on, timer resets
    s.on = False
    c.t = 30
    assert not w.parked()
    c.t = 51
    assert w.parked()


def test_no_sense_wire_never_parks():
    w = ParkWatch(NullSense(), grace_s=0)
    assert not w.parked()
    assert isinstance(open_sense("none"), NullSense)
    assert isinstance(open_sense("gpio", -1), NullSense)


def test_missing_hardware_falls_back_without_raising():
    assert isinstance(open_sense("gpio", 27), NullSense)   # no GPIO on the test machine
    assert isinstance(open_sense("lifepo4wered"), NullSense)  # no lifepo4wered-cli here


def test_lifepo4wered_reads_vin_against_its_threshold():
    vals = {"VIN_THRESHOLD": "4500", "VIN": "5100"}

    class R:
        def __init__(self, out, rc=0):
            self.stdout, self.returncode = out, rc

    def run(cmd, **_):
        v = vals[cmd[2]]
        return R("", 1) if v is None else R(v + "\n")
    c = Clock()
    s = LiFePO4weredSense(run=run, clock=c, every_s=2)
    assert s.car_on() is True
    vals["VIN"] = "0"
    assert s.car_on() is True        # reading reused within every_s
    c.t = 3
    assert s.car_on() is False
    vals["VIN"] = None               # tool glitch: last answer stands
    c.t = 6
    assert s.car_on() is False


def test_drain_uploads_everything_then_reports_done():
    st, c = store_with(5), Clock()
    sy = FakeSyncer(st, per_call=2)
    seen = []
    assert drain(sy, st, FakeSense(on=False), 900, clock=c, sleep=c.sleep, on_sync=seen.append) == "done"
    assert work_left(st) == 0 and sy.calls == 3 and len(seen) == 3


def test_drain_gives_up_at_the_deadline_without_wifi():
    st, c = store_with(3), Clock()
    sy = FakeSyncer(st, down=True)
    assert drain(sy, st, FakeSense(on=False), 60, every_s=10, clock=c, sleep=c.sleep) == "timeout"
    assert c.t <= 60 and work_left(st) == 3


def test_drain_stops_when_the_car_comes_back_on():
    st, c = store_with(3), Clock()
    s = FakeSense(on=False)
    sy = FakeSyncer(st, down=True)

    def sleep(x):
        c.sleep(x)
        s.on = True
    assert drain(sy, st, s, 900, clock=c, sleep=sleep) == "car_on"


def test_drain_with_empty_queue_is_immediately_done():
    st = store_with(0)
    assert drain(FakeSyncer(st), st, FakeSense(on=False), 900) == "done"


def test_gpio_sense_levels():
    class B:
        is_pressed = True

        def close(self):
            pass
    assert GpioSense(27, "low", button=B()).car_on() is True
    B.is_pressed = False
    assert GpioSense(27, "low", button=B()).car_on() is False


def test_poweroff_reports_a_refusal():
    class R:
        def __init__(self, rc):
            self.returncode, self.stderr = rc, "Access denied"
    assert poweroff(run=lambda *a, **k: R(0)) is True
    assert poweroff(run=lambda *a, **k: R(1)) is False


def test_config_from_env(monkeypatch):
    monkeypatch.setenv("ALPR_POWER_SENSE_PIN", "27")
    monkeypatch.setenv("ALPR_PARK_POWEROFF", "false")
    cfg = Config.load("/nonexistent.json")
    assert cfg.power_sense_pin == 27 and cfg.park_poweroff is False and cfg.park_upload_max_s == 900


def test_run_parks_uploads_and_powers_off(monkeypatch, tmp_path):
    """The whole `run` path: car goes off mid-drive -> stop reading -> drain -> power off."""
    import numpy as np

    import device.capture as capture
    import device.power as power
    import device.recognizer as recognizer
    from device.__main__ import main
    from device.recognizer import PlateRead, ScriptedRecognizer

    class Src:
        gain = None

        def frames(self):
            for i in range(1000):
                yield i * 0.1, np.zeros((480, 640, 3), np.uint8), (0, 0, 640, 480)

        def set_lens(self, *_):
            pass

        def close(self):
            pass

    sense = FakeSense(on=True)
    reads = {"n": 0}

    class Rec(ScriptedRecognizer):
        def read(self, frame):
            reads["n"] += 1
            if reads["n"] == 30:
                sense.on = False          # ignition off after a few seconds of driving
            return [PlateRead("ABC123", 0.95)] if reads["n"] < 6 else []

    calls = []
    monkeypatch.setattr(capture, "open_source", lambda *a, **k: Src())
    monkeypatch.setattr(recognizer, "FastAlprRecognizer", lambda *a, **k: Rec({}))
    monkeypatch.setattr(power, "open_sense", lambda *a, **k: sense)
    monkeypatch.setattr(power, "poweroff", lambda: calls.append("off") or True)
    monkeypatch.setenv("ALPR_HOME", str(tmp_path))
    monkeypatch.setenv("ALPR_PARK_GRACE_S", "0")
    monkeypatch.setenv("ALPR_LED_PIN", "-1")
    monkeypatch.setenv("ALPR_BACKEND_URL", "http://127.0.0.1:9")   # nothing listening: no WiFi
    monkeypatch.setenv("ALPR_PARK_UPLOAD_MAX_S", "0")
    main(["--config", str(tmp_path / "c.json"), "run", "--source", "x.mp4",
          "--sim-gps", "demo/route.csv", "--full-frame"])
    assert reads["n"] < 100 and calls == ["off"]
