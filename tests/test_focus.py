import json
import sys
import types

import numpy as np
import pytest

from device.capture import PiCameraSource
from device.config import Config
from device.focus import check, judge, save_offset


class LensCamera:
    """Faces a wall 10 m away; sharpest ``off`` dioptres above where the lens should be for that."""
    off = 0.0

    def __init__(self):
        self.camera_controls, self.ctrl = {"AfMode": 1, "LensPosition": 1}, {}
        self.scene = (np.random.default_rng(1).integers(0, 2, (40, 80), np.uint8) * 160 + 40).repeat(8, 0).repeat(8, 1)

    def create_video_configuration(self, **kw):
        return kw

    def configure(self, vc):
        pass

    def set_controls(self, c):
        self.ctrl.update(c)

    def start(self):
        pass

    def stop(self):
        pass

    def capture_array(self, _name):
        import cv2
        x, y, w, h = self.ctrl["ScalerCrop"]
        blur = 9 * abs(self.ctrl["LensPosition"] - self.off - 0.1)
        return cv2.GaussianBlur(cv2.merge([self.scene] * 3), (0, 0), 0.3 + blur / 2)[y:y + h, x:x + w]


@pytest.fixture
def camera(monkeypatch):
    pytest.importorskip("cv2")
    monkeypatch.setitem(sys.modules, "picamera2", types.SimpleNamespace(Picamera2=LensCamera))
    af = types.SimpleNamespace(AfModeEnum=types.SimpleNamespace(Manual=0))
    monkeypatch.setitem(sys.modules, "libcamera", types.SimpleNamespace(Rectangle=None, controls=af))
    return lambda **kw: PiCameraSource(Config(capture_size=[640, 320], **kw))


@pytest.mark.parametrize("off", [0.0, 0.3, 0.7])
def test_finds_how_far_the_lens_is_off(camera, monkeypatch, off):
    monkeypatch.setattr(LensCamera, "off", off)
    r = check(camera(lens_offset=0.2), 10.0, sleep=lambda s: None)   # an earlier correction doesn't matter
    assert r.offset == pytest.approx(off, abs=0.04)
    assert ("fine" in r.text) == (off == 0)


def test_offset_corrects_every_focus_position(camera):
    src = camera(lens_offset=0.3)
    assert src.cam.ctrl["LensPosition"] == pytest.approx(0.41)
    src.set_lens(0.08)
    assert src.cam.ctrl["LensPosition"] == pytest.approx(0.38)
    src.cfg.lens_offset = -0.5
    src.set_lens(0.08)
    assert src.cam.ctrl["LensPosition"] == 0        # the lens can't go past its far end


def test_no_answer_without_detail_or_a_peak():
    assert judge([(0, 1.0), (0.06, 1.1), (0.12, 1.0)], 10).offset is None
    assert judge([(0, 1.0), (0.06, 2.0), (0.12, 3.0)], 10).offset is None
    assert "far end" in judge([(0, 3.0), (0.06, 2.0), (0.12, 1.0)], 3).text


def test_saving_keeps_the_rest_of_the_config(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"device_id": "x"}))
    save_offset(p, 0.31)
    assert json.loads(p.read_text()) == {"device_id": "x", "lens_offset": 0.31}
    assert Config.load(p).lens_offset == 0.31
