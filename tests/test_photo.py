import numpy as np

from device.agent import Agent
from device.config import Config
from device.consensus import Consensus
from device.gps import StaticGps
from device.photo import context_box, crop_vehicle, cut_off, encode_jpeg
from device.recognizer import PlateRead, ScriptedRecognizer
from device.store import Store

AUSTIN = (30.2672, -97.7431)


def test_context_box_is_vehicle_sized_and_clamped():
    x1, y1, x2, y2 = context_box((450, 400, 550, 440), 1000, 600)
    assert x2 - x1 == 400 and y1 < 400 and y2 > 440       # 4x plate width, plate in lower part
    assert context_box((0, 0, 100, 40), 1000, 600)[0] == 0  # clamped at the frame edge
    assert context_box(None, 1000, 600) is None


def test_crop_is_a_copy_not_the_whole_frame():
    f = np.zeros((600, 1000, 3), np.uint8)
    c = crop_vehicle(f, (450, 400, 550, 440))
    assert c.shape[1] == 400 and c.shape[0] < 600
    f[:] = 255
    assert c.max() == 0                                    # camera buffer reuse can't change it


def test_jpeg_is_small_and_has_no_exif():
    img = np.random.default_rng(0).integers(0, 255, (900, 1600, 3), dtype=np.uint8)
    j = encode_jpeg(img, max_width=640, quality=70)
    assert j[:3] == b"\xff\xd8\xff" and b"Exif" not in j[:64]
    import cv2
    assert cv2.imdecode(np.frombuffer(j, np.uint8), cv2.IMREAD_COLOR).shape[1] == 640


def test_consensus_keeps_best_frame():
    c = Consensus(min_frames=3, min_confidence=0.8, photos=True)
    frames = [np.full((600, 1000, 3), v, np.uint8) for v in (10, 200, 50)]
    out = []
    for i, (f, conf) in enumerate(zip(frames, (0.85, 0.97, 0.9))):
        out += c.update([PlateRead("ABC123", conf, (450, 400, 550, 440))], i * 0.1, f)
    assert len(out) == 1 and out[0].photo.mean() == 200


def test_agent_queues_photo_and_can_be_turned_off():
    frame = np.full((600, 1000, 3), 128, np.uint8)
    for on in (True, False):
        rec = ScriptedRecognizer({i: [PlateRead("ABC123", 0.95, (450, 400, 550, 440))] for i in range(3)})
        store = Store(":memory:")
        agent = Agent(Config(save_photos=on), rec, StaticGps(*AUSTIN), store)
        for i in range(3):
            agent.process(frame, i * 0.2)
        assert len(store.photo_ids()) == (1 if on else 0)


def test_plate_near_the_top_of_the_view_still_gets_a_whole_photo():
    """Plates are read in the lower part of the picture; the photo may use what is above it."""
    picture = np.zeros((1000, 1000, 3), np.uint8)
    picture[:400] = 200                                     # above the part that is read
    rec = ScriptedRecognizer({0: [PlateRead("ABC123", 0.95, (450, 20, 550, 60))]})
    agent = Agent(Config(), rec, StaticGps(*AUSTIN), Store(":memory:"))
    seen = []
    agent.consensus.update = lambda reads, t, frame, context: seen.append((reads, frame)) or []
    agent.process(picture, 0.0, view=(100, 400, 900, 600))
    (reads, frame), = seen
    assert reads[0].box == (550, 420, 650, 460)              # where the plate is in the whole picture
    photo = crop_vehicle(frame, reads[0].box)
    assert photo.shape[:2] == (240, 400) and photo[0, 0, 0] == 200   # full height, not a strip


def test_cut_off():
    assert not cut_off((450, 20, 550, 60), (0, 0, 1000, 600)) and not cut_off(None, (0, 0, 1000, 600))
    for box in ((450, 0, 550, 30), (-3, 300, 90, 340), (900, 300, 998, 340), (450, 570, 550, 601)):
        assert cut_off(box, (0, 0, 1000, 600))


def test_plates_cut_by_the_edge_are_not_saved():
    frame = np.full((600, 1000, 3), 128, np.uint8)
    cut_plate, whole = PlateRead("BXH5504", 0.99, (450, 0, 550, 25)), PlateRead("ABC123", 0.95, (200, 300, 300, 340))
    store = Store(":memory:")
    agent = Agent(Config(), ScriptedRecognizer({i: [cut_plate, whole] for i in range(3)}), StaticGps(*AUSTIN), store)
    for i in range(3):
        agent.process(frame, i * 0.2)
    assert [r["plate"] for r in store.all()] == ["ABC123"] and agent.counters.cut_off == 3


def test_plate_cut_by_the_edge_between_two_views_is_read_from_the_other():
    frame = np.full((600, 1000, 3), 128, np.uint8)
    rec = ScriptedRecognizer({0: [PlateRead("BC123", 0.99, (0, 300, 60, 340))],      # right view: cut at its left edge
                              1: [PlateRead("ABC123", 0.95, (460, 300, 560, 340))]})  # left view: whole
    store = Store(":memory:")
    agent = Agent(Config(), rec, StaticGps(*AUSTIN), store)
    agent.process(frame, 0.0, view=(500, 0, 500, 600), area=(0, 0, 1000, 600))
    agent.process(frame, 0.2, view=(0, 0, 600, 600), area=(0, 0, 1000, 600))
    agent.flush()
    assert [r["plate"] for r in store.all()] == ["ABC123"]
    assert agent.counters.cut_off == 0                      # a seam between views says nothing about the aim


# ------------------------------------------------------------------ face blurring (device/faces.py)
import pytest

from device import faces
from device.photo import make_photo, plate_in_crop


def test_face_model_is_bundled_and_loads():
    assert faces.MODEL.is_file() and faces.MODEL.stat().st_size > 100_000
    assert faces.available()
    assert faces.detect(np.full((240, 400, 3), 128, np.uint8)) == []    # nothing to find in a flat image


def test_plate_in_crop_matches_the_crop():
    box = (450, 400, 550, 440)
    cx1, cy1, _, _ = context_box(box, 1000, 600)
    assert plate_in_crop(box, 1000, 600) == (450 - cx1, 400 - cy1, 550 - cx1, 440 - cy1)


def _textured(h=240, w=400):
    return np.random.default_rng(1).integers(0, 255, (h, w, 3), dtype=np.uint8)


def test_obscure_destroys_the_face_and_keeps_the_plate_sharp():
    img = _textured()
    orig = img.copy()
    face, plate = (60, 40, 120, 110), (150, 170, 250, 200)
    faces.obscure(img, [face, (140, 160, 260, 210)], protect=plate)   # 2nd box is a false alarm on the plate
    x1, y1, x2, y2 = face
    assert np.abs(img[y1:y2, x1:x2].astype(int) - orig[y1:y2, x1:x2]).mean() > 30   # face changed a lot
    assert img[y1:y2, x1:x2].std() < orig[y1:y2, x1:x2].std() / 3                    # and detail is gone
    px1, py1, px2, py2 = plate
    assert (img[py1:py2, px1:px2] == orig[py1:py2, px1:px2]).all()                   # plate untouched
    assert (img[:, 310:] == orig[:, 310:]).all()                                        # rest untouched


def test_make_photo_blurs_what_the_detector_finds(monkeypatch):
    monkeypatch.setattr(faces, "detect", lambda img: [(60, 40, 120, 110)])
    crop = _textured()
    jpeg, n = make_photo(crop, (150, 170, 250, 200), max_width=640, quality=90)
    assert n == 1 and jpeg[:3] == b"\xff\xd8\xff"
    import cv2
    out = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    assert out[40:110, 60:120].std() < crop[40:110, 60:120].std() / 3
    assert (crop == _textured()).all()                    # the caller's crop isn't modified


def test_no_face_check_means_no_photo_but_the_sighting_is_kept(monkeypatch):
    def broken(img):
        raise faces.FaceCheckUnavailable("model missing")
    monkeypatch.setattr(faces, "detect", broken)
    with pytest.raises(faces.FaceCheckUnavailable):
        make_photo(_textured())
    frame = np.full((600, 1000, 3), 128, np.uint8)
    rec = ScriptedRecognizer({i: [PlateRead("ABC123", 0.95, (450, 400, 550, 440))] for i in range(3)})
    store = Store(":memory:")
    agent = Agent(Config(save_photos=True), rec, StaticGps(*AUSTIN), store)
    for i in range(3):
        agent.process(frame, i * 0.2)
    assert store.photo_ids() == [] and agent.counters.queued == 1
    assert agent.counters.photos_no_face_check == 1


def test_agent_photo_goes_through_face_blur(monkeypatch):
    seen = []
    monkeypatch.setattr(faces, "detect", lambda img: seen.append(img.shape) or [(10, 10, 40, 40)])
    frame = np.full((600, 1000, 3), 128, np.uint8)
    rec = ScriptedRecognizer({i: [PlateRead("ABC123", 0.95, (450, 400, 550, 440))] for i in range(3)})
    agent = Agent(Config(save_photos=True), rec, StaticGps(*AUSTIN), Store(":memory:"))
    for i in range(3):
        agent.process(frame, i * 0.2)
    assert seen and seen[0][1] == 400        # ran on the full-resolution crop, before shrinking
    assert agent.counters.faces_blurred == 1


def test_plate_box_header_is_relative_to_the_photo():
    from device.photo import plate_box_header
    crop = np.zeros((240, 400, 3), np.uint8)
    assert plate_box_header((150, 150, 250, 190), crop) == "0.3750,0.6250,0.6250,0.7917"
    assert plate_box_header(None, crop) is None


def test_agent_queues_the_plate_box_with_the_photo(monkeypatch):
    monkeypatch.setattr(faces, "detect", lambda img: [])
    frame = np.full((600, 1000, 3), 128, np.uint8)
    rec = ScriptedRecognizer({i: [PlateRead("ABC123", 0.95, (450, 400, 550, 440))] for i in range(3)})
    store = Store(":memory:")
    agent = Agent(Config(save_photos=True), rec, StaticGps(*AUSTIN), store)
    for i in range(3):
        agent.process(frame, i * 0.2)
    [box] = [r[0] for r in store.db.execute("SELECT plate_box FROM photos")]
    x1, y1, x2, y2 = (float(v) for v in box.split(","))
    assert abs(x2 - x1 - 0.25) < 0.01 and abs((y1 + y2) / 2 - 0.7) < 0.01


def test_upload_sends_the_photo_and_where_the_plate_is():
    """Runs without the backend, unlike tests/test_backend_integration.py."""
    import io
    from device.sync import HttpTransport
    sent = []
    t = HttpTransport("https://example", "k", opener=lambda req, timeout=None: (sent.append(req), io.BytesIO(b"{}"))[1])
    t.upload_photo("s1", b"jpeg", "0.1,0.2,0.3,0.4")
    t.upload_photo("s2", b"jpeg")
    assert sent[0].data == b"jpeg" and sent[0].get_header("X-plate-box") == "0.1,0.2,0.3,0.4"
    assert sent[1].get_header("X-plate-box") is None


def test_several_plates_stay_sharp_in_a_whole_picture():
    img = np.random.default_rng(0).integers(0, 255, (300, 600, 3), np.uint8)
    before, plates = img.copy(), [(50, 50, 150, 100), (300, 50, 400, 100)]
    faces.obscure(img, [(40, 40, 420, 120)], protect=plates)
    for x1, y1, x2, y2 in plates:
        assert (img[y1:y2, x1:x2] == before[y1:y2, x1:x2]).all()
    assert (img[60:90, 200:250] != before[60:90, 200:250]).any()


def test_a_wide_picture_is_shrunk_for_the_face_check_and_boxes_map_back(monkeypatch):
    class Yunet:
        def setInputSize(self, size):
            self.size = size

        def detect(self, img):
            assert img.shape[1::-1] == self.size == (2304, 1296)
            return 1, np.array([[100, 50, 20, 30] + [0] * 10 + [0.9]], np.float32)
    monkeypatch.setattr(faces, "_get_detector", Yunet)
    assert faces.detect(np.zeros((2592, 4608, 3), np.uint8)) == [(200, 100, 240, 160)]


def test_quality_drops_until_the_photo_fits():
    img = np.random.default_rng(0).integers(0, 255, (300, 600, 3), np.uint8)
    full = encode_jpeg(img, 600, 85)
    small = encode_jpeg(img, 600, 85, max_bytes=len(full) // 2)
    assert len(small) <= len(full) // 2
    assert encode_jpeg(img, 600, 85, max_bytes=100) is None


def test_plate_photos_are_saved_without_loss(monkeypatch):
    import cv2
    monkeypatch.setattr(faces, "detect", lambda img: [])
    dark = np.random.default_rng(3).integers(0, 40, (240, 400, 3), dtype=np.uint8)
    assert Config().photo_lossless
    png, _ = make_photo(dark, (150, 170, 250, 200), lossless=True)
    assert (cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR) == dark).all()


def test_png_goes_up_as_png_and_as_jpeg_to_a_server_that_only_takes_those():
    import pytest
    from device.photo import encode_png
    from device.sync import HttpTransport, Refused
    png = encode_png(np.zeros((60, 100, 3), np.uint8))
    t, sent, refuse = HttpTransport("http://x", "k"), [], []

    def request(method, path, raw, content_type, headers):
        sent.append((content_type, raw, headers))
        if content_type == "image/png" and refuse:
            raise Refused(refuse[0], "no")
        return {}
    t._request = request
    t.upload_photo("s1", png, "0,0,1,1")
    assert sent == [("image/png", png, {"X-Plate-Box": "0,0,1,1"})]
    refuse.append(415)
    t.upload_photo("s1", png, "0,0,1,1")
    kind, raw, headers = sent[-1]
    assert kind == "image/jpeg" and raw[:3] == b"\xff\xd8\xff" and headers == {"X-Plate-Box": "0,0,1,1"}
    refuse[0] = 409
    with pytest.raises(Refused):
        t.upload_photo("s1", png)
