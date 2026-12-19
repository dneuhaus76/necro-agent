"""Interim reports: info blocks added during a turn are mirrored to telegram.
The user asked for the full progress, not only the final answer: interim
reports arrive BETWEEN the busy notice and the final reply."""
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import necro
from modules.core.block import Block


class _Agent:
    """Scripted agent: inserts an info block mid-turn (simulating a tool
    step that reports progress), then returns the final text (no calls)."""

    def __init__(self, app, interim="interim: checking facts"):
        self.app, self.interim = app, interim
        self._done = False

    def reset_counters(self):
        pass

    def compact(self):
        pass

    def stream(self, tools=None):
        if self._done:
            return "final reply", []
        self._done = True
        self.app.add("info", self.interim)  # mid-turn: lands between busy and final
        return "final reply", []

    def run_calls(self, calls):
        return [(c, "ok", 1) for c in calls]


def _app(interim=None):
    app = necro.App.__new__(necro.App)
    sent = []
    app.tg = type("TG", (), {"send": staticmethod(lambda cid, t: sent.append((cid, t))),
                             "typing": staticmethod(lambda cid: None)})()
    app.sent = sent
    app.sessions = type("S", (), {"trace": staticmethod(lambda **k: None)})()
    app.stop, app.lock = threading.Event(), threading.RLock()
    app.blocks, app.scroll = [], 0
    app.step, app.dirty, app.turns = 0, False, 0
    app.messages, app.ctx_used, app.last_completion_tokens = [], 0, 0
    app.busy, app.tab_hint, app.menu, app._queued, app._tg_queued = False, "", None, False, None
    app.db_sync = lambda: None
    app.tg_chats = []
    app.agent = _Agent(app, interim) if interim is not None else None
    return app


def test_interim_info_block_reaches_telegram(monkeypatch):
    """An info block added while the turn runs must be sent to telegram
    between the busy notice and the final reply."""
    import necro
    monkeypatch.setattr(necro, "REMOTE", False)
    app = _app(interim="interim: checking facts")
    app._start_turn("d", "c", 7)  # real start: busy message + turn thread
    deadline = time.time() + 10
    while app.busy and time.time() < deadline:
        time.sleep(0.05)
    sent = [t for _, t in app.sent]
    assert sent[0] == "🕸 busy"  # first message of the turn
    assert "interim: checking facts" in sent
    assert sent.index("interim: checking facts") < sent.index("✅ done")
    assert sent[-1] == "final reply"


def test_blocks_before_the_turn_are_not_reported(monkeypatch):
    """Startup info blocks (added before the turn) are not re-sent."""
    import necro
    monkeypatch.setattr(necro, "REMOTE", False)
    app = _app(interim="interim")
    app.add("info", "old startup block")
    app._start_turn("d", "c", 7)
    deadline = time.time() + 10
    while app.busy and time.time() < deadline:
        time.sleep(0.05)
    assert "old startup block" not in [t for _, t in app.sent]
    assert "interim" in [t for _, t in app.sent]


def test_tg_off_no_reports(monkeypatch):
    """Without telegram (tg=None) the turn must not touch anything:
    _start_turn guards the busy notice, reports skip the send."""
    import necro
    monkeypatch.setattr(necro, "REMOTE", False)
    app = _app(interim="interim")  # agent still runs (turn needs it)
    app.tg = None  # no telegram: reports must be skipped
    app._start_turn("d", "c", 7)  # busy notice is guarded: no AttributeError
    deadline = time.time() + 10
    while app.busy and time.time() < deadline:
        time.sleep(0.05)
    # the interim block is created by the agent mid-turn: it must exist
    # in the TUI log even though nothing was sent to telegram
    kinds = [(b.kind, b.text) for b in app.blocks]
    assert ("info", "interim") in kinds


def test_dead_network_does_not_break_the_turn(monkeypatch):
    """A raising send() must not abort the turn - the final reply still goes."""
    import necro
    monkeypatch.setattr(necro, "REMOTE", False)
    app = _app(interim="interim: boom")

    def _send(cid, text):
        if text == "interim: boom":
            raise RuntimeError("network down")
        app.sent.append((cid, text))

    app.tg = type("TG", (), {"send": staticmethod(_send), "typing": staticmethod(lambda cid: None)})()
    app._start_turn("d", "c", 7)
    deadline = time.time() + 10
    while app.busy and time.time() < deadline:
        time.sleep(0.05)
    assert "final reply" in [t for _, t in app.sent]


def test_report_new_sends_only_info_blocks():
    """_tg_report_new filters by kind: tool/user blocks stay TUI-only."""
    app = _app()
    app.blocks.append(Block("tool", "tool noise"))
    app.blocks.append(Block("info", "real interim"))
    sent_before = list(app.sent)
    app._tg_report_new(7, 0)
    new = app.sent[len(sent_before):]
    assert [t for _, t in new] == ["real interim"]


def test_peer_turn_without_chat_is_not_mirrored():
    """A peer turn (chat_id=None) must not push its blocks into the
    whitelisted chats: the reply travels via the peer API."""
    app = _app(interim="peer interim")
    app.peer_tag = "💀"
    app.add("user", "💀 task from peer")
    app.add("info", "peer interim")
    app._tg_report_new(None, 0)
    assert app.sent == []  # no chat context -> nothing sent