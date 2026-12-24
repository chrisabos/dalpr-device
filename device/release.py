"""Build and sign a release, and verify one. Shared by tools/make_release.py and the updater.

A release is three files attached to a GitHub release:

    alpr-device-<version>.tar     the code, as a reproducible (byte-for-byte) uncompressed tar
    manifest.json                 version, tar file name, its SHA-256, requirements.txt's SHA-256
    manifest.json.sig             SSH signature over manifest.json (ssh-keygen -Y sign)

The device trusts only the public key in /etc/alpr-device/allowed_signers, which lives on the
device and not on GitHub. Someone who takes over the GitHub account or repository can publish a
release, but devices won't install it without a signature from the offline release key.

Anyone can check a release with standard tools (see docs/UPDATES.md), and rebuild the tar from
the tagged source to confirm it holds exactly the published code.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
from pathlib import Path

SIG_NAMESPACE = "alpr-device-release"   # ssh-keygen -n: a signature for anything else won't verify
SIGNER_ID = "alpr-release"              # the principal named in allowed_signers
MANIFEST = "manifest.json"
MANIFEST_SIG = "manifest.json.sig"

# Never shipped: build output, caches, local state, big demo videos, and the model training tools, which run on a PC.
EXCLUDE_DIRS = {".git", "__pycache__", ".venv", "venv", "dist", ".pytest_cache", ".mypy_cache", ".ruff_cache",
                "trainer"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".mp4", ".sqlite3", ".egg-info")
EXCLUDE_FILES = {"api_key", "config.json", ".DS_Store"}


class ReleaseError(Exception):
    pass


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_version(s: str) -> tuple[int, int, int]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", s.strip())
    if not m:
        raise ReleaseError(f"not a version: {s!r} (want MAJOR.MINOR.PATCH)")
    return tuple(int(x) for x in m.groups())  # type: ignore[return-value]


def source_version(src: Path) -> str:
    m = re.search(r'^__version__ = "([^"]+)"', (Path(src) / "device" / "__init__.py").read_text(), re.M)
    if not m:
        raise ReleaseError(f"no __version__ in {src}/device/__init__.py")
    parse_version(m.group(1))
    return m.group(1)


def _included(rel: Path) -> bool:
    if any(p in EXCLUDE_DIRS for p in rel.parts):
        return False
    return rel.name not in EXCLUDE_FILES and not rel.name.endswith(EXCLUDE_SUFFIXES)


def list_files(src: Path) -> list[Path]:
    src = Path(src)
    out = []
    for dirpath, dirnames, filenames in os.walk(src):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDE_DIRS)
        for f in filenames:
            p = Path(dirpath) / f
            rel = p.relative_to(src)
            if p.is_symlink():
                raise ReleaseError(f"symlinks aren't allowed in a release: {rel}")
            if _included(rel):
                out.append(rel)
    return sorted(out, key=lambda r: r.as_posix())


def build_tar(src: Path) -> bytes:
    """Same source tree in, same bytes out: fixed order, owner, times and modes, no compression."""
    src = Path(src)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for rel in list_files(src):
            data = (src / rel).read_bytes()
            ti = tarfile.TarInfo(rel.as_posix())
            ti.size, ti.mtime, ti.uid, ti.gid, ti.uname, ti.gname = len(data), 0, 0, 0, "", ""
            ti.mode = 0o755 if os.access(src / rel, os.X_OK) and rel.suffix in ("", ".sh") else 0o644
            tar.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def make_manifest(src: Path, tar_bytes: bytes) -> dict:
    version = source_version(src)
    return {
        "name": "alpr-device",
        "version": version,
        "tarball": f"alpr-device-{version}.tar",
        "sha256": sha256(tar_bytes),
        "requirements_sha256": sha256((Path(src) / "requirements.txt").read_bytes()),
    }


def manifest_bytes(manifest: dict) -> bytes:
    return (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode()


def sign(data: bytes, key: Path) -> bytes:
    """ssh-keygen -Y sign with the offline release key. Prompts for its passphrase if it has one."""
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / MANIFEST
        f.write_bytes(data)
        r = subprocess.run(["ssh-keygen", "-Y", "sign", "-q", "-f", str(key), "-n", SIG_NAMESPACE, str(f)])
        if r.returncode != 0:
            raise ReleaseError("ssh-keygen could not sign the manifest")
        return (Path(d) / (MANIFEST + ".sig")).read_bytes()


def verify(data: bytes, sig: bytes, allowed_signers: Path) -> None:
    """Raise unless ``sig`` is a valid signature over ``data`` by a key in ``allowed_signers``."""
    allowed_signers = Path(allowed_signers)
    if not allowed_signers.exists():
        raise ReleaseError(f"{allowed_signers} is missing: no release key is trusted")
    with tempfile.TemporaryDirectory() as d:
        s = Path(d) / MANIFEST_SIG
        s.write_bytes(sig)
        r = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(allowed_signers), "-I", SIGNER_ID,
                            "-n", SIG_NAMESPACE, "-s", str(s)], input=data, capture_output=True)
    if r.returncode != 0:
        raise ReleaseError("bad signature on manifest: " + (r.stderr or r.stdout).decode(errors="replace").strip())


def check_manifest(m: dict) -> dict:
    for k in ("name", "version", "tarball", "sha256", "requirements_sha256"):
        if not isinstance(m.get(k), str):
            raise ReleaseError(f"manifest is missing {k}")
    if m["name"] != "alpr-device":
        raise ReleaseError(f"manifest is for {m['name']!r}, not alpr-device")
    parse_version(m["version"])
    if m["tarball"] != f"alpr-device-{m['version']}.tar":
        raise ReleaseError(f"unexpected tarball name {m['tarball']!r}")
    if not re.fullmatch(r"[0-9a-f]{64}", m["sha256"]):
        raise ReleaseError("manifest sha256 is not a SHA-256 hex digest")
    return m


def safe_extract(tar_bytes: bytes, dest: Path) -> None:
    """Extract only plain files and directories, inside ``dest``, without setuid bits."""
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=False)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tar:
        members = tar.getmembers()
        for m in members:
            p = Path(m.name)
            if p.is_absolute() or ".." in p.parts or m.name.startswith("/"):
                raise ReleaseError(f"unsafe path in release: {m.name}")
            if not (m.isfile() or m.isdir()):
                raise ReleaseError(f"release may only hold files and folders: {m.name}")
        for m in members:
            target = dest / m.name
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as fsrc, open(target, "wb") as fdst:  # type: ignore[union-attr]
                fdst.write(fsrc.read())
            os.chmod(target, 0o755 if m.mode & 0o111 else 0o644)
