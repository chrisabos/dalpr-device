"""Status LED on a GPIO pin.

Patterns:
* one 1 s flash at start-up: the LED and the service are working;
* two quick flashes: a plate was confirmed and saved to the upload queue;
* one long (0.8 s) flash: a plate was confirmed but NOT saved (no usable GPS fix, etc.;
  ``python -m device drives`` says why);
* three very short flickers every 15 s: no usable GPS fix, so plates are not being read;
* fast steady flashing (about 6 a second): data is uploading. When it stops, everything that
  could be sent has been sent (``python -m device status`` shows anything still waiting).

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
import threading
import time

log = logging.getLogger("alpr.led")


class NullLed:
    pin = None

    def confirmed(self):
        pass

    def hello(self):
        pass

    def dropped(self):
        pass

    def no_gps(self):
        pass

    def uploading(self, on: bool):
        pass

    def close(self):
        pass


class GpioLed:
    UPLOAD_ON_S = UPLOAD_OFF_S = 0.08   # ~6 flashes a second, steady: unlike any one-shot pattern
    UPLOAD_MIN_S = 2.0                  # even a 0.2 s upload flashes long enough to notice

    def __init__(self, pin: int, workdir: str | None = None, on_s: float = 0.15, off_s: float = 0.1, blinks: int = 2,
                 led=None, clock=time.monotonic, timer=threading.Timer):
        self.pin, self.on_s, self.off_s, self.blinks = pin, on_s, off_s, blinks
        self.clock, self.timer = clock, timer
        self._lock = threading.RLock()
        self._uploading = False
        self._upload_since = 0.0
        self._pending = None     # timer: resume upload flashing after a one-shot, or stop it
        if led is None:
            # lgpio writes small files in its working directory, and the service's working
            # directory (/opt/alpr-device) is read-only. Point it somewhere writable.
            if workdir:
                os.environ.setdefault("LG_WD", workdir)
            from gpiozero import LED
            led = LED(pin)
        self._led = led

    # --- one-shot patterns. They interrupt upload flashing, which picks up again right after. ---
    def _once(self, on_time: float, off_time: float, n: int):
        with self._lock:
            self._cancel()
            self._led.blink(on_time=on_time, off_time=off_time, n=n, background=True)
            if self._uploading:
                self._later(n * (on_time + off_time) + 0.3, self._upload_blink)

    def confirmed(self):
        """Two quick flashes per confirmed plate. A new plate restarts the pattern."""
        self._once(self.on_s, self.off_s, self.blinks)

    def hello(self):
        """One long flash at start-up: shows the wiring works."""
        self._once(1.0, 0.0, 1)

    def dropped(self):
        """One long flash: a plate was confirmed but could not be saved."""
        self._once(0.8, 0.0, 1)

    # --- uploading: fast steady flashing for as long as data is going out ---
    def uploading(self, on: bool):
        with self._lock:
            if on:
                if self._uploading:
                    return
                self._cancel()
                self._uploading, self._upload_since = True, self.clock()
                self._upload_blink()
            else:
                if not self._uploading:
                    return
                self._uploading = False
                left = self.UPLOAD_MIN_S - (self.clock() - self._upload_since)
                if left > 0:
                    self._cancel()
                    self._upload_blink()       # keep flashing (or restart, after a one-shot) for the minimum
                    self._later(left, self._upload_off)
                else:
                    self._upload_off()

    def _upload_blink(self):
        with self._lock:
            self._led.blink(on_time=self.UPLOAD_ON_S, off_time=self.UPLOAD_OFF_S, n=None, background=True)

    def _upload_off(self):
        with self._lock:
            if not self._uploading:
                self._cancel()
                self._led.off()

    def _later(self, s: float, fn):
        t = self.timer(s, fn)
        t.daemon = True
        t.start()
        self._pending = t

    def _cancel(self):
        if self._pending is not None:
            self._pending.cancel()
            self._pending = None

    def no_gps(self, every_s: float = 15.0, clock=None):
        """Three short flickers, at most every ``every_s``: waiting for a usable GPS fix."""
        import time
        now = (clock or time.monotonic)()
        if now - getattr(self, "_last_no_gps", -1e9) < every_s:
            return
        self._last_no_gps = now
        if self._uploading:
            return  # flashing already shows the device is alive; uploads don't need GPS
        self._once(0.05, 0.15, 3)

    def close(self):
        with self._lock:
            self._uploading = False
            self._cancel()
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
