"""Derived startup settings for NECRO.

build_settings() reads the config once and returns a Settings object with all
derived values (base URL, model, timeouts, peer/swarm switches). necro.py binds
the fields to module globals - one config point, no duplicated values."""
import os
from dataclasses import dataclass, field


# SSOT defaults - defined once, shared by the dataclass fields and build_settings() below.
DEFAULT_BASE_URL = "http://127.0.0.1:8080/v1"
DEFAULT_PEER_HOST = "127.0.0.1"
DEFAULT_TURN_MAX_STEPS = 150
DEFAULT_TURN_TIMEOUT_S = 3600
DEFAULT_SESSION_MAX_TURNS = 200
DEFAULT_CTX_FALLBACK = 8192
DEFAULT_PEER_PORT = 0
DEFAULT_PEER_TURN_TIMEOUT_S = 600
DEFAULT_PEER_MAX_HOPS = 1
DEFAULT_STEP_TIMEOUT_S = 300
DEFAULT_SUBAGENT_MAX_DEPTH = 1
DEFAULT_MAX_OUTPUT_TOKENS = 0


@dataclass
class Settings:
    cfg_path: str | None = None
    cfg: dict = field(default_factory=dict)
    base_url: str = DEFAULT_BASE_URL
    model: str = ""
    turn_max_steps: int = DEFAULT_TURN_MAX_STEPS
    turn_timeout_s: int = DEFAULT_TURN_TIMEOUT_S
    session_max_turns: int = DEFAULT_SESSION_MAX_TURNS
    ctx_fallback: int = DEFAULT_CTX_FALLBACK
    ctx_models: dict = field(default_factory=dict)
    peer_host: str = DEFAULT_PEER_HOST
    peer_port: int = DEFAULT_PEER_PORT
    peer_turn_timeout_s: int = DEFAULT_PEER_TURN_TIMEOUT_S
    peer_max_hops: int = DEFAULT_PEER_MAX_HOPS
    step_timeout_s: int = DEFAULT_STEP_TIMEOUT_S
    remote: bool = False
    peer_api: bool = False
    peer_turn_subagents: bool = False
    subagent_delegate: bool = False
    subagent_max_depth: int = DEFAULT_SUBAGENT_MAX_DEPTH
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS
    remote_cfg: bool = False  # REMOTE before PEER_API was merged in (swarm resolution)


def build_settings(script_dir) -> Settings:
    """Resolve every setting from env (wins) and cfg, then validate the two
    values that turn a wrong config into cryptic runtime errors."""
    from modules.bootstrap.config import flag_setting, int_setting, load_cfg
    cfg_path, cfg = load_cfg(script_dir)
    s = Settings(cfg_path=cfg_path, cfg=cfg)

    s.base_url = os.environ.get("NECRO_BASE_URL", cfg.get("base_url", DEFAULT_BASE_URL))
    if not isinstance(s.base_url, str) or not s.base_url.startswith(("http://", "https://")):
        raise SystemExit("necro: bad base_url - expect http:// or https:// (cfg 'base_url' / NECRO_BASE_URL)")

    s.model = os.environ.get("NECRO_MODEL", cfg.get("model", ""))
    if not isinstance(s.model, str) or not s.model.strip():
        # fail fast: an empty model id turns every request into a cryptic 400
        raise SystemExit("necro: no model set - set 'model' in necro.cfg or NECRO_MODEL")

    s.turn_max_steps = int_setting("NECRO_TURN_MAX_STEPS", "turn_max_steps", DEFAULT_TURN_MAX_STEPS, cfg)
    s.turn_timeout_s = int_setting("NECRO_TURN_TIMEOUT_S", "turn_timeout_s", DEFAULT_TURN_TIMEOUT_S, cfg)
    s.session_max_turns = int_setting("NECRO_SESSION_MAX_TURNS", "session_max_turns", DEFAULT_SESSION_MAX_TURNS, cfg)
    s.ctx_fallback = int_setting("NECRO_CTX_FALLBACK", "ctx_fallback", DEFAULT_CTX_FALLBACK, cfg)
    cm = cfg.get("ctx_models")
    s.ctx_models = cm if isinstance(cm, dict) else {}

    s.peer_host = os.environ.get("NECRO_PEER_HOST", cfg.get("peer_host", DEFAULT_PEER_HOST))
    s.peer_port = int_setting("NECRO_PEER_PORT", "peer_port", DEFAULT_PEER_PORT, cfg)
    s.peer_turn_timeout_s = int_setting("NECRO_PEER_TURN_TIMEOUT_S", "peer_turn_timeout_s", DEFAULT_PEER_TURN_TIMEOUT_S, cfg)
    s.peer_max_hops = int_setting("NECRO_PEER_MAX_HOPS", "peer_max_hops", DEFAULT_PEER_MAX_HOPS, cfg)
    s.step_timeout_s = int_setting("NECRO_STEP_TIMEOUT_S", "step_timeout_s", DEFAULT_STEP_TIMEOUT_S, cfg)

    s.remote = flag_setting("NECRO_REMOTE", "remote", False, cfg)
    s.peer_api = flag_setting("NECRO_PEER_API", "peer_api", False, cfg)
    s.peer_turn_subagents = flag_setting("NECRO_PEER_TURN_SUBAGENTS", "peer_turn_subagents", False, cfg)
    s.subagent_delegate = flag_setting("NECRO_SUBAGENT_DELEGATE", "subagent_delegate", False, cfg)
    s.subagent_max_depth = int_setting("NECRO_SUBAGENT_MAX_DEPTH", "subagent_max_depth", DEFAULT_SUBAGENT_MAX_DEPTH, cfg)
    s.max_output_tokens = int_setting("NECRO_MAX_OUTPUT_TOKENS", "max_output_tokens", DEFAULT_MAX_OUTPUT_TOKENS, cfg)

    # swarm resolution uses the original REMOTE value (PEER_API adds no swarm)
    s.remote_cfg = s.remote
    s.remote = s.remote or s.peer_api
    return s
