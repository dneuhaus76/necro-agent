"""Config loading and pure setting helpers for NECRO.

Pure functions only - no module-level state. necro.py calls build_settings()
once at startup and re-exports the results as globals, so importing the top
level module keeps working unchanged."""
import json
import os
import re
import sys
from pathlib import Path


def db_path() -> Path:
    """One config point for the DB location: NECRO_DB wins, else data/necro.db
    next to the project root. All default-path derivation (fault log, greet
    flag) must go through this function - duplicated expressions drift apart."""
    env = os.environ.get("NECRO_DB")
    if env:
        return Path(env)
    # modules/bootstrap/config.py -> repo root is two levels up
    return Path(__file__).resolve().parents[2] / "data" / "necro.db"


def read_version(script_dir: Path) -> str:
    """Read the version from the VERSION file next to the script.
    Exits with a precise message when missing or empty - a wrong version in
    logs is worse than no start."""
    p = script_dir / "VERSION"
    try:
        v = p.read_text().strip()
    except OSError:
        sys.exit(f"necro: VERSION file not found: {p}")
    if not v:
        sys.exit(f"necro: VERSION file is empty: {p}")
    return v


def load_cfg(script_dir: Path):
    """necro.cfg (JSON); env vars take precedence over every value in the file.
    Search order: NECRO_CFG (exact path) > cwd > script dir > XDG config dir
    ($XDG_CONFIG_HOME/necro, default ~/.config/necro) > ~/necro.cfg (legacy).
    The first file found is used, the others are not merged. No recursive search."""
    if env := os.environ.get("NECRO_CFG"):
        candidates = [Path(env)]
    else:
        candidates = [Path.cwd() / "necro.cfg", script_dir / "necro.cfg",
                      Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
                      / "necro" / "necro.cfg",
                      Path.home() / "necro.cfg"]
    for p in candidates:
        if p.is_file():
            try:
                data = json.loads(p.read_text())
            except ValueError as e:
                print(f"necro: necro.cfg invalid: {e}", file=sys.stderr)
                continue
            if not isinstance(data, dict):  # a JSON list/scalar would break CFG.get() later
                print(f"necro: necro.cfg must be a JSON object: {p}", file=sys.stderr)
                continue
            return str(p), data
    return None, {}


def int_setting(env: str, cfg_key: str, default, cfg=None):
    """Int setting: env wins over cfg; fail fast with a precise message on bad values.
    The value is NOT printed (it could be a secret pasted into the wrong env var)."""
    v = os.environ.get(env)
    if v is None and cfg is not None:
        v = cfg.get(cfg_key, default)
    if v is None:  # no env, no cfg entry -> default (may still be bad: int() guards)
        return default if isinstance(default, int) else int(default)
    try:
        return int(v)
    except (TypeError, ValueError):
        sys.exit(f"necro: {env} (or cfg '{cfg_key}') is not an integer (got {type(v).__name__})")


def flag_setting(env: str, cfg_key: str, default, cfg=None):
    """Boolean setting: env wins over cfg; '0'/'off'/'false'/'' are off."""
    v = os.environ.get(env)
    if v is None and cfg is not None:
        v = cfg.get(cfg_key)
    if v is None:
        return default
    return str(v).strip().lower() not in ("0", "off", "false", "")


def cap_norm(name):
    """Model names reach us as 'Qwen3-8-Q8_0.gguf', 'Qwen3.8-27B-Swift' or
    'Qwen3_8': separators and case differ between config and server, the model
    does not. Normalising both sides makes one entry hit all spellings."""
    return re.sub(r"[-._\s]+", "-", str(name).strip().lower())


def cap_key(model, ctx_models: dict):
    """The 'ctx_models' key that applies to 'model', or None. Order: exact match,
    then the longest key that prefixes the model id ('qwen3-8' -> 'qwen3-8-...gguf'),
    then the catch-all '*'. Keys starting with '_' are cfg comments, not entries."""
    entries = {k: v for k, v in ctx_models.items() if isinstance(k, str) and not k.startswith("_")}
    if not entries:
        return None
    keys = {cap_norm(k): k for k in entries}
    m = cap_norm(model)
    if m in keys:
        return keys[m]
    prefix = max((k for k in keys if m.startswith(k)), key=len, default=None)
    if prefix is not None:
        return keys[prefix]
    return "*" if "*" in entries else None


def cap(model, ctx_models: dict, ctx):
    """Context window to use for 'model': the cfg cap from 'ctx_models' when one
    matches, else the server-reported 'ctx'. Matching is separator/case tolerant
    (see cap_key); a cap never raises the window above the server value.
    Invalid values (not an int, <= 0) are ignored - never cap to nothing."""
    key = cap_key(model, ctx_models)
    if key is None:
        return ctx
    try:
        v = int(ctx_models[key])
    except (TypeError, ValueError):
        return ctx
    if v <= 0:
        return ctx
    return min(v, ctx) if ctx > 0 else v  # the server window stays the hard limit


def num(n):
    """Thousands separator as used in de_CH: 12'345 (plain ASCII, TG-safe)."""
    return f"{int(n):,}".replace(",", "'")
