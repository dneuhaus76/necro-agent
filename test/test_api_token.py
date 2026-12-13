"""Tests for modules/io/api.py – token_ok (security) and local_ip (cache/fallback)."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "modules"))

from modules.io import api

# --- token_ok: constant-time token check ---

def test_token_ok_match():
    h = {"X-Necro-Token": "secret123"}
    assert api.token_ok(h, "secret123") is True


def test_token_ok_mismatch():
    h = {"X-Necro-Token": "wrong"}
    assert api.token_ok(h, "secret123") is False


def test_token_ok_missing_header():
    """No header at all -> empty string, must not match a real token."""
    assert api.token_ok({}, "secret123") is False


def test_token_ok_empty_token_both_sides():
    """Empty expected token matches only an empty/missing header (not any value)."""
    assert api.token_ok({}, "") is True
    assert api.token_ok({"X-Necro-Token": "x"}, "") is False


def test_token_ok_none_expected_treated_as_empty():
    """token=None must not raise; behaves like an empty expected token."""
    assert api.token_ok({}, None) is True
    assert api.token_ok({"X-Necro-Token": "x"}, None) is False


def test_token_ok_non_ascii_header_no_crash():
    """A non-ASCII header value must not raise TypeError (bytes compare)."""
    h = {"X-Necro-Token": "\u00e9\u00e9"}  # éé
    assert api.token_ok(h, "secret") is False


# --- local_ip: cache + fallback ---

def test_local_ip_fallback_on_oserror(monkeypatch):
    """A transient socket failure returns the loopback and does NOT cache it."""
    monkeypatch.setattr(api, "_LOCAL_IP", None)

    def boom(*a, **k):
        raise OSError("no network")
    monkeypatch.setattr(api.socket, "socket", boom)
    assert api.local_ip() == "127.0.0.1"
    # not cached: a second call retries (raises again -> same fallback)
    assert api.local_ip() == "127.0.0.1"


def test_local_ip_caches_success(monkeypatch):
    """A successful probe is cached; the socket is opened only once."""
    monkeypatch.setattr(api, "_LOCAL_IP", None)
    opens = []

    class FakeSock:
        def connect(self, addr):
            pass
        def getsockname(self):
            return ("10.0.0.5", 0)
        def close(self):
            pass
    def fake_socket(fam, typ):
        opens.append(1)
        return FakeSock()
    monkeypatch.setattr(api.socket, "socket", fake_socket)
    assert api.local_ip() == "10.0.0.5"
    assert api.local_ip() == "10.0.0.5"  # cached, no second socket
    assert len(opens) == 1
