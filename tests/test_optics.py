import numpy as np
import pytest

from device.config import Config
from device.optics import FocusPlanner, views


def planner(**kw):
    return FocusPlanner(Config(**{"focus_mode": "speed", "lens_position": 0.15, **kw}))


def drive(p, speeds, dt=0.3, t0=0.0):
    out, t = [], t0
    for s in speeds:
        out.append(p.update(s, t))
        t += dt
    return out


def test_moving_aims_further_with_speed():
    p = planner()
    slow = drive(p, [4.5] * 20)[-1]          # ~10 mph
    fast = drive(p, [13.4] * 20, t0=10)[-1]  # ~30 mph
    assert slow.mode == fast.mode == "moving"
    assert slow.distance_m == pytest.approx(4.5, abs=0.1) and fast.distance_m == pytest.approx(13.4, abs=1.0)
    assert fast.lens_position < slow.lens_position          # dioptres fall as distance rises
    assert fast.lens_position == pytest.approx(1 / fast.distance_m, abs=0.001)
    assert 1.0 < slow.zoom < fast.zoom <= 1.5


def test_highway_clamps_to_far_and_max_zoom():
    o = drive(planner(), [31.0] * 20)[-1]  # ~70 mph
    assert o.distance_m == 15.0 and o.zoom == 1.5 and o.lens_position == pytest.approx(1 / 15, abs=1e-3)


def test_stopped_rotates_through_sweep_distances():
    p = planner(sweep_distances_m=[4.0, 8.0, 15.0], sweep_dwell_s=1.45)
    seen = [o.distance_m for o in drive(p, [0.0] * 40, dt=0.3)]  # 12 s parked
    assert set(seen) == {4.0, 8.0, 15.0}
    # holds each step for the dwell (5 frames at 0.3 s), then moves on in order
    assert seen[:5] == [4.0] * 5 and seen[5] == 8.0 and seen[10] == 15.0 and seen[15] == 4.0
    assert all(o.mode == "sweep" for o in drive(p, [0.0], t0=20))


def test_no_speed_from_gps_sweeps():
    assert drive(planner(), [None] * 3)[-1].mode == "sweep"


def test_gps_jitter_at_a_light_does_not_flip_modes():
    p = planner()
    modes = {o.mode for o in drive(p, [0.0, 1.2, 0.3, 1.3, 0.2, 1.1, 0.0] * 4)}
    assert modes == {"sweep"}


def test_small_speed_changes_keep_the_same_settings():
    p = planner()
    a = drive(p, [10.0] * 20)[-1]
    b = drive(p, [10.1, 9.95, 10.05], t0=10)[-1]
    assert b is a  # same object: the run loop doesn't touch the lens


def test_fixed_mode_uses_lens_position_without_zoom():
    o = drive(planner(focus_mode="fixed", lens_position=0.15), [20.0, 0.0])[-1]
    assert o.mode == "fixed" and o.lens_position == 0.15 and o.zoom == 1.0


def test_default_focus_is_sharp_from_5_to_50_m_at_any_speed():
    cfg = Config()
    p = FocusPlanner(cfg)
    assert {(o.lens_position, o.zoom) for o in drive(p, [None, 0.0, 5.0, 30.0])} == {(cfg.lens_position, 1.0)}
    # Camera Module 3: 4.74 mm f/1.8, 1.4 um pixels. Blur in pixels = f^2 / N * defocus / pixel size.
    blur = [0.00474 ** 2 / 1.8 * abs(1 / d - cfg.lens_position) / 1.4e-6 for d in (5, 9, 20, 50)]
    assert max(blur) < 1.0


def test_fixed_focus_lens_zooms_but_never_drives_lens():
    o = drive(planner(lens_position=None), [13.4] * 20)[-1]
    assert o.lens_position is None and o.zoom > 1.0


LOOK = (0, 259, 4608, 2073)   # the default ROI at full resolution, below the photo headroom


def test_views_take_turns_and_cover_the_whole_width_at_any_zoom():
    for zoom in (1.0, 1.5):
        parts = views(Config(), LOOK, zoom)
        assert [n for n, _ in parts] == ["center", "left", "center", "right"]
        rects = dict(parts)
        for x, y, w, h in rects.values():                 # inside the ROI
            assert x >= 0 and y >= 259 and x + w <= 4608 and y + h <= 259 + 2073
        lx, _, lw, lh = rects["left"]
        rx, _, rw, rh = rects["right"]
        assert lx == 0 and rx + rw == 4608 and lx + lw > rx + 400   # overlap: wider than a near plate
        assert lh == rh == 2073


def test_zoom_narrows_the_middle_view_but_it_stays_tall():
    cfg = Config(center_width=0.6)
    (_, a), (_, b) = views(cfg, LOOK, 1.0)[0], views(cfg, LOOK, 1.5)[0]
    assert a[2] == 2764 and a[3] == 2073 and b[2] == b[3] == 1843
    top = b[1] - 259 + 0.1 * 2592
    assert top / 2592 < 0.15                              # used to be 0.33 at speed


def test_default_middle_view_is_as_narrow_as_it_used_to_be_at_speed():
    assert views(Config(), LOOK, 1.0)[0][1][2] == 1843


def test_one_view_without_side_views():
    cfg = Config(side_views=False)
    assert views(cfg, LOOK, 1.0) == [("center", LOOK)]
    assert views(cfg, (0, 30, 200, 100), 2.0) == [("center", (50, 30, 100, 100))]
