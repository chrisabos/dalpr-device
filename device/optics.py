"""Focus, zoom, and which part of the picture to read.

By default (``focus_mode: fixed``) the lens stays at ``lens_position``, which keeps 5 to 50 m sharp, and nothing
zooms, so every frame is searched the same way. The rest of this describes ``focus_mode: speed``.

The faster the car, the further ahead the plates that matter are: at 30 mph the car you will
pass in a second is about 13 m away; when parked, a plate could be anywhere from the bumper in
front to across the lot. So instead of one fixed focus distance, ``FocusPlanner`` picks a
*target distance* from GPS speed and turns it into two settings:

* **Lens position** (dioptres = 1 / metres) for cameras with a motorised focus (Camera Module 3).
  Fixed-focus lenses (``lens_position: null``) skip this and only zoom.
* **Software zoom** of the middle view (see ``views``). The plate detector shrinks every frame to a small square
  (384 px), so a distant plate in a wide ROI ends up only a few pixels wide there and is never
  detected. Cropping tighter around the road ahead makes it several times bigger for the
  detector. OCR still runs on the native-resolution crop, so no detail is lost. The trade-off is
  a narrower view, so zoom is capped (``max_zoom``), and the side views never zoom.

While moving: ``distance = speed x focus_lookahead_s``, clamped to [``focus_near_m``,
``focus_far_m``]; zoom rises linearly from 1x at the near distance to ``max_zoom`` at the far one.

While stopped (or with no speed from GPS): rotate through ``sweep_distances_m``, holding each
for ``sweep_dwell_s`` so a plate gets enough frames at each setting to pass multi-frame consensus.

Speed is smoothed and the stopped/moving switch has hysteresis, so GPS jitter at a red light
doesn't flip between modes, and small changes don't nudge the lens every frame.
"""
from __future__ import annotations

from dataclasses import dataclass

LENS_STEP_DPT = 0.02   # ignore lens changes smaller than this (dioptres)
ZOOM_STEP = 0.05       # ignore zoom changes smaller than this


@dataclass(frozen=True)
class Optics:
    distance_m: float            # where focus and zoom are aimed
    lens_position: float | None  # dioptres for LensPosition; None = fixed-focus lens, don't drive it
    zoom: float                  # 1.0 = the whole ROI; 2.0 = the middle half of it in each direction
    mode: str                    # "moving" | "sweep" | "fixed"


class FocusPlanner:
    def __init__(self, cfg):
        self.cfg = cfg
        self.speed: float | None = None   # smoothed m/s
        self.stopped = True
        self._sweep_i = 0
        self._sweep_t0: float | None = None
        self.current: Optics | None = None

    # --- pure mapping, easy to test ---
    def optics_for(self, distance_m: float, mode: str) -> Optics:
        c = self.cfg
        near, far = c.focus_near_m, max(c.focus_far_m, c.focus_near_m + 1e-6)
        d = min(max(distance_m, near), far)
        zoom = 1.0 + (max(c.max_zoom, 1.0) - 1.0) * (d - near) / (far - near)
        lens = None if c.lens_position is None else round(1.0 / d, 3)
        return Optics(round(d, 2), lens, round(zoom, 3), mode)

    def fixed(self) -> Optics:
        lp = self.cfg.lens_position
        return Optics(round(1.0 / lp, 2) if lp else float("inf"), lp, 1.0, "fixed")

    def update(self, speed_mps: float | None, now: float) -> Optics:
        """Called once per frame. Returns the optics to use now (same object if nothing changed)."""
        c = self.cfg
        if c.focus_mode != "speed":
            want = self.fixed()
        else:
            if speed_mps is None:
                self.speed = None
            else:
                self.speed = speed_mps if self.speed is None else 0.6 * self.speed + 0.4 * speed_mps
            s = self.speed
            if s is None or s < c.stopped_speed_mps:
                self.stopped = True
            elif s > c.stopped_speed_mps * 1.5:
                self.stopped = False
            if self.stopped:
                dists = c.sweep_distances_m or [c.focus_near_m]
                if self._sweep_t0 is None or self.current is None or self.current.mode != "sweep":
                    self._sweep_t0, self._sweep_i = now, 0
                elif now - self._sweep_t0 >= c.sweep_dwell_s:
                    self._sweep_t0, self._sweep_i = now, (self._sweep_i + 1) % len(dists)
                want = self.optics_for(dists[self._sweep_i % len(dists)], "sweep")
            else:
                want = self.optics_for(s * c.focus_lookahead_s, "moving")
        if self._close_enough(want):
            return self.current
        self.current = want
        return want

    def _close_enough(self, want: Optics) -> bool:
        cur = self.current
        if cur is None or cur.mode != want.mode:
            return False
        if (cur.lens_position is None) != (want.lens_position is None):
            return False
        lens_same = cur.lens_position is None or abs(cur.lens_position - want.lens_position) < LENS_STEP_DPT
        return lens_same and abs(cur.zoom - want.zoom) < ZOOM_STEP


Rect = tuple[int, int, int, int]  # x, y, w, h in pixels

SIDE_WIDTH = 0.55  # of the ROI: the left and right views overlap, so a plate in the middle isn't cut by both


def views(cfg, look: Rect, zoom: float) -> list[tuple[str, Rect]]:
    """The parts of the ROI (``look``) to read, one per frame, in turn: [(name, rect), ...].

    The detector shrinks every view to a small square, and the width decides by how much. So a
    view is narrow (that keeps distant plates big enough to find) but as tall as it is wide
    where the ROI allows, which costs nothing.

    * ``center``: the road ahead, ``center_width`` of the ROI, narrowed by ``zoom``.
    * ``left`` / ``right``: just over half the ROI each and never zoomed, so the next lanes and
      parked cars are still looked at when the middle view zooms in at speed.

    The middle gets every other frame: that is where plates are furthest away.
    """
    x0, y0, w, h = look
    ax, ay = cfg.zoom_anchor or (0.5, 0.5)

    def view(width: float, cx: float) -> Rect:
        vw = min(w, max(2, int(width)))
        vh = min(h, vw)
        x = min(max(int(cx - vw / 2), 0), w - vw)
        y = min(max(int(ay * h - vh / 2), 0), h - vh)
        return x0 + x, y0 + y, vw, vh

    if not cfg.side_views:  # one view: the whole ROI, or its middle when zoomed in
        return [("center", look if zoom <= 1.0001 else view(w / zoom, ax * w))]
    center = ("center", view(w * cfg.center_width / max(zoom, 1.0), ax * w))
    return [center, ("left", view(w * SIDE_WIDTH, 0)), center, ("right", view(w * SIDE_WIDTH, w))]
