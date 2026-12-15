"""Tier A gap tests: pure functions, no mocks (or trivial monkeypatch).
Covers: context.py, providers.py, render.py (fg/bg/chunks), view.py git_branch."""

from modules.core import context, providers
from modules.ui import render, view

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
