"""Tier D gap tests: stateful loop helpers with mocked time/events.
Covers: tools.stop_hit, tools.wait_slices.
Note: turn.ticker and tools.pump (x2) are nested closures - not top-level functions.
They are exercised indirectly via run_bash/run_grep/turn() and cannot be imported directly."""
import threading
import pytest

from modules.io import tools


# ---- stop_hit ----

def test_stop_hit_none():
    """stop=None -> False (no abort channel)."""
    assert tools.stop_hit(None) is False

def test_stop_hit_not_set():
    """stop event not set -> False."""
    ev = threading.Event()
    assert tools.stop_hit(ev) is False

def test_stop_hit_set():
    """stop event set -> True."""
    ev = threading.Event()
    ev.set()
    assert tools.stop_hit(ev) is True


# ---- wait_slices ----

class FakeProc:
    """Minimal Popen stub: poll() returns a configurable value."""
    def __init__(self, exit_code=None):
        self._exit_code = exit_code
    def poll(self):
        return self._exit_code

def test_wait_slices_done_immediately():
    """Process already exited -> 'done' without sleeping."""
    p = FakeProc(exit_code=0)
    stop = threading.Event()
    result = tools.wait_slices(p, stop, timeout=5)
    assert result == "done"

def test_wait_slices_aborted():
    """stop is set -> 'aborted'."""
    p = FakeProc(exit_code=None)  # still running
    stop = threading.Event()
    stop.set()
    result = tools.wait_slices(p, stop, timeout=5)
    assert result == "aborted"

def test_wait_slices_timeout(monkeypatch):
    """Process never exits and stop never set -> 'timeout' after wall time."""
    p = FakeProc(exit_code=None)
    stop = threading.Event()
    # Mock time.monotonic to simulate elapsed time
    t = [0.0]
    def fake_monotonic():
        t[0] += 1.0  # each call advances 1s
        return t[0]
    monkeypatch.setattr("time.monotonic", fake_monotonic)
    monkeypatch.setattr("time.sleep", lambda s: None)
    result = tools.wait_slices(p, stop, timeout=2)
    assert result == "timeout"

def test_wait_slices_none_stop_done(monkeypatch):
    """stop=None, process exits -> 'done'."""
    p = FakeProc(exit_code=0)
    result = tools.wait_slices(p, None, timeout=5)
    assert result == "done"
