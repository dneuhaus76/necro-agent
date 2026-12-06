"""Derived startup settings for NECRO.

build_settings() reads the config once and returns a Settings object with all
derived values (base URL, model, timeouts, peer/swarm switches). necro.py binds
the fields to module globals - one config point, no duplicated values."""
import os
from dataclasses import dataclass, field


@dataclass
class Settings:
    cfg_path: str | None = None
    cfg: dict = field(default_factory=dict)
    base_url: str = "http://127.0.0.1:8080/v1"
    model: str = ""
    turn_max_steps: int = 150
    turn_timeout_s: int = 3600
    session_max_turns: int = 200
    ctx_fallback: int = 8192
    ctx_models: dict = field(default_factory=dict)
    peer_host: str = "127.0.0.1"
    peer_port: int = 0
    peer_turn_timeout_s: int = 600
    peer_max_hops: int = 1
    step_timeout_s: int = 300
    remote: bool = False
    peer_api: bool = False
    peer_turn_subagents: bool = False
    subagent_delegate: bool = False
    subagent_max_depth: int = 1
    max_output_tokens: int = 0
    remote_cfg: bool = False  # REMOTE before PEER_API was merged in (swarm resolution)


def build_settings(script_dir) -> Settings:
    """Resolve every setting from env (wins) and cfg, then validate the two
    values that turn a wrong config into cryptic runtime errors."""
    from modules.bootstrap.config import load_cfg, int_setting, flag_setting
    cfg_path, cfg = load_cfg(script_dir)
    s = Settings(cfg_path=cfg_path, cfg=cfg)

    s.base_url = os.environ.get("NECRO_BASE_URL", cfg.get("base_url", "http://127.0.0.1:8080/v1"))
    if not isinstance(s.base_url, str) or not s.base_url.startswith(("http://", "https://")):
        raise SystemExit("necro: bad base_url - expect http:// or https:// (cfg 'base_url' / NECRO_BASE_URL)")

    s.model = os.environ.get("NECRO_MODEL", cfg.get("model", ""))
    if not isinstance(s.model, str) or not s.model.strip():
        # fail fast: an empty model id turns every request into a cryptic 400
        raise SystemExit("necro: no model set - set 'model' in necro.cfg or NECRO_MODEL")

    s.turn_max_steps = int_setting("NECRO_TURN_MAX_STEPS", "turn_max_steps", 150, cfg)
    s.turn_timeout_s = int_setting("NECRO_TURN_TIMEOUT_S", "turn_timeout_s", 3600, cfg)
    s.session_max_turns = int_setting("NECRO_SESSION_MAX_TURNS", "session_max_turns", 200, cfg)
    s.ctx_fallback = int_setting("NECRO_CTX_FALLBACK", "ctx_fallback", 8192, cfg)
    cm = cfg.get("ctx_models")
    s.ctx_models = cm if isinstance(cm, dict) else {}

    s.peer_host = os.environ.get("NECRO_PEER_HOST", cfg.get("peer_host", "127.0.0.1"))
    s.peer_port = int_setting("NECRO_PEER_PORT", "peer_port", 0, cfg)
    s.peer_turn_timeout_s = int_setting("NECRO_PEER_TURN_TIMEOUT_S", "peer_turn_timeout_s", 600, cfg)
    s.peer_max_hops = int_setting("NECRO_PEER_MAX_HOPS", "peer_max_hops", 1, cfg)
    s.step_timeout_s = int_setting("NECRO_STEP_TIMEOUT_S", "step_timeout_s", 300, cfg)

    s.remote = flag_setting("NECRO_REMOTE", "remote", False, cfg)
    s.peer_api = flag_setting("NECRO_PEER_API", "peer_api", False, cfg)
    s.peer_turn_subagents = flag_setting("NECRO_PEER_TURN_SUBAGENTS", "peer_turn_subagents", False, cfg)
    s.subagent_delegate = flag_setting("NECRO_SUBAGENT_DELEGATE", "subagent_delegate", False, cfg)
    s.subagent_max_depth = int_setting("NECRO_SUBAGENT_MAX_DEPTH", "subagent_max_depth", 1, cfg)
    s.max_output_tokens = int_setting("NECRO_MAX_OUTPUT_TOKENS", "max_output_tokens", 0, cfg)

    # swarm resolution uses the original REMOTE value (PEER_API adds no swarm)
    s.remote_cfg = s.remote
    s.remote = s.remote or s.peer_api
    return s
