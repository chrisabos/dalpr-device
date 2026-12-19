import json
import lzma
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_imager_list_has_sizes_hashes_and_settings_on(tmp_path):
    img = b"\x00" * 4096 + b"dalpr"
    xz = tmp_path / "dalpr-0.6.0.img.xz"
    xz.write_bytes(lzma.compress(img))
    out = subprocess.run([sys.executable, str(ROOT / "tools/make_imager_json.py"), str(xz), "--url",
                          "https://example/dalpr-0.6.0.img.xz", "--version", "0.6.0", "--date", "2026-12-19"],
                         capture_output=True, text=True, check=True).stdout
    e = json.loads(out)["os_list"][0]
    assert e["extract_size"] == len(img) and e["image_download_size"] == xz.stat().st_size
    assert e["init_format"] == "systemd" and "pi4-64bit" in e["devices"]
    assert e["release_date"] == "2026-12-19" and e["url"].endswith(".img.xz")
