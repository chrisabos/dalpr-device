"""Pause the camera so the GPS can get a lock.

The Camera Module 3 and its ribbon cable put out radio noise near the GPS frequency (1575 MHz)
while frames stream. A NEO-6M needs about 14 dB more signal to *find* satellites (acquisition,
-147 dBm cold) than to keep them (tracking, -161 dBm), so the noise can stop it getting a lock at
all even when it could hold one. With the camera stopped it locks in seconds.

So when there is no lock, the run loop stops the camera for a short "quiet" spell and waits for
one: at start-up (``gps_quiet_start_s``), and again whenever the lock has been gone for
``gps_quiet_after_s`` (for up to ``gps_quiet_s``). No plates are read while the camera is stopped,
which costs little: without a lock they would only be saved at an old position.
"""
from __future__ import annotations

import time


class QuietWindow:
    def __init__(self, start_s: float, after_s: float, quiet_s: float, clock=time.monotonic):
        self.start_s, self.after_s, self.quiet_s, self.clock = start_s, after_s, quiet_s, clock
        self._first = True
        self._since = clock()  # last time we had a lock, or last quiet spell ended

    def due(self, locked: bool) -> float:
        """Seconds to stop the camera for now (0 = keep going)."""
        now = self.clock()
        if locked:
            self._first = False
            self._since = now
            return 0.0
        if self._first:
            self._first = False
            if self.start_s > 0:
                return self.start_s
        if self.quiet_s > 0 and self.after_s > 0 and now - self._since >= self.after_s:
            return self.quiet_s
        return 0.0

    def done(self) -> None:
        """Call after a quiet spell, locked or not: the next one waits a full ``after_s``."""
        self._since = self.clock()


def wait_for_lock(locked, seconds: float, stop=lambda: False, sleep=time.sleep, clock=time.monotonic,
                  poll_s: float = 0.5) -> bool:
    """Wait up to ``seconds`` for ``locked()``; True if it came."""
    end = clock() + seconds
    while clock() < end and not stop():
        if locked():
            return True
        sleep(poll_s)
    return bool(locked())
