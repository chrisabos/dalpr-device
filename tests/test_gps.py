from functools import reduce

from device.gps import NmeaParser, SimulatedGps
from device.geo import haversine_m


def nmea(body):
    cs = reduce(lambda a, c: a ^ ord(c), body, 0)
    return f"${body}*{cs:02X}"


def test_parses_rmc_and_gga():
    p = NmeaParser()
    assert p.feed(nmea("GPGGA,123519,3016.032,N,09744.586,W,1,08,0.9,150.0,M,,M,,")) is None
    f = p.feed(nmea("GPRMC,123519,A,3016.032,N,09744.586,W,22.4,084.4,011226,,,A"))
    assert abs(f.lat - 30.2672) < 1e-3 and abs(f.lon + 97.7431) < 1e-3
    assert f.hdop == 0.9 and f.utc.isoformat() == "2026-12-01T12:35:19+00:00"
    assert abs(f.speed_mps - 11.52) < 0.01


def test_rejects_void_fix_and_bad_checksum():
    p = NmeaParser()
    assert p.feed(nmea("GPRMC,123519,V,,,,,,,011226,,,N")) is None
    assert p.feed("$GPRMC,123519,A,3016.032,N,09744.586,W,22.4,084.4,011226,,,A*00") is None
    assert p.fix is None


def test_simulated_route_moves_at_speed():
    t = {"v": 0.0}
    g = SimulatedGps([(30.0, -97.0), (30.1, -97.0)], speed_mps=10, clock=lambda: t["v"])
    a = g.latest()
    t["v"] = 100
    b = g.latest()
    assert abs(haversine_m(a.lat, a.lon, b.lat, b.lon) - 1000) < 5


def test_rmc_keeps_fractional_seconds():
    p = NmeaParser()
    f = p.feed(nmea("GPRMC,153000.25,A,3016.032,N,09744.586,W,0.0,0.0,011226,,,A"))
    assert f.utc.isoformat() == "2026-12-01T15:30:00.250000+00:00"


def test_gpsd_tpv_and_sky():
    from device.gps import GpsdGps
    g = GpsdGps.__new__(GpsdGps)  # parse only, no socket thread
    g.fix, g._hdop = None, None
    assert g.feed('{"class":"TPV","mode":1}') is None  # no fix
    g.feed('{"class":"SKY","hdop":0.8}')
    f = g.feed('{"class":"TPV","mode":3,"time":"2026-12-01T15:30:00.500Z","lat":30.2672,"lon":-97.7431,"speed":12.0}')
    assert f.hdop == 0.8 and f.utc.isoformat() == "2026-12-01T15:30:00.500000+00:00"
    assert g.feed("not json") is None


def test_gps_clock_corrects_wrong_system_clock_and_holds_offset():
    import time
    from datetime import datetime, timezone

    from device.gps import Fix, GpsClock, GpsSource

    real = datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc).timestamp()
    wall = {"t": real - 30 * 86400}  # system clock 30 days behind (stale clock, no RTC battery)

    class Src(GpsSource):
        fix = None

        def latest(self):
            return self.fix
    src = Src()
    clock = GpsClock(src, wall=lambda: wall["t"])
    assert not clock.synced and clock.now() == wall["t"]  # before first fix: system clock
    src.fix = Fix(30, -97, time.monotonic(), datetime.fromtimestamp(real, timezone.utc), 1)
    assert abs(clock.now() - real) < 0.1 and clock.synced
    src.fix = None            # fix lost (tunnel, garage)
    wall["t"] += 60
    assert abs(clock.now() - (real + 60)) < 0.1  # still GPS-corrected


def test_purge_and_expiry_use_gps_time():
    from datetime import datetime, timedelta, timezone

    from device.store import Store
    from device.sync import Syncer

    class FixedClock:
        def __init__(self, t):
            self.t = t

        def now(self):
            return self.t
    s = Store(":memory:")
    seen = datetime(2026, 11, 1, tzinfo=timezone.utc)
    s.add("ABC123", 0.9, seen, 30, -97, "TX")
    # GPS says it's 5 days later: past the backend's 3-day limit, so it isn't sent.
    from tests.test_sync import Fake
    up = Fake()
    out = Syncer(s, [up], clock=FixedClock((seen + timedelta(days=5)).timestamp())).sync_once()
    assert up.calls == [] and out["sent"] == 0 and s.stats()["expired"] == 1
    assert s.purge(now=(seen + timedelta(days=22)).timestamp()) == 1


# --- GY-GPS6MV2 (u-blox NEO-6M) on the Pi's GPIO UART -------------------------------------

def test_uart_port_picks_the_gpio_uart_for_each_pi(tmp_path):
    from device.gps import resolve_port, uart_port
    m = tmp_path / "model"
    m.write_bytes(b"Raspberry Pi 5 Model B Rev 1.0\x00")
    assert uart_port(str(m)) == "/dev/ttyAMA0"      # serial0 is the debug connector on a Pi 5
    m.write_bytes(b"Raspberry Pi 4 Model B Rev 1.5\x00")
    assert uart_port(str(m)) == "/dev/serial0"
    assert uart_port(str(tmp_path / "missing")) == "/dev/serial0"
    assert resolve_port("usb") == "/dev/ttyACM0" and resolve_port("/dev/ttyUSB0") == "/dev/ttyUSB0"


# What a NEO-6M sends at 9600 baud: before a fix (cold start), then with one.
COLD = ["GPRMC,,V,,,,,,,,,,N", "GPVTG,,,,,,,,,N", "GPGGA,,,,,,0,00,99.99,,,,,,",
        "GPGSA,A,1,,,,,,,,,,,,,99.99,99.99,99.99", "GPGSV,1,1,03,05,,,22,13,,,18,15,,,25", "GPGLL,,,,,,V,N"]
FIXED = ["GPRMC,153000.00,A,3016.03200,N,09744.58600,W,0.020,,011226,,,A",
         "GPGGA,153000.00,3016.03200,N,09744.58600,W,1,07,1.21,150.0,M,-23.0,M,,",
         "GPGSV,3,1,11,05,45,120,32,13,60,300,35,15,20,045,28,18,10,190,20"]


def test_parser_tracks_satellites_through_a_cold_start():
    p = NmeaParser()
    for body in COLD:
        assert p.feed(nmea(body)) is None
    assert p.fix is None and p.sats_in_view == 3 and p.sats_used == 0 and p.valid == len(COLD)
    for body in FIXED:
        p.feed(nmea(body))
    assert p.fix and p.sats_used == 7 and p.sats_in_view == 11 and p.fix.hdop == 1.21
    assert p.fix.utc.isoformat() == "2026-12-01T15:30:00+00:00"
    p.feed("garbage \xff\xfe")          # wrong baud looks like this
    assert p.lines == len(COLD) + len(FIXED) + 1 and p.valid == len(COLD) + len(FIXED)


class FakeSerialModule:
    """Stands in for pyserial: each Serial() replays ``script`` then returns b'' (timeout)."""

    def __init__(self, script, fail_first_read=False):
        self.script, self.opened, self.fail = list(script), [], fail_first_read
        mod = self

        class Serial:
            def __init__(self, port, baud, timeout=1):
                mod.opened.append((port, baud))

            def readline(self):
                import time
                if mod.fail:
                    mod.fail = False
                    raise OSError("device reports readiness to read but returned no data")
                if mod.script:
                    return mod.script.pop(0)
                time.sleep(0.01)
                return b""

            def close(self):
                pass
        self.Serial = Serial


def _wait(cond, t=3.0):
    import time
    end = time.monotonic() + t
    while not cond() and time.monotonic() < end:
        time.sleep(0.01)
    return cond()


def test_serial_reader_gets_a_fix_and_reopens_after_an_error(monkeypatch):
    import sys

    from device.gps import NmeaSerialGps
    fake = FakeSerialModule([(nmea(b) + "\r\n").encode() for b in COLD + FIXED], fail_first_read=True)
    monkeypatch.setitem(sys.modules, "serial", fake)
    g = NmeaSerialGps("/dev/ttyAMA0", 9600)
    try:
        assert _wait(lambda: g.latest() is not None)
        assert fake.opened[0] == ("/dev/ttyAMA0", 9600) and len(fake.opened) == 2   # reopened once
        assert g.bytes > 0 and g.parser.sats_used == 7
    finally:
        g.close()


def test_diagnose_points_at_the_likely_problem():
    import time

    from device.gps import Fix, diagnose
    assert "swap TX/RX" in diagnose(bytes_seen=0)
    assert "baud" in diagnose(bytes_seen=500, lines=20, valid=0)
    assert "u.FL" in diagnose(bytes_seen=500, lines=20, valid=20, sats_in_view=0, waited_s=300)
    assert "3 satellites in view" in diagnose(bytes_seen=500, lines=20, valid=20, sats_in_view=3, sats_used=0)
    assert diagnose(bytes_seen=1, lines=1, valid=1, sats_used=7,
                    fix=Fix(30, -97, time.monotonic(), None, 1.2)).startswith("OK")
    assert "raspi-config" in diagnose(opened=False)
    assert "DEVICES" in diagnose(gpsd=True, devices=[])


def test_gps_check_command_reports_a_fix(monkeypatch, capsys):
    import sys

    from device.__main__ import main
    fake = FakeSerialModule([(nmea(b) + "\r\n").encode() for b in COLD + FIXED])
    monkeypatch.setitem(sys.modules, "serial", fake)
    assert main(["gps-check", "--gps", "/dev/ttyAMA0", "--every", "0.2", "--seconds", "5"]) == 0
    out = capsys.readouterr().out
    assert '"fix": true' in out and "OK: fix with 7 satellites" in out and "lat" not in out


def test_gps_check_explains_a_missing_port(monkeypatch, capsys):
    import sys

    from device.__main__ import main

    class NoPort:
        class Serial:
            def __init__(self, *a, **k):
                raise OSError("could not open port /dev/ttyAMA0")
    monkeypatch.setitem(sys.modules, "serial", NoPort)
    assert main(["gps-check", "--gps", "/dev/ttyAMA0"]) == 1
    assert "raspi-config" in capsys.readouterr().out
