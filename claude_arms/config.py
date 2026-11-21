"""Configuration from environment variables (documented in README.md, "Configuration").

Everything that weakens safety (host control, typing secrets) must be set by the
human in the environment that starts Claude Code - the model has no tool to change it.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import List, Mapping, Optional, Tuple

from . import keys as K

log = logging.getLogger("claude_arms")

DEFAULT_HOTKEY = "ctrl+alt+f12"

TRUE = {"1", "true", "yes", "on"}
FALSE = {"0", "false", "no", "off"}


def _bool(env: Mapping[str, str], key: str, default: bool) -> bool:
    v = env.get(key, "").strip().lower()
    if v in TRUE:
        return True
    if v in FALSE:
        return False
    return default


def _int(env: Mapping[str, str], key: str, default: int, lo: int, hi: int) -> int:
    v = env.get(key, "").strip()
    try:
        n = int(v) if v else default
    except ValueError:
        n = default
    return max(lo, min(hi, n))


def valid_hotkey(value: str) -> Tuple[str, Optional[str]]:
    """(hotkey, warning): an empty or invalid fail-safe hotkey falls back to the default, never to "off"."""
    v = (value or "").strip()
    if not v:
        return DEFAULT_HOTKEY, ("ARMS_FAILSAFE_HOTKEY is empty; the fail-safe hotkey cannot be turned off, "
                                "using %s" % DEFAULT_HOTKEY)
    try:
        K.parse_combo(v)
    except K.KeySpecError as e:
        return DEFAULT_HOTKEY, "ARMS_FAILSAFE_HOTKEY=%r is invalid (%s); using %s" % (v[:40], e, DEFAULT_HOTKEY)
    return v, None


def default_state_dir(env: Mapping[str, str]) -> str:
    base = env.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), ".local", "state")
    return os.path.join(base, "claude-arms")


@dataclass
class Config:
    allow_host: bool = False
    target: str = "world"
    max_side: int = 1280
    auto_screenshot: bool = True
    settle_ms: int = 400
    draw_cursor: bool = True
    rate_per_minute: int = 120
    rate_burst: int = 20
    state_dir: str = ""
    audit_log: str = ""
    audit_screenshots: bool = False
    failsafe_corner: bool = True
    failsafe_hotkey: str = DEFAULT_HOTKEY
    yield_to_human: bool = True
    allow_secrets: bool = False
    world_url: str = ""
    world_token: str = ""
    world_start_timeout: int = 180
    sandbox_memory_mb: int = 4096
    sandbox_vgpu: bool = False
    guest_port: int = 47801
    guest_bind: str = "auto"
    extra: dict = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)  # shown in world_status and logged at startup

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Config":
        env = os.environ if env is None else env
        state_dir = env.get("ARMS_STATE_DIR") or default_state_dir(env)
        token = env.get("ARMS_WORLD_TOKEN", "").strip()
        token_file = env.get("ARMS_WORLD_TOKEN_FILE", "").strip()
        if not token and token_file:
            try:
                with open(token_file, encoding="utf-8") as f:
                    token = f.read(4096).strip()
            except OSError:
                token = ""
        target = env.get("ARMS_TARGET", "world").strip().lower() or "world"
        warnings: List[str] = []
        hotkey = DEFAULT_HOTKEY
        if "ARMS_FAILSAFE_HOTKEY" in env:
            hotkey, warning = valid_hotkey(env["ARMS_FAILSAFE_HOTKEY"])
            if warning:
                log.warning(warning)
                warnings.append(warning)
        return cls(
            allow_host=_bool(env, "ARMS_ALLOW_HOST", False),
            target=target if target in ("world", "host") else "world",
            max_side=_int(env, "ARMS_MAX_SIDE", 1280, 256, 4096),
            auto_screenshot=_bool(env, "ARMS_AUTO_SCREENSHOT", True),
            settle_ms=_int(env, "ARMS_SETTLE_MS", 400, 0, 10000),
            draw_cursor=_bool(env, "ARMS_DRAW_CURSOR", True),
            rate_per_minute=_int(env, "ARMS_RATE_LIMIT", 120, 1, 6000),
            rate_burst=_int(env, "ARMS_RATE_BURST", 20, 1, 1000),
            state_dir=state_dir,
            audit_log=env.get("ARMS_AUDIT_LOG") or os.path.join(state_dir, "audit.jsonl"),
            audit_screenshots=_bool(env, "ARMS_AUDIT_SCREENSHOTS", False),
            failsafe_corner=_bool(env, "ARMS_FAILSAFE_CORNER", True),
            failsafe_hotkey=hotkey,
            yield_to_human=_bool(env, "ARMS_YIELD_TO_HUMAN", True),
            allow_secrets=_bool(env, "ARMS_ALLOW_SECRETS", False),
            world_url=env.get("ARMS_WORLD_URL", "").strip(),
            world_token=token,
            world_start_timeout=_int(env, "ARMS_WORLD_START_TIMEOUT", 180, 10, 1800),
            sandbox_memory_mb=_int(env, "ARMS_SANDBOX_MEMORY_MB", 4096, 1024, 65536),
            sandbox_vgpu=_bool(env, "ARMS_SANDBOX_VGPU", False),
            guest_port=_int(env, "ARMS_GUEST_PORT", 47801, 1024, 65535),
            guest_bind=env.get("ARMS_GUEST_BIND", "auto").strip() or "auto",
            warnings=warnings,
        )
