from device.__main__ import gps_noise_verdict
from device.gps import GpsdGps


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
