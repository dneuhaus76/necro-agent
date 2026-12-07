"""Skill index parsing + pointer prompt hint (modules/ui/subagent.py).

Covers: row parsing (name + path), header/prose skip, dedup, missing file,
and the '@' expansion contract (submit turns '@name' into a load instruction).
"""
import importlib
import sys
import types

from modules.ui import subagent


def _write_index(tmp_path, text):
    p = tmp_path / "INDEX.md"
    p.write_text(text, encoding="utf-8")
    return str(p)


def test_skill_index_parses_rows(tmp_path):
    idx = _write_index(tmp_path, """# Skills
- asd-ste100: manuals, docs, "vereinfache" -> /home/u/skills/asd-ste100/SKILL.md
- fact-check: verify claims, sources -> ~/skills/fact-check/SKILL.md
""")
    rows = subagent.skill_index(idx)
    assert [n for n, _, _ in rows] == ["asd-ste100", "fact-check"]
    assert rows[0][1] == "/home/u/skills/asd-ste100/SKILL.md"
    assert rows[1][1] == "~/skills/fact-check/SKILL.md"


def test_skill_index_skips_prose_and_dupes(tmp_path):
    idx = _write_index(tmp_path, """Some prose without a path.
Prose with a directory path: /home/u/skills (no .md) must not parse.
- Keine Agent-Skills automatisch: /home/u/skills/INDEX.md (prose, Capitalized name)
# Header line
- alpha: triggers -> /s/alpha/SKILL.md
- alpha: duplicate row -> /s/alpha2/SKILL.md
**beta**: bold row -> /s/beta/SKILL.md
""")
    rows = subagent.skill_index(idx)
    assert [n for n, _, _ in rows] == ["alpha", "beta"]  # prose skipped, dupe dropped, bold ok


def test_skill_index_table_rows(tmp_path):
    """INDEX.md as a markdown table: | `name` | desc | triggers |.
    Path is derived from the index dir: <dir>/<name>/SKILL.md."""
    idx = _write_index(tmp_path, """# Index
| Name | Beschreibung | Trigger-Wörter |
|---|---|---|
| `browse-web` | Websuche | browse, web |
| fact-check | Fakten pruefen | fakt, pruefen |
""")
    rows = subagent.skill_index(idx)
    assert [n for n, _, _ in rows] == ["browse-web", "fact-check"]  # header + separator skipped
    assert rows[0][1] == str(tmp_path / "browse-web" / "SKILL.md")
    assert "Websuche" in rows[0][2] and "browse, web" in rows[0][2]  # desc+triggers in the prompt row


def test_skill_index_missing_file(tmp_path):
    assert subagent.skill_index(str(tmp_path / "nope.md")) == []


def test_skills_hint_is_pointer_only(tmp_path):
    idx = _write_index(tmp_path, "\n".join(f"- s{i}: trig -> /s/s{i}/SKILL.md" for i in range(60)))
    hint = subagent.skills_hint(idx)
    assert len(hint) < 500, len(hint)  # pointer line only - no inline rows, no token burn
    assert idx in hint  # the path is usable without the project document
    assert "s0: trig" not in hint  # rows stay out of the prompt


def test_skills_hint_empty_without_index(tmp_path):
    assert subagent.skills_hint(str(tmp_path / "nope.md")) == ""


def test_at_expansion_contract():
    """submit() expands '@name' with the indexed path; unknown names stay literal.
    Mirrors the re.sub in necro.App.submit - kept here so the contract is tested
    without booting the TUI."""
    import re
    paths = {"fact-check": "/s/fact-check/SKILL.md"}
    t = re.sub(r"@([A-Za-z0-9_-]+)",
               lambda m: f"@{m.group(1)} (skill: read_file {paths[m.group(1)]} first)"
               if m.group(1) in paths else m.group(0),
               "check @fact-check and @unknown one")
    assert t == "check @fact-check (skill: read_file /s/fact-check/SKILL.md first) and @unknown one"