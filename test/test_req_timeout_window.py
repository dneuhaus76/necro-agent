"""Model-request socket timeout clamps to the running turn's wall-clock deadline.

A long tool call (peer/delegate) inside a turn must not let the next model request
hang past TURN_TIMEOUT_S: agent._req_timeout() reads app._turn_t0 (set by
TurnMixin.turn at entry) and caps step_timeout_s with the remaining window."""


def _agent(app, step_timeout=60):
    from modules.core.agent import Agent

    a = Agent.__new__(Agent)
    a.app, a.step_timeout = app, step_timeout
    return a


class _App:  # minimal App surface the timeout math reads
    def __init__(self, turn_t0=None, limit=3600):
        self._turn_t0 = turn_t0
        class Cfg: TURN_TIMEOUT_S = limit
        self.cfg = Cfg()


def test_no_turn_deadline_uses_step_timeout():
    import time

    a = _agent(_App(turn_t0=None))
    assert a._req_timeout() == 60  # direct call outside a turn: unchanged behaviour


def test_remaining_window_wins_when_shorter(monkeypatch):
    import time

    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    app = _App(turn_t0=970.0, limit=45)  # deadline at 1015 -> only 15 s left
    a = _agent(app)
    assert a._req_timeout() == 15  # clamped to the remaining window


def test_floor_one_second_when_deadline_passed(monkeypatch):
    import time

    now = [2000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    app = _App(turn_t0=1970.0, limit=5)  # deadline long past (tool overran it)
    a = _agent(app)
    assert a._req_timeout() == 1.0  # open_conn rejects <= 0 - keep the floor


def test_window_longer_than_step_timeout_keeps_step(monkeypatch):
    import time

    now = [500.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    app = _App(turn_t0=480.0, limit=3600)  # plenty of turn wall-clock left
    a = _agent(app)
    assert a._req_timeout() == 60


def test_turn_sets_and_refreshes_turn_t0():
    """TurnMixin.turn stores the entry time on app._turn_t0 - the clamp source."""
    import inspect

    from modules.core.turn import TurnMixin

    src = inspect.getsource(TurnMixin.turn)
    assert "_turn_t0" in src  # set at turn entry (next to t0)


def test_request_uses_req_timeout():
    """request() passes _req_timeout() into open_conn - not the raw step timeout."""
    import inspect

    from modules.core.agent import Agent

    src = inspect.getsource(Agent.request)
    assert "self._req_timeout()" in src and "timeout=self.step_timeout," not in src