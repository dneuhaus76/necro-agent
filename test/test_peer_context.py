"""a peer turn carries the sibling context in the task string itself (the sender
prepends 'You are sibling of [OWN_ID] – don't peer back.'). The receiver builds
the user message as:

    {peer_tag} {task}

peer_tag is the first token on line 1 for UI detection. The task text must stay
intact (payload)."""
import json
import threading
import time
import urllib.request


class FakeApp:
    def __init__(self):
        self.lock = threading.RLock()
        self.busy = False
        self.messages = []
        self.scroll = 0
        self.dirty = True
        self.peer_tag = "📓"
        self.stop = threading.Event()
        self._peer_turn = False
        self._last_reply = None
        self._last_turn_error = None
        self.reply = None

    def add(self, kind, text="", color=None):
        self.messages.append({"role": kind, "content": text})

    def db_sync(self):
        pass

    def turn(self, chat_id=None, done=None):
        self.busy = True
        time.sleep(0.02)
        self._last_turn_error = None
        if self.reply is not None:
            m = {"role": "assistant", "content": self.reply}
            self.messages.append(m)
            self._last_reply = m
        self.busy = False
        if done is not None:
            done.set()


def _fixture(tmp_path, monkeypatch):
    monkeypatch.setenv("NECRO_PEER_DIR", str(tmp_path / "peers"))
    from modules.io import api as api_mod
    app = FakeApp()
    p = api_mod.PeerAPI(app, host="127.0.0.1", port=0)
    return api_mod, p, app


def _post(p, task, frm="other", timeout=10):
    req = urllib.request.Request(
        f"http://127.0.0.1:{p.port}/api/prompt",
        json.dumps({"task": task, "from": frm, "budget_left": 600}).encode(),
        {"Content-Type": "application/json", "X-Necro-Token": p.token})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, json.loads(r.read())


def _last_user(app):
    return [m for m in app.messages if m["role"] == "user"][-1]["content"]


def test_peer_turn_carries_sibling_context(tmp_path, monkeypatch):
    """the user message must start with the peer tag for UI detection."""
    api_mod, p, app = _fixture(tmp_path, monkeypatch)
    app.reply = "ok"
    status, body = _post(p, "review the peer code", frm="abcd1234")
    assert status == 200
    assert body["result"] == "ok"
    user = _last_user(app)
    assert user.startswith(app.peer_tag)  # peer tag is first token


def test_peer_turn_task_text_intact(tmp_path, monkeypatch):
    """the task payload must survive the peer-tag prefix unchanged."""
    api_mod, p, app = _fixture(tmp_path, monkeypatch)
    app.reply = "ok"
    task = "review the peer code"
    _post(p, task, frm="abcd1234")
    user = _last_user(app)
    # the task follows the peer tag on the same line
    assert user == f"{app.peer_tag} {task}"


def test_peer_turn_unknown_sender(tmp_path, monkeypatch):
    """a POST without 'from' still works - the peer tag prefix is present."""
    api_mod, p, app = _fixture(tmp_path, monkeypatch)
    app.reply = "ok"
    req = urllib.request.Request(
        f"http://127.0.0.1:{p.port}/api/prompt",
        json.dumps({"task": "task", "budget_left": 600}).encode(),
        {"Content-Type": "application/json", "X-Necro-Token": p.token})
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.status == 200
    user = _last_user(app)
    assert user.startswith(app.peer_tag)
