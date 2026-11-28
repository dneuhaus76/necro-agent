"""Final gap closure: probe.has_details (top-level) + swarm.check_loop (infinite, tested via mock).
All other remaining gaps are nested closures (not importable, exercised indirectly)."""
import pytest

from modules.core import probe
from modules.io import swarm


# ---- probe.has_details ----

def test_has_details_none_info():
    """No info at all -> False."""
    assert probe.has_details(None, 4096) is False

def test_has_details_with_arch():
    """arch is set -> True (real details published)."""
    assert probe.has_details({"arch": "llama", "ctx": 4096}, 4096) is True

def test_has_details_ctx_differs():
    """ctx differs from the fallback -> True (server published a real value)."""
    assert probe.has_details({"arch": "", "ctx": 8192}, 4096) is True

def test_has_details_only_fallback():
    """No arch, ctx equals the fallback -> False (only the default was filled in)."""
    assert probe.has_details({"arch": "", "ctx": 4096}, 4096) is False


# ---- swarm.check_loop (infinite: stop after one pass via a sleep that raises) ----

def test_check_loop_fires_on_change(monkeypatch):
    """check_loop calls on_change when the status map changes, then sleeps.
    We stop the loop by making time.sleep raise StopLoop."""
    class StopLoop(Exception):
        pass

    def fake_probe(url, token):
        return None  # all up
    monkeypatch.setattr(swarm, "_probe", fake_probe)
    import modules.core.inference as inf
    monkeypatch.setattr(inf, "token_for", lambda url, auth=None: "")

    changes = []
    def fake_sleep(s):
        raise StopLoop()  # stop after the first pass + on_change
    monkeypatch.setattr("time.sleep", fake_sleep)

    swarm_list = [{"url": "http://a:8080", "model": "m1"}]
    try:
        swarm.check_loop(swarm_list, on_change=lambda up: changes.append(up))
    except StopLoop:
        pass
    assert len(changes) == 1
    assert changes[0][("http://a:8080", "m1")] is True

def test_check_loop_no_fire_on_unchanged(monkeypatch):
    """on_change must NOT fire when the status map is unchanged.
    Two passes with the same result -> only one on_change call."""
    class StopLoop(Exception):
        pass

    def fake_probe(url, token):
        return None  # all up, both passes
    monkeypatch.setattr(swarm, "_probe", fake_probe)
    import modules.core.inference as inf
    monkeypatch.setattr(inf, "token_for", lambda url, auth=None: "")

    changes = []
    sleeps = []
    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) == 2:
            raise StopLoop()
    monkeypatch.setattr("time.sleep", fake_sleep)

    swarm_list = [{"url": "http://a:8080", "model": "m1"}]
    try:
        swarm.check_loop(swarm_list, on_change=lambda up: changes.append(up))
    except StopLoop:
        pass
    # First pass: status changes {} -> {up} -> fires. Second pass: unchanged -> no fire.
    assert len(changes) == 1

def test_check_once_transient_recovery(monkeypatch):
    """First probe attempt fails, second succeeds -> agent is marked up.
    This is the critical path: a single network blip must not mark a model offline."""
    attempts = []
    def fake_probe(url, token):
        attempts.append(1)
        if len(attempts) == 1:
            raise ConnectionError("transient blip")
        return None  # second attempt succeeds
    monkeypatch.setattr(swarm, "_probe", fake_probe)
    import modules.core.inference as inf
    monkeypatch.setattr(inf, "token_for", lambda url, auth=None: "")
    monkeypatch.setattr("time.sleep", lambda s: None)

    swarm_list = [{"url": "http://a:8080", "model": "m1"}]
    up = swarm.check_once(swarm_list)
    assert up[("http://a:8080", "m1")] is True
    assert len(attempts) == 2  # both attempts were made

def test_check_loop_bad_env_delay(monkeypatch):
    """A bad NECRO_SWARM_CHECK env value must not kill the loop (falls back to default)."""
    import os
    class StopLoop(Exception):
        pass

    def fake_probe(url, token):
        return None
    monkeypatch.setattr(swarm, "_probe", fake_probe)
    import modules.core.inference as inf
    monkeypatch.setattr(inf, "token_for", lambda url, auth=None: "")

    changes = []
    sleeps = []
    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) == 1:
            raise StopLoop()
    monkeypatch.setattr("time.sleep", fake_sleep)
    monkeypatch.setenv("NECRO_SWARM_CHECK", "not-a-number")

    swarm_list = [{"url": "http://a:8080", "model": "m1"}]
    try:
        swarm.check_loop(swarm_list, on_change=lambda up: changes.append(up))
    except StopLoop:
        pass
    # The bad env value falls back to default_delay=30
    assert sleeps[0] == 30
