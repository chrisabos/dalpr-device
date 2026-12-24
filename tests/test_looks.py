import cv2
import numpy as np
import pytest

from device.looks import look


def plate(w=120):
    img = np.full((120, 240, 3), 235, np.uint8)
    cv2.putText(img, "ABC1234", (8, 78), cv2.FONT_HERSHEY_SIMPLEX, 1.7, (30, 30, 30), 5)
    return cv2.resize(img, (w, w // 2), interpolation=cv2.INTER_AREA)


def test_a_sharp_plate_is_clear_at_any_size():
    assert look(plate(60)) == look(plate(120)) == look(plate(240)) == "clear"


@pytest.mark.parametrize("change, want", [
    (lambda p: cv2.resize(p, (40, 20)), "small"),
    (lambda p: (p * 0.07).astype(np.uint8), "dark"),
    (lambda p: (235 + p * 0.07).astype(np.uint8), "washed"),
    (lambda p: cv2.GaussianBlur(p, (0, 0), 4), "blurred"),
    (lambda p: cv2.blur(p, (13, 1)), "blurred"),        # smeared sideways only
])
def test_what_is_wrong_with_it(change, want):
    assert look(change(plate())) == want


def test_grain_in_the_dark_is_not_sharpness():
    p = np.random.default_rng(0).normal(plate() * 0.07, 6).clip(0, 255).astype(np.uint8)
    assert look(p) == "dark"
