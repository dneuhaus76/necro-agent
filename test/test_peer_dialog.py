"""peer dialog via the NEED protocol - the prompt text is the contract.
The caller relays, the receiver asks. No counter and no session on either side:
the round budget is the caller's turn loop (turn_max_steps)."""
import threading

from modules.io import api as api_mod
from modules.core import agent as agent_mod


class FakeApp:
    def __init__(self):
        self.lock = threading.RLock()
        self.busy = False
        self.messages = [{"role": "system", "content": ""}]
        self.model = "m"
        self._peer_from = None
        self._peer_hops = 0
        self.notes = []

    def add(self, kind, text):
        self.notes.append((kind, text))


def test_peer_tool_description_states_the_need_protocol(monkeypatch):
    """The caller must learn the protocol from the tool description."""
    import necro
    monkeypatch.setattr(api_mod, "peer_instances",
                        lambda: [{"id": "a1", "pid": 1, "cwd": "/x", "port": 1, "token": "t"}])
    monkeypatch.setattr(api_mod, "OWN_ID", "self")
    monkeypatch.setattr(api_mod, "peer_busy", lambda p: False)
    necro.peer_refresh()
    desc = necro.PEER_TOOL["function"]["description"]
    assert "NEED:" in desc
    assert "3 rounds" in desc
    # the instance list stays last - peer_refresh() rebuilds on that anchor
    assert desc.index("NEED:") < desc.index("Instances: ")


def test_outbound_task_states_the_need_protocol(monkeypatch):
    """The receiver must learn the protocol from the task prefix it reads."""
    sent = {}
    monkeypatch.setattr(api_mod, "peer_instances",
                        lambda: [{"id": "B", "pid": 1, "cwd": "/b", "port": 1, "token": "t"}])
    monkeypatch.setattr(api_mod, "OWN_ID", "me")
    monkeypatch.setattr(api_mod, "peer_health", lambda x, timeout=2: (False, None))
    monkeypatch.setattr(api_mod, "peer_busy", lambda p: False)

    def fake_prompt(inst, task, timeout=None, hops=1, budget_left=None):
        sent["task"] = task
        return "ok"

    monkeypatch.setattr(api_mod, "peer_prompt", fake_prompt)
    ag = agent_mod.Agent(FakeApp(), "http://x/v1", 5, [], [], [], {}, "", "")
    assert ag.run_tool({"name": "peer", "args": {"task": "explain foo"}}) == "ok"
    assert "NEED:" in sent["task"]
    assert "don't peer back" in sent["task"]  # bounce rule still in force
    assert sent["task"].endswith("explain foo")  # the user task stays last
