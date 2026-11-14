"""N249: agent answers are rendered as structured Markdown in the terminal.

Line-based renderer in ui/render.py (md_lines) - no App state, no full Markdown
parser. Covered: headlines (with emoji marker on the top levels), inline
bold/italic/code, lists (bullet, ordered, nested, task checkboxes), fenced code
blocks, quotes and horizontal rules.
"""
import re

from modules.ui import render as r

PLAIN = lambda lines: [re.sub(r"\x1b\[[0-9;]*m", "", l) for l in lines]  # noqa: E731
PH = r.HEAD_EMOJI[1]
H2 = r.HEAD_EMOJI[2]


def md(text, width=40):
    return PLAIN(r.md_lines(text, width, r.GREY))


def raw(text, width=40):
    return r.md_lines(text, width, r.GREY)


# ---- headlines
def test_headline_levels_get_bold_and_marker():
    out = raw("# Eins\n## Zwei\n### Drei")
    assert ";1" in out[0] and ";4" in out[0]  # h1: bold + underlined
    assert PH.strip() in PLAIN(out[:1])[0]
    assert H2.strip() in PLAIN(out[1:2])[0] and ";1" in out[1]  # h2: bold + marker
    assert PLAIN(out[2:3])[0] == "Drei" and ";1" in out[2]  # deeper levels: no emoji


def test_long_headline_wraps_without_marker_on_continuation():
    lines = md("# Ein sehr langer Titel der ueber die Breite hinausgeht ja")
    assert len(lines) > 1
    assert lines[0].startswith(PH)
    assert not lines[1].startswith(PH.strip()) and lines[1].startswith(" " * r.sw(PH))


def test_headline_hash_without_space_is_text():
    assert md("#nicht-headline") == ["#nicht-headline"]


# ---- inline
def test_inline_bold_italic_code_and_link():
    out = raw("a **fett** b *kursiv* c `code` d [text](http://x.y)", 80)
    joined = PLAIN(out)
    assert ";1" in out[0] and ";3" in out[0]
    assert "48;5;236" in out[0]  # code: panel background
    assert joined == ["a fett b kursiv c code d text (http://x.y)"]


# ---- lists
def test_bullet_and_ordered_lists():
    lines = md("- eins\n- zwei\n\n1. erster\n2. zweiter")
    assert lines[0].startswith("• eins")
    assert lines[3].startswith("1. erster") and lines[4].startswith("2. zweiter")


def test_nested_list_keeps_indent():
    lines = md("- oben\n  - unten")
    assert lines[1].startswith("  • unten")


def test_task_list_uses_checkboxes():
    lines = md("- [ ] offen\n- [x] fertig\n- [X] gross\n- normal")
    assert lines[0] == "- [ ] offen".replace("- [ ]", r.TASK[" "]) and lines[0].startswith("☐")
    assert lines[1].startswith("☑") and lines[2].startswith("☑")
    assert lines[3].startswith("•")  # a plain bullet is untouched
    assert "[ ]" not in "".join(lines) and "[x]" not in "".join(lines).lower()


def test_long_list_item_wraps_under_the_marker():
    lines = md("- ein langer Punkt der ueber die verfuegbare Breite hinauslaeuft")
    assert len(lines) > 1 and lines[0].startswith("• ")
    assert lines[1].startswith("  ") and "•" not in lines[1]


# ---- code blocks
def test_code_block_keeps_spaces_and_gets_code_style():
    out = raw("```python\ndef f(x):\n    return x\n```")
    plain = PLAIN(out)
    assert plain == ["  def f(x):".ljust(40), "      return x".ljust(40)]  # padded to the full width
    assert all("48;5;236" in l for l in out)  # panel background marks the block


def test_code_block_chunks_long_lines():
    lines = PLAIN(raw("```\n" + "x" * 100 + "\n```"))
    assert len(lines) == 3 and all(len(l) <= 40 for l in lines)


def test_code_fence_toggles_and_hides_the_fence():
    lines = md("```\n**nicht fett**\n```\nnach dem block")
    assert PLAIN(raw("```\n**nicht fett**\n```"))[0].strip() == "**nicht fett**"
    assert lines[-1] == "nach dem block"


# ---- quotes / rules
def test_quote_gutter_and_italic():
    out = raw("> zitat")
    assert PLAIN(out) == ["│ zitat"] and ";3" in out[0]


def test_horizontal_rule_fills_width():
    lines = md("---", 20)
    assert lines == ["─" * 20]


def test_blank_lines_collapse():
    assert md("a\n\n\n\nb") == ["a", "", "b"]


# ---- view integration
def test_agent_block_is_rendered_as_markdown(tmp_path, monkeypatch):
    monkeypatch.setenv("NECRO_DB", str(tmp_path / "necro.db"))
    import necro

    app = necro.App()
    plain = PLAIN(app.render(necro.Block("agent", "# Titel\n- punkt\n"), 40))
    assert plain[0].startswith(PH) and plain[1].startswith("• punkt")
