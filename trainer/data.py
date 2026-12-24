"""The photo sets both trainers use.

A set is a folder (or a zip of one, as the admin portal exports it) with ``images/`` and:

* whole photos for the finder: ``photos.csv`` (image_path, split, light, ...), one row for every checked photo,
  also those with no plate in them, and ``boxes.csv`` (image_path, x1, y1, x2, y2, readable), one row per plate.
  The corners are fractions of the photo. ``readable`` is 0 for a plate too small or blurred to read.
* plate photos for the reader: ``train.csv`` and ``val.csv`` (image_path, plate_text, plate_region), and
  ``cropped`` = 1 where the picture is just the plate, not the car around it.
"""
from __future__ import annotations

import csv
import hashlib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

WORK = Path(__file__).parent / "work"   # for zips, public photos and results: skipped by git and by releases


@dataclass
class Photo:
    path: Path
    split: str                                  # "train" or "val"
    boxes: list[tuple] = field(default_factory=list)  # (x1, y1, x2, y2, readable), corners as fractions
    light: str = ""


@dataclass
class Plate:
    path: Path
    split: str
    text: str
    cropped: bool = False                       # the picture is just the plate, not the car around it


def folder(source: str | Path) -> Path:
    """``source`` itself, or the folder it is unpacked to if it is a zip."""
    p = Path(source)
    if p.is_dir():
        return p
    if not p.is_file():
        raise SystemExit(f"no such folder or zip: {p}")
    stamp = p.stat()
    out = p.with_name(f"{p.stem}-{hashlib.sha256(f'{stamp.st_size} {stamp.st_mtime_ns}'.encode()).hexdigest()[:8]}")
    if not (out / ".done").exists():
        with zipfile.ZipFile(p) as z:
            z.extractall(out)  # drops ".." and absolute paths
        (out / ".done").touch()
    return out


def _rows(p: Path) -> list[dict]:
    if not p.exists():
        return []
    with open(p, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def photos(source) -> list[Photo]:
    root = folder(source)
    out = {r["image_path"]: Photo(root / r["image_path"], r["split"], light=r.get("light") or "")
           for r in _rows(root / "photos.csv")}
    if not out:
        raise SystemExit(f"{source}: no photos.csv, so this is not a set of whole photos")
    for r in _rows(root / "boxes.csv"):
        out[r["image_path"]].boxes.append((*(float(r[k]) for k in ("x1", "y1", "x2", "y2")), r["readable"] == "1"))
    return list(out.values())


def plates(source) -> list[Plate]:
    root = folder(source)
    out = [Plate(root / r["image_path"], split, r["plate_text"], r.get("cropped") == "1")
           for split in ("train", "val") for r in _rows(root / f"{split}.csv")]
    if not out:
        raise SystemExit(f"{source}: no train.csv or val.csv, so this is not a set of labeled plates")
    return out


def write_photos(root: Path, items: list[tuple]) -> None:
    """``items``: (image_path relative to root, split, [(x1, y1, x2, y2, readable)])."""
    with open(root / "photos.csv", "w", newline="") as a, open(root / "boxes.csv", "w", newline="") as b:
        ps, bs = csv.writer(a), csv.writer(b)
        ps.writerow(["image_path", "split"])
        bs.writerow(["image_path", "x1", "y1", "x2", "y2", "readable"])
        for name, split, boxes in items:
            ps.writerow([name, split])
            for *xy, readable in boxes:
                bs.writerow([name, *(f"{v:.5f}" for v in xy), int(readable)])


def sign_test(better: int, worse: int) -> float:
    """How likely a split at least this uneven would be if the two models were equally good (two-sided)."""
    from math import comb

    n = better + worse
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(comb(n, k) for k in range(max(better, worse), n + 1)) / 2 ** n)


def iou(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    if w <= 0 or h <= 0:
        return 0.0
    inter = w * h
    return inter / ((a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter)
