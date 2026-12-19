"""Agent turn execution (TurnMixin for necro.App): one turn = stream -> tool calls ->
results -> repeat, incl. the step/turn guard rails and the turn trace. Runs in its own
thread (App._start_turn) and never touches the terminal, so it stays headless-testable.
The caps and the peer helpers necro.py owns are read from self.cfg (one namespace
bound by the composition root, so no module global is mutated at runtime)."""
import hashlib
import json
import logging
import os
import threading
import time

from modules.core import inference, supervisor

log = logging.getLogger(__name__)


def _warn_sgr():
    """SGR for soft warning lines. Lazy import: core must not depend on ui at
    module level; reading the constant at call time also picks up cfg 'colors'
    overrides applied after startup."""
    from modules.ui.render import WARN
    return WARN


class StagnationGuard:
    """Detects the agent running the same tool call (name + args + result) 3x in a
    row - repeating an identical call with an unchanged result means it is stuck.
    Duplicates inside one parallel batch count once: two model duplicates plus one
    earlier attempt are not three attempts, so new_step() resets per step."""

    def __init__(self):
        self.dedup = []  # (name, args-digest, result-digest) of distinct calls in order
        self._step_digs = set()

    @staticmethod
    def digest(name, args, result):
        a = args or ""
        if not isinstance(a, str):  # tests / stubs may pass a dict
            a = json.dumps(a, sort_keys=True, default=str)
        return (name, hashlib.sha1(a.encode()).hexdigest(),
                hashlib.sha1(result.encode("utf-8", "replace")).hexdigest())

    def new_step(self):
        self._step_digs = set()

    def record(self, dig):
        """Register one executed call; True when the streak of 3 identical calls is complete."""
        if dig in self._step_digs:
            return False  # duplicate within this parallel batch - not a new attempt
        self._step_digs.add(dig)
        self.dedup.append(dig)
        return len(self.dedup) >= 3 and self.dedup[-3] == self.dedup[-2] == self.dedup[-1]


class TurnMixin:
    def _tg_mirror_chats(self, chat_id):
        """Chat ids that receive the final reply: the turn's own chat (if any)
        plus every whitelisted chat when telegram is active - a console turn is
        mirrored to telegram, a telegram turn still answers its own chat once."""
        chats = [str(chat_id)] if chat_id is not None and self.tg is not None else []
        if self.tg is not None:  # telegram active: mirror to all whitelisted chats
            for cid in getattr(self, "tg_chats", []):
                if str(cid) not in chats:
                    chats.append(str(cid))
        return chats

    def _tg_report_new(self, chat_id, idx):
        """Interim reports: info blocks added since idx -> telegram. The user
        asked for the full progress, not only the final answer. Returns the new
        block count (next snapshot). A dead network must not break the turn."""
        blocks = getattr(self, "blocks", [])
        if self.tg is None or len(blocks) <= idx:
            return len(blocks)
        # peer turn (chat_id=None): no chat context for interim reports - the
        # reply reaches the caller via the peer API, not via a whitelisted chat
        if chat_id is None and any(str(b.text or "").startswith(str(getattr(self, "peer_tag", "")))
                                    for b in blocks[idx:]):
            return len(blocks)
        for b in blocks[idx:]:
            if getattr(b, "kind", None) != "info":
                continue
            for cid in self._tg_mirror_chats(chat_id):
                try:
                    self.tg.send(cid, b.text)
                except Exception:
                    pass  # a failed notice must not break the turn
        return len(blocks)

    def turn(self, chat_id=None, done=None):
        # structured turn trace (traces table in necro.db) - one row per turn
        # + measurable tool-call metrics (quality: fails, tokens: chars, speed: ms)
        t0, tools, err = time.monotonic(), [], None
        self._turn_t0 = t0  # wall-clock start of THIS turn (agent.request reads it: socket timeout clamps to the remaining deadline)
        t_turns = self.turns  # turn counter at entry - the finally must not clobber a newer turn's state
        t_steps = None  # step count at exit (set at the break - the new turn may have reset self.step)
        tool_fails, tool_chars, tools_ms = 0, 0, 0
        tool_items = []  # (name, result, ms) per call - per-tool breakdown in the trace
        self.agent.reset_counters()
        p_steps = p_wall = p_sum = 0  # parallel tool steps (wall vs sum of per-call ms)
        from modules.core.context import tool_detail, tool_stats
        guard = StagnationGuard()  # consecutive identical tool calls -> abort the turn
        stop_ticker = threading.Event()
        mirror = self._tg_mirror_chats(chat_id)  # telegram active: busy/typing also go to all chats
        tg_seen = len(getattr(self, "blocks", []))  # interim reports: only info blocks added FROM THIS turn on
        def ticker():
            while not stop_ticker.wait(4):  # typing indicator expires after ~5s
                for cid in mirror:
                    try:
                        self.tg.typing(cid)
                    except Exception:
                        pass  # cosmetic: a dead network must not kill this thread
        if mirror:  # tg active: typing indicator while we work (tg=None -> mirror empty)
            for cid in mirror:
                self.tg.typing(cid)  # show "typing…" while we work
            supervisor.submit(ticker, "tg-typing")
        tg_milestone = 0  # progress milestone every TG_MILESTONE_EVERY steps (telegram turns only)
        self._last_turn_error = None  # abort reason for the peer reply (do_POST reads it)
        try:
            self.turns += 1
            if self.cfg.SESSION_MAX_TURNS and self.turns > self.cfg.SESSION_MAX_TURNS:  # per-session turn cap
                msg = f"max turns per session ({self.cfg.SESSION_MAX_TURNS}) reached - /new or NECRO_SESSION_MAX_TURNS"
                self.add("info", msg)
                for cid in mirror:
                    self.tg.send(cid, msg)
                return
            for i in range(self.cfg.TURN_MAX_STEPS):
                if self.step != i + 1:
                    self.step = i + 1
                    self.dirty = True  # step counter in the header must refresh
                if self.stop.is_set():
                    raise RuntimeError("aborted")
                if self._queued:  # queued prompt runs at the next step boundary
                    # (before the agent decides its next action) instead of waiting
                    # for the whole turn - the user's input gets attention earlier.
                    # The old turn only runs its finally after this (no more stop
                    # checks, no second submit); the new turn starts in a thread.
                    self._queued = False
                    t = self._queued_text
                    self._queued_text = ""
                    self.stop.clear()  # a user abort of THIS turn must not kill the new one
                    t_steps = self.step  # trace this turn's step count (the new turn resets self.step)
                    self.busy = False  # submit() must start a new turn, not re-queue
                    ev_free = getattr(self, "_free_event", None)
                    if ev_free is not None:  # early-start path also releases busy - wake the peer worker here too
                        ev_free.set()
                    if self._queued_block is not None:  # the prompt runs NOW, not "after the turn"
                        # same shape as the queued head line: marker + indented prompt body
                        self._queued_block.text = "(started early at the step boundary)\n  ↳ " + t
                        self._queued_block = None
                    supervisor.submit(self.submit, "queued-turn", t)
                    # wait until the new turn has actually started (turns incremented)
                    # so the finally guard below can tell the two turns apart.
                    # Only TURN commands increment turns - a queued command
                    # (/help, /clear, ...) never does, so waiting for it would just
                    # burn the full 5 s deadline for nothing: break immediately.
                    if self._is_turn_text(t):
                        deadline = time.monotonic() + 5
                        while self.turns <= t_turns + 1 and time.monotonic() < deadline:
                            time.sleep(0.01)
                    break  # the old turn is done - its finally must not clobber the new turn
                if self.cfg.TURN_TIMEOUT_S and time.monotonic() - t0 > self.cfg.TURN_TIMEOUT_S:  # wall-clock safety break
                    raise TimeoutError(f"turn timeout after {self.cfg.TURN_TIMEOUT_S} s (NECRO_TURN_TIMEOUT_S)")
                if self.cfg.REMOTE:  # the peer tool only exists in remote mode - don't glob
                    self.cfg.peer_refresh()  # /tmp + liveness-check siblings for a tool that is not registered
                self.agent.compact()
                # peer turn: dynamic toolset - peer tool only while hops < PEER_MAX_HOPS (cfg)
                if getattr(self, '_peer_turn', False):
                    text, calls = self.agent.stream(tools=self.cfg.peer_turn_tools(getattr(self, '_peer_hops', 1)))
                else:
                    text, calls = self.agent.stream()
                m = inference.assistant_msg(text, calls)
                self.messages.append(m)
                self._last_reply = m  # identity for the peer reply lookup (modules/io/api.py)
                if not calls:
                    self.db_sync()
                    tg_seen = self._tg_report_new(chat_id, tg_seen)  # interim reports: last sweep before the final answer
                    for cid in self._tg_mirror_chats(chat_id):  # final reply -> own chat + mirror (if tg active)
                        self.tg.send(cid, "✅ done")
                        self.tg.send(cid, text or "(no output)")
                    if not mirror and not text.strip():
                        # a turn that produced only reasoning (no content, no
                        # tool calls) ends silently in the TUI - the user sees the
                        # thinking block, then an idle prompt, and assumes it stalled.
                        # Show a marker so "done with no visible output" is visible.
                        self.add("info", "(no output - turn ended without text; "
                                         "check state before retrying)")
                    return
                tt = time.monotonic()
                results = []
                guard.new_step()  # duplicates within this batch must not count as a streak
                for c, res, ms in self.agent.run_calls(calls):  # parallel tool execution
                    tools.append(c["name"])
                    results.append(res)
                    tool_items.append((c["name"], res, ms))
                    self.messages.append({"role": "tool", "tool_call_id": c["id"], "content": res})
                    # the same call with the same result 3 distinct times = stagnation
                    dig = StagnationGuard.digest(c["name"], c.get("args"), res)
                    if guard.record(dig):
                        raise RuntimeError(f"Stagnation: '{c['name']}' 3x in a row with the same result - turn aborted")
                tf, tc = tool_stats(results)  # once per step, not twice
                tool_fails += tf
                tool_chars += tc
                tools_ms += int((time.monotonic() - tt) * 1000)
                if len(calls) > 1:  # parallel efficiency (sum of call ms vs wall time)
                    p_steps += 1
                    p_wall += int((time.monotonic() - tt) * 1000)
                    p_sum += sum(ms for _, _, ms in tool_items[-len(calls):])
                self.db_sync()
                tg_seen = self._tg_report_new(chat_id, tg_seen)  # interim reports: info blocks since the last check
                for cid in self._tg_mirror_chats(chat_id):  # milestone -> own chat + mirror (if tg active)
                    if i % self.cfg.TG_MILESTONE_EVERY == self.cfg.TG_MILESTONE_EVERY - 1:  # progress milestone
                        tg_milestone += 1
                        self.tg.send(cid, f"⏳ milestone {tg_milestone}: step {i + 1}/{self.cfg.TURN_MAX_STEPS}")
            else:  # for-else runs only when the range is exhausted - a break (queued-turn early start) must NOT warn here
                self.add("info", f"max steps ({self.cfg.TURN_MAX_STEPS}) reached", color=_warn_sgr())  # orange: limit hit, turn still ends cleanly
        except Exception as e:
            if self.stop.is_set():
                # a watchdog timeout sets stop too - tell them apart so the
                # parent (do_POST) can report "turn timeout" instead of "aborted"
                wd = getattr(self, "_watchdog_fired", None)
                err = f"turn timeout (watchdog, {wd} s)" if wd else "aborted"
            else:
                err = f"{type(e).__name__}: {e}"
            self._last_turn_error = err  # abort reason for the peer reply (do_POST)
            # watchdog timeout / user abort are soft warnings, not errors: orange.
            # A real exception stays red (like an LLM connection failure).
            wd = getattr(self, "_watchdog_fired", None) if self.stop.is_set() else None
            self.add("error", err, color=_warn_sgr() if wd is not None or self.stop.is_set() else None)
            for cid in mirror:  # a telegram user must not wait in silence after an abort
                try:
                    self.tg.send(cid, f"❌ {err}")
                except Exception:
                    pass  # a failed notice must not mask the original error
        finally:
            try:  # the trace must not break the turn (e.g. disk full)
                self.sessions.trace(ts=time.strftime("%Y-%m-%dT%H:%M:%S"), model=self.model,
                                    session=os.environ.get("NECRO_SESSION", "run"),
                                    steps=t_steps if t_steps is not None else self.step, tools=tools, error=err,
                                    tool_fails=tool_fails, tool_chars=tool_chars, tools_ms=tools_ms,
                                    tool_detail=tool_detail(tool_items),  # per-tool breakdown
                                    parallel={"steps": p_steps, "wall_ms": p_wall, "sum_ms": p_sum},
                                    prompt_tokens=self.ctx_used,
                                    completion_tokens=self.last_completion_tokens,
                                    latency_ms=int((time.monotonic() - t0) * 1000))
            except Exception as e:  # trace failure must not break the turn, but it must be visible somewhere
                log.debug("turn trace failed (%s)", type(e).__name__)
            stop_ticker.set()
            if done is not None:
                done.set()
            # a queued prompt may have started a NEW turn before this finally
            # runs - its busy/step state must not be clobbered by this one
            if self.turns == t_turns + 1:  # no newer turn started while this one was winding down
                self.busy, self.step = False, 0  # step reset (state leak: it would survive an aborted turn)
                # clear the request deadline too: a stale _turn_t0 would clamp requests
                # outside any turn to its old (expired) window
                if getattr(self, "_turn_t0", None) == t0:
                    self._turn_t0 = None
                ev_free = getattr(self, "_free_event", None)
                if ev_free is not None:  # wake _peer_worker immediately instead of its poll interval
                    ev_free.set()
            self.dirty, self.tab_hint, self.menu = True, "", None  # queued prompt: hint goes away
            if self._queued:  # queued prompt: runs right after this turn
                self._queued = False
                t = self._queued_text
                self._queued_text = ""
                supervisor.submit(self.submit, "queued-turn", t)
            if self._tg_queued is not None:  # queued telegram prompt: same
                text, chat_id, sender = self._tg_queued
                self._tg_queued = None
                supervisor.submit(self.tg_submit, "queued-tg", text, chat_id, sender)
