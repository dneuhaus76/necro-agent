"""Tier A gap coverage: pure functions with no external dependencies.

Every public top-level function in the listed modules that is a pure function of
its inputs (no network, no subprocess, no module-global mutation) gets at least
one test here. No mocking needed.
"""
import os
import sys
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "modules"))

from modules.core import context as ctx
from modules.core import providers
from modules.io import swarm
from modules.ui import render as r
from modules.ui import subagent
from modules.ui import view as viewmod


# ---------------- context.py ----------------

def test_under_after_trim_no_real_usage():
    # no real usage -> plain estimate comparison at the 80 % threshold
    assert ctx.under_after_trim(None, est_before=100, est_after=100, ctx=100) is False
    assert ctx.under_after_trim(None, est_before=100, est_after=70, ctx=100) is True


def test_under_after_trim_with_real_usage():
    # real usage scales the freed chars: 95 - (100-70)*(95/100) = 66.5 < 80 -> under
    assert ctx.under_after_trim(used=95, est_before=100, est_after=70, ctx=100) is True
    # a large real usage that barely shrank the context stays over threshold
    assert ctx.under_after_trim(used=95, est_before=100, est_after=99, ctx=100) is False
    # est_before == 0 -> cannot scale, treat as under
    assert ctx.under_after_trim(used=95, est_before=0, est_after=0, ctx=100) is True


def test_tool_stats_counts_fails_and_chars():
    # _is_error matches the 'error:' prefix only (not a substring)
    fails, chars = ctx.tool_stats(["ok", "error:boom", "also error:x"])
    assert fails == 1
    assert chars == len("ok") + len("error:boom") + len("also error:x")


def test_tool_detail_breakdown():
    # 'error:' must be a prefix; 'also error:' is not a fail
    items = [("bash", "ok", 10), ("bash", "error:no", 20), ("grep", "also error:x", 5)]
    d = ctx.tool_detail(items)
    assert set(d) == {"bash", "grep"}
    assert d["bash"]["calls"] == 2
    assert d["bash"]["fails"] == 1
    assert d["bash"]["chars"] == len("ok") + len("error:no")
    assert d["bash"]["ms"] == 30
    assert d["grep"]["calls"] == 1
    assert d["grep"]["fails"] == 0


# ---------------- providers.py ----------------

def test_host_of_lowercases_and_strips_scheme():
    assert providers.host_of("http://GoogleAPIs.com/x") == "googleapis.com"
    assert providers.host_of("no-scheme") == ""
    assert providers.host_of("https://DeepSeek.com:8080/p").endswith("deepseek.com")


def test_thinking_field_for_profiles_and_bases():
    # OPENAI -> bool(on)
    assert providers.thinking_field(providers.OPENAI, True) is True
    assert providers.thinking_field(providers.OPENAI, False) is False
    # GOOGLE -> omit -> None regardless of on
    assert providers.thinking_field(providers.GOOGLE, True) is None
    # DEEPSEEK -> struct dict
    assert providers.thinking_field(providers.DEEPSEEK, True) == {"type": "enabled"}
    assert providers.thinking_field(providers.DEEPSEEK, False) == {"type": "disabled"}
    # base-url form resolves through resolve()
    assert providers.thinking_field("https://api.deepseek.com", True) == {"type": "enabled"}
    assert providers.thinking_field("https://googleapis.com/foo", True) is None


# ---------------- swarm.py ----------------

def test_from_env_parses_model_url_pairs():
    # a token with no '=' is a model with empty url -> falls back to base
    out = swarm.from_env("gpt=http://a:1;claude=;badline", base="http://base:9")
    assert out == [
        {"url": "http://a:1", "model": "gpt"},
        {"url": "http://base:9", "model": "claude"},
        {"url": "http://base:9", "model": "badline"},
    ]


def test_from_env_empty_and_whitespace():
    assert swarm.from_env("  ;  ;", base="http://b:1") == []


def test_find_exact_and_qualified_and_closest():
    swarm_list = [
        {"url": "http://a:1", "model": "m1"},
        {"url": "http://a:2", "model": "m1"},  # duplicate model name
        {"url": "http://b:3", "model": "m2"},
    ]
    # exact match
    agent, err = swarm.find("m2", swarm_list, base="http://base:9", model="main")
    assert err is None and agent["url"] == "http://b:3"
    # qualified 'model@hostname' disambiguates duplicates (first match wins)
    agent, err = swarm.find("m1@a", swarm_list, base="http://base:9", model="main")
    assert err is None and agent["url"] == "http://a:1"
    # closest by ratio when no exact hit -> returned as a 'did you mean' error
    _, err = swarm.find("mm2", swarm_list, base="http://base:9", model="main")
    assert err is not None and "did you mean 'm2'" in err
    # no hit at all -> error
    _, err = swarm.find("zzz", swarm_list, base="http://base:9", model="main")
    assert err is not None


def test_workers_scales_with_online_and_caps():
    swarm_list = [
        {"url": "http://a:1", "model": "m1"},
        {"url": "http://b:2", "model": "m2"},
        {"url": "http://c:3", "model": "m3"},
    ]
    up = {("http://a:1", "m1"): True, ("http://b:2", "m2"): True, ("http://c:3", "m3"): False}
    assert swarm.workers(up, swarm_list, base=4, cap=8) == 6  # 4 + 2 online
    # capped at cap
    up_all = {k: True for k in up}
    assert swarm.workers(up_all, swarm_list, base=6, cap=7) == 7  # 6 + 3 = 9 -> cap 7


# ---------------- render.py ----------------

def test_chunks_wraps_by_display_width():
    # "aa" width 2 fits one line; a 3rd char wraps
    assert r.chunks("aa", 2) == ["aa"]
    assert r.chunks("aaa", 2) == ["aa", "a"]


def test_chunks_handles_wide_chars():
    # "a中b" = 1 + 2 + 1 columns; width 2 -> each char lands where it fits:
    # 'a' (1 col) alone, '中' (2 cols) alone, 'b' (1 col) alone
    assert r.chunks("a\u4e2db", 2) == ["a", "\u4e2d", "b"]


def test_chunks_min_width_one():
    # width is clamped to >= 1, so every char gets its own line
    assert r.chunks("abc", 0) == ["a", "b", "c"]


def test_fg_bg_return_sgr_color_codes():
    # fg/bg return a 256-color SGR code string
    assert r.fg("user").startswith("38;5;")
    assert r.bg("user").startswith("48;5;")


def test_fg_bg_role_keys_present():
    for role in ("user", "text", "accent", "muted", "error"):
        assert r.fg(role)
        assert r.bg(role)


# ---------------- subagent.py ----------------

def test_tool_names_joins_names():
    tools = [
        {"function": {"name": "read_file"}},
        {"function": {"name": "write_file"}},
        {"function": {"name": "grep"}},
    ]
    assert subagent.tool_names(tools) == "read_file, write_file, grep"


def test_tool_names_empty_and_none():
    assert subagent.tool_names([]) == ""
    assert subagent.tool_names(None) == ""


def test_progress_head_delegate_and_consult():
    h = subagent.progress_head("worker", step=3, max_steps=10, elapsed=42, kind="delegate")
    assert "delegate (worker)" in h and "3/10" in h and "42s" in h
    h2 = subagent.progress_head("q", step=1, max_steps=1, elapsed=0, kind="consult")
    assert "consult (q)" in h2 and "1/1" in h2 and "0 follow-ups left" in h2


# ---------------- view.py ----------------

def test_git_branch_returns_string():
    # git_branch() may hit a subprocess; just assert the contract shape.
    assert isinstance(viewmod.git_branch(), str)
