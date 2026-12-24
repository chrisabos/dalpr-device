"""Plate confirmation, with voting across the frames a car is in view.

Reads of the same car are grouped into one *track*, and each distinct text in it collects votes
weighted by OCR confidence. After ``vote_frames`` reads, or ``vote_wait_s`` after the first one,
whichever comes first, the winning text is *confirmed* if it was read in at least ``min_frames``
frames with mean confidence >= ``min_confidence``. So a car seen in one frame still counts by
default, and an OCR slip on one frame is outvoted by the others instead of being saved as a second
plate. ``vote_frames=1`` confirms on the first good read, without waiting.

A read joins a track when the text is the same, or when it differs by a character or two and the
plate is close to where the track last was. Two plates in one frame are never the same car. If
later frames overturn a text that was already confirmed, the new winner is confirmed as well.
A track ends after ``track_timeout_s`` without a read.

When photos are on, each text also keeps a crop of the vehicle from its single best frame (highest
OCR confidence); the confirmed read carries it as ``photo``, with the plate's box inside that crop
as ``photo_plate`` (kept sharp when faces are blurred). ``context`` is whatever the caller passed
with that same frame (the agent passes time and place).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .recognizer import PlateRead


@dataclass
class _Votes:
    """The reads of one text within a track."""
    confs: list[float] = field(default_factory=list)
    emitted: bool = False
    best_conf: float = -1.0
    photo: object = None   # vehicle crop (numpy) from the best frame so far
    photo_plate: tuple | None = None  # plate box inside that crop
    context: object = None  # the caller's context for the best frame


@dataclass
class _Track:
    first_seen: float
    last_seen: float
    box: tuple | None = None
    texts: dict[str, _Votes] = field(default_factory=dict)

    @property
    def reads(self) -> int:
        return sum(len(v.confs) for v in self.texts.values())


@dataclass(frozen=True)
class Confirmed:
    plate: str
    confidence: float
    seen_at: float   # source-clock time the car was last read
    frames: int      # frames that read this text
    photo: object = None  # vehicle crop from the best frame, or None (faces NOT blurred yet)
    photo_plate: tuple | None = None  # plate box inside ``photo``
    context: object = None  # the caller's context for the best frame


def edit_distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, cb in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (ca != cb))
    return row[-1]


def _similar(a: str, b: str) -> bool:
    return edit_distance(a, b) <= min(2, max(len(a), len(b)) // 3)


def _near(a: tuple | None, b: tuple | None) -> bool:
    """Could these boxes be one plate a frame or so apart? Similar size, within three plate widths."""
    if not a or not b:
        return False
    wa, wb = a[2] - a[0], b[2] - b[0]
    if min(wa, wb) <= 0 or max(wa, wb) > 2 * min(wa, wb):
        return False
    dx = abs((a[0] + a[2]) - (b[0] + b[2])) / 2
    dy = abs((a[1] + a[3]) - (b[1] + b[3])) / 2
    return max(dx, dy) <= 3 * max(wa, wb)


class Consensus:
    def __init__(self, min_frames: int = 1, min_confidence: float = 0.5, track_timeout_s: float = 2.0,
                 photos: bool = False, photo_context: float = 4.0, vote_frames: int = 1, vote_wait_s: float = 1.0):
        self.min_frames, self.min_conf, self.timeout = min_frames, min_confidence, track_timeout_s
        self.photos, self.photo_context = photos, photo_context
        self.vote_frames, self.vote_wait = vote_frames, vote_wait_s
        self.tracks: list[_Track] = []

    def tune(self, cfg) -> None:
        """Take up changed voting settings (device/tuning.py)."""
        self.min_conf, self.vote_frames, self.vote_wait = cfg.min_confidence, cfg.vote_frames, cfg.vote_wait_s

    def update(self, reads: list[PlateRead], now: float, frame=None, context=None) -> list[Confirmed]:
        out: list[Confirmed] = []
        live = []
        for tr in self.tracks:
            if now - tr.last_seen > self.timeout:
                out += self._confirm(tr)  # last chance: no frame was processed since its wait ended
            else:
                live.append(tr)
        self.tracks = live

        unique = list({r.text: r for r in reads}.values())  # one vote per plate per frame
        for r, tr in self._assign(unique):
            if tr is None:
                tr = _Track(now, now)
                self.tracks.append(tr)
            tr.last_seen, tr.box = now, r.box
            self._vote(tr, r, frame, context)

        for tr in self.tracks:
            if tr.reads >= self.vote_frames or now - tr.first_seen >= self.vote_wait:
                out += self._confirm(tr)
        return out

    def flush(self) -> list[Confirmed]:
        """Confirm what can be confirmed now, without waiting for more frames."""
        return [c for tr in self.tracks for c in self._confirm(tr)]

    def _assign(self, reads: list[PlateRead]) -> list[tuple[PlateRead, _Track | None]]:
        """Pair each read with its track: same text first, then a similar text nearby."""
        free, pairs, rest = list(self.tracks), [], []
        for r in reads:
            tr = next((tr for tr in free if r.text in tr.texts), None)
            if tr is None:
                rest.append(r)
            else:
                free.remove(tr)
                pairs.append((r, tr))
        for r in rest:
            tr = next((tr for tr in free if _near(r.box, tr.box) and any(_similar(r.text, t) for t in tr.texts)), None)
            if tr is not None:
                free.remove(tr)
            pairs.append((r, tr))
        return pairs

    def _vote(self, tr: _Track, r: PlateRead, frame, context) -> None:
        v = tr.texts.setdefault(r.text, _Votes())
        v.confs.append(r.confidence)
        if v.emitted or r.confidence <= v.best_conf:
            return
        v.best_conf, v.context = r.confidence, context
        if hasattr(context, "keep"):  # it may hold the frame, which is gone after this call
            context.keep()
        if self.photos and r.box is not None:
            from .photo import crop_vehicle, plate_in_crop
            c = crop_vehicle(frame, r.box, self.photo_context)
            if c is not None:
                v.photo = c
                v.photo_plate = plate_in_crop(r.box, frame.shape[1], frame.shape[0], self.photo_context)

    def _confirm(self, tr: _Track) -> list[Confirmed]:
        text, v = max(tr.texts.items(), key=lambda kv: sum(kv[1].confs))
        mean = sum(v.confs) / len(v.confs)
        if v.emitted or len(v.confs) < self.min_frames or mean < self.min_conf:
            return []
        v.emitted = True
        c = Confirmed(text, round(mean, 4), tr.last_seen, len(v.confs), v.photo, v.photo_plate, v.context)
        v.photo, v.photo_plate, v.context = None, None, None  # handed over; don't hold frames for the rest of the pass
        return [c]
