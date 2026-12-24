"""Full photos for police: only the searched plate stays readable (device/scene.py)."""
import io
import threading

import cv2
import numpy as np
import pytest

from device import faces, scene
from device.agent import Agent
from device.config import Config
from device.gps import StaticGps
from device.recognizer import PlateRead, ScriptedRecognizer
from device.scene import Picture, PlateCheckUnavailable, SceneMaker, make_scene, same_plate, tiles
from device.store import ALREADY_SUBMITTED, Store
from device.sync import HttpTransport, Syncer

AUSTIN = (30.2672, -97.7431)
OURS, THEIRS, UNREAD = (300, 400, 500, 480), (1200, 400, 1400, 480), (800, 700, 960, 760)   # in a 2000 x 1000 frame


def street():
    """A noisy frame, so blurring any part of it shows as lost detail."""
    return np.random.default_rng(3).integers(0, 255, (1000, 2000, 3), np.uint8)


def detail(img, box):
    """Contrast between neighbouring pixels inside a frame box, in a photo of any size."""
    s = img.shape[1] / 2000
    x1, y1, x2, y2 = (int(v * s) for v in box)
    return float(np.abs(np.diff(img[y1:y2, x1:x2].astype(int), axis=1)).mean())


def decode(jpeg):
    return cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)


@pytest.fixture(autouse=True)
def no_faces(monkeypatch):
    monkeypatch.setattr(faces, "detect", lambda img: [])


def picture(boxes=(OURS, THEIRS, UNREAD), width=1000):
    p = Picture(street(), boxes, {"OURS1": OURS, "THEIRS1": THEIRS}, width)
    p.keep()
    p.release()
    return p


def test_each_plate_gets_a_copy_with_only_itself_readable():
    p = picture()
    for plate, own, other in (("OURS1", OURS, THEIRS), ("THEIRS1", THEIRS, OURS)):
        jpeg, box, n_faces, n_plates = make_scene(p, plate, lambda img: [], quality=95)
        img = decode(jpeg)
        assert img.shape == (500, 1000, 3)                       # the whole picture, shrunk
        assert detail(img, own) > 5 * detail(img, other)
        assert detail(img, own) > 5 * detail(img, UNREAD)        # found but not read: blurred as well
        assert (n_faces, n_plates) == (0, 2)
        x1, y1, x2, y2 = (float(v) for v in box.split(","))
        assert abs(x1 - own[0] / 2000) < 0.002 and abs(y2 - own[3] / 1000) < 0.002


def test_plates_only_the_second_look_finds_are_blurred_and_ours_is_not():
    found = [tuple(v // 2 for v in b) for b in (OURS, THEIRS)]   # in the shrunken picture
    jpeg, _, _, n = make_scene(picture(boxes=[OURS]), "OURS1", lambda img: found, quality=95)
    img = decode(jpeg)
    assert n == 1 and detail(img, OURS) > 5 * detail(img, THEIRS)


def test_faces_are_blurred_too(monkeypatch):
    monkeypatch.setattr(faces, "detect", lambda img: [(700, 100, 760, 180)])
    jpeg, _, n, _ = make_scene(picture(), "OURS1", lambda img: [], quality=95)
    assert n == 1 and detail(decode(jpeg), (1400, 200, 1520, 360)) < detail(decode(jpeg), OURS) / 5


def test_a_blurred_plate_cannot_be_read_back():
    """Every plate ends up as a few flat blocks, close up or far away."""
    for w, h in ((24, 12), (120, 60), (600, 300)):
        img = np.random.default_rng(1).integers(0, 255, (900, 1600, 3), np.uint8)
        faces.obscure(img, [(500, 400, 500 + w, 400 + h)])
        blocks = cv2.resize(img[400:400 + h, 500:500 + w], (8, 8), interpolation=cv2.INTER_AREA)
        again = cv2.resize(blocks, (w, h), interpolation=cv2.INTER_LINEAR)
        assert np.abs(again.astype(int) - img[400:400 + h, 500:500 + w]).mean() < 16


def test_same_plate():
    assert same_plate((10, 10, 50, 30), (12, 9, 54, 31))
    assert same_plate((44, 9, 54, 31), (12, 9, 54, 31))          # a slice of it at the edge of a tile
    assert not same_plate((10, 10, 50, 30), (60, 10, 100, 30))
    assert not same_plate((0, 0, 400, 300), (190, 140, 210, 150)) and not same_plate(None, (0, 0, 1, 1))


def test_tiles_cover_the_picture():
    for w, h in ((1600, 900), (640, 480), (1600, 500), (641, 641)):
        seen = np.zeros((h, w), np.uint8)
        parts = tiles(w, h)
        for x1, y1, x2, y2 in parts:
            assert 0 <= x1 < x2 <= w and 0 <= y1 < y2 <= h
            if (x1, y1, x2, y2) != (0, 0, w, h) or len(parts) == 1:
                seen[y1:y2, x1:x2] = 1
        assert seen.all()


# ------------------------------------------------------------------ from the camera loop to the queue

def drive(store, find_plates, reads, frames=3, **cfg):
    maker = SceneMaker(store, find_plates)
    agent = Agent(Config(**cfg), ScriptedRecognizer({i: reads for i in range(frames)}), StaticGps(*AUSTIN), store,
                  scenes=maker)
    frame = street()
    for i in range(frames):
        agent.process(frame, i * 0.2)
    agent.flush()
    frame[:] = 0                                                 # the camera reuses its buffer
    assert maker.finish(20)
    maker.close()
    return maker, agent


def test_two_cars_in_one_frame_get_their_own_full_photo():
    store = Store(":memory:")
    maker, _ = drive(store, lambda img: [], [PlateRead("OURS1", 0.95, OURS), PlateRead("THEIRS1", 0.95, THEIRS)])
    photos = {r[0]: decode(r[1]) for r in store.db.execute("SELECT plate, jpeg FROM scenes")}
    assert set(photos) == {"OURS1", "THEIRS1"} and maker.counters.made == 2
    assert detail(photos["OURS1"], OURS) > 3 * detail(photos["OURS1"], THEIRS)
    assert detail(photos["THEIRS1"], THEIRS) > 3 * detail(photos["THEIRS1"], OURS)


def test_the_plate_photo_blurs_a_neighbours_plate_too():
    near = (560, 400, 700, 460)                                  # inside the vehicle crop around OURS
    store = Store(":memory:")
    drive(store, lambda img: [], [PlateRead("OURS1", 0.95, OURS), PlateRead("THEIRS1", 0.95, near)])
    [jpeg] = [r[0] for r in store.db.execute("SELECT jpeg FROM photos WHERE plate='OURS1'")]
    img = decode(jpeg)
    s, x0, y0 = img.shape[1] / 800, 0, 440 - int(480 * 0.7)      # context_box: 800 x 480 around the plate

    def there(b):
        x1, y1, x2, y2 = (int(v) for v in ((b[0] - x0) * s, (b[1] - y0) * s, (b[2] - x0) * s, (b[3] - y0) * s))
        return float(np.abs(np.diff(img[y1:y2, x1:x2].astype(int), axis=1)).mean())
    assert there(OURS) > 3 * there(near)


def test_no_plate_check_means_no_full_photo_but_the_rest_is_kept():
    def broken(img):
        raise PlateCheckUnavailable("model missing")
    store = Store(":memory:")
    maker, agent = drive(store, broken, [PlateRead("OURS1", 0.95, OURS)])
    assert store.stats()["scenes_waiting"] == 0 and maker.counters.failed == 1
    assert store.stats()["photos_waiting"] == 1 and agent.counters.queued == 1


def test_a_failed_detector_run_is_not_taken_for_no_plates(monkeypatch):
    """The detector library swallows errors and answers with an empty list."""
    pytest.importorskip("open_image_models")

    class Model:
        def run(self, *a):
            raise RuntimeError("out of memory")

    class Detector:
        def __init__(self, **kw):
            self.model = Model()

        def predict(self, img):
            try:
                return self.model.run(None, {})
            except Exception:
                return []
    monkeypatch.setattr("open_image_models.LicensePlateDetector", Detector)
    with pytest.raises(PlateCheckUnavailable):
        scene.PlateFinder("any")(street())


def test_falling_behind_drops_the_oldest_picture():
    gate, store = threading.Event(), Store(":memory:")
    maker = SceneMaker(store, lambda img: gate.wait(10) and [], max_waiting=2)
    for i in range(5):
        maker.add(f"s{i}", "OURS1", picture())
    assert maker.counters.dropped >= 2 and len(maker._jobs) <= 2
    gate.set()
    assert maker.finish(20)
    maker.close()


def test_nothing_is_copied_with_full_photos_off():
    store = Store(":memory:")
    agent = Agent(Config(), ScriptedRecognizer({0: [PlateRead("OURS1", 0.95, OURS)]}), StaticGps(*AUSTIN), store)
    seen = []
    keep = Picture.keep
    Picture.keep = lambda self: (keep(self), seen.append(self.small))
    try:
        agent.process(street(), 0.0)
    finally:
        Picture.keep = keep
    assert seen == [None]


# ------------------------------------------------------------------ queue and upload

def sighting(store, plate="ABC123", ts=0):
    from datetime import datetime, timedelta, timezone
    return store.add(plate, 0.9, datetime.now(timezone.utc) + timedelta(seconds=ts), *AUSTIN, "TX")[1]


def answer(store, result, reason=None):
    batch = store.next_batch(10)
    store.apply_results(batch, [{"index": i, "result": result, "sighting_id": f"srv{i}", "reason": reason}
                                for i in range(len(batch))])


def test_full_photo_waits_for_its_sighting_in_either_order():
    a, b = Store(":memory:"), Store(":memory:")
    sid = sighting(a)
    assert a.add_scene(sid, b"jpeg", "box") and a.next_scenes(5) == []
    answer(a, "accepted")
    sid = sighting(b)
    answer(b, "duplicate", ALREADY_SUBMITTED)                    # sent before the photo was ready
    assert b.add_scene(sid, b"jpeg", "box")
    for s in (a, b):
        [p] = s.next_scenes(5)
        assert (p["server_id"], p["jpeg"], p["plate_box"]) == ("srv0", b"jpeg", "box") and s.photos_ready() == 1
        s.scene_done(p["id"])
        assert s.photos_ready() == 0


def test_no_full_photo_for_a_refused_or_older_sighting():
    s = Store(":memory:")
    sid = sighting(s)
    answer(s, "rejected", "blocked")
    assert not s.add_scene(sid, b"x") and not s.add_scene("unknown", b"x")
    old, new = sighting(s, "DEF456"), sighting(s, "DEF456", ts=3000)
    assert s.add_scene(new, b"new") and not s.add_scene(old, b"old")
    assert s.stats()["scenes_waiting"] == 1
    s.purge(now=__import__("time").time() + 4 * 86400)
    assert s.stats()["scenes_waiting"] == 0


def test_older_queue_files_gain_the_new_column(tmp_path):
    import sqlite3
    path = tmp_path / "q.sqlite3"
    Store(path).close()
    db = sqlite3.connect(path)
    db.execute("ALTER TABLE sightings DROP COLUMN server_id")
    db.execute("DROP TABLE scenes")
    db.commit()
    db.close()
    s = Store(path)
    assert s.add_scene(sighting(s), b"x")


def test_upload_goes_to_the_scene_address():
    sent = []
    t = HttpTransport("https://example", "k", opener=lambda req, timeout=None: (sent.append(req), io.BytesIO(b"{}"))[1])
    s = Store(":memory:")
    s.add_scene(sighting(s), b"jpeg", "0.1,0.2,0.3,0.4")
    answer(s, "accepted")
    out = Syncer(s, [t]).sync_once()
    [req] = [r for r in sent if r.full_url.endswith("/v1/sightings/srv0/scene")]
    assert req.data == b"jpeg" and req.get_header("X-plate-box") == "0.1,0.2,0.3,0.4" and out["scenes"] == 1
