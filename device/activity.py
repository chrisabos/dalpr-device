"""A small heartbeat file the running device writes, so the updater can tell two things:

* whether the car is idle (parked, no plate read for a while), so an update never
  interrupts reading plates on the road;
* whether a freshly installed version actually came up and is processing frames.

It holds no plates and no position: version, process id, times, and GPS speed only.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

WRITE_EVERY_S = 5.0


class ActivityFile:
    def __init__(self, path: str | os.PathLike, version: str, clock=time.time):
        self.path, self.version, self.clock = Path(path), version, clock
        self.started = clock()
        self.last_plate: float | None = None
        self._last_write = 0.0
        self._speed: float | None = None

    def plate(self) -> None:
        self.last_plate = self.clock()
        self.beat(force=True)

    def beat(self, speed_mps: float | None = None, force: bool = False) -> None:
        if speed_mps is not None:
            self._speed = speed_mps
        now = self.clock()
        if not force and now - self._last_write < WRITE_EVERY_S:
            return
        self._last_write = now
        data = {"version": self.version, "pid": os.getpid(), "started": self.started, "t": now,
                "last_plate": self.last_plate, "speed_mps": self._speed}
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data))
            os.replace(tmp, self.path)
        except OSError:
            pass  # never let the heartbeat stop plate reading


def read(path: str | os.PathLike) -> dict | None:
    try:
        d = json.loads(Path(path).read_text())
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None
