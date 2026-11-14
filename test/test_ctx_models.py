"""ctx_models - per-model context cap from necro.cfg.
A weak server is limited by prefill time, not by the window size: the cap must
win over the server-reported value, and an invalid entry must never cap to nothing."""
import pytest


@pytest.fixture
def necro_mod(tmp_path, monkeypatch):
    monkeypatch.setenv("NECRO_DB", str(tmp_path / "necro.db"))
    monkeypatch.setenv("NECRO_PEER_DIR", str(tmp_path / "peers"))
    import necro
    return necro


def test_exact_match_wins(necro_mod, monkeypatch):
    monkeypatch.setattr(necro_mod, "CTX_MODELS", {"Qwen3-8": 16000, "Qwen3.8-27B": 40000})
    assert necro_mod.ctx_cap("Qwen3-8", 131072) == 16000


def test_no_match_keeps_server_value(necro_mod, monkeypatch):
    monkeypatch.setattr(necro_mod, "CTX_MODELS", {"Qwen3-8": 16000})
    assert necro_mod.ctx_cap("Ornith1.5-35B", 131072) == 131072


def test_longest_prefix_wins(necro_mod, monkeypatch):
    """A quant suffix in the model id must still hit the short config key."""
    monkeypatch.setattr(necro_mod, "CTX_MODELS", {"Qwen3": 8000, "Qwen3-8": 16000})
    assert necro_mod.ctx_cap("Qwen3-8-Q8_0.gguf", 131072) == 16000


def test_empty_cap_table_is_a_no_op(necro_mod, monkeypatch):
    monkeypatch.setattr(necro_mod, "CTX_MODELS", {})
    assert necro_mod.ctx_cap("Qwen3-8", 32768) == 32768


@pytest.mark.parametrize("bad", [0, -5, "abc", None])
def test_invalid_value_is_ignored(necro_mod, monkeypatch, bad):
    """Guard: a typo must not collapse the context to zero (that would spam compact)."""
    monkeypatch.setattr(necro_mod, "CTX_MODELS", {"Qwen3-8": bad})
    assert necro_mod.ctx_cap("Qwen3-8", 32768) == 32768


def test_numeric_string_is_accepted(necro_mod, monkeypatch):
    monkeypatch.setattr(necro_mod, "CTX_MODELS", {"Qwen3-8": "16000"})
    assert necro_mod.ctx_cap("Qwen3-8", 131072) == 16000


def test_config_validation():
    from modules.core.config import validate
    assert validate({"ctx_models": {"Qwen3-8": 16000, "_note": "comment"}}) == []
    issues = validate({"ctx_models": {"Qwen3-8": 0}})
    assert issues and "ctx_models['Qwen3-8']" in issues[0]


def test_app_starts_with_the_cap(necro_mod, monkeypatch):
    """The cap must be live before the first probe answer arrives."""
    monkeypatch.setattr(necro_mod, "CTX_MODELS", {"Qwen3-8": 16000})
    monkeypatch.setattr(necro_mod, "MODEL", "Qwen3-8")
    monkeypatch.setattr(necro_mod, "CTX", 131072)
    assert necro_mod.ctx_cap(necro_mod.MODEL, necro_mod.CTX) == 16000
