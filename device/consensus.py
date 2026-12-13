"""Multi-frame consensus.

A single frame's OCR is noisy. A plate is only *confirmed* when the same normalised text
has been read in at least ``min_frames`` frames, with mean confidence >= ``min_confidence``,
while the plate is in view. One confirmed read is emitted per pass of a vehicle; the
plate's track ends after ``track_timeout_s`` without a sighting.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .recognizer import PlateRead


@dataclass
class _Track:
    first_seen: float
    last_seen: float
    confs: list[float] = field(default_factory=list)
    emitted: bool = False


@dataclass(frozen=True)
class Confirmed:
    plate: str
    confidence: float
    seen_at: float   # monotonic time of the confirming frame
    frames: int


class Consensus:
    def __init__(self, min_frames: int = 3, min_confidence: float = 0.8, track_timeout_s: float = 2.0):
        self.min_frames, self.min_conf, self.timeout = min_frames, min_confidence, track_timeout_s
        self.tracks: dict[str, _Track] = {}

    def update(self, reads: list[PlateRead], now: float) -> list[Confirmed]:
        out: list[Confirmed] = []
        for text in [t for t, tr in self.tracks.items() if now - tr.last_seen > self.timeout]:
            del self.tracks[text]
        for r in {r.text: r for r in reads}.values():  # one vote per plate per frame
            tr = self.tracks.setdefault(r.text, _Track(now, now))
            tr.last_seen = now
            tr.confs.append(r.confidence)
            if not tr.emitted and len(tr.confs) >= self.min_frames:
                mean = sum(tr.confs) / len(tr.confs)
                if mean >= self.min_conf:
                    tr.emitted = True
                    out.append(Confirmed(r.text, round(mean, 4), now, len(tr.confs)))
        return out
