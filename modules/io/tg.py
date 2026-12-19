"""Telegram client for NECRO (long polling, stdlib only)."""
import hashlib
import http.client
import json
import mimetypes
import os
import re
import tempfile
import threading
import time
import urllib.request

from modules.core import supervisor

# Bot API limits for setMyCommands (name and description); one violated entry
# rejects the whole request, so the values are clipped instead of sent raw
TG_DESC_MAX = 256
TG_COMMAND_NAME = re.compile(r"^[a-z0-9_]{1,32}$")
TG_INBOX = "/tmp/necro-tg"  # incoming files land here (per-instance subdir with 0o700, see _inbox_dir)
TG_RATE_MIN_GAP_S = 2.0  # min seconds between two accepted messages per chat (flood guard)
STRANGER_Q_MAX = 100  # max pending stranger alerts (bound memory on long-running bots)
TG_NAG_MIN_GAP_S = 10.0  # min seconds between two "too fast" notices per chat (nag guard)
TG_DOWNLOAD_MAX_BYTES = 20 * 1024 * 1024  # hard cap for incoming files; streamed, never buffered whole
class TelegramBot:
    """Long-polling Telegram client (pi-telegram-plus-style): incoming text messages
    become agent turns, the final agent reply is sent back. Stdlib only."""
    def __init__(self, token: str, fmt: str = "markdown", whitelist: tuple = (), rich: str = "auto") -> None:
        # fmt = 'markdown' (default, MarkdownV2) | 'html' | 'text'
        # whitelist = chat ids that may spend tokens; messages from other chats
        # go to stranger_q instead of the prompt queue. Empty = nobody (deny-all).
        # rich = 'auto' (default) | 'off': auto-detect markdown tables and route
        # them through sendRichMessage (Bot API 10.1); off for old clients.
        self.token, self.seen, self.seen_order, self.q, self.fmt = token, set(), [], [], fmt
        self.rich = rich
        # normalize to str once so numeric config IDs match str(chat_id) below
        self.whitelist, self.stranger_q = [str(x) for x in whitelist], []
        self._last_msg_at = {}  # chat_id -> monotonic ts of last ACCEPTED msg (rate limit)
        self._last_nag_at = {}  # chat_id -> monotonic ts of last "too fast" notice (nag guard)
        supervisor.submit(self._loop, "tg-poll")
    def _post(self, path: str, body: bytes, headers: dict, timeout: int) -> dict:
        """One HTTPS POST to the Bot API. Telegram resets connections from time
        to time (Errno 104 during TLS handshake): retry once, then raise so the
        caller's own error handling runs."""
        last = None
        for attempt in range(2):
            c = http.client.HTTPSConnection("api.telegram.org", timeout=timeout)
            try:
                c.request("POST", path, body, headers)
                return json.loads(c.getresponse().read())
            except OSError as e:  # reset / broken pipe / timeout: transient, retry
                last = e
                time.sleep(1)
            finally:
                c.close()
        raise last
    def _api(self, method: str, **params) -> dict:
        """One Bot API call; returns the full response dict (result / error_code)."""
        return self._post(f"/bot{self.token}/{method}", json.dumps(params).encode(),
                          {"Content-Type": "application/json"}, 35)
    def _loop(self) -> None:
        offset = 0
        err_count = 0
        while True:
            try:
                r = self._api("getUpdates", offset=offset, timeout=30)
                if r.get("error_code") == 409:  # another poller has the updates: restart from 0
                    offset = 0
                    continue
                for u in r.get("result") or []:
                    uid = u.get("update_id")
                    if not isinstance(uid, int):
                        continue  # malformed update: skip, do not kill the poll loop
                    offset = uid + 1
                    self._route(u)
                err_count = 0  # reset on success
            except Exception as e:
                err_count += 1
                delay = min(3 * (2 ** min(err_count, 5)), 60)  # exponential backoff, cap 60 s
                import sys; print(f"tg: {type(e).__name__}: {e} (retry in {delay}s)", file=sys.stderr)
                time.sleep(delay)
    def _route(self, u: dict) -> None:
        """One getUpdates entry -> prompt queue (whitelisted) or stranger queue."""
        msg = u.get("message") or {}
        m = msg.get("text")
        # media-only messages (no caption) must not be dropped by the text guard
        has_media = bool(msg.get("document") or msg.get("photo"))
        if not m and not has_media or u["update_id"] in self.seen:
            return
        self.seen.add(u["update_id"])
        self.seen_order.append(u["update_id"])
        if len(self.seen_order) > 1000:  # bound memory on long-running bots
            self.seen.discard(self.seen_order.pop(0))
        chat_id = msg.get("chat", {}).get("id")
        frm = msg.get("from") or {}  # Bot API field is 'from' (a Python keyword, hence frm)
        sender = frm.get("username") or frm.get("first_name") or ""
        if str(chat_id) not in self.whitelist:  # empty whitelist = nobody (deny-all)
            if len(self.stranger_q) >= STRANGER_Q_MAX:  # bound memory: drop the oldest alert
                self.stranger_q.pop(0)
            self.stranger_q.append((chat_id, sender))
            return
        # rate limit per chat: drop messages that arrive too fast (flood guard).
        # The accepted message's timestamp is recorded BEFORE download to avoid
        # slow downloads eating the budget of the next real message.
        now = time.monotonic()
        last = self._last_msg_at.get(chat_id)
        if last is not None and now - last < TG_RATE_MIN_GAP_S:
            # too fast: drop, but tell the user once per 10 s so silence does
            # not look like a dead bot (nag guard)
            nag = self._last_nag_at.get(chat_id)
            if nag is None or now - nag >= TG_NAG_MIN_GAP_S:
                self._last_nag_at[chat_id] = now
                self.send(chat_id, "(too fast - please wait a moment)")
            return
        self._last_msg_at[chat_id] = now
        # incoming media: download to TG_INBOX, then route as a text prompt
        # carrying the local path (the agent reads it with its file tools)
        doc = msg.get("document")
        if doc is None and (ph := msg.get("photo")):  # photos arrive as a list of sizes
            doc = ph[-1]  # largest size
        if doc is not None:
            path = self.download(doc.get("file_id"), doc.get("file_name") or "file")
            if path:
                m = f"[telegram file] {path}" + (f" - {m.strip()}" if m else "")
        if m:
            from modules.ui.tg_text import (
                normalize_tg_text,  # CRLF/CR -> LF, keep as ONE prompt
            )
            if (norm := normalize_tg_text(m)):
                self.q.append((norm, chat_id, sender))  # empty after cleanup: nothing to queue
    def stranger(self) -> tuple | None:
        """Pop one (chat_id, sender) from the stranger queue, or None."""
        return self.stranger_q.pop(0) if self.stranger_q else None
    @staticmethod
    def _mdv2(text: str) -> str:
        # MarkdownV2 reserves \ _ * [ ] ( ) ~ ` > # + - = | { } . !: every reserved
        # char OUTSIDE a code span must be escaped or Telegram rejects the message.
        # Tokenize the agent's markdown into code spans (`...`), bold (**..** / *..*),
        # italic (_.._) and plain text. Code spans are kept verbatim (literal content);
        # for bold/italic the payload is escaped but the markers survive; plain text is
        # fully escaped. Unbalanced markers simply stay escaped -> render as literals.
        # A parser failure on the result still triggers the plain-text fallback.
        RESERVED = set("\\_*[]()~`>#+-=|{}.!")
        esc = lambda s: "".join("\\" + c if c in RESERVED else c for c in s)
        TOKEN = re.compile(r"`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*|_[^_\n]+_")
        out, pos = [], 0
        for m in TOKEN.finditer(text):
            out.append(esc(text[pos:m.start()]))  # plain gap before this token
            tok = m.group(0)
            if tok[0] == "`":
                out.append(tok)  # code span: content is literal, markers intact
            elif tok[:2] == "**":  # MarkdownV2 has no ** -> collapse to single marker
                out.append(tok[0] + esc(tok[2:len(tok) - 2]) + tok[0])
            else:
                out.append(tok[0] + esc(tok[1:-1]) + tok[-1])  # keep markers, escape payload
            pos = m.end()
        out.append(esc(text[pos:]))
        return "".join(out)
    @staticmethod
    def _html(text: str) -> str:
        # convert the agent's markdown to Telegram HTML (the only rich tags are
        # <b> <i> <code> <pre>). Escape & < > first, then map `code` -> <code>,
        # **bold** / *italic* -> <b>/<i>. Unbalanced markers stay literal.
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        TOKEN = re.compile(r"`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*")
        out, pos = [], 0
        for m in TOKEN.finditer(text):
            out.append(esc(text[pos:m.start()]))
            tok = m.group(0)
            if tok[0] == "`":
                out.append("<code>" + esc(tok[1:-1]) + "</code>")
            elif tok[:2] == "**":
                out.append("<b>" + esc(tok[2:-2]) + "</b>")
            else:
                out.append("<i>" + esc(tok[1:-1]) + "</i>")
            pos = m.end()
        out.append(esc(text[pos:]))
        return "".join(out)
    def send(self, chat_id: int, text: str) -> None:
        # auto-routing: markdown table -> sendRichMessage (real table,
        # Bot API 10.1, cfg 'telegram_rich' = off disables it); very long text
        # -> .md document (1:1 formatting). Plain flow stays as before.
        if self.rich == "auto" and self._has_table(text):
            self.send_rich(chat_id, self.md_to_rich(text))
            return
        if len(text) > 4000:
            self.send_md(chat_id, text)
            return
        self._send_plain(chat_id, text)
    def _send_plain(self, chat_id: int, text: str) -> None:
        for i in range(0, len(text), 4000):  # Telegram hard limit is 4096 chars
            chunk = text[i:i + 4000]
            # format per cfg 'telegram_format' (markdown -> MarkdownV2,
            # html -> HTML, text -> plain); fall back to plain text when the parser
            # rejects the chunk (unbalanced entities)
            if self.fmt == "html":
                r = self._api("sendMessage", chat_id=chat_id, text=self._html(chunk),
                              parse_mode="HTML").get("result")
            elif self.fmt == "text":
                r = self._api("sendMessage", chat_id=chat_id, text=chunk).get("result")
            else:
                r = self._api("sendMessage", chat_id=chat_id, text=self._mdv2(chunk),
                              parse_mode="MarkdownV2").get("result")
            if r is None and self.fmt != "text":
                self._api("sendMessage", chat_id=chat_id, text=chunk)
    def send_pre(self, chat_id: int, text: str) -> None:
        # preformatted (e.g. the emblem): <pre> block = true monospace, layout
        # intact, and only & < > need escaping (no markdown reserved chars)
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        for i in range(0, len(text), 3980):  # room for the <pre> tags
            chunk = text[i:i + 3980]
            r = self._api("sendMessage", chat_id=chat_id, text="<pre>" + esc(chunk) + "</pre>",
                          parse_mode="HTML").get("result")
            if r is None:  # parser rejected it: fall back to plain text
                self._api("sendMessage", chat_id=chat_id, text=chunk)
    def typing(self, chat_id: int) -> None:
        self._api("sendChatAction", chat_id=chat_id, action="typing")
    def set_my_commands(self, commands: list[tuple[str, str]]) -> bool:
        """Push the bot's command menu to Telegram (setMyCommands). `commands` is a
        list of (name, description) tuples; Telegram shows them in the client's
        '/' menu. Returns True on success.

        Bot API limits: name 1-32 chars of [a-z0-9_], description 1-256 chars.
        A cut description reads like a typo, so the text is passed through and
        only clipped at the real API limit - the menu author keeps it short."""
        rows = []
        for name, desc in commands:
            if not TG_COMMAND_NAME.match(name):
                continue  # one bad name makes Telegram reject the whole list
            rows.append({"command": name, "description": (desc or name)[:TG_DESC_MAX]})
        r = self._api("setMyCommands", commands=rows)
        return bool(r.get("ok"))
    def clear_my_commands(self) -> bool:
        """Remove all bot commands from the Telegram client menu (empty list)."""
        r = self._api("setMyCommands", commands=[])
        return bool(r.get("ok"))
    # --- rich messages (Bot API 10.1) + document upload -----------------
    # RichText (verified live against the real bot, 2026-11): a String (plain),
    # an Array of RichText, or a typed object {'type': bold|italic|code|..., 'text': ...}.
    # The type 'text' is REJECTED ("Unsupported rich text type").
    @staticmethod
    def _rich_text(text: str) -> list:
        """Inline markdown -> RichText (array of typed runs). `code` -> code,
        **bold** -> bold, *italic* -> italic; plain runs stay plain strings.
        Unbalanced markers stay literal."""
        out, pos = [], 0
        for m in re.finditer(r"`[^`\n]+`|\*\*[^*\n]+\*\*|\*[^*\n]+\*", text):
            if m.start() > pos:
                out.append(text[pos:m.start()])  # plain run: bare string
            tok = m.group(0)
            if tok[0] == "`":
                out.append({"type": "code", "text": tok[1:-1]})
            elif tok[:2] == "**":
                out.append({"type": "bold", "text": tok[2:-2]})
            else:
                out.append({"type": "italic", "text": tok[1:-1]})
            pos = m.end()
        if pos < len(text):
            out.append(text[pos:])
        return out
    @staticmethod
    def _has_table(md: str) -> bool:
        """True when the text contains a markdown table (pipe line + separator line)."""
        lines = md.splitlines()
        for i in range(len(lines) - 1):
            if "|" in lines[i] and re.match(r"^\s*\|?[\s:|-]+\|[\s:|-]*$", lines[i + 1]) and "-" in lines[i + 1]:
                return True
        return False
    def md_to_rich(self, md_text: str) -> list[dict]:
        """Small markdown -> RichBlock parser (stdlib, re). Tables (consecutive
        |...| lines + |---| separator) become bordered+striped table blocks
        (first row = header); #/## -> heading (size 1/2); -/* lists -> list
        (items carry paragraph blocks); `code`/**bold**/*italic* -> RichText
        runs; everything else -> paragraph (no data loss)."""
        blocks, lines, i = [], md_text.splitlines(), 0
        while i < len(lines):
            ln = lines[i]
            if not ln.strip():
                i += 1
                continue
            if "|" in ln and i + 1 < len(lines) and \
                    re.match(r"^\s*\|?[\s:|-]+\|[\s:|-]*$", lines[i + 1]) and "-" in lines[i + 1]:
                # table: header row, separator, then body rows while pipes continue
                def cells(row):
                    return [c.strip() for c in row.strip().strip("|").split("|")]
                rows = [cells(ln)]
                i += 2
                while i < len(lines) and "|" in lines[i] and lines[i].strip():
                    rows.append(cells(lines[i]))
                    i += 1
                ncols = max(len(r) for r in rows)
                cells2d = []
                for ri, row in enumerate(rows):
                    row = row + [""] * (ncols - len(row))  # ragged rows: pad
                    cells2d.append([{"text": self._rich_text(c), "is_header": ri == 0} for c in row])
                blocks.append({"type": "table", "cells": cells2d,
                               "is_bordered": True, "is_striped": True})
                continue
            m = re.match(r"^(#{1,2})\s+(.*)$", ln)
            if m:
                blocks.append({"type": "heading", "size": len(m.group(1)),
                               "text": self._rich_text(m.group(2))})
                i += 1
                continue
            if re.match(r"^\s*[-*]\s+", ln):
                items = []
                while i < len(lines) and re.match(r"^\s*[-*]\s+", lines[i]):
                    items.append({"blocks": [{"type": "paragraph",
                                              "text": self._rich_text(re.sub(r"^\s*[-*]\s+", "", lines[i]))}]})
                    i += 1
                blocks.append({"type": "list", "items": items})
                continue
            para = [ln]
            i += 1
            while i < len(lines) and lines[i].strip() and "|" not in lines[i] \
                    and not re.match(r"^(#{1,2})\s+|^\s*[-*]\s+", lines[i]):
                para.append(lines[i])
                i += 1
            blocks.append({"type": "paragraph", "text": self._rich_text("\n".join(para))})
        return blocks
    @staticmethod
    def _rich_flat(rt: str | list | dict) -> str:
        """RichText -> plain string (for the send_rich fallback)."""
        if isinstance(rt, str):
            return rt
        if isinstance(rt, list):
            return "".join(TelegramBot._rich_flat(x) for x in rt)
        return TelegramBot._rich_flat(rt.get("text", "")) if isinstance(rt, dict) else ""
    def send_rich(self, chat_id: int, blocks: list[dict]) -> dict:
        """sendRichMessage (Bot API 10.1): real tables/headings/lists inline.
        Fallback: on error_code (e.g. old client API version) -> plain text via
        _send_plain(), so no message is lost."""
        r = self._api("sendRichMessage", chat_id=chat_id, rich_message={"blocks": blocks})
        if r.get("result") is None:
            flat = []
            for b in blocks:
                if b.get("type") == "table":
                    for row in b.get("cells", []):
                        flat.append(" | ".join(self._rich_flat(c.get("text", "")) for c in row))
                elif b.get("type") == "list":
                    for it in b.get("items", []):
                        flat.append("- " + self._rich_flat(it.get("blocks", [{}])[0].get("text", "")))
                else:
                    flat.append(self._rich_flat(b.get("text", "")))
            # _send_plain (not send): the flattened text still contains pipes,
            # and send() would re-detect the table -> infinite fallback loop
            self._send_plain(chat_id, "\n".join(flat))
        return r
    def send_file(self, chat_id: int, path: str, caption: str = "") -> dict:
        """sendDocument: the file as a chat document (1:1 formatting for long
        or exact content). multipart/form-data via stdlib; content type from
        mimetypes (generic: any file type works)."""
        path = str(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        boundary = "----necro" + os.urandom(8).hex()
        def field(name, value):
            return (f"--{boundary}\r\nContent-Disposition: form-data; name=\"{name}\"\r\n\r\n"
                    f"{value}\r\n").encode()
        with open(path, "rb") as f:
            data = f.read()
        body = b"".join([field("chat_id", str(chat_id))] +
                       ([field("caption", caption)] if caption else []) +
                       [f"--{boundary}\r\nContent-Disposition: form-data; "
                        f"name=\"document\"; filename=\"{os.path.basename(path)}\"\r\n"
                        f"Content-Type: {ctype}\r\n\r\n".encode(),
                        data, f"\r\n--{boundary}--\r\n".encode()])
        return self._post(f"/bot{self.token}/sendDocument", body,
                          {"Content-Type": f"multipart/form-data; boundary={boundary}"}, 60)
    def send_md(self, chat_id: int, text: str) -> dict:
        """Markdown text as a .md document (exact 1:1 formatting)."""
        fd, tmp = tempfile.mkstemp(suffix=".md", prefix="necro-tg-")
        try:
            os.write(fd, text.encode())
        finally:
            os.close(fd)
        try:
            return self.send_file(chat_id, tmp)
        finally:
            os.unlink(tmp)  # always drop the temp file after send
    def _inbox_dir(self) -> str:
        """Per-instance inbox subdir (0o700): local users cannot plant files here."""
        d = os.path.join(TG_INBOX, hashlib.sha256(self.token.encode()).hexdigest()[:8])
        os.makedirs(d, mode=0o700, exist_ok=True)
        return d
    def download(self, file_id: str, name: str = "file") -> str | None:
        """getFile + fetch to TG_INBOX; returns the local path, None on failure.
        The filename is untrusted input: basename only, no path components."""
        try:
            r = self._api("getFile", file_id=file_id)
            fp = (r.get("result") or {}).get("file_path")
            # file_path is untrusted input from the server: reject path traversal,
            # absolute paths and encoded separators before it enters the URL
            if not fp or ".." in fp or fp.startswith("/") or "%2e" in fp.lower():
                return None
            d = self._inbox_dir()
            safe = os.path.basename(name).replace("/", "_")
            dest = os.path.join(d, f"{int(time.time())}_{safe}")
            url = f"https://api.telegram.org/file/bot{self.token}/{fp}"
            try:
                with urllib.request.urlopen(url, timeout=60) as resp:
                    # stream in chunks up to the cap; never buffer an unbounded file.
                    # open via os.open: 0o600 (downloads may carry secrets), O_EXCL
                    # so two concurrent downloads cannot clobber each other's file.
                    # On collision (EEXIST) we do NOT delete anything - the existing
                    # file belongs to a different download and stays untouched.
                    try:
                        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                    except FileExistsError:
                        return None
                    remaining = TG_DOWNLOAD_MAX_BYTES
                    try:
                        with os.fdopen(fd, "wb", closefd=True) as f:
                            while True:
                                chunk = resp.read(64 * 1024)
                                if not chunk:
                                    break
                                # check BEFORE write: an oversized file must never
                                # reach the disk, even for one chunk
                                if len(chunk) > remaining:
                                    raise ValueError(f"file exceeds {TG_DOWNLOAD_MAX_BYTES} bytes")
                                f.write(chunk)
                                remaining -= len(chunk)
                    except (OSError, ValueError):  # network drop or size exceeded: drop partial file
                        try:
                            os.unlink(dest)
                        except OSError:
                            pass
                        return None
            except OSError:  # urlopen / os.open failure: no partial download left in TG_INBOX
                try:
                    os.unlink(dest)
                except OSError:
                    pass
                return None
            return dest
        except Exception:
            return None  # network hiccup / >20 MB file: drop, do not crash the poll loop
    def next(self) -> tuple | None:
        return self.q.pop(0) if self.q else None
