"""Tier E gap tests: heavy fixtures (tg methods, sessiondb.trace, view/keys methods).
Note: tg.field and tools.pump (x2) are nested closures - not importable directly.
They are exercised indirectly via send_file / run_bash / run_grep."""
import json
import os
import tempfile
import threading

from modules.core import sessiondb
from modules.io import tg as tg_mod
from modules.ui import keys, view

# ---- TelegramBot: send_pre, typing, send_md, download ----

class FakeThread:
    """Thread stub that does nothing on start()."""
    def __init__(self, *a, **kw):
        pass
    def start(self):
        pass

def make_bot(monkeypatch):
    """Create a TelegramBot with the polling thread disabled and _api captured."""
    calls = []
    def fake_api(method, **params):
        calls.append((method, params))
        return {"ok": True, "result": True}
    monkeypatch.setattr(tg_mod.threading, "Thread", FakeThread)
    bot = tg_mod.TelegramBot("testtoken", fmt="text")
    bot._api = fake_api
    return bot, calls

def test_send_pre_basic(monkeypatch):
    """send_pre wraps text in <pre> tags with HTML escaping."""
    bot, calls = make_bot(monkeypatch)
    bot.send_pre(123, "a < b & c > d")
    assert len(calls) == 1
    method, params = calls[0]
    assert method == "sendMessage"
    assert "<pre>" in params["text"]
    assert "&lt;" in params["text"]
    assert "&amp;" in params["text"]
    assert "&gt;" in params["text"]
    assert "</pre>" in params["text"]
    assert params["parse_mode"] == "HTML"

def test_send_pre_long_text_chunks(monkeypatch):
    """Text > 3980 chars is split into multiple <pre> messages."""
    bot, calls = make_bot(monkeypatch)
    long_text = "x" * 5000
    bot.send_pre(123, long_text)
    assert len(calls) == 2

def test_send_pre_fallback_on_reject(monkeypatch):
    """When the parser rejects (result=None), falls back to plain text."""
    monkeypatch.setattr(tg_mod.threading, "Thread", FakeThread)
    bot = tg_mod.TelegramBot("testtoken", fmt="text")
    call_count = []
    def fake_api(method, **params):
        call_count.append((method, params))
        if params.get("parse_mode") == "HTML":
            return {"ok": True, "result": None}  # reject
        return {"ok": True, "result": True}
    bot._api = fake_api
    bot.send_pre(123, "hello")
    assert len(call_count) == 2
    assert call_count[1][1].get("parse_mode") is None

def test_typing(monkeypatch):
    """typing calls sendChatAction with action='typing'."""
    bot, calls = make_bot(monkeypatch)
    bot.typing(456)
    assert len(calls) == 1
    assert calls[0][0] == "sendChatAction"
    assert calls[0][1]["action"] == "typing"
    assert calls[0][1]["chat_id"] == 456

def test_send_md(monkeypatch):
    """send_md writes a temp .md file and calls send_file."""
    bot, calls = make_bot(monkeypatch)
    sent = []
    def fake_send_file(chat_id, path, caption=""):
        sent.append((chat_id, path, caption))
        return {"ok": True}
    bot.send_file = fake_send_file
    bot.send_md(789, "# Hello\nWorld")
    assert len(sent) == 1
    assert sent[0][0] == 789
    assert not os.path.exists(sent[0][1])

def test_download_success(monkeypatch):
    """download fetches a file and returns the local path."""
    monkeypatch.setattr(tg_mod.threading, "Thread", FakeThread)
    bot = tg_mod.TelegramBot("testtoken")
    bot._api = lambda method, **p: {"ok": True, "result": {"file_path": "docs/test.txt"}}
    class FakeResp:
        """Minimal urlopen stand-in. read() must honour a size argument because
        download() streams in chunks; calling it without arguments returns the rest."""
        def __init__(self):
            self._buf = b"file content"

        def read(self, n=-1):
            if n is None or n < 0:
                data, self._buf = self._buf, b""
                return data
            chunk, self._buf = self._buf[:n], self._buf[n:]
            return chunk
        def __enter__(self): return self
        def __exit__(self, *a): pass
    monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout=60: FakeResp())
    tmpdir = tempfile.mkdtemp()
    bot._inbox_dir = lambda: tmpdir
    path = bot.download("fileid123", "test.txt")
    assert path is not None
    assert os.path.exists(path)
    with open(path, "rb") as f:
        assert f.read() == b"file content"

def test_download_no_file_path(monkeypatch):
    """download returns None when the API gives no file_path."""
    monkeypatch.setattr(tg_mod.threading, "Thread", FakeThread)
    bot = tg_mod.TelegramBot("testtoken")
    bot._api = lambda method, **p: {"ok": True, "result": {}}
    assert bot.download("fileid123") is None

def test_download_error(monkeypatch):
    """download returns None on network error."""
    monkeypatch.setattr(tg_mod.threading, "Thread", FakeThread)
    bot = tg_mod.TelegramBot("testtoken")
    bot._api = lambda method, **p: {"ok": True, "result": {"file_path": "x"}}
    def fake_urlopen(url, timeout=60):
        raise OSError("network down")
    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    tmpdir = tempfile.mkdtemp()
    bot._inbox_dir = lambda: tmpdir
    assert bot.download("fileid123") is None


# ---- sessiondb.trace ----

def test_trace_inserts_row():
    """trace() writes one row to the traces table."""
    with tempfile.TemporaryDirectory() as d:
        db_path = os.path.join(d, "test.db")
        db = sessiondb.SessionDB(db_path)
        db.trace(ts="2026-11-26T12:00:00", model="test-model", session="s1",
                 steps=3, tools=["bash"], error=None,
                 tool_fails=0, tool_chars=100, tools_ms=50,
                 tool_detail={}, delegates={"calls": 0}, parallel={},
                 prompt_tokens=100, completion_tokens=50, latency_ms=1000)
        rows = db.db.execute("SELECT ts, data FROM traces").fetchall()
        assert len(rows) == 1
        assert rows[0][0] == "2026-11-26T12:00:00"
        data = json.loads(rows[0][1])
        assert data["model"] == "test-model"
        assert data["steps"] == 3
        db.close()

def test_trace_multiple_rows():
    """Multiple trace calls produce multiple rows."""
    with tempfile.TemporaryDirectory() as d:
        db_path = os.path.join(d, "test.db")
        db = sessiondb.SessionDB(db_path)
        for i in range(3):
            db.trace(ts=f"2026-11-26T12:0{i}:00", model="m", session="s",
                     steps=i, tools=[], error=None, tool_fails=0,
                     tool_chars=0, tools_ms=0, tool_detail={},
                     delegates={}, parallel={}, prompt_tokens=0,
                     completion_tokens=0, latency_ms=0)
        rows = db.db.execute("SELECT COUNT(*) FROM traces").fetchone()
        assert rows[0] == 3
        db.close()


# ---- view.build / view.input_lines (minimal stub) ----

class StubView:
    """Minimal ViewMixin stub with the attributes build/input_lines need."""
    def __init__(self):
        self.blocks = []
        self.lock = threading.Lock()
        self.think = False
        self.show_tools = True
        self.show_edits = True
        self.busy = False
        self.buf = "hello"
        self.cur = 5
        self.menu = None
        self.cfg = type("Cfg", (), {"MARK_USER": "›", "SPINNER": "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"})()

def test_build_empty():
    """build with no blocks returns an empty list."""
    v = StubView()
    v.render = lambda b, w: [b.text]
    out = view.ViewMixin.build(v, 80)
    assert out == []

def test_build_with_blocks():
    """build renders each block and inserts blank lines between content blocks."""
    v = StubView()
    class Block:
        def __init__(self, text, kind):
            self.text, self.kind, self.color, self.key, self.lines = text, kind, "", None, []
    v.blocks = [Block("user msg", "user"), Block("agent reply", "agent")]
    v.render = lambda b, w: [b.text]
    out = view.ViewMixin.build(v, 80)
    assert "user msg" in out
    assert "agent reply" in out
    assert "" in out

def test_input_lines_short():
    """input_lines returns wrapped lines + cursor position for short text."""
    v = StubView()
    v.buf = "hi"
    v.cur = 2
    v.busy = False
    lines, row, col = view.ViewMixin.input_lines(v, " ", 80)
    assert len(lines) == 1
    assert row == 0
    # text = "› hi", cursor at buf pos 2 -> ci=4, col = 1 + sw("› hi") = 5
    assert col == 5

def test_input_lines_wrapped():
    """Long text wraps to multiple lines."""
    v = StubView()
    v.buf = "x" * 50
    v.cur = 50
    v.busy = False
    lines, row, col = view.ViewMixin.input_lines(v, " ", 20)
    assert len(lines) > 1
    assert row > 0

def test_input_lines_echo_follows_selection_without_render():
    """The prompt mirror tracks menu_sel directly - no render side effect.
    Regression: the echo came from app.menu_echo, set by menu_block AFTER draw()
    built the input line, so ↑/↓ left the previous entry on screen (▸ /clear,
    prompt stuck at /cd) until some unrelated event forced a redraw."""
    v = StubView()
    v.buf, v.cur = "/c", 2
    v.menu, v.menu_sel = ["/tree", "/cd", "/clear", "/compact"], 3
    lines, _, _ = view.ViewMixin.input_lines(v, " ", 80)
    assert lines[0].endswith("/compact")  # echo = selected entry's first word
    v.menu_sel = 2  # ↑ moves the selection; same call must show /clear now
    lines, _, _ = view.ViewMixin.input_lines(v, " ", 80)
    assert lines[0].endswith("/clear")

def test_input_lines_no_menu_shows_buf():
    """Menu closed: the typed text shows as-is with the '›' marker."""
    v = StubView()
    v.buf, v.cur, v.menu = "/cd", 3, None
    lines, _, _ = view.ViewMixin.input_lines(v, " ", 80)
    assert lines[0].startswith("›") and lines[0].endswith("/cd")


# ---- keys.tab_complete / keys.mouse (KeyHandler class) ----

class StubKeys:
    """Minimal KeyHandler stub."""
    WHEEL_LINES = 3
    def __init__(self):
        self.buf = ""
        self.cur = 0
        self.history = []
        self._hist_i = len(self.history)
        self.scroll = 0
        self.menu = None
        self.menu_sel = 0

def test_mouse_wheel_down():
    """Wheel down (b=65: bit6=wheel, bit0=down) decreases scroll."""
    k = StubKeys()
    k.scroll = 9
    keys.KeyHandler.mouse(k, 65, True)
    assert k.scroll == 6

def test_mouse_wheel_up():
    """Wheel up (b=64: bit6=wheel, bit0=clear) increases scroll."""
    k = StubKeys()
    k.scroll = 0
    keys.KeyHandler.mouse(k, 64, True)
    assert k.scroll == 3

def test_mouse_ignores_release():
    """press=False is ignored (no scroll change)."""
    k = StubKeys()
    k.scroll = 5
    keys.KeyHandler.mouse(k, 64, False)
    assert k.scroll == 5

def test_mouse_ignores_click():
    """Non-wheel buttons (bit 6 not set) are ignored."""
    k = StubKeys()
    k.scroll = 5
    keys.KeyHandler.mouse(k, 1, True)
    assert k.scroll == 5

def test_tab_complete_command(monkeypatch):
    """TAB on '/he' offers /help among candidates."""
    k = StubKeys()
    k.buf = "/he"
    k.cur = 3
    applied = []
    def fake_apply(cands, typed_dir, name, start, cur, b, single_extra=""):
        applied.append((cands, typed_dir, name, start, cur, b, single_extra))
    k._tab_apply = fake_apply
    keys.KeyHandler.tab_complete(k)
    assert len(applied) == 1
    cands = applied[0][0]
    assert "/help" in cands

def test_tab_root_path_fallback(monkeypatch, tmp_path):
    """'/x' with no matching command completes against the filesystem root."""
    k = StubKeys()
    # os.path.split('/sh') already gives ('/', 'sh'); only listdir needs faking
    monkeypatch.setattr(keys.os, "listdir", lambda d: ["etc", "shared"])
    k.buf = "/sh"
    k.cur = 3
    applied = []
    def fake_apply(cands, typed_dir, name, start, cur, b, single_extra=""):
        applied.append((cands, typed_dir))
    k._tab_apply = fake_apply
    keys.KeyHandler.tab_complete(k)
    assert len(applied) == 1 and applied[0] == (["shared"], "/")  # command miss -> path at '/'

def test_tab_command_hit_does_not_fall_through():
    """'/he' still completes the command '/help', never filesystem paths."""
    k = StubKeys()
    k.buf, k.cur = "/he", 3
    applied = []
    k._tab_apply = lambda cands, typed_dir, *a, **kw: applied.append((cands, typed_dir))
    keys.KeyHandler.tab_complete(k)
    assert len(applied) == 1 and "shared" not in applied[0][0] and "/help" in applied[0][0]

def test_tab_complete_empty_word():
    """TAB with no word before cursor does nothing."""
    k = StubKeys()
    k.buf = ""
    k.cur = 0
    called = []
    k._tab_apply = lambda *a, **kw: called.append(1)
    keys.KeyHandler.tab_complete(k)
    assert len(called) == 0
