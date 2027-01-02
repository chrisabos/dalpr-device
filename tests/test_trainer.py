"""The model training tools (trainer/). What needs PyTorch or a download is skipped where those aren't there."""
import csv
import random
import zipfile

import numpy as np
import pytest

from trainer import data, finder


def make_set(root, photos, boxes):
    (root / "frames").mkdir(parents=True)
    with open(root / "photos.csv", "w", newline="") as f:
        csv.writer(f).writerows([["image_path", "split", "light"], *photos])
    with open(root / "boxes.csv", "w", newline="") as f:
        csv.writer(f).writerows([["image_path", "x1", "y1", "x2", "y2", "readable"], *boxes])
    return root


def test_photos_from_a_folder_or_a_zip(tmp_path):
    root = make_set(tmp_path / "s", [["frames/a.jpg", "train", "day"], ["frames/b.jpg", "val", ""]],
                    [["frames/a.jpg", 0.1, 0.2, 0.3, 0.4, 1], ["frames/a.jpg", 0.5, 0.5, 0.6, 0.6, 0]])
    a, b = data.photos(root)
    assert a.boxes == [(0.1, 0.2, 0.3, 0.4, True), (0.5, 0.5, 0.6, 0.6, False)] and a.light == "day"
    assert b.split == "val" and b.boxes == []      # a photo with no plate is still a photo
    with zipfile.ZipFile(tmp_path / "s.zip", "w") as z:
        for n in ("photos.csv", "boxes.csv"):
            z.write(root / n, n)
    assert [p.boxes for p in data.photos(tmp_path / "s.zip")] == [a.boxes, []]


def test_sign_test():
    assert data.sign_test(5, 5) == 1 and data.sign_test(0, 0) == 1
    assert data.sign_test(10, 0) == pytest.approx(2 / 1024)


def test_camera_photos_are_searched_like_the_camera_does():
    parts = finder.camera_views(4608, 2592)
    assert len(parts) == 3 and max(x + w for x, y, w, h in parts) == 4608
    assert finder.camera_views(1280, 720) == [(0, 0, 1280, 720)]


def test_match_counts_each_plate_once():
    plate, far, blurred = (100, 100, 200, 150, True), (500, 100, 520, 110, True), (300, 300, 310, 305, False)
    hit, false = finder.match([(100, 100, 200, 150, 0.9), (101, 101, 199, 149, 0.8), (300, 300, 312, 306, 0.5),
                               (900, 900, 950, 920, 0.6)], [plate, far, blurred])
    assert hit[:2] == [True, False] and false == 2   # the second box on the same plate, and the one on nothing


def test_training_parts_keep_boxes_on_their_plates():
    """A white plate on a dark photo: wherever the part is cut and however it is shrunk, the box stays on it."""
    for w, h, box in ((4608, 2592, (0.5, 0.5, 0.53, 0.525)), (1200, 800, (0.4, 0.4, 0.6, 0.55))):
        img = np.zeros((h, w, 3), np.uint8)
        img[round(box[1] * h):round(box[3] * h), round(box[0] * w):round(box[2] * w)] = 255
        seen = 0
        for i in range(40):
            pic, keep, skip = finder._crop(img, [(*box, True), (0, 0, 0.01, 0.01, False)], random.Random(i), 384)
            assert pic.shape == (384, 384, 3)
            for x1, y1, x2, y2 in keep:
                seen += 1
                ys, xs = np.nonzero(pic[:, :, 0] > 180)
                assert np.allclose((xs.min(), ys.min(), xs.max() + 1, ys.max() + 1), (x1, y1, x2, y2), atol=2.0)
        assert seen > 5


def test_every_plate_gets_a_place_and_training_moves_towards_it():
    torch = pytest.importorskip("torch")
    from trainer import finder_net as fn

    torch.manual_seed(0)
    torch.set_num_threads(1)   # small pictures: more threads only get in each other's way
    net = fn.Finder()
    pts, strides = fn.anchors(96)
    x = torch.rand(2, 3, 96, 96)
    none = torch.zeros(0, 4)
    targets = [(torch.tensor([[40.0, 40.0, 44.0, 42.0]]), none), (none, torch.tensor([[0.0, 0.0, 96.0, 96.0]]))]
    reg, cls = net(x)
    which, _ = fn._assign(cls[0].sigmoid(), fn.decode(reg, pts, strides)[0], pts, targets[0][0])
    assert (which == 0).any()                       # smaller than the grid, and still taught
    opt = torch.optim.Adam(net.parameters(), 1e-3)
    first = None
    for _ in range(25):
        value = fn.loss(*net(x), targets, pts, strides)
        opt.zero_grad()
        value.backward()
        opt.step()
        first = first or value.item()
    assert value.item() < 0.7 * first
    # Nothing is learned from a picture that is all "can't read it".
    reg, cls = net(x[1:])
    assert fn.loss(reg, cls, targets[1:], pts, strides).item() == 0


def test_reader_report_shows_clear_and_blurred_plates_apart(capsys):
    from trainer import reader

    old = [(True, "A1", "A1", 0.9, "clear"), (False, "B8", "BB", 0.9, "blurred"), (False, "C0", "CC", 0.2, "blurred")]
    new = [(True, "A1", "A1", 0.9, "clear"), (True, "BB", "BB", 0.9, "blurred"), (False, "C0", "CC", 0.2, "blurred")]
    reader.report({"today's": old, "new": new}, 0.7, "Plates")
    out = capsys.readouterr().out
    line, = [x.split() for x in out.splitlines() if "blurred ones" in x]
    assert line[2] == "2" and [x for x in line[5:] if "(" not in x] == ["0", "1"]
    assert "small" not in out and "fixes 1 and breaks 0" in out
