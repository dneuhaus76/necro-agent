"""Status line shows sibling instances as [id]: alive peers in necro green (ACCENT),
the own instance never appears. peer_ids() caches ~5 s, so every test starts with a
reset cache. The scan drops unreachable peers entirely; the muted rendering of dead
peers is covered by test_peer_status.py."""
import json

import pytest


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolated DB + import necro; fresh view module state (no 5 s cache)."""
    monkeypatch.setenv("NECRO_DB", str(tmp_path / "necro.db"))
    from modules.ui import view as vm
    vm._PEERS_CACHE = None
    yield vm
    vm._PEERS_CACHE = None


def _peer_files(d, pid):
    """Two sibling discovery files: a local peer (pid liveness) and an unreachable
    cross-container peer. The scan drops the dead one - keep only the local file."""
    from modules.io import api as peer_api
    (d / "necro-aaaa1111.json").write_text(json.dumps(
        {"id": "aaaa1111", "ip": "127.0.0.1", "port": 65001, "token": "", "pid": pid}))


def test_alive_listed_own_hidden(env):
    import os as _os
    from modules.io import api as peer_api
    _peer_files(peer_api.PEER_DIR, _os.getpid())
    ids = dict(env.peer_ids())  # [(short_id, alive)] - no draw needed for the logic
    assert set(ids) == {"aaaa1111"}   # local peer with a live pid -> listed (green segment)


def test_own_id_excluded(env, monkeypatch):
    import os as _os
    from modules.io import api as peer_api
    _peer_files(peer_api.PEER_DIR, _os.getpid())
    (peer_api.PEER_DIR / "necro-selfself.json").write_text(json.dumps(
        {"id": "selfself", "ip": "127.0.0.1", "port": 65001, "token": "", "pid": _os.getpid()}))
    monkeypatch.setattr(peer_api, "_own_id", lambda: "selfself")
    ids = [p for p, _ in env.peer_ids()]
    assert "selfself" not in ids and "aaaa1111" in ids


def test_status_line_contains_peer_tag(env, monkeypatch):
    """Full draw: the status line carries the live peer tag."""
    import os as _os
    from modules.io import api as peer_api

    def _draw():
        monkeypatch.setattr(env.shutil, "get_terminal_size", lambda *a: _os.terminal_size((100, 24)))
        out = []
        monkeypatch.setattr(env.os, "write", lambda fd, data: out.append(data))
        import necro
        app = necro.App()
        app.dirty = True
        app.draw()
        return b"".join(out).decode(errors="replace")

    def _status_row(txt):  # the status line is the footer row with "(auto)"
        plain = txt.replace("\x1b[0m", "")
        rows = [ln for ln in plain.splitlines() if "(auto)" in ln]
        assert len(rows) == 1, "expected exactly one status line"
        return rows[0]

    monkeypatch.setattr(peer_api, "_own_id", lambda: "self")  # a real own id stays out of the list
    _peer_files(peer_api.PEER_DIR, __import__("os").getpid())
    env._PEERS_CACHE = None  # expire any cached empty result (first draw runs in <5 s)
    status = _status_row(_draw())
    assert "[aaaa1111]" in status


def test_cache_expires(env):
    import time as t
    from modules.io import api as peer_api
    _peer_files(peer_api.PEER_DIR, __import__("os").getpid())
    env._PEERS_CACHE = (t.monotonic(), [])  # a fresh cache with an empty result
    assert env.peer_ids() == []              # served from the cache: no rescan yet
    env._PEERS_CACHE = (t.monotonic() - 6, [])  # pretend ~5 s passed -> rescan
    ids = {p for p, _ in env.peer_ids()}
    assert ids == {"aaaa1111"}