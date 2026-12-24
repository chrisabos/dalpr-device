"""Full photos for police: the whole picture a plate was read in, one per saved plate.

The plate photo (``photo.py``) shows one vehicle. This is everything the camera saw at that moment, so
an agency that looked up a plate can see where the vehicle was and what was around it.

* Only the plate the photo belongs to is readable. Every other plate found in the picture, read or
  not, is blurred, and so is every face. When two cars in one picture are both saved, each gets its
  own copy with only its own plate sharp, so no search ever shows another car's plate.
* Blurring happens here, on the camera, before the photo is stored or sent. The picture waits for it
  in memory only. If either check can't run, there is no full photo (the sighting and plate photo stay).
* The picture is shrunk to ``scene_max_width`` first, and plates are looked for in that small picture:
  a plate too small to be found there is also too small to read.
* The work is done on a low-priority thread with its own one-core plate detector, so it takes little
  from reading plates. If it falls behind, the oldest waiting picture is dropped.

A plate or face the detectors miss stays visible.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from collections import deque
from dataclasses import dataclass

from . import faces
from .photo import context_box, encode_jpeg, plate_box_header, shrink

log = logging.getLogger("alpr.scene")

FIND_CONF = 0.15      # blur anything that might be a plate; reading uses detector_conf (0.4)
# On a tile of plain road the detector often answers with a box around nearly all of it, which would blur
# half the picture. A plate this large in a tile is also found, smaller, in the whole picture.
MAX_TILE_SHARE = 0.4
TILE = 640            # px; the detector shrinks each tile to its own input size (384)
TILE_OVERLAP = 100    # px, more than the width of any plate that isn't also found in the whole picture
MAX_WAITING = 24      # pictures of about 4 MB each
NICE = 5
MAX_BYTES = 1_000_000  # the server refuses more (SCENE_MAX_BYTES there)


class PlateCheckUnavailable(RuntimeError):
    """Other plates can't be looked for, so the full photo must not be kept."""


class Picture:
    """One camera frame, for the photos made from it after the frame itself is gone.

    ``boxes`` are all plates found in it, ``reads`` the box of each text read; both in frame pixels.
    """

    def __init__(self, frame, boxes, reads: dict[str, tuple], max_width: int = 0):
        self.height, self.width = frame.shape[:2]
        self.boxes, self.reads = list(boxes), dict(reads)
        self._frame, self._max_width = frame, max_width
        self.small = None

    def keep(self) -> None:
        """Copy the frame, shrunk. Does nothing if full photos are off (``max_width`` 0)."""
        if self.small is not None or self._frame is None or self._max_width <= 0:
            return
        small = shrink(self._frame, self._max_width)
        self.small = small.copy() if small is self._frame else small

    def release(self) -> None:
        """The camera reuses its buffers: let go of the frame."""
        self._frame = None

    def others(self, plate: str) -> list[tuple]:
        """Boxes of every plate found except ``plate``."""
        own = self.reads.get(plate)
        return [b for b in self.boxes if not same_plate(b, own)]

    def others_in_crop(self, plate: str, context: float) -> list[tuple]:
        """``others`` in the coordinates of ``plate``'s own vehicle crop (``photo.crop_vehicle``)."""
        r = context_box(self.reads.get(plate), self.width, self.height, context)
        if r is None:
            return []
        return [(b[0] - r[0], b[1] - r[1], b[2] - r[0], b[3] - r[1]) for b in self.others(plate)]


def same_plate(a, b) -> bool:
    """Is ``a`` a box around plate ``b``, or around a piece of it (cut by the edge of a tile)?"""
    if not a or not b:
        return False
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w > 0 and h > 0 and w * h >= 0.6 * (a[2] - a[0]) * (a[3] - a[1]):
        return True
    x, y = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    area_a, area_b = (a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])
    return b[0] <= x <= b[2] and b[1] <= y <= b[3] and max(area_a, area_b) <= 4 * min(area_a, area_b)


def tiles(width: int, height: int) -> list[tuple[int, int, int, int]]:
    """Overlapping parts (x1, y1, x2, y2) that cover a picture, and the whole picture for close-up plates."""
    def starts(length: int) -> list[int]:
        if length <= TILE:
            return [0]
        n = -(-(length - TILE_OVERLAP) // (TILE - TILE_OVERLAP))
        return [round(i * (length - TILE) / (n - 1)) for i in range(n)]

    parts = [(x, y, min(x + TILE, width), min(y + TILE, height)) for y in starts(height) for x in starts(width)]
    whole = (0, 0, width, height)
    return parts if parts == [whole] else [*parts, whole]


class PlateFinder:
    """Finds plates to blur: the reader's detector at a lower threshold, on one core."""

    def __init__(self, detector_model: str):
        self._model, self._detector, self._failed = detector_model, None, None

    def _load(self):
        if self._detector is None:
            import onnxruntime as ort
            from open_image_models import LicensePlateDetector

            opts = ort.SessionOptions()
            opts.intra_op_num_threads = opts.inter_op_num_threads = 1
            d = LicensePlateDetector(detection_model=self._model, conf_thresh=FIND_CONF, sess_options=opts,
                                     providers=["CPUExecutionProvider"])
            # The library logs a failed run and answers "no plates". Here that must stop the photo.
            run = d.model.run

            def checked(*a, **kw):
                try:
                    return run(*a, **kw)
                except Exception as e:
                    self._failed = e
                    raise
            d.model = _Session(checked)
            self._detector = d
        return self._detector

    def __call__(self, img) -> list[tuple[int, int, int, int]]:
        try:
            detector = self._load()
            self._failed = None
            out = []
            for x1, y1, x2, y2 in tiles(img.shape[1], img.shape[0]):
                for d in detector.predict(img[y1:y2, x1:x2]):
                    b = d.bounding_box
                    if (b.x2 - b.x1) * (b.y2 - b.y1) > MAX_TILE_SHARE * (x2 - x1) * (y2 - y1):
                        continue
                    out.append((b.x1 + x1, b.y1 + y1, b.x2 + x1, b.y2 + y1))
        except Exception as e:
            raise PlateCheckUnavailable(f"plate detector unavailable: {e}") from e
        if self._failed is not None:
            raise PlateCheckUnavailable(f"plate detection failed: {self._failed}")
        return out


class _Session:
    def __init__(self, run):
        self.run = run


def make_scene(picture: Picture, plate: str, find_plates, quality: int = 70) -> tuple[bytes | None, str | None, int, int]:
    """(jpeg, where the plate is, faces blurred, other plates blurred). Raises if a check can't run."""
    img, own = picture.small, picture.reads.get(plate)
    if img is None or own is None:
        return None, None, 0, 0
    img = img.copy()  # another car in the same picture may need it with its own plate sharp
    sx, sy = img.shape[1] / picture.width, img.shape[0] / picture.height

    def scaled(b):
        return b[0] * sx, b[1] * sy, b[2] * sx, b[3] * sy
    own = tuple(round(v) for v in scaled(own))
    others = [b for b in find_plates(img) if not same_plate(b, own)]
    found = len(others)
    for b in map(scaled, picture.others(plate)):  # seen at full size when the frame was read
        found += not any(same_plate(b, o) for o in others)
        others.append(b)
    # Faces first: a face check on a picture with blurred patches would still see every face.
    img, n_faces = faces.blur_faces(img, own)
    faces.obscure(img, others, own)
    return encode_jpeg(img, img.shape[1], quality, MAX_BYTES), plate_box_header(own, img), n_faces, found


@dataclass
class SceneCounters:
    made: int = 0
    dropped: int = 0          # the thread fell behind
    failed: int = 0           # a check couldn't run, or the photo couldn't be made
    faces_blurred: int = 0
    plates_blurred: int = 0


class SceneMaker:
    """Makes and queues full photos on a background thread."""

    def __init__(self, store, find_plates, quality: int = 70, max_waiting: int = MAX_WAITING):
        self.store, self.find_plates, self.quality, self.max_waiting = store, find_plates, quality, max_waiting
        self.counters = SceneCounters()
        self._jobs: deque = deque()
        self._cond = threading.Condition()
        self._busy = self._stop = False
        self._t = threading.Thread(target=self._run, name="scenes", daemon=True)
        self._t.start()

    def add(self, sighting_id: str, plate: str, picture: Picture) -> None:
        with self._cond:
            if len(self._jobs) >= self.max_waiting:
                self._jobs.popleft()
                self.counters.dropped += 1
            self._jobs.append((sighting_id, plate, picture))
            self._cond.notify_all()

    def _run(self) -> None:
        try:  # Linux: this thread only
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), NICE)
        except (AttributeError, OSError):
            pass
        while True:
            with self._cond:
                while not self._jobs and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                sid, plate, picture = self._jobs.popleft()
                self._busy = True
            try:
                jpeg, box, n_faces, n_plates = make_scene(picture, plate, self.find_plates, self.quality)
                if jpeg and self.store.add_scene(sid, jpeg, box):
                    self.counters.made += 1
                    self.counters.faces_blurred += n_faces
                    self.counters.plates_blurred += n_plates
            except (faces.FaceCheckUnavailable, PlateCheckUnavailable) as e:
                self.counters.failed += 1
                log.error("full photo not kept: %s", e)
            except Exception:
                self.counters.failed += 1
                log.exception("full photo failed")
            finally:
                picture = None
                with self._cond:
                    self._busy = False
                    self._cond.notify_all()

    def finish(self, timeout: float) -> bool:
        """Wait for the waiting pictures. False if some were left when the time ran out."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while self._jobs or self._busy:
                left = deadline - time.monotonic()
                if left <= 0:
                    return False
                self._cond.wait(left)
        return True

    def close(self) -> None:
        """Stop. Pictures still waiting are dropped: they were only ever in memory."""
        with self._cond:
            self.counters.dropped += len(self._jobs)
            self._jobs.clear()
            self._stop = True
            self._cond.notify_all()
        self._t.join(timeout=10)
