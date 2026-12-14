"""/tree - go back in the context history with a selectable menu.

/tree lists the user messages of the session as a menu: arrows select,
Enter cuts the context at that point (the next prompt continues there),
"d" deletes the whole turn of the selected point (user line + its
assistant/tool follow-ups). /tree <n> jumps directly. All cuts touch
the LIVE context only - the session DB keeps the removed rows (compacted=1),
so recall() still finds them.
"""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import necro
from modules.core.context import branch_to, user_points
from modules.ui.keys import KeyHandler


def _msgs(*roles):
    """system line + one message per role arg; assistant entries may carry
    tool_calls via the tuple form ('assistant+tc', tool_call_id)."""
    out = [{"role": "system", "content": "rules"}]
    for i, r in enumerate(roles):
        if r == "assistant+tc":
            out.append({"role": "assistant", "content": "",
                        "tool_calls": [{"id": f"c{i}", "type": "function",
                                        "function": {"name": "bash", "arguments": "{}"}}]})
        elif r == "tool":
            out.append({"role": "tool", "content": "result", "tool_call_id": f"c{i - 1}"})
        else:
            out.append({"role": r, "content": f"msg {i}"})
    return out


# ---- pure helpers

def test_user_points_lists_user_messages_with_indices():
    m = _msgs("user", "assistant", "user")
    pts = user_points(m)
    assert [i for i, _ in pts] == [1, 3]
    assert all(t.startswith("msg") for _, t in pts)


def test_branch_to_keeps_selected_user_message_last():
    m = _msgs("user", "assistant", "user", "assistant")
    out, ok = branch_to(m, 3)
    assert ok and out[-1]["role"] == "user" and len(out) == 4
    assert branch_to(m, 99)[1] is False  # out of range
    assert branch_to(m, 2)[1] is False  # index 2 is the assistant line


# ---- key handling (menu open: Enter confirms, Esc closes, arrows select)

class FakeKeys(KeyHandler):
    def __init__(self, menu=None):
        self.buf, self.cur = "", 0
        self.history, self._hist_i = ["old", "newest"], 2
        self.tab_hint = ""
        self.menu = None
        self.branch_menu = menu
        self.branch_sel = 0
        self.busy = False
        self.confirmed, self.submitted, self.deleted = [], [], []
        self.dirty = False

    def submit(self):
        self.submitted.append(1)

    def branch_confirm(self):
        self.confirmed.append(1)

    def branch_delete(self):
        self.deleted.append(1)

    def abort(self):
        pass

    def clear_session(self):
        pass

    def ins(self, t):
        self.buf += t
        self.cur = len(self.buf)


def test_enter_confirms_branch_menu_not_submit():
    k = FakeKeys(menu=[(1, "a"), (3, "b")])
    k.key("\r")
    assert k.confirmed == [1] and k.submitted == []


def test_escape_closes_branch_menu():
    k = FakeKeys(menu=[(1, "a")])
    k.key("\x1b")
    assert k.branch_menu is None and k.dirty


def test_typing_closes_branch_menu_and_is_not_eaten():
    k = FakeKeys(menu=[(1, "a")])
    k.key("x")
    assert k.branch_menu is None and k.buf == "x"


def test_d_deletes_selected_line_not_typed_into_buffer():
    k = FakeKeys(menu=[(1, "a"), (3, "b")])
    k.key("d")
    assert k.deleted == [1] and k.buf == "" and k.branch_menu  # menu stays open


def test_arrows_select_without_menu_open():
    k = FakeKeys()  # no branch menu: arrows stay prompt history
    k.csi("", "A")
    assert k.buf == "newest"


def test_arrows_move_branch_selection():
    k = FakeKeys(menu=[(1, "a"), (3, "b"), (5, "c")])
    k.csi("", "B")
    assert k.branch_sel == 1
    k.csi("", "B")
    assert k.branch_sel == 2
    k.csi("", "B")  # boundary: stays on the last item
    assert k.branch_sel == 2
    k.csi("", "A")
    assert k.branch_sel == 1


# ---- App-level commands (minimal App, methods called unbound)

class FakeApp:
    def __init__(self, messages, busy=False):
        self.messages = messages
        self.busy = busy
        self.blocks = []
        self.scroll, self.dirty = 0, False
        self.branch_menu, self.branch_sel = None, 0
        self.ctx_used = 1000  # simulates a stale real token count

    def add(self, kind, text="", color=None):
        self.blocks.append((kind, text))

    def db_sync(self):
        pass

    _branch_cut = necro.App._branch_cut  # the real cut path (uses add/db_sync above)
    _branch_label = staticmethod(necro.App._branch_label)  # keep it unbound (no self)

    def info(self):
        return [t for k, t in self.blocks if k == "info"]


def test_open_branch_menu_lists_points():
    a = FakeApp(_msgs("user", "assistant", "user", "assistant"))
    necro.App.open_branch_menu(a)
    assert len(a.branch_menu) == 2
    assert a.branch_sel == 0


def test_open_branch_menu_guards():
    a = FakeApp(_msgs("user"), busy=True)
    necro.App.open_branch_menu(a)
    assert a.branch_menu is None and "busy" in a.info()[0]
    b = FakeApp(_msgs("user", "assistant"))  # only one user point: nothing to go back to
    necro.App.open_branch_menu(b)
    assert b.branch_menu is None and "no earlier point" in b.info()[0]


def test_branch_pick_cuts_context():
    a = FakeApp(_msgs("user", "assistant", "user", "assistant"))
    necro.App._branch_pick(a, "1")
    assert len(a.messages) == 2 and a.messages[-1]["role"] == "user"
    assert "branch:" in a.info()[0]


def test_branch_pick_guards():
    a = FakeApp(_msgs("user", "assistant", "user"))
    necro.App._branch_pick(a, "99")
    assert "no point 99" in a.info()[0] and len(a.messages) == 4
    necro.App._branch_pick(a, "abc")
    assert "usage" in a.info()[1]
    b = FakeApp(_msgs("user", "assistant"), busy=True)
    necro.App._branch_pick(b, "1")
    assert "busy" in b.info()[0] and len(b.messages) == 3


def test_branch_delete_removes_whole_turn():
    """Delete removes the user line AND its assistant/tool follow-ups up to the
    next user line - not just the single line."""
    a = FakeApp(_msgs("user", "assistant+tc", "tool", "assistant", "user", "assistant"))
    necro.App.open_branch_menu(a)
    assert len(a.branch_menu) == 2
    necro.App.branch_delete(a)  # deletes the first turn: user + tool-call chain
    assert [m["role"] for m in a.messages] == ["system", "user", "assistant"]
    assert "deleted" in a.info()[0]
    # the menu followed: one point left -> closed (nothing to branch from)
    assert a.branch_menu is None


def test_branch_delete_keeps_menu_while_points_remain():
    a = FakeApp(_msgs("user", "assistant", "user", "assistant", "user", "assistant"))
    necro.App.open_branch_menu(a)
    assert len(a.branch_menu) == 3
    necro.App.branch_delete(a)  # deletes the first turn (user + assistant pair)
    assert len(a.branch_menu) == 2 and a.branch_sel == 0  # selection stayed valid
    necro.App.branch_delete(a)  # deletes the next turn -> only one point left
    assert a.branch_menu is None and [m["role"] for m in a.messages] == [
        "system", "user", "assistant"]


def test_branch_delete_guards():
    a = FakeApp(_msgs("user", "assistant", "user"), busy=True)
    necro.App.open_branch_menu(a)
    assert a.branch_menu is None and "busy" in a.info()[0]
    b = FakeApp(_msgs("user", "assistant", "user"))
    necro.App.branch_delete(b)  # menu never opened: no-op, no crash
    assert len(b.messages) == 4 and b.blocks == []


def test_tg_branch_returns_list_and_cuts():
    a = FakeApp(_msgs("user", "assistant", "user", "assistant"))
    txt = necro.App.tg_branch_text(a, "")
    assert txt.startswith("tree points") and "1." in txt and "2." in txt
    assert necro.App.tg_branch_text(a, "2") == ""  # cut happened silently
    assert len(a.messages) == 4 and a.messages[-1]["role"] == "user"


@pytest.fixture
def env(tmp_path, monkeypatch):
    """Isolated DB + import necro (same pattern as test_resize)."""
    monkeypatch.setenv("NECRO_DB", str(tmp_path / "necro.db"))
    import necro as _n
    return _n


def test_draw_with_branch_menu_open(env, monkeypatch):
    """Regression: the menu rows shift the footer block - every row the draw
    loop touches must exist in rows or inp_rows (a KeyError here killed the
    running TUI)."""
    from modules.ui import view as view_mod
    app = env.App()
    app.messages = _msgs("user", "assistant", "user", "assistant")
    app.open_branch_menu()
    assert app.branch_menu  # menu is open for the draw below
    monkeypatch.setattr(view_mod.shutil, "get_terminal_size", lambda *a: os.terminal_size((80, 24)))
    out = []
    monkeypatch.setattr(env.os, "write", lambda fd, data: out.append(data))
    app.dirty = True
    app.draw()  # must not raise
    text = b"".join(out).decode()
    assert "tree from:" in text  # the list menu reached the screen
    assert "msg 0" in text and "msg 2" in text  # both user points listed (_msgs numbers by position)


def test_branch_is_not_a_turn():
    for t in ("/tree", "/tree 2"):
        assert necro.App._is_turn_text(t) is False
    assert necro.App._is_turn_text("/treeFoo") is True  # falls through to a turn
    assert necro.App._is_turn_text("hello") is True


def test_branch_cut_resets_ctx_used():
    """After a branch cut the real token count must drop to 0 so /status shows
    the new (smaller) context estimate until the next API call."""
    a = FakeApp(_msgs("user", "assistant", "user", "assistant"))
    assert a.ctx_used == 1000  # stale value before cut
    necro.App._branch_pick(a, "1")
    assert a.ctx_used == 0


def test_branch_delete_resets_ctx_used():
    """After deleting a line the real token count must also drop to 0."""
    a = FakeApp(_msgs("user", "assistant", "user", "assistant"))
    necro.App.open_branch_menu(a)
    assert a.ctx_used == 1000
    necro.App.branch_delete(a)
    assert a.ctx_used == 0