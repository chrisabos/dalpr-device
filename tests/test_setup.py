"""Phone setup page: pairing with a portal code, the phone hotspot, and the lock once paired."""
import http.client
import io
import json
import threading
import urllib.error
import urllib.parse
from types import SimpleNamespace

import pytest

from device.config import Config
from device.led import GpioLed
from device.setup import NetworkManager, SetupError, SetupState, check_hotspot, make_handler
from device.sync import HttpTransport


class FakeServer:
    """Stands in for the backend's setup endpoints."""
    def __init__(self):
        self.calls, self.codes, self.links = [], {"ABCDEFGH"}, {"good-link"}

    def __call__(self, req, timeout=None):
        body = json.loads(req.data or b"{}")
        path = req.full_url.split("example", 1)[1]
        self.calls.append((path, body, req.headers.get("X-api-key")))
        if path == "/v1/setup/checkin":
            return self._ok({"ok": True})
        if path == "/v1/pairing/redeem":
            if body["code"] not in self.codes:
                raise urllib.error.HTTPError(req.full_url, 404, "x", {}, io.BytesIO(
                    b'{"detail": "that code isn\'t valid or has expired"}'))
            self.codes.discard(body["code"])
            return self._ok({"status": "paired", "api_key": "alpr_dev_secret", "device_id": "d1",
                             "device_name": body.get("name") or "Camera 1"})
        if path == "/v1/device/setup-link/verify":
            if body["token"] not in self.links or req.headers.get("X-api-key") != "alpr_dev_secret":
                raise urllib.error.HTTPError(req.full_url, 404, "x", {}, io.BytesIO(b'{"detail": "expired"}'))
            return self._ok({"ok": True})
        raise AssertionError(path)

    @staticmethod
    def _ok(obj):
        class R(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                pass
        return R(json.dumps(obj).encode())


class FakeNmcli:
    def __init__(self):
        self.saved = None

    def __call__(self, args):
        if args[:2] == ["nmcli", "-g"]:
            if self.saved is None:
                return SimpleNamespace(returncode=10, stdout="", stderr="no such connection")
            return SimpleNamespace(returncode=0, stdout=self.saved[0] if "802-11-wireless.ssid" in args else "x",
                                   stderr="")
        if args[1] == "connection" and args[2] in ("add", "modify"):
            self.saved = (args[args.index("802-11-wireless.ssid") + 1], args[args.index("wifi-sec.psk") + 1],
                          args[args.index("connection.autoconnect-priority") + 1], args[2])
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        raise AssertionError(args)


@pytest.fixture
def setup(tmp_path):
    from device.setup import Backend
    cfg = Config(home=str(tmp_path), backend_url="https://example")
    server, nmcli = FakeServer(), FakeNmcli()
    state = SetupState(cfg, Backend(cfg.backend_url, opener=server), NetworkManager(nmcli), port=8080,
                       hw="rpi-1000abc123", ip_fn=lambda: "192.168.1.50")
    from http.server import ThreadingHTTPServer
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield SimpleNamespace(cfg=cfg, server=server, nmcli=nmcli, state=state, port=httpd.server_address[1])
    httpd.shutdown()


def req(s, method, path, form=None, host="192.168.1.50", cookie=None):
    c = http.client.HTTPConnection("127.0.0.1", s.port, timeout=5)
    headers = {"Host": host}
    body = None
    if form is not None:
        body = urllib.parse.urlencode(form)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if cookie:
        headers["Cookie"] = f"dalpr_setup={cookie}"
    c.request(method, path, body=body, headers=headers)
    r = c.getresponse()
    return r.status, r.read().decode(), r.getheader("Set-Cookie"), r.getheader("Location")


def form_token(page):
    return page.split("name='t' value='")[1].split("'")[0]


def test_checkin_says_where_the_setup_page_is(setup):
    assert setup.state.checkin()
    path, body, key = setup.server.calls[-1]
    assert path == "/v1/setup/checkin" and key is None
    assert body == {"hardware_id": "rpi-1000abc123", "setup_url": "http://192.168.1.50:8080/",
                    "software_version": body["software_version"]}
    setup.state.ip_fn = lambda: None  # no network yet: nothing to say
    assert not setup.state.checkin()


def test_pair_with_portal_code_and_hotspot(setup):
    st, page, _, _ = req(setup, "GET", "/")
    assert st == 200 and "Pairing code" in page and "Hotspot name" in page
    # A wrong code shows the server's message on the page; nothing is saved.
    st, page, _, _ = req(setup, "POST", "/pair", {"t": form_token(page), "code": "zzzz-zzzz"})
    assert st == 422 and "isn&#x27;t valid" in page and setup.cfg.read_api_key() is None
    # A bad hotspot password is caught before the code is used up.
    st, page, _, _ = req(setup, "POST", "/pair", {"t": form_token(page), "code": "abcd-efgh", "ssid": "Phone",
                                                  "psk": "short"})
    assert st == 422 and "8 to 63" in page and "ABCDEFGH" in setup.server.codes
    st, page, _, _ = req(setup, "POST", "/pair", {"t": form_token(page), "code": "abcd-efgh", "name": "Civic",
                                                  "ssid": "Chris's iPhone", "psk": "hotspot-pass"})
    assert st == 200 and "Paired as Civic" in page and "saved" in page
    assert setup.cfg.read_api_key() == "alpr_dev_secret"
    assert "alpr_dev_secret" not in page  # the phone never sees the key
    redeem = [c for c in setup.server.calls if c[0] == "/v1/pairing/redeem"][-1][1]
    assert redeem["code"] == "ABCDEFGH" and redeem["hardware_id"] == "rpi-1000abc123" and redeem["name"] == "Civic"
    assert setup.nmcli.saved == ("Chris's iPhone", "hotspot-pass", "-10", "add")
    assert json.loads((setup.cfg.key_path.parent / "config.json").read_text())["device_id"] == "d1"


def test_forms_need_a_fresh_token(setup):
    st, _, _, _ = req(setup, "POST", "/pair", {"code": "abcd-efgh"})
    assert st == 400 and setup.cfg.read_api_key() is None
    _, page, _, _ = req(setup, "GET", "/")
    tok = form_token(page)
    req(setup, "POST", "/pair", {"t": tok, "code": "zzzzzzzz"})
    assert req(setup, "POST", "/pair", {"t": tok, "code": "abcd-efgh"})[0] == 400  # used once


def test_only_answers_to_its_own_address(setup):
    assert req(setup, "GET", "/", host="evil.example")[0] == 421
    assert req(setup, "GET", "/", host="dalpr.local")[0] == 200
    assert req(setup, "GET", "/", host="192.168.1.50:8080")[0] == 200


def test_paired_page_opens_only_through_a_portal_link(setup):
    setup.cfg.write_api_key("alpr_dev_secret")
    st, page, _, _ = req(setup, "GET", "/")
    assert st == 403 and "driver portal" in page and "Hotspot name" not in page
    assert req(setup, "GET", "/?t=bad-link")[0] == 403
    st, _, cookie, location = req(setup, "GET", "/?t=good-link")
    assert st == 303 and location == "/" and "HttpOnly" in cookie
    sess = cookie.split("dalpr_setup=")[1].split(";")[0]
    verify = setup.server.calls[-1]
    assert verify[0] == "/v1/device/setup-link/verify" and verify[2] == "alpr_dev_secret"
    st, page, _, _ = req(setup, "GET", "/", cookie=sess)
    assert st == 200 and "Save hotspot" in page
    st, page, _, _ = req(setup, "POST", "/hotspot", {"t": form_token(page), "ssid": "Pixel", "psk": "12345678"},
                         cookie=sess)
    assert st == 200 and "Hotspot Pixel saved" in page and "Saved hotspot: <b>Pixel</b>" in page
    # Without the session cookie, no changes.
    _, page, _, _ = req(setup, "GET", "/", cookie=sess)
    assert req(setup, "POST", "/hotspot", {"t": form_token(page), "ssid": "X", "psk": "12345678"})[0] == 403
    # Pairing again isn't offered.
    _, page, _, _ = req(setup, "GET", "/", cookie=sess)
    assert req(setup, "POST", "/pair", {"t": form_token(page), "code": "abcd-efgh"})[0] == 409


def test_check_hotspot():
    assert check_hotspot("Phone", "12345678") is None
    assert check_hotspot("", "12345678")
    assert check_hotspot("x" * 33, "12345678")
    assert check_hotspot("Phone", "1234567")
    assert check_hotspot("Phone", "x" * 64)
    assert check_hotspot("Pho\nne", "12345678")


def test_upload_key_is_read_when_needed(tmp_path):
    cfg = Config(home=str(tmp_path))
    t = HttpTransport("https://example", cfg.read_api_key)
    assert t.api_key is None and not t.available()
    cfg.write_api_key("alpr_dev_new")
    assert t.api_key == "alpr_dev_new"


class FakeLed:
    def __init__(self):
        self.calls = []

    def blink(self, **kw):
        self.calls.append(("blink", kw))

    def off(self):
        self.calls.append(("off",))

    def close(self):
        pass


def test_led_blinks_slowly_until_paired():
    fake = FakeLed()
    led = GpioLed(17, led=fake, timer=lambda s, fn: SimpleNamespace(start=lambda: None, cancel=lambda: None, daemon=True))
    led.waiting_to_pair(True)
    assert fake.calls[-1] == ("blink", {"on_time": 1.0, "off_time": 1.0, "n": None, "background": True})
    n = len(fake.calls)
    led.no_gps()
    led.healthy()
    assert len(fake.calls) == n  # no GPS flickers or heartbeat over the pairing blink
    led.paired()
    assert fake.calls[-1] == ("blink", {"on_time": 0.6, "off_time": 0.4, "n": 3, "background": True})
    assert not led._pairing


def test_setup_error_message():
    assert SetupError(404, "nope").message == "nope"
