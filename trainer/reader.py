"""Train the plate reader on the plates you labeled, and score it against the one the cameras run.

    python -m trainer.reader score plates.zip                      # how good is today's reader?
    python -m trainer.reader train plates.zip --base BASE          # -> trainer/work/reader.onnx, scored against today's
    python -m trainer.reader score plates.zip --model reader.onnx  # score it again

``plates.zip`` is *Download labeled images* under "Check plates" in the admin portal. Those photos show the whole back of
the car, so the plate is first cut out with the camera's own finder. ``BASE`` is the folder ``trainer.public`` makes.

Scoring uses only plates the training never saw (val.csv; no plate is ever in both), and reads each the way the
camera does, in colour and through the red channel (``device.recognizer.ColorAndRedOcr``). A read counts as right only
if every character is.

While there are only a few hundred labels, the plates kept out are too few to tell two readers apart. ``train --folds 5``
trains five trial readers, each without a different fifth of your plates, and has each read the fifth it never saw, so
every plate counts in the score. Then it trains the final reader on all of them.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import random
import time
from pathlib import Path

import numpy as np

from device.config import Config
from device.looks import LOOKS, look
from device.recognizer import ColorAndRedOcr, mean_confidence, muted_red, normalize_plate

from .data import WORK, plates, sign_test

RELEASES = "https://github.com/ankandrew/fast-plate-ocr/releases/download/arg-plates/"
CACHE = Path.home() / ".cache" / "dalpr-trainer"


def todays_model() -> tuple[Path, Path]:
    """(model, its settings file) the cameras read plates with now, downloaded the first time."""
    from fast_plate_ocr.inference.hub import download_model

    model, config = download_model(Config().ocr_model)
    return Path(model), Path(config)


def _trainable_file() -> Path:
    """The same model in the form it can be trained in."""
    import urllib.request

    name = Config().ocr_model.replace("-model", "").replace("-", "_") + ".keras"
    p = CACHE / name
    if not p.exists():
        CACHE.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        urllib.request.urlretrieve(RELEASES + name, tmp)
        tmp.replace(p)
    return p


# ---------------------------------------------------------------- plates

def cut_plates(items) -> tuple[list[tuple], int]:
    """([(plate picture, text, split)], photos in which no plate was found)."""
    import cv2
    from open_image_models.detection.core.yolo_v9.inference import YoloV9Detector

    from .finder import todays_model as finder_model

    det = None
    out, missing = [], 0
    for p in items:
        img = cv2.imread(str(p.path))
        text = normalize_plate(p.text)
        if img is None or text is None:
            missing += 1
            continue
        h, w = img.shape[:2]
        if p.cropped:
            out.append((img, text, p.split))
            continue
        det = det or YoloV9Detector(finder_model(), ["License Plate"], conf_thresh=0.2, providers=["CPUExecutionProvider"])
        # The camera puts the plate it read in the middle, 70% of the way down (device/photo.py). Another car's
        # plate may be in the photo too, so the nearest to that spot is taken, and none if all are far from it.
        near = []
        for d in det.predict(img):
            b = d.bounding_box
            off = max(abs((b.x1 + b.x2) / 2 / w - 0.5), abs((b.y1 + b.y2) / 2 / h - 0.7))
            near.append((off, (b.x1, b.y1, b.x2, b.y2)))
        if not near or min(near)[0] > 0.25:
            missing += 1
            continue
        x1, y1, x2, y2 = min(near)[1]
        x1, y1 = max(0, x1), max(0, y1)
        if x2 - x1 < 8 or y2 - y1 < 4:
            missing += 1
            continue
        # Kept with some picture around it, so that training can vary the edges. ``inner`` is the plate itself.
        px, py = (x2 - x1) // 6, (y2 - y1) // 4
        ax, ay = max(0, x1 - px), max(0, y1 - py)
        out.append(((img[ay:y2 + py, ax:x2 + px].copy(), (x1 - ax, y1 - ay, x2 - ax, y2 - ay)), text, p.split))
    return out, missing


def _exact(pic):
    """The plate as the camera would cut it."""
    if isinstance(pic, tuple):
        img, (x1, y1, x2, y2) = pic
        return img[y1:y2, x1:x2]
    return pic


def _varied(pic, rng: random.Random):
    """The plate as another frame might show it: other edges, tilt, distance, light, blur and noise."""
    import cv2

    from .finder import _weather

    if isinstance(pic, tuple):
        img, (x1, y1, x2, y2) = pic
    else:
        img = pic
        x1, y1, x2, y2 = 0, 0, img.shape[1], img.shape[0]
    w, h = x2 - x1, y2 - y1
    j = lambda d: rng.uniform(-0.05, 0.05) * d  # noqa: E731
    src = np.float32([[x1 + j(w), y1 + j(h)], [x2 + j(w), y1 + j(h)], [x2 + j(w), y2 + j(h)], [x1 + j(w), y2 + j(h)]])
    # Sometimes shrunk first, like a plate further away.
    tw = int(min(w, rng.uniform(40, 160))) if rng.random() < 0.5 else w
    th = max(8, round(h * tw / w))
    tw = max(16, tw)
    m = cv2.getPerspectiveTransform(src, np.float32([[0, 0], [tw, 0], [tw, th], [0, th]]))
    out = cv2.warpPerspective(img, m, (tw, th), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    if rng.random() < 0.8:
        out = _weather(out, rng, rng.getrandbits(32))
    return muted_red(out) if rng.random() < 0.3 else out   # the camera reads both, so both are practised


# ---------------------------------------------------------------- scoring

def _reader(model: Path, config: Path):
    """Read plates exactly as the camera does."""
    from fast_alpr.default_ocr import DefaultOCR

    ocr = DefaultOCR(hub_ocr_model=None, model_path=model, config_path=config)
    return ColorAndRedOcr(ocr) if Config().ocr_red_channel else ocr


def score(models: dict[str, Path], config: Path, items) -> dict:
    out = {}
    for name, path in models.items():
        r = _reader(path, config)
        reads = []
        for pic, text, _ in items:
            got = r.predict(_exact(pic))
            read = normalize_plate(got.text) if got is not None else None
            reads.append((read == text, read, text, mean_confidence(got.confidence) if got is not None else 0.0,
                          look(_exact(pic))))
        out[name] = reads
    return out


def report(res: dict, bar: float, title: str) -> None:
    names = list(res)
    n = len(res[names[0]])
    print(f"\n{title}: {n} plates")
    print(f"{'':28}" + "".join(f"{x:>14}" for x in names))
    right = [sum(r[0] for r in res[x]) for x in names]
    print(f"{'read right':28}" + "".join(f"{f'{v} ({v / n:.1%})':>14}" for v in right))
    looks = [r[4] for r in res[names[0]]]
    for kind in LOOKS:   # a reader that gains only on blurred plates matters less once the lens is in focus
        if total := looks.count(kind):
            hits = [sum(r[0] for r in res[x] if r[4] == kind) for x in names]
            print(f"{f'  of the {total} {kind} ones':28}" + "".join(f"{f'{v} ({v / total:.1%})':>14}" for v in hits))
    wrong = [sum(not r[0] and r[3] >= bar for r in res[x]) for x in names]
    print(f"{'wrong but would be saved':28}" + "".join(f"{v:>14}" for v in wrong))
    if len(names) == 2:
        a, b = (res[x] for x in names)
        gained, lost = sum(y[0] and not x[0] for x, y in zip(a, b)), sum(x[0] and not y[0] for x, y in zip(a, b))
        p = sign_test(gained, lost)
        print(f"The {names[1]} reader fixes {gained} and breaks {lost}. " + (
            "That is unlikely to be luck: it is better." if p < 0.05 and gained > lost else
            "It is worse. Don't use it." if p < 0.05 else
            "That could be luck: too few plates changed to tell. Label more plates."))


# ---------------------------------------------------------------- training

def _links(net, onnx_model) -> list[tuple]:
    """[(Keras weight, ONNX tensor name, how to lay the weight out)]: where each trained number belongs.

    The two files hold the same numbers, so each weight is found by its values. Raises if any isn't found."""
    from onnx import numpy_helper

    tensors = {i.name: numpy_helper.to_array(i) for i in onnx_model.graph.initializer}
    links, used = [], set()
    for w in net.weights:
        a = np.asarray(w.value.detach().cpu())
        if not np.issubdtype(a.dtype, np.floating):
            continue   # random number generator state
        ways = [None] + ([(3, 2, 0, 1)] if a.ndim == 4 else [(1, 0)] if a.ndim == 2 else [])
        for name, t in tensors.items():
            if name in used or t.size != a.size or not np.issubdtype(t.dtype, np.floating):
                continue
            way = next((k for k in ways if np.allclose((a if k is None else a.transpose(k)).reshape(t.shape), t,
                                                        rtol=0, atol=1e-6)), False)
            if way is not False:
                links.append((w, name, way))
                used.add(name)
                break
        else:
            raise RuntimeError(f"weight {w.path} is not in the camera's model file, so it can't be written back")
    return links


def _save(links, onnx_model, values, out: Path) -> None:
    import onnx
    from onnx import numpy_helper

    by_name = {i.name: i for i in onnx_model.graph.initializer}
    for (_, name, way), v in zip(links, values):
        t = by_name[name]
        old = numpy_helper.to_array(t)
        v = v.detach().cpu().numpy()
        v = (v if way is None else v.transpose(way)).reshape(old.shape).astype(old.dtype)
        t.CopyFrom(numpy_helper.from_array(v, name))
    onnx.save(onnx_model, str(out))


def train(items, base, out: Path, steps: int, batch: int, lr: float, own_share: float, device: str) -> None:
    os.environ["KERAS_BACKEND"] = "torch"   # before Keras is imported
    import cv2
    import onnx
    import torch
    from fast_plate_ocr.train.model.config import load_plate_config_from_yaml
    from fast_plate_ocr.train.utilities.utils import load_keras_model

    out.parent.mkdir(parents=True, exist_ok=True)
    model, config = todays_model()
    cfg = load_plate_config_from_yaml(config)
    torch.manual_seed(0)
    with torch.device(device):
        net = load_keras_model(_trainable_file(), cfg)
    net.to(device)
    file = onnx.load(str(model))
    links = _links(net, file)
    params = [v.value for v in net.trainable_variables]
    # The state isn't trained: the labels here are US plates, and the camera doesn't use the reader's region.
    average = [w.value.detach().clone() for w, _, _ in links]
    opt = torch.optim.AdamW(params, lr=lr, weight_decay=0.01)
    warm = max(2, min(100, steps // 10))   # the schedule divides by warm - 1
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, total_steps=steps, pct_start=warm / steps, final_div_factor=5)
    index = {c: i for i, c in enumerate(cfg.alphabet)}
    rng = random.Random(0)
    print(f"training on {device}: {len(items)} own plates, {len(base)} base plates, {steps} steps of {batch}")
    share = own_share if items and base else float(bool(items))
    t0, running = time.time(), None
    for step in range(1, steps + 1):
        xs, ys = [], []
        for _ in range(batch):
            pic, text, _ = rng.choice(items if rng.random() < share else base)
            x = cv2.resize(_varied(pic, rng), (cfg.img_width, cfg.img_height), interpolation=cv2.INTER_LINEAR)
            xs.append(x[:, :, ::-1])
            ys.append([index[c] for c in text.ljust(cfg.max_plate_slots, cfg.pad_char)])
        x = torch.from_numpy(np.stack(xs)).to(device)
        y = torch.tensor(ys, device=device)
        p = net(x, training=True)["plate"].reshape(batch, cfg.max_plate_slots, -1)
        value = torch.nn.functional.nll_loss(p.clamp_min(1e-7).log().flatten(0, 1), y.flatten())
        opt.zero_grad()
        value.backward()
        torch.nn.utils.clip_grad_norm_([q for q in params if q.grad is not None], 1.0)
        opt.step()
        sched.step()
        keep = min(0.998, step / (step + 20))
        with torch.no_grad():
            for a, (w, _, _) in zip(average, links):
                a.lerp_(w.value, 1 - keep)
        v = float(value.detach())
        if v != v:
            raise SystemExit("training went wrong (the loss is not a number). Try a lower --lr.")
        running = v if running is None else 0.95 * running + 0.05 * v
        if step % 50 == 0 or step == steps:
            left = (time.time() - t0) / step * (steps - step)
            print(f"step {step}/{steps}  loss {running:.4f}  about {left / 60:.0f} min left", flush=True)
    _save(links, file, average, out)
    out.with_suffix(".yaml").write_text(Path(config).read_text())
    print(f"wrote {out} and {out.with_suffix('.yaml')}")


def fold_of(text: str, folds: int) -> int:
    """Decided by the plate, so all photos of one plate are in the same fold."""
    return int.from_bytes(hashlib.sha256(b"fold " + text.encode()).digest()[:4], "big") % folds


def cross_check(own, base_learn, folds: int, out: Path, models: dict, config: Path, **how) -> dict:
    """Today's reads and those of ``folds`` trial readers, each on the plates it wasn't trained on."""
    res = {"today's": [], "new": []}
    for k in range(folds):
        held = [i for i in own if fold_of(i[1], folds) == k]
        rest = [i for i in own if fold_of(i[1], folds) != k]
        if not held or not rest:
            continue
        print(f"\ntrial {k + 1} of {folds}")
        trial = out.with_name(f"{out.stem}-trial.onnx")
        train(rest, base_learn, trial, **how)
        for name, reads in score({**models, "new": trial}, config, held).items():
            res[name] += reads
        trial.unlink()
        trial.with_suffix(".yaml").unlink()
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score", help="check a reader on plates kept out of training")
    t = sub.add_parser("train", help="train, then compare with today's reader")
    for p in (s, t):
        p.add_argument("plates", nargs="+", help="labeled plates: zips from the admin portal, or folders")
        p.add_argument("--base", nargs="*", default=[], help="public labeled plates (trainer.public), scored separately")
    s.add_argument("--model", type=Path, help="a trained reader.onnx to compare with today's")
    t.add_argument("--folds", type=int, default=0, help="score on all your plates with this many trial readers (try 5)")
    t.add_argument("--out", type=Path, default=WORK / "reader.onnx")
    t.add_argument("--steps", type=int, default=1500)
    t.add_argument("--batch", type=int, default=64)
    t.add_argument("--lr", type=float, default=1e-4)
    t.add_argument("--own-share", type=float, default=0.5, help="share of training plates from your own labels")
    t.add_argument("--device", help="cuda, mps or cpu (default: the fastest there is)")
    a = ap.parse_args()

    own, missing = cut_plates([p for src in a.plates for p in plates(src)])
    if missing:
        print(f"{missing} photos left out: no plate found in the middle, or no valid label")
    base, _ = cut_plates([p for src in a.base for p in plates(src)])
    model, config = todays_model()
    models = {"today's": model}
    if a.cmd == "train":
        learn = [i for i in own if a.folds or i[2] == "train"]
        base_learn = [i for i in base if i[2] == "train"]
        if not learn and not base_learn:
            raise SystemExit("There are no plates to train on.")
        from .finder import device_for

        how = dict(steps=a.steps, batch=a.batch, lr=a.lr, own_share=a.own_share, device=device_for(a.device))
        if a.folds > 1 and learn:
            trials = cross_check(learn, base_learn, a.folds, a.out, models, config, **how)
            print("\nfinal reader, on all your plates")
        train(learn, base_learn, a.out, **how)
        models["new"] = a.out
    elif a.model:
        models["new"] = a.model
    print(f"your plates: {sum(i[2] == 'train' for i in own)} train, {sum(i[2] == 'val' for i in own)} val")
    if a.cmd == "train" and a.folds > 1 and own:
        report(trials, Config().min_confidence, "Your plates, each read by a trial reader that never saw it")
        own = []
    for items, title in ((own, "Your plates, kept out of training"), (base, "Public plates, kept out of training")):
        check = [i for i in items if i[2] == "val"]
        if check:
            report(score(models, config, check), Config().min_confidence, title)
        elif items:
            print("No plates of yours are kept for checking yet, so there is no score. Label more.")


if __name__ == "__main__":
    main()
