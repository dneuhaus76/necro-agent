"""Agent loop (inference + tool execution), extracted from necro.py.

Pure logic: no TUI. The App is passed in and used for shared state
(messages, model, ctx, stop, conns) and UI hooks (add/append/set_head).
Config values (base url, timeouts, tool list) are injected at
construction so this module has no import dependency on necro.py."""
import hashlib
import json
import threading
import time

from modules.core import inference, supervisor
from modules.core import helpers as _helpers_mod  # patchable module ref for the peer guard (tests monkeypatch THIS)
from modules.core.helpers import (  # SSOT: pure helpers live in modules.core.helpers
    RETRY_ATTEMPTS,  # re-exported for tests that patch agent_mod.RETRY_*
    ReplyError,
    _peer_call_dedup,
    _peer_recent_guard,
    content_of,
    parse_reply,
    retry_call,
)

# Re-export so helpers.retry_call can read the patched value from this module.
from modules.core.helpers import RETRY_MAX_WAIT  # noqa: F401,E402

# Re-export for tests that patch agent_mod.ToolDispatcher.
from modules.core.tool_dispatch import ToolDispatcher  # noqa: F401
from modules.io import tools

# the model sometimes emits the same peer call twice in one step (parallel
# tool calls, identical instruction). run_calls fires both in parallel -> two POSTs
# to the same peer. Dedup: an identical in-flight call is waited on, not re-fired.
# Per-instance state (not module-global): two Agent instances must not share slots.


class Agent:
    def __init__(self, app, base, step_timeout, tools_list,
                 auth=None, max_output_tokens=0, provider=None, peer_max_hops=1,
                 filelock=True):
        self.app = app  # App: shared state (messages/model/ctx/stop/conns) + UI hooks
        self.base = base
        self.provider = provider  # cfg 'provider' for the main endpoint (None = hostname decides)
        self.step_timeout = step_timeout
        self.auth = auth  # optional cfg 'auth' {server: token}
        self.tools = tools_list  # TOOLS (main loop)
        # "think less" - output token cap when reasoning is off (0 = no cap)
        self.max_output_tokens = max_output_tokens
        # per-instance peer dedup state (not module-global: two Agent instances
        # must not share in-flight slots - a peer turn and the main turn run in
        # the same process but are independent agents)
        self._peer_inflight = {}  # type: dict[tuple[str, str], dict]
        self._peer_inflight_guard = threading.Lock()
        # recent-dispatch memory for the peer tool (see helpers._peer_recent_guard):
        # catches SEQUENTIAL duplicates - in-flight dedup only fires while the first
        # call is still running, so a lead that re-emits a finished task would redo it.
        self._peer_recent = {}  # type: dict[tuple[str, str], float]
        self.peer_max_hops = peer_max_hops  # dispatch guard: peer_turn_tools() hides the tool, this refuses it
        self.filelock = filelock  # cfg 'filelock': false skips the flock in write_file/edit_file
        # look tool: images waiting for the next request. A list, not a single
        # slot - two parallel look calls in one step must not drop one image.
        self._pending_images = []
        self.dispatcher = ToolDispatcher(self)  # call routing/execution (core.tool_dispatch)

    def reset_counters(self):
        """Reset the per-turn state (called by App.turn before each turn)."""
        # a look image that never reached a request (turn ended right after the
        # call) must not leak into an unrelated later turn
        self._pending_images.clear()

    # ---- inference
    def provider_of(self, base):
        """Explicit provider name for an endpoint: cfg 'provider' for the main base.
        None = the hostname suffix decides (a plain OpenAI-compatible server)."""
        return self.provider if base == self.base else None

    def _req_timeout(self):
        """Socket timeout for one model request. step_timeout_s normally; while a
        turn is running (app._turn_t0, set by TurnMixin.turn) the deadline of that
        turn wins when it is shorter - otherwise a request opened right before the
        wall-clock break fires could hang past it and block app.conns cleanup."""
        t = self.step_timeout
        t0 = getattr(self.app, "_turn_t0", None)
        lim = getattr(self.app.cfg, "TURN_TIMEOUT_S", 0) if t0 is not None else 0
        if lim:
            left = (t0 + lim) - time.monotonic()
            if left < t:
                return max(1.0, left)
        return t

    def request(self, body, base=None, model=None):
        # HTTP layer in modules/core/inference.py; here only the global values and
        # the abort tracking (app.conns)
        app = self.app
        b = base or self.base
        if (t := inference.thinking_value(b, app.reasoning, self.provider_of(b))) is not None:
            body["thinking"] = t  # None = provider rejects the field (Google) -> omit
        # reasoning off -> cap the output (best effort, server-specific)
        if not app.reasoning and self.max_output_tokens > 0:
            body.setdefault("max_tokens", self.max_output_tokens)
        body["model"] = model or app.model
        token = inference.token_for(b, self.auth)  # optional per-server access token
        return inference.open_conn(b, body, app.conns, timeout=self._req_timeout(),
                                   token=token, stop=app.stop)

    def done(self, conn):
        """Close a finished connection and drop it from the abort list."""
        try:
            conn.close()
        except Exception:
            pass
        try:
            self.app.conns.remove(conn)
        except ValueError:
            pass

    def _retry(self, fn, what="API"):
        """Thin wrapper over helpers.retry_call (SSOT implementation)."""
        return retry_call(fn, self.app, what)

    def complete(self, msgs, base=None, model=None):
        """Non-streaming completion; returns the reply text. A malformed body (no
        choices, message null) raises ReplyError instead of KeyError/AttributeError -
        _retry turns that into one retry, run_tool into a precise error string."""
        def once():
            conn, r = self.request({"messages": msgs, "stream": False}, base, model)
            try:
                return content_of(parse_reply(r.read()))
            finally:
                self.done(conn)
        return self._retry(once, "complete")

    def _recall_for_compact(self, head_msgs):
        """Recall pass for compact(): extract the salient keywords from the
        messages that are about to be summarised, search them in the turns DB
        (FTS5, bm25), and return a compact block of the most relevant past lines.
        The block is appended to the summary prompt so the LLM has both the live
        head AND the archived originals. Returns '' when nothing useful is found."""
        # keyword extraction: take the longest words from user messages in the head
        # (user messages carry the intent; assistant/tool content is already in text)
        kw_pool = []
        for msg in head_msgs:
            if msg.get("role") != "user":
                continue
            c = msg.get("content") or ""
            if isinstance(c, list):  # image messages: skip
                continue
            words = [w for w in c.split() if len(w) > 4]
            kw_pool.extend(words[-10:])  # last 10 long words per user message
        if not kw_pool:
            return ""
        # deduplicate, keep order, cap at 8 terms
        seen, terms = set(), []
        for w in kw_pool:
            wl = w.lower().strip(".,;:!?()[]{}\"'")
            if wl and wl not in seen and len(wl) > 4:
                seen.add(wl)
                terms.append(wl)
            if len(terms) >= 8:
                break
        if not terms:
            return ""
        try:
            hits = self.app.sessions.recall(" ".join(terms), limit=5)
        except Exception:
            return ""  # recall failed: never block compact()
        if not hits:
            return ""
        block = "\n\n[Archived context from past sessions (relevant to the topics above):]\n" + "\n".join(hits)
        return block

    def compact(self, force=False):
        """Keep the context under 80 % of the window (real usage, else estimate).
        cheap first pass - trim oversized tool results (no LLM call); if that
        alone frees enough context the expensive head-summary is skipped entirely
        (a single huge recent tool result would otherwise re-trigger compact() every
        step). Only when trimming is not enough do we summarise the old head, never
        splitting a tool-call pair.

        force = the /compact command: run it even below the threshold (the user
        asked for it). Returns '' when nothing was needed or possible, else a
        one-line report for the UI - the automatic call ignores it."""
        from modules.core.context import trim_tool_results, under_after_trim
        app = self.app
        m = app.messages
        est_before = len(json.dumps(m, ensure_ascii=False)) // 3
        used = app.ctx_used  # real prompt_tokens (None before the first API call)
        if not force and (used or est_before) < app.ctx * 0.8:
            return ""
        m, n = trim_tool_results(m)  # shrink oversized tool results in place (no LLM call)
        if n:
            app.messages = m
            # decide on the REAL usage (scaled by the freed chars), not on the
            # rough char//3 estimate alone - it can sit far below the real usage and
            # skip the head-summary while the context is still over the threshold
            # (json.dumps once - it is the expensive part on large contexts)
            est_after = len(json.dumps(m, ensure_ascii=False)) // 3
            if not force and under_after_trim(used, est_before, est_after, app.ctx):
                msg = f"compacting context ({n} tool results trimmed) ..."
                app.add("info", msg)
                return msg
        cut = max(1, len(m) - 6)
        while cut > 1 and m[cut]["role"] == "tool":  # never split a tool-call pair
            cut -= 1
        if cut <= 1:  # nothing left to summarise (only system + a few recent messages)
            return ""
        app.add("info", "compacting context ...")
        text = json.dumps(m[1:cut], ensure_ascii=False)[-int(app.ctx * 2.5):]
        # recall-augmented summary: pull the most relevant PAST-session lines
        # (FTS5, bm25-ranked) for the topics of the messages being summarised.
        # The LLM then has both the live head AND the archived originals - a
        # smaller, more precise summary instead of losing the old details.
        recall_block = self._recall_for_compact(m[1:cut])
        summary = self.complete([
            {"role": "system", "content": "Summarise this agent conversation compactly: goals, "
             "decisions, files touched, open tasks. Keep exact paths and commands."},
            {"role": "user", "content": text + recall_block}])
        app.messages = [m[0], {"role": "user", "content": "[Compacted context]\n" + summary}] + m[cut:]
        return (f"compact: {len(m)} messages -> 1 summary + {len(m) - cut} recent"
                + (f" (+{n} tool results trimmed)" if n else ""))

    def _push_images(self):
        """Turn the pending look images into user messages for THIS request.
        Position: right after the tool result of the look call, i.e. appended at
        the end - the tool message is already there when stream() runs.
        Returns the inserted message dicts (identity, for _settle_images)."""
        msgs, self._pending_images = self._pending_images, []
        out = []
        for img in msgs:
            m = {"role": "user", "content": [
                {"type": "text", "text": f"[image: {img['path']}]"},
                {"type": "image_url", "image_url": {"url": img["url"]}}]}
            self.app.messages.append(m)
            out.append(m)
        return out

    def _settle_images(self, img_msgs):
        """One-shot: replace the image messages by a text placeholder as soon as
        the request is done (also on abort or error - the base64 must never
        survive into the next request, the DB sync or a context estimate).
        Identity match, not an index: compact() may have rebuilt the list."""
        if not img_msgs:
            return
        msgs = self.app.messages
        for i, m in enumerate(msgs):
            if any(m is x for x in img_msgs):
                parts = m.get("content") or []
                text = next((p.get("text") for p in parts if isinstance(p, dict)
                             and p.get("type") == "text"), "[image]")
                msgs[i] = {"role": "user", "content": text}

    def stream(self, tools=None):
        # one-shot image injection: push, request, settle - the settle runs even
        # when the turn is aborted, so no base64 ever outlives one request
        img_msgs = self._push_images()
        try:
            return self._stream(tools)
        finally:
            self._settle_images(img_msgs)

    def _stream(self, tools=None):
        # retry only the connection phase (before the first byte) - once the SSE
        # stream is flowing, a mid-stream error would duplicate already-shown content
        app = self.app
        conn, resp = self._retry(lambda: self.request({"model": app.model, "messages": app.messages,
                                                       "tools": tools or self.tools, "stream": True,
                                                       "stream_options": {"include_usage": True}}), "stream")
        cur, content, calls, in_think = None, [], {}, False
        def out(kind, text):
            nonlocal cur
            if cur is None or cur.kind != kind:
                text = text.lstrip("\n")
                if not text:
                    return
                # reuse the last block of the same kind so consecutive streams of the
                # same kind keep one block instead of spawning a new one per step
                with app.lock:
                    last = app.blocks[-1] if app.blocks else None
                cur = last if last is not None and last.kind == kind else app.add(kind)
            app.append(cur, text)
            if kind == "agent":
                content.append(text)
        try:
            for o in inference.sse_events(resp):  # SSE parsing in modules/core/inference.py
                if app.stop.is_set():
                    break
                if (u := o.get("usage")) and u.get("prompt_tokens"):  # final chunk: real context size
                    app.ctx_used = u["prompt_tokens"]
                    app.last_completion_tokens = u.get("completion_tokens") or 0  # turn trace
                for choice in o.get("choices") or []:
                    d = choice.get("delta") or {}
                    out("think", d.get("reasoning_content") or d.get("reasoning") or "")
                    piece = d.get("content") or ""
                    while piece:  # also handle inline <think> tags
                        tag = "</think>" if in_think else "<think>"
                        i = piece.find(tag)
                        out("think" if in_think else "agent", piece if i < 0 else piece[:i])
                        if i < 0:
                            break
                        piece, in_think = piece[i + len(tag):], not in_think
                    for tc in d.get("tool_calls") or []:
                        c = calls.setdefault(tc.get("index", 0),
                                             {"id": "", "name": "", "args": "", "extra": {}})
                        fn = tc.get("function") or {}
                        c["id"] = tc.get("id") or c["id"]
                        c["name"] = fn.get("name") or c["name"]
                        c["args"] += fn.get("arguments") or ""
                        # provider payload (Google thought_signature) must go back verbatim
                        inference.merge_extra(c["extra"], inference.call_extra(tc))
        finally:
            self.done(conn)
        if app.stop.is_set():
            raise RuntimeError("aborted")
        res = [calls[k] for k in sorted(calls)]
        for n, c in enumerate(res):
            c["id"] = c["id"] or f"call_{n}"  # stable id: a retried call must reuse it
        return "".join(content), res

    # ---- tools (dispatch dict: one small method per tool)
    def _tool_bash(self, a, blk):
        cmd = a.get("command")
        if not cmd:  # guard: the model omitted the argument
            return "error: bash: missing 'command'"
        # live pump + short-slice abort live in modules/io/tools.py
        o, rc, timed_out, aborted = tools.run_bash(
            cmd, self.app.stop,
            on_line=(lambda ln: self.app.append(blk, ln)) if blk is not None else None)
        if blk is not None:  # already streamed live: turn() skips the res append
            blk.live = True
            note = (f"[timeout after {tools.BASH_TIMEOUT} s]" if timed_out else "[aborted]" if aborted else "")
            parts = ([note] if note else []) + [f"[exit {rc}]"]
            sep = "" if blk.text.endswith("\n") else "\n"  # output ends with a newline already
            self.app.append(blk, sep + "\n".join(parts))
        o = tools.cap_text(o)
        suffix = (f"\n[timeout after {tools.BASH_TIMEOUT} s]" if timed_out
                  else "\n[aborted]" if aborted else "")  # the model sees the cut
        self.app._note_cwd()  # bash may have changed the working dir
        return f"{o}{suffix}\n[exit {rc}]"

    def _tool_recall(self, a, blk):
        hits = self.app.sessions.recall(a["query"])
        return "\n".join(hits) or "no matches in past sessions"

    def _tool_grep(self, a, blk):
        return tools.run_grep(a["pattern"], a.get("path") or ".", self.app.stop,
                              ignore_case=bool(a.get("ignore_case")),
                              context=int(a.get("context") or 0))

    def _tool_peer(self, a, blk):
        from modules.io.api import (
            OWN_ID,
            peer_busy,
            peer_claim,
            peer_excluded_ids,
            peer_health,
            peer_instances,
            peer_prompt,
        )
        app = self.app
        # multi-hop: in a peer turn the sender (app._peer_from) is excluded -
        # no bounce back to the caller, only forward peers (chain, not ping-pong)
        frm = getattr(app, "_peer_from", None)
        # parent-child: grandchildren (claimed by my children) are not direct
        # targets - route via the child, not around it
        excl = peer_excluded_ids()
        ps = [x for x in peer_instances() if x["id"] != OWN_ID and x["id"] != frm and x["id"] not in excl]
        if not ps:
            extra = f" (excluded grandchildren: {', '.join(sorted(excl))})" if excl else ""
            return f"error: no sibling NECRO instance found{extra}"
        p = next((x for x in ps if x["id"] == a.get("instance")), None)
        if p is None and a.get("instance") in excl:
            return f"error: peer {a['instance']} is a grandchild (claimed by a child) - route via your child"
        if p is None:  # no explicit target: idle peers first (cached status)
            idle = [x for x in ps if peer_busy(x) is False]
            p = idle[0] if idle else ps[0]
        hops = getattr(app, "_peer_hops", 0) + 1  # 1 = direct call from a local turn
        # peer_turn_tools() hides the tool beyond the hop cap, but dispatch does not
        # check the request's tool list - a peer turn that emits the call anyway
        # would extend the chain, so the cap is enforced here too
        if hops > self.peer_max_hops:
            return (f"error: peer chain limit reached (hop {hops} > {self.peer_max_hops}) - "
                    "answer the task yourself instead of forwarding it")
        if blk is not None:  # live progress: show the contacted peer id (primary terminal)
            self.app.set_head(blk, f"peer  [{p['id']}] (hop {hops})")
        app.add("info", f"peer hop {hops}: {OWN_ID or '?'} -> {p['id']}")  # chain trace
        _, err = peer_health(p)  # reachability check before sending a big task
        if err:
            return f"error: peer {p['id']} not reachable ({err})"
        # no busy check - the peer queues the turn (waits for the running one)
        # remaining chain wall-clock (set by the peer-turn worker that runs
        # this turn) - None on a direct call from a local turn (the receiver's own
        # peer_turn_timeout bounds it)
        t0, budget_total = getattr(app, "_chain_t0", None), getattr(app, "_chain_budget", None)
        budget = max(1, int(budget_total - (time.monotonic() - t0))) if t0 is not None else None
        # my parent (if this is a peer turn) must not see p as a direct
        # target while p's turn runs - claim before, release after (best-effort)
        parent = next((x for x in peer_instances() if x["id"] == frm), None) if frm else None
        if parent:
            peer_claim(parent, p["id"], "claim")
        # sequential re-dispatch guard: the same task to the SAME peer is refused
        # for PEER_RECENT_TTL even after the first call finished. In-flight dedup
        # only catches parallel duplicates - a lead that emitted the finished task
        # again (observed with 3x identical calls) would otherwise redo it forever.
        if (err := _helpers_mod._peer_recent_guard(self._peer_recent, self._peer_inflight_guard, p["id"], a["task"])):
            return err
        # dedup an identical in-flight peer call (same target + same task)
        # - the model sometimes emits it twice in one step and run_calls fires both
        # in parallel; the second one waits on the first instead of re-firing.
        # role prefix - the sibling knows who its parent is and that it
        # must not peer back (the parent is blocked waiting for its answer).
        task = (f"You are sibling of [{OWN_ID}] -- don't peer back.\n\n{a['task']}")
        key = (p["id"], hashlib.sha1(task.encode()).hexdigest())
        try:
            res, is_runner = _peer_call_dedup(self._peer_inflight, self._peer_inflight_guard, key, lambda: peer_prompt(p, task, hops=hops, budget_left=budget))
            return res
        finally:
            # release only when THIS call ran the turn: a dedup waiter must not
            # release the claim while the runner's turn is still in flight.
            # Daemon thread: a failed release retries up to ~7 s and must not
            # block the tool result (the answer is already out).
            if parent and is_runner:
                supervisor.submit(peer_claim, "peer-release", parent, p["id"], "release")

    def _tool_look(self, a, blk):
        """Load an image file as a user-message part for the NEXT request.
        The tool result itself stays a plain string (path, type, size): turn.py,
        context.py and sessiondb.py never see a content list. The base64 lives in
        _pending_images for exactly one request (see stream/_settle_images)."""
        path = a.get("path") or ""
        if not path:  # guard: the model omitted the argument
            return "error: look: missing 'path'"
        text_line, b64, mime = tools.run_look(path)
        if b64 is None:
            return text_line  # error string, already 'error: look: ...'
        self._pending_images.append({"url": f"data:{mime};base64,{b64}", "path": path})
        return text_line

    def _tool_read(self, a, blk):
        return tools.read_file(a["path"], a.get("offset"), a.get("limit"), self.app.stop)

    def _tool_write(self, a, blk):
        return tools.write_file(a["path"], a["content"], self.app.stop, append=bool(a.get("append")),
                                lock=self.filelock)

    def _tool_edit(self, a, blk):
        return tools.edit_file(a["path"], a.get("old"), a.get("new"), replace_all=bool(a.get("replace_all")),
                               lock=self.filelock)

    # Tool-call routing lives in core.tool_dispatch; Agent keeps thin delegators
    # so callers (turn.py, sub-agent loop, tests) keep the same public surface.

    def run_tool(self, c, blk=None):
        return self.dispatcher.run_tool(c, blk)

    def run_calls(self, calls):
        return self.dispatcher.run_calls(calls)
