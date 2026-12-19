import pytest

from device.geofence import Geofence, state_at

FENCE = Geofence(["ME", "NH", "AR"], border_buffer_m=2000)


@pytest.mark.parametrize("lat,lon,state", [
    (30.2672, -97.7431, "TX"), (42.3601, -71.0589, "MA"), (34.0522, -118.2437, "CA"), (39.7392, -104.9903, "CO"),
    (33.7490, -84.3880, "GA"), (33.5124, -82.0807, "GA")])  # Atlanta, Grovetown
def test_allowed_states(lat, lon, state):
    d = FENCE.check(lat, lon)
    assert d.allowed and d.state == state


@pytest.mark.parametrize("lat,lon,state", [
    (43.6591, -70.2568, "ME"), (43.2081, -71.5376, "NH"), (34.7465, -92.2896, "AR")])
def test_blocked_states(lat, lon, state):
    d = FENCE.check(lat, lon)
    assert not d.allowed and d.state == state and state in d.reason


def test_border_buffer_blocks_near_blocked_state():
    # Texarkana, TX sits on the Arkansas line.
    d = FENCE.check(33.4251, -94.0477)
    assert not d.allowed and "AR" in d.reason


def test_outside_us_fails_closed():
    assert not FENCE.check(30.0, -60.0).allowed      # Atlantic
    assert not FENCE.check(45.5017, -73.5673).allowed  # Montreal
    assert state_at(0, 0) is None


def test_blocked_list_is_configurable():
    assert Geofence([], 0).check(33.7490, -84.3880).allowed
    assert not Geofence(["TX"], 0).check(30.2672, -97.7431).allowed
