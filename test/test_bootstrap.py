"""Unit tests for modules/bootstrap (config loading + settings resolution).
Pure functions only - no side effects beyond reading env/cfg passed in."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.bootstrap.config import (
    cap,
    cap_key,
    flag_setting,
    int_setting,
    load_cfg,
    num,
)


def test_int_setting_env_wins(monkeypatch):
    monkeypatch.setenv("NECRO_X", "42")
    assert int_setting("NECRO_X", "x", 7, {"x": 9}) == 42


def test_int_setting_cfg_then_default(monkeypatch):
    monkeypatch.delenv("NECRO_X", raising=False)
    assert int_setting("NECRO_X", "x", 7, {"x": 9}) == 9
    assert int_setting("NECRO_X", "x", 7, {}) == 7


def test_int_setting_bad_value_exits(monkeypatch):
    monkeypatch.setenv("NECRO_X", "abc")
    import pytest
    with pytest.raises(SystemExit):
        int_setting("NECRO_X", "x", 7, {})


def test_flag_setting(monkeypatch):
    monkeypatch.delenv("NECRO_F", raising=False)
    assert flag_setting("NECRO_F", "f", False, {}) is False
    assert flag_setting("NECRO_F", "f", False, {"f": True}) is True
    monkeypatch.setenv("NECRO_F", "0")
    assert flag_setting("NECRO_F", "f", True, {"f": True}) is False


def test_load_cfg_first_file_wins(tmp_path, monkeypatch):
    (tmp_path / "necro.cfg").write_text('{"model": "m1"}')
    home = tmp_path / "home"
    home.mkdir()
    (home / "necro.cfg").write_text('{"model": "m2"}')
    monkeypatch.chdir(tmp_path)
    path, cfg = load_cfg(home)  # script_dir=home must NOT win over cwd
    assert path == str(tmp_path / "necro.cfg") and cfg["model"] == "m1"


def test_load_cfg_invalid_json_is_skipped(tmp_path, monkeypatch):
    (tmp_path / "necro.cfg").write_text("[not, an, object]")
    monkeypatch.chdir(tmp_path)
    # Isolate HOME: Path.home() must not pick up the real user config.
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    path, cfg = load_cfg(tmp_path)
    assert path is None and cfg == {}


def test_load_cfg_xdg_config_dir(tmp_path, monkeypatch):
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    (xdg / "necro").mkdir(parents=True)
    (xdg / "necro" / "necro.cfg").write_text('{"model": "xdg-model"}')
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    monkeypatch.chdir(tmp_path)  # cwd has no necro.cfg
    path, cfg = load_cfg(tmp_path / "script")
    assert path == str(xdg / "necro" / "necro.cfg") and cfg["model"] == "xdg-model"


def test_load_cfg_env_override_wins(tmp_path, monkeypatch):
    (tmp_path / "custom.cfg").write_text('{"model": "env-model"}')
    monkeypatch.setenv("HOME", str(tmp_path / "empty-home"))
    monkeypatch.setenv("NECRO_CFG", str(tmp_path / "custom.cfg"))
    monkeypatch.chdir(tmp_path)
    path, cfg = load_cfg(tmp_path)  # cwd has no necro.cfg, env must still win
    assert path == str(tmp_path / "custom.cfg") and cfg["model"] == "env-model"


def test_cap_key_and_cap(monkeypatch):
    models = {"Qwen3-8": 16000, "*": 60000}
    assert cap_key("Qwen3-8-Q8_0.gguf", models) == "Qwen3-8"
    assert cap_key("Other", models) == "*"
    assert cap("Qwen3-8", models, 131072) == 16000
    assert cap("Other", models, 131072) == 60000
    assert cap_key("Other", {}) is None
    assert cap("Other", {}, 8192) == 8192


def test_num_thousands_separator():
    assert num(12345) == "12'345"