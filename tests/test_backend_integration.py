"""Device -> real backend (FastAPI app from ../alpr-backend, in-process)."""
import json
import io
import os
import sys
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

import pytest

BACKEND = Path(os.environ.get("ALPR_BACKEND_DIR", Path(__file__).resolve().parents[2] / "alpr-backend"))
if not (BACKEND / "app" / "main.py").exists():
    pytest.skip("alpr-backend not found next to alpr-device", allow_module_level=True)
pytest.importorskip("fastapi")
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["ADMIN_API_KEY"] = "test-admin"
sys.path.insert(0, str(BACKEND))

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from device.agent import Agent  # noqa: E402
from device.config import Config  # noqa: E402
from device.gps import StaticGps  # noqa: E402
from device.recognizer import PlateRead, ScriptedRecognizer  # noqa: E402
from device.store import Store  # noqa: E402
from device.sync import HttpTransport, Syncer  # noqa: E402


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app import auth, models  # noqa: F401
    from app.config import settings
    monkeypatch.setattr(settings, "photo_dir", str(tmp_path / "photos"))
    monkeypatch.setattr(settings, "training_dir", str(tmp_path / "training"), raising=False)
    from app.db import Base
    from app.main import app
    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    S = sessionmaker(bind=eng, autoflush=False, expire_on_commit=False)

    def _db():
        db = S()
        try:
            yield db
            db.commit()
        finally:
            db.close()
    app.dependency_overrides[auth.get_db] = _db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


def opener_for(client):
    """urllib-compatible opener that sends requests into the in-process app."""
    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _open(req, timeout=None):
        path = req.full_url.split("://", 1)[1].split("/", 1)[1]
        r = client.request(req.get_method(), "/" + path, content=req.data, headers=dict(req.header_items()))
        if r.status_code >= 400:
            raise urllib.error.HTTPError(req.full_url, r.status_code, r.text, {}, io.BytesIO(r.content))
        return Resp(r.content)
    return _open


def capture(store, plates, where=(30.2672, -97.7431)):
    rec = ScriptedRecognizer({i: [PlateRead(p, 0.93) for p in plates] for i in range(3)})
    agent = Agent(Config(), rec, StaticGps(*where), store)
    for i in range(3):
        agent.process(None, i * 0.2)


def test_device_uploads_to_its_contributor_account(client):
    key = client.post("/v1/contributors", json={"email": "driver@example.com", "device_id": "dash-1"}).json()["api_key"]
    store = Store(":memory:")
    capture(store, ["ABC123", "XYZ789"])
    http = HttpTransport("http://backend", key, opener=opener_for(client))
    assert http.available()
    out = Syncer(store, [http]).sync_once()
    assert out == {"via": "http", "sent": 2, "results": {"accepted": 2}}

    # A buyer can now find it, proving it landed in the backend under this account.
    b = client.post("/v1/buyers", json={"email": "repo@example.com", "organization_name": "Acme Recovery",
                                        "organization_type": "repossession_agency", "license_number": "L1",
                                        "jurisdiction": "TX", "declared_purposes": ["vehicle_repossession"]}).json()
    client.post(f"/v1/admin/buyers/{b['user_id']}/verify", json={"approve": True}, headers={"X-API-Key": "test-admin"})
    avail = client.get("/v1/plates/ABC123/availability", params={"purpose": "vehicle_repossession"},
                       headers={"X-API-Key": b["api_key"]})
    assert avail.status_code == 200 and avail.json()["available"] is True


def test_retry_after_lost_response_is_idempotent(client):
    key = client.post("/v1/contributors", json={"email": "d@example.com"}).json()["api_key"]
    store = Store(":memory:")
    capture(store, ["ABC123"])
    http = HttpTransport("http://backend", key, opener=opener_for(client))
    batch = store.next_batch(10)
    http.submit(batch)                       # server stored it, but pretend the reply was lost
    out = Syncer(store, [http]).sync_once()  # device resends the same client_report_id
    assert out["results"] == {"duplicate": 1}
    assert store.stats()["sent"] == 1


def test_bad_key_stops_sync(client):
    store = Store(":memory:")
    capture(store, ["ABC123"])
    out = Syncer(store, [HttpTransport("http://backend", "alpr_wrong", opener=opener_for(client))]).sync_once()
    assert out["error"] == "auth" and store.stats()["pending"] == 1


def test_device_and_backend_normalise_identically(client):
    key = client.post("/v1/contributors", json={"email": "e@example.com"}).json()["api_key"]
    store = Store(":memory:")
    store.add("AB12CD", 0.9, datetime.now(timezone.utc), 30.2672, -97.7431, "TX")
    res = HttpTransport("http://backend", key, opener=opener_for(client)).submit(store.next_batch(10))
    assert res[0]["result"] == "accepted"


def test_training_photo_reaches_the_training_store_and_nothing_else(client, monkeypatch):
    import cv2
    import numpy as np
    from app.config import settings
    if not hasattr(settings, "training_frames_max"):
        pytest.skip("this backend has no training photos yet")
    from app import auth, main
    from app.models import Role

    class Driver:   # a driver calling with a paired camera's key
        id, role, device = "d1", Role.contributor, object()
    store = Store(":memory:")
    img = cv2.imencode(".jpg", np.full((2592, 4608, 3), 90, np.uint8))[1].tobytes()
    finds = {"model": "yolo", "boxes": [{"box": [0.4, 0.5, 0.45, 0.53], "conf": 0.6, "view": "left"}]}
    store.add_training_photo(img, "TX", 0.0, 10, json.dumps({"light": "night", "gain": 16.0, "finds": finds}))
    monkeypatch.setattr(settings, "training_frames_min_free_mb", 0)
    monkeypatch.setitem(client.app.dependency_overrides, main.contributor, lambda: Driver)
    http = HttpTransport("http://backend", "k", opener=opener_for(client))
    p = store.next_training_photo()
    http.upload_training_photo(p["id"], p["state"], p["jpeg"], p["info"])     # stored, but pretend the reply was lost
    assert Syncer(store, [http]).sync_once()["training_photos"] == 1
    assert store.next_training_photo() is None
    admin = {"X-API-Key": "test-admin"}
    kept, = client.get("/v1/admin/training/frames", headers=admin).json()["items"]
    assert (kept["light"], kept["gain"], kept["finds"]) == ("night", 16.0, finds)
    assert client.get("/v1/admin/sightings/recent", headers=admin).json() == []


def test_photo_reaches_the_buyer(client):
    import numpy as np
    key = client.post("/v1/contributors", json={"email": "p@example.com"}).json()["api_key"]
    store = Store(":memory:")
    frame = np.random.default_rng(1).integers(0, 255, (600, 1000, 3), dtype=np.uint8)
    rec = ScriptedRecognizer({i: [PlateRead("ABC123", 0.9 + i / 100, (450, 400, 550, 440))] for i in range(3)})
    agent = Agent(Config(), rec, StaticGps(30.2672, -97.7431), store)
    for i in range(3):
        agent.process(frame, i * 0.2)
    http = HttpTransport("http://backend", key, opener=opener_for(client))
    out = Syncer(store, [http]).sync_once()
    assert out["photos"] == 1 and store.stats()["photos_waiting"] == 0

    b = client.post("/v1/buyers", json={"email": "r@example.com", "organization_name": "Acme Recovery",
                                        "organization_type": "repossession_agency", "license_number": "L1",
                                        "jurisdiction": "TX", "declared_purposes": ["vehicle_repossession"]}).json()
    client.post(f"/v1/admin/buyers/{b['user_id']}/verify", json={"approve": True}, headers={"X-API-Key": "test-admin"})
    h = {"X-API-Key": b["api_key"]}
    pid = client.post("/v1/purchases", headers=h, json={"plate": "ABC123", "purpose": "vehicle_repossession",
                                                       "case_reference": "C-1", "idempotency_key": "k-00000001"}
                      ).json()["purchase_id"]
    url = client.get(f"/v1/purchases/{pid}", headers=h).json()["photo_url"]
    img = client.get(url, headers=h)
    assert img.status_code == 200
    # Pixel for pixel what the camera saw, unless the server is from before it kept photos lossless.
    if img.headers["content-type"] == "image/png":
        import cv2
        from device.photo import crop_vehicle
        got = cv2.imdecode(np.frombuffer(img.content, np.uint8), cv2.IMREAD_COLOR)
        assert (got == crop_vehicle(frame, (450, 400, 550, 440))).all()


def test_photo_survives_a_lost_reply(client):
    """The server saves the sighting but its reply never arrives; the retry must still deliver the photo."""
    import cv2
    import numpy as np
    key = client.post("/v1/contributors", json={"email": "lost@example.com"}).json()["api_key"]
    img = np.random.default_rng(1).integers(0, 255, (200, 300, 3), dtype=np.uint8)
    store = Store(":memory:")
    store.add("AB12CD", 0.9, datetime.now(timezone.utc), 30.2672, -97.7431, "TX",
              photo=cv2.imencode(".jpg", img)[1].tobytes())
    real, lost = opener_for(client), []

    def flaky(req, timeout=None):
        resp = real(req, timeout)
        if req.full_url.endswith("/v1/sightings") and not lost:
            lost.append(1)
            raise TimeoutError("timed out")
        return resp
    syncer = Syncer(store, [HttpTransport("http://backend", key, opener=flaky)])
    assert syncer.sync_once()["sent"] == 0
    out = syncer.sync_once()
    assert out["results"] == {"duplicate": 1} and out["photos"] == 1
    [row] = client.get("/v1/admin/sightings/recent", headers={"X-API-Key": "test-admin"}).json()
    assert row["photo_url"]


def test_server_is_told_where_the_plate_is(client, monkeypatch):
    """Else its own face check could blur a plate it takes for a face."""
    import cv2
    import numpy as np
    from app import faces as server_faces
    seen = []
    monkeypatch.setattr(server_faces, "blur_faces", lambda img, plate_box=None: (seen.append(plate_box), (img, 0))[1])
    key = client.post("/v1/contributors", json={"email": "box@example.com"}).json()["api_key"]
    store = Store(":memory:")
    store.add("AB12CD", 0.9, datetime.now(timezone.utc), 30.2672, -97.7431, "TX", plate_box="0.5000,0.2500,0.7500,0.5000",
              photo=cv2.imencode(".jpg", np.zeros((200, 400, 3), np.uint8))[1].tobytes())
    out = Syncer(store, [HttpTransport("http://backend", key, opener=opener_for(client))]).sync_once()
    assert out["photos"] == 1 and seen == [(200, 50, 300, 100)]


def test_full_photo_reaches_the_police(client):
    """Two cars in one picture: a lookup of one shows the whole picture, without the other's plate."""
    import cv2
    import numpy as np
    from device.scene import SceneMaker
    key = client.post("/v1/contributors", json={"email": "scene@example.com"}).json()["api_key"]
    store = Store(":memory:")
    frame = np.random.default_rng(1).integers(0, 255, (900, 1600, 3), dtype=np.uint8)
    ours, theirs = (300, 400, 440, 470), (1000, 400, 1140, 470)
    maker = SceneMaker(store, lambda img: [])
    agent = Agent(Config(), ScriptedRecognizer({i: [PlateRead("ABC123", 0.95, ours), PlateRead("XYZ789", 0.95, theirs)]
                                                for i in range(3)}), StaticGps(30.2672, -97.7431), store, scenes=maker)
    for i in range(3):
        agent.process(frame, i * 0.2)
    assert maker.finish(20)
    maker.close()
    out = Syncer(store, [HttpTransport("http://backend", key, opener=opener_for(client))]).sync_once()
    assert out["scenes"] == 2 and store.stats()["scenes_waiting"] == 0

    b = client.post("/v1/buyers", json={"email": "pd@example.gov", "organization_name": "Example PD",
                                        "organization_type": "law_enforcement_agency", "license_number": "ORI1",
                                        "jurisdiction": "TX", "declared_purposes": ["law_enforcement"]}).json()
    client.post(f"/v1/admin/buyers/{b['user_id']}/verify", json={"approve": True}, headers={"X-API-Key": "test-admin"})
    h = {"X-API-Key": b["api_key"]}
    pid = client.post("/v1/purchases", headers=h, json={"plate": "XYZ789", "purpose": "law_enforcement",
                                                       "case_reference": "C-1", "idempotency_key": "k-00000002"}
                      ).json()["purchase_id"]
    got = client.get(client.get(f"/v1/purchases/{pid}", headers=h).json()["scene_url"], headers=h)
    img = cv2.imdecode(np.frombuffer(got.content, np.uint8), cv2.IMREAD_COLOR)

    def detail(b):
        return np.abs(np.diff(img[b[1]:b[3], b[0]:b[2]].astype(int), axis=1)).mean()
    assert img.shape == (900, 1600, 3) and detail(theirs) > 3 * detail(ours)
