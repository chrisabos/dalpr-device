"""Training photos: one whole camera picture about once a minute, to teach our own plate finder and reader.

Off unless the camera's owner turns it on (``dalpr training-photos on``, or ``training_photo_every_s``
in config.json). They are not plate reads: no plate, time or position goes with them, and the server
keeps them apart from sightings.

* Taken only while plates may be read (so never in or near a blocked state), with a GPS lock, and only
  if the car has moved since the last one, so a parked car doesn't send the same view all night.
* Shrunk to ``training_photo_max_width`` and face-blurred in memory before anything is saved
  (``faces.py``). No face check, no photo.
* Waits in the queue database until uploaded over HTTPS, then is deleted here. At most
  ``training_photos_max_queued`` wait; when full, the oldest goes.

The work runs on its own thread, so plate reading doesn't stop for it.
"""
from __future__ import annotations

import logging
import threading
import time

from .metrics import MOVING_MPS

log = logging.getLogger("alpr.training")


class TrainingPhotos:
    def __init__(self, cfg, store, mono=time.monotonic, clock=time.time):
        """``clock`` gives UTC seconds; it only decides when an unsent photo is too old to keep."""
        self.cfg, self.store, self.mono, self.clock = cfg, store, mono, clock
        self.saved = 0
        self.no_face_check = 0
        self._last = float("-inf")
        self._moved = False
        self._thread: threading.Thread | None = None

    def tick(self, picture, fix, state: str | None) -> bool:
        """Call for each picture that may be read. True if a photo was started from this one."""
        every = self.cfg.training_photo_every_s
        if every <= 0 or picture is None or not state or not self._locked(fix):
            return False
        if fix.speed_mps is not None and fix.speed_mps >= MOVING_MPS:
            self._moved = True
        now = self.mono()
        if not self._moved or now - self._last < every or (self._thread and self._thread.is_alive()):
            return False
        self._last, self._moved = now, False
        self._thread = threading.Thread(target=self._keep, args=(picture, state), name="training-photo", daemon=True)
        self._thread.start()
        return True

    def _locked(self, fix) -> bool:
        return (fix is not None and fix.age() <= self.cfg.max_fix_age_s
                and (fix.hdop is None or fix.hdop <= self.cfg.max_hdop))

    def _keep(self, picture, state: str) -> None:
        from .faces import FaceCheckUnavailable, blur_faces
        from .photo import encode_jpeg, shrink
        try:
            img = shrink(picture, self.cfg.training_photo_max_width)
            img, _ = blur_faces(img.copy() if img is picture else img)
            jpeg = encode_jpeg(img, self.cfg.training_photo_max_width, self.cfg.training_photo_jpeg_quality)
            if jpeg:
                self.store.add_training_photo(jpeg, state, self.clock(), self.cfg.training_photos_max_queued)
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
