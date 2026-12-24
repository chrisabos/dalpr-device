"""Train the plate finder on your own photos, and score it against the one the cameras run.

    python -m trainer.finder score photos.zip                       # how good is today's finder?
    python -m trainer.finder train photos.zip --base BASE           # -> trainer/work/finder.onnx, scored against today's
    python -m trainer.finder score photos.zip --model finder.onnx   # score it again

``photos.zip`` is *Download marked photos* in the admin portal. ``BASE`` is the folder made by ``trainer.public``.

Scoring uses only photos the training never saw (split "val"), and searches each the way a camera does: the
middle, left and right parts one by one (``device.optics.views``), plates cut by an edge ignored. A plate counts as
found if a box overlaps it by at least half (intersection over union). Plates marked "too small or blurred
to read" count neither for nor against a model.
"""
from __future__ import annotations

import argparse
import random
import time
from collections import Counter
from pathlib import Path

import numpy as np

from device.capture import cut, roi_pixels
from device.config import Config
from device.optics import views
from device.photo import cut_off

from .data import WORK, iou, photos, sign_test

CAMERA_WIDTH = 2000      # a photo at least this wide is a camera's whole photo, and is searched in views
MIN_PX = 4.0             # a plate narrower than this at the network's input can't be learned: left out
WIDTHS = ((0, 30), (30, 60), (60, 120), (120, 10 ** 6))   # plate width in photo pixels, for the report


def todays_model(name: str | None = None) -> Path:
    """The finder the cameras run now, downloaded the first time."""
    from open_image_models.detection.core.hub import download_model

    return Path(download_model(name or Config().detector_model))


# ---------------------------------------------------------------- scoring

def camera_views(w: int, h: int) -> list[tuple[int, int, int, int]]:
    if w < CAMERA_WIDTH:
        return [(0, 0, w, h)]
    cfg = Config()
    return list(dict(views(cfg, roi_pixels(cfg.roi, w, h), 1.0)).values())


def find(detector, img) -> list[tuple]:
    """Every plate found in a photo, one box each, best first: (x1, y1, x2, y2, confidence)."""
    h, w = img.shape[:2]
    got = []
    for v in camera_views(w, h):
        for d in detector.predict(cut(img, v)):
            b = d.bounding_box
            box = (b.x1 + v[0], b.y1 + v[1], b.x2 + v[0], b.y2 + v[1])
            if len(camera_views(w, h)) == 1 or not cut_off(box, v):
                got.append((*box, d.confidence))
    out = []
    for g in sorted(got, key=lambda g: -g[4]):  # the views overlap, so one plate can turn up twice
        if all(iou(g, o) < 0.4 for o in out):
            out.append(g)
    return out


def match(found: list[tuple], marked: list[tuple]) -> tuple[list[bool], int]:
    """(for each marked plate: was it found?, boxes that aren't on any marked plate)"""
    pairs = sorted(((iou(f, m), i, j) for i, f in enumerate(found) for j, m in enumerate(marked)), reverse=True)
    used, hit = set(), set()
    for overlap, i, j in pairs:
        if overlap >= 0.5 and i not in used and j not in hit:
            used.add(i)
            hit.add(j)
    # Small unreadable plates are hard to box exactly, so a looser overlap with one is not a false find.
    false = sum(1 for i, f in enumerate(found) if i not in used and all(m[4] or iou(f, m) < 0.1 for m in marked))
    return [j in hit for j in range(len(marked))], false


def score(models: dict[str, Path], items, conf: float) -> dict:
    """{model: {"hits": {plate: found}, "false": n, "groups": {(kind, name): [found, all]}}}"""
    import cv2
    from open_image_models.detection.core.yolo_v9.inference import YoloV9Detector

    dets = {n: YoloV9Detector(p, ["License Plate"], conf_thresh=conf, providers=["CPUExecutionProvider"])
            for n, p in models.items()}
    res = {n: {"hits": {}, "false": 0, "groups": {}} for n in models}
    for p in items:
        img = cv2.imread(str(p.path))
        if img is None:
            print(f"skipped, not a picture: {p.path}")
            continue
        h, w = img.shape[:2]
        marked = [(b[0] * w, b[1] * h, b[2] * w, b[3] * h, b[4]) for b in p.boxes]
        for n, det in dets.items():
            hit, false = match(find(det, img), marked)
            r = res[n]
            r["false"] += false
            for j, (m, ok) in enumerate(zip(marked, hit)):
                if not m[4]:
                    continue
                r["hits"][(str(p.path), j)] = ok
                width = next(f"{a}-{b} px" if b < 10 ** 6 else f"over {a} px" for a, b in WIDTHS if m[2] - m[0] < b)
                for g in (("plate width", width), ("light", p.light)):
                    if g[1]:
                        c = r["groups"].setdefault(g, [0, 0])
                        c[0] += ok
                        c[1] += 1
    return res


def report(res: dict, n_photos: int) -> None:
    names = list(res)
    first = res[names[0]]
    total = len(first["hits"])
    if not total:
        raise SystemExit("There is no marked plate in the photos kept for checking. Mark more photos first.")
    print(f"\nChecked on {n_photos} photos with {total} readable plates, none of them used in training\n")
    print(f"{'':24}" + "".join(f"{n:>16}" for n in names))

    def line(label, cells):
        print(f"{label:24}" + "".join(f"{c:>16}" for c in cells))

    line("plates found", [f"{sum(r['hits'].values())} ({sum(r['hits'].values()) / total:.1%})" for r in res.values()])
    line("false finds per photo", [f"{r['false'] / n_photos:.2f}" for r in res.values()])
    order = [f"{a}-{b} px" if b < 10 ** 6 else f"over {a} px" for a, b in WIDTHS]
    for g in sorted(first["groups"], key=lambda g: (g[0], order.index(g[1]) if g[1] in order else 0, g[1])):
        line(f"  {g[1]}", [f"{r['groups'][g][0]}/{r['groups'][g][1]}" for r in res.values()])
    if len(names) == 2:
        a, b = (res[n]["hits"] for n in names)
        gained, lost = sum(b[k] and not a[k] for k in a), sum(a[k] and not b[k] for k in a)
        p = sign_test(gained, lost)
        print(f"\nThe {names[1]} finder finds {gained} plates the {names[0]} one missed, and misses {lost} it found.")
        more_false = res[names[1]]["false"] > res[names[0]]["false"] * 1.1 + 0.02 * n_photos
        if p < 0.05 and gained > lost:
            print("It finds more plates" + (", but it also makes more false finds. Try --conf a little higher and compare again."
                                           if more_false else ", and that is unlikely to be luck."))
        elif p < 0.05:
            print("It is worse. Don't use it.")
        else:
            print("That could be luck: too few plates changed to tell. Mark more photos.")


# ---------------------------------------------------------------- training pictures

def _crop(img, boxes, rng: random.Random, size: int):
    """A part of the photo like the ones a camera's finder gets, letterboxed to ``size``.

    Returns (picture, readable plates, places to leave out), corners in pixels of the picture."""
    import cv2

    h, w = img.shape[:2]
    if w >= CAMERA_WIDTH:  # like one of the camera's views, but moved and resized a little every time
        x, y, vw, vh = rng.choice(camera_views(w, h))
        f = rng.uniform(0.75, 1.2)
        vw, vh = min(w, int(vw * f)), min(h, int(vh * f))
        x = min(max(0, x + int(rng.uniform(-0.15, 0.15) * vw)), w - vw)
        y = min(max(0, y + int(rng.uniform(-0.15, 0.15) * vh)), h - vh)
    else:
        f = rng.uniform(0.5, 1.0)
        vw, vh = max(32, int(w * f)), max(32, int(h * f))
        x, y = rng.randint(0, max(0, w - vw)), rng.randint(0, max(0, h - vh))
    part = img[y:y + vh, x:x + vw]
    vh, vw = part.shape[:2]
    # Photos from elsewhere show plates larger than a camera on the road does, so some are shrunk further.
    r = size / max(vw, vh) * (1.0 if w >= CAMERA_WIDTH else rng.uniform(0.3, 1.0))
    nw, nh = max(1, round(vw * r)), max(1, round(vh * r))
    small = cv2.resize(part, (nw, nh), interpolation=cv2.INTER_LINEAR)
    out = np.full((size, size, 3), 114, np.uint8)
    # A camera's view is centred; the rest go anywhere.
    ox, oy = ((size - nw) // 2, (size - nh) // 2) if w >= CAMERA_WIDTH else (rng.randint(0, size - nw), rng.randint(0, size - nh))
    out[oy:oy + nh, ox:ox + nw] = small
    keep, skip = [], []
    for bx1, by1, bx2, by2, readable in boxes:
        full = ((bx1 * w - x) * r + ox, (by1 * h - y) * r + oy, (bx2 * w - x) * r + ox, (by2 * h - y) * r + oy)
        c = (max(full[0], ox), max(full[1], oy), min(full[2], ox + nw), min(full[3], oy + nh))
        if c[2] <= c[0] or c[3] <= c[1]:
            continue
        whole = (c[2] - c[0]) * (c[3] - c[1]) > 0.9 * (full[2] - full[0]) * (full[3] - full[1])
        (keep if readable and whole and c[2] - c[0] >= MIN_PX else skip).append(c)
    return out, keep, skip


def _weather(img, rng: random.Random, seed: int):
    """Light, colour, blur, noise and compression, varied the way they vary on the road."""
    import cv2

    noise = np.random.default_rng(seed)
    if rng.random() < 0.5:   # motion blur
        k = rng.choice((3, 3, 5))
        kern = np.zeros((k, k), np.float32)
        kern[(k // 2, slice(None)) if rng.random() < 0.7 else (slice(None), k // 2)] = 1 / k
        img = cv2.filter2D(img, -1, kern)
    f = img.astype(np.float32)
    f = 255 * (f / 255) ** rng.uniform(0.7, 1.8) * rng.uniform(0.5, 1.2)          # exposure
    f *= np.array([rng.uniform(0.9, 1.1) for _ in range(3)], np.float32)          # colour cast
    if rng.random() < 0.5:
        f += noise.normal(0, rng.uniform(2, 14), f.shape).astype(np.float32)
    img = np.clip(f, 0, 255).astype(np.uint8)
    if rng.random() < 0.3:
        img = cv2.imdecode(cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, rng.randint(40, 90)])[1], 1)
    return img


class Pictures:
    """Endless training pictures. Each item is ``per_photo`` parts of one photo."""

    def __init__(self, own, base, own_share: float, size: int, steps: int, per_photo: int, seed: int = 0):
        self.own, self.base, self.share = own, base, own_share if own and base else float(bool(own))
        self.size, self.n, self.per_photo, self.seed = size, steps, per_photo, seed

    def __len__(self):
        return self.n

    def __getitem__(self, i):
        import cv2

        rng = random.Random(f"{self.seed}-{i}")
        while True:
            p = rng.choice(self.own if rng.random() < self.share else self.base)
            img = cv2.imread(str(p.path))
            if img is not None:
                break
        out = []
        for _ in range(self.per_photo):
            # Half the time, look again if a part came out without a plate. Empty parts teach it too, but
            # most of a photo is empty.
            for _ in range(4):
                pic, keep, skip = _crop(img, p.boxes, rng, self.size)
                if keep or rng.random() < 0.5:
                    break
            if rng.random() < 0.6:   # the rest stay clean: with none, it got worse at plain, sharp photos
                pic = _weather(pic, rng, rng.getrandbits(32))
            x = np.ascontiguousarray(pic[:, :, ::-1].transpose(2, 0, 1))
            out.append((x, np.array(keep, np.float32).reshape(-1, 4), np.array(skip, np.float32).reshape(-1, 4)))
        return out


def _batch(items):
    import torch

    flat = [s for it in items for s in it]
    return (torch.from_numpy(np.stack([s[0] for s in flat])),
            [(torch.from_numpy(s[1]), torch.from_numpy(s[2])) for s in flat])


def device_for(name: str | None) -> str:
    import torch

    if name:
        return name
    if torch.cuda.is_available():
        return "cuda"
    return "mps" if torch.backends.mps.is_available() else "cpu"


def train(own, base, start: Path, out: Path, steps: int, batch: int, lr: float, own_share: float, device: str,
          workers: int) -> None:
    import copy
    import math

    import cv2
    import torch

    from . import finder_net as fn

    out.parent.mkdir(parents=True, exist_ok=True)
    cv2.setNumThreads(1)
    torch.manual_seed(0)
    net, size = fn.load(start)
    net.to(device).train()
    average = copy.deepcopy(net).eval()          # the model that is kept: a running average, steadier than any one step
    decay_on = [p for p in net.parameters() if p.ndim > 1]
    decay_off = [p for p in net.parameters() if p.ndim <= 1]
    opt = torch.optim.AdamW([{"params": decay_on, "weight_decay": 0.01}, {"params": decay_off, "weight_decay": 0}], lr=lr)
    warm = max(1, min(100, steps // 10))
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1, (s + 1) / warm) * (0.05 + 0.95 * (1 + math.cos(math.pi * min(1, s / steps))) / 2))
    per_photo = 2 if batch % 2 == 0 else 1
    pics = Pictures(own, base, own_share, size, steps * batch // per_photo, per_photo)
    loader = torch.utils.data.DataLoader(pics, batch_size=batch // per_photo, collate_fn=_batch, num_workers=workers,
                                         drop_last=True)
    pts, strides = fn.anchors(size, device)
    print(f"training on {device}: {len(own)} own photos, {len(base)} base photos, {steps} steps of {batch}")
    t0, running = time.time(), None
    for step, (x, targets) in enumerate(loader, 1):
        reg, cls = net(x.to(device).float() / 255)
        value = fn.loss(reg, cls, [(g.to(device), s.to(device)) for g, s in targets], pts, strides)
        opt.zero_grad()
        value.backward()
        torch.nn.utils.clip_grad_norm_(net.parameters(), 10.0)
        opt.step()
        sched.step()
        keep = min(0.998, step / (step + 20))
        with torch.no_grad():
            for a, b in zip(average.parameters(), net.parameters()):
                a.lerp_(b, 1 - keep)
        v = float(value.detach())
        if v != v:
            raise SystemExit("training went wrong (the loss is not a number). Try a lower --lr.")
        running = v if running is None else 0.95 * running + 0.05 * v
        if step % 50 == 0 or step == steps:
            left = (time.time() - t0) / step * (steps - step)
            print(f"step {step}/{steps}  loss {running:.3f}  about {left / 60:.0f} min left", flush=True)
            fn.save(average, start, out)
    print(f"wrote {out}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score", help="check a finder on photos kept out of training")
    t = sub.add_parser("train", help="train, then compare with today's finder")
    for p in (s, t):
        p.add_argument("photos", nargs="+", help="photo sets: zips from the admin portal, or folders")
        p.add_argument("--conf", type=float, default=Config().detector_conf, help="confidence needed to count as found")
        p.add_argument("--limit", type=int, help="check on at most this many photos")
    s.add_argument("--model", type=Path, help="a trained finder.onnx to compare with today's")
    t.add_argument("--base", nargs="*", default=[], help="public photo sets to train on as well (trainer.public)")
    t.add_argument("--out", type=Path, default=WORK / "finder.onnx")
    t.add_argument("--start", type=Path, help="start from this .onnx instead of today's finder")
    t.add_argument("--steps", type=int, default=3000)
    t.add_argument("--batch", type=int, default=32)
    t.add_argument("--lr", type=float, default=1e-4)
    t.add_argument("--own-share", type=float, default=0.7, help="share of training pictures from your own photos")
    t.add_argument("--device", help="cuda, mps or cpu (default: the fastest there is)")
    t.add_argument("--workers", type=int, default=4, help="processes that prepare pictures")
    a = ap.parse_args()
    own = [p for src in a.photos for p in photos(src)]
    check = [p for p in own if p.split == "val"]
    models = {"today's": todays_model()}
    if a.cmd == "train":
        learn = [p for p in own if p.split == "train"]
        base = [p for src in a.base for p in photos(src) if p.split == "train"]
        if not learn and not base:
            raise SystemExit("There are no photos to train on.")
        train(learn, base, a.start or models["today's"], a.out, a.steps, a.batch, a.lr, a.own_share,
              device_for(a.device), a.workers)
        models["new"] = a.out
    elif a.model:
        models["new"] = a.model
    if a.limit:
        random.Random(0).shuffle(check)
        check = check[:a.limit]
    print("in photos: " + ", ".join(f"{n} {k}" for k, n in Counter(p.split for p in own).items()))
    if not check:
        raise SystemExit("No photos are kept for checking yet, so there is no score. Mark photos from more drives.")
    report(score(models, check, a.conf), len(check))


if __name__ == "__main__":
    main()
