"""Stagnation guard + truncation uniqueness.

Two false-abort paths fixed:
1. two long results differing only in their dropped middle truncated to identical
   strings -> the guard saw "same result" and killed a productive turn;
2. duplicate calls inside one parallel batch counted as separate streak entries,
   so ~2 real attempts could trigger the 3x abort.
"""
import types

from modules.core.block import Block
from modules.core.tool_dispatch import ToolDispatcher
from modules.io import tools
from modules.core.turn import StagnationGuard


# --- guard semantics ---------------------------------------------------------

def test_three_distinct_identical_calls_abort():
    g = StagnationGuard()
    hits = []
    for _ in range(3):
        g.new_step()
        hits.append(g.record(g.digest("bash", "diff a b", "same")))
    assert hits == [False, False, True]


def test_different_results_never_abort():
    g = StagnationGuard()
    out = []
    for i in range(5):
        g.new_step()
        out.append(g.record(g.digest("bash", f"cmd {i}", "same")))
    assert not any(out)


def test_batch_duplicates_count_once():
    """two identical calls in one parallel batch + one earlier attempt = 2, not 3."""
    g = StagnationGuard()
    dig = g.digest("bash", "diff a b", "")
    g.new_step(); g.record(dig)
    g.new_step()  # model duplicates the call inside this single step
    assert g.record(dig) is False
    assert g.record(dig) is False


def test_digest_dict_args_stable():
    d1 = StagnationGuard.digest("bash", {"command": "x"}, "r")
    d2 = StagnationGuard.digest("bash", {"command": "x"}, "r")
    d3 = StagnationGuard.digest("bash", {"command": "y"}, "r")
    assert d1 == d2 != d3


# --- truncation must stay collision-resistant --------------------------------

def _dispatcher_with_result(result):
    """ToolDispatcher whose run_tool returns a fixed string (no real tool runs)."""
    agent = types.SimpleNamespace(**{k: None for k in
                                     ("_tool_bash", "_tool_recall", "_tool_grep", "_tool_delegate",
                                      "_tool_consult", "_tool_peer", "_tool_read", "_tool_write",
                                      "_tool_edit", "_tool_look")})
    d = ToolDispatcher(agent)
    d.run_tool = lambda c, blk: result
    return d


def test_long_results_differing_only_in_middle_stay_distinct():
    mid_len = tools.CONTENT_CAP  # total > CONTENT_CAP + 100 -> truncation kicks in
    head, tail = "H" * (tools.CONTENT_CAP // 2), "T" * (tools.CONTENT_CAP // 2)
    r1 = _one(head + "A" * mid_len + tail)
    r2 = _one(head + "B" * mid_len + tail)
    assert "[truncated" in r1 and "[truncated" in r2  # marker still present (test_smoke contract)
    assert StagnationGuard.digest("bash", "", r1) != StagnationGuard.digest("bash", "", r2)


def _one(res):
    blk = Block("tool", "x")
    blk.live = True  # skip app.append - headless test without a UI
    return ToolDispatcher._run_one(_dispatcher_with_result(res), {"name": "grep"}, blk)[1]
