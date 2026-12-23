"""Key handling: key dispatch, TAB completion, history navigation,
CSI sequences, raw input feed.

Mixin for the App class (necro.py) - pure logic, no TUI draw calls, so it
stays in the ui layer with no dependencies beyond the stdlib (layer rule:
ui imports only core.palette).
"""
import os
import re
import shutil
import time

# Fallback list used only when the App does not provide SLASH_CMDS (tests that
# build an App without __init__). The real SSOT lives in necro.py.
_FALLBACK_SLASH_CMDS = ("/help", "/status", "/quit", "/clear", "/new", "/model", "/cd",
                        "/tree")


def word_bounds(buf: str, cur: int) -> tuple[int, str]:
    """Start index + text of the word under the cursor (the TAB-completion unit)."""
    start = cur
    while start > 0 and buf[start - 1] not in " \t":
        start -= 1
    return start, buf[start:cur]

class KeyHandler:
    """Key handling for the App (mixin): expects the App state (buf, cur, rx,
    menu, history, ...) and the App methods ins/submit/abort to exist."""
    def key(self, c: str) -> None:
        # /tree list menu open: Enter confirms, 'd' deletes the selected line,
        # Esc closes; any other key closes the menu and is handled normally
        # (typing must not be eaten)
        if getattr(self, "branch_menu", None):
            if c in "\r\n":
                self.branch_confirm()
                return
            if c == "d":
                self.branch_delete()  # delete the selected line, menu stays open
                return
            if c == "\x1b":
                self.branch_menu = None
                self.dirty = True
                return
            self.branch_menu = None
        # /model picker open: Enter switches, Esc closes; any other key closes the
        # menu and is handled normally (typing must not be eaten)
        if getattr(self, "model_menu", None):
            if c in "\r\n":
                self.model_confirm()
                return
            if c == "\x1b":
                self.model_menu = None
                self.dirty = True
                return
            self.model_menu = None
        b, cur = self.buf, self.cur
        if c in "\r\n":
            if self._menu_confirm():  # dropdown open: Enter picks the entry, no submit
                return
            self.submit()
        elif c in "\x7f\x08":
            if cur:
                self.buf, self.cur = b[:cur - 1] + b[cur:], cur - 1
                self.tab_hint, self.menu = "", None
        elif c == "\x03":
            self.buf, self.cur, self.tab_hint, self.menu = "", 0, "", None  # also clear the input line
            self.abort() if self.busy else self.clear_session()  # idle: clear screen (like /clear)
        elif c == "\x1b":  # bare Escape (no CSI bytes followed) also aborts
            if self.busy:
                self.abort()
            elif self.menu:
                self.menu, self._tab_cycle = None, None  # close popup + reset cycle
        elif c == "\x04":
            self.quit = self.quit or not b
        elif c == "\x14":
            self.think = not self.think
        elif c == "\x0f":
            self.show_tools = not self.show_tools
        elif c == "\x18":
            self.show_edits = not self.show_edits
        elif c == "\x09":
            if not self._menu_confirm():  # dropdown open: TAB picks the entry
                self.tab_complete()
        elif c == "@":
            self.ins("@")  # ins() closes the popup, so reopen it with all skills
            names = sorted(n for n, _, _ in getattr(self, "_skills", []))
            self.menu, self.menu_sel = (names, 0) if names else (None, 0)
        elif c >= " ":
            had_menu = self.menu is not None
            self.ins(c)
            if had_menu and (m := re.search(r"@([A-Za-z0-9_-]*)$", self.buf[:self.cur])):
                # '@' menu open: keep the candidate list in sync with the typed word
                names = sorted(n for n, _, _ in getattr(self, "_skills", []) if n.startswith(m.group(1)))
                self.menu, self.menu_sel = (names or ["(no matches)"]), 0
    PASTE_MAX = 50  # cap: long sessions must not grow the paste store unbounded

    def paste(self, text: str) -> None:
        """Bracketed paste: a single line goes in as typed text; a multi-line block
        becomes a marker '[paste #N +X lines]' (pi style) so the prompt line stays
        readable. submit() expands the marker back to the full block via
        expand_pastes()."""
        if "\n" not in text:
            self.ins(text)
            return
        self._paste_n += 1
        self.pastes[self._paste_n] = text
        # evict oldest entries beyond the cap (dict preserves insertion order)
        while len(self.pastes) > self.PASTE_MAX:
            del self.pastes[next(iter(self.pastes))]
        lines = text.count("\n") + 1
        self.ins(f"[paste #{self._paste_n} +{lines} lines]")
    def expand_pastes(self, t: str) -> str:
        """Replace '[paste #N ...]' markers with the stored block text. A marker
        with no stored content stays literal (typed or copied marker text)."""
        return re.sub(r"\[paste #(\d+)( \+\d+ lines)?\]",
                      lambda m: self.pastes.get(int(m[1]), m[0]), t)
    def _menu_confirm(self) -> bool:
        """Enter/TAB while the dropdown is open: insert the selected candidate
        into the word being typed and close the menu. Returns False when there
        is nothing to pick (menu closed or '(no matches)')."""
        if not self.menu or self.menu == ["(no matches)"]:
            return False
        item = self.menu[self.menu_sel]
        start, word = word_bounds(self.buf, self.cur)
        if word.startswith("@") or (word.startswith("/") and item.startswith("/")):
            # command / skill: trailing space keeps typing flowing. Candidates
            # starting with '/' are commands; a single-slash path word ('/wo')
            # completes file candidates - it must keep the typed prefix.
            full, extra = item, " "
        else:  # file name: keep the typed directory part ('/home/', 'sub/'), like tab_complete()
            typed_dir = word[:word.rfind("/") + 1] if "/" in word else ""
            full = typed_dir + item
            extra = "/" if os.path.isdir(os.path.join(os.path.dirname(word) or ".", item)) else ""
        self.buf = self.buf[:start] + full + extra + self.buf[self.cur:]
        self.cur = start + len(full) + len(extra)
        self.menu, self.menu_sel, self._tab_cycle, self._tab_i = None, 0, None, 0
        return True
    def _tab_apply(self, cands: list[str], typed_dir: str, name: str, start: int, cur: int, b: str, single_extra: str = "") -> None:
        """Shared TAB cycle logic (commands and files): no-match popup, single-candidate
        insert (+ single_extra), longest common prefix, then cycling."""
        if not cands:  # no match: popup only (no text change)
            self._tab_cands, self._tab_cycle, self.menu, self.menu_sel = None, None, ["(no matches)"], 0
            return
        cyc = self._tab_cycle  # the inserted candidate becomes the only match; keep cycling
        if cyc and cands[0] not in cyc:
            cyc = None
        if self._tab_cands != cands:  # a fresh round resets the counter (-1: first TAB -> cand 0)
            self._tab_i = -1
        self._tab_cands = cands
        if len(cands) == 1 and cyc and len(cyc) > 1:  # mid-cycle: continue through the list
            i = (cyc.index(cands[0]) + 1) % len(cyc)
            full = typed_dir + cyc[i]  # no trailing '/': cycling stays on this directory level
            self.buf, self.cur = b[:start] + full + b[cur:], start + len(full)
            self._tab_cycle = cyc
            self.menu, self.menu_sel = cyc, i
            return
        self._tab_cycle = None
        if len(cands) == 1:  # single candidate: insert (+ single_extra: ' ' for commands, '/' for dirs)
            full = typed_dir + cands[0] + single_extra
            self.buf, self.cur = b[:start] + full + b[cur:], start + len(full)
            self.menu = None
            return
        prefix = os.path.commonprefix(cands)
        if len(prefix) > len(name):  # first TAB: longest common prefix
            full = typed_dir + prefix
            self.buf, self.cur = b[:start] + full + b[cur:], start + len(full)
            self.menu, self.menu_sel = cands, 0
        else:  # subsequent TABs: cycle through the candidates (no trailing '/': stay on this level)
            self._tab_i += 1  # increment so the next TAB cycles to the next candidate
            full = typed_dir + cands[self._tab_i % len(cands)]
            self.buf, self.cur = b[:start] + full + b[cur:], start + len(full)
            self._tab_cycle = cands  # remember the list for the mid-cycle TABs
            self.menu, self.menu_sel = cands, self._tab_i % len(cands)  # popup follows the cycle
    def tab_complete(self) -> None:
        """bash-like TAB completion: '/' commands (single slash) and file names
        (relative to cwd); a unique directory gets a trailing '/'."""
        b, cur = self.buf, self.cur
        start, word = word_bounds(b, cur)
        if not word:
            return
        if word.startswith("/") and (word.count("/") == 1 or word == "/"):
            # internal command - but only when a command actually matches. A
            # non-matching '/x' is an absolute path: fall through to the file
            # branch below, which completes it against '/' ('/et' -> 'etc/').
            cmds = getattr(self, "SLASH_CMDS", None) or _FALLBACK_SLASH_CMDS
            cands = sorted(c for c in cmds if c.startswith(word))
            if word == "/" or cands:  # '/' alone lists all commands (bash-like)
                self._tab_apply(cands, "", word, start, cur, b, single_extra=" ")
                return
        if word.startswith("@"):  # skill pick: TAB cycles/inserts, submit expands '@name'
            names = [n for n, _, _ in getattr(self, "_skills", [])]
            self._tab_apply(sorted(n for n in names if n.startswith(word[1:])), "", word, start, cur, b,
                            single_extra=" ")
            return
        d, name = os.path.split(word)
        d = d or "."
        try:
            # .lock files are 0-byte flock artifacts (file_lock), not real user
            # files - exclude them so TAB completes to the data file, not the lock.
            entries = [e for e in os.listdir(d) if not e.startswith(".") and not e.endswith(".lock")]
        except OSError:
            return  # unreadable dir: leave the word alone
        cands = sorted(e for e in entries if e.startswith(name))
        # the directory prefix exactly as typed ('./', 'sub/', or '') - os.path.split
        # normalizes './x' to d='.', so the typed prefix must be kept separately or TAB
        # would drop it (the user could only ever pick the first candidate of a browse).
        typed_dir = word[:word.rfind("/") + 1] if "/" in word else ""
        single_extra = "/" if len(cands) == 1 and os.path.isdir(os.path.join(d, cands[0])) else ""
        self._tab_apply(cands, typed_dir, name, start, cur, b, single_extra)
    def hist_nav(self, up: bool) -> bool:
        """Arrow up/down walks the prompt history (terminal-like). Up starts from
        the newest entry (even over a user-typed line - the user asked for the
        arrows to be history-only, no content scroll); Down walks back to the
        present. Returns True when an entry was loaded, False at a boundary."""
        if not self.history:
            return False
        i = max(0, min(self._hist_i + (-1 if up else 1), len(self.history)))
        if i == self._hist_i:
            return False
        self._hist_i = i
        self.buf = self.history[i] if i < len(self.history) else ""  # i=len = present, i=len-1 = newest
        self.cur = len(self.buf)
        return True
    WHEEL_LINES = 3  # lines per wheel notch (terminal convention)
    def mouse(self, b: int, press: bool) -> None:
        """Mouse report (button code b, press/release) - only the wheel acts:
        it scrolls the content area, so the transcript is reachable without
        touching the prompt history (arrows stay history-only)."""
        if not press or not b & 64:  # releases and clicks are ignored; bit 6 = wheel
            return
        if b & 1:  # wheel down: towards the present
            self.scroll = max(0, self.scroll - self.WHEEL_LINES)
        else:  # wheel up: back into the transcript (draw() clamps to the top)
            self.scroll += self.WHEEL_LINES
    def csi(self, p: str, f: str) -> None:
        # one page = the visible content area (H - 9: 2 header + 1 separator +
        # 6 footer lines); H - 5 scrolled 4 lines past the viewport per press
        page = max(shutil.get_terminal_size((80, 24)).lines - 9, 1)
        if f == "A":
            if self.menu and len(self.menu) > 1:  # dropdown open: up/down pick the entry
                self.menu_sel = max(0, self.menu_sel - 1)
            elif getattr(self, "model_menu", None):  # /model picker open: arrows select
                self.model_sel = max(0, self.model_sel - 1)
                self.dirty = True
            elif getattr(self, "branch_menu", None):  # /tree menu open: arrows select
                self.branch_sel = max(0, self.branch_sel - 1)
                self.dirty = True
            else:
                self.hist_nav(True)  # arrows = history only; content scroll is PgUp/PgDn/wheel
        elif f == "B":
            if self.menu and len(self.menu) > 1:
                self.menu_sel = min(len(self.menu) - 1, self.menu_sel + 1)
            elif getattr(self, "model_menu", None):  # /model picker open: arrows select
                self.model_sel = min(len(self.model_menu) - 1, self.model_sel + 1)
                self.dirty = True
            elif getattr(self, "branch_menu", None):
                self.branch_sel = min(len(self.branch_menu) - 1, self.branch_sel + 1)
                self.dirty = True
            else:
                self.hist_nav(False)
        elif f == "C":
            self.cur = min(len(self.buf), self.cur + 1)
        elif f == "D":
            self.cur = max(0, self.cur - 1)
        elif f == "H" or (f == "~" and p in ("1", "7")):
            self.cur = 0
        elif f == "F" or (f == "~" and p in ("4", "8")):
            self.cur = len(self.buf)
        elif f == "~" and p == "5":
            self.scroll += page
        elif f == "~" and p == "6":
            self.scroll = max(0, self.scroll - page)
        elif f == "~" and p == "3":
            self.buf = self.buf[:self.cur] + self.buf[self.cur + 1:]
    def feed(self, s: str) -> None:
        self.rx += s
        self.rx_time = time.time()
        while self.rx:
            r, c = self.rx, self.rx[0]
            if c != "\x1b":
                self.rx = r[1:]
                self.key(c)
                continue
            if r.startswith("\x1b[200~"):  # bracketed paste
                e = r.find("\x1b[201~")
                if e < 0:
                    return
                self.paste(r[6:e].replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    "))
                self.rx = r[e + 6:]
            elif r.startswith("\x1b[<"):  # SGR mouse report (1006): <b;x;yM/m
                m = re.match(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])", r)
                if not m:
                    if len(r) < 16:  # incomplete report: wait for the rest
                        return
                    self.rx = r[1:]  # malformed: drop the ESC, keep parsing
                    continue
                self.mouse(int(m[1]), m[4] == "M")
                self.rx = r[m.end():]
            elif r.startswith("\x1b[M"):  # legacy X10 report: 3 offset bytes
                if len(r) < 6:
                    return
                self.mouse(ord(r[3]) - 32, (ord(r[3]) - 32) & 3 != 3)  # button 3 = release
                self.rx = r[6:]
            elif len(r) == 1:
                return
            elif r[1] in "[O":
                m = re.match(r"\x1b[\[O]([0-9;?]*)([A-Za-z~])", r)
                if not m:
                    if len(r) < 12:
                        return  # incomplete sequence
                    self.rx = r[1:]
                    continue
                self.csi(m[1], m[2])
                self.rx = r[m.end():]
            else:
                if r[1] in "\r\n":  # Alt+Enter = newline
                    self.ins("\n")
