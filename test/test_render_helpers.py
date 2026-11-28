"""Tests for modules/ui/render.py – pure helper functions (cw, fit, cut_segs, menu_line)."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "modules"))

from ui.render import cw, sw, fit, cut_segs, menu_line


# --- cw: character width ---

def test_cw_ascii_is_1():
    assert cw("a") == 1
    assert cw("Z") == 1
    assert cw(" ") == 1


def test_cw_combining_is_0():
    # U+0301 (combining acute accent) is category Mn
    assert cw("\u0301") == 0


def test_cw_wide_char_is_2():
    # CJK char (U+4E2D "中") is east-asian-width W
    assert cw("\u4e2d") == 2


def test_cw_emoji_smp_is_2():
    # U+1F600 (grinning face) >= 0x1F000
    assert cw("\U0001f600") == 2


# --- sw: string width ---

def test_sw_ascii_fast_path():
    assert sw("hello") == 5


def test_sw_mixed_wide_and_narrow():
    # "a中b" = 1 + 2 + 1 = 4
    assert sw("a\u4e2db") == 4


# --- fit: trim to width ---

def test_fit_short_string_unchanged():
    assert fit("hi", 10) == "hi"


def test_fit_trims_to_width():
    assert fit("hello world", 5) == "hello"


def test_fit_wide_char_boundary():
    # "a中" = 3 cols; fit to 2 keeps only "a"
    assert fit("a\u4e2d", 2) == "a"


# --- cut_segs: trim styled segments ---

def test_cut_segs_no_truncation_when_fits():
    segs = [("hello", ""), (" world", "")]
    out = cut_segs(segs, 20)
    assert "".join(t for t, _ in out) == "hello world"


def test_cut_segs_adds_ellipsis_when_cut():
    segs = [("hello world", "")]
    out = cut_segs(segs, 5)
    text = "".join(t for t, _ in out)
    assert sw(text) <= 5
    assert text.endswith("\u2026")


def test_cut_segs_empty_input():
    assert cut_segs([], 10) == []


# --- menu_line: horizontal popup menu ---

def test_menu_line_empty():
    assert menu_line([], 0, 40) == ""


def test_menu_line_single_item():
    out = menu_line(["Go"], 0, 40)
    assert "Go" in out


def test_menu_line_selection_highlighted():
    """The selected item gets bold SGR (contains \x1b[0;...;1m)."""
    out = menu_line(["A", "B", "C"], 1, 40)
    # B is selected -> bold style present
    assert "\x1b[" in out


def test_menu_line_window_shows_arrows():
    """When items don't fit and selection is in the middle, both arrows appear."""
    items = [f"Item{i}" for i in range(20)]
    out = menu_line(items, 10, 20)
    assert "\u2039" in out  # ‹ left arrow (items before window)
    assert "\u203a" in out  # › right arrow (items after window)


def test_menu_line_selection_kept_visible():
    """Selecting a far item scrolls the window to keep it visible."""
    items = [f"I{i}" for i in range(20)]
    out = menu_line(items, 19, 20)
    assert "I19" in out
