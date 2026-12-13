"""Signed updates: verify, install, refuse, idle checks, health check and rollback."""
import io
import json
import shutil
import subprocess
import tarfile
from pathlib import Path

import pytest

from device import activity
from device.release import (MANIFEST, MANIFEST_SIG, ReleaseError, build_tar, make_manifest, manifest_bytes,
                            safe_extract, sign, verify)
from device.updater import Settings, UpdateError, Updater

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("ssh-keygen") is None, reason="needs ssh-keygen")


def keypair(d: Path, name: str):
    k = d / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(k)], check=True)
    signers = d / f"{name}.allowed"
    signers.write_text(f'alpr-release namespaces="alpr-device-release" {(d / (name + ".pub")).read_text()}')
    return k, signers


def make_source(d: Path, version: str, reqs: str = "pyserial>=3.5\n") -> Path:
    src = d / f"src-{version}"
    (src / "device").mkdir(parents=True, exist_ok=True)
    (src / "device" / "__init__.py").write_text(f'__version__ = "{version}"\n')
    (src / "device" / "x.py").write_text("print('hi')\n")
    (src / "requirements.txt").write_text(reqs)
    return src


class FakeGitHub:
    def __init__(self):
        self.assets, self.fail = {}, None

    def publish(self, src: Path, key: Path, tamper: bool = False):
        tar = build_tar(src)
        m = make_manifest(src, tar)
        mb = manifest_bytes(m)
        self.assets = {MANIFEST: mb, MANIFEST_SIG: sign(mb, key),
                       m["tarball"]: tar + (b"x" if tamper else b"")}
        return m

    def latest(self):
        if self.fail:
            raise self.fail
        return {"tag_name": "v?", "assets": [{"name": n} for n in self.assets]}

    def asset(self, release, name):
        if name not in self.assets:
            raise UpdateError(f"no {name}")
        return self.assets[name]


class FakeSystem:
    """systemctl stand-in: 'restart' starts whatever version current points at, which beats if it's good."""

    def __init__(self, s: Settings, clock, broken=()):
        self.s, self.clock, self.broken, self.calls, self.active = s, clock, set(broken), [], True

    def __call__(self, *args):
        self.calls.append(args)
        if args[0] == "restart":
            v = (Path(self.s.root) / "current" / "device" / "__init__.py").read_text().split('"')[1]
            self.active = v not in self.broken
            if self.active:
                activity.ActivityFile(self.s.activity_file, v, clock=self.clock).beat(force=True)
            return 0
        if args[0] == "is-active":
            return 0 if self.active else 3
        return 0


@pytest.fixture
def env(tmp_path):
    key, signers = keypair(tmp_path, "release")
    root = tmp_path / "opt"
    (root / "releases").mkdir(parents=True)
    old = make_source(tmp_path, "0.2.0")
    shutil.copytree(old, root / "releases" / "0.2.0")
    (root / "current").symlink_to("releases/0.2.0")
    s = Settings(root=str(root), allowed_signers=str(signers), activity_file=str(tmp_path / "activity.json"),
                 health_timeout_s=60)
    t = {"now": 1_000_000.0}
    clock = lambda: t["now"]  # noqa: E731

    def sleep(sec):
        t["now"] += sec
    gh = FakeGitHub()
    sysd = FakeSystem(s, clock)
    pips = []
    u = Updater(s, gh, systemctl=sysd, pip=lambda root, req: pips.append(req), clock=clock, sleep=sleep)
    return type("E", (), dict(u=u, s=s, gh=gh, sys=sysd, key=key, tmp=tmp_path, root=root, t=t, pips=pips))


def current(e):
    return (e.root / "current").resolve().name


def test_installs_newer_signed_release(env):
    env.gh.publish(make_source(env.tmp, "0.3.0"), env.key)
    out = env.u.run()
    assert out == {"result": "updated", "from": "0.2.0", "to": "0.3.0"}
    assert current(env) == "0.3.0"
    assert ("restart", "alpr-device") in env.sys.calls
    assert env.pips == []  # requirements unchanged: no pip
    assert env.u.state()["previous"] == "0.2.0"


def test_requirements_change_installs_packages(env):
    env.gh.publish(make_source(env.tmp, "0.3.0", reqs="pyserial>=3.6\n"), env.key)
    assert env.u.run()["result"] == "updated"
    assert len(env.pips) == 1


def test_rejects_release_signed_by_another_key(env):
    other, _ = keypair(env.tmp, "attacker")
    env.gh.publish(make_source(env.tmp, "9.9.9"), other)
    with pytest.raises(UpdateError, match="bad signature"):
        env.u.run()
    assert current(env) == "0.2.0"


def test_rejects_tampered_tarball(env):
    env.gh.publish(make_source(env.tmp, "0.3.0"), env.key, tamper=True)
    with pytest.raises(UpdateError, match="SHA-256"):
        env.u.run()
    assert current(env) == "0.2.0"


def test_rejects_edited_manifest(env):
    env.gh.publish(make_source(env.tmp, "0.3.0"), env.key)
    m = json.loads(env.gh.assets[MANIFEST])
    m["version"] = "0.4.0"
    env.gh.assets[MANIFEST] = manifest_bytes(m)
    with pytest.raises(UpdateError, match="bad signature"):
        env.u.run()


def test_no_downgrade_or_reinstall(env):
    env.gh.publish(make_source(env.tmp, "0.1.9"), env.key)
    assert env.u.run()["result"] == "up_to_date"
    env.gh.publish(make_source(env.tmp, "0.2.0"), env.key)
    assert env.u.run()["result"] == "up_to_date"
    assert not any(c[0] == "restart" for c in env.sys.calls)


def test_waits_while_moving_or_just_read_a_plate(env):
    env.gh.publish(make_source(env.tmp, "0.3.0"), env.key)
    beat = activity.ActivityFile(env.s.activity_file, "0.2.0", clock=lambda: env.t["now"])
    beat.beat(speed_mps=12.0, force=True)
    assert env.u.run()["result"] == "busy"
    beat.beat(speed_mps=0.0, force=True)
    beat.plate()
    assert env.u.run()["result"] == "busy"
    env.t["now"] += 6 * 60
    beat.beat(force=True)
    assert env.u.run()["result"] == "updated"


def test_leaves_a_stopped_service_alone(env):
    env.gh.publish(make_source(env.tmp, "0.3.0"), env.key)
    env.sys.active = False
    assert env.u.run()["result"] == "busy"
    assert current(env) == "0.2.0"


def test_check_only_changes_nothing(env):
    env.gh.publish(make_source(env.tmp, "0.3.0"), env.key)
    assert env.u.run(check_only=True) == {"result": "update_available", "installed": "0.2.0", "latest": "0.3.0"}
    assert current(env) == "0.2.0"


def test_offline_is_quiet(env):
    env.gh.fail = OSError("no route to host")
    assert env.u.run()["result"] == "offline"


def test_rolls_back_a_version_that_doesnt_come_up_and_skips_it_after(env):
    env.sys.broken.add("0.3.0")
    env.gh.publish(make_source(env.tmp, "0.3.0"), env.key)
    out = env.u.run()
    assert out["result"] == "failed_rolled_back" and out["to"] == "0.2.0"
    assert current(env) == "0.2.0"
    assert "0.3.0" in env.u.state()["bad"]
    assert env.u.run()["result"] == "skipped_bad"
    env.sys.broken.clear()
    env.gh.publish(make_source(env.tmp, "0.3.1"), env.key)
    assert env.u.run()["result"] == "updated"


def test_manual_rollback(env):
    env.gh.publish(make_source(env.tmp, "0.3.0"), env.key)
    env.u.run()
    assert env.u.rollback()["to"] == "0.2.0"
    assert current(env) == "0.2.0"


def test_old_releases_pruned(env):
    for v in ("0.3.0", "0.4.0", "0.5.0", "0.6.0"):
        env.gh.publish(make_source(env.tmp, v), env.key)
        assert env.u.run()["result"] == "updated"
    kept = sorted(p.name for p in (env.root / "releases").iterdir())
    assert "0.6.0" in kept and "0.5.0" in kept and len(kept) <= 3


def test_build_is_reproducible():
    assert build_tar(ROOT) == build_tar(ROOT)
    names = tarfile.open(fileobj=io.BytesIO(build_tar(ROOT))).getnames()
    assert "device/updater.py" in names
    assert not [n for n in names if "__pycache__" in n or n.endswith(".pyc")]


def _tar(name, **kw):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        ti = tarfile.TarInfo(name)
        for k, v in kw.items():
            setattr(ti, k, v)
        t.addfile(ti, io.BytesIO(b"") if ti.isfile() else None)
    return buf.getvalue()


@pytest.mark.parametrize("data", [_tar("../evil.py"), _tar("/etc/evil"),
                                  _tar("link", type=tarfile.SYMTYPE, linkname="/etc/passwd")])
def test_safe_extract_refuses_escapes(tmp_path, data):
    with pytest.raises(ReleaseError):
        safe_extract(data, tmp_path / "x")


def test_shipped_allowed_signers_has_no_test_key():
    # The repo's trust file must hold only the real release key (or none yet), never a test key.
    for line in (ROOT / "deploy" / "allowed_signers").read_text().splitlines():
        assert line.startswith("#") or line.startswith("alpr-release ") or not line.strip()


def test_verify_requires_namespace(env):
    data = b"hello"
    sig = sign(data, env.key)
    verify(data, sig, Path(env.s.allowed_signers))
    other_ns = env.tmp / "o.allowed"
    other_ns.write_text(Path(env.s.allowed_signers).read_text().replace("alpr-device-release", "something-else"))
    with pytest.raises(ReleaseError):
        verify(data, sig, other_ns)
