"""peer_instances() caches its discovery scan for LIST_TTL s while the file
set is unchanged (audit finding 1: it ran 2-3x per step, ~29 ms each). A new
or removed discovery file must be seen immediately."""
import json
import time

import pytest


@pytest.fixture
def api(tmp_path, monkeypatch):
    d = tmp_path / "peers"
    d.mkdir()
    import modules.io.api as api_mod
    monkeypatch.setattr(api_mod, "PEER_DIR", d)  # direct: the env var alone would not move the imported module
    monkeypatch.setattr(api_mod, "_LOCAL_IP", "127.0.0.1")  # deterministic: no live-IP probe
    monkeypatch.setattr(api_mod, "_LIST_CACHE", {"sig": None, "ts": 0.0, "out": []})  # fresh: no cached list from another test
    return api_mod, d


def _write_peer(d, peer_id="abc123", pid=None):
    f = d / f"necro-{peer_id}.json"
    f.write_text(json.dumps({"id": peer_id, "host": "0.0.0.0", "ip": "127.0.0.1",
                             "port": 9999, "token": "tok",
                             "pid": pid if pid is not None else __import__("os").getpid(),
                             "cwd": "/tmp"}))
    return f


def test_second_call_served_from_cache(api, monkeypatch):
    api_mod, d = api
    _write_peer(d)
    assert [p["id"] for p in api_mod.peer_instances()] == ["abc123"]

    def boom():
        raise AssertionError("scan must not run again while the cache is fresh")
    monkeypatch.setattr(api_mod, "_peer_instances_scan", boom)
    assert [p["id"] for p in api_mod.peer_instances()] == ["abc123"]


def test_ttl_expiry_forces_rescan(api):
    api_mod, d = api
    _write_peer(d)
    api_mod.peer_instances()
    api_mod._LIST_CACHE["ts"] = time.time() - api_mod.LIST_TTL - 0.1
    calls = []
    real = api_mod._peer_instances_scan
    def counted():
        calls.append(1)
        return real()
    api_mod._peer_instances_scan = counted
    assert [p["id"] for p in api_mod.peer_instances()] == ["abc123"]
    assert len(calls) == 1  # cache expired -> scan ran


def test_new_file_invalidates_cache(api):
    api_mod, d = api
    _write_peer(d)
    assert [p["id"] for p in api_mod.peer_instances()] == ["abc123"]
    _write_peer(d, peer_id="def456")  # write changes the dir signature
    ids = sorted(p["id"] for p in api_mod.peer_instances())
    assert ids == ["abc123", "def456"]


def test_removed_file_invalidates_cache(api):
    api_mod, d = api
    f1 = _write_peer(d)
    _write_peer(d, peer_id="def456")
    assert len(api_mod.peer_instances()) == 2
    f1.unlink()  # unlink changes the dir signature
    ids = [p["id"] for p in api_mod.peer_instances()]
    assert ids == ["def456"]


def test_cache_returns_copy(api):
    """Callers must not be able to mutate the cached list."""
    api_mod, d = api
    _write_peer(d)
    first = api_mod.peer_instances()
    first.append({"id": "injected"})
    assert len(api_mod.peer_instances()) == 1
