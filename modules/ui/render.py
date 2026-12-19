"""NECRO text/Markdown rendering: pure functions, no App state.
Terminal width helpers, SGR styling, inline markdown, word wrap, tables, diffs."""
import difflib
import re
import unicodedata

# palette (single source of truth in core.palette; necro.py imports these).
# SGR strings are derived from the effective palette; set_palette() rebuilds them
# at startup with cfg 'colors' overrides.
from modules.core import palette as _palette

_PAL = dict(_palette.PALETTE)
def fg(role: str) -> str:
    return "38;5;%d" % _PAL[role]
def bg(role: str) -> str:
    return "48;5;%d" % _PAL[role]
# named SGR constants, one per role that the UI code uses directly
USER, TEXT, ACCENT, MUTED, ERROR = (fg(r) for r in ("user", "text", "accent", "muted", "error"))
WARN = fg("warn")  # soft warning lines (watchdog abort, max steps) - cfg 'colors' override applies
QUEUED = fg("queued")  # queued-prompt head line + body - subtle brown, cfg 'colors' override applies
TELEGRAM = fg("telegram")  # telegram info line
_EDIT_DEL = ";" + fg("edit_text") + ";" + bg("edit_del_bg")  # text on removed lines
_EDIT_ADD = ";" + fg("edit_text") + ";" + bg("edit_add_bg")  # text on added lines
_CODE = ";" + fg("code_text") + ";" + bg("panel_bg")  # code block style
def set_palette(p: dict) -> None:
    """rebuild the SGR constants from an effective palette (cfg 'colors')."""
    global USER, TEXT, ACCENT, MUTED, ERROR, WARN, QUEUED, TELEGRAM, _EDIT_DEL, _EDIT_ADD, _CODE
    _PAL.update(p)
    USER, TEXT, ACCENT, MUTED, ERROR = (fg(r) for r in ("user", "text", "accent", "muted", "error"))
    WARN = fg("warn")
    QUEUED = fg("queued")
    TELEGRAM = fg("telegram")
    _EDIT_DEL = ";" + fg("edit_text") + ";" + bg("edit_del_bg")
    _EDIT_ADD = ";" + fg("edit_text") + ";" + bg("edit_add_bg")
    _CODE = ";" + fg("code_text") + ";" + bg("panel_bg")
_CW = {}  # per-char width cache - cw() was the hottest function in the profile
         # (2x unicodedata lookups per char); Unicode width semantics are immutable
         # cap: a pathological stream of unique chars must not grow this unboundedly
_CW_CAP = 10_000
def cw(ch: str) -> int:
    w = _CW.get(ch)
    if w is None:
        if unicodedata.category(ch) in ("Mn", "Me", "Cf"):
            w = 0  # combining / variation selectors (U+FE0F etc.) add no column
        elif unicodedata.east_asian_width(ch) in "WF" or ord(ch) >= 0x1F000 or ch == "\u2712":
            # terminals render SMP emoji (U+1F000+) and the pen ✒ as 2 columns even
            # though Unicode marks them "neutral" (🕷️/✒️ heads were 1 col short)
            w = 2
        else:
            w = 1
        if len(_CW) < _CW_CAP:  # bounded: drop the cap check on every hit
            _CW[ch] = w
    return w
def sw(s: str) -> int:
    """Display width of a string (wide/combining chars handled, cached per char)."""
    if s.isascii():  # U+0000-007F has no combining/wide chars -> 1 column/char
        return len(s)
    return sum(cw(ch) for ch in s)
OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?")  # \x1b]..BEL or \x1b]..ST
def clean(s: str) -> str:
    """Strip control sequences so tool output cannot corrupt the screen. OSC (\x1b]..,
    e.g. a window-title set by a bash command) is removed first - the two-byte ESC
    strip alone would eat only '\x1b]' and leave the payload as visible garbage."""
    s = s.replace("\t", "    ")
    s = OSC.sub("", s)
    return re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]|[\x00-\x08\x0b-\x1f\x7f]", "", s)
def chunks(s: str, w: int) -> list[str]:
    w, res, cur, n = max(w, 1), [], "", 0
    for ch in s:
        c = cw(ch)
        if n + c > w:
            res.append(cur), (cur := ""), (n := 0)
        cur += ch
        n += c
    return res + [cur]
def fit(s: str, w: int) -> str:
    """Trim s to at most w columns - a line wider than the terminal wraps and
    scrolls the whole screen, desynchronising the incremental draw."""
    if sw(s) <= w:
        return s
    out, n = "", 0
    for ch in s:
        c = cw(ch)
        if n + c > w:
            break
        out += ch
        n += c
    return out
def sgr(base: str, st: str) -> str:
    """@stable | verified: 2026-11 - frozen: change only on failing test or hard requirement
    Build an SGR escape sequence from a palette role and style flags."""
    s = "\x1b[0;" + base
    s += ";1" * ("b" in st) + ";3" * ("i" in st) + ";4" * ("u" in st)
    s += _CODE * ("c" in st)
    s += _EDIT_DEL * ("o" in st)  # faded dark orange (edit - lines)
    s += _EDIT_ADD * ("g" in st)  # faded dark green (edit + lines)
    s += (";" + fg("error")) * ("e" in st)  # error text overrides the block base color
    return s + "m"
ERR_PREFIX = "error:"
def is_err(text: object) -> bool:
    """True when a tool result / system message is an error (convention: it starts
    with 'error:' - see core.agent.run_tool). Used to paint errors in red."""
    return isinstance(text, str) and text.lstrip().lower().startswith(ERR_PREFIX)
def emit(segs: list[tuple[str, str]], base: str, pre: str = "") -> str:
    return pre + "".join(sgr(base, st) + t for t, st in segs if t) + "\x1b[0m"
INL = re.compile(r"`[^`]+`|\*\*[^*]+\*\*|\*[^*\s][^*]*\*")
LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
def inline(t: str, st: str = "") -> list[tuple[str, str]]:
    t, out, p = LINK.sub(r"\1 (\2)", t), [], 0
    for m in INL.finditer(t):
        if m.start() > p:
            out.append((t[p:m.start()], st))
        g = m.group()
        out.append((g[1:-1], st + "c") if g[0] == "`" else
                   (g[2:-2], st + "b") if g.startswith("**") else (g[1:-1], st + "i"))
        p = m.end()
    return out + ([(t[p:], st)] if p < len(t) else [])
def wrap_segs(segs: list[tuple[str, str]], width: int) -> list[list[tuple[str, str]]]:
    """@stable | verified: 2026-11 - frozen: change only on failing test or hard requirement
    Word-wrap styled segments to a fixed width; returns a list of segment lists."""
    width, lines, cur = max(width, 1), [[]], 0
    for text, st in segs:
        for tok in re.findall(r"\s+|\S+", text):
            if tok.isspace():
                if cur and cur < width:
                    lines[-1].append((" ", st))
                    cur += 1
                continue
            w = sw(tok)
            if cur and cur + w > width:
                lines.append([])
                cur = 0
            if w > width:  # hard-split tokens wider than the line
                for part in chunks(tok, width):
                    if cur:
                        lines.append([])
                    lines[-1].append((part, st))
                    cur = sw(part)
            else:
                lines[-1].append((tok, st))
                cur += w
    return lines
MENU_ROWS = 5  # dropdown height cap: the menu may never cover more than 5 rows

def menu_block(items: list[str], sel: int, width: int) -> list[str]:
    """Vertical dropdown menu: at most MENU_ROWS lines, a window around the
    selection. The selected row is bold ACCENT with a '▸' marker. Returns one
    styled line per row. Pure render - no state writes (the prompt mirror in
    view.input_lines derives its echo from self.menu/menu_sel directly)."""
    if not items:
        return []
    n = min(MENU_ROWS, len(items))
    off = min(max(0, sel - n // 2), max(0, len(items) - n))  # keep the selection visible
    lines = []
    for i in range(off, off + n):
        txt = ("▸ " if i == sel else "  ") + items[i]
        txt = fit(txt, width)
        style = f"\x1b[0;1;{ACCENT}m" if i == sel else f"\x1b[0;{MUTED}m"
        lines.append(f"{style}{txt}{' ' * max(0, width - sw(txt))}\x1b[0m")
    return lines
def diff_view(src: str, old: str, new: str, count: int | None = None) -> str:
    """Numbered diff of one edit (old-file line numbers) for display and model context.
    count: when given (>1), the note says how many occurrences were replaced."""
    start = src[:src.index(old)].count("\n") + 1
    a, b = old.split("\n"), new.split("\n")
    # flush left - marker in col 0, line number in col 2, content in col 8
    out = ["..."] if start > 1 else []
    n = start
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b).get_opcodes():
        if tag == "equal":
            out += [f"  {n + i:<5} {a[i]}" for i in range(i1, i2)]
            n += i2 - i1
        elif tag == "delete":
            out += [f"- {n + i:<5} {a[i]}" for i in range(i1, i2)]
            n += i2 - i1
        elif tag == "insert":
            # new lines land at the anchor position: number them sequentially
            out += [f"+ {n + (j - j1):<5} {b[j]}" for j in range(j1, j2)]
        else:  # replace: + lines carry the number of the replaced line (sequential)
            out += [f"- {n + i:<5} {a[i]}" for i in range(i1, i2)]
            out += [f"+ {n + (j - j1):<5} {b[j]}" for j in range(j1, j2)]
            n += i2 - i1
    if count and count > 1:
        out.append(f"...[replaced all {count} occurrences]")
    return "\n".join(out)
def cut_segs(segs: list[tuple[str, str]], w: int) -> list[tuple[str, str]]:
    """Trim styled segments to w columns. When text is lost, the last visible
    column becomes an ellipsis so a cut cell is visibly cut, not silently wrong."""
    out, n, lost = [], 0, False
    for t, st in segs:
        room = w - n
        if room <= 0:
            lost = True
            break
        if sw(t) <= room:
            out.append((t, st))
            n += sw(t)
            continue
        piece = fit(t, room)
        if piece:
            out.append((piece, st))
            n += sw(piece)
        lost = True
        break
    if not lost:
        return out
    # replace the last column with '…' (keeps the column budget intact)
    while out and sw("".join(t for t, _ in out)) > w - 1:
        t, st = out[-1]
        t = fit(t, sw(t) - 1)
        if t:
            out[-1] = (t, st)
            break
        out.pop()
    out.append(("…", out[-1][1] if out else ""))
    return out
def table_lines(rows: list[str], width: int, base: str) -> list[str]:
    """Render a Markdown table block: bold header, dash rule, padded data rows.
    The separator row (|---|---|) is consumed, not displayed. Cell content goes
    through inline(), so `code`, **bold** and links render styled instead of
    leaking their markers into the table."""
    def plain(c):
        """Cell text without markdown markers (width-relevant)."""
        return "".join(t for t, _ in inline(c))
    def cells(ln):
        s = ln.strip()
        s = s.removeprefix("|")
        s = s.removesuffix("|")
        return [c.strip() for c in s.split("|")]
    parsed = [cells(ln) for ln in rows]
    ncol = max(len(r) for r in parsed)
    parsed = [r + [""] * (ncol - len(r)) for r in parsed]
    is_sep = lambda r: any(c for c in r) and all(re.fullmatch(r":?-+:?", c) for c in r if c)
    header = next((r for r in parsed if not is_sep(r)), [])
    body = [r for i, r in enumerate(parsed) if r is not header and not is_sep(r)]
    widths = [max(sw(plain(r[c])) for r in [header] + body) for c in range(ncol)]
    total = sum(widths) + 2 * (ncol - 1)
    if total > width:  # shrink columns to fit the terminal
        budget = max(width - 2 * (ncol - 1), ncol)
        widths = [max(1, int(w * budget / max(total - 2 * (ncol - 1), 1))) for w in widths]
    # a column of numbers reads better right-aligned (units line up)
    num = re.compile(r"[+-]?[\d.,]+%?$")
    num_cols = {c for c in range(ncol)
                if any(plain(r[c]) for r in body)
                and all(num.fullmatch(plain(r[c])) for r in body if plain(r[c]))}
    def fmt(r, style):
        segs = []
        for c in range(ncol):
            cell = cut_segs(inline(r[c], style), widths[c])
            pad = " " * (widths[c] - sw("".join(t for t, _ in cell)))
            if c in num_cols:
                segs += [(pad, style)] + cell  # right-aligned: pad before the text
            else:
                segs += cell + [(pad, style)]
            if c < ncol - 1:
                segs.append(("  ", style))
        while segs:  # trailing padding must not reach the screen (visual diff noise)
            t, st = segs[-1]
            trimmed = t.rstrip()
            if trimmed:
                if trimmed != t:
                    segs[-1] = (trimmed, st)
                break
            segs.pop()
        return emit(segs, base)
    out = [fmt(header, "b")]
    out.append(emit([("  ".join("─" * w for w in widths).rstrip(), "")], MUTED))
    out += [fmt(r, "") for r in body]
    return out
TASK = {" ": "\u2610", "x": "\u2611"}  # "- [ ]" / "- [x]" checkboxes; a checklist marker is a symbol, not emoji
def md_lines(text: str, width: int, base: str) -> list[str]:
    out, code, rows, i = [], False, text.split("\n"), 0
    while i < len(rows):
        ln = rows[i]
        i += 1
        s = ln.strip()
        if s.startswith("```"):
            code = not code
            continue
        if code:
            for ch in chunks(ln, width - 2):
                out.append(emit([("  " + ch + " " * (width - 2 - sw(ch)), "c")], base))
        elif (m := re.match(r"\s{0,3}(#{1,6})\s+(.*)", ln)):
            # no emoji marker: a diamond in front of a headline reads like a list
            # bullet. The level lives in the style (h1 bold+underlined, deeper bold),
            # the color in ACCENT (palette role 'accent' = header title), not the
            # block grey and not USER - chocolate stays reserved for user text.
            for seg in wrap_segs(inline(m[2], "bu" if len(m[1]) == 1 else "b"), width):
                out.append(emit(seg, ACCENT))
        elif re.fullmatch(r"\s*([-*_])\1{2,}\s*", ln):
            out.append(emit([("─" * width, "")], MUTED))
        elif (m := re.match(r"(\s*)([-*+]|\d+[.)])\s+(.*)", ln)):
            mark, body = None, m[3]
            if (t := re.match(r"\[([ xX])\]\s+(.*)", body) if m[2] in "-*+" else None):
                mark, body = TASK[t[1].lower()], t[2]  # task list: checkbox replaces the bullet
            pre = " " * len(m[1]) + (mark or ("•" if m[2] in "-*+" else m[2])) + " "
            for k, seg in enumerate(wrap_segs(inline(body), width - sw(pre))):
                out.append(emit(seg, base, pre if k == 0 else " " * sw(pre)))
        elif (m := re.match(r">\s?(.*)", ln)):
            out += [emit(seg, base, "│ ") for seg in wrap_segs(inline(m[1], "i"), width - 2)]
        elif s.startswith("|") and "|" in s[1:]:
            j = i  # collect the consecutive table block (current line is rows[i-1])
            while j < len(rows) and rows[j].strip().startswith("|") and "|" in rows[j].strip()[1:]:
                j += 1
            if j - i + 1 >= 2:
                out += table_lines(rows[i - 1:j], width, base)
                i = j  # next loop top: ln = rows[j], i becomes j+1
                continue
            out += [emit(seg, base) for seg in wrap_segs(inline(s), width)]
        elif not s:
            if out and out[-1] != "":
                out.append("")
        else:
            out += [emit(seg, base) for seg in wrap_segs(inline(s), width)]
    return out
