"""Peer API: a tiny local HTTP server so sibling NECRO instances can hand full
agent turns to each other. Ephemeral port (bind 0), discovery via /tmp/necro/necro-{id}.json,
token auth from the discovery file. One-shot: the prompt runs as a normal turn in the peer's UI."""
import dataclasses
import json
import os
import queue
import secrets
import socket
import sys
import threading
import time
import weakref
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


from modules.core import supervisor
from modules.io import tools

# SSOT for the peer-turn timeout default - single definition, not a duplicate literal.
from modules.bootstrap.settings import DEFAULT_PEER_TURN_TIMEOUT_S

# own subdir so the host only needs to mount /tmp/necro (not all of /tmp)
PEER_DIR = Path(os.environ.get("NECRO_PEER_DIR", "/tmp/necro"))


def _ensure_peer_dir():
    """Create and restrict PEER_DIR. Called from PeerAPI.__init__ only: module import must have no filesystem side effect."""
    try:
        # discovery files carry tokens on a world-readable /tmp; keep the dir private
        PEER_DIR.mkdir(parents=True, exist_ok=True)
        PEER_DIR.chmod(0o700)  # not the owner (shared mount): best-effort only below
    except OSError as e:
        print(f"necro: peer-dir-chmod ({type(e).__name__}: {e})", file=sys.stderr)


_RESOLVED = False  # resolve-once guard: after the first resolution nothing re-reads settings
_CFG_INJECTED = False  # startup injected hop caps via set_peer_cfg(): explicit flag, not a value sentinel
_DEFAULT_MAX_HOPS = 1        # import-time defaults: resolve only fills values still equal to them
_PEER_TIMEOUT_CACHED = None  # cached timeout default (int), filled on first resolution


def _resolve_once():
    """Resolve peer config from the settings SSOT exactly once per process.

    Caches the timeout default and fills the hop cap (PEER_MAX_HOPS)
    unless startup already injected it via set_peer_cfg().
    Later calls are free. A direct global patch by tests always wins: after
    resolution reads use the CURRENT module globals, never a frozen copy."""
    global _RESOLVED, _CFG_INJECTED, _PEER_TIMEOUT_CACHED, PEER_MAX_HOPS
    if _RESOLVED:
        return
    try:
        from pathlib import Path as _P

        from modules.bootstrap import settings as _settings_mod
        # __file__ is api.py (in modules/io/), so parents[2] would be wrong; use the repo root next to necro.py instead
        sdir = _P(os.environ.get("NECRO_SCRIPT_DIR", str(_P(__file__).resolve().parents[3])))
        st = _settings_mod.build_settings(sdir)
    except Exception as e:  # minimal env (tests): keep the standalone default
        print(f"necro: timeout-default-fallback ({type(e).__name__}: {e})", file=sys.stderr)
        return
    finally:
        _RESOLVED = True
    if not _CFG_INJECTED and PEER_MAX_HOPS == _DEFAULT_MAX_HOPS:  # fill only while untouched; set_peer_cfg (production) always wins over settings
        PEER_MAX_HOPS = int(st.peer_max_hops)
    _PEER_TIMEOUT_CACHED = int(st.peer_turn_timeout_s)


def _peer_timeout_default():
    """Default peer-turn timeout in seconds. Resolved once (settings SSOT), then
    returned from the cache - no config re-read per call."""
    global _PEER_TIMEOUT_CACHED
    if _PEER_TIMEOUT_CACHED is None:
        _resolve_once()
    return DEFAULT_PEER_TURN_TIMEOUT_S if _PEER_TIMEOUT_CACHED is None else _PEER_TIMEOUT_CACHED


# backwards-compatible alias used by tests; live value resolved through _peer_timeout_default() at call time.
PEER_TURN_TIMEOUT_FALLBACK = DEFAULT_PEER_TURN_TIMEOUT_S
_LIVE = weakref.WeakSet()  # running instances; close_all() stops what a test forgot (tracks instances, not per-instance state)


# Per-process peer state lives in module-level containers. One instance per
# process is the intended use; tests may patch these attributes directly -
# internal code reads them at call time, so a patched value always wins.
OWN_ID = None  # own instance id; set by PeerAPI.__init__
_ALIVE_CACHE = {}  # {(ip, port): (alive, ts)} - TTL cache like peer_busy()
_PEER_BUSY = {}  # {id: (busy, ts)} - cached busy status for listing/routing
_LIST_CACHE = {"sig": None, "ts": 0.0, "out": []}  # discovery list cache
_PEER_FAILURE_SINCE = {}  # {path_str: timestamp} - first-seen failure for the grace period


def _own_id():
    """Own instance id as a module attribute (a patched value wins)."""
    return globals().get("OWN_ID")


def _claim_ttl():
    """Claim TTL; PEER_CLAIM_TTL is the single source."""
    g = globals().get("PEER_CLAIM_TTL")
    if isinstance(g, int) and not isinstance(g, bool):
        return g
    return PEER_CLAIM_TTL_DEFAULT



def token_ok(headers, token):
    """Constant-time token check. The peer API may bind 0.0.0.0, and a byte-wise
    '!=' leaks the token prefix through response timing. Bytes, so a non-ASCII
    header value cannot raise TypeError."""
    got = headers.get("X-Necro-Token") or ""
    return secrets.compare_digest(got.encode(), (token or "").encode())
_LOCAL_IP = None
def local_ip():
    """Best-effort container/host IP (for cross-container peers), cached -
    peer_instances() runs every step in remote mode, the UDP probe stays once."""
    global _LOCAL_IP
    if _LOCAL_IP is None:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(("8.8.8.8", 80))
                _LOCAL_IP = s.getsockname()[0]
            finally:
                s.close()
        except OSError:
            return "127.0.0.1"  # not cached: a transient failure must not stick
    return _LOCAL_IP
# alive TTL cache; peer_instances() runs 2-3x per step
                   # (peer_refresh + _tool_peer); an uncached blocking health check per
                   # cross-container peer (2 s timeout each) added up to ~8-24 s of
                   # latency PER STEP with 4 peers. TTL cache like peer_busy().
ALIVE_TTL = 5  # seconds - liveness is a hint, not a contract (same as PEER_BUSY_TTL)
PEER_BUSY_WAIT_MAX_S = 30.0  # hard cap for waiting on a local turn to release busy (safety net; the event normally wakes us instantly)
CACHE_MAX = 64  # bound memory: evict expired entries above this size
def _evict_expired(cache: dict, ttl: float, now: float) -> None:
    """Same bounded-memory eviction as _evict_expired_floats; values are (x, ts) tuples."""
    if len(cache) < CACHE_MAX:
        return
    for k in [k for k, (_, ts) in cache.items() if now - ts >= ttl]:
        del cache[k]
    while len(cache) >= CACHE_MAX:  # nothing expired? drop the oldest entry (bounds memory regardless of TTL)
        oldest = min(cache, key=lambda k: cache[k][1])
        del cache[oldest]
def _evict_expired_floats(cache: dict, ttl: float, now: float) -> None:
    """Same bounded-memory eviction as _evict_expired, but values are plain timestamps."""
    if len(cache) >= CACHE_MAX:  # evict BEFORE insert so the map never grows past CACHE_MAX
        for k in [k for k, ts in cache.items() if now - ts >= ttl]:
            del cache[k]
        while len(cache) >= CACHE_MAX:  # nothing expired? drop the oldest entry (bounds memory regardless of TTL)
            oldest = min(cache, key=cache.get)
            del cache[oldest]
def _http_alive(ip, port, token, timeout=2):
    """Cross-container liveness: PID namespace differs, so use the HTTP health endpoint.
    Only SUCCESS is cached for ALIVE_TTL s; a failed check is NOT cached (see below)
    so the caller's grace-period logic sees consecutive failures."""
    now = time.time()
    cache = _ALIVE_CACHE
    _evict_expired(cache, ALIVE_TTL, now)
    c = cache.get((ip, port))
    if c is not None and now - c[1] < ALIVE_TTL:
        return c[0]
    try:
        import urllib.error  # explicit: the except clause below needs it for HTTPError (urllib.request imports it too)
        import urllib.request
        req = urllib.request.Request(f"http://{ip}:{port}/api/health",
                                     headers={"X-Necro-Token": token})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status == 200:
                _ALIVE_CACHE[(ip, port)] = (True, now)
                return True
    except urllib.error.HTTPError as e:  # an HTTP answer (even non-200) means the peer process runs: alive, not down
        _ALIVE_CACHE[(ip, port)] = (True, now)
        return True
    except Exception:  # URLError/Timeout/OSError: no answer -> peer unreachable
        pass
    # a failed check is NOT cached: the caller's grace-period logic (PEER_GRACE_PERIOD)
    # must see consecutive failures, and a transient blip must not stick for ALIVE_TTL
    return False
# PEER_FAILURE_SINCE is a plain timestamp map: bounded via _evict_expired_floats, same strategy as _ALIVE_CACHE

PEER_GRACE_PERIOD = 30  # seconds of consecutive failures before hard-unlinking a cross-container peer
LIST_TTL = 1.5  # seconds - peer_instances() runs 2-3x per step (~29 ms each with
                # 4 peers); cache the discovery result while the file set is unchanged
def _list_sig():
    """Signature of the discovery dir: per file (name, size, content-hash). Any
    write, replace or unlink changes it and invalidates the cache - no stale
    peer lists, even when a rewrite keeps the same file size."""
    import hashlib
    parts = []
    for f in sorted(PEER_DIR.glob("necro-*.json")):
        try:
            data = f.read_bytes()
            parts.append((f.name, len(data), hashlib.sha1(data).hexdigest()))
        except OSError:
            pass
    return tuple(parts)
def peer_instances():
    """Running sibling NECRO instances from /tmp/necro-*.json (stale files of dead
    pids are skipped). Each entry: {id, port, token, pid, cwd}. Results are cached
    for LIST_TTL s while the file set does not change (see _LIST_CACHE)."""
    now = time.time()
    sig = _list_sig()
    c = _LIST_CACHE
    if c["sig"] == sig and now - c["ts"] < LIST_TTL:
        return list(c["out"])  # copy: callers may sort/filter, entries stay shared (read-only)
    out = _peer_instances_scan()
    c["sig"], c["ts"], c["out"] = sig, now, out
    return list(out)
def _peer_instances_scan():
    """Uncached discovery scan - the real work behind peer_instances()."""
    out = []
    my_ip = local_ip()
    for f in sorted(PEER_DIR.glob("necro-*.json")):
        try:
            d = json.loads(f.read_text())
        except (ValueError, OSError):
            # transient (the file is being written right now) or a malformed
            # entry - keep it, the next check sees the finished write; unlinking
            # here would drop a starting instance's discovery file
            continue
        peer_ip = d.get("ip", "127.0.0.1")
        if peer_ip not in ("127.0.0.1", my_ip):
            # cross-container peer - PID namespace differs, use HTTP health check.
            # A single failure is transient (network blip, slow peer) - soft-exclude
            # from the return list. Hard-unlink only after PEER_GRACE_PERIOD of
            # consecutive failures (the peer is truly gone).
            port = d.get("port")
            if port is None:
                continue  # malformed entry (no port): skip, re-check next time
            if not _http_alive(peer_ip, port, d.get("token", "")):
                key = str(f)
                now = time.time()
                since = _PEER_FAILURE_SINCE.get(key, now)
                _evict_expired_floats(_PEER_FAILURE_SINCE, PEER_GRACE_PERIOD * 2, now)  # bounded growth: values are plain timestamps, not tuples -> use the float variant; entries older than 2x grace period get dropped (same strategy as _ALIVE_CACHE)
                _PEER_FAILURE_SINCE[key] = since
                if now - since > PEER_GRACE_PERIOD:
                    try:
                        f.unlink()
                    except OSError:
                        pass
                    _PEER_FAILURE_SINCE.pop(key, None)
                continue
            else:
                _PEER_FAILURE_SINCE.pop(str(f), None)  # alive again, reset timer
        else:
            # local peer: PID liveness check (same PID namespace - confirmed death)
            pid = d.get("pid")
            if not isinstance(pid, int):
                continue  # malformed entry (no pid / wrong type): keep, re-check next time
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                try:
                    f.unlink()  # stale: process is gone
                except OSError:
                    pass
                continue
            except PermissionError:
                pass  # the pid lives but belongs to another user - keep it
        out.append(d)
    return out
def peer_health(inst, timeout=2):
    """Pre-flight check before a (potentially long) peer task - the peer must be
    reachable. (busy is still reported: the peer queues instead of rejecting.)"""
    import urllib.request
    host = inst.get("ip") or "127.0.0.1"
    try:
        req = urllib.request.Request(f"http://{host}:{inst['port']}/api/health",
                                     headers={"X-Necro-Token": inst.get("token", "")})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return bool(json.loads(r.read()).get("busy")), None
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"
PEER_BUSY_TTL = 5  # seconds - the status is a hint, not a contract
def peer_busy(inst, timeout=1):
    """Cached busy status of a peer (TTL PEER_BUSY_TTL) for the tool description
    and idle-first routing. None when unknown (never checked / check failed)."""
    now = time.time()
    _evict_expired(_PEER_BUSY, PEER_BUSY_TTL, now)
    c = _PEER_BUSY.get(inst["id"])
    if c is not None and now - c[1] < PEER_BUSY_TTL:
        return c[0]
    busy, err = peer_health(inst, timeout=timeout)
    if err is None:
        _PEER_BUSY[inst["id"]] = (busy, now)
        return busy
    if c is not None:
        _PEER_BUSY[inst["id"]] = (c[0], now)  # refresh ts on failure: stale status stays a hint for one more TTL window instead of vanishing to None mid-outage
    return c[0] if c is not None else None
# parent-child tree: claims keep the source from addressing a grandchild
# directly. When my child X calls Y, X notifies me (its parent) via /api/claim
# and I exclude Y from my peer list while Y's turn runs. Module-global (like
# OWN_ID): per-process state of THIS instance.
# PEER_CLAIM_TTL is the single TTL source: external readers and tests may patch
# it, _claim_ttl() honors a patched global first.
PEER_CLAIM_TTL_DEFAULT = 900  # s - backstop for a crashed claimer; PeerAPI.__init__ re-derives it
                      # from the peer turn timeout (+ 600) so a long peer turn does not
                      # drop its own claim mid-flight (was hard-coded 900 s < 3600 s cfg
                      # peer_turn_timeout_s -> a live claim went stale while the turn still ran)


_PEER_CLAIMS = {}  # {child_id: (claimer_id, ts)} - grandchild claims of THIS instance
_PEER_CLAIMS_LOCK = threading.Lock()  # guards _PEER_CLAIMS
PEER_CLAIM_TTL = PEER_CLAIM_TTL_DEFAULT  # compat global: default/floor value, read by external users and tests
def peer_set_claim(child_id, claimer_id, op="claim"):
    """Record (claim) or drop (release) a grandchild claim on THIS instance."""
    with _PEER_CLAIMS_LOCK:
        if op == "claim":
            _PEER_CLAIMS[child_id] = (claimer_id, time.time())
        else:
            _PEER_CLAIMS.pop(child_id, None)
def peer_excluded_ids():
    """Ids to keep out of the peer list: claimed by my children (grandchildren),
    not stale (the TTL covers a crashed claimer; dead peers drop out of the
    list via discovery anyway). Stale entries are removed here (the function is
    called on every peer call, so this is the natural cleanup point - without
    it a crashed claimer would leak its entry forever, unbounded growth)."""
    ttl = _claim_ttl()
    now = time.time()
    with _PEER_CLAIMS_LOCK:
        stale = [c for c, (_, ts) in _PEER_CLAIMS.items() if now - ts >= ttl]
        for c in stale:
            del _PEER_CLAIMS[c]
        return set(_PEER_CLAIMS)
def peer_claim(inst, child_id, op="claim", timeout=2, attempts=None):
    """Notify inst (my parent) that child_id is my child ('claim') or free again
    ('release'). Best-effort: a failed notification only weakens the topology
    hint, it never breaks the chain.

    'release' retries twice by default: a lost release holds the grandchild out
    of the peer list until PEER_CLAIM_TTL expires (>= 900 s) - far too long for
    a transient network hiccup. 'claim' stays single-shot: a failed claim only
    loses a topology hint, and a retry would delay the turn itself."""
    import urllib.request
    if attempts is None:
        attempts = 3 if op == "release" else 1
    host = inst.get("ip") or "127.0.0.1"
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(f"http://{host}:{inst['port']}/api/claim",
                                         json.dumps({"child": child_id, "op": op, "from": _own_id()}).encode(),
                                         {"Content-Type": "application/json", "X-Necro-Token": inst.get("token", "")})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if r.status == 200:
                    return True
        except Exception as e:  # best-effort op, but silence hid real failures
            print(f"necro: peer_{op} failed ({type(e).__name__}: {e})", file=sys.stderr)
        # short pause between attempts; the caller is already past its turn result
        if attempt + 1 < attempts:
            time.sleep(0.5)
    return False
def _enter_cwd(cwd):
    """chdir into the caller's dir. Returns the dir to restore, or None when the
    dir is absent (a vanished mount must not kill the turn) or already current."""
    if not cwd or cwd == os.getcwd() or not os.path.isdir(cwd):
        return None
    prev = os.getcwd()
    try:
        os.chdir(cwd)
    except OSError:
        return None
    return prev
def peer_prompt(inst, task, timeout=None, hops=1, budget_left=None):
    """one-shot peer prompt call (HTTP POST /api/prompt). Returns the result
    string or an error string - the caller (run_tool) just forwards it.
    hops: hop number of the receiving turn in the chain (1 = direct call from a
    local turn); budget_left: remaining wall-clock seconds of the whole chain
    (the receiver's watchdog is capped by it). timeout: wall time of the peer
    turn + queue wait (default: the peer's own configured peer_turn_timeout_s,
    read from its discovery file; a budget-capped caller also covers the
    receiver's queue wait, PEER_BUSY_WAIT_MAX_S)."""
    import urllib.request
    host = inst.get("ip") or "127.0.0.1"  # cross-container peers use their real IP
    if timeout is None:
        # the PEER decides how long its turn may run - its discovery file carries
        # its own configured value. The task may WAIT IN THE PEER'S QUEUE behind a
        # running turn (up to one more peer turn timeout) before it even starts, so the
        # caller timeout must cover queue + turn: without the extra turn timeout
        # the caller aborts while the peer is still running the task (double
        # execution - the dedup key is process-local and cannot catch this).
        try:
            fb = int(inst.get("peer_turn_timeout_s", _peer_timeout_default())) * 2 + 30
        except (ValueError, TypeError):
            fb = _peer_timeout_default() * 2 + 30  # malformed value in the discovery file -> settings SSOT
        # a budget-capped caller must also cover the peer's queue wait (the worker
        # waits up to PEER_BUSY_WAIT_MAX_S for a running turn): budget_left + queue
        # + 30. A smaller wait would abort the caller while the peer is still
        # running the task - the same double-execution risk the +30 below prevents.
        timeout = min(fb, budget_left + PEER_BUSY_WAIT_MAX_S + 30) if budget_left is not None else fb
    # cwd travels with the task: the peer resolves relative paths against its own
    # dir otherwise, and a silent wrong file is worse than a failed call
    body = {"task": task, "from": _own_id(), "hops": hops, "cwd": os.getcwd()}
    if budget_left is not None:
        body["budget_left"] = budget_left
    try:  # the request build is inside the try: a malformed discovery entry
        # (missing token/port) must become an error string, not a raw KeyError
        req = urllib.request.Request(f"http://{host}:{inst['port']}/api/prompt",
                                     json.dumps(body).encode(),
                                     {"Content-Type": "application/json", "X-Necro-Token": inst["token"]})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            o = json.loads(r.read())
    except Exception as e:
        return f"error: {type(e).__name__}: {e}"
    # a peer that answered with a malformed body must not surface as KeyError
    if not isinstance(o, dict) or "result" not in o:
        return f"error: peer {inst['id']} sent a malformed reply (no 'result' field)"
    return f"[peer {inst['id']}] {o['result']} ({o.get('tool_calls', 0)} tool calls)"
# config injected by necro.py via set_peer_cfg() - defaults keep the module
# importable standalone (tests patch these globals directly)
TOOLS = []
PEER_MAX_HOPS = 1


def set_peer_cfg(tools, max_hops):
    """One config point: necro.py registers the live tool list and hop cap.
    Explicit startup injection - counts as resolved so nothing re-reads settings."""
    global TOOLS, PEER_MAX_HOPS, _RESOLVED, _CFG_INJECTED
    _CFG_INJECTED = True  # lazy resolve must not overwrite the injected values
    _RESOLVED = True  # injected values win; no lazy resolve afterwards
    TOOLS = tools
    PEER_MAX_HOPS = max_hops


def peer_turn_tools(hops):
    """multi-hop: toolset of a PEER turn (hops = hop number of this turn,
    1 = direct call from a local turn). peer: only while hops < PEER_MAX_HOPS
    (the chain budget in peer_prompt caps the receiver's watchdog).
    Local turns are unchanged."""
    _resolve_once()  # free after first call: reads then use the current globals
    names = {t["function"]["name"] for t in TOOLS}
    keep = set(names) - {"peer"}
    if hops < PEER_MAX_HOPS:
        keep.add("peer")
    return [t for t in TOOLS if t["function"]["name"] in keep]
PEER_TOOL = {"type": "function", "function": {"name": "peer", "description":
                  "Delegate a full agent turn to a sibling NECRO instance on this machine "
                  "(own context, own model - it runs the task in its own UI and returns the final reply). "
                  "Use for parallel work or when the sibling has a different model. "
                  "If the peer is busy, your task is queued and runs after the current turn. "
                  "Returns an error if the peer is offline - retry later in that case. "
                  "If the reply ends with 'NEED: <question>' the peer lacked a fact - answer it and "
                  "call peer again with the same task plus your answer. Same dialog, max 3 rounds. "
                  "Instances: (none)",
                  "parameters": {"type": "object", "required": ["task"], "properties": {
                      "task": {"type": "string", "description": "Self-contained task description"},
                      "instance": {"type": "string",
                                   "description": "Sibling instance id (default: first available)"}}}}}
_peer_refresh_sig = None  # last built peer tool description (change guard, see peer_refresh)
_peer_refresh_at = 0.0  # monotonic ts of the last discovery scan (TTL guard)
PEER_REFRESH_TTL_S = 2.0  # min seconds between two discovery scans (glob + HTTP health)
def peer_refresh():
    """Refresh the peer tool description with the current sibling instances (discovery files).
    Each instance shows its busy status (cached, 5 s TTL) - idle peers are
    preferred for routing (see Agent._tool_peer). Grandchildren (claimed
    by my children) stay out of the list - parent-child routing only.
    Two guards: (1) a scan runs at most every PEER_REFRESH_TTL_S seconds,
    (2) the description is only rebuilt when the instance set / busy states
    actually changed. Without (1) every agent step paid glob + per-peer HTTP
    health even when nothing moved."""
    global _peer_refresh_sig, _peer_refresh_at
    now = time.monotonic()
    if now - _peer_refresh_at < PEER_REFRESH_TTL_S:
        return  # too fresh: the cached description still stands
    _peer_refresh_at = now
    ps = []
    try:
        excl = peer_excluded_ids()
        oid = _own_id()
        ps = [x for x in peer_instances()  # not myself (PID is not unique across containers)
              if x["id"] != oid and x["id"] not in excl]
    except Exception as e:
        print(f"necro: peer discovery failed: {type(e).__name__}: {e}", file=sys.stderr)
    def _line(p):
        b = peer_busy(p)  # True/False/None (unknown, 5 s TTL cache in api.py)
        state = "busy" if b else "idle" if b is False else "status unknown"
        # model/url/tools are optional (older instances do not publish them)
        who = f", {p['model']} @ {p.get('url') or '?'}" if p.get("model") else ""
        # capability beats guessing: the caller sees what the peer can actually run
        cap = f", tools: {','.join(p['tools'])}" if p.get("tools") else ""
        return f"{p['id']} (pid {p['pid']}, {p['cwd']}, {state}{who}{cap})"
    desc = PEER_TOOL["function"]["description"].rsplit("Instances: ", 1)[0] + \
        ("Instances: " + "; ".join(_line(p) for p in ps) if ps
         else "Instances: (none - no sibling NECRO running)")
    # rebuild the description only when it actually changed (instance set or a
    # busy-state flip) - peer_busy() itself is TTL-cached (5 s), so this guard
    # mainly saves the string rebuild + dict write on every unchanged step
    if desc == _peer_refresh_sig:
        return
    _peer_refresh_sig = desc
    PEER_TOOL["function"]["description"] = desc
def peer_status_loop(app):
    """Delayed peer status for the Peer-API line (like the model probe in
    the header): first check after 3 s, then every 30 s; the line is green (ACCENT)
    while a peer is online, neutral (MUTED) otherwise. Redraws only on state change.
    The block is read from app on every iteration - /clear//new replaces it.
    Ends ONLY at app quit (app.quit): app.stop is the per-turn abort flag (set by
    Esc/^c, cleared again at turn start) and must never kill this loop for good."""
    from modules.ui.render import ACCENT, MUTED

    def _stopped():
        return bool(getattr(app, "quit", False))  # tests build an app without quit: stays alive

    last, last_blk = None, None
    time.sleep(3)  # first check after 3 s
    while not _stopped():  # stop with the app: no polling after shutdown
        try:
            oid = _own_id()
            ps = [x for x in peer_instances() if x["id"] != oid]
        except Exception:
            ps = []
        state = tuple(sorted(x["id"] for x in ps))
        blk = getattr(app, "peer_blk", None)
        if blk is not None and (state != last or blk is not last_blk):
            # color change (peer online/offline) OR a fresh block after /clear//new
            last, last_blk = state, blk
            with app.lock:
                blk.color = ACCENT if state else MUTED
            app.dirty = True
        for _ in range(60):  # 30 s in 0.5 s slices: react fast to stop
            if _stopped():
                return
            time.sleep(0.5)


class PeerAPI:
    def __init__(self, app, host="127.0.0.1", port=0, peer_turn_timeout=None,
                 model=None, url=None, tools_list=None):
        """host/port configurable: Docker needs 0.0.0.0 + a fixed, exposed port.
        peer_turn_timeout (s): max wall time of a peer turn (watchdog + HTTP waits).
        model/url/tools_list: published in the discovery file so a caller sees which
        model a sibling runs and what it can do (None = omit, older instances do not
        have the fields)."""
        self.model, self.url = model, url
        # tool names, not schemas: the caller routes by capability, not by signature
        self.tools_list = list(tools_list or [])
        self.app = app
        _ensure_peer_dir()  # import stays side-effect free; the instance owns directory creation
        self.peer_turn_timeout = _peer_timeout_default() if peer_turn_timeout is None else peer_turn_timeout
        # claim backstop must outlive the longest peer turn (peer_turn_timeout) + queue wait,
        # else a live claim goes stale mid-flight. The floor comes from PEER_CLAIM_TTL_DEFAULT
        # so short turns cannot shrink it below the default. One instance per process: the
        # global is the single storage.
        self.peer_claim_ttl = max(PEER_CLAIM_TTL_DEFAULT, self.peer_turn_timeout + 600)
        self.id = os.urandom(4).hex()
        global OWN_ID, PEER_CLAIM_TTL
        OWN_ID = self.id
        PEER_CLAIM_TTL = self.peer_claim_ttl  # single TTL source for _claim_ttl() and external readers
        self.token = os.urandom(12).hex()
        self._stop = threading.Event()  # close(): lets the worker thread end
        self.host = host
        self.bind_error = None
        try:
            srv = ThreadingHTTPServer((host, port), _make_handler(self))
        except OSError as e:
            # EADDRNOTAVAIL: IP is not a local interface -> bind 0.0.0.0;
            # EADDRINUSE: port taken -> keep host, ephemeral port.
            # Either way a bad peer config must not kill startup.
            self.bind_error = f"{host}:{port} -> {e.strerror}"
            fb_host = "0.0.0.0" if e.errno == getattr(socket, "EADDRNOTAVAIL", 99) else host
            self.host = fb_host
            srv = ThreadingHTTPServer((fb_host, 0), _make_handler(self))
        self.port = srv.server_address[1]
        self._srv = srv  # kept for a deterministic shutdown in tests
        # incoming peer turns queue and run one after another: a second POST waits
        # here instead of getting a 409 the sender would have to retry itself
        app._peer_queue = queue.Queue()
        _LIVE.add(self)
        supervisor.submit(self._peer_worker, "peer-worker")
        self.path = PEER_DIR / f"necro-{self.id}.json"
        self.announce()
        # 0.05 s poll: a shutdown() (test teardown, /quit) must not wait the 0.5 s
        # serve_forever default - the accept loop is otherwise idle either way
        supervisor.submit(srv.serve_forever, "peer-http", poll_interval=0.05)
    def announce(self, model=None, url=""):
        """(Re)write the discovery file. model/url are optional in the FILE (older
        instances lack them, readers must tolerate that); announce(model=...) refreshes
        them after a /model switch so a parent never sees a stale model name."""
        if model is not None:
            self.model = model
        if url:
            self.url = url
        d = {"id": self.id, "host": self.host,
             "ip": local_ip() if self.host in ("0.0.0.0", "::") else "127.0.0.1",
             "port": self.port, "token": self.token,
             "peer_turn_timeout_s": self.peer_turn_timeout,
             "pid": os.getpid(), "cwd": os.getcwd()}
        if self.model:
            d["model"] = self.model
        if self.url:
            d["url"] = self.url
        if self.tools_list:  # a peer may install tools itself - capability must be visible
            d["tools"] = self.tools_list
        # 0600: the discovery file carries the peer token, /tmp is shared
        tools.atomic_write(self.path, json.dumps(d), mode=0o600)

    def _peer_worker(self):
        """Drain the incoming peer-turn queue - one turn at a time, in order."""
        while not self._stop.is_set():
            try:  # timeout, so close() is noticed instead of waiting for the next peer turn
                msg, frm, ev, hops, budget_left, cwd = self.app._peer_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            task = msg["content"]
            # a LOCAL turn may have started after the previous peer turn ended -
            # wait for it before starting this one, otherwise two turns would
            # run at once and race on app.messages. The worker is the sole
            # consumer of the queue, so items are naturally processed one at a
            # time; no qsize() check needed (that would deadlock with 2+ items).
            deadline = time.monotonic() + PEER_BUSY_WAIT_MAX_S
            while getattr(self.app, "busy", False):
                ev_free = getattr(self.app, "_free_event", None)
                if ev_free is not None:  # event path: wake up as soon as the turn releases busy (instant reaction); timeout keeps a lost notification bounded
                    ev_free.wait(min(0.2, max(0.01, deadline - time.monotonic())))
                else:  # plain-attribute app in tests: keep polling so old fakes still work
                    time.sleep(0.2)
                if time.monotonic() > deadline:  # hard cap: a hung turn must not block the queue forever; its watchdog releases busy and wakes us anyway
                    break
            # the task string carries the sibling context (includes [OWN_ID]).
            # peer_tag is the first token on line 1 for UI detection.
            self.app.add("user", f"{self.app.peer_tag} {task}")
            self.app.db_sync()
            self.app.stop.clear()
            # peer turn - toolset is built by App.turn from hops (peer tool only
            # while hops < limit)
            self.app._peer_turn = True
            self.app._peer_hops = hops  # hop number of THIS turn in the chain (1 = direct)
            self.app._peer_from = frm  # sender id - bounce filter (no call back to the caller)
            self.app.busy = True  # visible to health + queues local turns; turn()'s finally releases it
            # a hung turn must not hold busy forever - the watchdog aborts it
            # (stop is checked in the stream loop and between steps), which releases busy
            # a chain budget caps the watchdog - the whole chain shares one
            # wall-clock budget, not one full peer_turn_timeout per hop. The budget
            # and its start time are stored on the app so a peer call made DURING
            # this turn can pass the remaining time to the next hop.
            tmo = self.peer_turn_timeout
            if budget_left is not None:
                try:
                    # floor 0.2 s (not 1 s) so sub-second chain budgets still cap
                    # the watchdog; float (not int) keeps fractional budgets precise
                    tmo = min(tmo, max(0.2, float(budget_left)))
                except (ValueError, TypeError):
                    pass  # malformed budget in the body - fall back to the own timeout
            self.app._chain_t0 = time.monotonic()
            self.app._chain_budget = tmo
            # the watchdog marks itself so turn()'s except-block can tell a
            # timeout apart from a user abort (both set stop) - the parent then
            # gets "turn timeout (watchdog, N s)" instead of a bare "aborted"
            self.app._watchdog_fired = None
            def _wd_fire(_tmo=tmo):  # bind loop variable: timer may fire after the loop
                self.app._watchdog_fired = _tmo
                self.app.stop.set()
            watchdog = threading.Timer(tmo, _wd_fire)
            watchdog.start()
            prev_cwd = _enter_cwd(cwd)  # relative paths must mean the caller's dir
            try:
                self.app.turn(done=ev)
            finally:
                if prev_cwd:
                    try:
                        os.chdir(prev_cwd)
                    except OSError:
                        pass
                    self.app._note_cwd()  # the system prompt names the working dir
                ev.set()  # a turn that raised must not leave the HTTP handler waiting forever
                watchdog.cancel()
                self.app._peer_turn = False  # reset for the next local/peer turn
                self.app._peer_hops = 0
                self.app._peer_from = None
    def close(self):
        """Stop the API: discovery file, accept loop, socket and worker thread.
        Idempotent. A close() that only unlinked the file left the port open and
        two threads running - a test suite that builds many PeerAPI objects piled
        up ~80 threads and starved the CPU of the whole container."""
        _LIVE.discard(self)
        try:
            self.path.unlink()
        except OSError:
            pass
        self._stop.set()
        try:
            self._srv.shutdown()
            self._srv.server_close()
        except Exception:
            pass  # already closed: close() must never raise in a shutdown path


def close_all():
    """Close every live PeerAPI (test teardown; /quit uses its own instance)."""
    for api in list(_LIVE):
        api.close()
def _make_handler(api):
    class H(BaseHTTPRequestHandler):
        timeout = api.peer_turn_timeout + PEER_BUSY_WAIT_MAX_S + 30  # queue wait (worker
                                         # waits up to PEER_BUSY_WAIT_MAX_S) + turn (watchdog
                                         # caps it at peer_turn_timeout) + 30 s slack: the
                                         # socket must outlive ev.wait(), else a response
                                         # write can fail in the worst-case timing
        def log_message(self, *a):
            pass
        def _ok(self, code, obj):
            b = json.dumps(obj).encode()
            try:
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            except (BrokenPipeError, ConnectionResetError):
                pass  # client went away: the handler thread must not die
        def do_GET(self):
            if self.path == "/api/health":
                # token-checked like every other endpoint: with peer_host=0.0.0.0
                # an unauthenticated health endpoint leaks id + busy state to the LAN
                if not token_ok(self.headers, api.token):
                    return self._ok(401, {"error": "bad token"})
                self._ok(200, {"id": api.id, "busy": api.app.busy})
            else:
                self._ok(404, {"error": "not found"})
        def do_POST(self):
            if not token_ok(self.headers, api.token):
                return self._ok(401, {"error": "bad token"})
            if self.path == "/api/claim":  # parent-child topology hint (best-effort)
                try:
                    n = min(int(self.headers.get("Content-Length", 0)), 1_000_000)  # cap: no memory exhaustion
                    d = json.loads(self.rfile.read(n))
                    if not isinstance(d, dict):
                        return self._ok(400, {"error": "body must be a JSON object"})
                    child = str(d.get("child", ""))
                    if child:
                        peer_set_claim(child, d.get("from") or "?", d.get("op", "claim"))
                except ValueError:
                    return self._ok(400, {"error": "invalid JSON"})
                return self._ok(200, {"ok": True})
            if self.path != "/api/prompt":
                return self._ok(404, {"error": "not found"})
            try:
                n = min(int(self.headers.get("Content-Length", 0)), 1_000_000)  # cap: no memory exhaustion
                d = json.loads(self.rfile.read(n))
                if not isinstance(d, dict):
                    return self._ok(400, {"error": "body must be a JSON object"})
                task = d.get("task", "")
                frm = d.get("from") or "?"  # sender's id (own id would be a lie)
                hops = d.get("hops", 1)  # hop number of the receiving turn
                if not isinstance(hops, int) or isinstance(hops, bool):
                    return self._ok(400, {"error": "hops must be an integer"})
                budget_left = d.get("budget_left")  # remaining chain wall-clock; absent/None is valid (direct call from a local turn)
                if budget_left is not None and (not isinstance(budget_left, (int, float)) or isinstance(budget_left, bool)):
                    return self._ok(400, {"error": "budget_left must be a number"})
                cwd = d.get("cwd") or ""  # caller dir - relative paths must mean the same thing
            except ValueError:
                return self._ok(400, {"error": "invalid JSON"})
            app = api.app
            with app.lock:
                # identity, not index (see below); the list keeps the old dicts
                # alive so their ids cannot be recycled by GC into new messages
                before_msgs = list(app.messages)
                before = {id(m) for m in before_msgs}
                # tool-call ids of the OLD context - trim_tool_results() (compact)
                # swaps dicts of oversized tool messages mid-turn, so id(m) is not a
                # stable identity for them; tool_call_id is (it comes from the model)
                before_tci = {m.get("tool_call_id") for m in before_msgs if m.get("role") == "tool"}
                msg = {"role": "user", "content": task}
                app.messages.append(msg)
                app.scroll = 0
            # enqueue instead of 409 - the worker thread runs the turn after
            # the current one (local or peer) finishes; the POST blocks until then.
            # The message dict is passed by reference: a queued turn's user message
            # must already be in the context when ITS turn runs (not the next one's).
            ev = threading.Event()
            app._peer_queue.put((msg, frm, ev, hops, budget_left, cwd))
            # queue wait (worker waits up to PEER_BUSY_WAIT_MAX_S for a running
            # turn) + turn (watchdog caps it at peer_turn_timeout) + 30 s slack:
            # a wait shorter than that reports "(no output)" while the turn still
            # runs - the caller may then retry and the task runs twice
            ev.wait(timeout=api.peer_turn_timeout + PEER_BUSY_WAIT_MAX_S + 30)
            # only messages of THIS turn - a turn that ended without a new assistant
            # reply (error/abort/timeout) must return '(no output)', not a stale reply
            # from an earlier conversation. matched by IDENTITY, not by index -
            # compact() may replace/shrink app.messages mid-turn, which would make the
            # old messages[before:] slice empty (reply lost -> '(no output)') or wrong.
            _ = before_msgs  # keep alive until both lookups below are done
            # identity of the assistant message appended by THIS turn (set in the
            # turn loop); decoupled from the tail-invariant (compact() keep-window)
            # and from CPython id()/GC semantics of a reverse-scan.
            last = getattr(app, "_last_reply", None)
            text = (last.get("content") or "") if last and id(last) not in before else ""
            ntools = sum(1 for m in app.messages if m["role"] == "tool" and m.get("tool_call_id") not in before_tci)
            if text:
                result = text
            else:
                # no reply this turn. Distinguish a clean reasoning-only end
                # from an abort so the parent can act (timeout -> raise budget /
                # shorten task; stagnation -> reword; error -> retry). _last_turn_error
                # is reset at the start of every turn, so it reflects THIS turn.
                terr = getattr(app, "_last_turn_error", None)
                if terr:
                    result = f"(aborted: {terr})"
                elif ntools:
                    # work was done this turn, but the last stream ended with
                    # reasoning only - say so, don't pretend nothing happened
                    result = (f"(no final text after {ntools} tool call(s) - "
                              f"work was done, no summary given)")
                else:
                    result = "(no output)"
            self._ok(200, {"result": result, "tool_calls": ntools})
    return H
