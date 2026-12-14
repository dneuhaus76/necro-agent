#!/usr/bin/env python3
"""NECRO - minimal terminal agent harness (Python 3 stdlib only, Debian 13)."""
import codecs
import functools
import json
import os
import re
import select
import signal
import socket
import sys
import termios
import threading
import time
import tty
from pathlib import Path
from types import SimpleNamespace

_SCRIPT_DIR = Path(__file__).resolve().parent
from modules.bootstrap.config import (
    cap as _cap,
)
from modules.bootstrap.config import (
    cap_key as _cap_key,
)
from modules.bootstrap.config import (
    db_path,
    num,
)
from modules.bootstrap.config import (
    flag_setting as _flag_setting,
)
from modules.bootstrap.config import (
    int_setting as _int_setting,
)
from modules.bootstrap.config import (
    load_cfg as _load_cfg,
)
from modules.bootstrap.config import (
    read_version as _read_version_file,
)
from modules.bootstrap.settings import build_settings as _build_settings

VERSION = _read_version_file(_SCRIPT_DIR)  # format: MAJOR.MINOR.PATCH (PATCH 3-stellig, 0-gepaddet)
CFG_PATH, CFG = _load_cfg(_SCRIPT_DIR)


def _int(env, cfg_key, default):
    """Int setting from this process's CFG (tests patch the dict in place)."""
    return _int_setting(env, cfg_key, default, CFG)


def _flag(env, cfg_key, default):
    """Bool setting from this process's CFG (tests patch the dict in place)."""
    return _flag_setting(env, cfg_key, default, CFG)
# config validation - warn at startup: a typo in 'base_url' silently falls back
# to the default, and the wrong server is hard to debug
from modules.core import supervisor  # named, tracked background threads (one point)
from modules.core.config import validate as cfg_validate

try:  # a raising validator must not kill startup: warn and continue with defaults
    for _issue in cfg_validate(CFG):
        print(f"necro: config: {_issue}", file=sys.stderr)
except Exception as e:
    print(f"necro: config validation failed: {type(e).__name__}: {e}", file=sys.stderr)

_SETTINGS = _build_settings(_SCRIPT_DIR)
BASE_URL = _SETTINGS.base_url
MODEL = _SETTINGS.model
TURN_MAX_STEPS = _SETTINGS.turn_max_steps  # model requests per turn
TG_MILESTONE_EVERY = 20  # SSOT (not a cfg key): one telegram progress message every N steps
# safety breaks for unattended operation (self-loop without user intervention):
# per-turn wall-clock timeout and a per-session turn cap. 0 = off.
TURN_TIMEOUT_S = _SETTINGS.turn_timeout_s  # s per turn
SESSION_MAX_TURNS = _SETTINGS.session_max_turns  # turns per session
CTX_FALLBACK = _SETTINGS.ctx_fallback  # fallback; real size from inference server
# per-model context cap: on a weak server the real limit is prefill time, not the
# window. cfg 'ctx_models' = {model: tokens}; keys starting with '_' are comments.
CTX_MODELS = _SETTINGS.ctx_models
CTX_CATCH_ALL = "*"  # ctx_models key for every model without a specific entry
def ctx_cap_key(model):
    """The 'ctx_models' key that applies to 'model', or None (exact match, then
    longest prefix, then catch-all '*'). Reads the module global CTX_MODELS so
    tests can patch it."""
    return _cap_key(model, CTX_MODELS)
def ctx_cap(model, ctx):
    """Context window for 'model': cfg cap when one matches, else server value.
    Reads the module global CTX_MODELS so tests can patch it."""
    return _cap(model, CTX_MODELS, ctx)
# Peer-API: bind address + port (Docker: host 0.0.0.0 + fixed port); 0 = ephemeral
PEER_HOST = _SETTINGS.peer_host
PEER_PORT = _SETTINGS.peer_port
# max wall time of a peer turn (watchdog + HTTP waits)
PEER_TURN_TIMEOUT_S = _SETTINGS.peer_turn_timeout_s
# multi-hop: max peer hops in one chain (hops=1 = direct call; 2+ = parent-child chains)
PEER_MAX_HOPS = _SETTINGS.peer_max_hops
# per-step socket timeout - a hung stream must not block the whole turn
STEP_TIMEOUT_S = _SETTINGS.step_timeout_s
# remote default - remote (cfg swarm + peer-API) OFF; startup parameter, env wins over cfg
REMOTE = _SETTINGS.remote
# PEER_API: own switch for the Peer-API/peer tool. REMOTE stays the master switch.
PEER_API = _SETTINGS.peer_api
# swarm delegation inside peer turns - default OFF (bounded consult stays available).
PEER_TURN_SUBAGENTS = _SETTINGS.peer_turn_subagents
# delegate/consult inside sub-agents - default OFF (no unbounded recursion / cost explosion)
SUBAGENT_DELEGATE = _SETTINGS.subagent_delegate
SUBAGENT_MAX_DEPTH = _SETTINGS.subagent_max_depth
# "think less" per request - when reasoning is OFF, cap the output tokens. 0 = off.
MAX_OUTPUT_TOKENS = _SETTINGS.max_output_tokens
REMOTE_CFG = _SETTINGS.remote_cfg  # swarm resolution uses the original value (PEER_API adds no swarm)
# Telegram command vocabulary (one module: list, /help text, typo check)
from modules.ui.telegram_dispatch import (
    TG_COMMAND_SPECS,
    TG_COMMANDS,
    TG_INSTANT_CMDS,
    TG_KNOWN,
    tg_command,
)

# chat whitelist (env NECRO_TELEGRAM_CHATS or cfg 'telegram_chats', comma-separated
# ids; empty = nobody, deny-all) so strangers cannot spend tokens - SSOT for tg_submit + greeting
TG_CHATS = [c for c in (os.environ.get("NECRO_TELEGRAM_CHATS") or CFG.get("telegram_chats") or "").replace(" ", "").split(",") if c]
# the TUI key + command reference (shown by /help in the prompt)
HELP_TUI = (
    "Keys:\n"
    "  ^t thinking · ^o tools · ^x edits\n"
    "  ↑/↓ history (menu open: pick entry) · PgUp/PgDn scroll · Alt+Enter newline\n"
    "  TAB complete (/commands, files) · Enter/TAB pick menu entry · @ pick a skill · Esc abort / close menu · ^c clear (idle) / abort (busy)\n"
    "Commands:\n"
    "  /help            - this reference\n"
    "  /model [name]    - model details / switch model\n"
    "  /compact         - shrink the context (summarise the old part)\n"
    "  /tree [n]      - go back in the history (menu: Enter branch, d delete line)\n"
    "  /status          - context/token usage (real or labelled estimate)\n"
    "  /tg_menu_update  - push the Telegram command menu\n"
    "  /tg_menu_remove  - clear the Telegram command menu\n"
    "  /cd <dir>        - change working directory\n"
    "  /new|/clear      - new session (reset context)\n"
    "  /review /test /plan - prompt templates\n"
    "  /quit            - quit NECRO\n"
    "  <Text>           - normal prompt (starts a turn)"
)
# SSOT for TAB completion: the slash commands the TUI accepts. Keep in sync with
# _is_turn_text/submit dispatch below; keys.py reads this list, not its own copy.
SLASH_CMDS = ("/help", "/status", "/quit", "/clear", "/new", "/model", "/cd",
              "/review", "/test", "/plan", "/tree", "/compact",
              "/tg_menu_update", "/tg_menu_remove")
# swarm: list of {url, model} agents the main model can delegate tasks to (model name is the identifier).
# OFF by default - active via NECRO_SWARM ("model=url;model=url", empty = off) or REMOTE (cfg list).
# pure logic in modules/io/swarm.py (parameterized, unit-testable); globals stay here.
from modules.io.swarm import agents_str as swarm_agents_str
from modules.io.swarm import check_loop as swarm_check_loop
from modules.io.swarm import resolve as swarm_resolve

SWARM = swarm_resolve(CFG, os.environ.get("NECRO_SWARM"), REMOTE_CFG, BASE_URL, MODEL)
# RULES = behavioural rules shared by the main prompt and every worker prompt (SSOT);
# skills_hint = the skills index line. Both belong in the MAIN prompt too - a hint
# only the worker gets is a dead feature for a project without NECRO.md.
# central palette - apply cfg 'colors' overrides at startup (rebuilds the SGR constants),
# then bind the color names (imported AFTER set_palette so they reflect the overrides).
from modules.core import palette as _palette
from modules.ui import render as _render
from modules.ui.subagent import RULES, skill_index, skills_hint

_render.set_palette(_palette.resolve(CFG.get("colors")))
# standard marker: user input + input prompt
MARK_USER = "›"
# fallback marker for everything non-user (unknown tool heads)
MARK_TOOL = "▸"
# tool emojis - cfg 'tool_emoji' {tool: emoji} overrides the defaults
TOOL_EMOJI = dict(_palette.EMOJI)
if isinstance(CFG.get("tool_emoji"), dict):
    TOOL_EMOJI.update({k: v for k, v in CFG["tool_emoji"].items() if isinstance(v, str)})
PEER_TAG = TOOL_EMOJI["peer"]  # peer-line prefix (detection + Peer-API); default via SSOT (palette.EMOJI), cfg 'tool_emoji' overrides
QUEUED_TAG = TOOL_EMOJI["queued"] + " queued"  # queued-prompt head line (detection + render; view.py paints it MUTED)
from modules.ui.render import ACCENT, MUTED, TELEGRAM

# DB lives in data/ (WAL mode creates -wal/-shm side files that would clutter the project root)
DB_PATH = db_path()  # SSOT: modules.bootstrap.config.db_path() owns the default expression
# inference-server probes extracted to modules/core/probe.py (pure functions of base+model)
from modules.core import agent as agent_mod  # agent loop (inference + tool execution)
from modules.core import inference, probe, providers
from modules.core.context import branch_to, user_points  # /tree context surgery
from modules.core.templates import TEMPLATES  # /review /test /plan
from modules.core.templates import expand as template_expand
from modules.io.tools import CONTENT_CAP  # SSOT: MD context load cap

# cfg 'reasoning': true/false = explicit level (sent to the server as the 'thinking' bool);
# absent = auto-detect from the inference server. REASONING is the request-level toggle;
# app.reasoning_effort is the server-reported effort string for display (a different
# concern, so the two are kept separate). Resolved in the background (non-blocking
# startup): fallback values are used until the probe results arrive; the App instance
# is notified to redraw.
# explicit provider name (cfg 'provider' / env NECRO_PROVIDER) - the direct way to
# name a runner whose hostname gives no hint (local IPs, e.g. BigMoeOnEdge); swarm
# agents carry their own cfg 'swarm' entry 'provider'. None = hostname decides.
PROVIDER_NAME = providers.provider_name(CFG)
_cfg_reason = CFG.get("reasoning")
REASONING = _cfg_reason if isinstance(_cfg_reason, bool) else False  # startup default; live value on the App
def _resolve_model_info(app):
    """Model probe (background): fills app.ctx / app.reasoning_effort / app.model_info
    and marks the UI dirty when the results arrive."""
    def on_done(info, think):
        # the cfg cap wins over the server window: a slow server's real limit is prefill time
        app.set_ctx(info["ctx"])  # cfg cap wins, and the active key is remembered
        app.reasoning_effort, app.model_info = info["effort"], info
        app.ctx_raw = info["ctx"]  # keep the uncapped server value for later /model switches
        app.model_info["ctx"] = app.ctx  # /model shows the effective window, not the raw server value
        if not isinstance(_cfg_reason, bool):
            app.reasoning = think
        app.dirty = True
    probe.resolve(_cfg_reason, BASE_URL, app.model, app.ctx, on_done,
                  token=inference.token_for(BASE_URL, CFG.get("auth")),  # optional per-server token
                  name=PROVIDER_NAME)
# swarm availability: background check every 30 s (GET /models, 3 s timeout); the header
# shows on/off per agent so an offline swarm is visible before a delegate call fails.
# mutable on purpose (filled by the background check, read by view + agent):
# the shared dict is the live source, so it is not a CONSTANT.
_SWARM_UP = {}  # live availability dict: mutated by the background check, read by view + agent


SWARM_STOP = threading.Event()  # set at shutdown so the swarm check loop can end


def _swarm_check(app):
    """Swarm availability loop (background): marks the UI dirty on status changes
    and refreshes the delegate/consult tool descriptions so the model sees the
    live status in the tool list. Ends when SWARM_STOP is set at shutdown."""
    def on_change(up):
        _SWARM_UP.clear()
        _SWARM_UP.update(up)
        app.dirty = True
        swarm_tool_refresh()
    swarm_check_loop(SWARM, on_change, stop_event=SWARM_STOP)
def start_background(app):
    """Daemon threads (model probe, swarm availability) - started in main(),
    not at import time, so importing necro has no side effects."""
    supervisor.submit(_resolve_model_info, "model-probe", app)
    if SWARM:
        supervisor.submit(_swarm_check, "swarm-check", app)
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
CURSOR_UNDERLINE = b"\x1b[4 q"  # DECSCUSR steady underline '_' (non-blinking) instead of the default block
CURSOR_DEFAULT = b"\x1b[0 q"  # restore the terminal's default cursor shape on exit
def _load_md(filename):
    """Nearest file (cwd, then script dir); name may use ~ or $VAR; (None, "") if absent."""
    name = os.path.expandvars(os.path.expanduser(filename))
    for d in (Path.cwd(), Path(__file__).resolve().parent):
        p = d / name  # an absolute name overrides d, so both dirs hit the same file
        if p.is_file():
            t = os.path.expandvars(p.read_text(errors="replace").strip())
            return str(p), (t[:CONTENT_CAP] + "\n…[truncated]") if len(t) > CONTENT_CAP else t
    return None, ""
# Context files: AGENTS.md first, then NECRO.md. Both are loaded and concatenated
# in that order (no recursive search - only cwd and script dir are checked).
AGENTS_MD_PATH, AGENTS_MD = _load_md("AGENTS.md")
NECRO_MD_PATH, NECRO_MD = _load_md("NECRO.md")
CONTEXT_MD_PATHS = [p for p in (AGENTS_MD_PATH, NECRO_MD_PATH) if p]
CONTEXT_MD = "\n\n".join(t for t in (AGENTS_MD, NECRO_MD) if t)
# pi-style behavioural rules (RULES, modules/ui/subagent.py) steer every model -
# main and worker - into proven tool usage (search with grep not cat; small unique
# edit anchors; offset/limit for large reads). One SSOT: a rule the worker does
# not see is not enforced where the editing happens.
# STATIC on purpose: no cwd, no date, no tool list. A system prefix that changes
# per import kills the server prefix cache, and the module scope cannot know the
# cwd after /cd or the tool set after the SWARM/REMOTE toggles. Those session
# facts are injected once by system_prompt() at App start (see App.__init__).
SYSTEM = "You are NECRO, a minimal agent in a terminal. " + RULES
if _skills := skills_hint():  # static per install -> belongs in the cacheable prefix
    SYSTEM += " " + _skills
if CONTEXT_MD:
    SYSTEM += f"\n\nProject instructions ({', '.join(CONTEXT_MD_PATHS)}):\n{CONTEXT_MD}"
def system_prompt():
    """SYSTEM (static rules) + the session facts: cwd, date, live tool names.
    Called at App start and after /cd or /clear so the prompt never states a
    stale working dir, a stale date or a tool that is not wired. The facts sit
    at the END of the prefix (cheap to re-send, the rule block stays cacheable)."""
    names = ", ".join(t["function"]["name"] for t in TOOLS)
    return (f"{SYSTEM}\nWorking dir: {os.getcwd()}. Today: {time.strftime('%Y-%m-%d')}. "
            f"Tools: {names}. Prefer these over guessing paths. "
            f"If you need the exact time, run `date +%F`.")
from modules.io.tools import (  # SSOT: bash timeout, output cap, grep match cap
    BASH_TIMEOUT,
    EDIT_MAX_BYTES,
    GREP_MAX_COUNT,
    LOOK_MAX_BYTES,  # SSOT: look size limit, edit cap (tool descriptions)
    TOOL_OUT_CAP,
)


def tool(name, desc, opt=(), types=None, **props):
    types = types or {}
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "required": [k for k in props if k not in opt],
        "properties": {k: {"type": types.get(k, "string"), "description": v} for k, v in props.items()}}}}
# peer discovery lives in modules/io/api.py (one module owns the peer lifecycle).
# Re-exported here: tests and callers keep using "necro.peer_refresh()" etc.
from modules.io.api import (
    PEER_TOOL,
    peer_refresh,
    peer_status_loop,
    peer_turn_tools,
    set_peer_cfg,
)

TOOLS = [
    tool("bash", f"Shell ({BASH_TIMEOUT}s timeout, cap {TOOL_OUT_CAP}). stderr→stdout. cwd per call.",
                 command="Shell command"),
    tool("read_file", "Read a text file, optionally a line range. Targeted read: "
                     "'path:28-47' or 'path:28' in the path.", opt=("offset", "limit"),
         types={"offset": "integer", "limit": "integer"},
         path="Path (may end in ':START' or ':START-END')",
         offset="First line (1-based)", limit="Max lines"),
    tool("write_file", "Write (overwrite) a file, creating parent dirs. append=true adds content to the end instead of overwriting.",
         path="Path", content="Full content", opt=("append",), types={"append": "boolean"},
         append="When true: append content to an existing file (default false = overwrite)"),
    tool("edit_file", f"Replace old with new. Default requires exactly 1 occurrence; replace_all=true replaces every occurrence. old must be small and "
                      f"unique (files up to {EDIT_MAX_BYTES // (1024 * 1024)} MB).",
         path="Path", old="Text to replace", new="Replacement",
         opt=("replace_all",), types={"replace_all": "boolean"},
         replace_all="When true: replace all occurrences instead of requiring exactly one"),
    tool("grep", f"Regex search (ripgrep); 'file:line: text' (dir) / 'line: text' (file), "
                 f"max {GREP_MAX_COUNT}/file. Cheaper than read_file.",
         opt=("path", "ignore_case", "context"),
         types={"ignore_case": "boolean", "context": "integer"},
         pattern="Regex pattern", path="File or directory (default: cwd)",
         ignore_case="Match regardless of case", context="Context lines around each match (max 10)"),
    tool("recall", "Keyword search over PAST sessions (7 days, FTS5 bm25). "
                   "Use for 'what was done last week?'. Returns '[ts] role: text' hits. Not for file search - use grep.",
         query="Keywords or short phrase to search for"),
    tool("look", f"Load an image into model context (JPEG/PNG/WebP/GIF, max "
                 f"{LOOK_MAX_BYTES // (1024 * 1024)} MB). One request, then replaced by a placeholder. "
                 "Not for BMP.",
         path="Image file path"),
]
# delegate/consult descriptions end with the agent list; the list is rebuilt on
# every swarm status flip - the prefix stays fixed so the rebuild is a single
# string concat.
_DELEGATE_PREFIX = ("Hand a self-contained task to a swarm agent (separate model on its own server). It runs its own "
                    "tool loop (bash, read_file, ...) in the same working dir and returns the result. It does NOT see "
                    "this conversation - include all needed context in the task. Use for work that can be delegated. "
                    "For a second opinion/expert advice use consult instead. Smaller models (e.g. 2B) are much less "
                    "capable - keep their tasks simple and self-contained. Agents (duplicate names need 'name@host'): ")
_CONSULT_PREFIX = ("Bot-to-bot consultation: multi-round dialogue with a swarm agent that may ask up to 3 follow-up "
                   "questions, which you answer (it sees only your answers, not your full context). Use for expert "
                   "opinions, reviews, second opinions. For delegated work with tools use delegate instead. "
                   "Prefer the most capable agent for complex questions. Agents (duplicate names need 'name@host'): ")
if SWARM:
    TOOLS.append(tool("delegate", _DELEGATE_PREFIX + swarm_agents_str(SWARM),
                      model="Target swarm model name", task="Self-contained task description"))
    TOOLS.append(tool("consult", _CONSULT_PREFIX + swarm_agents_str(SWARM),
                      model="Target swarm model name", question="Question or topic for the consultation"))
SUB_TOOLS = [t for t in TOOLS if t["function"]["name"] not in ("delegate", "consult", "peer")]  # no recursion / ping-pong
# peer tool + hop caps: api.py owns the peer description and tool filtering
if REMOTE:  # peer-API / sibling instances are a remote feature - off by default
    TOOLS.append(PEER_TOOL)
set_peer_cfg(TOOLS, PEER_MAX_HOPS, PEER_TURN_SUBAGENTS)
_swarm_refresh_sig = None  # last built agent list (change guard, see swarm_tool_refresh)


def swarm_tool_refresh():
    """Rebuild the delegate/consult agent list with the live status tags.
    Called from the background check on every status flip and once per agent step
    (turn.py) - the guard makes the per-step call free when nothing changed.
    Atomic swap: build a fresh schema list, then splice it into TOOLS in place
    with one slice assignment (TOOLS[:] = new). That is a single C-level copy
    under the GIL, so readers see either the old or the new content - never a
    half-mutated dict. TOOLS keeps its stable identity: agent.py holds a
    reference to this same list object, no global rebind needed."""
    global _swarm_refresh_sig
    if not SWARM:
        return
    s = swarm_agents_str(SWARM, _SWARM_UP)
    if s == _swarm_refresh_sig:
        return
    _swarm_refresh_sig = s
    new = []
    for t in TOOLS:
        n = t["function"]["name"]
        if n in ("delegate", "consult"):  # fresh dicts - never mutate the shared ones
            d = _DELEGATE_PREFIX + s if n == "delegate" else _CONSULT_PREFIX + s
            new.append({"type": t["type"], "function": {**t["function"], "description": d}})
        else:
            new.append(t)  # unchanged entries keep their identity (prefix-cache friendly)
    TOOLS[:] = new


# ------------------------------------------------------------------------ app
# engine + view are mixins (necro.py stays the composition root: config, tool schemas,
# main loop). Both read the values this file owns from self.cfg: one namespace built
# here and bound to the App instance - no module global is mutated at runtime.
from modules.core.block import Block  # re-export: "from necro import Block" stays valid
from modules.core.turn import TurnMixin
from modules.ui.view import ViewMixin

# set once before any thread starts (turn/view only read it)
APP_CFG = SimpleNamespace(
    TURN_MAX_STEPS=TURN_MAX_STEPS, SESSION_MAX_TURNS=SESSION_MAX_TURNS, TURN_TIMEOUT_S=TURN_TIMEOUT_S,
    TG_MILESTONE_EVERY=TG_MILESTONE_EVERY, REMOTE=REMOTE,
    PEER_MAX_HOPS=PEER_MAX_HOPS, PEER_TURN_SUBAGENTS=PEER_TURN_SUBAGENTS,
    peer_refresh=peer_refresh, peer_turn_tools=peer_turn_tools,
    swarm_tool_refresh=swarm_tool_refresh,
    VERSION=VERSION, BASE_URL=BASE_URL, SPINNER=SPINNER, MARK_USER=MARK_USER,
    MARK_TOOL=MARK_TOOL, TOOL_EMOJI=TOOL_EMOJI, PEER_TAG=PEER_TAG, QUEUED_TAG=QUEUED_TAG,
    SWARM=SWARM, swarm_up=_SWARM_UP,
    SHOW_THINKING=bool(CFG.get("show_thinking", True)),
    SHOW_TOOLS=bool(CFG.get("show_tools", True)),
    SHOW_EDITS=bool(CFG.get("show_edits", True)))
from modules.ui.keys import KeyHandler  # key handling (mixin)


class App(KeyHandler, TurnMixin, ViewMixin):
    cfg = APP_CFG  # class-level: read-only config, available on every instance
    def __init__(self):
        self.blocks, self.lock = [], threading.RLock()
        self.messages = [{"role": "system", "content": system_prompt()}]
        self.buf, self.cur, self.rx, self.rx_time = "", 0, "", 0.0
        self.pastes, self._paste_n = {}, 0  # paste blocks: marker text -> full content (pi style)
        self.scroll, self.last_tot = 0, 0
        # cfg 'show_thinking'/'show_tools'/'show_edits' set the startup default for the ^t/^o/^x toggles
        self.think = bool(APP_CFG.SHOW_THINKING)
        self.busy, self.quit, self.dirty = False, False, True
        # _peer_worker waits on this instead of polling; turn()'s finally sets it when busy clears (threading.Event is safe for repeated set/clear)
        self._free_event = threading.Event()
        self.step = 0  # current agent step of the running turn (shown in the header, right)
        self.turns = 0  # turns since session start / /clear (per-session cap)
        self.tab_hint, self._tab_cands, self._tab_i = "", None, 0  # TAB completion state
        self.SLASH_CMDS = SLASH_CMDS  # SSOT for keys.py TAB completion (module-level list)
        self._tab_cycle = None  # active cycle list (survives the inserted exact match)
        self.menu, self.menu_sel = None, 0  # horizontal popup menu (TAB candidates)
        self.branch_menu, self.branch_sel = None, 0  # /tree list menu: [(idx, label)] + selection
        self._skills = skill_index()  # '@' menu candidates + '@name' expansion paths (static per install)
        self.history, self._hist_i = [], 0  # ↑/↓ prompt history; _hist_i = position (len = present)
        self._queued, self._queued_text, self._queued_block = False, "", None  # queued prompt state
        self._tg_queued = None  # (text, chat_id, sender) queued while busy: runs right after this turn
        self._spin = None  # last drawn spinner frame (spin, step, W, busy); a tick without content change redraws only the header
        self._last_reply = None  # dict of the last assistant message appended in a turn (peer reply lookup)
        self._last_cursor = None  # (abs row, col) of the wanted physical cursor position
        self._last_input_rows = set()  # rows holding input lines (resize cleanup)
        self._last_view = {}  # row -> last written line (incremental draw)
        self._last_wh = None  # (W, H) of the last full draw - a resize forces a full redraw
        self._last_cwd, self._cwd_flash = os.getcwd(), 0.0  # cwd change: flash the status line
        self.show_tools, self.show_edits = bool(APP_CFG.SHOW_TOOLS), bool(APP_CFG.SHOW_EDITS)
        self.stop, self.conns = threading.Event(), []  # conns: all open sockets (main + swarm sub-requests)
        self.tg = None  # TelegramBot, set in main() when enabled
        self.tg_chats = []  # whitelisted chat ids (greeting + stranger alert)
        self.peer = None  # PeerAPI, set in main()
        self.peer_tag = PEER_TAG  # peer-line prefix for the Peer-API (modules/io/api.py)
        self.model = MODEL  # live model (switchable via /model); module MODEL is the startup value
        self.reasoning = REASONING  # request-level thinking toggle (probe may update it)
        self.reasoning_effort = ""  # server-reported effort string for display
        self.model_info = probe.default_info(CTX_FALLBACK)  # filled by the background probe
        self.ctx, self.ctx_used = ctx_cap(MODEL, CTX_FALLBACK), 0  # ctx_used: real prompt_tokens
        self.ctx_raw = CTX_FALLBACK  # server-reported window (uncapped) - the base for a /model switch
        self.ctx_capped_key = ctx_cap_key(MODEL)  # active cfg 'ctx_models' entry (None = server value)
        self.last_completion_tokens = 0  # completion tokens of the last stream (turn trace)
        self.ctx_est = len(json.dumps(self.messages, ensure_ascii=False)) // 3  # cached estimate (db_sync refreshes it)
        from modules.core.sessiondb import (
            SessionDB,  # turns DB: one row per session, parallel-safe, 7-day pruning
        )
        self.sessions = SessionDB(DB_PATH)
        self.agent = agent_mod.Agent(self, BASE_URL, STEP_TIMEOUT_S, TOOLS, SUB_TOOLS, SWARM, _SWARM_UP,
                                     CONTEXT_MD, ", ".join(CONTEXT_MD_PATHS), auth=CFG.get("auth"),
                                     subagent_delegate=SUBAGENT_DELEGATE,
                                     subagent_max_depth=SUBAGENT_MAX_DEPTH,
                                     max_output_tokens=MAX_OUTPUT_TOKENS,
                                     provider=PROVIDER_NAME,
                                     peer_max_hops=PEER_MAX_HOPS,
                                     swarm_refresh=swarm_tool_refresh)  # agent loop (pure logic)
    # ---- db
    def _note_cwd(self):
        """Detect a working-dir change (e.g. via a bash tool call) and flash the status line."""
        cwd = os.getcwd()
        if cwd != self._last_cwd:
            self._last_cwd, self._cwd_flash = cwd, time.time()
            global _GIT_BRANCH
            _GIT_BRANCH = None  # re-resolve the branch for the new directory
            # the system prompt names the working dir - keep it true after a bash cd
            if self.messages and self.messages[0].get("role") == "system":
                self.messages[0] = {"role": "system", "content": system_prompt()}
            self.dirty = True
    def db_sync(self):
        """Mirror the active context (all messages except system) into the turns table
        and refresh the cached context-size estimate (draw() must stay allocation-free)."""
        with self.lock:
            if self.sessions.closed:  # shutdown: a straggler thread must not raise
                return
            self.sessions.sync(self.messages)
            try:
                self.ctx_est = len(json.dumps(self.messages, ensure_ascii=False)) // 3
            except Exception as e:  # disk/lock failure must not kill the turn silently
                print(f"necro: db sync error: {type(e).__name__}: {e}", file=sys.stderr)
                self.ctx_est = 0
    # ---- blocks
    def add(self, kind, text="", color=None):
        b = Block(kind, text, color)
        with self.lock:
            self.blocks.append(b)
        self.dirty = True
        return b
    def append(self, b, text):
        with self.lock:
            b.text += text
        self.dirty = True
    def set_head(self, b, head):
        """replace the block's first line (live progress header), keep the body."""
        with self.lock:
            rest = b.text.split("\n", 1)[1] if "\n" in b.text else ""
            b.text = head + ("\n" + rest if rest else "")
        self.dirty = True
    # ---- input
    def ins(self, t):
        self.buf = self.buf[:self.cur] + t + self.buf[self.cur:]
        self.cur += len(t)
        self.tab_hint, self.menu, self._tab_cycle = "", None, None  # typing closes the popup
    def cancel_queued(self):
        """Drop the queued prompt (block + text) - Enter on empty input while busy."""
        self._queued = False
        self._queued_text = ""
        if self._queued_block is not None:
            with self.lock:
                try:
                    self.blocks.remove(self._queued_block)
                except ValueError:
                    pass
            self._queued_block = None
        self.dirty = True
    def set_ctx(self, raw):
        """Effective context window for a raw server value, plus the cfg 'ctx_models'
        key that limited it (None = server value). Status line and /status show that
        key, so a configured cap that never matches is visible instead of silent."""
        self.ctx_capped_key = ctx_cap_key(self.model)
        self.ctx = ctx_cap(self.model, raw)
        return self.ctx
    def status_text(self):
        """Text for /status - TUI info block and Telegram reply share it, so the
        numbers can never drift apart. Token source: real prompt_tokens of the last
        request; before the first request (or after a reset) a labelled estimate."""
        used, src = self.ctx_used, "real, last request"
        if not used:
            used, src = self.ctx_est, "estimated"
        pct = 100.0 * used / self.ctx if self.ctx else 0.0
        state = f"busy (step {self.step})" if self.busy else "idle"
        cap = self.ctx_capped_key
        lines = [
            f"status: {state} | turn {self.turns}",
            f"model: {self.model} (ctx {self.ctx // 1000}k, "
            + (f"cap ctx_models['{cap}']" if cap else "server value") + ")",
            f"tokens: {num(used)} / {num(self.ctx)} ({pct:.1f}%, {src})",
            f"free: {num(max(self.ctx - used, 0))} tokens",
        ]
        if self.last_completion_tokens:
            lines.append(f"last answer: {num(self.last_completion_tokens)} tokens")
        lines.append(f"cwd: {os.getcwd()}")
        return "\n".join(lines)
    def model_info_text(self):
        """Human-readable model details for the /model command. The provider profile
        decides which rows make sense (a hosted API has no GPU layers/threads).
        A cfg 'ctx_models' cap is named next to the ctx row: the effective window
        differs from the server's --ctx-size, and an unexplained number looks wrong."""
        prof = providers.resolve(BASE_URL, PROVIDER_NAME)
        info = dict(self.model_info)  # copy: the cap note is display-only
        if cap := getattr(self, "ctx_capped_key", None):
            info["ctx"] = f"{info['ctx']} (cap ctx_models['{cap}'])"
        return probe.info_text(self.model, info, prof)
    def compact_command(self, chat_id=None):
        """/compact: run the compaction and report the result. It makes one LLM
        call, so it runs in the background - the TUI is a single-threaded loop
        and must not freeze, and the Telegram poller must not stall either.
        chat_id = None: report as a TUI info block; else send it to that chat."""
        def work():
            try:
                result = self.agent.compact(force=True) or "compact: nothing to do (context is small)"
            except Exception as e:  # a failed summary must not kill the app
                result = f"compact failed: {type(e).__name__}: {e}"
            if chat_id is None:
                self.add("info", result)
            else:
                self.tg.send(chat_id, result)
        supervisor.submit(work, "compact")

    # ---- /tree: context surgery (go back in the history, delete lines)
    @staticmethod
    def _branch_label(t):
        """One-line menu label for a user message (newlines flattened, 70 chars)."""
        return (t.replace("\n", " ")[:70] + ("…" if len(t) > 70 else "")) or "(empty)"
    def _branch_cut(self, idx, label):
        """Cut the context so the user message at idx is the last line, then sync
        the DB (the dropped tail stays searchable via recall())."""
        self.messages, ok = branch_to(self.messages, idx)
        if not ok:
            self.add("info", "branch: point no longer valid (context changed)")
            return
        self.db_sync()
        self.ctx_used = 0  # reset: real token count is stale after the cut
        self.scroll = 0
        self.add("info", f'branch: context now ends at "{label}" - the next prompt continues here')
        self.dirty = True
    def open_branch_menu(self):
        """/tree: list the user messages of this session as a selectable menu
        (arrows select, Enter cuts the context there, Esc closes)."""
        if self.busy:
            self.add("info", "branch: busy - wait for the running turn to finish")
            return
        pts = user_points(self.messages)
        if len(pts) < 2:  # only the newest user line: nothing to go back to
            self.add("info", "branch: no earlier point in this session")
            return
        self.branch_menu = [(i, self._branch_label(t)) for i, t in pts]
        self.branch_sel = 0
        self.dirty = True
    def _branch_pick(self, arg):
        """/tree <n>: cut at the nth point of the user-message list (1-based,
        same numbering the /tree menu shows)."""
        if self.busy:
            self.add("info", "branch: busy - wait for the running turn to finish")
            return
        pts = user_points(self.messages)
        try:
            n = int(arg)
        except ValueError:
            self.add("info", "usage: /tree [n]  (n = number from the /tree list)")
            return
        if not 1 <= n <= len(pts):
            self.add("info", f"branch: no point {n} (have 1..{len(pts)})")
            return
        label = self.branch_menu[n - 1][1] if self.branch_menu else pts[n - 1][1]
        self._branch_cut(pts[n - 1][0], label)
    def branch_confirm(self):
        """Enter while the /tree menu is open: cut the context at the selection."""
        if self.branch_menu:
            i, label = self.branch_menu[self.branch_sel]
            self.branch_menu = None
            self._branch_cut(i, label)
    def branch_delete(self):
        """'d' while the /tree menu is open: delete the selected TURN from the
        context - the user line plus everything it triggered (assistant/tool
        messages) up to the next user line. The DB keeps the rows, recall() still
        finds them. The menu follows: the entry leaves the list and the selection
        stays valid. With fewer than 2 points left the menu closes."""
        if self.busy:
            self.add("info", "branch: busy - wait for the running turn to finish")
            return
        if not self.branch_menu:
            return
        i, label = self.branch_menu[self.branch_sel]
        j = i + 1  # scan past this turn's assistant/tool messages to the next user
        while j < len(self.messages) and self.messages[j].get("role") != "user":
            j += 1
        del self.messages[i:j]
        self.db_sync()
        self.ctx_used = 0  # reset: real token count is stale after the delete
        self.scroll = 0
        pts = user_points(self.messages)
        if len(pts) < 2:
            self.branch_menu = None
            self.add("info", f'branch: deleted "{label}" (menu closed - nothing left to branch from)')
        else:
            self.branch_menu = [(j, self._branch_label(t)) for j, t in pts]
            self.branch_sel = min(self.branch_sel, len(self.branch_menu) - 1)
            self.add("info", f'branch: deleted "{label}"')
        self.dirty = True
    def tg_branch_text(self, arg):
        """Telegram /tree: no arg -> numbered list of the user points (the user
        picks with /tree <n>); arg -> cut at that point. Returns reply text."""
        if self.busy:
            return "branch: busy - wait for the running turn to finish"
        pts = user_points(self.messages)
        if arg:
            try:
                n = int(arg)
            except ValueError:
                return "usage: /tree [n]  (n = number from the /tree list)"
            if not 1 <= n <= len(pts):
                return f"branch: no point {n} (have 1..{len(pts)})"
            self._branch_cut(pts[n - 1][0], pts[n - 1][1][:70])
            return ""
        if len(pts) < 2:
            return "branch: no earlier point in this session"
        lines = [f"{i}. {self._branch_label(t)}" for i, (_, t) in enumerate(pts, 1)]
        return "tree points (use /tree <n>):\n" + "\n".join(lines)
    def tg_menu_update(self):
        """Push the command menu to Telegram (setMyCommands)."""
        if self.tg is None:
            return "tg_menu_update: Telegram is off"
        if self.tg.set_my_commands(TG_COMMAND_SPECS):
            return f"tg_menu_update: menu updated ({len(TG_COMMAND_SPECS)} commands)"
        return "tg_menu_update: setMyCommands failed (check the token)"

    def tg_menu_remove(self):
        """Clear the Telegram command menu."""
        if self.tg is None:
            return "tg_menu_remove: Telegram is off"
        if self.tg.clear_my_commands():
            return "tg_menu_remove: menu cleared"
        return "tg_menu_remove: clearMyCommands failed (check the token)"

    def model_command(self, arg):
        """One implementation for the TUI /model and the Telegram /model: no arg
        shows the details, a name switches the live model. Returns the reply text
        (the TUI adds it as an info block, Telegram sends it)."""
        if not arg:
            return self.model_info_text()
        self.model = arg
        self.set_ctx(self.ctx_raw)  # cfg cap applies before the probe answers
        self.model_info = probe.default_info(self.ctx)  # reset to empty (all keys) until the re-probe lands
        supervisor.submit(_resolve_model_info, "model-probe", self)  # re-probe the new model
        if self.peer is not None:  # keep the published model in the discovery file current
            try:
                self.peer.announce(model=arg)
            except OSError as e:
                return (f"model: {arg} (probe laeuft …)\n"
                        f"peer discovery not updated: {type(e).__name__}: {e}")
        return f"model: {arg} (probe laeuft …)"

    def _start_turn(self, display, content, chat_id=None):
        """Common turn start: user block + context append + background turn thread.
        display may differ from content (Telegram shows the [telegram:sender] prefix)."""
        self.add("user", display)
        self.messages.append({"role": "user", "content": content})
        self.db_sync()
        self.scroll, self.busy = 0, True
        self.stop.clear()
        for cid in self._tg_mirror_chats(chat_id):  # busy notice -> own chat + mirror (if tg active)
            self.tg.send(cid, "🕸 busy")
        supervisor.submit(self.turn, "turn", *(() if chat_id is None else (chat_id,)))
    @staticmethod
    def _is_turn_text(t):
        """Does this text start a turn (increment self.turns)? Mirrors the command
        dispatch in submit(): /help, /quit, /clear//new, /model, /tg_menu_update,
        /tg_menu_remove and /cd are NOT turns; prompt templates and plain text ARE
        turns (both go through _start_turn).
        Note: submit() only treats '/model' or '/model <arg>' as a command -
        '/modelFoo' falls through to _start_turn there, so this must NOT match
        it either (a turn that is misclassified here skips the 5 s wait-ast)."""
        if t in ("/help", "/quit", "/clear", "/new", "/status", "/compact",
                 "/tg_menu_update", "/tg_menu_remove", "/tree") \
                or t == "/model" or t.startswith("/model ") \
                or t.startswith("/cd ") or t.startswith("/tree "):
            return False
        return True
    def clear_session(self):
        """New session: reset blocks + context (shared by TUI /clear, TG /new, Ctrl-C)."""
        with self.lock:
            self.blocks.clear()
        self.pastes.clear()  # markers die with the session; a stale marker must never expand
        self.messages, self.scroll, self.ctx_used, self.turns = self.messages[:1], 0, 0, 0
        if self.messages:  # refresh the session facts (date may have rolled over)
            self.messages[0] = {"role": "system", "content": system_prompt()}
        self.db_sync()
        try:
            self.sessions.prune()  # retention for long runners (open-time prune never repeats)
        except Exception as e:  # log, do not swallow: /clear must survive a pruning failure
            print(f"necro: prune failed: {type(e).__name__}: {e}", file=sys.stderr)
        startup_info(self)  # main info (emblem + status lines) like at startup
    def submit(self, t=None):
        # t: explicit text (queued prompt after a turn) - the input line was
        # already cleared at queue time, so buf is only the source for typed text
        if t is None:
            t = self.expand_pastes(self.buf.strip())
        if not t:  # empty input: cancel a queued prompt when busy, else no-op
            if self.busy and self._queued:
                self.cancel_queued()
            return
        if getattr(self, "_skills", None) and "@" in t:  # '@skill' -> load instruction (tests build App without __init__)
            paths = {n: p for n, p, _ in self._skills}
            t = re.sub(r"@([A-Za-z0-9_-]+)",
                        lambda m: f"@{m.group(1)} (skill: read_file {paths[m.group(1)]} first)"
                        if m.group(1) in paths else m.group(0), t)
        if t == "/quit":  # quit also mid-turn: an explicit quit intent must not wait for a tool call
            if self.busy:
                self.abort()
                self.add("info", "abort: laufender Turn wird beendet …")
            self.quit = True
            return
        if t in TG_INSTANT_CMDS:  # read-only queries answered NOW, also while busy (no queue wait)
            self.history = (self.history + [t])[-100:]  # still recallable via arrows
            self._hist_i = len(self.history)
            self.buf, self.cur, self.tab_hint, self.menu = "", 0, "", None
            self.add("info", HELP_TUI if t == "/help" else self.status_text())
            return
        if self.busy:  # queue - prompt moves into a queued block, input line stays free
            if self._queued:  # a queued prompt already pending: replace it
                self.cancel_queued()
            self._queued_text = t
            # queued head line (QUEUED_TAG, rendered MUTED by view.py) + indented prompt body
            self._queued_block = self.add("user", f"{QUEUED_TAG}\n  ↳ {t}")
            self._queued = True  # a plain Enter while busy: resubmit after the turn
            self.buf, self.cur, self.tab_hint, self.menu = "", 0, "", None
            return
        self.history = (self.history + [t])[-100:]
        self._hist_i = len(self.history)
        self.buf, self.cur, self.tab_hint, self.menu = "", 0, "", None
        if t in ("/clear", "/new"):  # /new = /clear (same context reset as Telegram /new)
            self.clear_session()
        elif t == "/tree" or t.startswith("/tree "):
            arg = t.partition(" ")[2].strip()
            if arg:  # /tree <n>: jump straight to the nth point of the /tree list
                self._branch_pick(arg)
            else:
                self.open_branch_menu()
        elif t == "/model" or t.startswith("/model "):  # /model = details, /model <name> = switch
            self.add("info", self.model_command(t.partition(" ")[2].strip()))
        elif t in TEMPLATES or any(t.startswith(c + " ") for c in TEMPLATES):  # prompt template
            cmd, _, rest = t.partition(" ")
            t = template_expand(cmd, rest)  # expanded prompt (template + focus text)
            self._start_turn(t, t)
            return
        elif t == "/compact":  # shrink the context now (background: it makes one LLM call)
            self.compact_command()
        elif t == "/tg_menu_update":  # push the TG menu
            self.add("info", self.tg_menu_update())
        elif t == "/tg_menu_remove":  # clear the TG menu
            self.add("info", self.tg_menu_remove())
        elif t.startswith("/cd "):  # change the working directory (shown in the status line)
            d = Path(t[4:]).expanduser()
            if not d.is_dir():
                self.add("info", f"cd: no such directory: {d}")
            else:
                os.chdir(d)
                self._note_cwd()  # flash + branch cache invalidation
                self.messages[0] = {"role": "system", "content": system_prompt()}  # prompt states the cwd
                self.add("info", f"cd: {os.getcwd()}")
        else:
            self._start_turn(t, t)
    def tg_submit(self, text, chat_id, sender=""):
        """Telegram message: same as a typed turn, but the final agent reply goes back to the chat."""
        if not isinstance(chat_id, (int, str)) or not str(chat_id).strip():
            # a None/dict id would be compared as "None"/"{}" and silently denied
            self.tg.send(chat_id, f"(bad chat id {chat_id!r} - ignored)")
            return
        whitelisted = str(chat_id) in TG_CHATS  # empty whitelist = nobody (deny-all)
        if not whitelisted:
            self.tg.send(chat_id, f"(unknown chat {chat_id} - not in the whitelist)")
            return
        cmd, arg = tg_command(text)  # '/model@necro_bot x' -> ('/model', 'x')
        if cmd == "/stop":  # only /stop interrupts (not bare "stop")
            if self.busy:
                self.abort()
                self.tg.send(chat_id, "stop: unterbreche aktuellen Turn …")
            else:
                self.tg.send(chat_id, "stop: no active turn")
            return
        if cmd in ("/help", "/commands") or text == "help":  # list the Telegram commands
            self.tg.send(chat_id, TG_COMMANDS)
            return
        if cmd == "/new":  # new session (same reset as the TUI /clear)
            self.clear_session()
            self.tg.send(chat_id, "new: new session (context reset)")
            return
        if cmd == "/quit":  # stop the app from Telegram (mid-turn: abort first, no waiting)
            if self.busy:
                self.abort()
            self.tg.send(chat_id, "quit: NECRO is shutting down ...")
            self.quit = True
            return
        if cmd == "/status":  # same text as the TUI /status (shared status_text)
            self.tg.send(chat_id, self.status_text())
            return
        if cmd == "/model":  # details / switch, same implementation as the TUI
            self.tg.send(chat_id, self.model_command(arg))
            return
        if cmd == "/tg_menu_update":  # push the command menu to Telegram
            self.tg.send(chat_id, self.tg_menu_update())
            return
        if cmd == "/tg_menu_remove":  # clear the Telegram command menu
            self.tg.send(chat_id, self.tg_menu_remove())
            return
        if cmd == "/compact":  # compact the context now; must not race a running turn
            if self.busy:
                self._tg_queued = (text, chat_id, sender)  # runs right after this turn
                self.tg.send(chat_id, "(queued - runs after the current turn)")
                return
            self.compact_command(chat_id)
            return
        if cmd == "/tree":  # list branch points / cut the context at point n
            self.tg.send(chat_id, self.tg_branch_text(arg) or "branch: done")
            return
        if cmd == "/tg_sendfile":  # send a local file as a Telegram document (no LLM roundtrip)
            path = arg.strip()
            if not path:
                self.tg.send(chat_id, "usage: /tg_sendfile <path>")
                return
            try:  # no isfile pre-check: TOCTOU - the send must handle a vanished file itself
                r = self.tg.send_file(chat_id, path)
                if isinstance(r, dict) and r.get("ok"):
                    self.tg.send(chat_id, f"sent: {os.path.basename(path)}")
                else:
                    self.tg.send(chat_id, f"send failed: {r}")
            except Exception as e:
                self.tg.send(chat_id, f"send error: {type(e).__name__}: {e}")
            return
        if cmd.startswith("/") and cmd not in TG_KNOWN:  # typo: answer instead of spending a turn
            print(f"necro: unknown tg command from {chat_id}: {cmd}", file=sys.stderr)  # debug trail for typos
            self.tg.send(chat_id, f"unknown command {cmd}\n\n{TG_COMMANDS}")
            return
        if self.busy:
            # same queue behaviour as the TUI - the prompt runs right after
            # this turn instead of being dropped with "(busy - wait)"
            self._tg_queued = (text, chat_id, sender)
            self.tg.send(chat_id, "(queued - runs after the current turn)")
            return
        # acknowledge receipt (short): whitelisted senders get the
        # '(userid in whitelist)' prefix; the final reply is the completion milestone
        ack = "✓" + (f" ({chat_id} in whitelist)" if str(chat_id) in TG_CHATS else "")
        self.tg.send(chat_id, ack)
        self._start_turn(f"[telegram:{sender}] {text}" if sender else f"[telegram] {text}", text, chat_id)
    def poll_tg(self):
        """One Telegram poll (event loop): deliver a queued message as a turn.
        Safe when Telegram is disabled (self.tg is None) - the guard is what
        keeps the loop from crashing on app.tg.next()."""
        if self.tg is None:
            return
        if (s := self.tg.stranger()) is not None:  # stranger touched the bot
            chat_id, sender = s
            try:  # a failed send must not break the poll loop (network hiccup)
                self.tg.send(chat_id, "you are not permitted in this chat")
                for cid in self.tg_chats:  # alert me (ID + name)
                    self.tg.send(cid, f"telegram: stranger {chat_id} ({sender}) touched the bot")
            except Exception as e:
                print(f"necro: tg stranger alert failed: {type(e).__name__}: {e}", file=sys.stderr)
            self.dirty = True
        if (msg := self.tg.next()) is not None:
            text, chat_id, sender = msg
            self.tg_submit(text, chat_id, sender)
            self.dirty = True
    def abort(self):
        """Idempotent stop: safe to call any time, also when not busy."""
        self.stop.set()
        for c in list(self.conns):  # copy: stream threads append/remove concurrently
            try:
                if hasattr(c, 'sock') and c.sock is not None:
                    c.sock.shutdown(socket.SHUT_RDWR)
            except (OSError, AttributeError):
                pass  # already closed or no socket attribute: nothing to shut down
            try:
                c.close()
            except Exception as e:  # log instead of swallowing: close failure hints at a leak
                print(f"necro: abort: conn close failed: {type(e).__name__}: {e}", file=sys.stderr)
        self.conns.clear()  # clear, not reassign: a concurrent done() may still hold the list
@functools.lru_cache(maxsize=1)
def load_emblem():
    """Read the emblem (project root /emblem) - shown once at the top of the TUI log.
    Cached: the file is static during a run, so /clear and every restart of the
    greet thread reuse the read instead of hitting the disk again."""
    p = Path(__file__).resolve().parent / "emblem"
    try:
        return p.read_text(encoding="utf-8").rstrip("\n")
    except OSError:
        return None  # no emblem file: start silently
def startup_info(app):
    """main info blocks (emblem + status lines) - shown at startup AND on /clear."""
    emblem = load_emblem()
    if emblem:
        app.add("pre", emblem)  # once at the top of the log, below the header
    if NECRO_MD_PATH:
        app.add("info", f"NECRO.md loaded: {NECRO_MD_PATH} ({len(NECRO_MD)} chars)")
    elif AGENTS_MD_PATH:
        app.add("info", f"AGENTS.md loaded: {AGENTS_MD_PATH} ({len(AGENTS_MD)} chars)")
    if CFG_PATH:
        app.add("info", f"necro.cfg loaded: {CFG_PATH}")
    if SWARM:
        app.add("info", "swarm: activated", color=ACCENT)
    if app.peer is not None:
        from modules.io.api import (
            PEER_DIR,  # real discovery dir (NECRO_PEER_DIR, default /tmp/necro)
        )
        if app.peer.bind_error:
            app.add("error", f"Peer-API bind failed ({app.peer.bind_error}) - fallback to {app.peer.host}:{app.peer.port}")
        # neutral at startup; peer_status_loop turns it green while a peer is online.
        # Stored on app: /clear//new replaces the block, the loop reads it fresh.
        app.peer_blk = app.add("info", f"Peer-API: {app.peer.host}:{app.peer.port} (id {app.peer.id}, {PEER_DIR / ('necro-' + app.peer.id + '.json')})", color=MUTED)
        # start the status loop only ONCE - startup_info runs again on every
        # /clear//new and would otherwise spawn a new endless 30 s thread each time
        if not getattr(app, "_peer_status_started", False):
            app._peer_status_started = True
            supervisor.submit(peer_status_loop, "peer-status", app)
    if app.tg is not None:
        app.add("info", "Telegram: active (long polling, api.telegram.org)", color=TELEGRAM)  # necro_telegram
def poll_timeout(app):
    """select slice of the main loop. A busy turn must see keys within 50 ms so an
    abort reacts at once (the turn itself runs in a thread); idle can wait 250 ms.
    A pending lone ESC must not wait out the full slice at all.
    Return values (seconds): 0.01 = lone ESC pending, 0.05 = busy turn,
    0.25 = idle with no input."""
    if app.rx == "\x1b":
        return 0.01
    return 0.05 if app.busy else 0.25
def colors_help():
    """Print the color roles (role, index, purpose) - the help for cfg 'colors'."""
    print(f"cfg 'colors' = role -> 256-color index (0-255). Defaults:\n{_palette.table()}")
def main():
    # --telegram enables the Telegram client (default: off); token from NECRO_TELEGRAM_TOKEN or cfg 'telegram_token'
    args = sys.argv[1:]
    if "--colors" in args:  # help only: no terminal, no config, no threads needed
        colors_help()
        return
    tg_enabled = "--telegram" in args or os.environ.get("NECRO_TELEGRAM") == "1"
    if not sys.stdin.isatty():
        sys.exit("necro: stdin is not a terminal")
    app, fd = App(), sys.stdin.fileno()
    start_background(app)  # daemon threads (model probe, swarm availability)
    if REMOTE:  # peer-API + sibling discovery only in remote mode
        from modules.io.api import PeerAPI  # peer discovery + HTTP API
        # model/url are published in the discovery file (a parent sees which model a sibling runs)
        app.peer = PeerAPI(app, host=PEER_HOST, port=PEER_PORT, peer_turn_timeout=PEER_TURN_TIMEOUT_S,
                           model=app.model, url=BASE_URL,
                           tools_list=[t["function"]["name"] for t in TOOLS])
        peer_refresh()
    if tg_enabled:
        token = os.environ.get("NECRO_TELEGRAM_TOKEN") or CFG.get("telegram_token")
        if not token:
            app.add("error", "Telegram: no token (NECRO_TELEGRAM_TOKEN or cfg 'telegram_token')")
        else:
            from modules.io.tg import (
                TelegramBot,  # lazy: only when --telegram / NECRO_TELEGRAM=1
            )
            app.tg = TelegramBot(token, fmt=str(CFG.get("telegram_format", "markdown")).lower(),
                                 rich=str(CFG.get("telegram_rich", "auto")).lower(),
                                 whitelist=TG_CHATS)  # stranger routing + token guard
            # the command menu is NOT pushed at startup: Telegram keeps the last
            # menu, and a silent push on every start overwrites a manual change.
            # The user pushes it on demand with /tg_menu_update.
            app.tg_chats = TG_CHATS  # stranger alerts
            # greet the whitelisted chats ONLY once per chat (persistent flag in data/):
            # crash-restarts or frequent redeploys would otherwise spam the same emblem.
            # Delete the flag file to get the greeting back on the next start.
            greet_flag = DB_PATH.parent / ".tg_greeted"  # derived from the SSOT DB path
            def _tg_greet():
                if greet_flag.exists():
                    return  # already greeted earlier in this data dir: stay silent
                emblem = load_emblem()  # emblem as greeting (preformatted); fallback text
                for _cid in TG_CHATS:
                    if emblem:
                        app.tg.send_pre(_cid, emblem)
                    else:
                        app.tg.send(_cid, "Telegram: active")
                try:
                    greet_flag.touch()  # mark as greeted (best effort: never block startup)
                except OSError:
                    pass
            supervisor.submit(_tg_greet, "tg-greet")
    startup_info(app)  # main info (emblem + status lines); /clear shows the same
    old, dec = termios.tcgetattr(fd), codecs.getincrementaldecoder("utf-8")("replace")
    signal.signal(signal.SIGWINCH, lambda *_: setattr(app, "dirty", True))
    try:
        tty.setraw(fd)
        # alt screen + bracketed paste + underline cursor (DECSCUSR 2) instead of
        # the terminal default block; 1000+1006 reports the wheel as SGR mouse
        # events (otherwise alt-screen "alternate scroll" turns it into arrows,
        # which walk the prompt history instead of the content)
        os.write(1, b"\x1b[?1049h\x1b[?2004h\x1b[?1000h\x1b[?1006h" + CURSOR_UNDERLINE)
        while not app.quit:
            if select.select([fd], [], [], poll_timeout(app))[0]:
                data = os.read(fd, 4096)
                if not data:
                    break
                app.feed(dec.decode(data))
                app.dirty = True
            elif app.rx == "\x1b" and time.time() - app.rx_time > (0.02 if app.busy else 0.06):
                # lone Escape with no following CSI bytes: abort (shorter wait while busy)
                app.rx = ""
                app.key("\x1b")
            elif app.busy:
                # no input and no content change (e.g. a long tool call): animate the
                # spinner via the header-only redraw (no-op when the frame did not change)
                app.draw(spin_only=True)
            if app._cwd_flash and time.time() - app._cwd_flash >= 3.0:  # cwd flash expired: one final full draw
                app._cwd_flash, app.dirty = 0.0, True
            app.poll_tg()
            if app.dirty:
                # content changed: full incremental draw (the spinner thread owns the
                # busy animation)
                app.draw()
                app.dirty = False
    finally:
        SWARM_STOP.set()  # end the swarm availability loop (was running forever)
        if app.peer is not None:
            app.peer.close()
        app.sessions.close()  # checkpoint the WAL, release the sqlite handle
        try:
            os.write(1, b"\x1b[?2004l" + b"\x1b[?1006l\x1b[?1000l" + b"\x1b[?1049l" + CURSOR_DEFAULT + b"\x1b[?25h")
        except OSError:
            pass  # dead terminal (EPIPE): nothing to restore anyway
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
if __name__ == "__main__":
    main()
