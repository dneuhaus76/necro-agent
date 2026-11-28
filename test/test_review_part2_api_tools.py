"""Review part 2: API hardening and tool guard clauses.

Six fixes verified here:
1-2. Content-Length cap in /api/claim and /api/prompt (no 10 GB read).
3.  BrokenPipeError in _ok must not kill the handler thread.
4.  _peer_worker sets the done-event even when app.turn() raises.
5.  read_file guard clauses: invalid offset/limit and unreadable path.
6.  run_bash killpg fallback: OSError from killpg falls back to p.kill().
"""
import json
import os
import queue
import signal
import threading
import time

import pytest

from modules.io import api as api_mod
from modules.io import tools


# ---------------------------------------------------------------------------
# Helpers for handler-level tests (no real socket)
# ---------------------------------------------------------------------------

class _FakeRFile:
    """Records the size argument of read() calls."""

    def __init__(self, data=b""):
        self.data = data
        self.read_sizes = []

    def read(self, n=-1):
        self.read_sizes.append(n)
        return self.data[:n] if n != -1 else self.data


class _FakeWFile:
    """Collects written bytes; can be configured to raise on write."""

    def __init__(self, raise_on_write=None):
        self.chunks = []
        self._raise = raise_on_write

    def write(self, b):
        if self._raise:
            raise self._raise
        self.chunks.append(b)

    def flush(self):
        pass


def _make_handler_instance(api, path="/api/claim", content_length="100", token=None):
    """Build a handler instance WITHOUT a real socket (bypass __init__)."""
    H = api_mod._make_handler(api)
    h = object.__new__(H)
    h.path = path
    h.headers = {
        "Content-Length": content_length,
        "X-Necro-Token": token or api.token,
    }
    h.rfile = _FakeRFile(json.dumps({"child": "C", "op": "claim"}).encode())
    h.wfile = _FakeWFile()
    # stub the BaseHTTPRequestHandler methods that _ok uses
    h.send_response = lambda code: None
    h.send_header = lambda k, v: None
    h.end_headers = lambda: None
    return h


def _make_api(tmp_path, monkeypatch, peer_turn_timeout=1):
    """Minimal PeerAPI on an ephemeral port (discovery file in tmp)."""
    monkeypatch.setenv("NECRO_PEER_DIR", str(tmp_path / "peers"))

    class _App:
        def __init__(self):
            self.lock = threading.RLock()
            self.busy = False
            self.messages = []
            self.scroll = 0
            self.dirty = True
            self.peer_tag = "T"
            self.stop = threading.Event()

        def add(self, kind, text="", color=None):
            pass

        def db_sync(self):
            pass

        def turn(self, chat_id=None, done=None):
            if done is not None:
                done.set()

    app = _App()
    p = api_mod.PeerAPI(app, host="127.0.0.1", port=0, peer_turn_timeout=peer_turn_timeout)
    return p, app


# ---------------------------------------------------------------------------
# 1 & 2: Content-Length cap in /api/claim and /api/prompt
# ---------------------------------------------------------------------------

def test_claim_content_length_capped(tmp_path, monkeypatch):
    """A huge Content-Length header must not make the server read 10 GB.
    The handler clamps n to 1_000_000 before calling rfile.read(n)."""
    p, _ = _make_api(tmp_path, monkeypatch)
    try:
        h = _make_handler_instance(p, path="/api/claim", content_length="10_000_000_000")
        h.do_POST()
        assert h.rfile.read_sizes, "rfile.read was never called"
        assert h.rfile.read_sizes[0] <= 1_000_000, (
            f"read size {h.rfile.read_sizes[0]} exceeds the 1 MB cap"
        )
    finally:
        p.close()


def test_prompt_content_length_capped(tmp_path, monkeypatch):
    """Same cap applies to /api/prompt: a malicious Content-Length must not
    cause an unbounded read. The handler clamps before rfile.read(n)."""
    p, _ = _make_api(tmp_path, monkeypatch)
    try:
        body = json.dumps({"task": "t", "from": "x", "hops": 1}).encode()
        h = _make_handler_instance(p, path="/api/prompt", content_length="10_000_000_000")
        h.rfile = _FakeRFile(body)
        # do_POST for /api/prompt enqueues and waits on ev (peer_turn_timeout=1 s)
        h.do_POST()
        assert h.rfile.read_sizes, "rfile.read was never called"
        assert h.rfile.read_sizes[0] <= 1_000_000, (
            f"read size {h.rfile.read_sizes[0]} exceeds the 1 MB cap"
        )
    finally:
        p.close()


# ---------------------------------------------------------------------------
# 3: BrokenPipeError in _ok must not kill the handler thread
# ---------------------------------------------------------------------------

def test_ok_broken_pipe_does_not_raise(tmp_path, monkeypatch):
    """A client that disconnects mid-response raises BrokenPipeError in wfile.write().
    The handler must swallow it so the thread does not die with a traceback."""
    p, _ = _make_api(tmp_path, monkeypatch)
    try:
        h = _make_handler_instance(p, path="/api/claim")
        h.wfile = _FakeWFile(raise_on_write=BrokenPipeError("client gone"))
        # must not raise
        h._ok(200, {"ok": True})
    finally:
        p.close()


def test_ok_connection_reset_does_not_raise(tmp_path, monkeypatch):
    """ConnectionResetError is the other common client-disconnect signal;
    _ok must swallow it too."""
    p, _ = _make_api(tmp_path, monkeypatch)
    try:
        h = _make_handler_instance(p, path="/api/claim")
        h.wfile = _FakeWFile(raise_on_write=ConnectionResetError("reset"))
        h._ok(200, {"ok": True})
    finally:
        p.close()


# ---------------------------------------------------------------------------
# 4: _peer_worker sets the event when app.turn raises
# ---------------------------------------------------------------------------

@pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
def test_peer_worker_sets_event_when_turn_raises(tmp_path, monkeypatch):
    """If app.turn() raises (model crash, OOM, bug), the worker's finally block
    must still set the done-event. Without it the HTTP handler in do_POST would
    block on ev.wait() for the full peer_turn_timeout - a hung POST."""
    monkeypatch.setenv("NECRO_PEER_DIR", str(tmp_path / "peers"))

    class _CrashApp:
        def __init__(self):
            self.lock = threading.RLock()
            self.busy = False
            self.messages = []
            self.scroll = 0
            self.dirty = True
            self.peer_tag = "T"
            self.stop = threading.Event()
            self._peer_turn = False
            self._peer_hops = 0
            self._peer_from = None

        def add(self, kind, text="", color=None):
            pass

        def db_sync(self):
            pass

        def turn(self, chat_id=None, done=None):
            raise RuntimeError("simulated model crash")

    app = _CrashApp()
    p = api_mod.PeerAPI(app, host="127.0.0.1", port=0, peer_turn_timeout=5)
    try:
        ev = threading.Event()
        # enqueue a peer turn the worker will pick up
        app._peer_queue.put(({"content": "task"}, "frm", ev, 1, None, ""))
        # the worker's finally block must set ev even though turn() raised
        assert ev.wait(timeout=3), "event was not set after turn() raised"
    finally:
        p.close()


# ---------------------------------------------------------------------------
# 5: read_file guard clauses
# ---------------------------------------------------------------------------

def test_read_file_invalid_offset_returns_error_string(tmp_path):
    """offset/limit come from the model (untrusted). A non-numeric value must
    become an error string, not a ValueError that aborts the turn."""
    f = tmp_path / "ok.txt"
    f.write_text("hello\n")
    out = tools.read_file(str(f), offset="abc")
    assert isinstance(out, str)
    assert out.startswith("error: invalid offset/limit")


def test_read_file_unreadable_path_returns_error_string(tmp_path):
    """A directory (or chmod-000 file) must yield an error string, not an
    unhandled OSError. The model gets a clear message it can act on."""
    d = tmp_path / "somedir"
    d.mkdir()
    out = tools.read_file(str(d))
    assert isinstance(out, str)
    assert out.startswith("error: cannot read")


# ---------------------------------------------------------------------------
# 6: run_bash killpg fallback
# ---------------------------------------------------------------------------

def test_run_bash_killpg_fallback_on_eperm(tmp_path, monkeypatch):
    """When os.killpg raises OSError (e.g. EPERM on some containers), the code
    must fall back to p.kill() and return normally. Without the fallback the
    exception would propagate out of run_bash and abort the turn."""
    killpg_calls = []

    def fake_killpg(pid, sig):
        killpg_calls.append((pid, sig))
        raise PermissionError("EPERM: not permitted")

    monkeypatch.setattr(tools.os, "killpg", fake_killpg)

    stop = threading.Event()
    # sleep 5 with a 0.3 s timeout: the pump is still alive when we hit the
    # timeout, so the post-loop killpg path is exercised.
    out, rc, timed_out, aborted = tools.run_bash("sleep 5", stop, timeout=0.3)
    assert isinstance(out, str)
    assert timed_out is True
    assert aborted is False
    assert killpg_calls, "killpg was never called"
    # the function returned a 4-tuple without raising: the fallback worked
