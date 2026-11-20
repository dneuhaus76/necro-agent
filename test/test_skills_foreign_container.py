"""N256: a delegate into a foreign container (no skills index on that host) must
not advertise a dead skills path. Option (a): the worker prompt carries a short
note instead of the hint. Option (b): the caller embeds the index content when
the task hits a skill trigger."""
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import modules.ui.subagent as sub  # noqa: E402
from modules.core.agent import Agent  # noqa: E402

NO_INDEX = "/nope/does-not-exist/INDEX.md"


def test_skills_note_without_index():
    n = sub.skills_note(NO_INDEX)
    assert n.startswith("Skills: no skills index")
    assert "without skills" in n


def test_skills_note_with_index_is_empty():
    """the host HAS the index -> the normal hint applies, no note needed."""
    assert sub.skills_note(sub.SKILLS_INDEX) == ""


def test_subagent_prompt_foreign_host_gets_note():
    p = sub.subagent_prompt("M", "/tmp", skills_index=NO_INDEX)
    assert "no skills index exists on this host" in p
    # the dead path must not be advertised as usable
    assert "lists local workflows" not in p


def test_subagent_prompt_local_host_keeps_hint():
    p = sub.subagent_prompt("M", "/tmp", skills_index=sub.SKILLS_INDEX)
    assert "Skills: " in p and "lists local workflows" in p
    assert "no skills index exists" not in p


def test_subagent_prompt_embedded_content_wins():
    """option (b): the embedded index replaces the note (the worker CAN use
    skills then, via the embedded content)."""
    p = sub.subagent_prompt("M", "/tmp", skills_index=NO_INDEX,
                            skills_content="EMBEDDED INDEX")
    assert "EMBEDDED INDEX" in p
    assert "embedded by the caller" in p
    assert "no skills index exists" not in p  # the note is gone


def test_skills_embed_no_trigger(monkeypatch):
    """a task without a trigger word embeds nothing (context stays small)."""
    app = type("A", (), {"stop": threading.Event(), "model": "m"})()
    ag = Agent(app, "http://l", 5, [], [], [], {}, "", "")
    assert ag._skills_embed("just read the file and tell me") is None


def test_skills_embed_with_trigger(monkeypatch):
    """a task with a trigger word embeds the local index (option (b))."""
    app = type("A", (), {"stop": threading.Event(), "model": "m"})()
    ag = Agent(app, "http://l", 5, [], [], [], {}, "", "")
    out = ag._skills_embed("please refactor this module")
    assert out is not None and "index-skills" in out


def test_skills_embed_no_local_index(monkeypatch):
    """this host has no index: there is nothing to embed (foreign->foreign
    delegates stay lean)."""
    app = type("A", (), {"stop": threading.Event(), "model": "m"})()
    ag = Agent(app, "http://l", 5, [], [], [], {}, "", "")
    monkeypatch.setattr(sub, "SKILLS_INDEX", NO_INDEX)
    assert ag._skills_embed("refactor this") is None


def test_skills_embed_read_error(monkeypatch):
    """an unreadable index must not kill the delegate - return None."""
    app = type("A", (), {"stop": threading.Event(), "model": "m"})()
    ag = Agent(app, "http://l", 5, [], [], [], {}, "", "")
    import os
    monkeypatch.setattr(os.path, "exists", lambda p: True)
    from pathlib import Path as P
    monkeypatch.setattr(P, "read_text", lambda self, **k: (_ for _ in ()).throw(OSError("denied")))
    assert ag._skills_embed("refactor this") is None


def test_delegate_uses_embedded_skills(monkeypatch):
    """delegate() passes the embedded content into the worker prompt."""
    app = type("A", (), {"stop": threading.Event(), "model": "m"})()
    ag = Agent(app, "http://l", 5, [], [], [], {}, "", "")
    captured = {}

    def fake_worker_prompt(model, tools_list, skills_content=None):
        captured["skills"] = skills_content
        return "PROMPT"

    monkeypatch.setattr(ag, "_worker_prompt", fake_worker_prompt)
    monkeypatch.setattr(ag, "_agent_loop", lambda *a, **k: "done")
    ag.delegate({"url": "http://r", "model": "m"}, "refactor the code")
    assert captured["skills"] is not None and "index-skills" in captured["skills"]
