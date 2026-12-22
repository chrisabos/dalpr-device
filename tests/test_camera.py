import sys
import types

import numpy as np
import pytest

from device.capture import GainController, PiCameraSource, crop, mean_luma, roi_pixels
from device.config import Config


def test_roi_pixels_full_res_default():
    assert roi_pixels([0.2, 0.3, 0.6, 0.45], 4608, 2592) == (920, 776, 2764, 1166)
    assert roi_pixels(None, 640, 480) == (0, 0, 640, 480)
    x, y, w, h = roi_pixels([0.5, 0.5, 0.9, 0.9], 1000, 1000, align=16)  # clamped, aligned
    assert x + w <= 1000 and y + h <= 1000 and w % 16 == 0 and x % 16 == 0


@pytest.mark.parametrize("bad", [[-0.1, 0, 1, 1], [0, 0, 0, 1], [0, 0, 1.2, 1], [1, 0, 0.5, 0.5]])
def test_roi_validation(bad):
    with pytest.raises(ValueError):
        roi_pixels(bad, 100, 100)


def test_crop_keeps_native_pixels():
    f = np.arange(100 * 200 * 3, dtype=np.uint32).reshape(100, 200, 3)
    c = crop(f, [0.25, 0.5, 0.5, 0.5])
    assert c.shape == (50, 100, 3) and (c[0, 0] == f[50, 50]).all()
    assert crop(f, None) is f


def test_gain_rises_in_dim_light_and_caps():
    g = GainController(target=110, max_gain=16)
    for _ in range(30):
        g.update(10)  # dusk
    assert g.gain == 16 and g.saturated


def test_gain_falls_in_bright_light_to_floor():
    g = GainController(target=110, max_gain=16)
    for _ in range(30):
        g.update(250)
    assert g.gain == 1.0 and not g.saturated


def test_gain_steady_near_target():
    g = GainController(target=110)
    before = g.gain
    assert g.update(105) == before  # inside deadband: no hunting


def test_mean_luma():
    assert mean_luma(np.full((64, 64, 3), 77, np.uint8)) == 77


class FakePicamera2:
    """A sensor whose picture is ``scene`` (as the sensor sees it); honours ScalerCrop."""
    scene = None

    def __init__(self):
        self.camera_controls = {}
        self.ctrl = {}

    def create_video_configuration(self, **kw):
        return kw

    def configure(self, vc):
        self.size = vc["main"]["size"]

    def set_controls(self, c):
        self.ctrl.update(c)

    def start(self):
        pass

    def capture_array(self, _name):
        x, y, w, h = self.ctrl["ScalerCrop"]
        assert (w, h) == self.size
        return self.scene[y:y + h, x:x + w]


@pytest.fixture
def picam(monkeypatch):
    pytest.importorskip("cv2")
    monkeypatch.setitem(sys.modules, "picamera2", types.SimpleNamespace(Picamera2=FakePicamera2))
    monkeypatch.setitem(sys.modules, "libcamera", types.SimpleNamespace(Rectangle=None, controls=None))
    return FakePicamera2


@pytest.mark.parametrize("rotation", [180, 0])
def test_pi_camera_frames_are_the_upright_roi(picam, monkeypatch, rotation):
    upright = np.random.default_rng(0).integers(0, 255, (320, 640, 3), np.uint8)
    monkeypatch.setattr(picam, "scene", upright[::-1, ::-1] if rotation else upright)
    cfg = Config(capture_size=[640, 320], camera_rotation=rotation)
    _, frame = next(PiCameraSource(cfg).frames())
    x, y, w, h = roi_pixels(cfg.roi, 640, 320, align=16)
    assert (frame == upright[y:y + h, x:x + w]).all()


def test_camera_is_upside_down_by_default_and_odd_angles_are_refused(picam):
    assert Config().camera_rotation == 180
    with pytest.raises(ValueError):
        PiCameraSource(Config(camera_rotation=90))
