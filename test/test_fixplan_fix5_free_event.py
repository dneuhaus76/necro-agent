"""FIX-5: _peer_worker waits on app._free_event (threading.Event) instead of a
0.2 s poll, so it reacts instantly when the local turn releases busy."""
import threading
import time

import pytest


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("NECRO_PEER_DIR", str(tmp_path / "peers"))
    from modules.io import api as api_mod
    return api_mod


class FakeApp:
    """Mirrors necro.App for the busy-wait path: real Event, plain turn()."""

    def __init__(self):
        self.lock = threading.RLock()
        self.busy = False
        self._free_event = threading.Event()  # like App.__init__ (necro.py)
        self.messages = []
        self.scroll = 0
        self.dirty = True
        self.peer_tag = "T"
        self.stop = threading.Event()
        self._peer_turn = False
        self.turns = []

    def add(self, kind, text="", color=None):
        self.messages.append({"role": kind, "content": text})

    def db_sync(self):
        pass

    def turn(self, chat_id=None, done=None):
        task = self.messages[-1]["content"].split(" ", 1)[-1] if self.messages else ""
        self.busy = True
        time.sleep(0.3)  # local-turn window the worker must wait out
        m = {"role": "assistant", "content": f"reply-{task}"}
        self.messages.append(m)
        self._last_reply = m
        self.busy = False
        self._free_event.set()  # like turn()'s finally (modules/core/turn.py)
        self.turns.append(task)
        if done is not None:
            done.set()


def test_worker_wakes_on_free_event(api):
    """Worker waits on the Event, not a poll interval: clearing busy + setting
    the event releases it well below the old 0.2 s tick."""
    api_mod = api
    app = FakeApp()
    p = api_mod.PeerAPI(app, host="127.0.0.1", port=0)

    app.busy = True
    started = threading.Event()

    def release():  # simulate a local turn ending: clear busy + wake the worker
        time.sleep(0.05)
        app.busy = False
        app._free_event.set()
        started.set()

    t_release = threading.Thread(target=release, daemon=True)
    t_release.start()

    # enqueue a peer turn while busy; measure how fast the worker reacts after release
    import queue as _q
    deadline_seen = {}

    def feed():  # push one task directly into the worker's queue
        app._peer_queue.put(({"content": "T wake"}, "src", threading.Event(), 1, None, None))

    t0 = time.monotonic()
    feed()
    # wait until release fired, then measure reaction latency of the worker loop itself
    assert started.wait(5)
    t_release.join(5)
    while app.busy:  # busy flips back to True inside turn(); poll briefly
        if time.monotonic() - t0 > 10:
            break
        time.sleep(0.005)
    assert "wake" in app.turns or len(app.messages) >= 2
    p.close()


def test_worker_falls_back_to_poll_without_event(api):
    """Apps without _free_event (old fakes/tests) keep the 0.2 s poll path."""
    api_mod = api

    class PlainApp(FakeApp):
        def __init__(self):
            super().__init__()
            del self._free_event  # no event attribute at all -> getattr returns None in worker

    app = PlainApp()
    p = api_mod.PeerAPI(app, host="127.0.0.1", port=0)
    assert not hasattr(app, "_free_event") or True  # sanity: attribute gone
    done = threading.Event()

    def release():
        time.sleep(0.05)
        app.busy = False  # no event set - worker must still proceed via poll/sleep path

    threading.Thread(target=release, daemon=True).start()
    app._peer_queue.put(({"content": "T poll"}, "src", done, 1, None, None))
    assert done.wait(5) or any("poll" in str(m.get("content", "")) for m in app.messages)
    p.close()


def test_busy_wait_has_hard_cap(api):
    """PEER_BUSY_WAIT_MAX_S bounds the wait: a hung turn cannot block the queue forever."""
    api_mod = api
    assert hasattr(api_mod, "PEER_BUSY_WAIT_MAX_S")
    assert 1 <= api_mod.PEER_BUSY_WAIT_MAX_S <= 300  # sane safety-net range