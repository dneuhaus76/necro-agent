"""Dropdown menu behaviour: Enter/TAB pick the selected entry, arrow up/down
move the selection inside the popup ('/' commands, '@' skills, file names)."""


def _app():
    import necro
    app = necro.App.__new__(necro.App)
    app.buf, app.cur, app.menu, app.menu_sel, app.dirty = "", 0, None, 0, False
    app._tab_cycle, app._tab_cands, app._tab_i = None, None, 0
    app.busy, app.tab_hint = False, ""
    app.submitted = []
    app.submit = lambda t=None: app.submitted.append(t)
    return app


def test_slash_opens_command_menu():
    app = _app()
    app.key("/")
    app.key("\t")  # many matches: first candidate in, menu opens for the rest
    assert app.menu and len(app.menu) > 1
    assert app.buf == sorted(app.menu)[0]  # first TAB inserts the a-z first entry


def test_enter_picks_menu_entry():
    app = _app()
    app.key("/")
    app.key("\t")
    first = app.menu[0]
    app.key("\r")
    assert app.menu is None
    assert app.buf == first + " "  # command entry: inserted with trailing space
    assert app.submitted == []  # Enter must NOT submit while the menu is open


def test_tab_picks_menu_entry():
    app = _app()
    app.key("/")
    app.key("\t")
    first = app.menu[0]
    app.key("\t")  # second TAB: pick instead of cycle
    assert app.menu is None
    assert app.buf == first + " "


def test_arrow_keys_move_selection():
    app = _app()
    app.menu, app.menu_sel = ["a", "b", "c"], 0
    app.csi("", "B")
    app.csi("", "B")
    app.csi("", "A")
    assert app.menu_sel == 1
    app.key("\r")
    assert app.buf == "b"  # no word typed yet: entry goes in without extra space


def test_selection_clamped_at_ends():
    app = _app()
    app.menu, app.menu_sel = ["a", "b"], 0
    app.csi("", "A")
    assert app.menu_sel == 0
    app.csi("", "B"), app.csi("", "B"), app.csi("", "B")
    assert app.menu_sel == 1


def test_no_matches_menu_does_not_confirm():
    app = _app()
    app.buf, app.cur = "zzz-no-such-file", len("zzz-no-such-file")
    app.menu, app.menu_sel = ["(no matches)"], 0
    app.key("\r")  # falls through to a normal submit
    assert app.submitted == [None]
    assert app.menu == ["(no matches)"]


def test_dir_entry_gets_trailing_slash():
    app = _app()
    app.buf, app.cur = "", 0
    app.menu, app.menu_sel = ["plan", "test"], 1
    app.key("\t")
    assert app.buf == "test/" and app.menu is None


def test_command_menu_sorted():
    app = _app()
    app.key("/")
    app.key("\t")
    assert app.menu == sorted(app.menu)


def test_file_menu_sorted():
    import os
    app = _app()
    app.key("."), app.key("/")
    app.key("\t")
    assert app.menu and len(app.menu) > 1
    assert app.menu == sorted(app.menu)
    assert os.path.isdir("test")  # sanity: cwd is the project root


def test_typing_closes_dropdown():
    app = _app()
    app.key("/")
    app.key("\t")  # inserts the first candidate, menu stays open
    typed = app.buf
    app.key("x")
    assert app.menu is None and app.buf == typed + "x"