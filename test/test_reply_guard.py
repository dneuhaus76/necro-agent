"""edge robustness - a reply without content/message must give a precise
error string, never a TypeError/AttributeError traceback; and modules must import
without a necro.cfg in the cwd (no config side effects at import time)."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from modules.core.agent import Agent, ReplyError, content_of, parse_reply

BODIES = {
    "ok": {"choices": [{"message": {"content": "hallo"}}]},
    "no_content": {"choices": [{"message": {}}]},
    "null_content": {"choices": [{"message": {"content": None}}]},
    "null_message": {"choices": [{"message": None}]},
    "no_choices": {"choices": []},
    "null_choices": {"choices": None},
    "not_a_dict": [{"choices": [{"message": {"content": "x"}}]}],
    "parts": {"choices": [{"message": {"content": [{"type": "text", "text": "a"},
                                                 {"type": "image", "data": "..."},
                                                 {"type": "text", "text": "b"}]}}]},
}


# ---------------------------------------------------------------- pure helpers
@pytest.mark.parametrize("name", ["no_content", "null_content"])
def test_content_of_missing_content_is_empty(name):
    assert content_of(parse_reply(json.dumps(BODIES[name]))) == ""


def test_content_of_parts_and_plain():
    assert content_of({"content": "text"}) == "text"
    assert content_of(parse_reply(json.dumps(BODIES["parts"]))) == "ab"  # text parts only
    assert content_of(None) == "" and content_of({"content": 42}) == ""  # guard: wrong type


@pytest.mark.parametrize("name,reason", [
    ("null_message", "message"),
    ("no_choices", "choices"),
    ("null_choices", "choices"),
    ("not_a_dict", "choices"),
])
def test_parse_reply_malformed_raises_reply_error(name, reason):
    with pytest.raises(ReplyError) as ei:
        parse_reply(json.dumps(BODIES[name]))
    assert reason in str(ei.value)
    assert not isinstance(ei.value, (TypeError, AttributeError, IndexError, KeyError))


def test_parse_reply_non_json():
    with pytest.raises(ReplyError) as ei:
        parse_reply(b"<html>502 Bad Gateway</html>")
    assert "not JSON" in str(ei.value)


def test_peer_prompt_malformed_reply(monkeypatch):
    """A peer answering with a body without 'result' must not raise KeyError."""
    import io

    from modules.io import api

    class FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr("urllib.request.urlopen", lambda *a, **k: FakeResp(b'{"ok": true}'))
    out = api.peer_prompt({"id": "abc", "port": 1, "token": "t"}, "task", timeout=1)
    assert out.startswith("error: peer abc sent a malformed reply")


# ------------------------------------------------- no import-time config side effect
def test_modules_import_without_necro_cfg(tmp_path):
    """modules/ must not read necro.cfg at import time (no ci
    side effects): a plain import in an empty cwd works."""
    root = Path(__file__).resolve().parent.parent
    for mod in ("modules.core.agent", "modules.core.turn", "modules.ui.view", "modules.io.api"):
        r = subprocess.run([sys.executable, "-c", f"import {mod}"], cwd=tmp_path,
                           env={"PYTHONPATH": str(root), "PATH": "/usr/bin:/bin"},
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, f"{mod}: {r.stderr.strip()}"
        assert not (tmp_path / "necro.cfg").exists()  # nothing was created either


def test_no_module_imports_necro_toplevel():
    """The layer rule: modules/ never imports necro (that would re-run the config
    loader at import time). necro.py injects its values instead."""
    root = Path(__file__).resolve().parent.parent / "modules"
    offenders = [str(p.relative_to(root)) for p in root.rglob("*.py")
                 if "import necro" in p.read_text(errors="replace")]
    assert offenders == []


def test_config_module_has_no_cfg_global():
    from modules.core import config
    assert not hasattr(config, "CFG")  # validate(cfg) takes the dict as a parameter
