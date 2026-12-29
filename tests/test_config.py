import json
from dataclasses import asdict

from device.config import Config


def full_dump(**changes) -> str:
    """What pairing with 0.10.0 left behind: every setting, with that version's defaults."""
    old = {"roi": [0.2, 0.3, 0.6, 0.45], "zoom_anchor": [0.5, 0.4], "min_frames": 3, "min_confidence": 0.8}
    return json.dumps({**asdict(Config()), **old, "device_id": "d1", **changes})


def test_camera_paired_with_an_older_version_gets_the_new_defaults(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(full_dump())
    cfg, new = Config.load(p), Config()
    assert (cfg.roi, cfg.zoom_anchor, cfg.min_frames, cfg.min_confidence) == \
        (new.roi, new.zoom_anchor, new.min_frames, new.min_confidence)
    assert cfg.device_id == "d1"


def test_camera_paired_with_0_11_gets_the_higher_confidence_bar(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(full_dump(min_confidence=0.5))
    assert Config.load(p).min_confidence == 0.7
    p.write_text(json.dumps({"min_confidence": 0.5}))      # set by hand
    assert Config.load(p).min_confidence == 0.5


def test_changed_settings_are_kept(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(full_dump(roi=[0.1, 0.25, 0.8, 0.55], camera_rotation=0))
    cfg = Config.load(p)
    assert cfg.roi == [0.1, 0.25, 0.8, 0.55] and cfg.camera_rotation == 0


def test_old_values_set_by_hand_are_kept(tmp_path):
    p = tmp_path / "config.json"
    p.write_text(json.dumps({"roi": [0.2, 0.3, 0.6, 0.45], "min_frames": 3}))
    cfg = Config.load(p)
    assert cfg.roi == [0.2, 0.3, 0.6, 0.45] and cfg.min_frames == 3


def test_save_writes_only_what_differs_and_loads_back(tmp_path):
    cfg = Config(device_id="d1", backend_url="https://example.org", min_frames=3)
    p = cfg.save(tmp_path / "config.json")
    assert json.loads(p.read_text()) == {"device_id": "d1", "backend_url": "https://example.org", "min_frames": 3}
    assert Config.load(p) == cfg
