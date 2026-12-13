"""Plate detection + OCR.

``FastAlprRecognizer`` wraps the open-source fast-alpr library (MIT): a YOLOv9-tiny plate
detector and a CCT OCR model, both ONNX, run on the CPU (or a Hailo/Coral later).
Frames are processed in memory only; only ``photo.py``'s small vehicle crop is ever kept.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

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


class FastAlprRecognizer(Recognizer):
    def __init__(self, detector_model: str, ocr_model: str, detector_conf: float = 0.4):
        from fast_alpr import ALPR  # heavy import, only when actually used

        self._alpr = ALPR(detector_model=detector_model, ocr_model=ocr_model, detector_conf_thresh=detector_conf)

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
            conf = r.ocr.confidence
            if isinstance(conf, (list, tuple)) or hasattr(conf, "__len__"):
                conf = float(sum(conf) / len(conf)) if len(conf) else 0.0
            b = r.detection.bounding_box
            out.append(PlateRead(text, float(conf), (b.x1, b.y1, b.x2, b.y2), r.ocr.region))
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
