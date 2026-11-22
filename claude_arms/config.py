"""Configuration from environment variables (documented in README.md, "Configuration").

Everything that weakens safety (host control, typing secrets) must be set by the
human in the environment that starts Claude Code - the model has no tool to change it.
"""

from __future__ import annotations

import logging
import os
import re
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


TOKEN_MIN, TOKEN_MAX = 32, 512
TOKEN_FILE_MAX = 4096  # bytes; a token file is one short line


# RFC 6750 "b64token": what a Bearer token may contain. The guest's own tokens (secrets.token_urlsafe) fit it;
# JSON, INI or XML files (quotes, braces, colons, spaces) do not, so they are never sent as a token.
_B64TOKEN = re.compile(r"[A-Za-z0-9._~+/-]+=*")


def token_problem(token: str) -> Optional[str]:
    """Why ``token`` is not a guest-agent token, or None: it must be 32-512 characters of the Bearer-token
    alphabet (letters, digits and - . _ ~ + / with optional trailing =)."""
    if not TOKEN_MIN <= len(token) <= TOKEN_MAX:
        return "it must be %d-%d characters long (got %d)" % (TOKEN_MIN, TOKEN_MAX, len(token))
    if not _B64TOKEN.fullmatch(token):
        return ("it may contain only letters, digits and - . _ ~ + / (trailing = allowed), no spaces, quotes or "
                "line breaks")
    return None


def is_absolute_local(path: str, nt: Optional[bool] = None) -> bool:
    """An absolute path on a local drive: ``C:\\...`` on Windows, ``/...`` elsewhere. Relative paths (resolved
    against whatever folder Claude Code was started in), drive-relative ``\\x`` / ``C:x`` and network paths
    (``\\\\server\\share``, ``//server``: opening one sends this user's NTLM credentials to that server) are not."""
    nt = (os.name == "nt") if nt is None else nt
    if nt:
        return len(path) >= 3 and path[0].isascii() and path[0].isalpha() and path[1] == ":" and path[2] in "\\/"
    return path.startswith("/") and not path.startswith("//")


def _decode_token_bytes(raw: bytes) -> str:
    """Text of a token file: UTF-8 (a BOM is dropped) or UTF-16 with BOM (what PowerShell 5.1's ``>`` and
    ``Out-File`` write). Raises ValueError for anything else."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw[3:].decode("utf-8")
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    return raw.decode("utf-8")


def read_token_file(path: str) -> Tuple[str, Optional[str]]:
    """(token, problem) for ``ARMS_WORLD_TOKEN_FILE``. The file's content is sent as a Bearer token to the
    world URL, so only an absolute local path to a small file holding exactly one token-shaped line is used -
    never e.g. a credentials file named by a repository's settings. The problem text never quotes the file."""
    what = "ARMS_WORLD_TOKEN_FILE"
    if not is_absolute_local(path):
        return "", ("%s must be an absolute path on a local drive (got %r); relative and network paths are "
                    "refused" % (what, path[:200]))
    try:
        with open(path, "rb") as f:
            raw = f.read(TOKEN_FILE_MAX + 1)
    except OSError as e:
        return "", "%s cannot be read (%s)" % (what, e.strerror or type(e).__name__)
    if len(raw) > TOKEN_FILE_MAX:
        return "", "%s is larger than %d bytes, so it is not a token file; it was not used" % (what, TOKEN_FILE_MAX)
    try:
        token = _decode_token_bytes(raw).strip()
    except (UnicodeDecodeError, ValueError):
        return "", "%s is not UTF-8 or UTF-16 (with BOM) text; it was not used" % what
    problem = token_problem(token)
    if problem:
        return "", "%s does not hold a guest-agent token (%s); it was not used" % (what, problem)
    return token, None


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
    world_token_error: Optional[str] = None  # why ARMS_WORLD_TOKEN(_FILE) was not used
    world_allow_public: bool = False  # ARMS_WORLD_ALLOW_PUBLIC: ARMS_WORLD_URL may be a non-private address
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
        warnings: List[str] = []
        token_error: Optional[str] = None
        token = env.get("ARMS_WORLD_TOKEN", "").strip()
        token_file = env.get("ARMS_WORLD_TOKEN_FILE", "").strip()
        if token:
            problem = token_problem(token)
            if problem:
                token, token_error = "", "ARMS_WORLD_TOKEN is not a guest-agent token (%s); it was not used" % problem
        elif token_file:
            token, token_error = read_token_file(token_file)
        if token_error:
            log.warning("%s", token_error)
            warnings.append(token_error)
        allow_public = _bool(env, "ARMS_WORLD_ALLOW_PUBLIC", False)
        if allow_public:
            w = ("ARMS_WORLD_ALLOW_PUBLIC=1: ARMS_WORLD_URL may be a public (non-private) address, and the world "
                 "token is sent there. Unset it unless you set it yourself on purpose.")
            log.warning("%s", w)
            warnings.append(w)
        target = env.get("ARMS_TARGET", "world").strip().lower() or "world"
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
            world_token_error=token_error,
            world_allow_public=allow_public,
            world_start_timeout=_int(env, "ARMS_WORLD_START_TIMEOUT", 180, 10, 1800),
            sandbox_memory_mb=_int(env, "ARMS_SANDBOX_MEMORY_MB", 4096, 1024, 65536),
            sandbox_vgpu=_bool(env, "ARMS_SANDBOX_VGPU", False),
            guest_port=_int(env, "ARMS_GUEST_PORT", 47801, 1024, 65535),
            guest_bind=env.get("ARMS_GUEST_BIND", "auto").strip() or "auto",
            warnings=warnings,
        )
