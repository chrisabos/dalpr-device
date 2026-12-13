"""Status LED on a GPIO pin: blinks when a plate is confirmed.

Wiring (default GPIO17): physical pin 11 -> 330 ohm resistor -> LED long leg (+);
LED short leg (-) -> physical pin 9 (GND). Set ``led_pin`` (or ALPR_LED_PIN) to another
BCM number, or -1 to turn the LED off.

Uses gpiozero (``sudo apt install python3-gpiozero python3-lgpio``; the venv sees it through
--system-site-packages). On a laptop, or if the pin can't be opened, it does nothing, so the
capture loop never fails because of the LED. Blinks run on gpiozero's own background thread
and never hold up a frame.
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger("alpr.led")


class NullLed:
    pin = None

    def confirmed(self):
        pass

    def hello(self):
        pass

    def close(self):
        pass


class GpioLed:
    def __init__(self, pin: int, workdir: str | None = None, on_s: float = 0.15, off_s: float = 0.1, blinks: int = 2,
                 led=None):
        self.pin, self.on_s, self.off_s, self.blinks = pin, on_s, off_s, blinks
        if led is None:
            # lgpio writes small files in its working directory, and the service's working
            # directory (/opt/alpr-device) is read-only. Point it somewhere writable.
            if workdir:
                os.environ.setdefault("LG_WD", workdir)
            from gpiozero import LED
            led = LED(pin)
        self._led = led

    def confirmed(self):
        """Two quick flashes per confirmed plate. A new plate restarts the pattern."""
        self._led.blink(on_time=self.on_s, off_time=self.off_s, n=self.blinks, background=True)

    def hello(self):
        """One long flash at start-up: shows the wiring works."""
        self._led.blink(on_time=1.0, off_time=0.0, n=1, background=True)

    def close(self):
        try:
            self._led.off()
            self._led.close()
        except Exception:
            pass


def open_led(pin: int, workdir: str | None = None):
    if pin is None or pin < 0:
        return NullLed()
    try:
        led = GpioLed(pin, workdir)
        log.info("status LED on GPIO%d", pin)
        return led
    except Exception as e:  # no gpiozero (laptop), no permission, pin busy
        log.warning("status LED on GPIO%d unavailable (%s); continuing without it", pin, e)
        return NullLed()
