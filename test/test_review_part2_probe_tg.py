"""Tests for probe error handling, detect_thinking timeout, and TelegramBot backoff.

Read: test/test_probe_google.py, test/test_tg_busy.py, test/conftest.py
      modules/core/probe.py, modules/io/tg.py
"""
import json
import http.client
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.core import probe  # noqa: E402
from modules.io import tg  # noqa: E402
import pytest  # noqa: E402


# ---------------------------------------------------------------------------
# 1. probe._google_get: narrow except → KeyError propagates
# _google_get(path, token, timeout=5) - 2-3 positional args
# ---------------------------------------------------------------------------


def test__google_get_narrow_except_keyerror_propagates(monkeypatch):
    """_google_get catches only (OSError, http.client.HTTPException, ValueError).
    If _conn returns a conn whose getresponse() raises KeyError, it propagates."""
    keyerror_raised = False

    class FakeConn:
        def request(self, method, path, body=None, headers=None):
            pass
        def getresponse(self):
            # This will raise KeyError, and the narrow except in _google_get
            # should NOT catch it (only OSError, HTTPException, ValueError)
            raise KeyError("test key error from getresponse")
        def close(self):
            pass

    def fake_conn(base, timeout, token=None):
        conn = FakeConn()
        # Return a urlparse result as the second element
        return conn, None, token

    monkeypatch.setattr(probe, "_conn", fake_conn)

    # _google_get(path, token, timeout=5) - call with path+token, use default timeout
    try:
        probe._google_get("/v1beta/models/test", "token123")
        # If we get here, KeyError was swallowed - FAIL
        assert False, "KeyError was swallowed!"
    except KeyError:
        keyerror_raised = True
    assert keyerror_raised, "KeyError was not raised"


# ---------------------------------------------------------------------------
# 2. probe._bigmoe_model_info: narrow except → KeyError propagates
# _bigmoe_model_info(base, model, ctx_fallback, token) - 4 positional args
# ---------------------------------------------------------------------------


def test__bigmoe_model_info_narrow_except_keyerror_propagates(monkeypatch):
    """_bigmoe_model_info catches only (OSError, http.client.HTTPException, ValueError).
    If _conn returns a conn whose getresponse() raises KeyError, it propagates."""
    keyerror_raised = False

    class FakeConn:
        def request(self, method, path, body=None, headers=None):
            pass
        def getresponse(self):
            raise KeyError("test key error from bigmoe getresponse")
        def close(self):
            pass

    # _conn returns (conn, urlparse_result, token) - need urlparse result with .path
    class FakeUrl:
        path = "/api/info"

    def fake_conn(base, timeout, token=None):
        conn = FakeConn()
        return conn, FakeUrl(), token

    monkeypatch.setattr(probe, "_conn", fake_conn)

    try:
        probe._bigmoe_model_info("http://example.com", "model", 8192, "token")
        assert False, "KeyError was swallowed!"
    except KeyError:
        keyerror_raised = True
    assert keyerror_raised, "KeyError was not raised"


# ---------------------------------------------------------------------------
# 3. probe.detect_thinking total timeout
# ---------------------------------------------------------------------------


def test_detect_thinking_respects_total_timeout(monkeypatch):
    """detect_thinking carries a total wall-clock budget: a hung or failing endpoint
    must not block startup. The retry sleep is clipped to the remaining budget and
    the loop returns False once the budget is gone."""
    sleeps, clock, attempts = [], [0.0], []

    def fake_monotonic():
        return clock[0]

    def failing_conn(base, timeout, token=None):
        attempts.append(base)
        raise OSError("endpoint not ready")

    def fake_sleep(s):
        sleeps.append(s)
        clock[0] += s  # a real sleep advances the clock

    monkeypatch.setattr(probe, "_conn", failing_conn)
    monkeypatch.setattr(time, "monotonic", fake_monotonic)
    monkeypatch.setattr(time, "sleep", fake_sleep)

    # no budget at all: return before the first request, never sleep
    assert probe.detect_thinking("http://x/v1", "m", token=None, timeout=0) is False
    assert attempts == [] and sleeps == []

    # short budget: the retry sleep is clipped to the remaining budget, then the
    # loop gives up instead of sleeping a full second
    monkeypatch.setattr(time, "monotonic", fake_monotonic)
    assert probe.detect_thinking("http://x/v1", "m", token=None, timeout=0.4) is False
    assert attempts == ["http://x/v1"]
    assert sleeps == [0.4], f"sleep not clipped to the budget: {sleeps}"


# ---------------------------------------------------------------------------
# 4+5. tg.TelegramBot._loop: real loop backoff + stderr message
# ---------------------------------------------------------------------------


def test_loop_backoff_and_stderr_on_error(monkeypatch, capsys):
    """Drive the REAL _loop with a failing _api: the backoff must grow
    (6, 12, 24, 48 s) and every retry must log the exception type to stderr.
    A silent poller would hide a dead token or a network outage forever."""
    import conftest
    from modules.io import tg

    sleeps = []

    def fake_sleep(s):
        sleeps.append(s)
        if len(sleeps) >= 4:  # stop the infinite loop after 4 retries
            raise SystemExit

    def failing_api(self, method, **kw):
        raise RuntimeError("simulated api error")

    bot = object.__new__(tg.TelegramBot)  # no __init__: no background poller
    bot._api = failing_api.__get__(bot)
    monkeypatch.setattr(tg.time, "sleep", fake_sleep)

    with pytest.raises(SystemExit):
        conftest.ORIG_TG_LOOP(bot)

    assert sleeps == [6, 12, 24, 48], f"backoff sequence wrong: {sleeps}"
    err = capsys.readouterr().err
    assert "tg: RuntimeError: simulated api error (retry in 6s)" in err


# ---------------------------------------------------------------------------
# 6. probe._google_get returns None on OSError (narrow except catches it)
# ---------------------------------------------------------------------------


def test__google_get_returns_none_on_oserror(monkeypatch):
    """When _conn returns a conn that raises OSError, _google_get should return None
    (the narrow except catches it)."""

    class FakeConn:
        def request(self, method, path, body=None, headers=None):
            pass
        def getresponse(self):
            raise OSError("connection broken")
        def close(self):
            pass

    def fake_conn(base, timeout, token=None):
        conn = FakeConn()
        return conn, None, token

    monkeypatch.setattr(probe, "_conn", fake_conn)

    result = probe._google_get("/v1beta/models/test", "token123")
    assert result is None, f"Expected None, got {result}"


# ---------------------------------------------------------------------------
# 7. probe._google_get returns None on ValueError (narrow except catches it)
# ---------------------------------------------------------------------------


def test__google_get_returns_none_on_valueerror(monkeypatch):
    """When _conn returns a conn that raises ValueError (bad JSON), 
    _google_get should return None (the narrow except catches it)."""

    class FakeConn2:
        def request(self, method, path, body=None, headers=None):
            pass
        def getresponse(self):
            raise ValueError("bad JSON")
        def close(self):
            pass

    def fake_conn2(base, timeout, token=None):
        conn = FakeConn2()
        return conn, None, token

    monkeypatch.setattr(probe, "_conn", fake_conn2)

    result = probe._google_get("/v1beta/models/test", "token123")
    assert result is None, f"Expected None, got {result}"