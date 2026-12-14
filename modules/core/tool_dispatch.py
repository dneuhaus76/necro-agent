"""Tool-call dispatch for the agent loop (core.tool_dispatch).

Extracted from core.agent so the inference loop, delegation/peer routing and
tool dispatch each live in one place. The Agent keeps a thin delegation to a
ToolDispatcher instance so its public surface (run_tool, run_calls, _run_one,
_args_of, _kind, _brief) is unchanged for necro.py and the tests.

Pure orchestration around the Agent's instance state (app, swarm, tool lists):
the tool *functions* (_tool_bash, _tool_delegate, ...) stay on the Agent because
they touch app state, swarm routing and the sub-agent loop. This module only
parses the untrusted call, routes it, and runs it as one UI tool block.

Layer rule: core never imports modules.io.api top-level. The peer tool imports
it lazily (inside _tool_peer on the Agent). Like core.agent, this module may
import io.tools and io.swarm; nothing else from io."""
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor

from modules.io import tools
from modules.io.swarm import workers as swarm_workers

# arguments a tool cannot work without (tool -> names). The model fills these,
# so a missing one is expected input, not a bug: a precise error string beats
# a KeyError that escapes and aborts the whole turn.
_TOOL_REQUIRED = {
    "bash": ("command",), "grep": ("pattern",), "recall": ("query",),
    "read_file": ("path",), "write_file": ("path", "content"),
    "edit_file": ("path", "old", "new"), "look": ("path",),
    "delegate": ("model", "task"), "consult": ("model", "question"),
    # peer: a task-less call would fire an HTTP request with empty text -
    # the guard returns a precise error string instead (same contract as delegate)
    "peer": ("task",),
}


class ToolDispatcher:
    """Route one tool call to its function, run it as a UI block, run a step.

    Holds the tool-name -> function map and the required-args table; the
    functions are bound Agent methods (they use app/swarm/sub-agent state).
    """

    def __init__(self, agent):
        self._agent = agent  # owning Agent: app, swarm, tool lists, hooks
        self._TOOL_FNS = {
            "bash": agent._tool_bash,
            "recall": agent._tool_recall,
            "grep": agent._tool_grep,
            "delegate": agent._tool_delegate,
            "consult": agent._tool_consult,
            "peer": agent._tool_peer,
            "read_file": agent._tool_read,
            "write_file": agent._tool_write,
            "edit_file": agent._tool_edit,
            "look": agent._tool_look,
        }

    @classmethod
    def _args_of(cls, c):
        """(args-dict, error) for one tool call - the untrusted boundary of the loop.

        Every field of a call comes from the model: a missing key, a dict instead
        of a JSON string, a truncated argument block. All of it returns an error
        string, so one bad call costs one tool result, never the turn."""
        if not isinstance(c, dict):
            return None, "error: malformed tool call (not an object)"
        name = c.get("name")
        if not isinstance(name, str) or not name:
            return None, "error: malformed tool call (no tool name)"
        raw = c.get("args")
        if raw is None or raw == "":
            raw = "{}"
        if isinstance(raw, dict):  # some servers deliver the parsed object
            a = raw
        elif isinstance(raw, str):
            try:
                a = json.loads(raw)
            except ValueError:
                return None, f"error: {name}: arguments are not valid JSON"
        else:
            return None, f"error: {name}: arguments must be a JSON object, got {type(raw).__name__}"
        if not isinstance(a, dict):
            return None, f"error: {name}: arguments must be a JSON object"
        for key in _TOOL_REQUIRED.get(name, ()):
            v = a.get(key)
            if v is None or (isinstance(v, str) and not v.strip()):
                return None, f"error: {name}: missing '{key}'"
        return a, None

    @staticmethod
    def _kind(c):
        """Block kind of a tool call. recall gets its own kind so the UI can render it
        like the thinking line (gutter, italic, ^t toggle) instead of a generic tool."""
        return "recall" if c["name"] == "recall" else "tool"

    @staticmethod
    def _brief(c):
        """One-line preview of a tool call for the tool block head."""
        try:
            a = json.loads(c["args"] or "{}")
        except ValueError:
            return "?"
        if not isinstance(a, dict):
            return "?"
        if c.get("name") == "read_file":
            # the range belongs in the head: several targeted reads of one file
            # must stay distinguishable (pi style 'path:28-47')
            path = a.get("path") or ""
            try:
                off = max(1, int(a.get("offset") or 1))
                lim = max(0, int(a.get("limit") or 0))
            except (ValueError, TypeError):
                return path
            if off > 1 or lim:
                path += f":{off}" + (f"-{off + lim - 1}" if lim else "")
            return path
        return a.get("command") or a.get("path") or a.get("query") or ""

    def run_tool(self, c, blk=None):
        a, err = self._args_of(c)
        if err:
            return err
        fn = self._TOOL_FNS.get(c["name"])
        if fn is None:
            return f"error: unknown tool {c['name']}"
        try:
            return fn(a, blk)  # map values are bound Agent methods
        except MemoryError:
            raise  # a tool bug must not abort the turn, but OOM is a real system failure
        except Exception as e:
            return f"error: {type(e).__name__}: {e}"

    def _run_one(self, c, blk=None):
        """Execute one tool call: tool block, live streaming (bash), truncation.
        Returns (call, result, ms) - per-tool duration for the trace breakdown."""
        if blk is None:
            blk = self._agent.app.add(self._kind(c), f"{c['name']}  {self._brief(c)}")
        t0 = time.monotonic()
        res = self.run_tool(c, blk)
        ms = int((time.monotonic() - t0) * 1000)
        if not blk.live:  # bash already streamed its output into the block
            self._agent.app.append(blk, "\n" + res)
        if len(res) > tools.CONTENT_CAP + 100:  # +100 tolerance for tool-specific markers (read_file continuation)
            half = tools.CONTENT_CAP // 2
            # hash the dropped middle into the marker: two long results that differ only in their
            # middle would otherwise truncate to identical strings, and turn.py's stagnation guard
            # counts them as "same result" - aborting a turn that is actually making progress.
            mid = hashlib.sha1(res[half:-half].encode("utf-8", "replace")).hexdigest()[:8]
            res = res[:half] + f"\n...[truncated {mid}]...\n" + res[-half:]
        return c, res, ms

    def run_calls(self, calls):
        """execute the tool calls of one step. Multiple calls run in parallel
        (ThreadPoolExecutor, max 4 workers) instead of sequentially; the results
        come back in call order so the tool messages stay aligned with the
        assistant message. Single calls stay on the calling thread (no pool overhead)."""
        if len(calls) <= 1:
            return [self._run_one(c) for c in calls]
        # blocks are created first (in call order) so the UI shows them in order;
        # only the tool execution itself runs in parallel
        blks = [self._agent.app.add(self._kind(c), f"{c['name']}  {self._brief(c)}") for c in calls]
        # more parallelism when (good) swarm models are online
        with ThreadPoolExecutor(max_workers=swarm_workers(self._agent.swarm_up, self._agent.swarm)) as ex:
            return list(ex.map(lambda p: self._run_one(p[0], p[1]), zip(calls, blks)))
