"""Paste blocks (pi style): a bracketed paste of multi-line text becomes a
marker '[paste #N +X lines]' in the prompt line, the full block is stored, and
submit() expands the marker back before the text leaves the app."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from modules.ui.keys import KeyHandler  # noqa: E402


class FakeApp(KeyHandler):
    def __init__(self):
        self.buf, self.cur, self.rx, self.rx_time = "", 0, "", 0.0
        self.pastes, self._paste_n = {}, 0
        self.history, self._hist_i = [], 0
        self.menu, self.menu_sel = None, 0
        self.tab_hint, self._tab_cands, self._tab_i, self._tab_cycle = "", None, 0, None

    def ins(self, s):
        self.buf = self.buf[:self.cur] + s + self.buf[self.cur:]
        self.cur += len(s)


def paste(k, text):
    k.feed("\x1b[200~" + text + "\x1b[201~")


def test_single_line_paste_inserts_as_typed():
    k = FakeApp()
    paste(k, "hello world")
    assert k.buf == "hello world"
    assert k.pastes == {}  # no marker, nothing stored


def test_multi_line_paste_becomes_marker():
    k = FakeApp()
    paste(k, "line1\nline2\nline3")
    assert k.buf == "[paste #1 +3 lines]"
    assert k.pastes[1] == "line1\nline2\nline3"


def test_two_blocks_get_separate_ids():
    k = FakeApp()
    paste(k, "a\nb")
    paste(k, "c\nd\ne")
    assert k.buf == "[paste #1 +2 lines][paste #2 +3 lines]"
    assert k.pastes == {1: "a\nb", 2: "c\nd\ne"}


def test_expand_pastes_restores_full_block():
    k = FakeApp()
    paste(k, "x\ny")
    t = k.expand_pastes("say: " + k.buf)
    assert t == "say: x\ny"


def test_expand_keeps_unknown_marker_literal():
    k = FakeApp()
    # a marker typed or copied by hand has no stored content: leave it alone
    assert k.expand_pastes("[paste #9 +2 lines]") == "[paste #9 +2 lines]"


def test_crlf_and_tab_normalized():
    k = FakeApp()
    paste(k, "a\r\nb\tc")
    assert k.pastes[1] == "a\nb    c"
    assert k.buf == "[paste #1 +2 lines]"


def test_fragmented_paste_waits_for_end_marker():
    k = FakeApp()
    k.feed("\x1b[200~line1\nli")
    assert k.buf == ""  # incomplete: nothing inserted yet
    k.feed("ne2\x1b[201~")
    assert k.buf == "[paste #1 +2 lines]"


def test_paste_at_cursor_position():
    k = FakeApp()
    k.feed("AB")
    k.cur = 1  # cursor between A and B
    paste(k, "x\ny")
    assert k.buf == "A[paste #1 +2 lines]B"


def test_expand_after_clear_leaves_no_stale_block():
    """clear_session() empties the store; a marker that survives must not expand."""
    k = FakeApp()
    paste(k, "a\nb")
    k.pastes.clear()  # what clear_session does
    assert k.expand_pastes(k.buf) == "[paste #1 +2 lines]"