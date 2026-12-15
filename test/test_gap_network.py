"""Tier C gap tests: network functions with stdlib boundaries mocked.
Covers: api.peer_health, api.peer_busy.
All external I/O is monkeypatched - no real network calls."""
import json

import pytest

from modules.io import api

# ---- peer_health ----

class FakeResponse:
    def __init__(self, payload):
        self._payload = json.dumps(payload).encode()
    def read(self):
        return self._payload
    def __enter__(self):
        return self
    def __exit__(self, *a):
        pass

def test_peer_health_ok_not_busy(monkeypatch):
    """peer_health returns (False, None) when the peer is idle."""
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=2: FakeResponse({"busy": False}))
    busy, err = api.peer_health({"ip": "10.0.0.1", "port": 8080, "token": "t"})
    assert busy is False
    assert err is None

def test_peer_health_ok_busy(monkeypatch):
    """peer_health returns (True, None) when the peer is busy."""
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=2: FakeResponse({"busy": True}))
    busy, err = api.peer_health({"ip": "10.0.0.1", "port": 8080})
    assert busy is True
    assert err is None

def test_peer_health_connection_error(monkeypatch):
    """peer_health returns (False, error_string) on connection failure."""
    def fake_urlopen(req, timeout=2):
        raise ConnectionRefusedError("Connection refused")
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    busy, err = api.peer_health({"ip": "10.0.0.1", "port": 9999})
    assert busy is False
    assert "ConnectionRefusedError" in err

def test_peer_health_default_host(monkeypatch):
    """When ip is None, defaults to 127.0.0.1."""
    captured = {}
    def fake_urlopen(req, timeout=2):
        captured["url"] = req.full_url
        return FakeResponse({"busy": False})
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    api.peer_health({"port": 8080})
    assert "127.0.0.1" in captured["url"]


# ---- peer_busy ----

@pytest.fixture(autouse=True)
def clear_peer_busy_cache():
    """Reset the _PEER_BUSY cache before each test."""
    api._PEER_BUSY.clear()
    yield
    api._PEER_BUSY.clear()

def test_peer_busy_fresh(monkeypatch):
    """First call hits peer_health, caches the result."""
    monkeypatch.setattr("urllib.request.urlopen", lambda req, timeout=1: FakeResponse({"busy": True}))
    busy = api.peer_busy({"id": "abc", "ip": "10.0.0.1", "port": 8080})
    assert busy is True
    assert "abc" in api._PEER_BUSY

def test_peer_busy_cached(monkeypatch):
    """Second call within TTL uses the cache (no urlopen)."""
    calls = []
    def fake_urlopen(req, timeout=1):
        calls.append(1)
        return FakeResponse({"busy": False})
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    inst = {"id": "xyz", "ip": "10.0.0.1", "port": 8080}
    api.peer_busy(inst)
    assert len(calls) == 1
    api.peer_busy(inst)  # cached
    assert len(calls) == 1

def test_peer_busy_stale_on_error(monkeypatch):
    """When peer_health fails, the stale cached value is returned (not None)."""
    import time
    # Seed the cache with a recent value
    api._PEER_BUSY["abc"] = (True, time.time())
    def fake_urlopen(req, timeout=1):
        raise OSError("down")
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    busy = api.peer_busy({"id": "abc", "ip": "10.0.0.1", "port": 8080})
    assert busy is True  # stale value, not None

def test_peer_busy_none_on_first_failure(monkeypatch):
    """No cache + peer_health fails -> None (unknown)."""
    def fake_urlopen(req, timeout=1):
        raise OSError("down")
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    busy = api.peer_busy({"id": "new", "ip": "10.0.0.1", "port": 8080})
    assert busy is None
