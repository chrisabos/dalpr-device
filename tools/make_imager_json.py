"""Write the Raspberry Pi Imager list for a dalpr image, so Imager offers it with its settings
(home Wi-Fi, user, SSH) turned on.

    python tools/make_imager_json.py dalpr-0.6.0.img.xz --url https://github.com/.../dalpr-0.6.0.img.xz > dalpr-imager.json

Builders then open Imager's settings (App options > Content repository > Use custom file or URL)
and point it at the JSON's URL, or run `rpi-imager --repo <URL>`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
import sys
from datetime import date


def sizes(path: str) -> dict:
    """Download size and hash of the .xz, and the size and hash of the image inside it."""
    dl, ex = hashlib.sha256(), hashlib.sha256()
    dl_n = ex_n = 0
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            dl.update(chunk)
            dl_n += len(chunk)
    with lzma.open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            ex.update(chunk)
            ex_n += len(chunk)
    return {"image_download_size": dl_n, "image_download_sha256": dl.hexdigest(),
            "extract_size": ex_n, "extract_sha256": ex.hexdigest()}


def entry(version: str, url: str, info: dict, released: str) -> dict:
    return {
        "name": f"dalpr camera {version}",
        "description": "Raspberry Pi OS Lite (64-bit) with the dalpr camera software. Set your home Wi-Fi "
                       "in the settings, then add the camera in the driver portal.",
        "url": url,
        "release_date": released,
        # Bookworm images take Imager's settings through firstrun.sh.
        "init_format": "systemd",
        "devices": ["pi4-64bit", "pi5-64bit"],
        **info,
    }


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("image", help="the .img.xz pi-gen made")
    ap.add_argument("--url", required=True, help="where builders download it (the GitHub release asset)")
    ap.add_argument("--version", required=True)
    ap.add_argument("--date", default=date.today().isoformat())
    a = ap.parse_args(argv)
    doc = {"imager": {"latest_version": "2.0.0"},
           "os_list": [entry(a.version, a.url, sizes(a.image), a.date)]}
    json.dump(doc, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
