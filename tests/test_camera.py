import sys
import types

import numpy as np
import pytest

from device.capture import GainController, PiCameraSource, capture_rects, cut, mean_luma, roi_pixels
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


def test_capture_adds_headroom_above_the_roi_for_photos():
    cfg = Config(scene_photos=False)
    x, y, w, h = roi_pixels(cfg.roi, 4608, 2592, align=16)
    (cx, cy, cw, ch), look, _ = capture_rects(cfg, 4608, 2592, align=16)
    assert (cx, cw) == (x, w) and cy + ch == y + h      # same sides and bottom, taller at the top
    assert 240 <= y - cy <= 260 and cy % 16 == 0 and ch % 16 == 0
    assert look == (0, y - cy, w, h)                     # and what is read has not moved
    assert capture_rects(Config(save_photos=False), 4608, 2592, 16)[:2] == ((x, y, w, h), (0, 0, w, h))
    assert capture_rects(Config(roi=[0, 0.05, 1, 0.5], scene_photos=False), 1000, 1000)[:2] == ((0, 0, 1000, 550), (0, 50, 1000, 500))


@pytest.mark.parametrize("on", [Config(training_photo_every_s=60, scene_photos=False), Config(scene_photos=True)])
def test_whole_photos_capture_the_whole_picture_and_move_nothing_else(on):
    off = Config(scene_photos=False)
    (ox, oy, _, _), look0, meter0 = capture_rects(off, 4608, 2592, 16)
    rect, look, meter = capture_rects(on, 4608, 2592, 16)
    assert rect == (0, 0, 4608, 2592)
    for a, b in ((look0, look), (meter0, meter)):   # the same part of the scene is read and metered
        assert (a[0] + ox, a[1] + oy, *a[2:]) == b


@pytest.mark.parametrize("rotation", [180, 0])
def test_pi_camera_gives_the_whole_upright_picture_for_training(picam, monkeypatch, rotation):
    upright = np.random.default_rng(0).integers(0, 255, (320, 640, 3), np.uint8)
    monkeypatch.setattr(picam, "scene", upright[::-1, ::-1] if rotation else upright)
    cfg = Config(capture_size=[640, 320], camera_rotation=rotation, training_photo_every_s=60)
    _, frame, look = next(PiCameraSource(cfg).frames())
    x, y, w, h = roi_pixels(cfg.roi, 640, 320, align=16)
    assert (frame == upright).all() and (cut(frame, look) == upright[y:y + h, x:x + w]).all()


def test_cut_keeps_native_pixels():
    f = np.arange(100 * 200 * 3, dtype=np.uint32).reshape(100, 200, 3)
    c = cut(f, (50, 50, 100, 50))
    assert c.shape == (50, 100, 3) and (c[0, 0] == f[50, 50]).all()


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
    cfg = Config(capture_size=[640, 320], camera_rotation=rotation, scene_photos=False)
    _, frame, look = next(PiCameraSource(cfg).frames())
    x, y, w, h = roi_pixels(cfg.roi, 640, 320, align=16)
    assert (cut(frame, look) == upright[y:y + h, x:x + w]).all()
    top = y - look[1]
    assert top < y and (frame == upright[top:y + h, x:x + w]).all()   # plus the headroom above it


@pytest.mark.parametrize("rotation", [180, 0])
def test_bright_sky_does_not_darken_the_plates(picam, monkeypatch, rotation):
    cfg = Config(capture_size=[640, 320], camera_rotation=rotation)
    _, y, _, _ = roi_pixels(cfg.meter_area, 640, 320)
    upright = np.full((320, 640, 3), int(cfg.target_luma), np.uint8)
    upright[:y] = 255
    monkeypatch.setattr(picam, "scene", upright[::-1, ::-1] if rotation else upright)
    src = PiCameraSource(cfg)
    before, frames = src.gain.gain, src.frames()
    for _ in range(10):
        next(frames)
    assert src.gain.gain == before


def test_camera_is_upside_down_by_default_and_odd_angles_are_refused(picam):
    assert Config().camera_rotation == 180
    with pytest.raises(ValueError):
        PiCameraSource(Config(camera_rotation=90))


def test_the_shutter_slows_only_when_gain_has_run_out():
    g = GainController(target=110, max_gain=16, shutter_us=1000, night_shutter_us=4000)
    seen = []
    for _ in range(30):
        g.update(10)
        seen.append((g.gain, g.shutter_us))
    assert seen[-1] == (16, 4000)
    assert all(shutter == 1000 or gain == 16 for gain, shutter in seen)
    for _ in range(30):                     # and comes back first when it gets light
        g.update(250)
    assert g.gain == 1.0 and g.shutter_us == 1000


@pytest.mark.parametrize("night", [0, 500, 1000])
def test_night_shutter_off_or_shorter_changes_nothing(night):
    g = GainController(target=110, shutter_us=1000, night_shutter_us=night)
    for _ in range(30):
        g.update(5)
    assert g.gain == 16 and g.shutter_us == 1000


def test_camera_takes_up_the_night_shutter_and_a_changed_one(picam, monkeypatch):
    monkeypatch.setattr(picam, "scene", np.full((320, 640, 3), 4, np.uint8))
    cfg = Config(capture_size=[640, 320])
    src = PiCameraSource(cfg)
    assert src.cam.ctrl["ExposureTime"] == 1000
    frames = src.frames()
    for _ in range(60):
        next(frames)
    assert src.cam.ctrl["ExposureTime"] == 4000 and src.cam.ctrl["AnalogueGain"] == 16
    cfg.night_shutter_us = 0
    src.tune(cfg)
    assert src.cam.ctrl["ExposureTime"] == 1000
