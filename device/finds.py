"""Count the plates the first scan finds, whether or not they could be read.

The detector finds the same plate again in frame after frame. ``Finds`` joins those boxes into one *find* per
plate in view, so that "found" and "read" count cars and not frames. The share of finds that end up as a saved
plate is what camera tuning tries to raise (device/tuning.py).

A box belongs to an earlier find if its text was read before, or if it is about where that plate would be by
now: plates move further between frames the longer the gap is. It is an estimate. A car that
jumps across the picture without being read can count twice, equally for every setting being compared.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .consensus import _similar


@dataclass
class _Find:
    box: tuple
    last_seen: float
    texts: set[str] = field(default_factory=set)
    read: bool = False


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
        self._open: list[_Find] = []

    def update(self, boxes: list[tuple[tuple, str | None]], now: float) -> None:
        """One frame's plates: (box, text read in it or None)."""
        self._open = [f for f in self._open if now - f.last_seen <= self.timeout]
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

    @staticmethod
    def _seen(f: _Find, box, text, now) -> None:
        f.box, f.last_seen = box, now
        if text:
            f.texts.add(text)

    def saved(self, plate: str) -> None:
        """``plate`` was confirmed: the find it was read from counts as read, once."""
        f = next((f for f in reversed(self._open) if plate in f.texts), None)
        if f is not None and not f.read:
            f.read = True
            self.read += 1

    def reset(self) -> None:
        """Forget the plates in view, so they count afresh. The totals stay."""
        self._open = []
