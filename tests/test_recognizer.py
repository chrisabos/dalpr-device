from types import SimpleNamespace

import numpy as np

from device.recognizer import ColorAndRedOcr, muted_red

CROP = np.zeros((20, 40, 3), np.uint8)
CROP[:] = (45, 105, 228)  # BGR: orange
CROP[5:15, 10:20] = 30       # a dark character


class FakeOcr:
    """Answers differently for the colour crop and the red-channel crop."""
    def __init__(self, color, red):
        self.color, self.red = color, red

    def predict(self, img):
        is_red = (img == muted_red(CROP)).all()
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


def test_muted_red_clears_orange_and_keeps_dark_characters():
    crop = np.full((20, 60, 3), 230, np.uint8)
    crop[:, 20:40] = (70, 130, 190)  # BGR: a dim peach
    crop[5:15, 25:30] = 30           # a character over it
    out = muted_red(crop)
    assert out.shape == crop.shape and out.dtype == np.uint8
    assert (out[0] == 255).all() and (out[5:15, 25:30] == 0).all()


def test_muted_red_handles_a_flat_crop():
    assert muted_red(np.full((4, 4, 3), 90, np.uint8)).shape == (4, 4, 3)


def test_padding_grows_the_box_but_stays_in_the_picture():
    from device.recognizer import padded
    assert padded((100, 50, 200, 100), 0.1, 1000, 1000) == (90, 45, 210, 105)
    assert padded((2, 1, 102, 51), 0.1, 105, 52) == (0, 0, 105, 52)
    assert padded((2, 1, 102, 51), 0.0, 105, 52) == (2, 1, 102, 51)


def test_our_own_models_are_files():
    from pathlib import Path

    from device import recognizer

    data = Path(recognizer.__file__).parent / "data"
    assert recognizer.model_file("cct-xs-v2-global-model") is None
    assert recognizer.model_file("finder.onnx") == data / "finder.onnx"
    assert recognizer.model_file("/home/pi/finder.onnx") == Path("/home/pi/finder.onnx")
