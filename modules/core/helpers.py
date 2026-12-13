"""Pure helpers for the agent loop: reply parsing, dedup slots, retry policy.
No App state - the caller passes the connection list / inflight dicts.
Extracted from agent.py so the Agent class keeps one responsibility:
orchestration of a turn (tool loop, delegation, peer routing)."""
import hashlib
import http.client
import json
import re
import threading
import time as _time_mod  # monotonic clock for the recent-dispatch guard (no agent.time patching here)

# Patch-target note for tests: retry_call() reads time and these two constants from
# THIS module at call time (via a lazy import of modules.core.agent, which re-exports
# them). Monkeypatching agent_mod.RETRY_MAX_WAIT alone has no effect - patch helpers'
# own attribute instead. The sys.modules-style indirection exists so the retry loop can
# be driven with a fake clock in tests without importing necro.py at module load time.

# recent peer dispatch memory: (peer id, task fingerprint) -> monotonic ts. Bounded;
# guards against re-dispatching the same task to the same peer after the first call
# finished (in-flight dedup alone only catches PARALLEL duplicates).
PEER_RECENT_TTL = 120.0
PEER_RECENT_MAX = 64


def _task_fingerprint(task):
    """Normalized identity of a task text: lowercase, only [a-z0-9] kept (umlauts and
    punctuation dropped), capped at 240 chars. Two renderings of the same instruction
    hash together despite small wording/format drift."""
    norm = re.sub(r"[^a-z0-9]+", "", str(task).lower())[:240]
    return hashlib.sha1(norm.encode()).hexdigest()


def _peer_recent_guard(recent, guard, pid, task):
    """Return an error string when (pid, fingerprint) was dispatched within
    PEER_RECENT_TTL; otherwise record the dispatch and return None."""
    key = (pid, _task_fingerprint(task))
    now = _time_mod.monotonic()
    with guard:
        ts = recent.get(key)
        if ts is not None and now - ts < PEER_RECENT_TTL:
            return (f"error: this task was already dispatched to peer {pid} "
                    f"{int(now - ts)}s ago - do NOT dispatch it again; wait for the result")
        recent[key] = now
        if len(recent) > PEER_RECENT_MAX:  # cap: drop the oldest entries
            for k in sorted(recent, key=recent.get)[:len(recent) - PEER_RECENT_MAX]:
                del recent[k]
    return None
RETRY_ATTEMPTS = 8  # max model requests before giving up (tests may monkeypatch this)
RETRY_MAX_WAIT = 10  # cap of exponential backoff, seconds (tests may monkeypatch this)
# max model requests inside one sub-agent (delegate) loop
DELEG_STEPS = 10
# Transient error types worth retrying. Everything else (TypeError, KeyError,
# AttributeError) is a programming error: retrying it 8x only hides the bug.
TRANSIENT_ERRS = (OSError, http.client.HTTPException, ValueError)


class ReplyError(RuntimeError):
    """The inference server sent a body without a usable message (proxy error page,
    truncated JSON, message: null). A precise string instead of a bare
    KeyError/IndexError/AttributeError/TypeError from deep inside the parse."""


def parse_reply(raw):
    """Parse a non-streaming reply body and return choices[0].message (a dict).
    Raises ReplyError with a specific reason instead of letting KeyError,
    IndexError or AttributeError escape as an opaque traceback."""
    try:
        body = json.loads(raw)
    except (ValueError, TypeError) as e:  # non-JSON (HTML error page) or no bytes at all
        raise ReplyError(f"reply is not JSON ({type(e).__name__}: {e})") from e
    choices = body.get("choices") if isinstance(body, dict) else None
    if not isinstance(choices, list) or not choices:
        raise ReplyError("reply has no 'choices' (server or proxy error)")
    msg = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(msg, dict):
        raise ReplyError("reply has no 'choices[0].message' (server or proxy error)")
    return msg


def content_of(msg):
    """Reply text of a message dict; '' for a missing/null content field (a
    reasoning-only reply is legitimate), a joined string for the newer
    list-of-parts form some OpenAI-compatible servers send."""
    c = msg.get("content") if isinstance(msg, dict) else None
    if isinstance(c, str):
        return c
    if isinstance(c, list):  # [{"type": "text", "text": "..."}] - keep the text parts only
        return "".join(p.get("text") or "" for p in c if isinstance(p, dict) and p.get("type", "text") == "text")
    return ""


def _peer_inflight_slot(inflight, guard, key):
    """Get-or-create the dedup slot for key; opportunistically prune finished
    slots so the dict stays bounded (a waiter already holds its own slot object,
    so dropping the dict entry is safe)."""
    with guard:
        if len(inflight) > 256:  # cap: drop finished (not locked) slots
            for k in [k for k, s in inflight.items() if not s["running"]]:
                del inflight[k]
        s = inflight.get(key)
        if s is None:
            s = {"cond": threading.Condition(), "running": False, "gen": 0,
                 "result": None, "error": None}
            inflight[key] = s
        return s


def _peer_call_dedup(inflight, guard, key, fn):
    """Run fn() for key; if an identical call is already in flight, wait for it
    and return its result (or re-raise its exception) instead of firing a second
    request.
    gen = generation counter: the runner bumps it when it starts (under the
    condition lock, together with running=True). A waiter captures gen at the
    moment it sees running=True and only wakes when THAT run finished
    (running back to False with the same gen). This closes the stale-result race:
    a waiter can never observe a finished 'done' from a PREVIOUS run, because
    running=True is committed atomically with the gen bump before any waiter can
    read the slot."""
    slot = _peer_inflight_slot(inflight, guard, key)
    with slot["cond"]:
        if slot["running"]:  # an identical call is in flight - wait for it
            gen = slot["gen"]
            while slot["running"] and slot["gen"] == gen:
                slot["cond"].wait(0.05)
            if slot["error"] is not None:
                raise slot["error"]
            return slot["result"], False  # waiter: the runner's result, not ours
        slot["running"] = True  # commit start atomically with the gen bump
        slot["gen"] += 1
        slot["error"] = None
    # run fn() WITHOUT holding the lock so concurrent callers can wait on it
    try:
        res = fn()
    except Exception as e:
        with slot["cond"]:
            slot["error"] = e
            slot["running"] = False
            slot["cond"].notify_all()
        raise
    with slot["cond"]:
        slot["result"] = res
        slot["running"] = False
        slot["cond"].notify_all()
    return res, True  # runner: fn() ran for THIS caller


def retry_call(fn, app, what="API"):
    """Exponential backoff (capped at RETRY_MAX_WAIT) on TRANSIENT errors only:
    connection errors and 5xx responses. Programming errors (TypeError,
    KeyError, ...) propagate immediately - retrying them hides the bug.
    A user abort (app.stop set) re-raises without retrying.
    time.time/sleep are read from the agent module at call time so tests can
    patch them (the agent module patches its own time reference).
    RETRY_MAX_WAIT/RETRY_ATTEMPTS are read from the helpers module at call
    time so tests can monkeypatch them."""
    from modules.core import (
        agent as _am,  # lazy: agent imports this module at load time
    )
    t = _am.time
    # Read constants through the agent module: tests patch them there and here.
    max_wait = getattr(_am, "RETRY_MAX_WAIT", RETRY_MAX_WAIT)
    attempts_max = getattr(_am, "RETRY_ATTEMPTS", RETRY_ATTEMPTS)
    for attempt in range(attempts_max):
        try:
            return fn()
        except Exception as e:
            if isinstance(e, TRANSIENT_ERRS) or getattr(e, "status", 0) >= 500:
                err = e  # transient: falls through to the shared backoff below
            else:
                raise  # definitive: 4xx or a programming error
        if attempt == attempts_max - 1 or app.stop.is_set():
            raise err  # the real cause, never None
        wait = min(2 ** attempt, max_wait)
        app.add("info", f"{what}: {type(err).__name__} - Retry in {wait} s (Versuch {attempt + 1}/{attempts_max}) …")
        t0 = t.time()
        while t.time() - t0 < wait:
            if app.stop.is_set():
                raise RuntimeError("aborted") from err
            t.sleep(0.1)
    raise RuntimeError(f"{what}: retry loop exhausted without a result")  # RETRY_ATTEMPTS <= 0 guard