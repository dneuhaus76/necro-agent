"""queued prompt format: head line '⏳ queued' (subtle brown, no prompt marker) +
indented body '  ↳ <text>'. The head line is built from the SSOT
(palette.EMOJI['queued']) via necro.QUEUED_TAG - the same override path as
every other tool head (cfg 'tool_emoji')."""
import re

import pytest


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("NECRO_DB", str(tmp_path / "necro.db"))
    import necro
    return necro


def _plain(lines):
    return "\n".join(re.sub(r"\x1b\[[0-9;]*m", "", l) for l in lines)


def _app(necro):
    return necro.App()


def test_queued_tag_ssot(env):
    """QUEUED_TAG = EMOJI['queued'] + ' queued' (SSOT: palette.EMOJI)."""
    from modules.core.palette import EMOJI
    assert env.QUEUED_TAG == EMOJI["queued"] + " queued"
    assert env.QUEUED_TAG.startswith("⏳")


def test_queued_block_format(env):
    """A queued prompt renders as '⏳ queued' + '  ↳ <text>' (2-space indent)."""
    app = _app(env)
    text = f"{env.QUEUED_TAG}\n  ↳ do something"
    out = _plain(app.render(env.Block("user", text), 80))
    lines = out.split("\n")
    assert lines[0].strip() == "⏳ queued"
    assert lines[1].startswith("  ↳ do something")


def test_queued_head_line_is_brown(env):
    """The head line carries the QUEUED color code (subtle brown), not USER."""
    app = _app(env)
    from modules.ui.render import MUTED, QUEUED, USER
    text = f"{env.QUEUED_TAG}\n  ↳ do something"
    lines = app.render(env.Block("user", text), 80)
    assert f"\x1b[0;{QUEUED}m" in lines[0]
    assert f"\x1b[0;{USER}m" not in lines[0]


def test_queued_head_has_no_prompt_marker(env):
    """The queued head line must NOT get the '›' prompt marker (like peer lines)."""
    app = _app(env)
    text = f"{env.QUEUED_TAG}\n  ↳ do something"
    out = _plain(app.render(env.Block("user", text), 80))
    assert "›" not in out.split("\n")[0]


def test_plain_user_block_unchanged(env):
    """A normal user block still gets the '›' marker and the USER color."""
    app = _app(env)
    from modules.ui.render import USER
    lines = app.render(env.Block("user", "hello"), 80)
    assert "›" in _plain([lines[0]])
    assert f"\x1b[0;{USER}m" in lines[0]


def test_submit_while_busy_builds_queued_format(env, monkeypatch):
    """submit() while busy stores the new queued format in the block."""
    app = _app(env)
    app.busy = True
    app.history, app._hist_i, app.buf, app.cur, app.tab_hint, app.menu = [], 0, "", 0, "", None
    app.submit("do something")
    assert app._queued is True
    assert app._queued_text == "do something"
    block = app.blocks[-1]
    assert block.kind == "user"
    assert block.text == f"{env.QUEUED_TAG}\n  ↳ do something"
