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
