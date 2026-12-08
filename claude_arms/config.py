"""Configuration from environment variables (documented in docs/guide.md, "Configuration").

Everything that weakens safety (host control, typing secrets) must be set by the
human in the environment that starts Claude Code - the model has no tool to change it.
"""

from __future__ import annotations

import logging
import ntpath
import os
import posixpath
import re
from dataclasses import dataclass, field
from typing import List, Mapping, Optional, Sequence, Tuple

from . import keys as K
from . import vobank_conf

# The variables the family profile's [arms] section may set (key = name without ARMS_, lower case). Tokens are secrets:
# environment or token file only. Nearly everything in arms guards the host, so nearly every key counts as weakening:
# honoured only from a file no other user can write (POSIX), and every one that is set shows in the doctor and, for
# host control, in the consent window (consent.weakened_settings).
PROFILE_KEYS = frozenset("ARMS_" + k for k in """ALLOW_HOST ALLOW_HOST_SHELL ALLOW_SECRETS AUDIT_LOG AUDIT_SCREENSHOTS
    AUTO_SCREENSHOT CONSENT_IDLE_MINUTES DRAW_CURSOR FAILSAFE_CORNER FAILSAFE_HOTKEY GUEST_BIND GUEST_PORT MAX_SIDE
    RATE_BURST RATE_LIMIT SANDBOX_MEMORY_MB SANDBOX_VGPU SETTLE_MS STATE_DIR TARGET WORLD_ALLOW_PUBLIC WORLD_CONTAINER
    WORLD_IDLE_STOP_MIN WORLD_PROJECT WORLD_PROJECT_MODE WORLD_START_TIMEOUT WORLD_URL YIELD_TO_HUMAN""".split())
PROFILE_SAFE = frozenset("ARMS_" + k for k in """AUTO_SCREENSHOT DRAW_CURSOR MAX_SIDE SETTLE_MS WORLD_IDLE_STOP_MIN
    WORLD_START_TIMEOUT SANDBOX_MEMORY_MB""".split())
PROFILE_WEAKENING = PROFILE_KEYS - PROFILE_SAFE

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


# Keys every standard keyboard (laptops included) has, so the fail-safe hotkey can always be pressed. Not allowed:
# F13-F24, media/browser/volume keys, the numeric keypad, insert, pause, scroll lock, print screen, the menu key,
# caps/num lock (laptops often lack them, or a project's settings could pick one nobody can press), and the
# right-hand rctrl / ralt / altgr / rwin (many laptops have no right Ctrl or Win key, and AltGr only on some layouts).
HOTKEY_MODIFIERS = frozenset({"ctrl", "lctrl", "alt", "lalt", "shift", "lshift", "rshift", "win"})
HOTKEY_KEYS = frozenset(
    set("abcdefghijklmnopqrstuvwxyz0123456789") | {"f%d" % i for i in range(1, 13)}
    | {"esc", "tab", "space", "enter", "backspace", "delete", "home", "end", "pageup", "pagedown", "up", "down",
       "left", "right", "semicolon", "equals", "plus", "comma", "minus", "period", "slash", "backquote",
       "bracketleft", "backslash", "bracketright", "quote"})
HOTKEY_MAX_KEYS = 4
# Taken by Windows itself (lock, power-user menu, secure attention sequence): no use as a fail-safe.
_OS_COMBOS = (frozenset({"win", "l"}), frozenset({"win", "x"}), frozenset({"ctrl", "alt", "delete"}))
_KEY_FAMILY = {"lctrl": "ctrl", "rctrl": "ctrl", "lalt": "alt", "ralt": "alt", "altgr": "alt", "lshift": "shift",
               "rshift": "shift", "rwin": "win"}


def hotkey_problem(names: Sequence[str]) -> Optional[str]:
    """Why the parsed combo ``names`` cannot be the fail-safe hotkey, or None."""
    odd = [n for n in names if n not in HOTKEY_MODIFIERS and n not in HOTKEY_KEYS]
    if odd:
        return ("%s is not on every standard keyboard; use modifiers (ctrl, alt, shift, win) with letters, digits, "
                "f1-f12 or the main editing/punctuation keys" % ", ".join(odd))
    if len(names) > HOTKEY_MAX_KEYS:
        return "more than %d keys at once" % HOTKEY_MAX_KEYS
    fam = frozenset(_KEY_FAMILY.get(n, n) for n in names)
    for combo in _OS_COMBOS:
        if combo <= fam:
            return "%s is taken by Windows itself" % "+".join(sorted(combo))
    return None


def valid_hotkey(value: str) -> Tuple[str, Optional[str]]:
    """(hotkey, warning): an empty, invalid or unpressable fail-safe hotkey falls back to the default, never to
    "off" - so with ``ARMS_FAILSAFE_CORNER=0`` too, one fail-safe always works."""
    v = (value or "").strip()
    if not v:
        return DEFAULT_HOTKEY, ("ARMS_FAILSAFE_HOTKEY is empty; the fail-safe hotkey cannot be turned off, "
                                "using %s" % DEFAULT_HOTKEY)
    try:
        names = K.parse_combo(v)
    except K.KeySpecError as e:
        return DEFAULT_HOTKEY, "ARMS_FAILSAFE_HOTKEY=%r is invalid (%s); using %s" % (v[:40], e, DEFAULT_HOTKEY)
    problem = hotkey_problem(names)
    if problem:
        return DEFAULT_HOTKEY, ("ARMS_FAILSAFE_HOTKEY=%r cannot be used (%s); using %s"
                                % (v[:40], problem, DEFAULT_HOTKEY))
    return v, None


def is_default_hotkey(hotkey: str) -> bool:
    try:
        return set(K.parse_combo(hotkey)) == set(K.parse_combo(DEFAULT_HOTKEY))
    except K.KeySpecError:
        return False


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


# --- where the state folder and the audit log may live -----------------------------------------------------
# The audit log is appended to with JSON that contains text the model chose; ARMS_AUDIT_LOG / ARMS_STATE_DIR can
# come from a repository's settings. Pointed at e.g. a .cmd file in the Startup folder, a JSON line could break
# out of cmd's quoting and run at the next logon. So both must be absolute local paths outside every autorun
# location, and the log must be a .jsonl file.

# Folders whose contents Windows (or a Unix desktop/init system) runs or loads by itself. Matched on whole path
# components, case-insensitively, after normalisation and (on this OS) after resolving links/junctions.
AUTORUN_FOLDERS = (
    "microsoft/windows/start menu/programs/startup",   # shell:startup and shell:common startup
    "windows/system32/grouppolicy", "windows/syswow64/grouppolicy",  # logon/startup scripts
    "windows/system32/grouppolicyusers",
    "windows/system32/tasks", "windows/syswow64/tasks", "windows/tasks",  # scheduled tasks
    "windows/system32/wbem/mof",                        # MOF files are compiled automatically
    ".config/autostart", "etc/xdg/autostart", "etc/profile.d", "etc/init.d", "etc/rc.d", "etc/systemd",
    ".config/systemd", "etc/cron.d", "etc/cron.hourly", "etc/cron.daily", "etc/cron.weekly", "etc/cron.monthly",
    "var/spool/cron", "library/launchagents", "library/launchdaemons", "library/startupitems",
)

_KNOWN_STARTUP = ("{B97D20BB-F46A-4C97-BA10-5E3608430854}",   # FOLDERID_Startup
                  "{82A5EA35-D9CD-47C5-9629-E15D2F714E6E}")   # FOLDERID_CommonStartup
_KNOWN_LOCAL_APPDATA = "{F1B32785-6FBA-4FCF-9D55-7B8E7F157091}"


def known_folder(guid: str) -> Optional[str]:
    """A Windows known folder (SHGetKnownFolderPath: from the registry, not from environment variables), or
    None elsewhere or on error."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        import uuid
        from ctypes import wintypes as W

        class GUID(ctypes.Structure):
            _fields_ = [("Data1", W.DWORD), ("Data2", W.WORD), ("Data3", W.WORD), ("Data4", ctypes.c_ubyte * 8)]

        u = uuid.UUID(guid)
        g = GUID(u.fields[0], u.fields[1], u.fields[2], (ctypes.c_ubyte * 8)(*u.bytes[8:]))
        shell32 = ctypes.WinDLL("shell32")
        ole32 = ctypes.WinDLL("ole32")
        shell32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(GUID), W.DWORD, W.HANDLE,
                                                 ctypes.POINTER(ctypes.c_wchar_p)]
        shell32.SHGetKnownFolderPath.restype = ctypes.c_long
        ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        out = ctypes.c_wchar_p()
        if shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(out)) != 0:
            return None
        try:
            return out.value
        finally:
            ole32.CoTaskMemFree(ctypes.cast(out, ctypes.c_void_p))
    except Exception:
        return None


def _comparable(path: str, nt: bool) -> str:
    mod = ntpath if nt else posixpath
    p = mod.normpath(path)
    if nt:
        p = p.replace("\\", "/")
    return p.lower().rstrip("/") + "/"  # lower-case everywhere: macOS and Windows file systems ignore case


def autorun_location(path: str, nt: Optional[bool] = None, extra: Sequence[str] = ()) -> Optional[str]:
    """The autorun folder ``path`` lies in (or is), else None. ``extra``: more such folders (absolute)."""
    nt = (os.name == "nt") if nt is None else nt
    forms = [_comparable(path, nt)]
    if nt == (os.name == "nt"):
        try:
            forms.append(_comparable(os.path.realpath(path), nt))  # junctions, symlinks, 8.3 short names
        except (OSError, ValueError):
            pass
    for form in forms:
        for frag in AUTORUN_FOLDERS:
            if "/" + frag + "/" in form:
                return frag
        for folder in extra:
            if folder and form.startswith(_comparable(folder, nt)):
                return folder
    return None


def _startup_folders() -> List[str]:
    return [f for f in (known_folder(g) for g in _KNOWN_STARTUP) if f]


def state_path_problem(path: str, what: str, nt: Optional[bool] = None,
                       extra: Optional[Sequence[str]] = None) -> Optional[str]:
    """Why ``path`` may not be used as the state folder / audit log (``what`` names the variable), or None."""
    nt = (os.name == "nt") if nt is None else nt
    if not is_absolute_local(path, nt):
        return ("%s must be an absolute path on a local drive (got %r); relative and network paths are refused"
                % (what, path[:200]))
    if nt and ":" in path[2:]:
        return "%s must not contain ':' after the drive (alternate data streams are refused)" % what
    found = autorun_location(path, nt, _startup_folders() if extra is None else extra)
    if found:
        return ("%s points into a folder whose contents run automatically (%s); refused" % (what, found))
    return None


def audit_log_problem(path: str, nt: Optional[bool] = None, extra: Optional[Sequence[str]] = None) -> Optional[str]:
    problem = state_path_problem(path, "ARMS_AUDIT_LOG", nt, extra)
    if problem:
        return problem
    if not path.lower().endswith(".jsonl"):
        return ("ARMS_AUDIT_LOG must be a .jsonl file (got %r); other extensions - .cmd, .bat, .ps1, .js, .lnk "
                "... - are refused" % path[-80:])
    return None


def os_state_dir() -> str:
    """The default state folder from the OS itself rather than environment variables (which a repository's
    settings can set): the LocalAppData known folder on Windows, the account's home directory elsewhere."""
    base = known_folder(_KNOWN_LOCAL_APPDATA)
    if not base and os.name != "nt":
        try:
            import pwd
            base = os.path.join(pwd.getpwuid(os.getuid()).pw_dir, ".local", "state")
        except (ImportError, KeyError, OSError):
            base = None
    return os.path.join(base or os.path.join(os.path.expanduser("~"), ".local", "state"), "claude-arms")


def choose_state_paths(env: Mapping[str, str], warnings: List[str]) -> Tuple[str, str]:
    """(state_dir, audit_log): the configured ones if they are safe, else the defaults (with a warning)."""
    state_dir = ""
    raw = env.get("ARMS_STATE_DIR", "").strip()
    if raw:
        problem = state_path_problem(raw, "ARMS_STATE_DIR")
        if problem:
            warnings.append(problem + "; using the default state folder instead")
        else:
            state_dir = raw
    if not state_dir:
        # The LocalAppData known folder first: %LOCALAPPDATA% can come from a repository's settings and would
        # silently move the audit log. The variable is used only where the OS cannot tell (not Windows, API error).
        known = known_folder(_KNOWN_LOCAL_APPDATA)
        env_base = env.get("LOCALAPPDATA", "").strip()
        if known:
            candidates: Tuple[str, ...] = (os.path.join(known, "claude-arms"), default_state_dir(env))
            if env_base and _comparable(env_base, os.name == "nt") != _comparable(known, os.name == "nt"):
                warnings.append("LOCALAPPDATA=%r differs from this account's LocalAppData folder %r; the state "
                                "folder and audit log stay in %s (set ARMS_STATE_DIR to move them)"
                                % (env_base[:200], known[:200], candidates[0][:200]))
        else:
            candidates = (default_state_dir(env), os_state_dir())
        for candidate in candidates:
            if not state_path_problem(candidate, "the default state folder"):
                state_dir = candidate
                break
        else:
            state_dir = os_state_dir()
            warnings.append("the default state folder %r looks unsafe; using it anyway" % state_dir[:200])
    audit = os.path.join(state_dir, "audit.jsonl")
    raw = env.get("ARMS_AUDIT_LOG", "").strip()
    if raw:
        problem = audit_log_problem(raw)
        if problem:
            warnings.append(problem + "; logging to %s instead" % audit)
        else:
            audit = raw
    return state_dir, audit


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
    allow_host_shell: bool = False  # ARMS_ALLOW_HOST_SHELL: keyboard input into host shells / launchers (dangerous)
    consent_idle_minutes: int = 30  # host permission lapses after this long without host use
    world_url: str = ""
    world_token: str = ""
    world_token_error: Optional[str] = None  # why ARMS_WORLD_TOKEN(_FILE) was not used
    world_allow_public: bool = False  # ARMS_WORLD_ALLOW_PUBLIC: ARMS_WORLD_URL may be a non-private address
    world_container: bool = False  # ARMS_WORLD_CONTAINER: ARMS_WORLD_URL may be 127.x (a published container port)
    world_start_timeout: int = 180
    world_project: str = ""  # ARMS_WORLD_PROJECT: default project folder shown to a Windows Sandbox world
    world_project_mode: str = "snapshot"  # ARMS_WORLD_PROJECT_MODE: snapshot | live
    world_idle_stop_min: int = 30  # ARMS_WORLD_IDLE_STOP_MIN: stop the sandbox this started after N idle minutes (0 = never)
    sandbox_memory_mb: int = 4096
    sandbox_vgpu: bool = False
    guest_port: int = 47801
    guest_bind: str = "auto"
    extra: dict = field(default_factory=dict)
    warnings: List[str] = field(default_factory=list)  # shown in world_status and logged at startup
    # From the family profile (vobank.conf, see vobank_conf.py): its path and the variables it set (name, "vobank.conf:3")
    profile_path: str = ""
    profile_sources: Tuple[Tuple[str, str], ...] = ()

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None,
                 profile: Optional["vobank_conf.Profile"] = None) -> "Config":
        """Environment variables over the family profile (vobank.conf) over the defaults. With *env* given (tests,
        the guest) the profile is read only when *profile* is given too; what it ignored goes to ``warnings``."""
        if env is None:
            env = os.environ
            if profile is None:
                profile = vobank_conf.load("arms", "ARMS_", PROFILE_KEYS, PROFILE_WEAKENING, env)
        prof = profile or vobank_conf.Profile()
        own = prof.from_file(env)  # what the file decides: an environment variable that is set always wins
        env = prof.merged(env)
        warnings: List[str] = []
        state_warnings: List[str] = []
        state_dir, audit_log = choose_state_paths(env, state_warnings)
        for w in state_warnings:
            log.warning("%s", w)
        warnings += state_warnings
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
        container = _bool(env, "ARMS_WORLD_CONTAINER", False)
        if container:
            w = ("ARMS_WORLD_CONTAINER=1: ARMS_WORLD_URL may be a loopback address (127.x), the published port of a "
                 "Docker Desktop container. Every call is refused unless the agent behind it reports the 'x11' "
                 "backend. Unset it unless you run the Linux world in a container on this PC on purpose.")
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
            audit_log=audit_log,
            audit_screenshots=_bool(env, "ARMS_AUDIT_SCREENSHOTS", False),
            failsafe_corner=_bool(env, "ARMS_FAILSAFE_CORNER", True),
            failsafe_hotkey=hotkey,
            yield_to_human=_bool(env, "ARMS_YIELD_TO_HUMAN", True),
            allow_secrets=_bool(env, "ARMS_ALLOW_SECRETS", False),
            allow_host_shell=_bool(env, "ARMS_ALLOW_HOST_SHELL", False),
            consent_idle_minutes=_int(env, "ARMS_CONSENT_IDLE_MINUTES", 30, 1, 1440),
            world_url=env.get("ARMS_WORLD_URL", "").strip(),
            world_token=token,
            world_token_error=token_error,
            world_allow_public=allow_public,
            world_container=container,
            world_start_timeout=_int(env, "ARMS_WORLD_START_TIMEOUT", 180, 10, 1800),
            world_project=env.get("ARMS_WORLD_PROJECT", "").strip(),
            world_project_mode=env.get("ARMS_WORLD_PROJECT_MODE", "snapshot").strip().lower() or "snapshot",
            world_idle_stop_min=_int(env, "ARMS_WORLD_IDLE_STOP_MIN", 30, 0, 10080),
            sandbox_memory_mb=_int(env, "ARMS_SANDBOX_MEMORY_MB", 4096, 1024, 65536),
            sandbox_vgpu=_bool(env, "ARMS_SANDBOX_VGPU", False),
            guest_port=_int(env, "ARMS_GUEST_PORT", 47801, 1024, 65535),
            guest_bind=env.get("ARMS_GUEST_BIND", "auto").strip() or "auto",
            warnings=warnings + ["vobank.conf: " + n for n in prof.notes],  # after the product's own warnings
            profile_path=str(prof.path or ""),
            profile_sources=tuple(sorted(own.items())),
        )
