"""Tier B gap tests: functions that touch module globals (palette SGR constants).
Covers: render.set_palette, render.emit, render.table_lines.
Fixture snapshots and restores palette state to prevent cross-test contamination."""
import pytest

from modules.core import palette
from modules.ui import render


@pytest.fixture(autouse=True)
def restore_palette():
    """Snapshot all palette globals before each test, restore after."""
    saved = {
        "_PAL": dict(render._PAL),
        "USER": render.USER,
        "TEXT": render.TEXT,
        "ACCENT": render.ACCENT,
        "MUTED": render.MUTED,
        "ERROR": render.ERROR,
        "TELEGRAM": render.TELEGRAM,
        "_EDIT_DEL": render._EDIT_DEL,
        "_EDIT_ADD": render._EDIT_ADD,
        "_CODE": render._CODE,
    }
    yield
    render._PAL = saved["_PAL"]
    render.USER = saved["USER"]
    render.TEXT = saved["TEXT"]
    render.ACCENT = saved["ACCENT"]
    render.MUTED = saved["MUTED"]
    render.ERROR = saved["ERROR"]
    render.TELEGRAM = saved["TELEGRAM"]
    render._EDIT_DEL = saved["_EDIT_DEL"]
    render._EDIT_ADD = saved["_EDIT_ADD"]
    render._CODE = saved["_CODE"]


# ---- set_palette ----

def test_set_palette_updates_fg():
    """After set_palette, fg() reflects the new values."""
    old_user = render.USER
    render.set_palette({"user": 100})
    assert render.USER == "38;5;100"
    assert render.USER != old_user

def test_set_palette_updates_bg():
    """After set_palette, bg() reflects the new values."""
    old = render._EDIT_DEL
    render.set_palette({"edit_text": 200, "edit_del_bg": 201})
    assert render._EDIT_DEL == ";38;5;200;48;5;201"
    assert render._EDIT_DEL != old

def test_set_palette_rebuilds_all_constants():
    """All SGR constants are rebuilt from the new palette."""
    render.set_palette({"user": 1, "text": 2, "accent": 3, "muted": 4,
                        "error": 5, "telegram": 6,
                        "edit_text": 7, "edit_del_bg": 8,
                        "edit_add_bg": 9, "code_text": 10, "panel_bg": 11})
    assert render.USER == "38;5;1"
    assert render.TEXT == "38;5;2"
    assert render.ACCENT == "38;5;3"
    assert render.MUTED == "38;5;4"
    assert render.ERROR == "38;5;5"
    assert render.TELEGRAM == "38;5;6"
    assert render._EDIT_DEL == ";38;5;7;48;5;8"
    assert render._EDIT_ADD == ";38;5;7;48;5;9"
    assert render._CODE == ";38;5;10;48;5;11"

def test_set_palette_partial_update():
    """Only the changed keys are updated; others keep their values."""
    before_text = render.TEXT
    render.set_palette({"user": 99})
    assert render.USER == "38;5;99"
    assert render.TEXT == before_text  # unchanged


# ---- emit ----

def test_emit_basic():
    """emit wraps segments in SGR codes and appends reset."""
    out = render.emit([("hello", "")], render.TEXT)
    assert "\x1b[" in out
    assert "hello" in out
    assert out.endswith("\x1b[0m")

def test_emit_with_pre():
    """pre is prepended before the first segment."""
    out = render.emit([("world", "")], render.TEXT, pre=">> ")
    assert out.startswith(">> ")

def test_emit_empty_segs():
    """Empty segments list produces just reset."""
    out = render.emit([], render.TEXT)
    assert out == "\x1b[0m"

def test_emit_skips_empty_text():
    """Segments with empty text are skipped."""
    out = render.emit([("", ""), ("real", "")], render.TEXT)
    assert "real" in out
    # Only one SGR open for 'real' (empty seg produces no output)
    assert out.count("\x1b[") == 2  # one open + one reset


# ---- table_lines ----

def test_table_lines_basic():
    """A simple 2-column table renders header, separator, and data row."""
    rows = ["| A | B |", "|---|---|", "| 1 | 2 |"]
    out = render.table_lines(rows, 40, render.TEXT)
    assert len(out) == 3  # header + separator + 1 data row
    assert "A" in out[0]
    assert "B" in out[0]
    assert "\u2500" in out[1]  # dash rule uses ─
    assert "1" in out[2]
    assert "2" in out[2]

def test_table_lines_no_trailing_pipe():
    """Table without leading/trailing pipes also works."""
    rows = ["A | B", "---|---", "x | y"]
    out = render.table_lines(rows, 40, render.TEXT)
    assert len(out) == 3
    assert "x" in out[2]

def test_table_lines_wide_shrinks():
    """A table wider than the terminal shrinks columns."""
    rows = ["| " + "x" * 50 + " | " + "y" * 50 + " |",
            "|---|---|",
            "| " + "a" * 30 + " | " + "b" * 30 + " |"]
    out = render.table_lines(rows, 20, render.TEXT)
    # Each line should fit within ~20 cols (SGR codes don't count as display width)
    assert len(out) == 3

def test_table_lines_single_column():
    rows = ["| Name |", "|------|", "| foo |"]
    out = render.table_lines(rows, 30, render.TEXT)
    assert len(out) == 3
    assert "foo" in out[2]
