"""Keep uploading after the car is parked, then shut down cleanly.

The Pi stays powered for a while after the car is switched off, and something tells the
device whether the car is still on (``power_sense``):

* ``"lifepo4wered"``: a LiFePO4wered/Pi+ UPS HAT between the cigarette-lighter adapter and the
  Pi. The car counts as on while the HAT's input voltage (``lifepo4wered-cli get VIN``) is at or
  above its own ``VIN_THRESHOLD`` (about 4.5 V). Read over I2C, so no extra wire.
* ``"gpio"``: a pin that is at ``power_sense_on_level`` while the car is on. For a 12 V
  optocoupler on an ignition-switched fuse (pulls the pin low while the ignition is on), or a
  Geekworm X728 (GPIO6 goes high when external power is lost): "low" for both.

When the car has been off for ``park_grace_s`` (engine cranking and quick stops don't count),
the device stops reading plates, keeps uploading over WiFi until the queue and photos are
empty or ``park_upload_max_s`` has passed, then powers the Pi off (``park_poweroff``). If the
car comes back on first, it goes back to reading plates.

Powering off needs a polkit rule for the ``alpr`` user: ``deploy/50-alpr-poweroff.rules``.
"""
from __future__ import annotations

import logging
import os
import subprocess
import time

log = logging.getLogger("alpr.power")


class NullSense:
    """No sense wire: the car always counts as on, so the device never parks itself."""
    pin = None

    def car_on(self) -> bool:
        return True

    def close(self):
        pass


class GpioSense:
    def __init__(self, pin: int, on_level: str = "low", workdir: str | None = None, button=None):
        if on_level not in ("low", "high"):
            raise ValueError("power_sense_on_level must be 'low' or 'high'")
        self.pin, self.on_level = pin, on_level
        if button is None:
            from .led import ensure_lgpio_workdir
            ensure_lgpio_workdir(workdir)  # lgpio needs a writable LG_WD, also when run by hand
            from gpiozero import Button
            # Pull towards the "off" level, so a broken wire reads as parked, never as driving.
            button = Button(pin, pull_up=(on_level == "low"))
        self._b = button

    def car_on(self) -> bool:
        # gpiozero's Button is "pressed" when the pin is at its active level (low with pull_up).
        return bool(self._b.is_pressed)

    def close(self):
        try:
            self._b.close()
        except Exception:
            pass


class LiFePO4weredSense:
    """Input voltage of a LiFePO4wered/Pi+ HAT, via its command line tool (I2C, address 0x43).

    Spawning the tool every frame would waste CPU, so a reading is reused for ``every_s``.
    If the tool fails, the last answer stands (and "on" at first), so a glitch never parks."""

    def __init__(self, cli: str = "lifepo4wered-cli", every_s: float = 2.0, run=subprocess.run, clock=time.monotonic):
        self.cli, self.every_s, self.run, self.clock = cli, every_s, run, clock
        self._last_t, self._on = -1e9, True
        self.threshold_mv = self._get("VIN_THRESHOLD")
        if self.threshold_mv is None:
            raise RuntimeError(f"{cli} get VIN_THRESHOLD failed (tool installed? user in the i2c group?)")

    def _get(self, var: str) -> int | None:
        try:
            r = self.run([self.cli, "get", var], capture_output=True, text=True, timeout=5)
            return int(r.stdout.strip()) if r.returncode == 0 else None
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def car_on(self) -> bool:
        now = self.clock()
        if now - self._last_t >= self.every_s:
            self._last_t = now
            vin = self._get("VIN")
            if vin is not None:
                self._on = vin >= self.threshold_mv
        return self._on

    def close(self):
        pass


def open_sense(kind: str = "none", pin: int = -1, on_level: str = "low", workdir: str | None = None):
    if kind == "lifepo4wered":
        try:
            s = LiFePO4weredSense()
            log.info("car power from the LiFePO4wered/Pi+ input (on at >= %d mV)", s.threshold_mv)
            return s
        except Exception as e:
            log.warning("LiFePO4wered/Pi+ unavailable (%s); the device won't park itself", e)
            return NullSense()
    if kind != "gpio" or pin is None or pin < 0:
        return NullSense()
    try:
        s = GpioSense(pin, on_level, workdir)
        log.info("ignition sense on GPIO%d (car on = %s)", pin, on_level)
        return s
    except Exception as e:
        log.warning("ignition sense on GPIO%d unavailable (%s); the device won't park itself", pin, e)
        return NullSense()


class ParkWatch:
    """Debounces the sense input: parked only after the car has read 'off' for ``grace_s``."""

    def __init__(self, sense, grace_s: float = 20.0, clock=time.monotonic):
        self.sense, self.grace_s, self.clock = sense, grace_s, clock
        self._off_since: float | None = None

    def parked(self) -> bool:
        now = self.clock()
        if self.sense.car_on():
            self._off_since = None
            return False
        if self._off_since is None:
            self._off_since = now
            log.info("car power off; parking in %.0f s unless it comes back", self.grace_s)
        return now - self._off_since >= self.grace_s


def work_left(store) -> int:
    """Sightings still to send plus photos ready to send."""
    s = store.stats()
    return int(s.get("pending") or 0) + store.photos_ready()


def drain(syncer, store, sense, max_s: float, every_s: float = 10.0, clock=time.monotonic, sleep=time.sleep,
          on_sync=None) -> str:
    """Upload until nothing is left, time runs out, or the car comes back on.

    Returns "done", "timeout", "car_on" or "auth"."""
    deadline = clock() + max_s
    while True:
        if sense.car_on():
            return "car_on"
        if syncer is not None:
            try:
                out = syncer.sync_once()
            except Exception:  # keep trying until the deadline, as the drive-time loop does
                log.exception("parked sync cycle failed")
                out = {"via": None, "sent": 0, "results": {}, "error": "sync crashed (see journal)"}
            if on_sync:
                on_sync(out)
            if out.get("error") == "auth":
                return "auth"
            if out.get("sent") or out.get("photos"):
                log.info("parked upload: %s", {k: out[k] for k in ("via", "sent", "photos") if k in out})
        if work_left(store) == 0:
            return "done"
        if syncer is None or clock() + every_s > deadline:
            return "timeout"
        sleep(every_s)


def poweroff(run=subprocess.run) -> bool:
    """Ask systemd to power off (allowed for the alpr user by deploy/50-alpr-poweroff.rules)."""
    try:
        r = run(["systemctl", "poweroff"], capture_output=True, text=True, timeout=30)
    except Exception as e:
        log.error("poweroff failed: %s", e)
        return False
    if r.returncode != 0:
        log.error("poweroff refused (%s). Install deploy/50-alpr-poweroff.rules", (r.stderr or "").strip())
        return False
    return True
