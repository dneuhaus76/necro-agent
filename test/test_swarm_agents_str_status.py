"""N253: agents_str shows the live swarm status in the tool descriptions
([on]/[off]/[?]) so the model sees an offline agent before it picks it.
Also covers the tool-description rebuild (necro.swarm_tool_refresh) and its
change guard."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.io.swarm import agents_str  # noqa: E402


SWARM = [{"url": "http://192.168.1.149:8080/v1", "model": "Ornith1.5-35B"},
         {"url": "http://192.168.1.253:18080/v1", "model": "Qwen2B"}]


def test_agents_str_no_up_no_tags():
    """up=None (default): the old format, no status tags."""
    s = agents_str(SWARM)
    assert "[on]" not in s and "[off]" not in s and "[?]" not in s
    assert "Ornith1.5-35B (http://192.168.1.149:8080/v1)" in s
    assert "Qwen2B (http://192.168.1.253:18080/v1)" in s


def test_agents_str_on_off_tags():
    s = agents_str(SWARM, {("http://192.168.1.149:8080/v1", "Ornith1.5-35B"): True,
                           ("http://192.168.1.253:18080/v1", "Qwen2B"): False})
    assert "Ornith1.5-35B (http://192.168.1.149:8080/v1) [on]" in s
    assert "Qwen2B (http://192.168.1.253:18080/v1) [off]" in s


def test_agents_str_unknown_status():
    """None = not checked yet -> [?]; a missing key means the same."""
    s = agents_str(SWARM, {("http://192.168.1.149:8080/v1", "Ornith1.5-35B"): None})
    assert "Ornith1.5-35B (http://192.168.1.149:8080/v1) [?]" in s
    assert "Qwen2B (http://192.168.1.253:18080/v1) [?]" in s


def test_agents_str_empty_up_dict():
    """up={} (check not run yet): falsy -> treated like up=None, no tags, no crash."""
    s = agents_str(SWARM, {})
    assert "[?]" not in s and "[on]" not in s and "[off]" not in s


def test_agents_str_duplicate_names_stay_disambiguated():
    """the 'name@host' spelling survives the status tags."""
    dup = [{"url": "http://a:1/v1", "model": "m"}, {"url": "http://b:2/v1", "model": "m"}]
    s = agents_str(dup, {("http://a:1/v1", "m"): True})
    assert "m@a (http://a:1/v1) [on]" in s
    assert "m@b (http://b:2/v1) [?]" in s


# ---------------------------------------------------------------------------
# tool-description rebuild (necro.swarm_tool_refresh)
# ---------------------------------------------------------------------------

def test_swarm_tool_refresh_updates_descriptions(monkeypatch):
    import necro
    if not necro.SWARM:
        pytest.skip("no swarm configured")
    key = (necro.SWARM[0]["url"], necro.SWARM[0]["model"])
    monkeypatch.setitem(necro.swarm_up, key, True)
    necro.swarm_tool_refresh()
    d = next(t["function"]["description"] for t in necro.TOOLS
             if t["function"]["name"] == "delegate")
    c = next(t["function"]["description"] for t in necro.TOOLS
             if t["function"]["name"] == "consult")
    assert f"{necro.SWARM[0]['model']} ({necro.SWARM[0]['url']}) [on]" in d
    assert f"{necro.SWARM[0]['model']} ({necro.SWARM[0]['url']}) [on]" in c


def test_swarm_tool_refresh_guard_skips_unchanged(monkeypatch):
    """a second refresh without a status change must not rebuild the strings."""
    import necro
    if not necro.SWARM:
        pytest.skip("no swarm configured")
    necro.swarm_tool_refresh()
    d0 = next(t["function"]["description"] for t in necro.TOOLS
              if t["function"]["name"] == "delegate")
    sig0 = necro._swarm_refresh_sig
    necro.swarm_tool_refresh()  # nothing changed -> guard hits
    assert necro._swarm_refresh_sig == sig0
    d1 = next(t["function"]["description"] for t in necro.TOOLS
              if t["function"]["name"] == "delegate")
    assert d1 == d0


def test_swarm_tool_refresh_no_swarm_is_noop():
    """without a swarm the refresh must not touch the tool list at all."""
    import necro
    if necro.SWARM:
        pytest.skip("swarm configured - the no-op path is not reachable here")
    n0 = len(necro.TOOLS)
    necro.swarm_tool_refresh()
    assert len(necro.TOOLS) == n0
