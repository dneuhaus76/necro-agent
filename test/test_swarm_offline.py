"""N218: delegate/consult fail fast when the background check marks the swarm
agent offline (swarm_up entry is False) - no request is burned on a dead host.
Unknown status (None, check not run yet) still passes through."""
import threading

from modules.core.agent import Agent


class FakeApp:
    def __init__(self):
        self.messages = [{"role": "system", "content": "sys"},
                         {"role": "user", "content": "hi"}]
        self.stop = threading.Event()
        self.model = "local-model"


SWARM = [{"url": "http://r", "model": "m"}]


def make_agent(up):
    app = FakeApp()
    ag = Agent(app, base="http://local", step_timeout=10, tools_list=[], sub_tools=[],
               swarm=SWARM, swarm_up=up, agents_md="", agents_md_path="")
    return ag


def test_delegate_offline_fails_fast():
    ag = make_agent({("http://r", "m"): False})
    ag.delegate = lambda *a, **k: "should not be called"
    out = ag._tool_delegate({"model": "m", "task": "t"}, None)
    assert out.startswith("error: swarm agent 'm' is offline")


def test_consult_offline_fails_fast():
    ag = make_agent({("http://r", "m"): False})
    ag.consult = lambda *a, **k: "should not be called"
    out = ag._tool_consult({"model": "m", "question": "q"}, None)
    assert out.startswith("error: swarm agent 'm' is offline")


def test_unknown_status_passes_through():
    # check not run yet (None): must not block the call
    ag = make_agent({})
    ag.delegate = lambda *a, **k: "delegated"
    ag.consult = lambda *a, **k: "consulted"
    assert ag._tool_delegate({"model": "m", "task": "t"}, None) == "delegated"
    assert ag._tool_consult({"model": "m", "question": "q"}, None) == "consulted"


def test_online_status_passes_through():
    ag = make_agent({("http://r", "m"): True})
    ag.delegate = lambda *a, **k: "delegated"
    ag.consult = lambda *a, **k: "consulted"
    assert ag._tool_delegate({"model": "m", "task": "t"}, None) == "delegated"
    assert ag._tool_consult({"model": "m", "question": "q"}, None) == "consulted"
