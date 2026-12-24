"""Count the plates the first scan finds, whether or not they could be read.

The detector finds the same plate again in frame after frame. ``Finds`` joins those boxes into one *find* per
plate in view, so that "found" and "read" count cars and not frames. The share of finds that end up as a saved
plate is what camera tuning tries to raise (device/tuning.py).

``steps`` says how far each find got, once its plate has left the view, by how it looked at its largest
(``looks.py``): "clear.unread" (no text), "clear.unsure" (text, but never confident enough), "clear.read", "dark.unread"
and so on. "kept" counts the reads saved for upload; the others were the same plate again, or not allowed.

A box belongs to an earlier find if its text was read before, or if it is about where that plate would be by
now: plates move further between frames the longer the gap is. It is an estimate. A car that
jumps across the picture without being read can count twice, equally for every setting being compared.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from .consensus import _similar


@dataclass
class _Find:
    box: tuple
    last_seen: float
    texts: set[str] = field(default_factory=set)
    read: bool = False
    look: str | None = None
    width: float = 0.0       # of the box ``look`` was judged on


def _gap(a: tuple, b: tuple) -> float:
    """Distance between two boxes' centres, in plate widths (inf if their sizes don't match)."""
    wa, wb = a[2] - a[0], b[2] - b[0]
    if min(wa, wb) <= 0 or max(wa, wb) > 2.5 * min(wa, wb):
        return float("inf")
    return max(abs(a[0] + a[2] - b[0] - b[2]), abs(a[1] + a[3] - b[1] - b[3])) / 2 / max(wa, wb)


class Finds:
    def __init__(self, timeout_s: float = 2.0):
        self.timeout = timeout_s
        self.found = self.read = 0   # running totals
        self.steps: Counter = Counter()   # running totals too
        self._open: list[_Find] = []
        self._gone: list[_Find] = []     # out of view; voting may still save one in the frame it was dropped

    def update(self, boxes: list[tuple[tuple, str | None]], now: float, looks: dict | None = None) -> None:
        """One frame's plates: (box, text read in it or None). ``looks`` says how each box looks (``looks.look``)."""
        self._close(self._gone)
        self._gone = [f for f in self._open if now - f.last_seen > self.timeout]
        self._open = [f for f in self._open if now - f.last_seen <= self.timeout]
        looks = looks or {}
        free, rest = list(self._open), []
        for box, text in boxes:
            same = next((f for f in free if text and any(_similar(text, t) for t in f.texts)), None)
            if same is None:
                rest.append((box, text))
            else:
                free.remove(same)
                self._seen(same, box, text, now)
        pairs = sorted(((_gap(box, f.box), i, j) for i, (box, _) in enumerate(rest) for j, f in enumerate(free)))
        done, used = set(), set()
        for gap, i, j in pairs:
            box, text = rest[i]
            # Two different texts are two cars, however close they are.
            if (i in done or j in used or gap > 3 + 6 * (now - free[j].last_seen) or (text and free[j].texts)):
                continue
            done.add(i)
            used.add(j)
            self._seen(free[j], box, text, now)
        for i, (box, text) in enumerate(rest):
            if i not in done:
                f = _Find(box, now)
                self._open.append(f)
                self.found += 1
                self._seen(f, box, text, now)

        for f in self._open:
            if f.last_seen == now and f.box in looks and f.box[2] - f.box[0] > f.width:
                f.look, f.width = looks[f.box], f.box[2] - f.box[0]

    def _close(self, finds: list[_Find]) -> None:
        for f in finds:
            if f.look:
                self.steps[f"{f.look}.{'read' if f.read else 'unsure' if f.texts else 'unread'}"] += 1

    def totals(self) -> dict[str, int]:
        return {"found": self.found, "read": self.read, **self.steps}

    @staticmethod
    def _seen(f: _Find, box, text, now) -> None:
        f.box, f.last_seen = box, now
        if text:
            f.texts.add(text)

    def saved(self, plate: str) -> str | None:
        """``plate`` was confirmed: the find it was read from counts as read, once. Returns how it looked."""
        f = next((f for f in reversed(self._gone + self._open) if plate in f.texts), None)
        if f is not None and not f.read:
            f.read = True
            self.read += 1
        return f.look if f is not None else None

    def reset(self) -> None:
        """Forget the plates in view, so they count afresh. The totals stay."""
        self._close(self._gone + self._open)
        self._gone, self._open = [], []
