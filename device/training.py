"""Training photos: one whole camera picture about once a minute, to teach our own plate finder and reader.

Off unless the camera's owner turns it on (``dalpr training-photos on``, or ``training_photo_every_s``
in config.json). They are not plate reads: no plate text, time or position goes with them, and the server
keeps them apart from sightings.

* Taken only while plates may be read (so never in or near a blocked state), with a GPS lock, and only
  if the car has moved since the last one, so a parked car doesn't send the same view all night. Never because
  a plate was seen: that would hide the plates the finder misses.
* Full resolution, as a plate 50 m away is only about 20 px wide. Faces are blurred in memory before anything is
  saved (``faces.py``). No face check, no photo.
* The plate finder is run on every view of the same picture, and what it found goes along. Once somebody has
  marked the plates that are really there, that shows how many it misses. So do day or night, gain, shutter and
  focus, and a random number per start, so photos of one drive, which look alike, can be kept together.
* Waits in the queue database until uploaded over HTTPS, then is deleted here. At most
  ``training_photos_max_queued`` wait; when full, the oldest goes.

The work runs on its own thread, so plate reading doesn't stop for it.
"""
from __future__ import annotations

import json
import logging
import math
import threading
import time
import uuid

from .capture import cut
from .metrics import MOVING_MPS
from .optics import views
from .photo import cut_off, encode_jpeg, shrink

log = logging.getLogger("alpr.training")


class TrainingPhotos:
    def __init__(self, cfg, store, recognizer=None, mono=time.monotonic, clock=time.time):
        """``recognizer.find`` looks for plates in a picture (``recognizer.py``).
        ``clock`` gives UTC seconds; it only decides when an unsent photo is too old to keep."""
        self.cfg, self.store, self.mono, self.clock = cfg, store, mono, clock
        self.find = getattr(recognizer, "find", None)
        self.drive = str(uuid.uuid4())
        self.saved = 0
        self.no_face_check = 0
        self._last = float("-inf")
        self._moved = False
        self._thread: threading.Thread | None = None

    def tick(self, picture, look, fix, state: str | None, **about) -> bool:
        """Call for each picture that may be read. True if a photo was started from this one.

        ``look`` is where plates are looked for in it. ``about``: light, gain, shutter_us, focus_m, where known.
        """
        every = self.cfg.training_photo_every_s
        if every <= 0 or picture is None or not state or not self._locked(fix):
            return False
        if fix.speed_mps is not None and fix.speed_mps >= MOVING_MPS:
            self._moved = True
        now = self.mono()
        if not self._moved or now - self._last < every or (self._thread and self._thread.is_alive()):
            return False
        self._last, self._moved = now, False
        self._thread = threading.Thread(target=self._keep, args=(picture, look, state, about), name="training-photo", daemon=True)
        self._thread.start()
        return True

    def _locked(self, fix) -> bool:
        return (fix is not None and fix.age() <= self.cfg.max_fix_age_s
                and (fix.hdop is None or fix.hdop <= self.cfg.max_hdop))

    def _finds(self, picture, look) -> dict | None:
        """The plates the finder sees in ``picture``, looking the way the run loop does (without zoom), as
        fractions of the picture. None if it couldn't run, which is not the same as finding nothing."""
        if self.find is None:
            return None
        h, w = picture.shape[:2]
        boxes = []
        try:
            for name, view in dict(views(self.cfg, look, 1.0)).items():
                x, y = view[:2]
                for b, conf in self.find(cut(picture, view)):
                    b = (b[0] + x, b[1] + y, b[2] + x, b[3] + y)
                    if not cut_off(b, view):
                        boxes.append({"box": [round(float(v), 5) for v in (b[0] / w, b[1] / h, b[2] / w, b[3] / h)],
                                      "conf": round(conf, 3), "view": name})
        except Exception:
            log.exception("could not look for plates in the training photo")
            return None
        return {"model": self.cfg.detector_model, "boxes": boxes}

    def _keep(self, picture, look, state: str, about: dict) -> None:
        from .faces import FaceCheckUnavailable, blur_faces
        try:
            finds = self._finds(picture, look)
            img = shrink(picture, self.cfg.training_photo_max_width)
            h, w = img.shape[:2]
            plates = [(int(x1 * w), int(y1 * h), math.ceil(x2 * w), math.ceil(y2 * h))
                      for x1, y1, x2, y2 in (b["box"] for b in (finds or {"boxes": []})["boxes"])]
            img, _ = blur_faces(img.copy() if img is picture else img, plates)
            jpeg = encode_jpeg(img, self.cfg.training_photo_max_width, self.cfg.training_photo_jpeg_quality,
                               self.cfg.training_photo_max_bytes)
            if jpeg:
                info = {k: v for k, v in about.items() if v is not None and v != float("inf")}
                info |= {"drive": self.drive, "finds": finds}
                self.store.add_training_photo(jpeg, state, self.clock(), self.cfg.training_photos_max_queued,
                                              json.dumps(info))
                self.saved += 1
                log.info("training photo saved (%d KB)", len(jpeg) // 1024)
        except FaceCheckUnavailable as e:
            self.no_face_check += 1
            log.error("training photo not kept: %s", e)
        except Exception:  # never let a training photo stop plate reading
            log.exception("training photo failed")

    def wait(self, timeout: float = 10.0) -> None:
        """Let a photo in progress finish (when the run stops)."""
        if self._thread:
            self._thread.join(timeout)
