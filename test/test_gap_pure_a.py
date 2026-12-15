"""Tier A gap coverage: pure functions with no external dependencies.

Every public top-level function in the listed modules that is a pure function of
its inputs (no network, no subprocess, no module-global mutation) gets at least
one test here. No mocking needed.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "modules"))

from modules.core import context as ctx
from modules.core import providers
from modules.ui import render as r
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


# ---------------- view.py ----------------

def test_git_branch_returns_string():
    # git_branch() may hit a subprocess; just assert the contract shape.
    assert isinstance(viewmod.git_branch(), str)
