"""Soft warnings render in orange, not red.

A turn aborted by the watchdog (or a user abort) and the "max steps reached"
notice are expected limits, not failures - they get the palette role "warn"
(orange). Real exceptions stay red ("error"). The color is cfg-configurable:
necro.cfg key "colors": {"warn": <index>} overrides it (SSOT = core.palette).
"""
import threading

import pytest


def _plain(lines):
    import re
    return [re.sub(r"\x1b\[[0-9;]*m", "", l) for l in lines]


def test_warn_role_exists_and_is_documented():
    from modules.core import palette as p
    assert "warn" in p.PALETTE and 0 <= p.PALETTE["warn"] <= 255
    assert p.ROLE_DOC.get("warn", "").strip()  # every role needs one help line


def test_warn_sgr_follows_the_palette():
    from modules.core import palette as p
    from modules.ui.render import WARN, set_palette

    expect = "38;5;%d" % p.PALETTE["warn"]  # fg() returns the bare SGR body
    saved = dict(p.PALETTE)
    try:
        assert WARN == expect  # default orange (214)
        overridden = dict(saved, warn=9)
        set_palette(overridden)  # cfg 'colors' override path (necro.py startup)
        from modules.ui import render as r
        assert r.WARN == "38;5;9" and WARN == expect  # turn.py keeps its own binding
    finally:
        set_palette(saved)


def test_watchdog_abort_renders_orange(tmp_path, monkeypatch):
    """turn timeout (watchdog, N s) -> orange block, not the red error color."""
    import necro
    from modules.ui.render import WARN

    app = necro.App.__new__(necro.App)
    app.tg = type("TG", (), {"send": staticmethod(lambda cid, t: None),
                             "typing": staticmethod(lambda cid: None)})()

    class _HangAgent:  # stream() waits for stop -> RuntimeError('aborted')
        def __init__(self):
            self._deleg_fallbacks, self._deleg_steps = 0, 0
        def reset_counters(self): pass
        def compact(self): pass
        def stream(self, tools=None):
            app.stop.wait(5)
            raise RuntimeError("aborted")

    app.agent = _HangAgent()
    app.sessions = type("S", (), {"trace": staticmethod(lambda **k: None)})()
    app.stop, app.lock = threading.Event(), threading.RLock()
    app.blocks, app.scroll = [], 0
    app.step, app.dirty, app.turns = 0, False, 0
    app.messages, app.ctx_used, app.last_completion_tokens = [], 0, 0
    app.busy, app.tab_hint, app.menu, app._queued, app._tg_queued = False, "", None, False, None
    app.db_sync = lambda: None
    app.render = necro.ViewMixin.render.__get__(app) if hasattr(necro, "ViewMixin") else app.render

    def _wd_fire():
        app._watchdog_fired = 3600
        app.stop.set()
    threading.Timer(0.15, _wd_fire).start()
    necro.App.turn(app)
    assert app._last_turn_error == "turn timeout (watchdog, 3600 s)"
    kinds = [(b.kind, b.text, getattr(b, "color", None)) for b in app.blocks]
    err_blocks = [k for k in kinds if k[1].startswith("turn timeout")]
    assert err_blocks and err_blocks[0][2] == WARN  # explicit orange override


def test_max_steps_notice_renders_orange(tmp_path, monkeypatch):
    """the loop ends because the step limit was hit -> info block with warn color."""
    import necro

    app = necro.App.__new__(necro.App)
    app.tg = None
    from modules.core import palette as p
    from modules.ui.render import WARN

    class _CallAgent:  # every step returns a tool call -> loop hits the cap
        def __init__(self):
            self._deleg_fallbacks, self._deleg_steps = 0, 0
        def reset_counters(self): pass
        def compact(self): pass
        def stream(self, tools=None):
            return "", [{"id": "c1", "name": "grep", "args": {"pattern": "x"}}]

    n = [0]
    def run_calls(calls):  # same result every time would trip dedup - alternate via counter
        n[0] += 1
        return [(c, f"result {n[0]}", 1) for c in calls]

    app.agent = _CallAgent()
    app.agent.run_calls = run_calls
    app.sessions = type("S", (), {"trace": staticmethod(lambda **k: None)})()
    app.stop, app.lock = threading.Event(), threading.RLock()
    app.blocks, app.scroll = [], 0
    app.step, app.dirty, app.turns = 0, False, 0
    app.messages, app.ctx_used, app.last_completion_tokens = [], 0, 0
    app.busy, app.tab_hint, app.menu, app._queued, app._tg_queued = False, "", None, False, None
    app.db_sync = lambda: None

    class _Cfg:  # minimal cfg namespace turn() reads
        TURN_MAX_STEPS = 3
        SESSION_MAX_TURNS = 0
        TURN_TIMEOUT_S = 0
        REMOTE = False
        TG_MILESTONE_EVERY = 10**9
        peer_refresh = staticmethod(lambda: None)
        swarm_tool_refresh = staticmethod(lambda: None)

    app.cfg = _Cfg()
    necro.App.turn(app, chat_id=None)
    assert any("max steps" in b.text and getattr(b, "color", None) == WARN for b in app.blocks), \
        [(b.kind, b.text, getattr(b, "color", None)) for b in app.blocks]


def test_real_exception_stays_red(tmp_path, monkeypatch):
    """a plain exception (no stop set) keeps the default error color - no warn."""
    import necro

    app = necro.App.__new__(necro.App)
    app.tg = None

    class _Boom:
        def __init__(self):
            self._deleg_fallbacks, self._deleg_steps = 0, 0
        def reset_counters(self): pass
        def compact(self): pass
        def stream(self, tools=None): raise RuntimeError("boom")

    app.agent = _Boom()
    app.sessions = type("S", (), {"trace": staticmethod(lambda **k: None)})()
    app.stop, app.lock = threading.Event(), threading.RLock()
    app.blocks, app.scroll = [], 0
    app.step, app.dirty, app.turns = 0, False, 0
    app.messages, app.ctx_used, app.last_completion_tokens = [], 0, 0
    app.busy, app.tab_hint, app.menu, app._queued, app._tg_queued = False, "", None, False, None
    app.db_sync = lambda: None

    class _Cfg:
        TURN_MAX_STEPS = 3
        SESSION_MAX_TURNS = 0
        TURN_TIMEOUT_S = 0
        REMOTE = False
        TG_MILESTONE_EVERY = 10**9
        peer_refresh = staticmethod(lambda: None)
        swarm_tool_refresh = staticmethod(lambda: None)

    app.cfg = _Cfg()
    necro.App.turn(app, chat_id=None)
    assert app._last_turn_error == "RuntimeError: boom"
    err = [b for b in app.blocks if b.text.startswith("RuntimeError")]
    assert err and getattr(err[0], "color", None) is None  # no override -> red (error kind)