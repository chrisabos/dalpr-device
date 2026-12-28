"""Plate photos: one small picture per confirmed plate, so a buyer can check the read themselves.

* Only the vehicle around the plate is in it (``scene.py`` makes the full photo): the crop is the plate's box
  widened to about the width of a car's rear (``context`` x the plate width) with the plate in the
  lower part, so the photo shows the plate, the vehicle's colour and shape, and little else.
* The crop is taken from the frame where the plate's OCR confidence was highest while the plate
  was in view (see ``consensus``), at native resolution, then shrunk to at most ``max_width``
  pixels and saved without loss, as a PNG. Typical size: 60-400 KB, more the closer the car.
  JPEG wiped out the characters of dark plates: people check reads on these photos, and the plate
  reader is trained on them. (The camera itself reads plates from the raw picture, never from a photo.)
* Faces are blurred before anything is kept: ``make_photo`` runs the face detector (``faces.py``)
  on the full-resolution crop, pixelates and blurs every face it finds, keeps the plate sharp, and
  only then shrinks and encodes. If the face check can't run, there is no photo (the text sighting
  is still kept). Unblurred pixels are never written to the queue, the disk or the network.
* Other plates the camera found in the same picture are blurred too, so the photo of one car never
  shows the plate of the next.
* No metadata: OpenCV writes no EXIF, so the file carries no time or GPS. Those stay in the
  sighting record and follow its rules.
* The photo lives only in the device's SQLite queue (``store.photos``) until it is uploaded,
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


def cut_off(box, rect: tuple[int, int, int, int], sides: bool = True) -> bool:
    """Does this plate box touch the edge of ``rect`` (x, y, w, h), the part of the picture it was
    read in? Then some of the plate is probably outside, and a plate read from half its characters
    is a wrong plate.

    The detector works on a shrunken picture, so its boxes are only good to a few pixels: the
    margin is 0.4% of the longer side (11 px for a 2764 px wide view). ``sides=False`` looks at the
    top and bottom edges only.
    """
    if not box:
        return False
    x, y, w, h = rect
    m = max(2, round(max(w, h) * 0.004))
    if box[1] <= y + m or box[3] >= y + h - m:
        return True
    return sides and (box[0] <= x + m or box[2] >= x + w - m)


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


def plate_in_crop(box, frame_w: int, frame_h: int, context: float = 4.0) -> tuple[int, int, int, int] | None:
    """The plate's box in the coordinates of ``crop_vehicle``'s crop, clipped to it."""
    r = context_box(box, frame_w, frame_h, context)
    if r is None:
        return None
    cx1, cy1, cx2, cy2 = r
    x1, y1, x2, y2 = (int(v) for v in box)
    x1, y1, x2, y2 = max(x1, cx1) - cx1, max(y1, cy1) - cy1, min(x2, cx2) - cx1, min(y2, cy2) - cy1
    return (x1, y1, x2, y2) if x2 > x1 and y2 > y1 else None


def plate_box_header(plate_box, crop) -> str | None:
    """Where the plate is in the photo, as fractions of it ("x1,y1,x2,y2"), so it holds at any size.

    Sent with the photo: without it the server's face check could blur a plate it takes for a face.
    """
    if plate_box is None or crop is None:
        return None
    h, w = crop.shape[:2]
    x1, y1, x2, y2 = plate_box
    return ",".join(f"{min(1.0, max(0.0, v)):.4f}" for v in (x1 / w, y1 / h, x2 / w, y2 / h))


def make_photo(crop, plate_box=None, max_width: int = 640, quality: int = 70,
               other_plates=(), lossless: bool = False) -> tuple[bytes | None, int]:
    """Blur faces and ``other_plates`` in ``crop`` (keeping ``plate_box`` sharp), then encode.
    Returns (jpeg, or png if ``lossless``; faces blurred).

    Raises ``faces.FaceCheckUnavailable`` if faces can't be checked: no photo is better than one
    that might show a face.
    """
    if crop is None:
        return None, 0
    from .faces import blur_faces, obscure

    img, n = blur_faces(crop.copy(), plate_box)
    obscure(img, other_plates, plate_box)
    return (encode_png(img, max_width) if lossless else encode_jpeg(img, max_width, quality)), n


def shrink(img, max_width: int):
    """``img`` at most ``max_width`` wide; the same array if it already is."""
    import cv2

    h, w = img.shape[:2]
    if w <= max_width:
        return img
    return cv2.resize(img, (max_width, max(1, round(h * max_width / w))), interpolation=cv2.INTER_AREA)


PNG = b"\x89PNG\r\n\x1a\n"


def encode_png(img, max_width: int = 640) -> bytes | None:
    import cv2

    ok, buf = cv2.imencode(".png", shrink(img, max_width))
    return buf.tobytes() if ok else None


def as_jpeg(photo: bytes, quality: int = 90) -> bytes | None:
    """A saved photo as a JPEG, for a server that takes nothing else."""
    import cv2
    import numpy as np

    return encode_jpeg(cv2.imdecode(np.frombuffer(photo, np.uint8), cv2.IMREAD_COLOR), 10_000, quality, 300_000)


def encode_jpeg(img, max_width: int = 640, quality: int = 70, max_bytes: int | None = None) -> bytes | None:
    """``max_bytes``: lower the quality until the JPEG fits (a dark, noisy picture is much larger); None if it can't."""
    if img is None:
        return None
    import cv2

    img = shrink(img, max_width)
    for q in range(int(quality), 0, -10):
        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, q, cv2.IMWRITE_JPEG_OPTIMIZE, 1])
        if not ok:
            return None
        if max_bytes is None or len(buf) <= max_bytes:
            return buf.tobytes()
    return None
