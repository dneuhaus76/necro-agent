# MANIFEST – NECRO Modules

Each line: `Module | Purpose | Public API | Dependencies`

Structure: `modules/bootstrap/` (config loading + derived settings), `modules/core/` (pure logic), `modules/ui/` (rendering/sub-agent), `modules/io/` (outside world: peer/telegram/shell/swarm).

## bootstrap/ (startup config, imported by necro.py)

| Module | Purpose | Public API | Dependencies |
|--------|---------|------------|--------------|
| bootstrap.config | Config loading + pure setting helpers (no module state): read necro.cfg (cwd > script dir > home), int/bool settings (env wins over cfg, fail fast on bad ints), ctx_models cap matching, de_CH number format | `read_version, load_cfg, int_setting, flag_setting, cap_norm, cap_key, cap, num` | json, os, re, sys |
| bootstrap.settings | Derived startup values in one dataclass (base URL, model, timeouts, peer/swarm switches); validation of base_url/model happens here | `Settings` (dataclass), `build_settings(script_dir)` | bootstrap.config |

## core/ (pure logic, imported top-level by necro.py)

| Module | Purpose | Public API | Dependencies |
|--------|---------|------------|--------------|
| core.palette | Central color palette (single source of truth), cfg overrides (role -> index 0-255), tool-emoji defaults (incl. non-tool heads: thinking, queued); `./necro.py --colors` prints the role table | `PALETTE, ROLE_DOC, EMOJI, ROLES, resolve(overrides), is_index, table` | none |
| core.config | Reads necro.cfg (JSON), validates keys and types | `validate(cfg)` | core.palette |
| core.context | Context management (trimming, tool stats) | `trim_tool_results, under_after_trim, tool_stats, delegate_stats, tool_detail` | none |
| core.filelock | Cross-process file lock (flock on a sidecar `.lock` file) | `file_lock(path, timeout)` (contextmanager) | fcntl, contextlib |
| core.inference | HTTP connection to the inference server, SSE stream parsing | `open_conn, sse_events` | urllib.parse |
| core.providers | Provider profiles (openai / google / deepseek / bigmoe): thinking field, native info API, key header; the runner is named explicitly per endpoint (cfg `provider`, `swarm[].provider`, env `NECRO_PROVIDER`), the hostname is only the fallback | `Profile, OPENAI, GOOGLE, DEEPSEEK, BIGMOE, BY_NAME, name_of, provider_name, resolve, thinking_field, native_headers, host_of` | urllib.parse |
| core.probe | Inference server probe (model info, thinking detection) | `info_text, resolve, detect_thinking, fetch_model_info, default_info` | urllib.parse, concurrent.futures |
| core.sessiondb | SQLite session DB (WAL mode, 7-day pruning) | `SessionDB` | none |
| core.templates | Prompt template expansion (/review, /test, /plan) | `expand` | none |
| core.block | TUI log block (one user/agent/think/tool/info entry), state only | `Block` | none |
| core.turn | Agent turn execution (one turn = stream -> tool calls -> results), step/turn guard rails, turn trace; runs in its own thread | `TurnMixin` (mixin for App), `configure(**kw)` (values injected by necro.py) | core.inference (via app.agent), io.tools |
| core.agent | Agent loop (inference + tool execution): stream/complete/retry, sub-agent loop (delegate/consult), compact; delegates tool dispatch to `core.tool_dispatch` and re-exports `ToolDispatcher` for tests | `Agent(app, base, step_timeout, tools, sub_tools, swarm, swarm_up, agents_md, agents_md_path, provider=None, swarm_refresh=None)` (N253: `stream()` calls `swarm_refresh()` so the delegate/consult descriptions carry the live status), `provider_of(base)`, `ReplyError`, `parse_reply(raw)`, `content_of(msg)` (malformed-reply guards) | core.inference, io.tools, io.swarm, ui.subagent, core.tool_dispatch |
| core.tool_dispatch | Tool-call execution extracted from agent.py: parallel calls via ThreadPoolExecutor, untrusted tool-call boundary (`run_tool` returns an error string for a bad call, never raises), per-call block kinds and briefs | `ToolDispatcher(agent)`, `_args_of(c)`, `_brief(c)`, `_kind(c)` (kept on the dispatcher class; re-exported by core.agent for tests) | io.tools, core.inference |

## ui/ (rendering + sub-agent prompt)

| Module | Purpose | Public API | Dependencies |
|--------|---------|------------|--------------|
| ui.render | Text/Markdown rendering, SGR color codes, word wrap | `cw, sw, clean, chunks, fit, sgr, emit, inline, wrap_segs, diff_view, md_lines, menu_line, set_palette, fg, bg, USER, TEXT, ACCENT, MUTED, ERROR, TELEGRAM` | core.palette |
| ui.subagent | Sub-agent prompt and live progress | `RULES`, `skills_hint(index)`, `subagent_prompt(model, cwd, agents_md, agents_md_path, skills_index, tools)`, `progress_head(agent, step, max_steps, elapsed, kind)` | os, time |
| ui.view | TUI view: block rendering (incl. the recall kind), screen drawing, input wrapping, incremental-draw cache | `ViewMixin` (mixin for App), `configure(**kw)`, `git_branch` | ui.render |
| ui.keys | Key handling: key dispatch, TAB completion, history navigation, CSI sequences, mouse mode, raw input feed | `KeyHandler` (mixin for App), `MOUSE_ON`, `MOUSE_OFF` | none (stdlib) |

## io/ (outside world: network, shell, messaging)

| Module | Purpose | Public API | Dependencies |
|--------|---------|------------|--------------|
| io.api | Peer discovery (HTTP, sibling instances; the discovery file publishes id/host/ip/port/token/model/url and is written via `io.tools.atomic_write` with mode 0600), multi-hop chain state (hops/budget in queue + worker), parent-child claims (N226) | `local_ip, peer_instances, peer_health, peer_busy, peer_prompt, peer_claim, peer_excluded_ids, PeerAPI(..., model, url)` + `announce(model, url)` (rewrites the discovery file, e.g. after /model), `OWN_ID` | http.server, pathlib |
| io.swarm | Swarm delegation (agent list with optional per-agent `provider`, loop check, URL resolve) | `from_env, parse, resolve, agents_str(swarm, up=None)` (optional live status tags `[on]`/`[off]`/`[?]`, N253), `find, check_once, check_loop` | collections, urllib.parse, core.providers |
| io.tg | Telegram bot integration (polling, queues) | `TelegramBot` | none |
| io.tools | Shell tools (bash, grep, read_file, write_file, edit_file); every long wait polls the turn's stop event in short slices; `read_file` reads BOUNDED (line by line + char budget), `atomic_write` is the one write-through-tmp helper (mode optional) | `run_bash, run_grep, read_file, write_file, edit_file, atomic_write, stop_hit, wait_slices, kill_group, cap_text, BASH_TIMEOUT, GREP_TIMEOUT, TOOL_OUT_CAP, CONTENT_CAP, GREP_MAX_COUNT` | modules.ui.render, modules.core.filelock |

## Import Boundaries

- **Core (necro.py)** must **never** import `modules.io.tg` or `modules.io.api` top-level.
- Both are imported **lazily**: `modules.io.api` in `peer_refresh()` and `main()`, `modules.io.tg` in `main()`.
- `modules.io.tools` imports `modules.ui.render` (SGR colors in tool output).
- `modules.core.agent` imports `modules.io.tools`/`modules.io.swarm` top-level and `modules.io.api` lazily (peer tool) – exception to the layer rule: the agent loop is the only core component that calls outside-world tools.
- Layer direction: core <- ui <- io (io may import ui, never the other way around).
