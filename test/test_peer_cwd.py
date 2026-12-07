"""peer task carries the caller's cwd, and the discovery file carries capabilities.
Both fix a silent failure: the peer working on a different directory, and the
caller guessing what the peer can run."""
import json
import os
import threading

from modules.io import api as api_mod
from modules.core import agent as agent_mod


class FakeApp:
    def __init__(self):
        self.lock = threading.RLock()
        self.busy = False
        self.messages = []
        self.scroll = 0
        self._peer_from = None
        self._peer_hops = 0
        self.peer_tag = "P"
        self.notes = []
        self.turn_cwd = None
        self.stop = threading.Event()

    def add(self, kind, text):
        self.notes.append((kind, text))

    def db_sync(self):
        pass

    def _note_cwd(self):
        pass

    def turn(self, done=None):
        self.turn_cwd = os.getcwd()


def test_peer_prompt_sends_cwd(monkeypatch):
    """The body must carry the caller dir, else relative paths mean another tree."""
    sent = {}

    class FakeResp:
        def read(self):
            return json.dumps({"result": "ok"}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout=None):
        sent["body"] = json.loads(req.data)
        return FakeResp()

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    api_mod.peer_prompt({"id": "B", "port": 1, "token": "t"}, "task")
    assert sent["body"]["cwd"] == os.getcwd()
    assert sent["body"]["task"] == "task"


def test_enter_cwd_guards_missing_dir():
    """A vanished mount must not raise and must not change the dir."""
    before = os.getcwd()
    assert api_mod._enter_cwd("/nonexistent/necro-test") is None
    assert api_mod._enter_cwd("") is None
    assert api_mod._enter_cwd(before) is None  # already current, nothing to restore
    assert os.getcwd() == before


def test_worker_chdirs_and_restores(tmp_path, monkeypatch):
    """The peer turn runs in the caller dir and the process dir is restored after."""
    monkeypatch.setenv("NECRO_PEER_DIR", str(tmp_path / "peers"))
    start = os.getcwd()
    target = tmp_path / "work"
    target.mkdir()
    app = FakeApp()
    p = api_mod.PeerAPI(app, host="127.0.0.1", port=0)
    try:
        app._peer_queue.put(({"role": "user", "content": "t"}, "A", threading.Event(),
                             1, None, str(target)))
        for _ in range(100):
            if app.turn_cwd is not None:
                break
            threading.Event().wait(0.02)
        assert app.turn_cwd == str(target)
        assert os.getcwd() == start
    finally:
        p.close()


def test_announce_publishes_tools(tmp_path, monkeypatch):
    """A caller routes by capability - the tool names must be in the file."""
    monkeypatch.setenv("NECRO_PEER_DIR", str(tmp_path / "peers"))
    p = api_mod.PeerAPI(FakeApp(), host="127.0.0.1", port=0, tools_list=["bash", "grep"])
    try:
        d = json.loads(p.path.read_text())
        assert d["tools"] == ["bash", "grep"]
        assert d["cwd"] == os.getcwd()
    finally:
        p.close()


def test_peer_refresh_shows_tools(monkeypatch):
    """The tool description names the peer capabilities."""
    import necro
    inst = [{"id": "a1", "pid": 1, "cwd": "/x", "port": 1, "token": "t", "tools": ["bash", "look"]}]
    monkeypatch.setattr(api_mod, "peer_instances", lambda: inst)
    monkeypatch.setattr(api_mod, "OWN_ID", "self")
    monkeypatch.setattr(api_mod, "peer_busy", lambda p: False)
    from modules.io import api as _api; _api._peer_refresh_at = 0.0; _api._peer_refresh_sig = None  # bypass both guards: this test needs a fresh scan and rebuild
    necro.peer_refresh()
    desc = necro.PEER_TOOL["function"]["description"]
    assert "tools: bash,look" in desc
