"""GPS sources. All return the latest fix or None; callers decide if it is fresh enough.

* ``GpsdGps``        - reads gpsd's JSON stream (Pi default; gpsd + chrony also set the system clock).
* ``NmeaSerialGps``  - any NMEA receiver on a serial/USB port directly (laptops, or without gpsd),
                       e.g. a GY-GPS6MV2 (u-blox NEO-6M) on the Pi's GPIO UART (see ``uart_port``).
* ``SimulatedGps``   - replays a CSV route (lat,lon[,speed_mps]) for laptop runs and tests.
* ``StaticGps``      - fixed position (tests).
"""
from __future__ import annotations

import csv
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .geo import haversine_m

USB_GPS_PORT = "/dev/ttyACM0"   # VK-162 and other u-blox USB receivers


def uart_port(model_path: str = "/proc/device-tree/model") -> str:
    """Serial device for a GPS wired to GPIO14/15 (pins 8/10), e.g. a GY-GPS6MV2.

    Pi 5: the GPIO UART is ``/dev/ttyAMA0`` (needs ``dtparam=uart0=on``); ``/dev/serial0`` there
    points at the 3-pin debug connector instead. Pi 4 and older: ``/dev/serial0`` (the alias for
    whichever UART is on GPIO14/15 once ``enable_uart=1``).
    """
    try:
        model = Path(model_path).read_text(errors="ignore")
    except OSError:
        model = ""
    return "/dev/ttyAMA0" if "Raspberry Pi 5" in model else "/dev/serial0"


def resolve_port(name: str) -> str:
    """CLI shorthand: ``uart`` -> GPIO UART for this Pi, ``usb`` -> USB puck; anything else as given."""
    return {"uart": uart_port(), "usb": USB_GPS_PORT}.get(name, name)


@dataclass(frozen=True)
class Fix:
    lat: float
    lon: float
    at: float                 # time.monotonic() when received
    utc: datetime | None = None  # satellite UTC time of this fix (when the receiver gave one)
    hdop: float | None = None
    speed_mps: float | None = None

    def age(self) -> float:
        return time.monotonic() - self.at

    def utc_now(self) -> datetime | None:
        """Current UTC from satellite time: the fix's time plus time elapsed since it arrived."""
        return None if self.utc is None else self.utc + timedelta(seconds=self.age())


class GpsSource:
    def latest(self) -> Fix | None:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:
        pass


class StaticGps(GpsSource):
    def __init__(self, lat: float, lon: float, hdop: float = 1.0):
        self.lat, self.lon, self.hdop = lat, lon, hdop

    def latest(self) -> Fix:
        return Fix(self.lat, self.lon, time.monotonic(), datetime.now(timezone.utc), self.hdop)


class SimulatedGps(GpsSource):
    """Moves along a polyline at ``speed_mps`` (or per-point speed). Loops at the end.

    ``clock`` is injectable so tests and video replays can drive time explicitly.
    """

    def __init__(self, points: list[tuple[float, float]], speed_mps: float = 13.4, clock=time.monotonic):
        if not points:
            raise ValueError("route needs at least one point")
        self.points, self.speed, self.clock = points, speed_mps, clock
        self._t0 = clock()
        self._seg = [haversine_m(*a, *b) for a, b in zip(points, points[1:])]
        self._total = sum(self._seg)

    @classmethod
    def from_csv(cls, path: str | Path, speed_mps: float = 13.4, clock=time.monotonic) -> "SimulatedGps":
        pts = []
        with open(path) as f:
            for row in csv.reader(f):
                if not row or row[0].startswith("#") or row[0].strip().lower() == "lat":
                    continue
                pts.append((float(row[0]), float(row[1])))
        return cls(pts, speed_mps, clock)

    def position_at(self, elapsed_s: float) -> tuple[float, float]:
        if self._total == 0:
            return self.points[0]
        d = (elapsed_s * self.speed) % self._total
        for (a, b), seg in zip(zip(self.points, self.points[1:]), self._seg):
            if d <= seg:
                f = d / seg if seg else 0
                return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f
            d -= seg
        return self.points[-1]

    def latest(self) -> Fix:
        now = self.clock()
        lat, lon = self.position_at(now - self._t0)
        return Fix(lat, lon, time.monotonic(), datetime.now(timezone.utc), 1.0, self.speed)


def _nmea_to_deg(value: str, hemi: str) -> float | None:
    if not value:
        return None
    dot = value.index(".")
    deg = float(value[: dot - 2]) + float(value[dot - 2:]) / 60
    return -deg if hemi in ("S", "W") else deg


def _checksum_ok(line: str) -> bool:
    if "*" not in line:
        return False
    body, cs = line[1:].split("*", 1)
    calc = 0
    for ch in body:
        calc ^= ord(ch)
    try:
        return calc == int(cs[:2], 16)
    except ValueError:
        return False


class NmeaParser:
    """Minimal RMC/GGA parser (no dependency). Keeps the latest valid fix."""

    def __init__(self):
        self.fix: Fix | None = None
        self._hdop: float | None = None
        # receiver health, for ``gps-check``: lines seen, lines that parsed, satellites
        self.lines = 0
        self.valid = 0
        self.sats_used: int | None = None
        self.sats_in_view: int | None = None
        self._rmc_time = ""

    def feed(self, line: str) -> Fix | None:
        line = line.strip()
        if not line:
            return None
        self.lines += 1
        if not line.startswith("$") or not _checksum_ok(line):
            return None
        self.valid += 1
        parts = line.split("*")[0].split(",")
        kind = parts[0][3:]
        if kind == "GSV" and len(parts) > 3 and parts[3].isdigit():
            self.sats_in_view = int(parts[3])
        elif kind == "GGA" and len(parts) > 8:
            self._hdop = float(parts[8]) if parts[8] else None
            self.sats_used = int(parts[7]) if parts[7].isdigit() else None
            if parts[6] in ("", "0"):  # no fix
                return None
            # u-blox receivers send RMC before GGA in each epoch, so the fix just built from RMC
            # carries the previous epoch's HDOP (99.99 right after a cold start). Correct it.
            if self.fix is not None and parts[1] and parts[1] == self._rmc_time:
                from dataclasses import replace
                self.fix = replace(self.fix, hdop=self._hdop)
                return self.fix
        elif kind == "RMC" and len(parts) > 9:
            if parts[2] != "A":  # V = void
                return None
            lat, lon = _nmea_to_deg(parts[3], parts[4]), _nmea_to_deg(parts[5], parts[6])
            if lat is None or lon is None:
                return None
            utc = None
            if parts[1] and parts[9]:
                t, d = parts[1], parts[9]
                sec = float(t[4:])
                utc = datetime(2000 + int(d[4:6]), int(d[2:4]), int(d[0:2]), int(t[0:2]), int(t[2:4]),
                               int(sec), round((sec % 1) * 1e6), tzinfo=timezone.utc)
            speed = float(parts[7]) * 0.514444 if parts[7] else None
            self._rmc_time = parts[1]
            self.fix = Fix(lat, lon, time.monotonic(), utc, self._hdop, speed)
            return self.fix
        return None


class NmeaSerialGps(GpsSource):
    """Reads a serial NMEA stream on a background thread. Needs ``pyserial``."""

    def __init__(self, port: str = USB_GPS_PORT, baud: int = 9600):
        import serial  # type: ignore

        self.port, self.baud = resolve_port(port), baud
        self._serial = serial
        self._ser = serial.Serial(self.port, baud, timeout=1)
        self._parser = NmeaParser()
        self.bytes = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    @property
    def parser(self) -> NmeaParser:
        return self._parser

    def _run(self):
        while not self._stop.is_set():
            try:
                raw = self._ser.readline()
            except Exception:
                # unplugged USB puck or a UART hiccup: reopen instead of failing forever
                time.sleep(1)
                try:
                    self._ser.close()
                    self._ser = self._serial.Serial(self.port, self.baud, timeout=1)
                except Exception:
                    pass
                continue
            if raw:
                self.bytes += len(raw)
                self._parser.feed(raw.decode("ascii", "ignore"))

    def latest(self) -> Fix | None:
        return self._parser.fix

    def close(self) -> None:
        self._stop.set()
        self._ser.close()


class GpsdGps(GpsSource):
    """Reads TPV/SKY reports from gpsd (``localhost:2947``) on a background thread.

    On the Pi, gpsd owns the receiver and chrony takes time from gpsd, so the system clock is
    GPS-disciplined too. The device still timestamps sightings from each fix's own UTC time.
    """

    def __init__(self, host: str = "127.0.0.1", port: int = 2947):
        self.host, self.port = host, port
        self.fix: Fix | None = None
        self._hdop: float | None = None
        self.sats_used: int | None = None
        self.sats_in_view: int | None = None
        # Signal strength (dB-Hz) of the 4 strongest satellites in the last SKY report, and how many
        # SKY/TPV reports gpsd has sent. `gps-noise` compares these with the camera off and on.
        self.snr_top4: float | None = None
        self.reports = 0
        self.devices: list[str] = []
        self._stop = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def feed(self, line: str) -> Fix | None:
        """Parse one gpsd JSON line. Public so it can be tested without a socket."""
        import json
        try:
            msg = json.loads(line)
        except ValueError:
            return None
        cls = msg.get("class")
        if cls in ("SKY", "TPV"):
            self.reports = getattr(self, "reports", 0) + 1
        if cls == "DEVICES":
            self.devices = [d.get("path", "?") for d in msg.get("devices", [])]
        elif cls == "SKY":
            if msg.get("hdop") is not None:
                self._hdop = float(msg["hdop"])
            sats = msg.get("satellites")
            if isinstance(sats, list):
                self.sats_in_view = len(sats)
                self.sats_used = sum(1 for x in sats if x.get("used"))
                ss = sorted((float(x["ss"]) for x in sats if isinstance(x.get("ss"), (int, float))), reverse=True)
                self.snr_top4 = round(sum(ss[:4]) / len(ss[:4]), 1) if ss else 0.0
            else:
                self.sats_in_view = msg.get("nSat", getattr(self, "sats_in_view", None))
                self.sats_used = msg.get("uSat", getattr(self, "sats_used", None))
        elif cls == "TPV" and msg.get("mode", 0) >= 2 and "lat" in msg and "lon" in msg:
            utc = None
            if msg.get("time"):
                utc = datetime.fromisoformat(msg["time"].replace("Z", "+00:00"))
            self.fix = Fix(float(msg["lat"]), float(msg["lon"]), time.monotonic(), utc, self._hdop,
                           msg.get("speed"))
            return self.fix
        return None

    def _run(self):
        import socket
        while not self._stop.is_set():
            try:
                with socket.create_connection((self.host, self.port), timeout=5) as s:
                    s.sendall(b'?WATCH={"enable":true,"json":true};\n')
                    f = s.makefile("r", encoding="ascii", errors="ignore")
                    for line in f:
                        if self._stop.is_set():
                            return
                        self.feed(line)
            except OSError:
                time.sleep(2)

    def latest(self) -> Fix | None:
        return self.fix

    def close(self) -> None:
        self._stop.set()


class GpsClock:
    """UTC time corrected by GPS, for jobs that run with or without a current fix (purge, expiry).

    Remembers the offset between satellite time and the system clock at the last fix, so it
    stays right between fixes and even if the system clock is wrong (no RTC battery, no NTP).
    Before the first fix after boot it falls back to the system clock.
    """

    def __init__(self, gps: GpsSource, wall=time.time):
        self.gps, self.wall = gps, wall
        self.offset: float | None = None

    def now(self) -> float:
        fix = self.gps.latest()
        if fix is not None and fix.utc is not None:
            self.offset = fix.utc_now().timestamp() - self.wall()
        return self.wall() + (self.offset or 0.0)

    @property
    def synced(self) -> bool:
        return self.offset is not None


def diagnose(*, opened: bool = True, bytes_seen: int | None = None, lines: int = 0, valid: int = 0,
             sats_in_view: int | None = None, sats_used: int | None = None, fix: Fix | None = None,
             waited_s: float = 0.0, gpsd: bool = False, devices: list[str] | None = None) -> str:
    """One-line verdict plus the likeliest fix, for ``python -m device gps-check``."""
    if not opened:
        return ("cannot reach the receiver: " + ("is gpsd running? `sudo systemctl status gpsd`" if gpsd else
                "port missing or busy. GPIO UART: enable it with raspi-config (serial hardware on, login "
                "shell off) and reboot; Pi 5 uses /dev/ttyAMA0. Stop gpsd first if it owns the port."))
    if gpsd and devices is not None and not devices and fix is None:
        return ("gpsd has no receiver: set DEVICES in /etc/default/gpsd (/dev/ttyAMA0 on a Pi 5, "
                "/dev/serial0 on a Pi 4) and `sudo systemctl restart gpsd`")
    if not gpsd and not bytes_seen:
        return ("no data from the module: check VCC/GND, then swap TX/RX (module TX -> Pi pin 10, "
                "module RX -> Pi pin 8); make sure the serial login console is off")
    if not gpsd and valid == 0 and lines:
        return "data but no valid NMEA: wrong baud rate (NEO-6M default is 9600) or a serial console on the port"
    if fix is not None:
        hd = "?" if fix.hdop is None else f"{fix.hdop:.1f}"
        return f"OK: fix with {sats_used if sats_used is not None else '?'} satellites, HDOP {hd}"
    if not sats_in_view:
        return (f"receiver talks but sees no satellites after {waited_s:.0f} s: check the antenna's u.FL "
                "plug and give it open sky (a cold start can take 5-15 minutes)")
    return (f"no fix yet ({sats_in_view} satellites in view, {sats_used or 0} used): keep waiting with open "
            "sky; a cold start can take 5-15 minutes, later starts under a minute")
