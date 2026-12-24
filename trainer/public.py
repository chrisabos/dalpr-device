"""Download public photos with marked plates and labeled plates, as a base to train on next to your own.

    python -m trainer.public trainer/work/base

* OpenALPR's US benchmark (AGPL-3.0): 222 photos from American roads, all with their plate marked.
* OpenALPR's US plates (same source): 751 pictures of just a plate, from every state, with its text, for the reader.
* Open Images (photos CC BY 2.0, boxes CC BY 4.0): photos from all over the world with every plate marked.

Every photo is shrunk to at most 1600 px. With the default ``--limit`` it is about 1.5 GB.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import random
import urllib.request
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .data import WORK, write_photos

PLATE = "/m/01jfm_"
BOXES = {"train": "https://storage.googleapis.com/openimages/v6/oidv6-train-annotations-bbox.csv",
         "validation": "https://storage.googleapis.com/openimages/v5/validation-annotations-bbox.csv",
         "test": "https://storage.googleapis.com/openimages/v5/test-annotations-bbox.csv"}
PHOTO = "https://open-images-dataset.s3.amazonaws.com/{part}/{id}.jpg"
OPENALPR = "https://codeload.github.com/openalpr/benchmarks/zip/refs/heads/master"
LONGEST = 1600


def _shrink(data: bytes) -> bytes | None:
    import cv2
    import numpy as np

    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        return None
    f = LONGEST / max(img.shape[:2])
    if f < 1:
        img = cv2.resize(img, None, fx=f, fy=f, interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()


def open_images(out: Path, part: str, limit: int) -> list[tuple]:
    boxes, groups = defaultdict(list), set()
    print(f"Open Images {part}: reading the list of boxes")
    with urllib.request.urlopen(BOXES[part]) as r:
        for row in csv.DictReader(io.TextIOWrapper(r, "utf-8")):
            if row["LabelName"] != PLATE:
                continue
            if row["IsGroupOf"] == "1" or row["IsDepiction"] == "1":  # not one real plate per box
                groups.add(row["ImageID"])
            boxes[row["ImageID"]].append((float(row["XMin"]), float(row["YMin"]), float(row["XMax"]), float(row["YMax"]), True))
    ids = sorted(set(boxes) - groups)
    random.Random(0).shuffle(ids)
    ids = ids[:limit]

    def get(i):
        name = f"images/oi-{i}.jpg"
        if not (out / name).exists():
            try:
                with urllib.request.urlopen(PHOTO.format(part=part, id=i), timeout=60) as r:
                    data = _shrink(r.read())
            except OSError:
                return None  # a few photos have been withdrawn
            if data is None:
                return None
            (out / name).write_bytes(data)
        return name, "val" if part == "validation" else "train", boxes[i]

    with ThreadPoolExecutor(16) as pool:
        got = [g for g in pool.map(get, ids) if g]
    print(f"Open Images {part}: {len(got)} photos")
    return got


def openalpr(out: Path) -> list[tuple]:
    """The photos are the American ones, so all of them are kept for checking and none for training."""
    import cv2
    import numpy as np

    got = []
    with urllib.request.urlopen(OPENALPR) as r:
        z = zipfile.ZipFile(io.BytesIO(r.read()))
    for n in z.namelist():
        if "/endtoend/us/" not in n or not n.endswith(".txt"):
            continue
        rows = [line.split("\t") for line in z.read(n).decode().splitlines() if line.strip()]
        data = z.read(n[:-4] + ".jpg")
        h, w = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR).shape[:2]
        name = f"images/us-{Path(n).stem}.jpg"
        (out / name).write_bytes(_shrink(data))
        got.append((name, "val", [(x / w, y / h, (x + bw) / w, (y + bh) / h, True)
                                  for x, y, bw, bh in (map(int, r[1:5]) for r in rows)]))
    n = 0
    with open(out / "train.csv", "w", newline="") as a, open(out / "val.csv", "w", newline="") as b:
        sheets = {False: csv.writer(a), True: csv.writer(b)}
        for w in sheets.values():
            w.writerow(["image_path", "plate_text", "plate_region", "cropped"])
        folder = next(x for x in z.namelist() if x.endswith("/seg_and_ocr/groundtruth.csv")).removesuffix("groundtruth.csv")
        for file, state, text in csv.reader(io.StringIO(z.read(folder + "groundtruth.csv").decode())):
            name = f"images/plate-{file}"
            try:
                (out / name).write_bytes(z.read(f"{folder}usimages/{file}"))
            except KeyError:
                continue
            check = hashlib.sha256(text.encode()).digest()[0] < 102   # 40% of plates, for a steady score
            sheets[check].writerow([name, text, state.upper(), 1])
            n += 1
    print(f"OpenALPR US: {len(got)} photos and {n} plates")
    return got


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path, nargs="?", default=WORK / "base", help="folder to write")
    ap.add_argument("--limit", type=int, default=4000, help="Open Images photos per part (train, test)")
    a = ap.parse_args()
    (a.out / "images").mkdir(parents=True, exist_ok=True)
    items = openalpr(a.out)
    for part, limit in (("validation", 300), ("test", a.limit), ("train", a.limit)):
        if a.limit:
            items += open_images(a.out, part, limit)
    write_photos(a.out, items)
    print(f"wrote {len(items)} photos to {a.out}")


if __name__ == "__main__":
    main()
