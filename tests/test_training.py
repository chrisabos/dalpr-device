"""Whole-picture training photos: off by default, never a plate read, never at the cost of plates."""
import json
import time

import numpy as np
import pytest

from device import faces
from device.__main__ import main
from device.config import Config
from device.gps import Fix
from device.store import DAY, Store
from device.sync import AuthError, Refused, Syncer, Unavailable
from device.training import TrainingPhotos
from tests.test_sync import Fake, queued_store

cv2 = pytest.importorskip("cv2")
LOOK = (0, 256, 4608, 2064)
PICTURE = np.full((2592, 4608, 3), 80, np.uint8)


def fix(speed=15.0, hdop=1.0, age=0.0):
    return Fix(30.0, -97.0, at=time.monotonic() - age, hdop=hdop, speed_mps=speed)


def make(recognizer=None, **kw):
    now = {"t": 1000.0}
    store = Store(":memory:")
    kw.setdefault("training_photo_every_s", 60.0)
    return TrainingPhotos(Config(**kw), store, recognizer, mono=lambda: now["t"]), store, now


def waiting(t, store):
    t.wait()
    return store.stats()["training_photos_waiting"]


def test_off_by_default():
    t = TrainingPhotos(Config(), Store(":memory:"))
    assert not t.tick(PICTURE, LOOK, fix(), "TX")


def test_one_a_minute_while_driving_and_the_whole_picture():
    t, store, now = make()
    for _ in range(150):                    # 150 s of driving, one picture a second
        t.tick(PICTURE, LOOK, fix(), "TX")
        t.wait()
        now["t"] += 1
    assert waiting(t, store) == 3 == t.saved
    p = store.next_training_photo()
    assert p["state"] == "TX"
    assert cv2.imdecode(np.frombuffer(p["jpeg"], np.uint8), 1).shape == (2592, 4608, 3)
    assert b"Exif" not in p["jpeg"]


class Finder:
    """Sees one plate in the middle of the picture, and one cut by the left edge of whatever it is shown."""

    def find(self, img):
        ys, xs = np.nonzero(img[..., 0] == 255)
        found = [((0, 400, 80, 440), 0.9)]
        if len(xs):
            found.append(((int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1), 0.61))
        return found


def info_of(store):
    return json.loads(store.next_training_photo()["info"])


def test_what_the_finder_saw_goes_with_the_photo_and_stays_sharp(monkeypatch):
    pic = PICTURE.copy()
    pic[1200:1250, 2250:2350] = 255
    kept = []
    monkeypatch.setattr(faces, "blur_faces", lambda img, plate_box=None: (kept.extend(plate_box), (img, 0))[1])
    t, store, _ = make(Finder())
    t.tick(pic, LOOK, fix(), "TX", light="night", gain=16.0, shutter_us=4000, focus_m=float("inf"))
    assert waiting(t, store) == 1
    info = info_of(store)
    assert (info["light"], info["gain"], info["shutter_us"], info["drive"]) == ("night", 16.0, 4000, t.drive)
    assert "focus_m" not in info                                    # endless isn't a number in JSON
    boxes = info["finds"]["boxes"]
    assert {b["view"] for b in boxes} == {"center", "left", "right"} and len(boxes) == 3   # none of the cut ones
    for b in boxes:
        assert np.allclose(np.array(b["box"]) * [4608, 2592, 4608, 2592], [2250, 1200, 2350, 1250], atol=0.1)
    assert all(abs(k - v) <= 1 for box in kept for k, v in zip(box, (2250, 1200, 2350, 1250)))


def test_found_nothing_and_did_not_look_are_told_apart():
    class Nothing:
        def find(self, img):
            return []

    class Broken:
        def find(self, img):
            raise RuntimeError("no memory")
    for rec, want in ((Nothing(), []), (Broken(), None), (None, None)):
        t, store, _ = make(rec)
        t.tick(PICTURE, LOOK, fix(), "TX")
        assert waiting(t, store) == 1
        finds = info_of(store)["finds"]
        assert (finds and finds["boxes"]) == want if want is None else finds["boxes"] == want


def test_parked_car_takes_no_more_until_it_moves():
    t, store, now = make()
    assert not t.tick(PICTURE, LOOK, fix(speed=0.2), "TX")
    assert t.tick(PICTURE, LOOK, fix(), "TX")
    t.wait()
    for _ in range(10):
        now["t"] += 60
        assert not t.tick(PICTURE, LOOK, fix(speed=0.2), "TX")
    assert t.tick(PICTURE, LOOK, fix(), "TX")


@pytest.mark.parametrize("bad", [None, fix(hdop=20), fix(age=60)])
def test_needs_a_gps_lock_and_a_known_state(bad):
    t, _, _ = make()
    assert not t.tick(PICTURE, LOOK, bad, "TX")
    assert not t.tick(PICTURE, LOOK, fix(), None)


def test_faces_are_blurred_first_and_no_check_means_no_photo(monkeypatch):
    t, store, _ = make()
    seen = []
    monkeypatch.setattr(faces, "blur_faces", lambda img, plate_box=None: (seen.append(img.shape), (img * 0, 1))[1])
    t.tick(PICTURE, LOOK, fix(), "TX")
    assert waiting(t, store) == 1 and seen == [(2592, 4608, 3)]
    assert cv2.imdecode(np.frombuffer(store.next_training_photo()["jpeg"], np.uint8), 1).max() == 0

    def broken(*_a, **_k):
        raise faces.FaceCheckUnavailable("no model")
    t, store, _ = make()
    monkeypatch.setattr(faces, "blur_faces", broken)
    t.tick(PICTURE, LOOK, fix(), "TX")
    assert waiting(t, store) == 0 and t.no_face_check == 1


def test_small_picture_is_not_changed_for_the_plate_reader(monkeypatch):
    small = np.full((360, 640, 3), 80, np.uint8)
    monkeypatch.setattr(faces, "detect", lambda img: [(10, 10, 60, 60)])
    small[10:60, 10:60] = np.random.default_rng(0).integers(0, 255, (50, 50, 3))
    before = small.copy()
    t, store, _ = make()
    t.tick(small, (0, 0, 640, 360), fix(), "TX")
    assert waiting(t, store) == 1 and (small == before).all()


def test_queue_drops_the_oldest_when_full_and_old_ones_expire():
    s = Store(":memory:")
    for i in range(5):
        s.add_training_photo(bytes([i]), "TX", i * DAY, 3)
    assert s.stats()["training_photos_waiting"] == 3 and s.next_training_photo()["jpeg"] == b"\x02"
    s.purge(now=24.5 * DAY)                 # 21 days: the ones from days 2 and 3 are too old
    assert s.stats()["training_photos_waiting"] == 1


class Server(Fake):
    def __init__(self, answer=None, **kw):
        super().__init__(**kw)
        self.answer, self.got = answer or {"result": "stored"}, []

    def upload_training_photo(self, pid, state, jpeg, info=None):
        self.got.append((pid, state, jpeg, len(self.calls)))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def with_photos(n=2):
    s = queued_store(1)
    for i in range(n):
        s.add_training_photo(bytes([i]), "TX", time.time(), 10)
    return s


def test_uploaded_after_plates_then_deleted():
    s, srv = with_photos(), Server()
    out = Syncer(s, [srv]).sync_once()
    assert out["sent"] == 1 and out["training_photos"] == 2
    assert [g[2] for g in srv.got] == [b"\x00", b"\x01"] and srv.got[0][3] == 1   # plates went first
    assert s.stats()["training_photos_waiting"] == 0


@pytest.mark.parametrize("answer,left,plates_continue", [
    (Unavailable("down"), 2, True), (Refused(404, "no such path"), 2, True), (AuthError("bad key"), 2, False),
    (Refused(413, "too big"), 0, True), ({"result": "not_kept", "reason": "the store is full"}, 0, True)])
def test_what_happens_when_the_server_says_no(answer, left, plates_continue):
    s, srv = with_photos(), Server(answer)
    sy = Syncer(s, [srv])
    out = sy.sync_once()
    assert s.stats()["training_photos_waiting"] == left
    assert sy.auth_failed is not plates_continue
    if left == 0:
        assert out["training_photos_dropped"] == 2 and out["training_photos_dropped_why"]


def test_old_server_is_not_asked_again_right_away():
    s, srv = with_photos(), Server(Refused(404, "x"))
    sy = Syncer(s, [srv])
    sy.sync_once(), sy.sync_once()
    assert len(srv.got) == 1


def test_command_changes_only_this_setting(tmp_path, monkeypatch, capsys):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"home": str(tmp_path), "backend_url": "https://example.com"}))
    monkeypatch.setenv("ALPR_HOME", str(tmp_path))
    assert main(["--config", str(p), "training-photos", "on"]) == 0
    assert json.loads(p.read_text()) == {"home": str(tmp_path), "backend_url": "https://example.com",
                                         "training_photo_every_s": 60.0}
    assert "restart" in capsys.readouterr().out
    main(["--config", str(p), "training-photos"])
    assert "one every 60 s" in capsys.readouterr().out
    assert main(["--config", str(p), "training-photos", "on", "--every", "1"]) == 1
    main(["--config", str(p), "training-photos", "off"])
    assert Config.load(p).training_photo_every_s == 0
