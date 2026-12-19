"""Status light: one RGB LED (default) or a single-colour LED on a GPIO pin.

Patterns (colour on an RGB LED; a single LED blinks the same way in its one colour):
* one 1 s flash, white: the LED and the service are working (start-up);
* one short (0.3 s) green blink every minute: all good. The camera is delivering frames, the GPS
  has a fresh, precise fix, the device is outside every blocked state, and plates are being read.
  No heartbeat means something is off: look for the yellow no-GPS flickers, or the device is in
  (or near) a blocked state, where it stays dark on purpose;
* two quick green flashes: a plate was confirmed and saved to the upload queue;
* one long (0.8 s) red flash: a plate was confirmed but NOT saved (no usable GPS fix, etc.;
  ``python -m device drives`` says why);
* three very short yellow flickers every 15 s: no usable GPS fix, so plates are not being read;
* slow steady blue blinking (1 s on, 1 s off): not paired yet. Open the driver portal on a phone
  on the same home Wi-Fi and tap Add camera;
* three long green blinks: just paired;
* fast steady cyan flashing (about 6 a second): data is uploading. When it stops, everything that
  could be sent has been sent (``python -m device status`` shows anything still waiting).

Timings are the same on both kinds of LED, so a single LED still tells every state apart; the
colours just make them readable at a glance.

Wiring, RGB (default, common cathode, BCM numbers): red leg -> 220 ohm -> GPIO22 (pin 15),
green leg -> 100 ohm -> GPIO17 (pin 11), blue leg -> 100 ohm -> GPIO23 (pin 16), common (longest)
leg -> GND (pin 9). Change the pins with ``led_rgb_pins`` [red, green, blue]. A common-anode LED:
common leg to 3.3 V (pin 1) and ``led_common_anode`` true.

Single LED (older builds): ``led_type`` "single", GPIO ``led_pin`` (17 = physical pin 11) ->
330 ohm -> LED long leg (+); short leg (-) -> pin 9 (GND). A single LED left on GPIO17 with the
RGB default still shows everything drawn in green, white, yellow or cyan (all but the red
"dropped" flash and the blue "not paired" blinking), because GPIO17 is the green leg.
``led_type`` "none" (or ``led_pin`` -1) turns the light off.

Uses gpiozero (``sudo apt install python3-gpiozero python3-lgpio``; the venv sees it through
--system-site-packages). On a laptop, or if the pins can't be opened, it does nothing, so the
capture loop never fails because of the LED. Blinks run on gpiozero's own background thread
and never hold up a frame.
"""
from __future__ import annotations

import logging
import os
import threading
import time

log = logging.getLogger("alpr.led")

# Colours (red, green, blue), 0-1. Every pattern a builder needs most uses the green leg, so a
# single LED on GPIO17 (the green leg's default pin) still shows it.
WHITE = (1.0, 1.0, 1.0)
GREEN = (0.0, 1.0, 0.0)
RED = (1.0, 0.0, 0.0)
YELLOW = (1.0, 0.6, 0.0)
BLUE = (0.0, 0.0, 1.0)
CYAN = (0.0, 0.8, 1.0)

DEFAULT_RGB_PINS = (22, 17, 23)   # BCM red, green, blue = physical pins 15, 11, 16


def _writable_dir(path) -> bool:
    return bool(path) and os.path.isdir(path) and os.access(path, os.W_OK | os.X_OK)


def ensure_lgpio_workdir(workdir: str | None = None) -> str:
    """Point lgpio (gpiozero's default pin library) at a directory it can write to.

    lgpio keeps small pipe files in ``LG_WD``, or in the current directory. The service sets
    LG_WD=/var/lib/alpr-device, but a command run by hand (``led-test`` from the home folder,
    with ALPR_HOME not created yet) has neither, and then gpiozero silently falls back to a pin
    library without PWM. Keep a usable LG_WD; else use ``workdir`` (created if missing), the
    current directory or the temp directory, whichever is writable first. Call before gpiozero
    opens its first pin.
    """
    import tempfile
    cur = os.environ.get("LG_WD")
    if _writable_dir(cur):
        return cur
    if workdir:
        try:
            os.makedirs(workdir, exist_ok=True)
        except OSError:
            pass
    for d in (workdir, os.getcwd(), tempfile.gettempdir()):
        if _writable_dir(d):
            os.environ["LG_WD"] = str(d)
            return str(d)
    return cur or ""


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

    def __init__(self, pin, workdir: str | None = None, on_s: float = 0.15, off_s: float = 0.1, blinks: int = 2,
                 led=None, clock=time.monotonic, timer=threading.Timer, heartbeat_s: float = 60.0,
                 rgb: bool = False, common_anode: bool = False, brightness: float = 1.0):
        """``pin``: one BCM number, or with ``rgb`` the (red, green, blue) BCM numbers."""
        self.pin, self.on_s, self.off_s, self.blinks = pin, on_s, off_s, blinks
        self.rgb = rgb
        self.pwm = True          # RGB only: False = each colour leg fully on or off (no PWM on these pins)
        self.brightness = max(0.05, min(1.0, float(brightness)))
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
            ensure_lgpio_workdir(workdir)
            if rgb:
                from gpiozero import RGBLED
                r, g, b = pin
                try:
                    led = RGBLED(r, g, b, active_high=not common_anode, pwm=True)
                except Exception as e:  # pin library without PWM: plain on/off colours still work
                    log.warning("RGB LED: no PWM on GPIO%d/%d/%d (%s); using full-on colours, "
                                "led_brightness has no effect", r, g, b, e)
                    led = RGBLED(r, g, b, active_high=not common_anode, pwm=False)
                    self.pwm = False
            else:
                from gpiozero import LED
                led = LED(pin)
        self._led = led

    def _blink(self, color, on_time: float, off_time: float, n):
        """Start a background blink; ``color`` only matters on an RGB LED."""
        if self.rgb:
            if self.pwm:
                c = tuple(round(v * self.brightness, 3) for v in color)
            else:  # without PWM each leg is on or off: yellow = red + green, cyan = green + blue
                c = tuple(1 if v >= 0.5 else 0 for v in color)
            self._led.blink(on_time=on_time, off_time=off_time, fade_in_time=0, fade_out_time=0,
                            on_color=c, off_color=(0, 0, 0), n=n, background=True)
        else:
            self._led.blink(on_time=on_time, off_time=off_time, n=n, background=True)

    # --- one-shot patterns. They interrupt upload flashing, which picks up again right after. ---
    def _once(self, on_time: float, off_time: float, n: int, color=GREEN):
        with self._lock:
            self._cancel()
            self._last_once = self.clock()
            self._blink(color, on_time, off_time, n)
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
                self._blink(BLUE, self.PAIR_ON_S, self.PAIR_OFF_S, None)

    def paired(self):
        """Three long green blinks: the camera just got its key."""
        with self._lock:
            self._pairing = False
        self._once(0.6, 0.4, 3, GREEN)

    def confirmed(self):
        """Two quick green flashes per confirmed plate. A new plate restarts the pattern."""
        self._once(self.on_s, self.off_s, self.blinks, GREEN)

    def hello(self):
        """One long white flash at start-up: shows the wiring works (all three legs on an RGB LED)."""
        self._once(1.0, 0.0, 1, WHITE)

    def dropped(self):
        """One long red flash: a plate was confirmed but could not be saved."""
        self._once(0.8, 0.0, 1, RED)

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
            self._blink(CYAN, self.UPLOAD_ON_S, self.UPLOAD_OFF_S, None)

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
            self._once(self.HEARTBEAT_ON_S, 0.0, 1, GREEN)

    def unhealthy(self):
        """Plates are not being read: the next healthy frame blinks straight away."""
        with self._lock:
            self._last_heartbeat = None

    def no_gps(self, every_s: float = 15.0, clock=None):
        """Three short yellow flickers, at most every ``every_s``: waiting for a usable GPS fix."""
        self.unhealthy()
        now = (clock or self.clock)()
        if now - getattr(self, "_last_no_gps", -1e9) < every_s:
            return
        self._last_no_gps = now
        if self._uploading or self._pairing:
            return  # flashing already shows the device is alive; uploads don't need GPS
        self._once(0.05, 0.15, 3, YELLOW)

    def close(self):
        with self._lock:
            self._uploading = False
            self._cancel()
        try:
            self._led.off()
            self._led.close()
        except Exception:
            pass


def describe(cfg) -> str:
    """Human summary of the configured light, for led-test and logs."""
    kind = (getattr(cfg, "led_type", "rgb") or "rgb").lower()
    if kind == "none" or cfg.led_pin is None or cfg.led_pin < 0:
        return "no LED (led_type none or led_pin -1)"
    if kind == "single":
        return f"single LED on GPIO{cfg.led_pin}"
    r, g, b = cfg.led_rgb_pins
    return f"RGB LED: red GPIO{r}, green GPIO{g}, blue GPIO{b}" + (" (common anode)" if cfg.led_common_anode else "")


def open_led(pin, workdir: str | None = None, heartbeat_s: float = 60.0, *, led_type: str = "single",
             rgb_pins=DEFAULT_RGB_PINS, common_anode: bool = False, brightness: float = 1.0):
    """Open the status light. ``led_type``: "rgb" (``rgb_pins``), "single" (``pin``) or "none".

    ``pin`` -1 turns the light off whatever the type, as it always has.
    """
    kind = (led_type or "single").lower()
    if kind == "none" or pin is None or pin < 0:
        return NullLed()
    rgb = kind == "rgb"
    if rgb:
        pins = tuple(int(x) for x in rgb_pins)
        if len(pins) != 3 or any(x < 0 for x in pins):
            log.warning("led_rgb_pins must be 3 BCM numbers [red, green, blue], got %r; LED off", rgb_pins)
            return NullLed()
        where = "RGB LED on GPIO%d/%d/%d" % pins
    else:
        pins, where = pin, "status LED on GPIO%d" % pin
    try:
        led = GpioLed(pins, workdir, heartbeat_s=heartbeat_s, rgb=rgb, common_anode=common_anode,
                      brightness=brightness)
        log.info("%s", where)
        return led
    except Exception as e:  # no gpiozero (laptop), no permission, pin busy
        log.warning("%s unavailable (%s); continuing without it", where, e)
        return NullLed()


def open_from_config(cfg, heartbeat_s: float | None = None):
    return open_led(cfg.led_pin, cfg.home, cfg.led_heartbeat_s if heartbeat_s is None else heartbeat_s,
                    led_type=cfg.led_type, rgb_pins=cfg.led_rgb_pins, common_anode=cfg.led_common_anode,
                    brightness=cfg.led_brightness)
