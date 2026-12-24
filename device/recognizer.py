"""Plate detection + OCR.

``FastAlprRecognizer`` wraps the open-source fast-alpr library (MIT): a YOLOv9-tiny plate
detector and a CCT OCR model, both ONNX, run on the CPU (or a Hailo/Coral later).
Frames are processed in memory only; only the photos made by ``photo.py`` and ``scene.py`` are kept.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

LARGE_OCR_MODEL = "cct-s-v2-global-model"

_NON_ALNUM = re.compile(r"[^A-Z0-9]")


def normalize_plate(raw: str) -> str | None:
    """Same rule as the backend: uppercase letters/digits only, 2-8 chars. No O/0 folding."""
    p = _NON_ALNUM.sub("", (raw or "").upper())
    return p if 2 <= len(p) <= 8 else None


@dataclass(frozen=True)
class PlateRead:
    text: str          # normalised
    confidence: float  # 0..1, mean per-character OCR confidence
    box: tuple[int, int, int, int] | None = None
    region: str | None = None


class Recognizer:
    last_detections: int = 0  # plates detected in the last frame, readable or not (for field stats)
    last_boxes: list = []     # their boxes (x1, y1, x2, y2)

    def read(self, frame) -> list[PlateRead]:  # pragma: no cover - interface
        raise NotImplementedError

    def tune(self, cfg) -> None:
        """Take up changed OCR settings (device/tuning.py)."""


def mean_confidence(conf) -> float:
    """fast-alpr gives one confidence per character, or a single number."""
    if hasattr(conf, "__len__"):
        return float(sum(conf) / len(conf)) if len(conf) else 0.0
    return float(conf)


def muted_red(plate):
    """The red channel of a BGR plate crop with light tones pushed to white, as a 3-channel image.

    Orange and red artwork is light in the red channel. Stretching the contrast and then turning
    everything above two thirds brightness white clears most of what is left of it.
    """
    import numpy as np

    red = plate[:, :, 2].astype(np.float32)
    dark, light = np.percentile(red, (2, 98))
    out = (red - dark) * (255.0 / max(light - dark, 1.0)) * 1.5
    return np.clip(out, 0, 255).astype(np.uint8)[:, :, None].repeat(3, axis=2)


class ColorAndRedOcr:
    """Reads each plate crop twice, in colour and through the red channel, and keeps the surer read.

    Artwork behind the characters (Georgia's peach) confuses the OCR. In the red channel orange and
    red fade towards white (see ``muted_red``) while black characters stay black. Red alone is worse on states with
    coloured characters, so it only wins when its read is a valid plate and more confident.
    """

    def __init__(self, ocr):
        self._ocr = ocr  # a fast-alpr OCR: predict(BGR crop) -> result with .text and .confidence, or None

    def predict(self, plate):
        color = self._ocr.predict(plate)
        red = self._ocr.predict(muted_red(plate))
        return red if self._score(red) > self._score(color) else color

    @staticmethod
    def _score(result) -> float:
        if result is None or normalize_plate(result.text) is None:
            return -1.0
        return mean_confidence(result.confidence)


def padded(box, pad: float, width: int, height: int) -> tuple[int, int, int, int]:
    """``box`` (x1, y1, x2, y2) grown by ``pad`` of its size on every side, inside the picture."""
    x1, y1, x2, y2 = box
    dx, dy = round((x2 - x1) * pad), round((y2 - y1) * pad)
    return max(x1 - dx, 0), max(y1 - dy, 0), min(x2 + dx, width), min(y2 + dy, height)


def model_file(name: str) -> Path | None:
    """The file of a model we trained ourselves (see trainer/), or None if ``name`` is one of the public models.

    Our own end in ``.onnx``: a full path, or just a name for one shipped in device/data."""
    if not name.endswith(".onnx"):
        return None
    p = Path(name)
    return p if p.is_absolute() else Path(__file__).parent / "data" / name


def load_detector(name: str, conf: float):
    own = model_file(name)
    if own is not None:
        try:
            from open_image_models.detection.core.yolo_v9.inference import YoloV9Detector
        except ImportError:  # its name before open-image-models 0.6
            from open_image_models.detection.core.yolo_v9.inference import YoloV9ObjectDetector as YoloV9Detector
        return YoloV9Detector(own, ["License Plate"], conf_thresh=conf)
    from fast_alpr.default_detector import DefaultDetector
    return DefaultDetector(model_name=name, conf_thresh=conf)


def load_ocr(name: str):
    """A plate reader. Our own come with their settings next to them: reader.onnx and reader.yaml."""
    from fast_alpr.default_ocr import DefaultOCR
    own = model_file(name)
    if own is not None:
        return DefaultOCR(model_path=own, config_path=own.with_suffix(".yaml"))
    return DefaultOCR(hub_ocr_model=name)


class FastAlprRecognizer(Recognizer):
    def __init__(self, detector_model: str, ocr_model: str, detector_conf: float = 0.4,
                 red_channel: bool = True, large_model: bool = False, pad: float = 0.0):
        self._load_ocr = load_ocr  # heavy imports in there, only when actually used
        self._models = {}   # OCR models loaded so far
        self._ocr_model = ocr_model
        if not (large_model and self.prepare_large()):
            large_model = False
            self._models[ocr_model] = self._load_ocr(ocr_model)
        self._use(large_model, red_channel, pad)
        self._detector = load_detector(detector_model, detector_conf)

    def prepare_large(self) -> bool:
        """Load the larger OCR model, downloading it the first time. False if that isn't possible now."""
        if LARGE_OCR_MODEL not in self._models:
            try:
                self._models[LARGE_OCR_MODEL] = self._load_ocr(LARGE_OCR_MODEL)
            except Exception as e:  # not downloaded yet and no network: keep reading plates
                log.warning("larger OCR model not available (%s); using %s", e, self._ocr_model)
                return False
        return True

    def find(self, frame) -> list[tuple[tuple[int, int, int, int], float]]:
        """Only look for plates: [(box, confidence)]. Safe to call while another thread is in ``read``."""
        return [((d.bounding_box.x1, d.bounding_box.y1, d.bounding_box.x2, d.bounding_box.y2), float(d.confidence))
                for d in self._detector.predict(frame)]

    def tune(self, cfg) -> None:
        if not cfg.ocr_large_model and self._ocr_model not in self._models:
            self._models[self._ocr_model] = self._load_ocr(self._ocr_model)
        self._use(cfg.ocr_large_model and LARGE_OCR_MODEL in self._models, cfg.ocr_red_channel, cfg.ocr_pad)

    def _use(self, large: bool, red_channel: bool, pad: float) -> None:
        ocr = self._models[LARGE_OCR_MODEL if large else self._ocr_model]
        self._ocr = ColorAndRedOcr(ocr) if red_channel else ocr
        self._pad = pad

    def read(self, frame) -> list[PlateRead]:
        out = []
        h, w = frame.shape[:2]
        self.last_boxes = []
        for d in self._detector.predict(frame):
            b = d.bounding_box
            box = (b.x1, b.y1, b.x2, b.y2)
            self.last_boxes.append(box)
            x1, y1, x2, y2 = padded(box, self._pad, w, h)
            result = self._ocr.predict(frame[y1:y2, x1:x2])
            text = normalize_plate(result.text) if result is not None else None
            if text:
                out.append(PlateRead(text, mean_confidence(result.confidence), box, result.region))
        self.last_detections = len(self.last_boxes)
        return out


class ScriptedRecognizer(Recognizer):
    """Test double: returns a pre-set list of reads per frame index."""

    def __init__(self, script: dict[int, list[PlateRead]]):
        self.script, self.i = script, 0

    def read(self, frame) -> list[PlateRead]:
        reads = self.script.get(self.i, [])
        self.last_detections = len(reads)
        self.last_boxes = [r.box for r in reads if r.box is not None]
        self.i += 1
        return reads
