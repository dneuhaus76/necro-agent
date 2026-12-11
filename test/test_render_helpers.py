"""Tests for modules/ui/render.py – pure helper functions (cw, fit, cut_segs, menu_block)."""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "modules"))

from ui.render import cw, sw, fit, cut_segs, menu_block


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


# --- menu_block: vertical dropdown menu (max 5 rows) ---

def test_menu_block_empty():
    assert menu_block([], 0, 40) == []


def test_menu_block_single_item():
    out = menu_block(["Go"], 0, 40)
    assert len(out) == 1 and "Go" in out[0]


def test_menu_block_max_five_rows():
    """The dropdown never covers more than 5 rows."""
    items = [f"Item{i}" for i in range(20)]
    assert len(menu_block(items, 0, 40)) == 5


def test_menu_block_selection_highlighted():
    """The selected row is bold (\x1b[0;1;...), other rows are not."""
    out = menu_block(["A", "B", "C"], 1, 40)
    assert "\x1b[0;1;" in out[1]
    assert "\x1b[0;1;" not in out[0] and "\x1b[0;1;" not in out[2]


def test_menu_block_window_indicators():
    """Items outside the 5-row window are marked with an up/down count."""
    items = [f"Item{i}" for i in range(20)]
    out = menu_block(items, 10, 40)
    assert "\u2191" in out[0]  # ↑ items before the window
    assert "\u2193" in out[-1]  # ↓ items after the window


def test_menu_block_selection_kept_visible():
    """Selecting a far item scrolls the window to keep it visible."""
    items = [f"I{i}" for i in range(20)]
    out = menu_block(items, 19, 40)
    assert any("I19" in ln for ln in out)
