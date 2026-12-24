"""What a plate looks like in the picture: clear, or too small, dark, washed out or blurred to read well.

It tells a lost plate's likely cause apart: the picture, or the reading of it. The limits were set on 150 public photos
of US plates, shrunk to 100 px wide and then darkened, given noise or blurred: beyond them the plate reader's share of
right reads drops from over 80% to under about 60%. They are a rough sorting, not a promise that a plate can be read.
"""
from __future__ import annotations

LOOKS = ("clear", "small", "dark", "washed", "blurred")

SMALL_PX = 50        # plate width in the picture
LOW_CONTRAST = 22    # brightness steps (of 255) between the plate's dark and light parts
LOW_SHARPNESS = 0.09  # change between neighbouring points, as a share of the contrast


def look(crop) -> str:
    """One of ``LOOKS`` for a BGR plate crop."""
    import cv2
    import numpy as np

    h, w = crop.shape[:2]
    if w < SMALL_PX or h < 8:
        return "small"
    # Shrunk first, so that grain in dark pictures isn't taken for sharp edges.
    g = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (48, max(8, round(h * 48 / w))),
                   interpolation=cv2.INTER_AREA).astype(np.float32)
    low, high = np.percentile(g, (5, 95))
    if high - low < LOW_CONTRAST:
        return "dark" if g.mean() < 128 else "washed"
    # The weaker direction, because motion smears only one.
    across, down = (float(np.abs(cv2.filter2D(g, -1, k)).mean())
                    for k in (np.array([[1, -2, 1]], np.float32), np.array([[1], [-2], [1]], np.float32)))
    return "blurred" if min(across, down) / (high - low) < LOW_SHARPNESS else "clear"
