"""Face blurring for plate photos: no recognisable face is ever saved, queued or uploaded.

A plate photo is a crop of the vehicle around the plate (``photo.py``), but a pedestrian, a cyclist
or a passenger looking back can still be in it. Before a photo is encoded, every face found in it
is pixelated and blurred, and the plate itself is left sharp so a buyer can still check the read.

* Detector: YuNet (``data/face_detection_yunet_2023mar.onnx``, MIT license, see
  ``data/YUNET_LICENSE.txt``), run through OpenCV's built-in ``cv2.FaceDetectorYN``. About 230 KB,
  no extra Python packages, a few milliseconds per photo on a Raspberry Pi 4/5.
* Tuned to over-blur: a low score threshold, small images are enlarged before detection so distant
  faces are found, and each face box is widened before it is blurred. A false alarm only blurs a
  patch of car; a miss would keep a face.
* Irreversible: the face is pixelated to a handful of blocks and then blurred, so it can't be
  sharpened back.
* The plate is protected: its box is copied back after blurring, so a false alarm on the plate
  can't make the photo useless.
* Fail closed: if the detector can't be loaded or fails, ``blur_faces`` raises
  ``FaceCheckUnavailable`` and the caller keeps the text sighting but no photo.

The same code runs again on the server when a photo arrives (``app/faces.py`` in the backend), as a
safety net for photos from older devices or modified clients.
"""
from __future__ import annotations

import threading
from pathlib import Path

MODEL = Path(__file__).parent / "data" / "face_detection_yunet_2023mar.onnx"

SCORE_THRESHOLD = 0.5     # YuNet's own default is 0.9; lower = blur more, miss less
NMS_THRESHOLD = 0.3
MIN_DETECT_WIDTH = 960    # enlarge smaller images to this width before detecting (finds small faces)
MAX_UPSCALE = 3.0
MAX_DETECT_WIDTH = 2304   # shrink wider pictures to this: at 4608 px the detector needs 1 GB of memory, and at
                          # this width it still finds faces about 20 px wide in the full-size picture
FACE_MARGIN = 0.35        # widen each face box by this fraction on every side before blurring
PLATE_MARGIN = 0.08       # keep a little border around the plate sharp too


class FaceCheckUnavailable(RuntimeError):
    """The face detector could not run, so the photo must not be kept."""


# One detector per thread: its input size is set per call, and the camera loop must not wait for the
# low-priority thread that makes full photos (scene.py).
_local = threading.local()


def _get_detector():
    detector = getattr(_local, "detector", None)
    if detector is None:
        try:
            import cv2
            if not MODEL.is_file():
                raise FileNotFoundError(MODEL)
            detector = cv2.FaceDetectorYN.create(str(MODEL), "", (320, 320),
                                                 SCORE_THRESHOLD, NMS_THRESHOLD, 5000)
        except Exception as e:  # missing model, old OpenCV without FaceDetectorYN, bad file
            raise FaceCheckUnavailable(f"face detector unavailable: {e}") from e
        _local.detector = detector
    return detector


def available() -> bool:
    try:
        _get_detector()
        return True
    except FaceCheckUnavailable:
        return False


def detect(img) -> list[tuple[int, int, int, int]]:
    """Face boxes (x1, y1, x2, y2) in ``img``'s pixel coordinates."""
    import cv2

    if img is None or not hasattr(img, "shape") or img.ndim != 3 or img.shape[0] < 8 or img.shape[1] < 8:
        return []
    h, w = img.shape[:2]
    scale = MAX_DETECT_WIDTH / w if w > MAX_DETECT_WIDTH else min(MAX_UPSCALE, max(1.0, MIN_DETECT_WIDTH / w))
    src = img if scale == 1.0 else cv2.resize(img, (round(w * scale), round(h * scale)),
                                              interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
    d = _get_detector()
    try:
        d.setInputSize((src.shape[1], src.shape[0]))
        _, faces = d.detect(src)
    except Exception as e:
        raise FaceCheckUnavailable(f"face detection failed: {e}") from e
    out = []
    for f in ([] if faces is None else faces):
        x, y, fw, fh = (float(v) / scale for v in f[:4])
        x1, y1 = max(0, int(x)), max(0, int(y))
        x2, y2 = min(w, int(x + fw + 0.999)), min(h, int(y + fh + 0.999))
        if x2 > x1 and y2 > y1:
            out.append((x1, y1, x2, y2))
    return out


def _widen(box, w: int, h: int, margin: float) -> tuple[int, int, int, int]:
    x1, y1, x2, y2 = box
    mx, my = (x2 - x1) * margin, (y2 - y1) * margin
    return max(0, int(x1 - mx)), max(0, int(y1 - my)), min(w, int(x2 + mx + 0.999)), min(h, int(y2 + my + 0.999))


def _boxes(protect) -> list:
    """One box, a list of them, or None, as a list."""
    if protect is None or len(protect) == 0:
        return []
    return list(protect) if hasattr(protect[0], "__len__") else [protect]


def obscure(img, boxes, protect=None):
    """Pixelate + blur each box (widened by FACE_MARGIN) in place; keep ``protect`` (the plate, or a
    list of plates) sharp."""
    import cv2

    if not boxes:
        return img
    h, w = img.shape[:2]
    keep = [(x1, y1, x2, y2, img[y1:y2, x1:x2].copy())
            for x1, y1, x2, y2 in (_widen(p, w, h, PLATE_MARGIN) for p in _boxes(protect)) if x2 > x1 and y2 > y1]
    for b in boxes:
        x1, y1, x2, y2 = _widen(b, w, h, FACE_MARGIN)
        if x2 - x1 < 2 or y2 - y1 < 2:
            continue
        roi = img[y1:y2, x1:x2]
        bw, bh = max(1, (x2 - x1) // 8), max(1, (y2 - y1) // 8)  # at most ~8x8 blocks per face
        small = cv2.resize(roi, (max(1, (x2 - x1) // bw), max(1, (y2 - y1) // bh)), interpolation=cv2.INTER_AREA)
        pix = cv2.resize(small, (x2 - x1, y2 - y1), interpolation=cv2.INTER_NEAREST)
        k = max(3, (min(x2 - x1, y2 - y1) // 4) | 1)
        img[y1:y2, x1:x2] = cv2.GaussianBlur(pix, (k, k), 0)
    for x1, y1, x2, y2, sharp in keep:
        img[y1:y2, x1:x2] = sharp
    return img


def blur_faces(img, plate_box=None) -> tuple[object, int]:
    """Returns (img with every detected face obscured, number of faces). Modifies ``img`` in place.

    ``plate_box``: the plate to keep sharp, or a list of plates in a whole picture.

    Raises FaceCheckUnavailable if the detector can't run: the caller must then drop the photo.
    """
    boxes = detect(img)
    return obscure(img, boxes, plate_box), len(boxes)
