from device.__main__ import gps_noise_verdict
from device.gps import GpsdGps
from device.gpsquiet import QuietWindow, wait_for_lock


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_quiet_at_start_then_after_lock_lost():
    c = Clock()
    q = QuietWindow(start_s=90, after_s=120, quiet_s=30, clock=c)
    assert q.due(False) == 90          # no lock at start: quiet straight away
    q.done()
    c.t = 60
    assert q.due(False) == 0           # not again until after_s has passed
    c.t = 120
    assert q.due(False) == 30
    q.done()
    c.t = 130
    assert q.due(True) == 0            # locked
    c.t = 200
    assert q.due(False) == 0           # lost 70 s ago
    c.t = 251
    assert q.due(False) == 30


def test_no_start_quiet_when_locked_from_the_start():
    c = Clock()
    q = QuietWindow(90, 120, 30, clock=c)
    assert q.due(True) == 0
    c.t = 10
    assert q.due(False) == 0


def test_zero_turns_it_off():
    c = Clock()
    q = QuietWindow(0, 0, 0, clock=c)
    assert q.due(False) == 0
    c.t = 1000
    assert q.due(False) == 0


def test_wait_for_lock():
    c = Clock()
    state = {"n": 0}

    def locked():
        state["n"] += 1
        return state["n"] >= 3

    def sleep(s):
        c.t += s
    assert wait_for_lock(locked, 10, sleep=sleep, clock=c)
    assert wait_for_lock(lambda: False, 2, sleep=sleep, clock=c) is False
    assert wait_for_lock(lambda: False, 100, stop=lambda: True, sleep=sleep, clock=c) is False


def test_gpsd_signal_strength():
    g = GpsdGps.__new__(GpsdGps)
    g.fix, g._hdop, g.sats_used, g.sats_in_view, g.snr_top4, g.reports, g.devices = None, None, None, None, None, 0, []
    g.feed('{"class":"SKY","satellites":[{"ss":34,"used":true},{"ss":28},{"ss":36},{"ss":27},{"ss":0},{"ss":13}]}')
    assert g.snr_top4 == 31.2 and g.sats_used == 1 and g.reports == 1


def _rows(off, on, rep_on=60):
    return [dict(phase="camera off", snr=off, used=6, reports=60),
            dict(phase="camera on", snr=on, used=0, reports=rep_on)]


def test_verdicts():
    assert "radio noise" in gps_noise_verdict(_rows(32, 20))
    assert "Pi working hard" in gps_noise_verdict(_rows(32, 31))
    assert "serial data" in gps_noise_verdict(_rows(32, 31, rep_on=5))
    assert "stopped early" in gps_noise_verdict(_rows(32, 20)[:1])
