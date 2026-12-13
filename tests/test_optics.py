import numpy as np
import pytest

from device.config import Config
from device.optics import FocusPlanner, zoom_crop


def planner(**kw):
    return FocusPlanner(Config(**kw))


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


def test_fixed_focus_lens_zooms_but_never_drives_lens():
    o = drive(planner(lens_position=None), [13.4] * 20)[-1]
    assert o.lens_position is None and o.zoom > 1.0


def test_zoom_crop_native_pixels_and_anchor():
    f = np.arange(100 * 200, dtype=np.uint32).reshape(100, 200)
    assert zoom_crop(f, 1.0, [0.5, 0.4]) is f
    c = zoom_crop(f, 2.0, [0.5, 0.4])
    assert c.shape == (50, 100) and c[0, 0] == f[15, 50]       # centred at x=100, y=40
    edge = zoom_crop(f, 2.0, [1.0, 0.0])                        # clamped inside the frame
    assert edge.shape == (50, 100) and edge[0, 0] == f[0, 100]
