from device.agent import Agent
from device.config import Config
from device.gps import StaticGps
from device.led import GpioLed, NullLed, open_led
from device.recognizer import PlateRead, ScriptedRecognizer
from device.store import Store

AUSTIN, ATLANTA = (30.2672, -97.7431), (33.7490, -84.3880)


class FakeLed:
    def __init__(self):
        self.blinks = []

    def blink(self, **kw):
        self.blinks.append(kw)

    def off(self):
        pass

    def close(self):
        pass


def run(gps, frames=6, plate="ABC123", conf=0.95):
    fake = FakeLed()
    rec = ScriptedRecognizer({i: [PlateRead(plate, conf)] for i in range(frames)})
    agent = Agent(Config(min_frames=3, min_confidence=0.8), rec, gps, Store(":memory:"),
                  led=GpioLed(17, led=fake))
    for i in range(frames):
        agent.process(None, i * 0.2)
    return fake.blinks


def test_blinks_once_per_confirmed_plate():
    blinks = run(StaticGps(*AUSTIN))
    assert len(blinks) == 1 and blinks[0]["n"] == 2 and blinks[0]["background"] is True


def test_no_blink_without_confirmation():
    assert run(StaticGps(*AUSTIN), conf=0.5) == []


def test_disabled_or_missing_gpio_is_a_noop():
    assert isinstance(open_led(-1), NullLed)
    led = open_led(17)  # no GPIO on the test machine: falls back without raising
    led.confirmed(); led.hello(); led.close()


def test_led_pin_from_env(monkeypatch):
    monkeypatch.setenv("ALPR_LED_PIN", "27")
    assert Config.load("/nonexistent.json").led_pin == 27


def test_dropped_plate_gets_one_long_flash_not_the_saved_pattern():
    from device.gps import GpsSource

    class NoFix(GpsSource):
        def latest(self):
            return None
    blinks = run(NoFix())
    assert len(blinks) == 1 and blinks[0]["n"] == 1 and blinks[0]["on_time"] >= 0.5


def test_no_gps_flicker_is_rate_limited():
    fake = FakeLed()
    led = GpioLed(17, led=fake)
    t = {"now": 100.0}
    for dt in (0, 1, 5, 16, 20):
        t["now"] = 100.0 + dt
        led.no_gps(clock=lambda: t["now"])
    assert [b["n"] for b in fake.blinks] == [3, 3]


class FakeTimer:
    made = []

    def __init__(self, s, fn):
        self.s, self.fn, self.cancelled, self.daemon = s, fn, False, False
        FakeTimer.made.append(self)

    def start(self):
        pass

    def cancel(self):
        self.cancelled = True

    def fire(self):
        if not self.cancelled:
            self.fn()


class OffLed(FakeLed):
    def __init__(self):
        super().__init__()
        self.offs = 0

    def off(self):
        self.offs += 1


def upload_led(t):
    FakeTimer.made = []
    fake = OffLed()
    return fake, GpioLed(17, led=fake, clock=lambda: t["now"], timer=FakeTimer)


def test_uploading_flashes_fast_until_it_stops():
    t = {"now": 0.0}
    fake, led = upload_led(t)
    led.uploading(True)
    led.uploading(True)                       # every batch says so again: no restart
    assert len(fake.blinks) == 1 and fake.blinks[0]["n"] is None and fake.blinks[0]["on_time"] < 0.15
    t["now"] = 10
    led.uploading(False)
    assert fake.offs == 1


def test_a_short_upload_still_flashes_for_the_minimum():
    t = {"now": 0.0}
    fake, led = upload_led(t)
    led.uploading(True)
    t["now"] = 0.2
    led.uploading(False)
    assert fake.offs == 0
    timer = FakeTimer.made[-1]
    assert abs(timer.s - 1.8) < 1e-9
    timer.fire()
    assert fake.offs == 1


def test_plate_during_upload_shows_then_upload_flashing_resumes():
    t = {"now": 0.0}
    fake, led = upload_led(t)
    led.uploading(True)
    led.confirmed()
    assert fake.blinks[-1]["n"] == 2
    FakeTimer.made[-1].fire()
    assert fake.blinks[-1]["n"] is None       # back to fast flashing


def test_no_gps_flicker_is_skipped_while_uploading():
    t = {"now": 0.0}
    fake, led = upload_led(t)
    led.uploading(True)
    led.no_gps(clock=lambda: 100.0)
    assert len(fake.blinks) == 1


def test_syncer_drives_the_upload_led():
    from datetime import datetime, timezone

    from device.sync import Syncer, Transport

    class Up(Transport):
        name = "http"

        def available(self):
            return True

        def submit(self, sightings):
            return [{"index": i, "result": "accepted"} for i in range(len(sightings))]

    calls = []

    class Led(NullLed):
        def uploading(self, on):
            calls.append(on)
    s = Store(":memory:")
    syncer = Syncer(s, [Up()], led=Led())
    syncer.sync_once()
    assert calls == [False]                   # nothing to send: never flashes
    s.add("ABC123", 0.9, datetime.now(timezone.utc), 30.2672, -97.7431, "TX")
    calls.clear()
    syncer.sync_once()
    assert calls == [True, False]


def heartbeat_led(t, **kw):
    FakeTimer.made = []
    fake = OffLed()
    return fake, GpioLed(17, led=fake, clock=lambda: t["now"], timer=FakeTimer, **kw)


def test_heartbeat_blinks_once_a_minute_while_healthy():
    t = {"now": 100.0}
    fake, led = heartbeat_led(t)
    for s in range(0, 181):           # three minutes of frames, one a second
        t["now"] = 100.0 + s
        led.healthy()
    assert [(b["n"], b["on_time"]) for b in fake.blinks] == [(1, 0.3)] * 4   # at 0, 60, 120, 180 s


def test_heartbeat_stops_without_gps_and_returns_with_it():
    t = {"now": 100.0}
    fake, led = heartbeat_led(t)
    led.healthy()
    t["now"] = 110
    led.no_gps(); led.unhealthy()     # fix lost: flickers, no heartbeat
    for s in range(111, 140):
        t["now"] = s
        led.unhealthy()
    t["now"] = 140
    led.healthy()                     # fix back: blinks straight away (after the quiet gap)
    assert [b["n"] for b in fake.blinks] == [1, 3, 1]


def test_heartbeat_never_cuts_into_a_plate_double_flash():
    t = {"now": 100.0}
    fake, led = heartbeat_led(t)
    led.confirmed()
    t["now"] = 101
    led.healthy()                     # too soon after the plate: waits
    t["now"] = 103.5
    led.healthy()
    assert [b["n"] for b in fake.blinks] == [2, 1]


def test_no_heartbeat_while_uploading():
    t = {"now": 100.0}
    fake, led = heartbeat_led(t)
    led.uploading(True)
    for s in range(0, 120):
        t["now"] = 100.0 + s
        led.healthy()
    assert all(b["n"] is None for b in fake.blinks)


def test_heartbeat_can_be_turned_off(monkeypatch):
    t = {"now": 100.0}
    fake, led = heartbeat_led(t, heartbeat_s=0)
    led.healthy()
    assert fake.blinks == []
    monkeypatch.setenv("ALPR_LED_HEARTBEAT_S", "0")
    assert Config.load("/nonexistent.json").led_heartbeat_s == 0
