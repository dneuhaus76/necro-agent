"""Tier A gap tests: pure functions, no mocks (or trivial monkeypatch).
Covers: context.py, providers.py, swarm.py, render.py (fg/bg/chunks), subagent.py, view.py git_branch."""
import pytest

from modules.core import context, providers, palette
from modules.io import swarm
from modules.ui import render, subagent
from modules.ui import view


# ---- context.py ----

def test_under_after_trim_no_usage():
    """No real usage -> plain estimate comparison."""
    assert context.under_after_trim(None, 10000, 8000, 20000) is True   # 8000 < 16000
    assert context.under_after_trim(None, 10000, 17000, 20000) is False  # 17000 >= 16000

def test_under_after_trim_with_usage():
    """Real usage scales freed chars by used/est_before."""
    # used=15000, est_before=10000, est_after=8000, ctx=20000
    # scaled_freed = (10000-8000) * (15000/10000) = 3000
    # 15000 - 3000 = 12000 < 16000 -> True
    assert context.under_after_trim(15000, 10000, 8000, 20000) is True
    # used=19000, est_before=10000, est_after=9000, ctx=20000
    # scaled_freed = (10000-9000) * (19000/10000) = 1900
    # 19000 - 1900 = 17100 >= 16000 -> False
    assert context.under_after_trim(19000, 10000, 9000, 20000) is False

def test_under_after_trim_zero_est_before():
    """est_before=0 with usage -> True (no division by zero)."""
    assert context.under_after_trim(5000, 0, 0, 10000) is True

def test_tool_stats_no_errors():
    fails, chars = context.tool_stats(["ok result", "another"])
    assert fails == 0
    assert chars == len("ok result") + len("another")

def test_tool_stats_with_errors():
    fails, chars = context.tool_stats(["error: boom", "fine"])
    assert fails == 1
    assert chars == len("error: boom") + len("fine")

def test_tool_stats_empty():
    fails, chars = context.tool_stats([])
    assert fails == 0
    assert chars == 0

def test_tool_detail_mixed():
    items = [
        ("bash", "ok output", 100),
        ("read_file", "error: not found", 50),
        ("bash", "second ok", 200),
    ]
    d = context.tool_detail(items)
    assert d["bash"]["calls"] == 2
    assert d["bash"]["fails"] == 0
    assert d["bash"]["chars"] == len("ok output") + len("second ok")
    assert d["bash"]["ms"] == 300
    assert d["read_file"]["calls"] == 1
    assert d["read_file"]["fails"] == 1
    assert d["read_file"]["chars"] == len("error: not found")

def test_tool_detail_empty():
    assert context.tool_detail([]) == {}


# ---- providers.py ----

def test_host_of_http():
    assert providers.host_of("http://localhost:8080/v1") == "localhost"

def test_host_of_https():
    assert providers.host_of("https://api.deepseek.com/v1") == "api.deepseek.com"

def test_host_of_no_scheme():
    assert providers.host_of("myhost:9000") == ""  # urlparse gives no hostname without scheme

def test_thinking_field_bool():
    """OpenAI default: thinking is a plain bool."""
    assert providers.thinking_field(providers.OPENAI, True) is True
    assert providers.thinking_field(providers.OPENAI, False) is False

def test_thinking_field_omit():
    """Google: field must be omitted (returns None)."""
    assert providers.thinking_field(providers.GOOGLE, True) is None
    assert providers.thinking_field(providers.GOOGLE, False) is None

def test_thinking_field_struct():
    """DeepSeek: thinking is a struct."""
    assert providers.thinking_field(providers.DEEPSEEK, True) == {"type": "enabled"}
    assert providers.thinking_field(providers.DEEPSEEK, False) == {"type": "disabled"}

def test_thinking_field_from_base_url():
    """Passing a base URL string resolves the profile first."""
    assert providers.thinking_field("https://api.deepseek.com/v1", True) == {"type": "enabled"}


# ---- swarm.py ----

def test_from_env_basic():
    out = swarm.from_env("modelA=http://a:8080;modelB=", "http://base:9000")
    assert out == [
        {"url": "http://a:8080", "model": "modelA"},
        {"url": "http://base:9000", "model": "modelB"},
    ]

def test_from_env_empty():
    assert swarm.from_env("", "http://base") == []

def test_from_env_skips_blank_parts():
    out = swarm.from_env("m1=http://a;;m2=http://b", "http://base")
    assert len(out) == 2

def test_find_exact_match():
    swarm_list = [{"url": "http://a:8080", "model": "alpha"},
                  {"url": "http://b:9000", "model": "beta"}]
    agent, err = swarm.find("alpha", swarm_list, "http://main", "main")
    assert agent["model"] == "alpha"
    assert err is None

def test_find_ambiguous():
    swarm_list = [{"url": "http://a:8080", "model": "dup"},
                  {"url": "http://b:9000", "model": "dup"}]
    agent, err = swarm.find("dup", swarm_list, "http://main", "main")
    assert agent is None
    assert "ambiguous" in err

def test_find_ambiguous_with_host():
    swarm_list = [{"url": "http://a:8080", "model": "dup"},
                  {"url": "http://b:9000", "model": "dup"}]
    agent, err = swarm.find("dup@a", swarm_list, "http://main", "main")
    assert agent["url"] == "http://a:8080"
    assert err is None

def test_find_unknown_close_match():
    swarm_list = [{"url": "http://a:8080", "model": "alphax"}]
    agent, err = swarm.find("alpha", swarm_list, "http://main", "main")
    assert agent is None
    assert "did you mean" in err

def test_find_unknown_no_close():
    swarm_list = [{"url": "http://a:8080", "model": "zzz"}]
    agent, err = swarm.find("aaa", swarm_list, "http://main", "main")
    assert agent is None
    assert "unknown swarm model" in err
    assert "did you mean" not in err

def test_workers_base_only():
    """No agents online -> base workers."""
    up = {}
    swarm_list = [{"url": "http://a", "model": "x"}, {"url": "http://b", "model": "y"}]
    assert swarm.workers(up, swarm_list, base=4, cap=8) == 4

def test_workers_all_online():
    up = {("http://a", "x"): True, ("http://b", "y"): True}
    swarm_list = [{"url": "http://a", "model": "x"}, {"url": "http://b", "model": "y"}]
    assert swarm.workers(up, swarm_list, base=4, cap=8) == 6

def test_workers_capped():
    up = {("http://a", "x"): True, ("http://b", "y"): True,
          ("http://c", "z"): True, ("http://d", "w"): True}
    swarm_list = [{"url": u, "model": m} for u, m in up]
    assert swarm.workers(up, swarm_list, base=4, cap=8) == 8


# ---- render.py: fg, bg, chunks ----

def test_fg_returns_sgr():
    val = render.fg("user")
    assert val.startswith("38;5;")

def test_bg_returns_sgr():
    val = render.bg("panel_bg")
    assert val.startswith("48;5;")

def test_chunks_ascii():
    """Split a 10-char string at width 3 -> [3,3,3,1]."""
    out = render.chunks("abcdefghij", 3)
    assert len(out) == 4
    assert sum(len(c) for c in out) == 10

def test_chunks_exact_fit():
    out = render.chunks("abc", 3)
    assert out == ["abc"]

def test_chunks_wider_than_string():
    out = render.chunks("ab", 10)
    assert out == ["ab"]

def test_chunks_empty():
    out = render.chunks("", 5)
    assert out == [""]


# ---- subagent.py ----

def test_tool_names_basic():
    tools = [{"function": {"name": "bash"}}, {"function": {"name": "read_file"}}]
    assert subagent.tool_names(tools) == "bash, read_file"

def test_tool_names_empty():
    assert subagent.tool_names([]) == ""

def test_tool_names_none():
    assert subagent.tool_names(None) == ""

def test_progress_head_delegate():
    s = subagent.progress_head("agentA", 3, 10, 42.7)
    assert "agentA" in s
    assert "step 3/10" in s
    assert "42s" in s

def test_progress_head_consult():
    s = subagent.progress_head("agentB", 1, 3, 5.0, kind="consult")
    assert "agentB" in s
    assert "round 1/3" in s
    assert "2 follow-ups left" in s

def test_progress_head_consult_last_round():
    s = subagent.progress_head("agentC", 3, 3, 5.0, kind="consult")
    assert "0 follow-ups left" in s


# ---- view.py: git_branch (monkeypatch subprocess) ----

def test_git_branch_caches(monkeypatch):
    """git_branch calls subprocess once, then returns the cached value."""
    monkeypatch.setattr(view, "_GIT_BRANCH", None)  # reset cache
    calls = []
    class FakeResult:
        stdout = "main\n"
    def fake_run(*a, **kw):
        calls.append(1)
        return FakeResult()
    monkeypatch.setattr(view.subprocess, "run", fake_run)
    assert view.git_branch() == "main"
    assert view.git_branch() == "main"  # cached, no second call
    assert len(calls) == 1

def test_git_branch_error(monkeypatch):
    monkeypatch.setattr(view, "_GIT_BRANCH", None)
    def fake_run(*a, **kw):
        raise OSError("not a repo")
    monkeypatch.setattr(view.subprocess, "run", fake_run)
    assert view.git_branch() == ""
