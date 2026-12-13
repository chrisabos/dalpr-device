"""Build, sign and check a release. Run from a clean checkout of the tag you're releasing.

    python tools/make_release.py --key ~/.ssh/alpr-release            # writes dist/: tar, manifest, signature
    gh release create v0.2.0 dist/* --notes "..."                       # publish it

Auditors, with no key:

    python tools/make_release.py --rebuild-only                         # dist/ tar + manifest, unsigned
    sha256sum dist/alpr-device-*.tar                                    # compare with the release's manifest
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from device.release import (MANIFEST, MANIFEST_SIG, build_tar, make_manifest, manifest_bytes,  # noqa: E402
                            sign, verify)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", type=Path, help="private release key (kept offline, never on GitHub)")
    ap.add_argument("--rebuild-only", action="store_true", help="build without signing, to compare with a release")
    ap.add_argument("--out", type=Path, default=ROOT / "dist")
    a = ap.parse_args()
    if not a.key and not a.rebuild_only:
        ap.error("give --key, or --rebuild-only to build without signing")
    tar = build_tar(ROOT)
    m = make_manifest(ROOT, tar)
    a.out.mkdir(parents=True, exist_ok=True)
    (a.out / m["tarball"]).write_bytes(tar)
    mb = manifest_bytes(m)
    (a.out / MANIFEST).write_bytes(mb)
    print(f"{m['tarball']}  sha256 {m['sha256']}")
    if a.rebuild_only:
        return 0
    sig = sign(mb, a.key)
    (a.out / MANIFEST_SIG).write_bytes(sig)
    verify(mb, sig, ROOT / "deploy" / "allowed_signers")  # the key devices trust must match the one you used
    print(f"signed and verified against deploy/allowed_signers. Publish with:\n"
          f"  gh release create v{m['version']} {a.out}/{m['tarball']} {a.out}/{MANIFEST} {a.out}/{MANIFEST_SIG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
