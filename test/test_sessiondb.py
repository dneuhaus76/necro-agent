"""Direct tests for modules/core/sessiondb.py (the module had zero direct tests).
Covers the identity-based sync(): incremental appends, assistant tool-call
messages (content=None + tool_calls - the data-loss bug where all of them
collapsed onto one identity), duplicate content, compact simulation
(rows leaving the context are marked compacted, not deleted), and recall()."""
import json

from modules.core.sessiondb import SessionDB


def _db(tmp_path):
    return SessionDB(str(tmp_path / "necro.db"))


def _rows(db):
    return db.db.execute(
        "SELECT role, content, tool_calls, tool_call_id, compacted FROM turns "
        "WHERE session = ? ORDER BY id", (db.session_id,)).fetchall()


def test_incremental_sync_tool_call_steps(tmp_path):
    """The reported bug: a ReAct turn emits assistant messages with
    content=None + tool_calls. Syncing step by step must keep EVERY message -
    with the old identity (role, content) all assistant tool-call steps
    collapsed onto ('c', 'assistant', None) and only the first was inserted."""
    db = _db(tmp_path)
    msgs = [
        {"role": "system", "content": "sys"},  # skipped by sync()
        {"role": "user", "content": "do the thing"},
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "c1", "function": {"name": "bash", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "out1"},
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "c2", "function": {"name": "grep", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c2", "content": "out2"},
        {"role": "assistant", "content": "final answer"},
    ]
    for i in range(1, len(msgs)):  # sync after every message (incremental)
        db.sync(msgs[:i + 1])
    rows = _rows(db)
    # 6 non-system messages -> 6 rows (was 4 with the collapsing identity)
    assert len(rows) == 6, f"expected 6 rows, got {len(rows)}: {rows}"
    roles = [r[0] for r in rows]
    assert roles == ["user", "assistant", "tool", "assistant", "tool", "assistant"]
    # both assistant tool-call steps are stored with their tool_calls
    tc_rows = [r for r in rows if r[2]]
    assert len(tc_rows) == 2
    assert json.loads(tc_rows[0][2])[0]["id"] == "c1"
    assert json.loads(tc_rows[1][2])[0]["id"] == "c2"
    # tool rows keep their tool_call_id
    assert [r[3] for r in rows if r[0] == "tool"] == ["c1", "c2"]


def test_duplicate_content_kept_separately(tmp_path):
    """Two identical user messages are separate turns - both must be stored
    (the identity includes position via the shared-tail match, not just content)."""
    db = _db(tmp_path)
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "same question"},
        {"role": "assistant", "content": "answer 1"},
        {"role": "user", "content": "same question"},
        {"role": "assistant", "content": "answer 2"},
    ]
    db.sync(msgs)
    rows = _rows(db)
    assert len(rows) == 4, f"expected 4 rows, got {len(rows)}: {rows}"
    assert sum(1 for r in rows if r[1] == "same question") == 2


def test_compact_marks_gone_rows(tmp_path):
    """compact() replaces the head with a summary: the old head rows must be
    KEPT (compacted=1, recall still finds them), not deleted, and the summary
    row is inserted once (no re-insert of the surviving tail)."""
    db = _db(tmp_path)
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "old question one"},
        {"role": "assistant", "content": "old answer one"},
        {"role": "user", "content": "old question two"},
        {"role": "assistant", "content": "old answer two"},
    ]
    db.sync(msgs)
    assert len(_rows(db)) == 4
    # simulate compact(): head replaced by a summary, tail survives
    compacted = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "summary: earlier discussion"},
        {"role": "user", "content": "old question two"},
        {"role": "assistant", "content": "old answer two"},
    ]
    db.sync(compacted)
    rows = _rows(db)
    # 4 old rows (2 marked compacted) + 1 summary = 5
    assert len(rows) == 5, f"expected 5 rows, got {len(rows)}: {rows}"
    by_content = {r[1]: r[4] for r in rows}
    assert by_content["old question one"] == 1  # compacted, kept
    assert by_content["old answer one"] == 1
    assert by_content["old question two"] == 0  # surviving tail, not duplicated
    assert by_content["old answer two"] == 0
    assert by_content["summary: earlier discussion"] == 0
    # the surviving tail was NOT re-inserted (no duplicate rows)
    assert sum(1 for r in rows if r[1] == "old question two") == 1


def test_trim_keeps_tool_row_identity(tmp_path):
    """trim_tool_results() shrinks tool content in place: the row keeps its
    identity (tool_call_id) and is not duplicated on the next sync."""
    db = _db(tmp_path)
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "q"},
        {"role": "assistant", "content": None,
         "tool_calls": [{"id": "c9", "function": {"name": "bash", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c9", "content": "x" * 5000},
    ]
    db.sync(msgs)
    # trim in place (same dict, shorter content)
    msgs[3]["content"] = "…[trimmed]"
    db.sync(msgs)
    rows = _rows(db)
    assert len(rows) == 3, f"expected 3 rows, got {len(rows)}: {rows}"
    tool_rows = [r for r in rows if r[0] == "tool"]
    assert len(tool_rows) == 1
    assert tool_rows[0][3] == "c9"


def test_recall_finds_synced_text(tmp_path):
    """recall() searches HISTORY: non-compacted rows of the CURRENT session are
    excluded (they are the live context, already in front of the model). Text
    that left the context (compacted=1) must be found again."""
    db = _db(tmp_path)
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "how do I fix the deadlock in the queue worker"},
        {"role": "assistant", "content": "use a condition variable with a generation counter"},
    ]
    db.sync(msgs)
    # live context: not in recall (by design - it is the active context)
    assert db.recall("deadlock") == []
    # simulate compact(): the head leaves the context -> compacted=1
    db.sync([
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "summary: earlier discussion"},
        {"role": "assistant", "content": "use a condition variable with a generation counter"},
    ])
    hits = db.recall("deadlock")
    assert hits, "compacted text not found by recall"
    assert any("deadlock" in h for h in hits)
    hits2 = db.recall("generation counter")
    assert any("generation" in h for h in hits2)
    assert db.recall("zzz-no-such-term-zzz") == []
