"""Does the lens focus where it is told to? (`dalpr focus-check`)

``lens_position`` is a distance (dioptres = 1 / metres), but each camera's lens can sit a little off it, and
one that is off by 0.5 dioptres blurs a plate by about 4 pixels at every distance. With the car parked and the camera
facing something detailed at a known distance, this steps the lens through its far range and measures where
the picture is sharpest. The difference is ``lens_offset``. Pictures are measured in memory and never kept.
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

from .capture import cut

STEP = 0.06                 # dioptres; about half a pixel of blur on Camera Module 3
FAR_RANGE = 1.5             # sweep from 0 (infinity) to this
MIN_CONTRAST = 1.3          # the sharpest position must beat the blurriest by this much to mean anything
OK_OFFSET = 0.1             # under about a pixel of blur


@dataclass(frozen=True)
class Result:
    offset: float | None    # None: couldn't tell
    text: str


def sharpness(picture) -> float:
    """How much fine detail there is, whatever the brightness."""
    import cv2
    grey = cv2.GaussianBlur(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    return float(cv2.Laplacian(grey, cv2.CV_32F).var() / max(float(grey.mean()), 1.0) ** 2)


def judge(points: list[tuple[float, float]], distance_m: float) -> Result:
    """``points``: (lens position asked for, sharpness), in order of position."""
    scores = [s for _, s in points]
    i = scores.index(max(scores))
    if max(scores) < MIN_CONTRAST * max(min(scores), 1e-12):
        return Result(None, "Can't tell: the picture is equally sharp everywhere. Point the camera at something "
                            "with fine detail, in daylight, and keep the car still.")
    if i == len(points) - 1:
        return Result(None, "Can't tell: it was still getting sharper at the near end. Is something close in "
                            "front of the camera, or the distance wrong?")
    best = points[i][0]
    if 0 < i:  # the peak lies between steps: top of the parabola through the three highest points
        a, b, c = scores[i - 1:i + 2]
        if a - 2 * b + c < 0:
            best += STEP * 0.5 * (a - c) / (a - 2 * b + c)
    offset = round(best - 1.0 / distance_m, 2)
    if abs(offset) <= OK_OFFSET:
        return Result(offset, f"Focus is fine: sharpest within {abs(offset):.2f} dioptres of where it should be.")
    more = " It may be further off than that, as the lens is at its far end." if i == 0 else ""
    return Result(offset, f"Focus is off by {offset:+.2f} dioptres, about {abs(offset) * 9:.0f} pixels of blur on "
                          f"Camera Module 3.{more} Run this again with --save to correct for it.")


def check(source, distance_m: float, show=lambda _line: None, sleep=time.sleep) -> Result:
    """Measure with an open ``PiCameraSource``. Brightness settles first and is then left alone."""
    if distance_m < 2:
        raise ValueError("--distance must be at least 2 metres")
    frames = source.frames()
    for _ in range(40):
        look = next(frames)[2]
    x, y, w, h = look
    middle = (x + w * 3 // 8, y + h * 3 // 8, w // 4, h // 4)
    points = []
    for n in range(round(FAR_RANGE / STEP) + 1):
        at = round(n * STEP, 3)
        source.cam.set_controls({"LensPosition": at})   # the raw position, without lens_offset
        sleep(0.6)
        s = sorted(sharpness(cut(source.upright(source.cam.capture_array("main")), middle)) for _ in range(3))[1]
        points.append((at, s))
        show(f"lens {at:.2f}  sharpness {s:.5f}")
    return judge(points, distance_m)


def save_offset(path: Path, offset: float) -> None:
    """Set only ``lens_offset`` in config.json, leaving the rest of the file as it is."""
    data = json.loads(path.read_text()) if path.exists() else {}
    data["lens_offset"] = offset
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, path)
