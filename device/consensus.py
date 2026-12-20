"""Plate confirmation (optionally multi-frame).

A plate is *confirmed* when the same normalised text has been read in at least ``min_frames``
frames, with mean confidence >= ``min_confidence``, while the plate is in view. The default is
one frame: a single read at or above ``min_confidence`` counts. Raise ``min_frames`` to 2 or 3 to
trade missed plates for fewer OCR errors. One confirmed read is emitted per pass of a vehicle; the
plate's track ends after ``track_timeout_s`` without a sighting.

When photos are on, each track also keeps a crop of the vehicle from its single best frame
(highest OCR confidence so far, so with ``min_frames=1`` the confirming frame itself); the
confirmed read carries it as ``photo``, with the plate's
box inside that crop as ``photo_plate`` (kept sharp when faces are blurred).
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
    best_conf: float = -1.0
    photo: object = None   # vehicle crop (numpy) from the best frame so far
    photo_plate: tuple | None = None  # plate box inside that crop


@dataclass(frozen=True)
class Confirmed:
    plate: str
    confidence: float
    seen_at: float   # monotonic time of the confirming frame
    frames: int
    photo: object = None  # vehicle crop from the best frame, or None (faces NOT blurred yet)
    photo_plate: tuple | None = None  # plate box inside ``photo``


class Consensus:
    def __init__(self, min_frames: int = 1, min_confidence: float = 0.5, track_timeout_s: float = 2.0,
                 photos: bool = False, photo_context: float = 4.0):
        self.min_frames, self.min_conf, self.timeout = min_frames, min_confidence, track_timeout_s
        self.photos, self.photo_context = photos, photo_context
        self.tracks: dict[str, _Track] = {}

    def update(self, reads: list[PlateRead], now: float, frame=None) -> list[Confirmed]:
        out: list[Confirmed] = []
        for text in [t for t, tr in self.tracks.items() if now - tr.last_seen > self.timeout]:
            del self.tracks[text]
        for r in {r.text: r for r in reads}.values():  # one vote per plate per frame
            tr = self.tracks.setdefault(r.text, _Track(now, now))
            tr.last_seen = now
            tr.confs.append(r.confidence)
            if self.photos and not tr.emitted and r.confidence > tr.best_conf and r.box is not None:
                from .photo import crop_vehicle, plate_in_crop
                c = crop_vehicle(frame, r.box, self.photo_context)
                if c is not None:
                    tr.best_conf, tr.photo = r.confidence, c
                    tr.photo_plate = plate_in_crop(r.box, frame.shape[1], frame.shape[0], self.photo_context)
            if not tr.emitted and len(tr.confs) >= self.min_frames:
                mean = sum(tr.confs) / len(tr.confs)
                if mean >= self.min_conf:
                    tr.emitted = True
                    out.append(Confirmed(r.text, round(mean, 4), now, len(tr.confs), tr.photo, tr.photo_plate))
                    tr.photo, tr.photo_plate = None, None  # handed over; don't hold frames for the rest of the pass
        return out
