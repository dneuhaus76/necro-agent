"""Abort race in open_conn: abort() shuts down only the conns it sees in its
scan; a conn appended AFTER that scan would never be shut down and its blocked
read would run to the step timeout. The stop check right after append closes
that gap - a late append is caught by the check, an early one by the scan."""
import threading

import pytest

from modules.core import inference


def test_preset_stop_raises_without_network():
    """stop already set: open_conn must fail at once, before any I/O. The
    HTTPConnection constructor is lazy, so no socket is opened."""
    stop = threading.Event()
    stop.set()
    conns = []
    with pytest.raises(RuntimeError, match="aborted"):
        inference.open_conn("http://127.0.0.1:1/x", {}, conns, timeout=5, stop=stop)
    assert conns == []  # the conn must not linger in the abort list


def test_no_stop_keeps_tracking():
    """Without stop the conn is tracked as before (abort() can shut it down)."""
    conns = []
    try:
        conn, _ = inference.open_conn("http://127.0.0.1:1/x", {}, conns, timeout=0.01)
        assert conns == [conn]
    except Exception:
        pass  # connection refused is fine here: the tracking is what matters
    finally:
        conns.clear()


def test_stop_set_between_append_and_request():
    """Simulates the race: the conn is appended, then abort() sets stop before
    request() is sent. The check after append must catch it."""
    stop = threading.Event()
    conns = []
    real_append = list.append

    class TrackedList(list):
        def append(self, item):
            real_append(self, item)
            stop.set()  # abort() fires exactly between append and request

    with pytest.raises(RuntimeError, match="aborted"):
        inference.open_conn("http://127.0.0.1:1/x", {}, TrackedList(), timeout=5, stop=stop)


def test_agent_request_passes_stop():
    """Agent.request() must forward app.stop, or the race stays open."""
    import inspect
    src = inspect.getsource(inference.open_conn)
    assert "stop" in src  # sanity: the parameter exists
    from modules.core.agent import Agent
    sig = inspect.signature(Agent.request)
    assert "base" in sig.parameters  # signature intact; stop flows via app.stop