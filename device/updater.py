"""Automatic, signed updates from GitHub releases.

Runs as root from the ``alpr-update.timer`` systemd timer (every 30 minutes, and 5 minutes after
boot). Each run:

1. Does nothing unless the device is idle: the ``alpr-device`` service is running, the car isn't
   moving (GPS speed under 1 m/s, or no fix), and no plate was read in the last 5 minutes.
2. Asks GitHub for the latest release. No network means it quietly tries again next time.
3. Verifies ``manifest.json`` against the release key in /etc/alpr-device/allowed_signers, refuses
   anything that isn't newer than what's installed, downloads the tar and checks its SHA-256.
4. Unpacks it to /opt/alpr-device/releases/<version>, installs Python packages only if
   requirements.txt changed, points /opt/alpr-device/current at it, and restarts the service.
5. Waits for the new version's heartbeat. If it doesn't come up, it switches back to the previous
   version, restarts that, and never retries the failed version.

What an update never touches: /var/lib/alpr-device (the queue, config.json, the API key),
/etc/alpr-device (the trusted key and these settings), and the systemd units with their
Environment= settings (the blocked states, LED pin and so on). Settings for the updater come only
from root-owned /etc/alpr-device/update.json, never from the device's own writable config.

    python -m device update            # what the timer runs
    python -m device update --check    # say what it would do, change nothing
    python -m device update --force    # skip the idle check (and retry a version marked bad)
    python -m device update --rollback # go back to the previous version now
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import activity
from .release import (MANIFEST, MANIFEST_SIG, ReleaseError, check_manifest, parse_version, safe_extract,
                      sha256, source_version, verify)

log = logging.getLogger("alpr.update")

MAX_DOWNLOAD = 50 * 1024 * 1024


@dataclass
class Settings:
    repo: str = "chrisabos/dalpr-device"
    enabled: bool = True
    root: str = "/opt/alpr-device"
    allowed_signers: str = "/etc/alpr-device/allowed_signers"
    token_file: str = "/etc/alpr-device/github_token"   # only needed while the repository is private
    service: str = "alpr-device"
    activity_file: str = "/var/lib/alpr-device/activity.json"
    idle_minutes: float = 5.0          # no plate read for this long
    max_speed_mps: float = 1.0         # and slower than this (about 2 mph)
    heartbeat_stale_s: float = 60.0    # an older heartbeat means the device isn't running
    health_timeout_s: float = 300.0    # time for a new version to load its models and beat
    keep_releases: int = 3

    @classmethod
    def load(cls, path: str | os.PathLike = "/etc/alpr-device/update.json") -> "Settings":
        p = Path(path)
        data = json.loads(p.read_text()) if p.exists() else {}
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in data.items() if k in known})


class UpdateError(Exception):
    pass


# ---------------------------------------------------------------- GitHub


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class GitHub:
    """Latest release and its assets. Public repositories need no token."""

    def __init__(self, repo: str, token: str | None = None, timeout: float = 30):
        self.repo, self.token, self.timeout = repo, token, timeout

    def _get(self, url: str, accept: str, auth: bool = True) -> bytes:
        h = {"Accept": accept, "User-Agent": "alpr-device-updater", "X-GitHub-Api-Version": "2022-11-28"}
        if self.token and auth:
            h["Authorization"] = f"Bearer {self.token}"
        opener = urllib.request.build_opener(_NoRedirect)
        try:
            r = opener.open(urllib.request.Request(url, headers=h), timeout=self.timeout)
        except urllib.error.HTTPError as e:
            if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                # Asset downloads redirect to a storage host: follow without our token.
                return self._get(e.headers["Location"], accept, auth=False)
            raise
        with r:
            data = r.read(MAX_DOWNLOAD + 1)
        if len(data) > MAX_DOWNLOAD:
            raise UpdateError(f"download larger than {MAX_DOWNLOAD} bytes: {url}")
        return data

    def latest(self) -> dict:
        return json.loads(self._get(f"https://api.github.com/repos/{self.repo}/releases/latest",
                                    "application/vnd.github+json"))

    def asset(self, release: dict, name: str) -> bytes:
        for a in release.get("assets", []):
            if a.get("name") == name:
                if self.token:
                    return self._get(a["url"], "application/octet-stream")
                return self._get(a["browser_download_url"], "application/octet-stream")
        raise UpdateError(f"release {release.get('tag_name')} has no {name}")


# ---------------------------------------------------------------- system


def systemctl(*args: str) -> int:
    return subprocess.run(["systemctl", *args], capture_output=True).returncode


def pip_install(root: Path, requirements: Path) -> None:
    r = subprocess.run([str(root / ".venv" / "bin" / "pip"), "install", "--quiet", "--disable-pip-version-check",
                        "--only-binary=:all:", "-r", str(requirements)], capture_output=True)
    if r.returncode != 0:
        raise UpdateError("pip install failed: " + r.stderr.decode(errors="replace")[-800:])


# ---------------------------------------------------------------- updater


@dataclass
class Updater:
    s: Settings
    source: object                        # GitHub, or a stand-in in tests
    systemctl: object = systemctl
    pip: object = pip_install
    clock: object = time.time
    sleep: object = time.sleep
    notes: list = field(default_factory=list)

    @property
    def root(self) -> Path:
        return Path(self.s.root)

    @property
    def current_link(self) -> Path:
        return self.root / "current"

    # ---- state kept beside the releases (root-owned) ----
    def _state_path(self) -> Path:
        return self.root / "update-state.json"

    def state(self) -> dict:
        try:
            return json.loads(self._state_path().read_text())
        except (OSError, ValueError):
            return {}

    def _save_state(self, **kw) -> None:
        st = self.state()
        st.update(kw)
        tmp = self._state_path().with_suffix(".tmp")
        tmp.write_text(json.dumps(st, indent=2))
        os.replace(tmp, self._state_path())

    def current_dir(self) -> Path | None:
        return self.current_link.resolve() if self.current_link.is_symlink() else None

    def current_version(self) -> str:
        d = self.current_dir()
        if d is None:
            raise UpdateError(f"{self.current_link} is not set up; run deploy/install-updater.sh once")
        return source_version(d)

    # ---- idle ----
    def idle(self) -> tuple[bool, str]:
        if self.systemctl("is-active", "--quiet", self.s.service) != 0:
            return False, f"{self.s.service} isn't running (stopped by hand?); not touching it"
        a = activity.read(self.s.activity_file)
        now = self.clock()
        if a is None or now - float(a.get("t", 0)) > self.s.heartbeat_stale_s:
            return True, "device running but not processing frames"
        speed = a.get("speed_mps")
        if speed is not None and speed >= self.s.max_speed_mps:
            return False, f"moving ({speed:.1f} m/s)"
        lp = a.get("last_plate")
        if lp is not None and now - lp < self.s.idle_minutes * 60:
            return False, f"read a plate {int(now - lp)} s ago"
        return True, "idle"

    # ---- switching ----
    def _point_current_at(self, target: Path) -> None:
        tmp = self.root / "current.tmp"
        if tmp.is_symlink() or tmp.exists():
            tmp.unlink()
        tmp.symlink_to(Path("releases") / target.name)
        os.replace(tmp, self.current_link)

    def _healthy(self, version: str, since: float) -> bool:
        deadline = self.clock() + self.s.health_timeout_s
        while self.clock() < deadline:
            a = activity.read(self.s.activity_file)
            if (a and a.get("version") == version and float(a.get("started", 0)) >= since - 1
                    and self.systemctl("is-active", "--quiet", self.s.service) == 0):
                # Up and beating: make sure it stays up past the first few seconds.
                self.sleep(20)
                b = activity.read(self.s.activity_file) or {}
                return (self.systemctl("is-active", "--quiet", self.s.service) == 0
                        and b.get("pid") == a.get("pid"))
            self.sleep(5)
        return False

    def _prune(self) -> None:
        rel = self.root / "releases"
        keep = {self.current_dir()}
        prev = self.state().get("previous")
        if prev:
            keep.add((rel / prev).resolve())
        dirs = sorted((d for d in rel.iterdir() if d.is_dir() and not d.name.startswith(".")),
                      key=lambda d: d.stat().st_mtime, reverse=True)
        for d in dirs[self.s.keep_releases:]:
            if d.resolve() not in keep:
                shutil.rmtree(d, ignore_errors=True)

    def rollback(self, reason: str = "requested") -> dict:
        prev = self.state().get("previous")
        target = self.root / "releases" / prev if prev else None
        if not target or not target.is_dir():
            raise UpdateError("no previous version to go back to")
        bad = self.current_dir()
        self._point_current_at(target)
        self.systemctl("restart", self.s.service)
        self._save_state(previous=None)
        log.warning("rolled back to %s (%s)", prev, reason)
        return {"result": "rolled_back", "to": prev, "from": bad.name if bad else None, "reason": reason}

    # ---- the whole run ----
    def run(self, force: bool = False, check_only: bool = False) -> dict:
        if not self.s.enabled and not force:
            return {"result": "disabled"}
        current = self.current_version()
        if not force and not check_only:
            ok, why = self.idle()
            if not ok:
                return {"result": "busy", "why": why, "installed": current}
        try:
            release = self.source.latest()
            mbytes = self.source.asset(release, MANIFEST)
            sig = self.source.asset(release, MANIFEST_SIG)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {"result": "no_release", "installed": current}
            return {"result": "offline", "why": f"GitHub answered {e.code}", "installed": current}
        except (OSError, urllib.error.URLError) as e:
            return {"result": "offline", "why": str(e), "installed": current}
        self._save_state(last_check=self.clock())
        try:
            verify(mbytes, sig, Path(self.s.allowed_signers))
            m = check_manifest(json.loads(mbytes))
        except (ReleaseError, ValueError) as e:
            self._save_state(last_error=str(e))
            raise UpdateError(str(e))
        new = m["version"]
        if parse_version(new) <= parse_version(current):
            return {"result": "up_to_date", "installed": current, "latest": new}
        if new in self.state().get("bad", []) and not force:
            return {"result": "skipped_bad", "installed": current, "latest": new}
        if check_only:
            return {"result": "update_available", "installed": current, "latest": new}

        tar = self.source.asset(release, m["tarball"])
        if sha256(tar) != m["sha256"]:
            raise UpdateError(f"{m['tarball']} doesn't match the signed SHA-256; not installing")

        rel = self.root / "releases"
        rel.mkdir(exist_ok=True)
        staging = rel / f".staging-{new}"
        shutil.rmtree(staging, ignore_errors=True)
        safe_extract(tar, staging)
        if source_version(staging) != new:
            shutil.rmtree(staging, ignore_errors=True)
            raise UpdateError("tar's device/__init__.py version doesn't match the manifest")
        cur_dir = self.current_dir()
        if sha256((staging / "requirements.txt").read_bytes()) != sha256((cur_dir / "requirements.txt").read_bytes()):
            log.info("requirements.txt changed; installing packages")
            try:
                self.pip(self.root, staging / "requirements.txt")
            except UpdateError:
                shutil.rmtree(staging, ignore_errors=True)
                raise
        target = rel / new
        shutil.rmtree(target, ignore_errors=True)
        os.replace(staging, target)

        since = self.clock()
        self._point_current_at(target)
        self._save_state(previous=cur_dir.name)
        log.info("switched %s -> %s; restarting %s", current, new, self.s.service)
        self.systemctl("restart", self.s.service)
        if not self._healthy(new, since):
            out = self.rollback(f"{new} didn't come up")
            self._save_state(bad=sorted(set(self.state().get("bad", [])) | {new}), last_error=f"{new} failed health check")
            return {**out, "result": "failed_rolled_back", "latest": new}
        self._save_state(installed=new, last_error=None)
        self._prune()
        return {"result": "updated", "from": current, "to": new}


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="python -m device update")
    ap.add_argument("--settings", default="/etc/alpr-device/update.json")
    ap.add_argument("--check", action="store_true", help="report only; change nothing")
    ap.add_argument("--force", action="store_true", help="skip the idle check and retry a failed version")
    ap.add_argument("--rollback", action="store_true", help="switch back to the previous version")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    s = Settings.load(a.settings)
    tf = Path(s.token_file)
    token = tf.read_text().strip() if tf.exists() else None
    u = Updater(s, GitHub(s.repo, token))
    try:
        out = u.rollback() if a.rollback else u.run(force=a.force, check_only=a.check)
    except (UpdateError, ReleaseError) as e:
        print(json.dumps({"result": "error", "why": str(e)}))
        return 1
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
