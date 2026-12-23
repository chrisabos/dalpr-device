"""Plate detection + OCR.

``FastAlprRecognizer`` wraps the open-source fast-alpr library (MIT): a YOLOv9-tiny plate
detector and a CCT OCR model, both ONNX, run on the CPU (or a Hailo/Coral later).
Frames are processed in memory only; only ``photo.py``'s small vehicle crop is ever kept.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass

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

    def read(self, frame) -> list[PlateRead]:  # pragma: no cover - interface
        raise NotImplementedError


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


class FastAlprRecognizer(Recognizer):
    def __init__(self, detector_model: str, ocr_model: str, detector_conf: float = 0.4,
                 red_channel: bool = True, large_model: bool = False):
        from fast_alpr import ALPR  # heavy import, only when actually used
        from fast_alpr.default_ocr import DefaultOCR

        ocr = None
        if large_model:
            try:
                ocr = DefaultOCR(hub_ocr_model=LARGE_OCR_MODEL)
            except Exception as e:  # not downloaded yet and no network: keep reading plates
                log.warning("larger OCR model not available (%s); using %s", e, ocr_model)
        if ocr is None:
            ocr = DefaultOCR(hub_ocr_model=ocr_model)
        self._alpr = ALPR(detector_model=detector_model, detector_conf_thresh=detector_conf,
                          ocr=ColorAndRedOcr(ocr) if red_channel else ocr)

    def read(self, frame) -> list[PlateRead]:
        out = []
        results = self._alpr.predict(frame)
        self.last_detections = len(results)
        for r in results:
            if r.ocr is None:
                continue
            text = normalize_plate(r.ocr.text)
            if not text:
                continue
            b = r.detection.bounding_box
            out.append(PlateRead(text, mean_confidence(r.ocr.confidence), (b.x1, b.y1, b.x2, b.y2), r.ocr.region))
        return out


class ScriptedRecognizer(Recognizer):
    """Test double: returns a pre-set list of reads per frame index."""

    def __init__(self, script: dict[int, list[PlateRead]]):
        self.script, self.i = script, 0

    def read(self, frame) -> list[PlateRead]:
        reads = self.script.get(self.i, [])
        self.last_detections = len(reads)
        self.i += 1
        return reads
