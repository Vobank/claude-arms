"""Showing the world your project: validation of the folder and the copy rules.

The folder is mapped into Windows Sandbox READ-ONLY at ``C:\\project``. Mode ``snapshot`` (the default) first makes a
filtered copy on the host (:func:`make_snapshot`: secret files, credential folders, links, ``.git`` and dependency
folders left out), maps THAT read-only, and the sandbox's boot script copies it into the writable
``C:\\work\\project`` (:func:`guest_copy`), so builds and dev servers run in the world. Mode ``live`` maps the real
folder read-only. Nothing is ever mapped writable, so the guest agent cannot write back to the host through it.
"""

from __future__ import annotations

import fnmatch
import json
import ntpath
import os
import re
import stat
import sys
import time
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

SB_PROJECT = "C:\\project"
SB_WORK = "C:\\work\\project"
COPY_STATUS = "project-copy.json"  # written by the boot script into the exchange folder (see guest_copy)
MODES = ("snapshot", "live")
ALIASES = {"readonly": "live", "copy": "snapshot"}  # names of the first draft
MAX_SNAPSHOT_BYTES = 2 * 1024 ** 3
MAX_SNAPSHOT_FILES = 50000
MAX_GIT_FILES = 200000  # files inside .git folders are counted apart from the project's own (MAX_SNAPSHOT_FILES)
MAX_GIT_CONFIG_BYTES = 1024 * 1024  # a git config file bigger than this is left out (it is rewritten in memory)
COPY_CHUNK = 1024 * 1024
# Folders left out of a snapshot unless project_include_deps=true (rebuilt inside the world with npm install etc.).
SKIP_DIRS = ("node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target")
LIVE_WARNING = ("project_mode=live: every file in the folder is readable inside the world, including secrets under "
                "other names (.env files are NOT filtered). Prefer the default snapshot.")

# File (and folder) names never copied into the world: fnmatch syntax, matched against the case-folded name at every
# depth. The README, SECURITY.md and the world_start tool text list exactly these (a test checks it).
SECRET_PATTERNS = (".env", ".env.*", "*.env", ".envrc",
                   "*.pem", "*.key", "*.p8", "*.p12", "*.pfx", "*.jks", "*.keystore", "key.properties",
                   "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "id_xmss*", "*.ppk", "*.kdbx", "*.ovpn",
                   ".npmrc", ".pypirc", ".netrc", "_netrc", ".yarnrc.yml", ".pgpass", ".vault-token",
                   ".git-credentials", "credentials.json", "service-account*.json", ".htpasswd",
                   "kubeconfig", "*.kubeconfig", "*.tfstate", "*.tfstate.*", "*.tfvars", "*.tfvars.json",
                   ".env-*", "credentials.toml", "secrets.toml", ".terraformrc", "terraform.rc", ".dockercfg", ".s3cfg",
                   ".boto", "local.settings.json", "secring.gpg")
# ...except these (SSH public keys: id_rsa.pub and friends are not secret).
SECRET_KEEP = ("id_*.pub",)
# Folders that hold credentials: dropped from a snapshot at EVERY depth (any case), refused as (part of) the project
# path, and refused at the project's top level (all but .config / .docker, common in projects).
CREDENTIAL_DIRS = (".ssh", ".aws", ".gnupg", ".azure", ".kube", ".config", ".docker", ".gcloud", ".password-store")
# Credential stores by name (browser "Login Data", keychains): like CREDENTIAL_DIRS, and left out as files too.
CREDENTIAL_STORES = ("login data", "keychains")
# Names that are also ordinary source folders (src/cookies/): as FOLDERS left out (and refused) only at the project's
# top level, never a reason to refuse a project path through them; as FILES left out at every depth.
TOP_LEVEL_STORES = ("credentials", "credential", "cookies", "vault")
# Under a user profile (any user's): never shared (browser profiles, app tokens, keys).
PROFILE_PRIVATE = ("appdata", ".config", ".ssh", "library")


def _globs(pats: Iterable[str]) -> "re.Pattern[str]":
    # one compiled alternation: a file name (<= 255 chars) is matched once, not once per pattern
    return re.compile("|".join(fnmatch.translate(p.casefold()) for p in pats))


_SECRET_RE = _globs(SECRET_PATTERNS)
_KEEP_RE = _globs(SECRET_KEEP)
_CRED_NAMES = frozenset(CREDENTIAL_DIRS + CREDENTIAL_STORES)  # refused anywhere in a project path


def _secret(n: str) -> bool:
    return bool(_SECRET_RE.match(n)) and not _KEEP_RE.match(n)


def is_secret_name(name: str) -> bool:
    """True if a FILE with this name is never copied into the world (case-insensitive; Windows ignores trailing dots
    and spaces, so 'x.pem.' and '.env ' count as 'x.pem' and '.env')."""
    n = name.casefold()
    for m in (n, n.rstrip(". ")):
        if m in CREDENTIAL_STORES or m in TOP_LEVEL_STORES or _secret(m):
            return True
    return False


def is_secret_dir(name: str, top: bool = False) -> bool:
    """True if a FOLDER with this name is never copied (``top``: it is in the project's top level)."""
    n = name.casefold()
    for m in (n, n.rstrip(". ")):
        if m in _CRED_NAMES or (top and m in TOP_LEVEL_STORES) or _secret(m):
            return True
    return False


def odd_name(name: str) -> bool:
    """A name ending in a dot or a space: Windows path parsing drops those, so 'x.pem.' can open 'x.pem'. Such
    entries are never copied (counted as skipped)."""
    return name[-1:] in (".", " ")


def _xpath(p: str) -> str:
    """Windows: the \\\\?\\ form of an absolute path, so names are used exactly as listed (no trailing-dot/space
    stripping, no 260-char limit). Elsewhere unchanged."""
    if p.startswith("\\\\?\\"):
        return p
    # normpath is pure string work; abspath (GetFullPathNameW) would itself strip trailing dots and spaces
    p = os.path.normpath(p if os.path.isabs(p) else os.path.join(os.getcwd(), p))
    if os.name == "nt" and not p.startswith("\\\\"):
        return "\\\\?\\" + p
    return p


class ProjectError(ValueError):
    pass


def check_mode(mode: str) -> str:
    m = (mode or "snapshot").strip().lower()
    m = ALIASES.get(m, m)
    if m not in MODES:
        raise ProjectError("project_mode must be 'snapshot' or 'live', not %r" % mode[:20])
    return m


def human_bytes(n: int) -> str:
    """'2 GB', '1.5 MB', '512 KB', '6 bytes'."""
    for unit, size in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= size:
            v = n / float(size)
            return ("%d %s" % (v, unit)) if v == int(v) else ("%.1f %s" % (v, unit))
    return "%d bytes" % n


def _norm(p: str) -> str:
    return ntpath.normcase(ntpath.normpath(p)).rstrip("\\/")


def _system_dirs(env: Mapping[str, str]) -> List[str]:
    out = []
    for k in ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData"):
        v = env.get(k)
        if v:
            out.append(v)
    out += ["C:\\Windows", "C:\\Program Files", "C:\\Program Files (x86)", "C:\\ProgramData"]
    return out


def _strip_component_dots(p: str) -> str:
    """Windows ignores trailing dots and spaces in every path component ('C:\\Windows.' is C:\\Windows)."""
    drive, rest = ntpath.splitdrive(p)
    parts = [x.rstrip(". ") if x not in (".", "..") else x for x in rest.split("\\")]
    return drive + "\\".join(x for i, x in enumerate(parts) if x or i == 0)


def _long_path(p: str) -> str:
    """Expand 8.3 short names (C:\\PROGRA~1) on Windows; the path unchanged elsewhere or when it cannot be expanded."""
    if os.name != "nt":
        return p
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        k32.GetLongPathNameW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
        k32.GetLongPathNameW.restype = ctypes.c_uint
        buf = ctypes.create_unicode_buffer(4096)
        n = k32.GetLongPathNameW(p, buf, len(buf))
        if 0 < n < len(buf):
            return buf.value
    except Exception:
        pass
    return p


def _resolve(p: str) -> str:
    """Existing path -> junctions/symlinks resolved at every level and short names expanded; else unchanged."""
    if not os.path.exists(p):
        return p
    try:
        return _long_path(os.path.realpath(p))
    except OSError:
        return p


def _under(n: str, base: str) -> bool:
    return n == base or n.startswith(base + "\\")


def _variants(p: str) -> set:
    return {_norm(_strip_component_dots(p)), _norm(_resolve(p))}


def _check_path(p: str, env: Mapping[str, str], home: str, forbidden: Iterable[str]) -> None:
    n = _norm(_strip_component_dots(p))
    drive, rest = ntpath.splitdrive(n)
    if not rest.strip("\\"):
        raise ProjectError("a drive root cannot be shared with the world; give the project folder itself")
    homes = _variants(home) if home else set()
    for hh in homes:
        if n == hh or hh.startswith(n + "\\"):
            raise ProjectError("the user profile folder (or a folder above it) cannot be shared; "
                               "give the project folder itself")
        for sub in PROFILE_PRIVATE:
            if _under(n, hh + "\\" + sub):
                raise ProjectError("%s in the user profile holds app data and credentials; it is not shared "
                                   "with the world" % sub)
    # Every user's profile: the profiles folder (C:\Users, or the parent of this user's profile) and its Public.
    roots = {_norm((env.get("SystemDrive") or "C:")[:2] + "\\Users")}
    roots |= {ntpath.dirname(hh) for hh in homes if ntpath.splitdrive(ntpath.dirname(hh))[1].strip("\\")}
    for k in ("APPDATA", "LOCALAPPDATA", "PUBLIC"):
        v = env.get(k)
        if v:
            for vn in _variants(v):
                if _under(n, vn) or vn.startswith(n + "\\"):
                    raise ProjectError("%s (%s) is not shared with the world" % (k, v))
    for root in roots:
        if not n.startswith(root + "\\"):
            continue
        tail = n[len(root) + 1:].split("\\")
        if tail[0] in ("public", "default", "all users", "default user"):
            raise ProjectError("%s is shared by every user of this PC; it is not shared with the world"
                               % ntpath.join(root, tail[0]))
        if len(tail) == 1:
            raise ProjectError("a user profile folder cannot be shared; give the project folder itself")
        if tail[1] in PROFILE_PRIVATE:
            raise ProjectError("%s in a user profile holds app data and credentials; it is not shared with the "
                               "world" % tail[1])
    for s in _system_dirs(env):
        for sn in {_norm(s), _norm(_resolve(s))}:
            if _under(n, sn) or sn.startswith(n + "\\"):
                raise ProjectError("system folders (%s) are not shared with the world" % s)
    for f in forbidden:
        for fn in {_norm(f), _norm(_resolve(f))}:
            if _under(n, fn) or fn.startswith(n + "\\"):
                raise ProjectError("the project overlaps claude-arms' own state folder (%s)" % f)
    for part in [x for x in n.split("\\") if x]:
        if part.casefold() in _CRED_NAMES:
            raise ProjectError("%r looks like a credential store; it is not shared with the world" % part)


def validate_project(path: str, env: Optional[Mapping[str, str]] = None, home: Optional[str] = None,
                     must_exist: bool = True, forbidden: Iterable[str] = (), mode: str = "live") -> str:
    """The absolute, RESOLVED project folder (junctions followed, short names expanded), or ProjectError saying why it
    is refused. ``forbidden``: folders the project must not be, contain or lie under (arms' state folder). ``mode``:
    the project mode it is checked for (a top-level credentials/cookies/vault folder refuses only ``live``)."""
    env = os.environ if env is None else env
    forbidden = [f for f in forbidden if f]
    raw = (path or "").strip()
    if not raw or "\x00" in raw or len(raw) > 1000:
        raise ProjectError("project must be a folder path")
    p = ntpath.normpath(raw if ntpath.isabs(raw) else os.path.abspath(raw))
    if not ntpath.splitdrive(p)[0] or not ntpath.isabs(p):
        raise ProjectError("project must be an absolute Windows path like C:\\code\\app")
    if p.startswith("\\\\"):
        raise ProjectError("network (UNC) paths are not shared with the world")
    home = home if home is not None else (env.get("USERPROFILE") or os.path.expanduser("~"))
    _check_path(p, env, home, forbidden)  # as written (also catches 'C:\\Windows.' when nothing resolves it)
    if must_exist:
        p = _strip_component_dots(p)
        if not os.path.isdir(p):
            raise ProjectError("project folder does not exist: %s" % p)
        real = _resolve(p)
        if real.startswith("\\\\"):
            raise ProjectError("network (UNC) paths are not shared with the world")
        _check_path(real, env, home, forbidden)  # and as it really resolves
        p = real
        try:
            names = os.listdir(p)
        except OSError as e:
            raise ProjectError("cannot read the project folder: %s" % e)
        bad = [x for x in names if x.casefold() in CREDENTIAL_DIRS and x.casefold() not in (".config", ".docker")]
        # credentials / credential / cookies / vault: a snapshot leaves them out at the top level anyway; only a
        # live mapping (every file visible) is refused over them
        stores = CREDENTIAL_STORES + (TOP_LEVEL_STORES if mode != "snapshot" else ())
        bad += [x for x in names if x.casefold() in stores]
        if bad:
            raise ProjectError("the project folder contains %s at its top level (credentials); "
                               "share a subfolder without it" % ", ".join(sorted(bad)[:3]))
    return p


def rmtree_force(path: str) -> bool:
    """Remove a folder tree, clearing read-only attributes (git objects) and retrying. Works on the extended-length
    form of the path (see _xpath), so what make_snapshot wrote - names like 'nul' or 'con', paths over 260
    characters, names ending in a dot - can be deleted too. A link or junction at ``path`` is removed itself, never
    followed. Never raises; returns True if the folder is gone afterwards (or never existed), False if something
    could not be removed."""
    import shutil
    xp = _xpath(path)

    def onerr(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
            func(p)
        except OSError:
            pass
    try:
        st = os.lstat(xp)
    except OSError:
        return True
    try:
        if _is_link(st):
            (os.rmdir if stat.S_ISDIR(st.st_mode) else os.unlink)(xp)
        elif stat.S_ISDIR(st.st_mode):
            if sys.version_info >= (3, 12):
                shutil.rmtree(xp, onexc=lambda f, p, e: onerr(f, p, e))
            else:
                shutil.rmtree(xp, onerror=lambda f, p, e: onerr(f, p, e))
    except OSError:
        pass
    return not os.path.lexists(xp)


# --- git config: an ALLOWLIST rewrite ---------------------------------------------------------------------------------
# Every git config file in a kept .git folder (config / config.worktree at any depth, submodules' too) is parsed and
# written back with only what a build in the world needs; every other section and key is dropped: credential.*,
# http.* (extraheader!), url "...".insteadOf, include / includeIf, user.*, lfs.*, alias.*, core executables, ...
# Kept: core.<GIT_CORE_KEYS>, extensions.<GIT_EXTENSION_KEYS>, remote "<name>".url / fetch / promisor /
# partialclonefilter, branch "<name>".remote / merge, submodule "<name>".path / url / active / branch. Every URL (and a
# subsection name that looks like one) loses ANY userinfo (user, user:password, a token) and its ?query / #fragment;
# scp-like user@host:path loses "user@". Malformed entries are dropped. Values are re-written normalized.
GIT_CORE_KEYS = frozenset((
    "repositoryformatversion", "filemode", "bare", "logallrefupdates", "ignorecase", "precomposeunicode",
    "protecthfs", "protectntfs", "symlinks", "autocrlf", "eol", "safecrlf", "checkroundtripencoding", "longpaths",
    "abbrev", "compression", "loosecompression", "bigfilethreshold", "sparsecheckout", "sparsecheckoutcone",
    "splitindex", "untrackedcache", "checkstat", "trustctime", "quotepath", "commentchar", "commentstring",
    "whitespace", "preloadindex", "fscache", "multipackindex", "sharedrepository", "warnambiguousrefs",
    "packedgitwindowsize", "packedgitlimit", "deltabasecachelimit", "filesreflocktimeout", "packedrefstimeout"))
GIT_EXTENSION_KEYS = frozenset(("objectformat", "compatobjectformat", "refstorage", "worktreeconfig", "partialclone",
                                "preciousobjects", "noop", "noop-v1"))
_GIT_KEEP = {
    "remote": {"url": "url", "fetch": "plain", "promisor": "plain", "partialclonefilter": "plain"},
    "branch": {"remote": "url", "merge": "plain"},  # branch.x.remote may be a URL
    "submodule": {"path": "plain", "url": "url", "active": "plain", "branch": "plain"},
}
_SCHEME = re.compile(r"[A-Za-z][A-Za-z0-9+.-]{0,31}://")
_DRIVE_PATH = re.compile(r"[A-Za-z]:[\\/]")


def strip_userinfo(url: str) -> str:
    """``url`` without any userinfo (``https://user:TOKEN@host/x`` -> ``https://host/x``, also ``git+https://TOKEN@``
    and every other scheme), query or fragment; scp-like ``user@host:path`` -> ``host:path``. Linear time."""
    m = _SCHEME.match(url)
    if m:
        rest = url[m.end():]
        cut = len(rest)
        for ch in "/?#\\":
            i = rest.find(ch)
            if 0 <= i < cut:
                cut = i
        auth, path = rest[:cut], rest[cut:]
        auth = auth[auth.rfind("@") + 1:]
        for ch in "?#":
            i = path.find(ch)
            if i >= 0:
                path = path[:i]
        return m.group(0) + auth + path
    if _DRIVE_PATH.match(url):
        return url  # C:\repos\a@b: a local path, not user@host
    head = url.split("/", 1)[0]
    at = head.rfind("@")
    return url[at + 1:] if at >= 0 else url


def url_leftover(url: str) -> bool:
    """True if a STRIPPED url may still hold part of a credential: a "/" inside the password
    (``https://u:ab/SECRET@host/x`` keeps ``u:ab`` as host and ``SECRET@host`` as the first path segment), i.e. an
    "@" inside the first path segment (a leading one, ``/@scope/x``, is fine) or a non-numeric port. Such values are
    dropped."""
    m = _SCHEME.match(url)
    if not m:
        return False
    rest = url[m.end():]
    cut = len(rest)
    for ch in "/\\":
        i = rest.find(ch)
        if 0 <= i < cut:
            cut = i
    auth, path = rest[:cut], rest[cut + 1:]
    if not auth.startswith("[") and ":" in auth and not auth.rsplit(":", 1)[1].isdigit():
        return True
    seg = path
    for ch in "/\\":
        i = seg.find(ch)
        if i >= 0:
            seg = seg[:i]
    return "@" in seg[1:]


def _clean_value(v: str) -> bool:
    return not any(ch.isspace() or ch < " " or ch == "\x7f" for ch in v)


def _git_keep(section: str, sub: Optional[str], key: str) -> Optional[str]:
    if sub is None:
        if section == "core" and key in GIT_CORE_KEYS:
            return "plain"
        if section == "extensions" and key in GIT_EXTENSION_KEYS:
            return "plain"
        return None
    return _GIT_KEEP.get(section, {}).get(key)


def _quote_value(v: str) -> str:
    if v and not (v[0] in " \t" or v[-1] in " \t" or any(c in v for c in "\"\\#;\n\t\b")):
        return v
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t").replace(
        "\b", "\\b") + '"'


_REF_LINE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64}|ref: refs/[^\n]{1,400})\n?\Z")


def rewrite_git_config(data: bytes) -> bytes:
    """The allowlisted subset of a git config file (see the comment above); bytes in, bytes out (latin-1 round trip,
    so any encoding passes through unchanged). One linear pass, no regular expressions over the file."""
    s = data.decode("latin-1")
    n = len(s)
    i = 0
    out: List[str] = []
    section: Optional[str] = None  # None: no valid section (keys are dropped)
    sub: Optional[str] = None
    header_done = False

    def skip_line(j: int) -> int:
        k = s.find("\n", j)
        return n if k < 0 else k + 1

    while i < n:
        c = s[i]
        if c in " \t\r\n":
            i += 1
            continue
        if c in "#;":
            i = skip_line(i)
            continue
        if c == "[":  # [section], [section "sub"], [section.sub] (old form, sub lower-cased)
            j = i + 1
            while j < n and (s[j].isalnum() or s[j] in ".-") and s[j].isascii():
                j += 1
            name = s[i + 1:j].lower()
            nsub: Optional[str] = None
            ok = bool(name)
            if ok and j < n and s[j] in " \t":
                while j < n and s[j] in " \t":
                    j += 1
                if j < n and s[j] == '"':
                    j += 1
                    buf = []
                    while j < n and s[j] not in '"\n':
                        if s[j] == "\\" and j + 1 < n and s[j + 1] != "\n":
                            j += 1
                        buf.append(s[j])
                        j += 1
                    ok = j < n and s[j] == '"'
                    j += 1
                    nsub = "".join(buf)
                else:
                    ok = False
            ok = ok and j < n and s[j] == "]"
            if ok and "." in name:
                if nsub is not None:
                    ok = False  # [a.b "c"]: not something git writes
                else:
                    name, nsub = name.split(".", 1)
                    ok = bool(name and nsub)
            if not ok:
                section, sub = None, None
                i = skip_line(i)
                continue
            if nsub is not None and (_SCHEME.match(nsub) or "@" in nsub):
                if _SCHEME.match(nsub) or "/" in nsub or ":" in nsub:
                    nsub = strip_userinfo(nsub)  # [remote "https://TOKEN@host/x"]
                else:  # a name with an @ that is not URL-like
                    nsub = ""
            if nsub is not None and (not nsub or url_leftover(nsub) or any(ch < " " or ch == "\x7f" for ch in nsub)):
                # dropped with its section
                section, sub = None, None
                i = j + 1
                continue
            section, sub, header_done = name, nsub, False
            i = j + 1
            continue
        if not (c.isascii() and c.isalpha()):
            i = skip_line(i)
            continue
        j = i
        while j < n and s[j].isascii() and (s[j].isalnum() or s[j] == "-"):
            j += 1
        key = s[i:j].lower()
        while j < n and s[j] in " \t":
            j += 1
        value: Optional[str] = None
        bad = False
        if j < n and s[j] == "=":
            j += 1
            while j < n and s[j] in " \t":
                j += 1
            buf: List[str] = []
            pending = ""
            quoted = False
            cont = False  # a line continuation: git never writes one; a value that uses it is dropped
            while j < n:
                ch = s[j]
                if ch == "\n":
                    if quoted:
                        bad = True
                    break
                if ch == "\r" and j + 1 < n and s[j + 1] == "\n":
                    j += 1
                    continue
                if ch == "\\":
                    nx = s[j + 1] if j + 1 < n else ""
                    if nx == "\n":
                        j += 2
                        cont = True
                        continue
                    if nx == "\r" and j + 2 < n and s[j + 2] == "\n":
                        j += 3
                        cont = True
                        continue
                    esc = {"n": "\n", "t": "\t", "b": "\b", "\\": "\\", '"': '"'}.get(nx)
                    if esc is None:
                        bad = True
                        break
                    buf.append(pending + esc)
                    pending = ""
                    j += 2
                    continue
                if ch == '"':
                    buf.append(pending)
                    pending = ""
                    quoted = not quoted
                    j += 1
                    continue
                if not quoted and ch in "#;":
                    break
                if not quoted and ch in " \t":
                    pending += ch
                    j += 1
                    continue
                buf.append(pending + ch)
                pending = ""
                j += 1
            if quoted or cont:
                bad = True
            value = "".join(buf)
        elif not (j >= n or s[j] in "\r\n#;"):
            bad = True
        i = skip_line(j)
        if bad or section is None:
            continue
        kind = _git_keep(section, sub, key)
        if kind is None or (kind == "url" and value is None):
            continue
        if value is not None and not _clean_value(value.replace(" ", "") if key == "path" else value):
            # whitespace / control characters (a header smuggled in): not a URL or ref. A submodule path may hold
            # spaces; continuations, the way to join a second line into a value, are dropped above
            continue
        if value is not None and kind == "url":
            value = strip_userinfo(value)
            if url_leftover(value):
                continue
        if not header_done:
            out.append("[%s]" % section if sub is None else '[%s "%s"]' % (
                section, sub.replace("\\", "\\\\").replace('"', '\\"')))
            header_done = True
        out.append("\t%s" % key if value is None else "\t%s = %s" % (key, _quote_value(value)))
    return ("\n".join(out) + "\n").encode("latin-1") if out else b""


# --- the snapshot -----------------------------------------------------------------------------------------------------
class SnapshotResult(tuple):
    """(files, bytes) of a snapshot, plus ``git_files`` and ``skipped``: counts of what was left out by kind."""

    def __new__(cls, files: int, total: int, git_files: int = 0, skipped: Optional[Dict[str, int]] = None):
        t = tuple.__new__(cls, (files, total))
        t.git_files = git_files
        t.skipped = dict(skipped or {})
        return t

    def note(self) -> str:
        bits = ["snapshot: %d files, %s" % (self[0], human_bytes(self[1]))]
        if self.git_files:
            bits[0] += " (+ %d .git files)" % self.git_files
        labels = (("secret", "secret files/folders"), ("links", "links/junctions"), ("hardlinks", "hard-linked files"),
                  ("unreadable", "unreadable or special files"), ("oddnames", "names ending in a dot or space"))
        left = ["%d %s" % (self.skipped[k], label) for k, label in labels if self.skipped.get(k)]
        if left:
            bits.append("left out: " + ", ".join(left))
        return "; ".join(bits)


class _TooBig(Exception):
    pass


def _is_link(st: os.stat_result) -> bool:
    return bool(stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400)


def _hardlinked(st: os.stat_result) -> bool:
    return (getattr(st, "st_nlink", 0) or 0) > 1  # 0 / absent: unknown on this Python; fstat checks again


def _copy_plain(src: str, dst: str, budget: int, git_config: bool = False, may_be_ref: bool = False,
                expect: Optional[os.stat_result] = None) -> int:
    """Copy one regular file without following a link (re-checked after opening) in bounded chunks; returns the bytes
    written. Raises _TooBig before opening if its size exceeds ``budget``, or while copying if it grows past it;
    OSError('hard link') if it turns out to have several names. ``git_config``: rewritten by rewrite_git_config
    (unless ``may_be_ref`` - it lies under refs/ or logs/ - and it is exactly a ref: a branch named "config").
    ``expect``: the file's lstat from when its folder was listed; the opened file must be that same file (its folder
    may have been swapped for a junction since), else OSError('refusing a swapped file')."""
    from .sandbox import open_plain_file
    if os.lstat(src).st_size > budget:
        raise _TooBig()
    with open_plain_file(src) as fi:
        st = os.fstat(fi.fileno())
        if expect is not None and (st.st_ino, st.st_dev) != (expect.st_ino, expect.st_dev):
            raise OSError("refusing a swapped file (not the one listed): %s" % src)
        if _hardlinked(st):
            raise OSError("refusing a hard link: %s" % src)
        if st.st_size > budget:
            raise _TooBig()
        if git_config:
            data = fi.read(MAX_GIT_CONFIG_BYTES + 1)
            if len(data) > MAX_GIT_CONFIG_BYTES:
                raise OSError("refusing an oversized git config: %s" % src)
            if not (may_be_ref and _REF_LINE.match(data.decode("latin-1"))):
                data = rewrite_git_config(data)
            if len(data) > budget:
                raise _TooBig()
            with open(dst, "wb") as fo:
                fo.write(data)
            written = len(data)
        else:
            written = 0
            with open(dst, "wb") as fo:
                while True:
                    chunk = fi.read(min(COPY_CHUNK, budget - written + 1))
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > budget:  # the file grew while being copied
                        raise _TooBig()
                    fo.write(chunk)
    try:
        os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
    except OSError:
        pass
    return written


GITDIR_DROP_DIRS = ("hooks", "logs", "remotes", "branches")  # at a git-dir root: code git runs; reflogs (may hold
# "pull https://user:TOKEN@..." messages); legacy remotes/branches files (hold URLs)
GITDIR_DROP_FILES = ("fetch_head",)  # names the fetched URLs


def _same_dir(st: os.stat_result, approved: os.stat_result) -> bool:
    return (stat.S_ISDIR(st.st_mode) and not _is_link(st)
            and (st.st_ino, st.st_dev) == (approved.st_ino, approved.st_dev))


def make_snapshot(src: str, dst: str, git: bool = False, include_deps: bool = False,
                  max_bytes: int = MAX_SNAPSHOT_BYTES, max_files: int = MAX_SNAPSHOT_FILES) -> SnapshotResult:
    """Copy ``src`` to ``dst`` (cleared first) in ONE walk of its own (os.scandir; every folder is re-checked when it
    is entered: same file id as approved, not a link/junction/reparse point - a folder swapped for a junction after
    the check is skipped, never followed), leaving out: names ending in a dot or space; secret files and folders
    (:func:`is_secret_name` / :func:`is_secret_dir`); links, junctions and hard-linked files; dependency/build
    folders (unless ``include_deps``); every folder or file named ``.git`` at any depth (unless ``git``: then kept,
    without hooks/, logs/, remotes/, branches/ and FETCH_HEAD at each git-dir root, every git config allowlist-
    rewritten, counted under MAX_GIT_FILES). Names are compared case-insensitively; on Windows paths are used in their
    \\\\?\\ form so the name checked is the file read. Files are opened without following links and copied in
    chunks. Refuses over ``max_files`` / ``max_bytes`` (``dst`` is removed). Returns a SnapshotResult."""
    skip = set() if include_deps else set(SKIP_DIRS)
    if not rmtree_force(dst):
        raise ProjectError("the old snapshot folder could not be cleared: %s" % dst)
    files = git_files = total = 0
    skipped = {"secret": 0, "links": 0, "hardlinks": 0, "unreadable": 0, "oddnames": 0}
    xsrc, xdst = _xpath(src), _xpath(dst)
    os.makedirs(xdst, exist_ok=True)
    try:
        # (path, output path, lstat result approved by the parent, depth, in .git, is the .git folder itself,
        #  under refs/ of the nearest git-dir root)
        stack = [(xsrc, xdst, os.lstat(xsrc), 0, False, False, False)]
        while stack:
            path, out, approved, depth, in_git, is_dotgit, under_refs = stack.pop()
            try:
                if not _same_dir(os.lstat(path), approved):
                    skipped["links"] += 1  # swapped since it was approved
                    continue
                with os.scandir(path) as it:
                    entries = [(e.name, e.path) for e in it]
                # every entry is lstat'ed HERE, between the two checks of its folder: the second check vouches that
                # these stats are of this folder's entries; they are then what each file opened must be (expect) and
                # what each subfolder must still be when it is entered (approved)
                stats = []
                for _name, full in entries:
                    try:
                        stats.append(None if odd_name(_name) else os.lstat(full))
                    except OSError:
                        stats.append(None)
                if not _same_dir(os.lstat(path), approved):
                    skipped["links"] += 1  # swapped while it was listed: the listing may be another folder's
                    continue
            except OSError:
                skipped["unreadable"] += 1
                continue
            if depth:
                os.makedirs(out, exist_ok=True)
            low = {name.casefold() for name, _ in entries}
            # a git-dir root: the .git folder itself, or a submodule's / worktree's git dir (it has a HEAD file); under
            # refs/ names are branch names, never a root
            gitroot = in_git and (is_dotgit or (not under_refs and "head" in low))
            if gitroot:
                under_refs = False
            for (name, full), st in zip(entries, stats):
                nc = name.casefold()
                if odd_name(name):
                    skipped["oddnames"] += 1
                    continue
                if st is None:
                    skipped["unreadable"] += 1
                    continue
                if _is_link(st):
                    skipped["links"] += 1
                    continue
                child_git = in_git or nc == ".git"
                if stat.S_ISDIR(st.st_mode):
                    if nc == ".git" and not git:
                        continue
                    if gitroot and nc in GITDIR_DROP_DIRS:
                        continue
                    if in_git and not under_refs and nc == "hooks":
                        continue  # also in a git dir without HEAD (broken, or not recognised): never copy hooks

                    if not in_git and nc in skip:
                        continue
                    if is_secret_dir(name, top=depth == 0):
                        skipped["secret"] += 1
                        continue
                    stack.append((full, os.path.join(out, name), st, depth + 1, child_git, nc == ".git",
                                  under_refs or (gitroot and nc in ("refs", "logs"))))
                    continue
                if nc == ".git" and not git:
                    continue  # a submodule's "gitdir:" pointer file
                if gitroot and nc in GITDIR_DROP_FILES:
                    continue
                if is_secret_name(name):
                    skipped["secret"] += 1
                    continue
                if not stat.S_ISREG(st.st_mode):
                    skipped["unreadable"] += 1
                    continue
                if _hardlinked(st):
                    skipped["hardlinks"] += 1
                    continue
                if in_git:
                    git_files += 1
                    if git_files > MAX_GIT_FILES:
                        raise ProjectError("the project's .git folders are too big for a snapshot (over %d files); "
                                           "leave out project_git, pass a subfolder, or use project_mode=live"
                                           % MAX_GIT_FILES)
                else:
                    files += 1
                    if files > max_files:
                        raise ProjectError("the project is too big for a snapshot (over %d files); pass a subfolder, "
                                           "or use project_mode=live" % max_files)
                is_cfg = in_git and nc in ("config", "config.worktree")
                target = os.path.join(out, name)
                try:
                    total += _copy_plain(full, target, max_bytes - total, is_cfg, under_refs, st)
                except _TooBig:
                    raise ProjectError("the project is too big for a snapshot (over %s); pass a subfolder, "
                                       "or use project_mode=live" % human_bytes(max_bytes))
                except OSError as e:
                    if isinstance(e, (PermissionError, FileNotFoundError)) or "refusing" in str(e) \
                            or "changed while" in str(e):
                        if in_git:
                            git_files -= 1
                        else:
                            files -= 1
                        skipped["hardlinks" if "hard link" in str(e) else
                                "links" if "swapped" in str(e) else "unreadable"] += 1
                        try:
                            os.remove(target)
                        except OSError:
                            pass
                        continue
                    raise
    except BaseException:
        rmtree_force(dst)
        raise
    return SnapshotResult(files, total, git_files, skipped)


# --- inside the sandbox: C:\project (the snapshot, read-only) -> C:\work\project --------------------------------------
def guest_copy(src: str, dst: str, status_path: str, clock=time.monotonic, every: float = 1.0) -> Tuple[int, int]:
    """Run by the sandbox's boot script AFTER the guest agent has started (a big project must not hold up the
    handshake): copy ``src`` to ``dst`` (secret names left out again, links skipped), writing progress to
    ``status_path`` as JSON {"state": "copying" | "done" | "failed", "files", "bytes"[, "error"]} at most every
    ``every`` seconds, atomically; "bytes" grows chunk by chunk, so a single big file still moves it. Returns
    (files, bytes); never raises OSError (a failure is reported in the file)."""
    files = size = 0
    last = [-1e9]

    def report(state: str, error: str = "", force: bool = False) -> None:
        if not force and clock() - last[0] < every:
            return
        last[0] = clock()
        doc = {"state": state, "files": files, "bytes": size}
        if error:
            doc["error"] = error[:300]
        try:
            with open(status_path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(doc, f)
            os.replace(status_path + ".tmp", status_path)
        except OSError:
            pass
    if not os.path.isdir(src):
        report("failed", "%s is missing (the snapshot was not mapped)" % src, force=True)
        return 0, 0
    report("copying", force=True)

    def plain(p: str, want_dir: bool) -> bool:
        try:
            st = os.lstat(p)
        except OSError:
            return False
        return not _is_link(st) and (stat.S_ISDIR(st.st_mode) if want_dir else stat.S_ISREG(st.st_mode))
    xsrc, xdst = _xpath(src), _xpath(dst)
    try:
        for root, dirs, names in os.walk(xsrc):
            dirs[:] = [d for d in dirs if not odd_name(d) and not is_secret_dir(d, top=root == xsrc)
                       and plain(os.path.join(root, d), True)]
            rel = os.path.relpath(root, xsrc)
            out = xdst if rel == "." else os.path.join(xdst, rel)
            os.makedirs(out, exist_ok=True)
            for n in names:
                s = os.path.join(root, n)
                if odd_name(n) or is_secret_name(n) or not plain(s, False):
                    continue
                with open(s, "rb") as fi, open(os.path.join(out, n), "wb") as fo:
                    while True:  # in chunks: one big file still shows progress (the host's stall check)
                        chunk = fi.read(COPY_CHUNK)
                        if not chunk:
                            break
                        fo.write(chunk)
                        size += len(chunk)
                        report("copying")
                files += 1
                report("copying")
    except OSError as e:
        report("failed", str(e), force=True)
        return files, size
    report("done", force=True)
    return files, size


def describe(project: Optional[str], mode: str, warn: bool = True) -> str:
    """One line about the project for world_status / doctor. ``warn=False``: without LIVE_WARNING (the caller shows
    it on its own, e.g. as world_start's "warning")."""
    if not project:
        return ""
    if mode == "snapshot":
        return ("%s: a filtered snapshot (secret files %s, credential folders, links, .git, node_modules etc. left "
                "out) is read-only at %s and copied to %s inside the world (writable, discarded with it)"
                % (project, ", ".join(SECRET_PATTERNS), SB_PROJECT, SB_WORK))
    return ("%s -> LIVE read-only at %s inside the world (nothing can be written back).%s"
            % (project, SB_PROJECT, (" " + LIVE_WARNING) if warn else ""))
