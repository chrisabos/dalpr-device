"""Status LED on a GPIO pin.

Patterns:
* one 1 s flash at start-up: the LED and the service are working;
* one short (0.3 s) blink every minute: all good. The camera is delivering frames, the GPS has a
  fresh, precise fix, the device is outside every blocked state, and plates are being read. No
  heartbeat means something is off: look for the no-GPS flickers, or the device is in (or near) a
  blocked state, where it stays dark on purpose;
* two quick flashes: a plate was confirmed and saved to the upload queue;
* one long (0.8 s) flash: a plate was confirmed but NOT saved (no usable GPS fix, etc.;
  ``python -m device drives`` says why);
* three very short flickers every 15 s: no usable GPS fix, so plates are not being read;
* slow steady blinking (1 s on, 1 s off): not paired yet. Open the driver portal on a phone on the
  same home Wi-Fi and tap Add camera;
* three long blinks: just paired;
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

    def healthy(self):
        pass

    def uploading(self, on: bool):
        pass

    def unhealthy(self):
        pass

    def waiting_to_pair(self, on: bool):
        pass

    def paired(self):
        pass

    def close(self):
        pass


class GpioLed:
    UPLOAD_ON_S = UPLOAD_OFF_S = 0.08   # ~6 flashes a second, steady: unlike any one-shot pattern
    UPLOAD_MIN_S = 2.0                  # even a 0.2 s upload flashes long enough to notice
    HEARTBEAT_ON_S = 0.3                # one blink: shorter than the 0.8 s "dropped", unlike the 2 quick "saved"
    QUIET_AFTER_ONCE_S = 3.0            # never cut into (or run straight after) another pattern

    def __init__(self, pin: int, workdir: str | None = None, on_s: float = 0.15, off_s: float = 0.1, blinks: int = 2,
                 led=None, clock=time.monotonic, timer=threading.Timer, heartbeat_s: float = 60.0):
        self.pin, self.on_s, self.off_s, self.blinks = pin, on_s, off_s, blinks
        self.heartbeat_s = heartbeat_s
        self._last_once = -1e9       # when the last one-shot pattern started
        self._last_heartbeat = None  # None: not healthy yet, so the first healthy frame blinks right away
        self.clock, self.timer = clock, timer
        self._lock = threading.RLock()
        self._uploading = False
        self._pairing = False    # not paired yet: slow steady blinking until it is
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
            self._last_once = self.clock()
            self._led.blink(on_time=on_time, off_time=off_time, n=n, background=True)
            if self._uploading:
                self._later(n * (on_time + off_time) + 0.3, self._upload_blink)
            elif self._pairing:
                self._later(n * (on_time + off_time) + 0.3, self._pair_blink)

    # --- not paired yet: slow steady blinking, which no other pattern looks like ---
    PAIR_ON_S = PAIR_OFF_S = 1.0

    def waiting_to_pair(self, on: bool):
        with self._lock:
            if on == self._pairing:
                return
            self._pairing = on
            if self._uploading:
                return
            self._cancel()
            if on:
                self._pair_blink()
            else:
                self._led.off()

    def _pair_blink(self):
        with self._lock:
            if self._pairing and not self._uploading:
                self._led.blink(on_time=self.PAIR_ON_S, off_time=self.PAIR_OFF_S, n=None, background=True)

    def paired(self):
        """Three long blinks: the camera just got its key."""
        with self._lock:
            self._pairing = False
        self._once(0.6, 0.4, 3)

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
                if self._pairing:
                    self._cancel()
                    self._pair_blink()
                    return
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

    # --- heartbeat: one short blink a minute while everything is working ---
    def healthy(self):
        """Call on every frame that goes to the plate reader (fresh GPS fix, outside blocked states).

        Blinks once when the device first becomes healthy (at start-up, or after losing the GPS
        fix), then once every ``heartbeat_s``. Skipped while uploading (the fast flashing already
        says the device is alive) and for a few seconds after any other pattern, so it never cuts
        into a plate's double flash.
        """
        if not self.heartbeat_s or self.heartbeat_s <= 0:
            return
        with self._lock:
            now = self.clock()
            if self._last_heartbeat is not None and now - self._last_heartbeat < self.heartbeat_s:
                return
            if self._uploading or self._pairing or now - self._last_once < self.QUIET_AFTER_ONCE_S:
                return  # try again on a later frame
            self._last_heartbeat = now
            self._once(self.HEARTBEAT_ON_S, 0.0, 1)

    def unhealthy(self):
        """Plates are not being read: the next healthy frame blinks straight away."""
        with self._lock:
            self._last_heartbeat = None

    def no_gps(self, every_s: float = 15.0, clock=None):
        """Three short flickers, at most every ``every_s``: waiting for a usable GPS fix."""
        self.unhealthy()
        now = (clock or self.clock)()
        if now - getattr(self, "_last_no_gps", -1e9) < every_s:
            return
        self._last_no_gps = now
        if self._uploading or self._pairing:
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


def open_led(pin: int, workdir: str | None = None, heartbeat_s: float = 60.0):
    if pin is None or pin < 0:
        return NullLed()
    try:
        led = GpioLed(pin, workdir, heartbeat_s=heartbeat_s)
        log.info("status LED on GPIO%d", pin)
        return led
    except Exception as e:  # no gpiozero (laptop), no permission, pin busy
        log.warning("status LED on GPIO%d unavailable (%s); continuing without it", pin, e)
        return NullLed()
