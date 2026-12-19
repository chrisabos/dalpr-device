"""Phone-only setup: pair the camera and set the phone hotspot from a page on home Wi-Fi.

The builder sets home Wi-Fi in Raspberry Pi Imager when flashing, so the camera boots online. This
runs as its own small service (``python -m device setup-server``, deploy/alpr-setup.service):

* every minute it checks in with the server, saying where its setup page is on the home network
  (``http://<its LAN address>/``). The driver portal links a driver on the same internet connection
  to that page.
* the page takes the pairing code the driver portal showed, a name, and optionally the phone hotspot.
  The camera trades the code for its own key (``POST /v1/pairing/redeem``); the phone never sees it.
* once paired, the page opens only through a short-lived link from the driver portal (the camera
  checks the link's token with the server), so a guest on the home Wi-Fi can't change it.

The hotspot is saved as a second NetworkManager connection with a lower priority than home Wi-Fi.
NetworkManager needs deploy/51-alpr-network.rules (polkit) to let the ``alpr`` user do that.

Changing home Wi-Fi or starting over: reflash the card. The server retires the old entry when the
same hardware pairs again.
"""
from __future__ import annotations

import html
import ipaddress
import json
import logging
import re
import secrets
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__

log = logging.getLogger("alpr.setup")

HOTSPOT_CONNECTION = "dalpr-hotspot"
SESSION_S = 15 * 60


def hardware_id() -> str:
    """The Pi's serial number: stays the same when the card is reflashed, so the server can replace
    the camera's old entry. Falls back to the machine id off a Pi."""
    for path in ("/sys/firmware/devicetree/base/serial-number",):
        try:
            s = Path(path).read_bytes().strip(b"\x00\n ").decode()
            if s:
                return "rpi-" + s.lstrip("0")
        except OSError:
            pass
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("Serial") and ":" in line:
                s = line.split(":", 1)[1].strip().lstrip("0")
                if s:
                    return "rpi-" + s
    except OSError:
        pass
    try:
        return "mid-" + Path("/etc/machine-id").read_text().strip()
    except OSError:
        return "unknown-" + socket.gethostname()


def lan_ip() -> str | None:
    """This camera's address on the local network (the route the default gateway uses)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # TEST-NET: nothing is sent, this only picks the outgoing interface
        ip = s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return None
    return ip if a.is_private and not a.is_loopback else None


class Backend:
    """The few server calls setup needs. ``opener`` is swappable in tests."""

    def __init__(self, base_url: str, timeout: float = 15.0, opener=None):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self._open = opener or urllib.request.urlopen

    def post(self, path: str, body: dict, api_key: str | None = None) -> dict:
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Device-Version": __version__})
        if api_key:
            req.add_header("X-API-Key", api_key)
        try:
            with self._open(req, timeout=self.timeout) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read() or b"{}").get("detail")
            except Exception:
                detail = None
            raise SetupError(e.code, detail if isinstance(detail, str) else f"server said {e.code}") from e
        except (urllib.error.URLError, socket.timeout, ConnectionError, OSError) as e:
            raise SetupError(0, "can't reach the server; check the camera is on your home Wi-Fi") from e


class SetupError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


class NetworkManager:
    """Saves the phone hotspot through nmcli. ``run`` is swappable in tests."""

    def __init__(self, run=None):
        self._run = run or self._nmcli

    @staticmethod
    def _nmcli(args):
        try:
            return subprocess.run(args, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError) as e:  # no NetworkManager (not a Pi), or it hung
            return subprocess.CompletedProcess(args, 127, "", str(e))

    def hotspot_ssid(self) -> str | None:
        r = self._run(["nmcli", "-g", "802-11-wireless.ssid", "connection", "show", HOTSPOT_CONNECTION])
        return r.stdout.strip() or None if r.returncode == 0 else None

    def save_hotspot(self, ssid: str, password: str) -> None:
        exists = self._run(["nmcli", "-g", "connection.id", "connection", "show", HOTSPOT_CONNECTION]).returncode == 0
        settings = ["802-11-wireless.ssid", ssid, "wifi-sec.key-mgmt", "wpa-psk", "wifi-sec.psk", password,
                    "connection.autoconnect", "yes", "connection.autoconnect-priority", "-10"]
        if exists:
            args = ["nmcli", "connection", "modify", HOTSPOT_CONNECTION, *settings]
        else:
            args = ["nmcli", "connection", "add", "type", "wifi", "con-name", HOTSPOT_CONNECTION, "ifname", "*",
                    *settings]
        r = self._run(args)
        if r.returncode != 0:
            raise SetupError(500, "couldn't save the hotspot: " + (r.stderr or r.stdout or "nmcli failed").strip()[:200])

    def forget_hotspot(self) -> None:
        self._run(["nmcli", "connection", "delete", HOTSPOT_CONNECTION])


def check_hotspot(ssid: str, password: str) -> str | None:
    """What's wrong with a hotspot name and password, or None."""
    if not ssid:
        return "type the hotspot's name"
    if len(ssid.encode()) > 32:
        return "a Wi-Fi name is at most 32 characters"
    if not 8 <= len(password) <= 63:
        return "a hotspot password is 8 to 63 characters"
    if any(ord(c) < 32 for c in ssid + password):
        return "the name or password has a character Wi-Fi doesn't allow"
    return None


class SetupState:
    """Everything the page does, apart from HTTP, so it can be tested without a socket."""

    def __init__(self, cfg, backend: Backend | None = None, nm: NetworkManager | None = None, port: int = 80,
                 clock=time.monotonic, hw: str | None = None, ip_fn=lan_ip):
        self.cfg, self.port, self.clock = cfg, port, clock
        self.backend = backend or Backend(cfg.backend_url, cfg.http_timeout_s)
        self.nm = nm or NetworkManager()
        self.hw = hw or hardware_id()
        self.ip_fn = ip_fn
        self.sessions: dict[str, float] = {}   # cookie -> expiry, after a valid portal link
        self.csrf: dict[str, float] = {}       # form tokens -> expiry
        self.lock = threading.Lock()
        self.last_checkin: dict | None = None

    # --- state ---
    @property
    def paired(self) -> bool:
        return self.cfg.read_api_key() is not None

    def setup_url(self) -> str | None:
        ip = self.ip_fn()
        if not ip:
            return None
        return f"http://{ip}" + ("" if self.port == 80 else f":{self.port}") + "/"

    def checkin(self) -> bool:
        url = self.setup_url()
        if not url:
            return False
        try:
            self.last_checkin = self.backend.post("/v1/setup/checkin", {
                "hardware_id": self.hw, "setup_url": url, "software_version": __version__})
            return True
        except SetupError as e:
            log.info("check-in failed: %s", e.message)
            return False

    # --- tokens ---
    def _new(self, store: dict) -> str:
        now = self.clock()
        with self.lock:
            for k in [k for k, t in store.items() if t < now]:
                del store[k]
            tok = secrets.token_urlsafe(24)
            store[tok] = now + SESSION_S
            return tok

    def _valid(self, store: dict, tok: str | None, consume: bool = False) -> bool:
        with self.lock:
            t = store.get(tok or "")
            ok = t is not None and t > self.clock()
            if ok and consume:
                del store[tok]
            return ok

    def new_form_token(self) -> str:
        return self._new(self.csrf)

    def check_form_token(self, tok: str | None) -> bool:
        return self._valid(self.csrf, tok, consume=True)

    def open_session(self, link_token: str) -> str:
        """A paired camera's page opens only through a portal link; the server checks it's for this camera."""
        self.backend.post("/v1/device/setup-link/verify", {"token": link_token}, api_key=self.cfg.read_api_key())
        return self._new(self.sessions)

    def has_session(self, cookie: str | None) -> bool:
        return self._valid(self.sessions, cookie)

    # --- actions ---
    def pair(self, code: str, name: str) -> dict:
        if self.paired:
            raise SetupError(409, "this camera is already paired")
        code = re.sub(r"[^A-Za-z0-9]", "", code or "").upper()
        if len(code) != 8:
            raise SetupError(422, "the code has 8 letters and numbers, like ABCD-EFGH")
        r = self.backend.post("/v1/pairing/redeem", {"code": code, "hardware_id": self.hw,
                                                     "software_version": __version__, "name": (name or "").strip()[:64] or None})
        self.cfg.write_api_key(r["api_key"])
        self.cfg.device_id = r.get("device_id") or self.cfg.device_id
        try:
            self.cfg.save()
        except OSError as e:
            log.warning("paired, but couldn't save config: %s", e)
        log.info("paired as %s", r.get("device_name"))
        return r

    def save_hotspot(self, ssid: str, password: str) -> None:
        why = check_hotspot(ssid, password)
        if why:
            raise SetupError(422, why)
        self.nm.save_hotspot(ssid, password)


# ---------------------------------------------------------------- the page

CSS = """body{font:16px/1.45 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f3f4f6;color:#111}
main{max-width:520px;margin:0 auto;padding:20px}h1{font-size:22px}.card{background:#fff;border:1px solid #e5e7eb;
border-radius:10px;padding:16px 18px;margin:14px 0}label{display:block;margin:12px 0 4px;font-weight:600}
input{width:100%;box-sizing:border-box;font-size:17px;padding:10px;border:1px solid #9ca3af;border-radius:8px}
.code{font-family:ui-monospace,Menlo,monospace;text-transform:uppercase;letter-spacing:.12em;font-size:22px}
button{margin-top:16px;font-size:17px;padding:11px 18px;border:0;border-radius:8px;background:#1e4b8f;color:#fff}
.muted{color:#4b5563;font-size:14px}.ok{color:#166534;font-weight:600}.err{color:#b91c1c;font-weight:600}"""


def _page(title: str, *parts: str) -> bytes:
    return ("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' "
            "content='width=device-width,initial-scale=1'><meta name='referrer' content='no-referrer'>"
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head><body><main>"
            f"<h1>{html.escape(title)}</h1>{''.join(parts)}</main></body></html>").encode()


def _hotspot_fields(current: str | None) -> str:
    now = (f"<p class='muted'>Saved hotspot: <b>{html.escape(current)}</b>. Fill in both boxes to replace it.</p>"
           if current else "<p class='muted'>Optional. Lets the camera upload on the road through your phone. "
           "Leave it empty to upload only at home.</p>")
    return (f"{now}<label for='ssid'>Hotspot name</label><input id='ssid' name='ssid' autocomplete='off' "
            "autocapitalize='none' spellcheck='false'><label for='psk'>Hotspot password</label>"
            "<input id='psk' name='psk' type='password' autocomplete='off'>")


def pair_page(state: SetupState, error: str | None = None) -> bytes:
    tok = state.new_form_token()
    return _page("Set up your dalpr camera",
                 f"<p class='err'>{html.escape(error)}</p>" if error else "",
                 "<form method='post' action='/pair' class='card'>",
                 f"<input type='hidden' name='t' value='{tok}'>",
                 "<label for='code'>Pairing code from the driver portal</label>",
                 "<input id='code' name='code' class='code' required maxlength='10' placeholder='ABCD-EFGH' "
                 "autocomplete='off' autocapitalize='characters' spellcheck='false'>",
                 "<label for='name'>Name this camera (optional)</label>",
                 "<input id='name' name='name' maxlength='64' placeholder='e.g. Civic'>",
                 "<h2>Phone hotspot</h2>", _hotspot_fields(state.nm.hotspot_ssid()),
                 "<button type='submit'>Pair camera</button></form>",
                 f"<p class='muted'>Camera …{html.escape(state.hw[-6:])}, software {__version__}.</p>")


def hotspot_page(state: SetupState, note: str | None = None, error: str | None = None) -> bytes:
    tok = state.new_form_token()
    return _page("Camera settings",
                 f"<p class='ok'>{html.escape(note)}</p>" if note else "",
                 f"<p class='err'>{html.escape(error)}</p>" if error else "",
                 "<form method='post' action='/hotspot' class='card'>",
                 f"<input type='hidden' name='t' value='{tok}'>",
                 "<h2>Phone hotspot</h2>", _hotspot_fields(state.nm.hotspot_ssid()),
                 "<button type='submit'>Save hotspot</button></form>",
                 "<p class='muted'>To change your home Wi-Fi, reflash the camera's card and add it again in the "
                 "driver portal.</p>")


def locked_page() -> bytes:
    return _page("This camera is paired",
                 "<p>To change its settings, open the driver portal on this phone, go to Cameras and tap "
                 "<b>Hotspot</b> next to this camera. That opens this page for 15 minutes.</p>")


def make_handler(state: SetupState):
    hostname = socket.gethostname().lower()

    class Handler(BaseHTTPRequestHandler):
        server_version = "dalpr-setup"
        sys_version = ""

        def log_message(self, fmt, *args):  # no request lines (or link tokens) in the journal
            pass

        def _host_ok(self) -> bool:
            # Only answer to our own address or .local name, so a web page elsewhere can't reach this
            # page through a DNS trick.
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            if host in ("dalpr.local", f"{hostname}.local", "localhost"):
                return True
            try:
                return ipaddress.ip_address(host).is_private
            except ValueError:
                return False

        def _send(self, body: bytes, status: int = 200, cookie: str | None = None, location: str | None = None):
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
            if cookie:
                self.send_header("Set-Cookie", f"dalpr_setup={cookie}; HttpOnly; SameSite=Strict; Path=/; Max-Age={SESSION_S}")
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _cookie(self) -> str | None:
            m = re.search(r"(?:^|;\s*)dalpr_setup=([A-Za-z0-9_-]+)", self.headers.get("Cookie") or "")
            return m.group(1) if m else None

        def do_GET(self):
            if not self._host_ok():
                return self._send(b"wrong host", 421)
            u = urllib.parse.urlsplit(self.path)
            if u.path == "/status":
                body = json.dumps({"paired": state.paired, "version": __version__}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
            if u.path != "/":
                return self._send(b"not found", 404)
            if not state.paired:
                return self._send(pair_page(state))
            link = urllib.parse.parse_qs(u.query).get("t", [None])[0]
            if link:
                try:
                    cookie = state.open_session(link)
                except SetupError as e:
                    return self._send(_page("Link didn't work", f"<p class='err'>{html.escape(e.message)}</p>"), 403)
                return self._send(b"", 303, cookie=cookie, location="/")  # drop the token from the address bar
            if state.has_session(self._cookie()):
                return self._send(hotspot_page(state))
            return self._send(locked_page(), 403)

        def do_POST(self):
            if not self._host_ok():
                return self._send(b"wrong host", 421)
            n = int(self.headers.get("Content-Length") or 0)
            if n > 4096:
                return self._send(b"too large", 413)
            form = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(n).decode("utf-8", "replace")).items()}
            path = urllib.parse.urlsplit(self.path).path
            if not state.check_form_token(form.get("t")):
                return self._send(_page("Page expired", "<p>Go back, reload the page and try again.</p>"), 400)
            ssid, psk = form.get("ssid", "").strip(), form.get("psk", "")
            if path == "/pair":
                if state.paired:
                    return self._send(locked_page(), 409)
                if ssid or psk:
                    why = check_hotspot(ssid, psk)
                    if why:
                        return self._send(pair_page(state, f"Hotspot: {why}."), 422)
                try:
                    r = state.pair(form.get("code", ""), form.get("name", ""))
                except SetupError as e:
                    return self._send(pair_page(state, e.message), 422 if e.status else 503)
                extra = ""
                if ssid:
                    try:
                        state.save_hotspot(ssid, psk)
                        extra = f"<p>Hotspot <b>{html.escape(ssid)}</b> saved.</p>"
                    except SetupError as e:
                        extra = f"<p class='err'>Paired, but the hotspot wasn't saved: {html.escape(e.message)}</p>"
                state.checkin()
                return self._send(_page("Camera paired",
                                        f"<p class='ok'>Paired as {html.escape(r.get('device_name') or 'your camera')}.</p>",
                                        extra, "<p>The light gives three long blinks. Go back to the driver portal: "
                                        "it shows the camera as online. Then put it in the car.</p>"))
            if path == "/hotspot":
                if not state.has_session(self._cookie()):
                    return self._send(locked_page(), 403)
                try:
                    state.save_hotspot(ssid, psk)
                except SetupError as e:
                    return self._send(hotspot_page(state, error=e.message), 422)
                return self._send(hotspot_page(state, note=f"Hotspot {ssid} saved."))
            return self._send(b"not found", 404)

    return Handler


def serve(cfg, port: int = 80, host: str = "0.0.0.0", stop: threading.Event | None = None,
          state: SetupState | None = None) -> None:
    state = state or SetupState(cfg, port=port)
    stop = stop or threading.Event()
    httpd = ThreadingHTTPServer((host, port), make_handler(state))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    log.info("setup page on port %d; camera %s; %s", port, state.hw, "paired" if state.paired else "waiting to be paired")
    try:
        while not stop.is_set():
            state.checkin()
            stop.wait(60 if not state.paired else 300)
    finally:
        httpd.shutdown()
