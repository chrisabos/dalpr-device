import numpy as np

from device.agent import Agent
from device.config import Config
from device.consensus import Consensus
from device.gps import StaticGps
from device.photo import context_box, crop_vehicle, encode_jpeg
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
