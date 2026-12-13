"""Plate photos: one small JPEG per confirmed plate, so a buyer can check the read themselves.

* Only the vehicle around the plate is kept, never the whole frame: the crop is the plate's box
  widened to about the width of a car's rear (``context`` x the plate width) with the plate in the
  lower part, so the photo shows the plate, the vehicle's colour and shape, and little else.
* The crop is taken from the frame where the plate's OCR confidence was highest while the plate
  was in view (see ``consensus``), at native resolution, then shrunk to at most ``max_width``
  pixels and JPEG-encoded at ``quality``. Typical size: 15-40 KB, fine over a phone hotspot.
* No metadata: OpenCV writes no EXIF, so the file carries no time or GPS. Those stay in the
  sighting record and follow its rules.
* The JPEG lives only in the device's SQLite queue (``store.photos``) until it is uploaded,
  then it is deleted there.
"""
from __future__ import annotations


def context_box(box, frame_w: int, frame_h: int, context: float = 4.0) -> tuple[int, int, int, int] | None:
    """Plate box (x1, y1, x2, y2) -> crop rect (x1, y1, x2, y2) around the vehicle, clamped to the frame."""
    if not box:
        return None
    x1, y1, x2, y2 = (int(v) for v in box)
    pw, ph = x2 - x1, y2 - y1
    if pw <= 0 or ph <= 0:
        return None
    cw = pw * context                      # about a car's rear width
    ch = cw * 0.6                          # 5:3 landscape
    cx = (x1 + x2) / 2
    # Plate sits about 70% of the way down: most of the photo is the vehicle above it.
    top = (y1 + y2) / 2 - ch * 0.7
    nx1, ny1 = max(0, int(cx - cw / 2)), max(0, int(top))
    nx2, ny2 = min(frame_w, int(cx + cw / 2)), min(frame_h, int(top + ch))
    if nx2 - nx1 < 8 or ny2 - ny1 < 8:
        return None
    return nx1, ny1, nx2, ny2


def crop_vehicle(frame, box, context: float = 4.0):
    """A copy of the region around the plate (camera buffers get reused), or None."""
    if frame is None or not hasattr(frame, "shape"):
        return None
    h, w = frame.shape[:2]
    r = context_box(box, w, h, context)
    if r is None:
        return None
    x1, y1, x2, y2 = r
    return frame[y1:y2, x1:x2].copy()


def encode_jpeg(img, max_width: int = 640, quality: int = 70) -> bytes | None:
    if img is None:
        return None
    import cv2

    h, w = img.shape[:2]
    if w > max_width:
        img = cv2.resize(img, (max_width, max(1, round(h * max_width / w))), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, int(quality),
                                         cv2.IMWRITE_JPEG_OPTIMIZE, 1])
    return buf.tobytes() if ok else None
