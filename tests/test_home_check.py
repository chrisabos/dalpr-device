"""pair/register refuse to save the key where an installed service won't read it."""
from types import SimpleNamespace

import device.__main__ as cli
import device.config as config
from device.config import Config, stray_home


def _setup(tmp_path, monkeypatch, service_exists=True):
    svc = tmp_path / "var-lib-alpr-device"
    if service_exists:
        svc.mkdir()
    monkeypatch.setattr(config, "SERVICE_HOME", svc)
    monkeypatch.delenv("ALPR_HOME", raising=False)
    return svc


def test_stray_home_flags_other_folder(tmp_path, monkeypatch):
    svc = _setup(tmp_path, monkeypatch)
    assert stray_home(tmp_path / "home" / ".alpr-device")
    assert stray_home(svc) is None


def test_no_service_installed_is_fine(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, service_exists=False)
    assert stray_home(tmp_path / "laptop") is None


def test_explicit_alpr_home_is_respected(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    monkeypatch.setenv("ALPR_HOME", str(tmp_path / "elsewhere"))
    assert stray_home(tmp_path / "elsewhere") is None


def test_pair_refuses_before_contacting_server(tmp_path, monkeypatch, capsys):
    _setup(tmp_path, monkeypatch)
    cfg = Config(home=str(tmp_path / "home" / ".alpr-device"))
    a = SimpleNamespace(backend="http://127.0.0.1:9", force=False)
    assert cli.cmd_pair(cfg, a) == 1
    assert "dalpr pair" in capsys.readouterr().err
    assert not (tmp_path / "home" / ".alpr-device" / "api_key").exists()
