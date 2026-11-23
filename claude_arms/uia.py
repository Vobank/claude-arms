"""UI elements by structure (Windows UI Automation), the platform-independent part.

The model can ask for the controls of a window - name, control type, automation id, rectangle, enabled / focused -
instead of guessing pixels, and click one by a query (:meth:`claude_arms.tools.Session.t_click_element`), which
resolves it to the centre of its rectangle and then goes through the ordinary click path with all its checks.

This module holds what does not need Windows, so it is shared by the Win32 backend
(:mod:`claude_arms.backends.win32.uia`, raw ctypes COM calls), the fake backend (tests) and the guest agent:

* :func:`normalize_query` - validation of a query (the tool arguments, a guest request);
* :func:`walk` - a depth-first walk over any tree with caps on depth, visited nodes, matches and time;
* :func:`element_record` - one element as a plain dict; a password field's name is never passed on;
* :class:`Bounded` - runs a query on a worker thread with a hard timeout (UI Automation can hang on an unresponsive
  app); while a timed-out query is still stuck, further queries are refused at once instead of piling up threads.

Nothing here reads a control's value (no ValuePattern / TextPattern), so the content of a password field can never
be returned; element names are untrusted screen text and are cleaned again where they reach the model.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence

from .backends.base import BackendError

# UIA_<X>ControlTypeId (UIAutomationClient.h): id -> name the model sees and filters by.
CONTROL_TYPES: Dict[int, str] = {
    50000: "Button", 50001: "Calendar", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Hyperlink",
    50006: "Image", 50007: "ListItem", 50008: "List", 50009: "Menu", 50010: "MenuBar", 50011: "MenuItem",
    50012: "ProgressBar", 50013: "RadioButton", 50014: "ScrollBar", 50015: "Slider", 50016: "Spinner",
    50017: "StatusBar", 50018: "Tab", 50019: "TabItem", 50020: "Text", 50021: "ToolBar", 50022: "ToolTip",
    50023: "Tree", 50024: "TreeItem", 50025: "Custom", 50026: "Group", 50027: "Thumb", 50028: "DataGrid",
    50029: "DataItem", 50030: "Document", 50031: "SplitButton", 50032: "Window", 50033: "Pane", 50034: "Header",
    50035: "HeaderItem", 50036: "Table", 50037: "TitleBar", 50038: "Separator", 50039: "SemanticZoom",
    50040: "AppBar",
}
CONTROL_TYPE_NAMES = sorted(CONTROL_TYPES.values())
_BY_NAME = {n.lower(): n for n in CONTROL_TYPE_NAMES}

DEFAULT_DEPTH, MAX_DEPTH = 8, 25
DEFAULT_LIMIT, MAX_LIMIT = 60, 200
MAX_VISIT = 4000          # elements read per query at most (big web pages, data grids)
DEFAULT_TIMEOUT, MIN_TIMEOUT, MAX_TIMEOUT = 4.0, 0.5, 10.0  # s, the hard timeout of one query
COOPERATIVE_SHARE = 0.75  # the walk stops by itself (partial result) after this share of the timeout
MAX_TEXT = 500            # query strings
NAME_LIMIT = 300          # element names as read (the tool layer cuts further)
PASSWORD_NAME = "(password field)"
HIDDEN_NAME = "(hidden: looks like a secret)"
MAX_HANDLE = 1 << 48
SHOWN_NAME = 150          # the name as the model sees it (tool layer); name filters match only this much
MAX_ID = 120
_ID_RE = re.compile(r"^[0-9A-Za-z._:-]{1,%d}$" % MAX_ID)
FRAME_HOST = "applicationframehost.exe"   # UWP apps: the top-level window belongs to this process
CORE_WINDOW = "windows.ui.core.corewindow"  # ... and the app's content hangs below it in the app's own process


def control_type_name(cid: Any) -> str:
    """The name of a UIA control type id ("Button"); "Unknown(<id>)" for an id this table does not know."""
    if isinstance(cid, bool) or not isinstance(cid, int):
        return "Unknown"
    return CONTROL_TYPES.get(cid, "Unknown(%d)" % cid)


def canonical_control_type(name: Any) -> Optional[str]:
    """``name`` as a known control type name (case-insensitive, "button" -> "Button"), else None."""
    if not isinstance(name, str):
        return None
    return _BY_NAME.get(name.strip().lower())


def rect_from_ltrb(left: Any, top: Any, right: Any, bottom: Any) -> Optional[List[int]]:
    """A RECT (left, top, right, bottom; physical pixels) as [x, y, w, h]; None if it is empty or absurd (UIA reports
    an empty rectangle for elements that are not on the screen)."""
    vals = [left, top, right, bottom]
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in vals):
        return None
    try:
        l, t, r, b = (int(v) for v in vals)
    except (ValueError, OverflowError):
        return None
    if r <= l or b <= t or any(abs(v) > 1 << 24 for v in (l, t, r, b)):
        return None
    return [l, t, r - l, b - t]


def runtime_id_text(rid: Any) -> str:
    """An opaque id string from a UIA RuntimeId (a list of ints, e.g. [42, 197066, 4]); "" if there is none. It is
    only a name for "this very element" while it exists: the same element gives the same text in the next walk, an
    inserted or replaced element gives another one."""
    if isinstance(rid, (list, tuple)) and 0 < len(rid) <= 16 and all(
            isinstance(v, int) and not isinstance(v, bool) for v in rid):
        return "r" + ".".join("%x" % (v & 0xFFFFFFFF) for v in rid)
    return ""


def valid_id(text: Any) -> bool:
    return isinstance(text, str) and bool(_ID_RE.match(text))


def _looks_secret_whole(text: str) -> bool:
    from .safety import looks_secret
    from .sanitize import clean
    return looks_secret(text) or looks_secret(clean(text, len(text) + 4))


def shown_name(rec: Dict, host: bool = False) -> str:
    """The name of ``rec`` as the model sees it: cleaned (it is untrusted screen text) and cut to
    :data:`SHOWN_NAME` characters; a password field's placeholder; on the host a secret-looking name is hidden.
    Name filters and click_element's name comparisons use exactly this text."""
    from .safety import looks_secret
    from .sanitize import clean
    if rec.get("password"):
        return PASSWORD_NAME
    name = clean(rec.get("name") or "", SHOWN_NAME)
    if host and looks_secret(name):
        return HIDDEN_NAME
    return name


def element_record(raw: Dict, depth: int, hide: bool = False) -> Dict:
    """One element as the backends report it: ``name``, ``type`` (control type name), ``id``, ``automation_id``,
    ``class``, ``rect`` ([x, y, w, h] physical or None), ``enabled``, ``focused``, ``offscreen``, ``password``,
    ``depth``.

    ``raw`` holds what was read: ``name``, ``control_type`` (id or name), ``automation_id``, ``class``, ``rect``
    ([x, y, w, h]) or ``ltrb``, the flags, and ``runtime_id`` (a list of ints) or ``id`` (text, from a guest). A
    password field keeps its type, rectangle and flags, but its name is replaced (its value is never read at all).
    ``hide`` (the host): a name, automation id or class that looks like a credential is replaced by
    :data:`HIDDEN_NAME` while it is still whole - judged before it is cut to its length limit, so a secret that
    starts before the cut and ends after it is still recognised."""
    ct = raw.get("control_type", raw.get("type"))
    ctype = control_type_name(ct) if isinstance(ct, int) else (canonical_control_type(ct) or "Unknown")
    rect = raw.get("rect")
    if isinstance(raw.get("ltrb"), (list, tuple)) and len(raw["ltrb"]) == 4:
        rect = rect_from_ltrb(*raw["ltrb"])
    elif isinstance(rect, (list, tuple)) and len(rect) == 4:
        x, y, w, h = rect
        rect = rect_from_ltrb(x, y, x + w, y + h) if all(
            isinstance(v, (int, float)) and not isinstance(v, bool) for v in rect) else None
    else:
        rect = None
    password = raw.get("password") is True
    texts = []
    for key in ("name", "automation_id", "class"):
        v = raw.get(key)
        v = v if isinstance(v, str) else ""
        if hide and v and _looks_secret_whole(v):
            v = HIDDEN_NAME
        texts.append(v[:NAME_LIMIT])
    name, aid, cls = texts
    if password:
        name = PASSWORD_NAME
    rid = raw.get("id")
    rid = rid if valid_id(rid) else runtime_id_text(raw.get("runtime_id"))
    return {"name": name, "type": ctype, "id": rid, "automation_id": aid, "class": cls,
            "rect": rect, "enabled": raw.get("enabled") is not False, "focused": raw.get("focused") is True,
            "offscreen": raw.get("offscreen") is True, "password": password, "depth": int(depth)}


def redact_secrets(rec: Dict) -> Dict:
    """The host's secret hiding: ``name``, ``automation_id`` and ``class`` of ``rec`` that look like a credential
    (:func:`claude_arms.safety.looks_secret`, on the text as read and as the tool layer shows it) are replaced by
    :data:`HIDDEN_NAME`. Done before the filters run, so a name filter can only ever match what is shown - the number
    of matches cannot reveal a hidden name piece by piece. Returns ``rec`` (changed in place)."""
    from .safety import looks_secret
    from .sanitize import clean
    for key in ("name", "automation_id", "class"):
        v = rec.get(key)
        if isinstance(v, str) and v and v not in (PASSWORD_NAME, HIDDEN_NAME) and (
                looks_secret(v) or looks_secret(clean(v, NAME_LIMIT))):
            rec[key] = HIDDEN_NAME
    return rec


def make_foreign(root_pid: Any, root_process: Optional[str] = None,
                 hosted_ok: Optional[Callable[[int], bool]] = None) -> Callable[[Dict], bool]:
    """A predicate ``foreign(raw)`` for :func:`walk`: whether the element ``raw`` (with its ``pid``) belongs to another
    process than the listed window. UI Automation shows owned top-level windows (a credential prompt owned by a
    browser or mstsc, a file dialog) as children of their owner, also from other processes, and those were never
    checked by :func:`claude_arms.safety.check_ui_window` - which is why only the root's own process is allowed:
    another process is foreign even if it is another instance of the same program (so a Windows security prompt, a
    shell, claude-arms' own window or a lookalike can never be read through an owner), and so is an unknown pid.

    One exception, for UWP apps: their top-level window belongs to ApplicationFrameHost.exe (``root_process``) and the
    app's content hangs below it in the app's own process, as a ``Windows.UI.Core.CoreWindow``. The first such element
    below such a root names the one hosted app process; it and the elements of that process below it are accepted -
    but only if ``hosted_ok(pid)`` says that process may be read like a window of its own (not a security prompt,
    not claude-arms itself, on the host not a shell). A second CoreWindow of another process stays foreign. The
    predicate remembers that one pid, so make a new one for every walk."""
    hosted: List[int] = []
    frame_host = str(root_process or "").strip().lower() == FRAME_HOST

    def foreign(raw: Dict) -> bool:
        pid = raw.get("pid")
        if isinstance(pid, bool) or not isinstance(pid, int) or root_pid <= 0:
            return True
        if pid == root_pid:
            return False
        if hosted:
            return pid != hosted[0]
        if frame_host and hosted_ok is not None and str(raw.get("class") or "").lower() == CORE_WINDOW:
            try:
                ok = bool(hosted_ok(pid))
            except Exception:
                ok = False
            if ok:
                hosted.append(pid)
                return False
        return True
    return foreign


def hosted_app_check(proc_of: Callable[[int], str], shell_rule: bool,
                     own_pid: Optional[int]) -> Callable[[int], bool]:
    """``hosted_ok`` for :func:`make_foreign`: the process ``pid`` (its program name from ``proc_of``) passes the same
    window check as a top-level window of its own (:func:`claude_arms.safety.check_ui_window`)."""
    def ok(pid: int) -> bool:
        from .safety import SafetyError, check_ui_window
        try:
            check_ui_window({"process": proc_of(pid) or "", "class": CORE_WINDOW, "title": "", "pid": pid},
                            shell_rule, own_pid)
        except SafetyError:
            return False
        return True
    return ok


def _opt_text(q: Dict, key: str) -> Optional[str]:
    v = q.get(key)
    if v is None or v == "":
        return None
    if not isinstance(v, str):
        raise ValueError("%s must be a string" % key)
    if len(v) > MAX_TEXT:
        raise ValueError("%s is too long (at most %d characters)" % (key, MAX_TEXT))
    return v


def _opt_int(q: Dict, key: str, default: int, lo: int, hi: int) -> int:
    v = q.get(key, default)
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ValueError("%s must be an integer %d..%d" % (key, lo, hi))
    return v


def normalize_query(q: Any) -> Dict:
    """A validated query: the window (``handle`` / ``title`` substring / ``process``; none = the foreground window),
    the filters (``name`` substring, ``control_type`` name, ``automation_id``; case-insensitive), the caps
    (``max_depth``, ``limit``), ``offscreen`` (include elements UIA reports as off the screen) and ``timeout`` (s).
    Keys it does not know are ignored (tool arguments such as ``button`` share the dict). Raises ValueError."""
    if not isinstance(q, dict):
        raise ValueError("the query must be an object")
    handle = q.get("handle")
    if handle is not None and (isinstance(handle, bool) or not isinstance(handle, int) or not 0 < handle < MAX_HANDLE):
        raise ValueError("handle must be a positive integer (a window handle from list_elements)")
    ctype = q.get("control_type")
    if ctype is not None and ctype != "":
        canon = canonical_control_type(ctype)
        if canon is None:
            raise ValueError("control_type must be one of: %s" % ", ".join(CONTROL_TYPE_NAMES))
        ctype = canon
    else:
        ctype = None
    timeout_ms = q.get("timeout_ms")
    if timeout_ms is None:
        timeout = q.get("timeout", DEFAULT_TIMEOUT)
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not (
                MIN_TIMEOUT <= float(timeout) <= MAX_TIMEOUT):
            raise ValueError("timeout must be %g..%g s" % (MIN_TIMEOUT, MAX_TIMEOUT))
        timeout = float(timeout)
    else:
        timeout = _opt_int(q, "timeout_ms", int(DEFAULT_TIMEOUT * 1000), int(MIN_TIMEOUT * 1000),
                           int(MAX_TIMEOUT * 1000)) / 1000.0
    offscreen = q.get("offscreen", False)
    if not isinstance(offscreen, bool):
        raise ValueError("offscreen must be true or false")
    eid = q.get("id")
    if eid is not None and eid != "" and not valid_id(eid):
        raise ValueError("id must be an element id from list_elements (letters, digits, . _ : -, at most %d)"
                         % MAX_ID)
    return {"id": eid or None, "handle": handle, "title": _opt_text(q, "title"), "process": _opt_text(q, "process"),
            "name": _opt_text(q, "name"), "control_type": ctype, "automation_id": _opt_text(q, "automation_id"),
            "max_depth": _opt_int(q, "max_depth", DEFAULT_DEPTH, 1, MAX_DEPTH),
            "limit": _opt_int(q, "limit", DEFAULT_LIMIT, 1, MAX_LIMIT), "offscreen": offscreen, "timeout": timeout}


def matches(rec: Dict, query: Dict) -> bool:
    """Whether the element record ``rec`` passes the filters of ``query`` (and is on the screen unless
    ``offscreen``). Names match as a case-insensitive substring, type and automation id exactly (case-insensitive).
    A password field matches a name filter only by its placeholder name: its real name is never compared."""
    if not query.get("offscreen") and rec.get("offscreen"):
        return False
    name = query.get("name")
    if name and name.casefold() not in shown_name(rec).casefold():  # only what the model can see
        return False
    if query.get("id") and rec.get("id") != query["id"]:
        return False
    ctype = query.get("control_type")
    if ctype and str(rec.get("type") or "").lower() != ctype.lower():
        return False
    aid = query.get("automation_id")
    if aid and str(rec.get("automation_id") or "").casefold() != aid.casefold():
        return False
    return True


def walk(root: Any, children: Callable[[Any], Sequence[Any]], read: Callable[[Any], Dict], query: Dict,
         deadline: float, clock: Callable[[], float] = time.monotonic,
         release: Callable[[Any], None] = lambda node: None,
         foreign: Optional[Callable[[Dict], bool]] = None) -> Dict:
    """Depth-first walk below ``root`` (not included), in tree order.

    ``children(node)`` lists a node's children, ``read(node)`` returns its raw properties (:func:`element_record`),
    ``release(node)`` frees a node once it is done with (COM references; every node, the root included, is released
    exactly once, also when the walk stops early). Stops at ``query["limit"]`` matches, after :data:`MAX_VISIT`
    elements and at ``deadline`` (``clock`` time) - the result then says so in ``truncated``; elements deeper than
    ``query["max_depth"]`` are not read (``truncated`` has "depth" if some element at that depth was not expanded).
    ``foreign(raw)`` true: the element and everything below it is skipped - neither returned nor descended into -
    and counted in ``skipped_foreign``. A node that cannot be read, or whose children cannot be listed (it vanished
    mid-walk, a call timed out), is skipped the same way: counted in ``errors`` and ``truncated`` gets "errors" -
    the rest of the tree is still returned. With ``query["hide_secrets"]`` (the host) secret-looking texts are
    replaced before the filters see them (:func:`redact_secrets`).
    Returns ``{"elements": [...], "truncated": [...], "visited": n, "skipped_foreign": n, "errors": n}``."""
    limit, max_depth = query.get("limit", DEFAULT_LIMIT), query.get("max_depth", DEFAULT_DEPTH)
    hide = bool(query.get("hide_secrets"))
    out: List[Dict] = []
    truncated: List[str] = []
    visited = skipped = errors = 0
    stack: List[Any] = [(root, 0)]
    try:
        while stack:
            node, depth = stack.pop()
            try:
                if depth > 0:
                    visited += 1
                    try:
                        raw = read(node)
                        if foreign is not None and foreign(raw):
                            skipped += 1
                            continue
                        rec = element_record(raw, depth, hide)
                    except Exception:
                        errors += 1
                        continue
                    if hide:
                        redact_secrets(rec)
                    if matches(rec, query):
                        out.append(rec)
                        if len(out) >= limit:
                            truncated.append("limit")
                            break
                if depth >= max_depth:
                    if "depth" not in truncated:
                        truncated.append("depth")
                    continue
                if visited >= MAX_VISIT:
                    truncated.append("nodes")
                    break
                if clock() >= deadline:
                    truncated.append("time")
                    break
                try:
                    kids = list(children(node) or ())
                except Exception:
                    errors += 1
                    continue
                stack.extend((k, depth + 1) for k in reversed(kids))
            finally:
                release(node)
    finally:
        for node, _ in stack:
            release(node)
    if errors:
        truncated.append("errors")
    return {"elements": out, "truncated": truncated, "visited": visited, "skipped_foreign": skipped,
            "errors": errors}


class UIATimeout(BackendError):
    """A UI Automation query did not finish within its hard timeout."""


class Bounded:
    """Runs one query at a time on a worker thread of its own, with a hard timeout.

    A cross-process UI Automation call into a hung app can block for a long time, and a Python thread cannot be
    killed. So the caller waits at most ``timeout`` seconds and gets :class:`UIATimeout`; the worker is left to
    finish (a daemon thread; the walk stops by itself at its own deadline once the call returns), and while it is
    still running every further query is refused at once - at most one stuck thread exists per runner."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._worker: Optional[threading.Thread] = None

    def busy(self) -> bool:
        w = self._worker
        return w is not None and w.is_alive()

    def run(self, fn: Callable[[], Any], timeout: float) -> Any:
        box: Dict[str, Any] = {}
        done = threading.Event()

        def target() -> None:
            try:
                box["result"] = fn()
            except BaseException as e:  # noqa: B036 - handed to the caller
                box["error"] = e
            finally:
                done.set()
        with self._lock:
            if self.busy():
                raise BackendError("an earlier UI element query is still stuck (an app is not responding); element "
                                   "queries are refused until it returns. Use screenshots meanwhile, or close / wait "
                                   "for the hung app.")
            worker = threading.Thread(target=target, name="arms-uia", daemon=True)
            self._worker = worker
            worker.start()
        if not done.wait(timeout):
            raise UIATimeout("the UI element query did not finish within %.1f s (the app may be busy or not "
                             "responding); nothing was clicked. Use a screenshot instead, or try again with fewer "
                             "elements (a window handle, max_depth, filters)." % timeout)
        err = box.get("error")
        if err is not None:
            if isinstance(err, BackendError):
                raise err
            if isinstance(err, Exception):
                raise BackendError("the UI element query failed (%s: %s)" % (type(err).__name__, err))
            raise err
        return box.get("result")


def filter_records(records: Iterable[Any], query: Dict) -> List[Dict]:
    """Records (from a backend, possibly a compromised guest) re-normalised and re-filtered: malformed entries are
    dropped, password names replaced again (and, with ``query["hide_secrets"]``, secret-looking texts, before the
    filters), at most ``query["limit"]`` kept."""
    out: List[Dict] = []
    for r in records:
        if not isinstance(r, dict):
            continue
        depth = r.get("depth")
        rec = element_record(r, depth if isinstance(depth, int) and not isinstance(depth, bool) else 0,
                             bool(query.get("hide_secrets")))
        if query.get("hide_secrets"):
            redact_secrets(rec)
        if matches(rec, query):
            out.append(rec)
            if len(out) >= query.get("limit", DEFAULT_LIMIT):
                break
    return out
