"""Frame sources. Frames live in memory only; nothing here writes images to disk (the one
photos of each confirmed plate are made in ``consensus``/``photo`` and ``scene``).

Each source yields ``(t, frame, look)`` where ``t`` is seconds on the source's clock: wall
(monotonic) time for live cameras, the video timeline for files, so a 10-minute clip
can be processed faster than real time with consistent timestamps.

``look`` is the region of interest (``roi``) inside ``frame``, as a pixel rect (x, y, w, h): plates
are only looked for in there, one full-resolution part at a time (``optics.views``). ``frame`` also has
some picture above it (``photo_headroom``), so the photo of a plate near the top of ``look`` still
shows the car. With photos off, ``frame`` is exactly the region of interest; when whole pictures are
wanted (``wants_whole_picture``), it is everything the camera sees.
"""
from __future__ import annotations

import math
import time
from typing import Iterator


def roi_pixels(roi: list[float] | None, width: int, height: int, align: int = 2) -> tuple[int, int, int, int]:
    """ROI fractions [x, y, w, h] -> pixel rect (x, y, w, h), clamped to the frame and even-aligned."""
    if not roi:
        return 0, 0, width, height
    fx, fy, fw, fh = roi
    if not (0 <= fx < 1 and 0 <= fy < 1 and 0 < fw <= 1 and 0 < fh <= 1):
        raise ValueError(f"roi out of range: {roi}")
    x, y = int(fx * width) // align * align, int(fy * height) // align * align
    w = min(int(fw * width), width - x) // align * align
    h = min(int(fh * height), height - y) // align * align
    return x, y, w, h


def rotated_rect(rect: tuple[int, int, int, int], width: int, height: int,
                 rotation: int) -> tuple[int, int, int, int]:
    """Where a rect of the upright picture sits on the sensor of a camera mounted at ``rotation``."""
    if rotation not in (0, 180):
        raise ValueError(f"camera_rotation must be 0 or 180, not {rotation!r}")
    x, y, w, h = rect
    return (width - x - w, height - y - h, w, h) if rotation else rect


def wants_whole_picture(cfg) -> bool:
    """Does anything need everything the camera sees, not just the part plates are looked for in?"""
    return cfg.training_photo_every_s > 0 or (cfg.save_photos and cfg.scene_photos)


def capture_rects(cfg, width: int, height: int, align: int = 2):
    """(what to capture, the ROI inside it, the metering area inside it), pixel rects (x, y, w, h).

    The captured part is the ROI plus ``photo_headroom`` of the picture's height above it, for photos, or the
    whole picture if anything wants it.
    """
    x, y, w, h = roi_pixels(cfg.roi, width, height, align)
    extra = max(0.0, cfg.photo_headroom) * height if cfg.save_photos else 0
    left, top, right, bottom = x, max(0, y - int(extra) // align * align), x + w, y + h
    if wants_whole_picture(cfg):
        left, top, right, bottom = 0, 0, width, height
    # Brightness is measured on the road, not on a bright sky that would turn the gain down and
    # darken the plates. If the ROI has no such part (another lens), the whole ROI is measured.
    mx, my, mw, mh = roi_pixels(cfg.meter_area, width, height)
    x1, y1, x2, y2 = max(mx, x), max(my, y), min(mx + mw, x + w), min(my + mh, y + h)
    look = (x - left, y - top, w, h)
    meter = (x1 - left, y1 - top, x2 - x1, y2 - y1) if x2 - x1 >= 16 and y2 - y1 >= 16 else look
    return (left, top, right - left, bottom - top), look, meter


def cut(frame, rect: tuple[int, int, int, int]):
    """The part of ``frame`` inside ``rect`` (x, y, w, h). A view, no copy."""
    x, y, w, h = rect
    return frame[y:y + h, x:x + w]


class GainController:
    """Moves analogue gain to hold a target brightness, and the shutter only once gain has run out.

    Auto-exposure would lengthen the shutter in dim light and blur every plate; this trades
    noise for sharpness instead. In the dark, with gain at its maximum, more noise is no longer on offer
    and an underexposed plate can't be read at all, so there the shutter lengthens from ``shutter_us`` to at
    most ``night_shutter_us``. Steps are in log space and damped so it doesn't oscillate.
    """

    def __init__(self, target: float = 110.0, min_gain: float = 1.0, max_gain: float = 16.0,
                 damping: float = 0.5, deadband: float = 0.1, shutter_us: int = 1000, night_shutter_us: int = 0):
        self.target, self.min, self.max = target, min_gain, max_gain
        self.damping, self.deadband = damping, deadband
        self.base_shutter, self.night_shutter = shutter_us, night_shutter_us
        self._level = min(max(4.0, min_gain), max_gain)  # gain x how many times longer than shutter_us

    @property
    def _max_level(self) -> float:
        return self.max * max(1.0, self.night_shutter / self.base_shutter)

    @property
    def gain(self) -> float:
        return min(self._level, self.max)

    @property
    def shutter_us(self) -> int:
        return round(self.base_shutter * min(self._level, self._max_level) / self.gain)

    def update(self, mean_luma: float) -> float:
        ratio = self.target / max(mean_luma, 1.0)
        if abs(math.log(ratio)) > self.deadband:
            self._level = min(self._max_level, max(self.min, self._level * ratio ** self.damping))
        return self.gain

    @property
    def saturated(self) -> bool:
        """True when gain is maxed out: too dark for ``shutter_us`` (night without IR)."""
        return self.gain >= self.max


def mean_luma(frame) -> float:
    return float(frame[::16, ::16].mean())  # subsampled; colour average is close enough


def open_source(spec: str, cfg):
    """``picam`` | webcam index (``0``) | path to a video file."""
    if spec == "picam":
        return PiCameraSource(cfg)
    if spec.isdigit():
        return OpenCvSource(int(spec), cfg, live=True)
    return OpenCvSource(spec, cfg, live=False)


def _throttle(fps: float):
    period, last = (1.0 / fps if fps > 0 else 0.0), [0.0]

    def ok(now: float) -> bool:
        if now - last[0] >= period:
            last[0] = now
            return True
        return False
    return ok


class OpenCvSource:
    """Webcam or video file. Exposure can't be controlled here; ROI and frame-rate cap apply."""

    def __init__(self, src, cfg, live: bool):
        import cv2

        self.cv2, self.live, self.cfg = cv2, live, cfg
        self.gain = None
        self.cap = cv2.VideoCapture(src)
        if not self.cap.isOpened():
            raise RuntimeError(f"cannot open video source {src!r}")
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0

    def _cut(self, frame):
        h, w = frame.shape[:2]
        rect, look, _ = capture_rects(self.cfg, w, h)
        return cut(frame, rect), look

    def frames(self) -> Iterator[tuple[float, object, tuple[int, int, int, int]]]:
        if self.live:
            ok_to_run = _throttle(self.cfg.process_fps)
            while True:
                ok, frame = self.cap.read()
                if not ok:
                    return
                now = time.monotonic()
                if ok_to_run(now):
                    yield now, *self._cut(frame)
        else:
            # Files: sample at process_fps on the video's own timeline (default 5/s), so results
            # don't depend on how fast this machine is.
            fps = self.cfg.process_fps or 5.0
            step = max(1, round(self.fps / fps))
            i = 0
            while self.cap.grab():
                if i % step == 0:
                    ok, frame = self.cap.retrieve()
                    if ok:
                        yield i / self.fps, *self._cut(frame)
                i += 1

    has_focus = False

    def set_lens(self, dioptres: float) -> None:  # webcams/files: no lens to drive
        pass

    def tune(self, cfg) -> None:  # nor a shutter
        pass

    def close(self):
        self.cap.release()


class PiCameraSource:
    """Raspberry Pi camera via Picamera2, configured for reading plates from a moving car.

    * Full-resolution sensor mode; the ISP crops to the ROI plus the photo headroom above it
      (``ScalerCrop``), or the whole picture if ``wants_whole_picture``, and outputs it at native resolution, so no
      pixels are lost.
    * With ``camera_rotation`` 180 (the enclosure's mounting) the matching sensor area is cropped and
      every frame is turned upright here, so detection, OCR, zoom and photos all see it the right way up.
    * Fast shutter (``shutter_us``, default 1/1000 s); ``GainController`` raises analogue gain in dim
      light, and only when that runs out slows the shutter, to ``night_shutter_us`` at most.
    * Manual focus (Camera Module 3 autofocus is too slow to chase plates): starts at
      ``lens_position``; with ``focus_mode: speed`` the run loop moves it with ``set_lens``.
    * No frame-rate cap by default: the loop runs as fast as recognition allows, always on the
      newest frame.
    """

    def __init__(self, cfg):
        from picamera2 import Picamera2  # type: ignore
        from libcamera import Rectangle, controls  # type: ignore  # noqa: F401

        self.cfg = cfg
        self.cam = Picamera2()
        sw, sh = cfg.capture_size
        rect, self.look, self.meter = capture_rects(cfg, sw, sh, align=16)
        x, y, w, h = rotated_rect(rect, sw, sh, cfg.camera_rotation)
        self.out_size = (w, h)
        vc = self.cam.create_video_configuration(
            main={"size": (w, h), "format": "RGB888"},  # BGR byte order, as OpenCV/fast-alpr expect
            sensor={"output_size": (sw, sh)},
            buffer_count=3, queue=False)  # queue=False: always hand back the newest frame
        self.cam.configure(vc)
        self.gain = GainController(cfg.target_luma, 1.0, cfg.max_gain, shutter_us=cfg.shutter_us,
                                   night_shutter_us=cfg.night_shutter_us)
        ctrl = {"AeEnable": False, "ExposureTime": self.gain.shutter_us,
                "AnalogueGain": self.gain.gain, "ScalerCrop": (x, y, w, h),
                # Allow the sensor's fastest frame period in this mode; the shutter is short anyway.
                "FrameDurationLimits": (1, 1_000_000)}
        if cfg.lens_position is not None and "AfMode" in self.cam.camera_controls:
            ctrl.update({"AfMode": controls.AfModeEnum.Manual, "LensPosition": self._lens(cfg.lens_position)})
        self.cam.set_controls(ctrl)
        self.cam.start()

    @property
    def has_focus(self) -> bool:
        return self.cfg.lens_position is not None and "AfMode" in self.cam.camera_controls

    def _lens(self, dioptres: float) -> float:
        """What to ask of this camera's lens to focus at ``dioptres``: lenses differ (device/focus.py)."""
        return max(0.0, float(dioptres) + self.cfg.lens_offset)

    def set_lens(self, dioptres: float) -> None:
        """Move the focus lens (dioptres = 1 / metres). Takes effect within a frame or two."""
        if self.has_focus:
            self.cam.set_controls({"LensPosition": self._lens(dioptres)})

    def tune(self, cfg) -> None:
        """Take up a changed shutter and brightness (device/tuning.py). Focus goes through ``set_lens``."""
        self.gain.target = cfg.target_luma
        self.gain.base_shutter, self.gain.night_shutter = cfg.shutter_us, cfg.night_shutter_us
        self.cam.set_controls({"ExposureTime": self.gain.shutter_us})

    def frames(self) -> Iterator[tuple[float, object, tuple[int, int, int, int]]]:
        # Measured before the picture is turned.
        metered = rotated_rect(self.meter, *self.out_size, self.cfg.camera_rotation)
        ok_to_run = _throttle(self.cfg.process_fps)
        n = 0
        while True:
            frame = self.cam.capture_array("main")
            now = time.monotonic()
            n += 1
            if n % 5 == 0:  # adjust gain a few times a second
                self.cam.set_controls({"AnalogueGain": self.gain.update(mean_luma(cut(frame, metered))),
                                       "ExposureTime": self.gain.shutter_us})
            if ok_to_run(now):
                yield now, self.upright(frame), self.look

    def upright(self, frame):
        import cv2

        return cv2.rotate(frame, cv2.ROTATE_180) if self.cfg.camera_rotation else frame

    def close(self):
        self.cam.stop()
