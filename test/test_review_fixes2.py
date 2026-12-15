"""Regression tests for the 2026-07 review fixes:
- dedup stale-result race (generation counter, Condition-based)
- HTTP 4xx non-retryable (inference.HTTPError re-raised by _retry)"""
import threading
import time

import pytest


def _mk_agent():
    """Minimal Agent for dedup tests (no real app needed)."""
    from modules.core import agent as agent_mod

    class FakeApp:
        stop = threading.Event()
        def add(self, kind, text="", color=None):
            pass

    return agent_mod.Agent(FakeApp(), "http://x/v1", 5, [])


def test_dedup_stale_result_race():
    """The reported race: A runs and finishes (slot holds a stale result A).
    B starts and is in flight. C arrives while B runs: with the old code C saw
    A's stale result and returned it. Now C must WAIT for B and get B's result.
    Deterministic: B is held in flight by gate_release; C parks the moment it
    sees running=True (a 0.1 s sleep guarantees C is parked before B is
    released - no reliance on timeout)."""
    from modules.core import agent as agent_mod

    ag = _mk_agent()
    inflight, guard = ag._peer_inflight, ag._peer_inflight_guard

    assert agent_mod._peer_call_dedup(inflight, guard, "k", lambda: "A") == ("A", True)  # stale result A in slot

    gate_b = threading.Event()      # B is in flight
    gate_release = threading.Event()  # release B to finish
    r_b, r_c = [None], [None]
    b_done, c_done = threading.Event(), threading.Event()

    def t_b():
        r_b[0] = agent_mod._peer_call_dedup(inflight, guard, "k",
                                            lambda: (gate_b.set(), gate_release.wait(5), "B")[2])
        b_done.set()

    def t_c():
        gate_b.wait(5)  # B is in flight - the race window
        r_c[0] = agent_mod._peer_call_dedup(inflight, guard, "k", lambda: "C-should-not-run")
        c_done.set()

    tb, tc = threading.Thread(target=t_b), threading.Thread(target=t_c)
    tb.start()
    tc.start()
    gate_b.wait(5)   # B is in flight
    time.sleep(0.1)  # C has parked inside dedup (it saw running=True)
    gate_release.set()  # let B finish with "B"
    b_done.wait(5)
    c_done.wait(5)
    assert r_b[0] == ("B", True)
    assert r_c[0] == ("B", False), f"C got {r_c[0]!r} - stale result race not fixed"


def test_dedup_waiter_gets_fresh_run_not_stale():
    """After a finished run, a NEW run with a different result: a concurrent
    waiter must get the NEW result, never the old one."""
    from modules.core import agent as agent_mod

    ag = _mk_agent()
    inflight, guard = ag._peer_inflight, ag._peer_inflight_guard

    assert agent_mod._peer_call_dedup(inflight, guard, "k", lambda: "old") == ("old", True)

    gate = threading.Event()
    res = [None]

    def t_waiter():
        gate.wait(5)  # arrive while the second run is in flight
        res[0] = agent_mod._peer_call_dedup(inflight, guard, "k", lambda: "never")

    tw = threading.Thread(target=t_waiter)
    tw.start()
    # the runner must be in flight when the gate opens: set the gate FIRST, then
    # keep running - the waiter proceeds while running=True and must get the
    # runner's result (not acquire the slot itself after the runner finished)
    r2 = agent_mod._peer_call_dedup(inflight, guard, "k", lambda: (gate.set(), time.sleep(0.2), "new")[2])
    tw.join(5)
    assert r2 == ("new", True)  # runner: its own result, fired
    assert res[0] == ("new", False)  # waiter: the runner's result, not its own


def test_retry_http_4xx_not_retried():
    """A non-200 (inference.HTTPError) must be re-raised immediately - no
    backoff attempts (a 400/401 is a definitive rejection)."""
    from modules.core import agent as agent_mod
    from modules.core import inference

    class FakeApp:
        stop = threading.Event()
        def add(self, kind, text="", color=None):
            pass

    ag = agent_mod.Agent(FakeApp(), "http://x/v1", 5, [])
    attempts = []

    def fn():
        attempts.append(1)
        raise inference.HTTPError("HTTP 400: bad request")

    t0 = time.monotonic()
    with pytest.raises(inference.HTTPError):
        ag._retry(fn, "test")
    assert len(attempts) == 1, f"HTTP 4xx retried {len(attempts)}x - must fail fast"
    assert time.monotonic() - t0 < 1.0  # no backoff sleep


def test_retry_connect_error_still_retries(monkeypatch):
    """Connection errors (server still loading) must still be retried."""
    from modules.core import agent as agent_mod

    # shrink the backoff: the test verifies the RETRY COUNT, not the wait curve
    monkeypatch.setattr(agent_mod, "RETRY_MAX_WAIT", 0.01)

    class FakeApp:
        stop = threading.Event()
        def add(self, kind, text="", color=None):
            pass

    ag = agent_mod.Agent(FakeApp(), "http://x/v1", 5, [])
    attempts = []

    def fn():
        attempts.append(1)
        if len(attempts) < 3:
            raise ConnectionRefusedError("conn refused")
        return "ok"

    assert ag._retry(fn, "test") == "ok"
    assert len(attempts) == 3

