"""TUI view layer: block rendering + screen drawing (ViewMixin for necro.App).
Pure text helpers live in modules/ui/render.py - this module adds the App state
(blocks, input buffer, scroll position, incremental-draw caches). No config reading:
the values necro.py owns are read from self.cfg (SSOT stays in necro.py)."""
import bisect
import os
import shutil
import subprocess
import time

from modules.ui import render as _render
from modules.ui.render import (
    chunks,
    clean,
    cw,
    emit,
    fit,
    is_err,
    md_lines,
    sw,
    wrap_segs,
)

_GIT_BRANCH = None
_GIT_BRANCH_AT = 0.0
def git_branch() -> str:
    """Current git branch (cached ~5 s so branch switches show up); '' if not a repo or on error."""
    global _GIT_BRANCH, _GIT_BRANCH_AT
    now = time.monotonic()
    if _GIT_BRANCH is None or now - _GIT_BRANCH_AT >= 5:
        try:
            _GIT_BRANCH = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"],
                                         capture_output=True, text=True, timeout=3).stdout.strip()
        except (OSError, subprocess.TimeoutExpired):
            _GIT_BRANCH = ""  # git missing or slow: no branch in the header
        _GIT_BRANCH_AT = now
    return _GIT_BRANCH

_PEERS_CACHE = None  # (monotonic_ts, [(id, alive)]) - cached ~5 s like git_branch()
def peer_ids() -> list[tuple[str, bool]]:
    """Sibling instances from the discovery dir as [(short_id, alive)]; own id excluded.
    Cached ~5 s so draw() stays fast; [] when the Peer-API is off or on error."""
    global _PEERS_CACHE
    now = time.monotonic()
    if _PEERS_CACHE is not None and now - _PEERS_CACHE[0] < 5:
        return _PEERS_CACHE[1]
    out = []
    try:
        from modules.io import api as peer_api
        oid = peer_api._own_id() or ""
        for d in peer_api.peer_instances():
            if d.get("id") != oid:
                local = str(d.get("ip", "127.0.0.1")) in ("127.0.0.1", peer_api.local_ip())
                alive = os.kill(d["pid"], 0) is None if local and isinstance(d.get("pid"), int) \
                    else peer_api._http_alive(str(d.get("ip", "127.0.0.1")), d["port"], d.get("token", ""))
                out.append((str(d["id"])[:8], bool(alive)))
    except Exception:  # no Peer-API / malformed discovery file: stay silent
        pass
    _PEERS_CACHE = (now, out)
    return out

class ViewMixin:
    # ---- rendering
    def render(self, b: object, w: int) -> list[str]:
        key = (w, len(b.text), self.think, self.show_tools, self.show_edits, b.color)
        if b.key == key:
            return b.lines
        t, k, L = clean(b.text), b.kind, []
        if k == "user":
            lines_t = t.split("\n")
            is_peer = lines_t[0].startswith(self.cfg.PEER_TAG)
            is_tg = lines_t[0].startswith("[telegram")
            is_queued = lines_t[0].startswith(self.cfg.QUEUED_TAG)  # queued head line: no prompt marker, subtle brown (palette 'queued')
            for n, ln in enumerate(lines_t):
                for j, seg in enumerate(wrap_segs([(ln, "")], w - 2)):
                    sym = "" if (n == j == 0 and (is_peer or is_queued)) else (f"\x1b[0;1;m{self.cfg.MARK_USER} " if n == j == 0 else "  ")
                    base = _render.ACCENT if is_peer else (_render.TELEGRAM if is_tg else (_render.QUEUED if is_queued else _render.USER))
                    sym_s = f"\x1b[0;{base}m{sym}\x1b[0m" if sym.strip() else sym
                    L.append(sym_s + emit(seg, base))
        elif k == "agent":
            L = md_lines(t.strip("\n"), w, _render.TEXT)
        elif k == "pre":  # preformatted (emblem): no word wrap, spaces preserved; faded dark green
            for ln in t.split("\n"):
                L += [emit([(c, "")], _render.ACCENT) for c in chunks(ln, w)]
        elif k == "think":
            # the head line stays visible in both states (expanded = body below it)
            L = [emit([(self.cfg.TOOL_EMOJI["thinking"] + " thinking..." + ("" if self.think else " (Ctrl-t to show)"), "i")], _render.MUTED)]  # default via SSOT (palette.EMOJI); cfg 'tool_emoji' overrides
            if self.think:
                for ln in t.strip("\n").split("\n"):
                    L += [emit(seg, _render.MUTED, "┊ ") for seg in wrap_segs([(ln, "i")], w - 2)]
        elif k == "recall":
            # recall renders like the thinking line (gutter + italic) and follows the
            # ^t toggle: it is context lookup, not a tool action the user must audit.
            head, *body = t.rstrip().split("\n")
            q = (head.split(None, 1) + [""])[1].strip()  # "recall  <query>" -> query
            hits = [ln for ln in body if ln.strip()]
            n_hits = 0 if hits and hits[0].startswith("no matches") else len(hits)
            label = f"{self.cfg.TOOL_EMOJI['thinking']} recall {q} · {n_hits} hit{'s' if n_hits != 1 else ''}"
            L = [emit([(label + ("" if self.think else " (Ctrl-t to show)"), "i")], _render.MUTED)]
            if self.think:
                for ln in body:
                    L += [emit(seg, _render.MUTED, "┊ ") for seg in wrap_segs([(ln, "i")], w - 2)]
        elif k == "tool":
            head, *body = t.rstrip().split("\n")
            sym = self.cfg.TOOL_EMOJI.get((head.split() or ["?"])[0], self.cfg.MARK_TOOL)  # cfg 'tool_emoji' overrides
            is_edit = head.startswith("edit_file")
            head_segs = [(head, "b")]
            # the peer tool is highlighted in necro green (_render.ACCENT) instead of dark
            head_color = _render.ACCENT if (head.split() or ["?"])[0] == "peer" else _render.MUTED
            # an error result (convention: it starts with "error:") is painted red
            err = bool(body) and is_err(body[0])
            shown = self.show_edits if is_edit else self.show_tools
            # a hidden body keeps the head visible with a toggle hint (like the think line)
            if body and not shown:
                head_segs.append((" (Ctrl-x to show)" if is_edit else " (Ctrl-o to show)", "i"))
                if err:  # signal the failure even while the body is collapsed
                    head_segs.append((" · error", "ie"))
            for j, seg in enumerate(wrap_segs(head_segs, w - 2)):
                L.append(emit(seg, head_color, (sym + " ") if j == 0 else " " * sw(sym)))
            if shown and body:
                for ln in body:
                    st = "e" if err else (("o" if ln.startswith("-") else "g" if ln.startswith("+") else "")
                                          if is_edit else "")
                    # the edit diff is flush left (aligned with the head line);
                    # other tool bodies keep the 2-space indent
                    pre, bw = ("", w) if is_edit else ("  ", w - 2)
                    # edit lines are coloured over the full line width (padded with styled spaces)
                    L += [emit([(c + " " * max(0, bw - sw(c)), st)], _render.MUTED, pre) for c in chunks(ln, bw)]
        else:  # info / error
            # per-block color override; errors ("error: ..." convention) are always red
            base = b.color or (_render.ERROR if k == "error" or is_err(t) else _render.MUTED)
            for ln in t.split("\n"):
                L += [emit(seg, base) for seg in wrap_segs([(ln, "")], w)]
        b.key, b.lines = key, L
        return L
    def build(self, w: int) -> list[str]:
        L = []
        with self.lock:
            for b in self.blocks:
                bl = self.render(b, w)
                if b.kind in ("user", "agent", "think", "tool", "recall") and L and L[-1] != "":
                    L.append("")
                L += bl
        return L
    def input_lines(self, spin: str, W: int) -> tuple[list[str], int, int]:
        """The input as wrapped plain lines (pi-style: wrap at the right edge instead
        of a one-line scrolling window). Spinner frame while busy, '›' otherwise.
        While a dropdown menu is open, the prompt line mirrors the selected entry
        so it changes with ↑/↓ selection; typed text still shows as-is. The echo
        derives from self.menu/menu_sel HERE - never from a render side effect:
        draw() builds this line before menu_block runs, so reading an attribute
        set during rendering lags one frame (▸ on /clear, prompt stuck at /cd).
        Returns (lines, cur_row, cur_col): wrapped lines, and the 0-based row /
        1-based col of the cursor within them."""
        echo = "\x00" if not self.menu else (
            "" if self.menu == ["(no matches)"]
            else (self.menu[min(getattr(self, "menu_sel", 0), len(self.menu) - 1)].split() or [""])[0])
        show_buf = not self.menu or (self.cur == len(self.buf) and self.buf.startswith(echo))
        text = ((spin if self.busy else "" if self.menu else self.cfg.MARK_USER) + " "
                + (self.buf.replace("\n", "↵") if show_buf else echo)) .replace("\n", "↵")
        width, lines, starts, s0, n = W - 1, [], [0], 0, 0
        for i, ch in enumerate(text):
            c = cw(ch)
            if n + c > width:  # a char that would overflow moves to the next line
                lines.append(text[s0:i]); starts.append(i); s0, n = i, 0
            n += c
        lines.append(text[s0:])
        ci = self.cur + (2 if show_buf else 1)  # no '›' marker while echoing a bare word
        row = max(bisect.bisect_right(starts, ci) - 1, 0)
        return lines, row, 1 + sw(text[starts[row]:ci])
    def draw(self, spin_only: bool = False) -> None:
        W, H = shutil.get_terminal_size((80, 24))
        spin = self.cfg.SPINNER[int(time.time() * 10) % 10] if self.busy else " "
        inp_plain, cur_row, cur_col = self.input_lines(spin, W)
        n_in = len(inp_plain)
        # /tree list menu: numbered user messages above the hint line (pi-style
        # vertical list). The menu rows take room from the content area, so the
        # whole footer block shifts down by n_menu.
        bm = getattr(self, "branch_menu", None)
        mm = getattr(self, "model_menu", None)
        menu_rows = []
        if bm:
            menu_rows.append(f"\x1b[0;{_render.MUTED}m{fit(' tree from: arrows select · Enter cut here · d delete turn · Esc close', W)}\x1b[0m")
            sel = getattr(self, "branch_sel", 0)
            for i, (_, label) in enumerate(bm):
                txt = fit(f"  {i + 1:>2}. {label}", W)
                style = f"\x1b[0;1;{_render.ACCENT}m" if i == sel else f"\x1b[0;{_render.MUTED}m"
                menu_rows.append(f"{style}{txt}{' ' * max(0, W - sw(txt))}\x1b[0m")
        elif mm:  # /model picker: same vertical list, Enter switches the model
            menu_rows.append(f"\x1b[0;{_render.MUTED}m{fit(' models: arrows select · Enter switch · Esc close', W)}\x1b[0m")
            sel = getattr(self, "model_sel", 0)
            for i, name in enumerate(mm):
                txt = fit(f"  {i + 1:>2}. {name}", W)
                style = f"\x1b[0;1;{_render.ACCENT}m" if i == sel else f"\x1b[0;{_render.MUTED}m"
                menu_rows.append(f"{style}{txt}{' ' * max(0, W - sw(txt))}\x1b[0m")
        n_menu = len(menu_rows)
        # dropdown menu (TAB candidates, '@' skills): opens BELOW the input line,
        # at most 5 rows - it takes room from the content area like the /tree menu
        pm_rows = _render.menu_block(self.menu, self.menu_sel, W) if self.menu else []
        n_pm = len(pm_rows)
        # 2 header lines + 1 separator + footer (hint/sep/input x n_in/menu/sep/cwd/status)
        ch = max(H - 9 - (n_in - 1) - n_menu - n_pm, 1)  # wrapped input + menu take room from the content
        step = f" {self.step}/{self.cfg.TURN_MAX_STEPS} " if self.busy else " "
        # think:<server state> - the server decides what really happens. When it
        # contradicts the ^t toggle, show both ('on/off' = requested/server) so a
        # preset that disables reasoning is visible instead of a silent toggle.
        req = "on" if self.reasoning else "off"
        think_lbl = self.reasoning_effort or req
        if think_lbl in ("on", "off") and think_lbl != req:
            think_lbl = f"{req}/{think_lbl}"
        h1l = f" 💀 NECRO v{self.cfg.VERSION}"
        h1m = fit(f" · {self.model} · think:{think_lbl} · {self.cfg.BASE_URL}", W - sw(h1l) - sw(step) - 4)
        h1r = f"{step} 💀 "
        panel = _render.bg("panel_bg")  # header / status background (palette role)
        h1 = (f"\x1b[0;1;{_render.ACCENT};{panel}m{h1l}\x1b[0;1;{_render.fg('panel_text')};{panel}m"
              + f"{h1m}{' ' * max(0, W - sw(h1l) - sw(h1m) - sw(h1r))}{h1r}\x1b[0m")
        h2 = fit(" /help = keys & commands", W)
        h2 = f"\x1b[0;{_render.MUTED};{panel}m{h2}{' ' * max(0, W - sw(h2))}\x1b[0m"
        if spin_only and (spin, step, W, self.busy) == self._spin:  # no content change since last full draw
            return
        self._spin = (spin, step, W, self.busy)
        if spin_only:  # spinner frame changed but content did not: refresh only the header
            # lines + first input line so the terminal selection / scrollback survives
            y = ch + 4  # first footer line
            f = [f"\x1b[1;1H\x1b[2K{h1}",
                 f"\x1b[2;1H\x1b[2K{h2}"]
            if self.busy:  # idle: the full draw that follows owns the prompt marker -
                first = emit([(inp_plain[0], "")], _render.USER)  # writing the spinner frame here
                f.append(f"\x1b[{y + 2};1H\x1b[2K{first}")  # would cache a braille char that
                # keep the incremental-draw cache in sync so the next full draw does not
                # rewrite these rows; the line write leaves the cursor at the line end -
                # restore the wanted position (hide-move-show, only when it differs)
                self._last_view = {**self._last_view, 1: h1, 2: h2, y + 2: first}
                cr, cc = y + 2 + cur_row, cur_col
                if (cr, cc) != (y + 2, 1 + sw(inp_plain[0])):
                    f.append(f"\x1b[?25l\x1b[{cr};{cc}H\x1b[?25h")
                self._last_cursor = (cr, cc)  # keep the no-write-move check in sync
            else:
                self._last_view = {**self._last_view, 1: h1, 2: h2}
            try:
                os.write(1, "".join(f).encode())
            except OSError:
                pass  # dead terminal (EPIPE): the main loop notices on the next read
            return
        L = self.build(W)
        tot = len(L)
        if self.scroll > 0:  # keep the view anchored while new lines arrive
            self.scroll += tot - self.last_tot
        self.last_tot = tot
        self.scroll = max(0, min(self.scroll, max(0, tot - ch)))
        end = tot - self.scroll
        view = L[max(0, end - ch):end]
        est = self.ctx_used or self.ctx_est  # real usage once known, cached estimate before
        # ---- footer: blank / --- / > input (wrapped, n_in lines) / --- / * cwd / * stats
        sep = emit([("─" * W, "")], _render.MUTED)
        # ---- status line (pi-style): left ctx usage, right scroll indicator
        pct = min(100.0, est * 100.0 / self.ctx) if self.ctx else 0.0
        cap = getattr(self, "ctx_capped_key", None)
        left = f"{pct:.1f}%/{self.ctx // 1000}k " + (f"(cap {cap})" if cap else "(auto)")
        # sibling instances ([id], alive peers in necro green like peer lines); own id excluded.
        # The join space belongs to the FOLLOWING segment (" ↑%d" style), so plain and
        # colored widths match exactly - no off-by-one between right_w and sw(right).
        right_segs = []
        for pid, alive in peer_ids():
            c = _render.ACCENT if alive else _render.MUTED
            right_segs.append((f"[{pid}]", c))  # colored width == plain text (right_w counts no join spaces)
        if self.scroll:  # scroll last: least important, trimmed first when space runs out
            right_segs.append((" ↑%d" % self.scroll, _render.MUTED))  # leading space = join separator
        right = fit(" ".join(t for t, _ in right_segs), max(W - sw(left) + 1, 1))  # plain width counts joins; colored right_w does not -> allow the extra spaces when trimming
        # rebuild the colored segments to match the trimmed plain text (fit may cut mid-segment)
        segs, n, rw = [], 0, sw(right)
        for t, c in right_segs:
            if not t or n >= rw:
                break
            if n + sw(t) > rw:
                segs.append((fit(t, rw - n), c))
                break
            segs.append((t, c))
            n += sw(t)
        right_col = "".join("\x1b[0;%s;%sm%s\x1b[0m" % (c, _render.bg("panel_bg"), t) for t, c in segs)
        right_w = sum(sw(t) for t, _ in segs)  # real width of the colored segments (join spaces not included)
        status = f"\x1b[0;{_render.MUTED};{_render.bg('panel_bg')}m{left}{' ' * max(1, W - sw(left) - right_w)}{right_col}\x1b[0m"
        y = ch + 4 + n_menu  # first footer line: shifted down by the /tree menu height
        hint = f"\x1b[0;{_render.MUTED}m{fit(self.tab_hint, W)}\x1b[0m" if self.tab_hint else ""
        cwd = os.getcwd()
        branch = git_branch()
        cwd_disp = fit(f"{cwd} ({branch})" if branch else cwd, W)
        cwd_line = (f"\x1b[0;{_render.fg('panel_text')};{_render.bg('muted')}m{cwd_disp}{' ' * max(0, W - sw(cwd_disp))}\x1b[0m"
                    if time.time() - self._cwd_flash < 3.0  # cwd changed: flash the line for 3 s
                    else f"\x1b[0;{_render.MUTED};{_render.bg('panel_bg')}m{cwd_disp}{' ' * max(0, W - sw(cwd_disp))}\x1b[0m")
        inp_rows = {y + 2 + i: emit([(seg, "")], _render.USER) for i, seg in enumerate(inp_plain)}
        # incremental draw - a token tick re-renders the WHOLE screen (header + all
        # content + footer); on a remote client that is heavy and flickers. Only rows
        # that actually changed are written; the input rows are written last with the
        # cursor row LAST, so the physical cursor ends at the input text instead of at
        # the end of the status line (which wraps off-screen -> invisible).
        rows = {1: h1, 2: h2, 3: sep}
        for r in range(ch):
            rows[r + 4] = view[r] if r < len(view) else ""
        for i, ln in enumerate(menu_rows):  # list menu sits between content and hint
            rows[y - n_menu + i] = ln
        for i, ln in enumerate(pm_rows):  # dropdown menu opens below the input lines
            rows[y + 2 + n_in + i] = ln
        yb = y + 2 + n_in + n_pm  # footer below the dropdown menu
        rows.update({y: hint, y + 1: sep, yb: sep, yb + 1: cwd_line, yb + 2: status})
        f = []
        # rows written at older positions (menu closed, input shrank, resize) must be
        # cleared, or stale text stays on screen
        stale = (set(self._last_view) | self._last_input_rows) - set(rows) - set(inp_rows)
        for r in sorted(stale):
            f.append(f"\x1b[{r};1H\x1b[2K")
        if self._last_wh is not None and (W, H) != self._last_wh:
            self._last_view = {}  # resize reflows the screen: cache no longer matches
        self._last_wh = (W, H)
        self._last_input_rows = set(inp_rows)
        cur_line = y + 2 + cur_row  # the row holding the cursor - written last
        order = sorted(rows) + [r for r in sorted(inp_rows) if r != cur_line] + [cur_line]
        last_written = None
        for r in order:
            line = rows[r] if r in rows else inp_rows[r]
            if self._last_view.get(r) != line:
                f.append(f"\x1b[{r};1H\x1b[2K{line}")
                last_written = r
        # the cache must be refreshed on EVERY draw, not only when the input lines
        # changed: a stale cache makes the next draw skip a row whose NEW content
        # equals the OLD cached value (e.g. a blank line after scrolling back) -
        # stale text then stays on screen ("compressed" content, missing blank rows)
        self._last_view = {**rows, **inp_rows}
        # cursor: after ANY write the physical cursor sits at the END of the LAST
        # written line - with a busy agent that is a content row, not the input row
        # (the cursor visibly jumped into the content area). Move to the wanted
        # position unless the cursor line was the last write AND the wanted column is
        # its end (then the cursor is already correct). No write at all (e.g. Left/Right
        # only moves cur, the line content is unchanged): the cursor stays where the
        # previous draw left it - move it to the wanted position when that differs
        # (arrow keys in the input line did nothing after a history load).
        # hide-move-show in one burst: no visible jump, no per-tick ?25h blink-phase reset.
        cr, cc = cur_line, cur_col
        end_col = 1 + sw(inp_plain[cur_row])
        if (f and not (last_written == cur_line and cc == end_col)) or \
                (not f and self._last_cursor != (cr, cc)):
            f.append(f"\x1b[?25l\x1b[{cr};{cc}H\x1b[?25h")
        self._last_cursor = (cr, cc)
        if f:
            try:
                os.write(1, "".join(f).encode())
            except OSError:
                pass  # dead terminal (EPIPE): the main loop notices on the next read
