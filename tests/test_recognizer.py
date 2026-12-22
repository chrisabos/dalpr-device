from types import SimpleNamespace

import numpy as np

from device.recognizer import ColorAndRedOcr

CROP = np.zeros((20, 40, 3), np.uint8)
CROP[:] = (10, 20, 200)  # BGR


class FakeOcr:
    """Answers differently for the colour crop and the red-channel crop."""
    def __init__(self, color, red):
        self.color, self.red = color, red

    def predict(self, img):
        is_red = (img == 200).all()
        assert is_red or (img == CROP).all()
        r = self.red if is_red else self.color
        return None if r is None else SimpleNamespace(text=r[0], confidence=r[1])


def read(color, red):
    r = ColorAndRedOcr(FakeOcr(color, red)).predict(CROP)
    return None if r is None else r.text


def test_surer_read_wins():
    assert read(("ABC8123", [0.9, 0.5]), ("ABC3123", [0.9, 0.9])) == "ABC3123"
    assert read(("ABC8123", 0.9), ("ABC3123", 0.8)) == "ABC8123"
    assert read(("ABC8123", 0.9), ("ABC3123", 0.9)) == "ABC8123"  # tie: colour


def test_blank_read_never_beats_a_plate():
    assert read(("", 1.0), ("ABC3123", 0.7)) == "ABC3123"
    assert read(("ABC8123", 0.7), ("", 1.0)) == "ABC8123"
    assert read(None, None) is None
