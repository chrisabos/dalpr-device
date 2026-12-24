import socket
import threading
import time
from datetime import datetime, timezone

import pytest

from device import relay_protocol as rp
from device.store import Store
from device.sync import AuthError, PhoneRelayTransport, RelayServer, Syncer, Transport, Unavailable
from phone_companion.relay_sim import serve_connection


def queued_store(n=3):
    s = Store(":memory:")
    for i in range(n):
        s.add(f"ABC{i:03d}", 0.9, datetime.now(timezone.utc), 30.2672 + i * 0.01, -97.7431, "TX")
    return s


class Fake(Transport):
    def __init__(self, name="fake", up=True, fail=None):
        self.name, self.up, self.fail, self.calls = name, up, fail, []

    def available(self):
        return self.up

    def submit(self, sightings):
        self.calls.append(sightings)
        if self.fail:
            raise self.fail
        return [{"index": i, "result": "accepted"} for i in range(len(sightings))]


def test_drains_in_batches_via_first_available():
    s = queued_store(5)
    down, up = Fake("http", up=False), Fake("phone")
    out = Syncer(s, [down, up], batch_size=2).sync_once()
    assert out["via"] == "phone" and out["sent"] == 5 and [len(c) for c in up.calls] == [2, 2, 1]
    assert s.stats().get("pending") is None and s.stats()["sent"] == 5


def test_nothing_available_keeps_queue():
    s = queued_store()
    assert Syncer(s, [Fake(up=False)]).sync_once()["via"] is None
    assert s.stats()["pending"] == 3


def test_network_drop_falls_back_to_next_path():
    s = queued_store()
    out = Syncer(s, [Fake("http", fail=Unavailable("x")), Fake("phone")]).sync_once()
    assert out["via"] == "phone" and s.stats()["sent"] == 3


def test_auth_error_stops_sync_and_keeps_data():
    s = queued_store()
    sy = Syncer(s, [Fake(fail=AuthError("bad key"))])
    assert sy.sync_once()["error"] == "auth"
    assert sy.sync_once()["error"] == "auth" and s.stats()["pending"] == 3


@pytest.mark.parametrize("size", [1, 50, 5000])
def test_chunk_codec_roundtrip(size):
    msg = {"type": "batch", "batch_id": "b1", "sightings": [{"plate": "X" * 8}] * size}
    ra = rp.Reassembler()
    chunks = rp.encode(msg, 7, mtu_payload=180)
    assert all(len(c) <= 180 for c in chunks)
    assert [ra.feed(c) for c in chunks][-1] == msg


def test_phone_relay_end_to_end_over_tcp():
    s = queued_store(4)
    relay = RelayServer(host="127.0.0.1", port=0)
    upstream = Fake("backend")
    sock = socket.create_connection(("127.0.0.1", relay.port))
    threading.Thread(target=serve_connection, args=(sock, upstream), daemon=True).start()
    for _ in range(50):
        if relay.connected:
            break
        time.sleep(0.05)
    out = Syncer(s, [PhoneRelayTransport(relay)], batch_size=3).sync_once()
    assert out == {"via": "phone", "sent": 4, "results": {"accepted": 4}}
    assert "api_key" not in str(upstream.calls)  # key never crosses the link
    relay.close(); sock.close()


def test_phone_offline_reported_as_unavailable():
    s = queued_store(1)
    relay = RelayServer(host="127.0.0.1", port=0)
    sock = socket.create_connection(("127.0.0.1", relay.port))
    threading.Thread(target=serve_connection, args=(sock, Fake(fail=Unavailable("no signal"))), daemon=True).start()
    for _ in range(50):
        if relay.connected:
            break
        time.sleep(0.05)
    assert Syncer(s, [PhoneRelayTransport(relay)]).sync_once()["sent"] == 0
    assert s.stats()["pending"] == 1
    relay.close(); sock.close()


class FakeHttp(Fake):
    def __init__(self, photo_fail=None, **kw):
        super().__init__("http", **kw)
        self.photo_fail, self.photos = photo_fail, []

    def submit(self, sightings):
        self.calls.append(sightings)
        return [{"index": i, "result": "accepted", "sighting_id": f"s{i}"} for i in range(len(sightings))]

    def upload_photo(self, server_id, jpeg, plate_box=None):
        if self.photo_fail:
            raise self.photo_fail
        self.photos.append((server_id, jpeg))

    def upload_scene(self, server_id, jpeg, plate_box=None):
        self.upload_photo(server_id, jpeg)


def photo_store():
    s = Store(":memory:")
    s.add("ABC123", 0.9, datetime.now(timezone.utc), 30.2672, -97.7431, "TX", photo=b"jpg")
    return s


def test_photos_upload_after_sightings_over_http():
    s, http = photo_store(), FakeHttp()
    out = Syncer(s, [http]).sync_once()
    assert out["photos"] == 1 and http.photos == [("s0", b"jpg")] and s.photo_ids() == []


def test_photos_not_sent_over_phone_relay_and_kept_for_later():
    s = photo_store()
    class Phone(Fake):
        def submit(self, sightings):  # the app passes the backend's results through, ids included
            return [{"index": i, "result": "accepted", "sighting_id": f"s{i}"} for i in range(len(sightings))]
    out = Syncer(s, [Phone("phone")]).sync_once()      # phone relay: sightings only
    assert out["sent"] == 1 and "photos" not in out and len(s.photo_ids()) == 1


def test_photo_kept_when_network_drops_and_dropped_when_refused():
    s = photo_store()
    Syncer(s, [FakeHttp(photo_fail=Unavailable("x"))]).sync_once()
    assert len(s.photo_ids()) == 1
    out = Syncer(s, [FakeHttp(photo_fail=RuntimeError("backend 409"))]).sync_once()
    assert out["photos_dropped"] == 1 and s.photo_ids() == []


def test_full_photos_go_after_every_plate_photo_and_wait_when_the_network_drops():
    s = photo_store()
    [sid] = s.photo_ids()
    s.add_scene(sid, b"full")
    http = FakeHttp()
    assert Syncer(s, [http]).sync_once()["scenes"] == 1
    assert http.photos == [("s0", b"jpg"), ("s0", b"full")]
    s = photo_store()
    s.add_scene(s.photo_ids()[0], b"full")
    Syncer(s, [FakeHttp(photo_fail=Unavailable("down"))]).sync_once()
    assert s.stats()["photos_waiting"] == 1 and s.stats()["scenes_waiting"] == 1
