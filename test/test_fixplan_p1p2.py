"""Regression tests for the fix-plan items FIX-1..FIX-8 (each one edge case).

Covers: peer task guard, settings SSOT timeout default, pure module import,
bounded failure-since map, consult narrow catch, stale busy hint."""
import json
import threading


class FakeApp:
    stop = threading.Event()
    messages = []

    def add(self, kind, text="", color=None):
        pass


def _mk_agent():
    from modules.core import agent as agent_mod
    return agent_mod.Agent(FakeApp(), "http://x/v1", 5, [], [], [], {}, "", "")


# FIX-1: peer without task fails fast with a precise error, no HTTP call fired

def test_peer_missing_task_is_guarded():
    ag = _mk_agent()
    res = ag.run_tool({"name": "peer", "args": {"instance": "abc"}})
    assert isinstance(res, str) and "task" in res and res.startswith("error:")


# FIX-2: timeout default comes from settings SSOT (one config point)

def test_timeout_default_from_settings(monkeypatch):
    from modules.io import api as api_mod
    monkeypatch.setenv("NECRO_PEER_TURN_TIMEOUT_S", "77")
    assert api_mod._peer_timeout_default() == 77


# FIX-3: importing the module must not touch the filesystem

def test_import_has_no_side_effect(tmp_path, monkeypatch):
    import subprocess, sys
    code = (
        "import os; os.environ['NECRO_PEER_DIR'] = %r;"
        "from modules.io import api;"
        "assert not os.path.exists(os.environ['NECRO_PEER_DIR']), 'mkdir ran at import'"
        % str(tmp_path / "nope")
    )
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_peer_api_init_creates_dir(tmp_path, monkeypatch):
    from modules.io import api as api_mod
    d = tmp_path / "created-later"
    monkeypatch.setattr(api_mod, "PEER_DIR", d)
    assert not d.exists()
    p = api_mod.PeerAPI(FakeApp(), host="127.0.0.1", port=0)
    try:
        assert d.is_dir()  # the instance creates it, not the import
        assert p.path.exists()
    finally:
        p.close()


# FIX-4: failure-since map stays bounded under many failing peers

def test_failure_since_is_bounded(monkeypatch):
    from modules.io import api as api_mod
    monkeypatch.setattr(api_mod, "_PEER_FAILURE_SINCE", {})
    # simulate 200 distinct failing paths; eviction must keep the dict small
    for i in range(200):
        key = f"/tmp/necro/necro-{i}.json"
        api_mod._evict_expired_floats(api_mod._PEER_FAILURE_SINCE, api_mod.PEER_GRACE_PERIOD * 2,
                               __import__("time").time())
        api_mod._PEER_FAILURE_SINCE[key] = __import__("time").time()
    assert len(api_mod._PEER_FAILURE_SINCE) <= api_mod.CACHE_MAX + 1


# FIX-6: consult fallback catches only intended error types

def test_consult_fallback_propagates_programming_errors():
    import http.client
    from modules.core.helpers import ReplyError
    ag = _mk_agent()
    calls = {"n": 0}

    def boom(msgs, base=None, model=None):
        calls["n"] += 1
        raise KeyError("bug in parsing")  # programming error: must NOT become a local answer

    ag.complete = boom
    import pytest
    with pytest.raises(KeyError):
        ag.consult({"model": "m", "url": "http://x/v1"}, "question?")


def test_consult_fallback_covers_unreachable_server():
    from modules.core.helpers import ReplyError
    ag = _mk_agent()

    def dead(msgs, base=None, model=None):
        raise OSError("connection refused")  # unreachable: local fallback must kick in

    ag.complete = dead
    res = ag.consult({"model": "m", "url": "http://x/v1"}, "question?")
    assert isinstance(res, str) and ("local fallback" in res or res.startswith("[peer"))


# FIX-7: a failing peer keeps its last known busy status as a hint

def test_peer_busy_keeps_stale_status_on_failure(monkeypatch):
    from modules.io import api as api_mod
    monkeypatch.setattr(api_mod, "_PEER_BUSY", {})
    inst = {"id": "p1"}
    # first check succeeds: busy=True cached
    monkeypatch.setattr(api_mod, "peer_health", lambda i, timeout=1: (True, None))
    assert api_mod.peer_busy(inst) is True
    # peer goes down: status must stay True (stale beats unknown), not flip to None
    def down(i, timeout=1):
        raise OSError("connection refused")
    monkeypatch.setattr(api_mod, "peer_health", down)
    assert api_mod.peer_busy(inst) is True


# FIX-8: the sibling prompt string stays ASCII-safe

def test_sibling_prompt_is_ascii():
    from modules.core import agent as agent_mod
    src = open(agent_mod.__file__, encoding="utf-8").read()
    line = [l for l in src.splitlines() if "don't peer back" in l]
    assert line, "sibling prompt line not found"
    # the f-string template itself must be ASCII (the id is hex, the task is caller data)
    prefix = line[0].split("a['task']")[0]
    assert all(ord(c) < 128 for c in prefix), "non-ASCII char in sibling prompt"
