"""Top-level window enumeration and reliable focusing (with verification)."""

from __future__ import annotations

import ctypes
import ntpath
import time
from ctypes import wintypes as W
from typing import Dict, List, Optional, Tuple, Union

from . import api
from .inputs import nudge_foreground_lock
from ..base import BackendError
from ... import _exts_win32
from ...safety import SafetyError, name_box_name, save_dialog, wants_command_line

_SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


def process_name(pid: int, _cache: Dict[int, str] = {}) -> str:
    if pid in _cache:
        return _cache[pid]
    name = ""
    h = api.OpenProcess(api.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if h:
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = W.DWORD(len(buf))
            if api.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                name = ntpath.basename(buf.value)
        finally:
            api.CloseHandle(h)
    if len(_cache) > 512:
        _cache.clear()
    _cache[pid] = name
    return name


def running_process_names() -> List[str]:
    """Executable names of all running processes (Toolhelp snapshot)."""
    snap = api.CreateToolhelp32Snapshot(api.TH32CS_SNAPPROCESS, 0)
    if not snap or snap == api.INVALID_HANDLE_VALUE:
        return []
    names = []
    try:
        pe = api.PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(pe)
        ok = api.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            names.append(pe.szExeFile)
            ok = api.Process32NextW(snap, ctypes.byref(pe))
    finally:
        api.CloseHandle(snap)
    return names


def _text(hwnd) -> str:
    n = api.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    api.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _class(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    api.GetClassNameW(hwnd, buf, 256)
    return buf.value


def foreground_class() -> Optional[str]:
    """Class name of the foreground window; None when there is none (secure desktop, switching)."""
    fg = api.GetForegroundWindow()
    if not fg:
        return None
    return _class(fg) or None


def process_name_now(pid: int) -> str:
    """Image name of ``pid`` read now (no cache: a reused pid must never inherit an old name); "" if unreadable."""
    if not pid:
        return ""
    h = api.OpenProcess(api.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = W.DWORD(len(buf))
        if api.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return ntpath.basename(buf.value)
        return ""
    finally:
        api.CloseHandle(h)


def process_command_line(pid: int) -> Optional[str]:
    """The command line of ``pid`` read now (NtQueryInformationProcess, ProcessCommandLineInformation); None if it
    cannot be read. Only for telling launchers apart (rundll32 shell32.dll,#61 / appwiz.cpl,NewLinkHere, IDLE)."""
    if not pid or api.NtQueryInformationProcess is None:
        return None
    h = api.OpenProcess(api.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return None
    try:
        size = 4096
        for _ in range(3):
            buf = ctypes.create_string_buffer(size)
            need = W.ULONG()
            status = api.NtQueryInformationProcess(h, api.PROCESS_COMMAND_LINE_INFORMATION, buf, size,
                                                   ctypes.byref(need))
            if status == api.STATUS_INFO_LENGTH_MISMATCH and 0 < need.value <= 1 << 20:
                size = need.value
                continue
            if status != 0:
                return None
            us = api.UNICODE_STRING.from_buffer(buf)
            if not us.Buffer or us.Length == 0:
                return ""
            return ctypes.wstring_at(us.Buffer, us.Length // 2)
        return None
    finally:
        api.CloseHandle(h)


def _controls(hwnd, limit: int = 160) -> List[Tuple[int, str, int]]:
    """(handle, class, control id) of the descendants of a dialog."""
    out: List[Tuple[int, str, int]] = []

    def cb(child, lparam):
        out.append((child, _class(child), int(api.GetDlgCtrlID(child))))
        return len(out) < limit

    proc = api.WNDENUMPROC(cb)
    api.EnumChildWindows(hwnd, proc, 0)
    return out


def _control_text(hwnd, limit: int = 520) -> Optional[str]:
    """Text of another program's edit / combo box (WM_GETTEXT with a timeout); None if it cannot be read."""
    buf = ctypes.create_unicode_buffer(limit)
    res = ctypes.c_size_t()
    ok = api.SendMessageTimeoutW(hwnd, api.WM_GETTEXT, limit, ctypes.cast(buf, ctypes.c_void_p).value,
                                 api.SMTO_ABORTIFHUNG | api.SMTO_BLOCK, 200, ctypes.byref(res))
    if not ok:
        return None
    return buf.value


def _parent(hwnd):
    """The parent window (GA_PARENT: never the owner); None / 0 at the top."""
    return api.GetAncestor(hwnd, api.GA_PARENT)


def _thread_process(hwnd) -> Tuple[int, int]:
    pid = W.DWORD()
    tid = api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(tid or 0), int(pid.value)


def window_pid(hwnd) -> int:
    """The process that owns window ``hwnd`` (Win32), 0 if it is gone or cannot be asked."""
    try:
        return _thread_process(hwnd)[1]
    except Exception:
        return 0


def _focused(tid: int):
    """The control that has the keyboard focus in thread ``tid``; None if there is none."""
    gti = api.GUITHREADINFO()
    gti.cbSize = ctypes.sizeof(gti)
    if not api.GetGUIThreadInfo(tid, ctypes.byref(gti)) or not gti.hwndFocus:
        return None
    return gti.hwndFocus


def _ancestor_classes(hwnd, top, limit: int = 16) -> List[str]:
    """Classes of the parents of ``hwnd`` up to (not including) ``top``; [] if ``top`` is not reached."""
    out: List[str] = []
    h = _parent(hwnd)
    while h and len(out) < limit:
        if h == top:
            return out
        out.append(_class(h))
        h = _parent(h)
    return []


def _focus_chain(tid: int, top, limit: int = 16) -> Tuple[List[str], Optional[int]]:
    """Classes from the thread's focused control up to ``top``, and the focused control; ([], None) if the focus is
    not inside ``top`` (another window of the same thread) or there is none."""
    focused = _focused(tid)
    if not focused:
        return [], None
    out: List[str] = []
    h = focused
    while h and len(out) < limit:
        out.append(_class(h))
        if h == top:
            return out, focused
        h = _parent(h)
    return [], None


_TEXT_CLASSES = frozenset({"edit", "combobox", "comboboxex32"})
# The "File name" box of the common file dialogs (all checked on a real Windows 11 desktop):
# * Vista-style Save As (IFileSaveDialog, GetSaveFileName): an Edit with id 1001 inside a ComboBox with id 0 (under
#   FloatNotifySink / DirectUIHWND) - the address bar's ToolbarWindow32 has id 1001 too, and while it is being edited
#   its own Edit sits in a ComboBox under "Address Band Root", so the parent and the ancestors decide;
# * Vista-style Open (IFileOpenDialog) and old-style (hooked / templated) Open and Save As: the ComboBoxEx32 1148;
# * the pre-Explorer dialog: the Edit 1152.
_SAVE_NAME_ID = 1001
_FILE_NAME_IDS = (1148, 1152)
_ADDRESS_ANCESTORS = frozenset({"address band root", "breadcrumb parent"})
_OK_BUTTON_ID = 1  # "Save" / "Open" (localised): tells old-style Save As from Open


def _file_name_box(dialog, controls: List[Tuple[int, str, int]]) -> Tuple[Optional[int], int]:
    """The file name box of a file dialog and the id it was found by (1001, 1148, 1152); (None, 0) if none."""
    for h, c, i in controls:
        if i == _SAVE_NAME_ID and c.lower() == "edit":
            parents = [p.lower() for p in _ancestor_classes(h, dialog)]
            if parents and parents[0] == "combobox" and not _ADDRESS_ANCESTORS.intersection(parents):
                return h, _SAVE_NAME_ID
    for want in _FILE_NAME_IDS:
        box = next((h for h, c, i in controls if i == want and c.lower() in _TEXT_CLASSES), None)
        if box:
            return box, want
    return None, 0


def root_of(hwnd) -> int:
    """The top-level window ``hwnd`` lives in (GA_ROOT; the window itself if it is one); 0 if unknown."""
    try:
        return int(api.GetAncestor(hwnd, api.GA_ROOT) or 0)
    except Exception:
        return 0


def hosted_hwnd_info(hwnd, frame) -> Optional[Dict]:
    """What :func:`claude_arms.uia.hosted_window` needs about ``hwnd``, the CoreWindow of a UWP app: its process id
    and program, its real class and title, and ``child_of_frame`` - whether the top-level window it lives in is
    ``frame`` (the ApplicationFrameWindow being listed) and it is not that frame itself. None if it is gone."""
    try:
        if not hwnd or not api.IsWindow(hwnd):
            return None
        _, pid = _thread_process(hwnd)
        return {"pid": pid, "process": process_name_now(pid), "class": _class(hwnd), "title": _text(hwnd)[:200],
                "child_of_frame": int(hwnd) != int(frame) and root_of(hwnd) == int(frame)}
    except Exception:
        return None


def _owner(hwnd):
    try:
        return api.GetWindow(hwnd, api.GW_OWNER) or 0
    except Exception:
        return 0


def _owner_chain(hwnd, limit: int = 8) -> List[int]:
    """The owners of ``hwnd`` (GW_OWNER), nearest first, at most ``limit``; stops at a cycle."""
    out: List[int] = []
    cur = hwnd
    while len(out) < limit:
        cur = _owner(cur)
        if not cur or int(cur) in out or int(cur) == int(hwnd):
            break
        out.append(int(cur))
    return out


# Read-only filesystem / registry lookups (claude_arms._exts_win32), here so that tests can replace them.
def _usable_folder(path: str) -> bool:
    return _exts_win32.usable_folder(path)


def _named_files(folder: str, name: str) -> Optional[List[str]]:
    return _exts_win32.named_files(folder, name)


def _hide_ext() -> Optional[bool]:
    return _exts_win32.hide_file_ext()


def _known_folders() -> Dict[str, Union[str, Tuple[str, ...]]]:
    return _exts_win32.known_folders()


_ADDRESS_SEPARATORS = (": ", "\uff1a")  # "Address: x", "Adresse : x"; the full-width colon of CJK languages


def _address_candidates(text: str) -> List[str]:
    """What an address bar's text may name: the text after its localised prefix ("Address: ", "Адрес: ",
    "Adresse : ", "地址：") and the whole text."""
    t = text.strip()
    out = []
    for sep in _ADDRESS_SEPARATORS:
        if sep in t:
            out.append(t.split(sep, 1)[1].strip())
    out.append(t)
    return [c for c in out if c]


def _address_folders(text: Optional[str]) -> Optional[List[str]]:
    """The folders shown for an address bar's text: "Address: C:\\x" (the prefix is localised, so the text after the
    first ": " or full-width "：") or the bare path; or a known folder shown by its name ("Address: Downloads", the
    account name for the profile folder: :func:`_known_folders`) - for a view that merges several folders (a library
    such as "Libraries\\Documents": all its locations, the default save location first; "Desktop": the user's Desktop
    and the Public Desktop) all of them. None unless each is an existing local folder (:func:`_usable_folder`, bounded
    per folder): one folder of a merged view that cannot be read makes the view unknown."""
    if not isinstance(text, str):
        return None
    cands = _address_candidates(text)
    for cand in cands:
        if _usable_folder(cand):
            return [ntpath.normpath(cand)]
    known = None
    for cand in cands:
        if ntpath.isabs(cand) or (len(cand) >= 2 and cand[1] == ":"):
            continue  # a path that is not a usable folder is not looked up by name
        if known is None:
            known = _known_folders()
        got = known.get(cand.casefold())
        paths = [got] if isinstance(got, str) else list(got) if isinstance(got, (list, tuple)) else []
        if (paths and len(paths) <= _exts_win32.MAX_VIEW_FOLDERS
                and all(isinstance(p, str) and p and _usable_folder(p) for p in paths)):
            return [ntpath.normpath(p) for p in paths]
    return None


def _named_in(folders: List[str], name: str) -> Optional[List[str]]:
    """The files ``<name>.*`` in all of ``folders`` (one bounded directory query each, :func:`_named_files`); None if
    any of them cannot be listed."""
    out: List[str] = []
    for folder in folders:
        got = _named_files(folder, name)
        if got is None:
            return None
        out.extend(f for f in got if f not in out)
    return out


def _save_folder(dialog, controls: List[Tuple[int, str, int]]) -> Tuple[Optional[List[str]], Optional[str]]:
    """The folders a Vista-style file dialog shows - from the text of its address bar's breadcrumb (ToolbarWindow32
    1001 under "Address Band Root"), else the address bar's edit box if it is open (:func:`_address_folders`; the
    folder files are saved into first) - and the first address text read (None if none could be read). The folders
    are None if no text names existing local folders (old-style dialogs show only a folder name; "This PC", network
    places have no local path)."""
    crumbs, edits = [], []
    for h, c, i in controls:
        cl = c.lower()
        if cl not in ("toolbarwindow32", "edit") or (cl == "toolbarwindow32" and i != _SAVE_NAME_ID):
            continue
        if _ADDRESS_ANCESTORS.intersection(p.lower() for p in _ancestor_classes(h, dialog)):
            (crumbs if cl == "toolbarwindow32" else edits).append(h)
    shown = None
    for h in crumbs + edits:
        text = _control_text(h)
        if shown is None and isinstance(text, str) and text.strip():
            shown = text.strip()[:200]
        folders = _address_folders(text)
        if folders:
            return folders, shown
    return None, shown


def _disk_facts(dialog, controls: List[Tuple[int, str, int]], filename: str) -> Dict:
    """For a Save dialog whose name box shows ``filename``: ``folder`` (where it saves: :func:`_save_folder`),
    ``hide_ext`` (HideFileExt) and ``named_files`` - the names of the files ``<name>.*`` the dialog shows for the
    name: next to where it would be saved, and for a bare name in a merged view (a library, Desktop) in every folder
    of it (one directory query each; None if a folder is unknown or cannot be listed, [] if there is nothing to look
    up); when the folder is unknown also ``address``: the address bar's text (None if it could not be read)."""
    folders, shown = _save_folder(dialog, controls)
    folder = folders[0] if folders else None
    facts: Dict = {"folder": folder, "hide_ext": _hide_ext(), "named_files": None}
    if folder is None:
        facts["address"] = shown
    name = name_box_name(filename)
    if name is None:
        facts["named_files"] = []
        return facts
    if folder:
        full = ntpath.normpath(ntpath.join(folder, name))
    elif ntpath.isabs(name):
        full = ntpath.normpath(name)
    else:
        return facts
    where, base = ntpath.split(full)
    if base and where:
        if folders and where == folder:
            facts["named_files"] = _named_in(folders, base)
        elif _usable_folder(where):
            facts["named_files"] = _named_files(where, base)
    return facts


def window_info(hwnd, look_owner: bool = True) -> Optional[Dict]:
    """What the host shell rule needs about the top-level window ``hwnd`` (see Backend.foreground_info).

    Read-only queries: program, class, title; for dialogs their controls (class and id), and for file dialogs the
    text of the file name box (``filename``, None if it cannot be read), the id it was found by (``filename_id``)
    and, with a 1148 box, the text of the OK button (``ok_text``); for a Save dialog with a readable name box also
    ``folder``, ``hide_ext`` and ``named_files`` (and ``address`` when the folder is unknown: :func:`_disk_facts`);
    for a dialog without a file name box that is owned by another dialog (the "Confirm Save As ... Replace?" prompt of
    a Save dialog) that dialog as ``owner`` (the same keys, without its focus); for File Explorer and dialogs the focus chain and the text of a focused edit box; for
    rundll32 and Python the command line."""
    if not hwnd:
        return None
    tid, pid = _thread_process(hwnd)
    cls = _class(hwnd)
    proc = process_name_now(pid)
    info: Dict = {"process": proc, "class": cls, "title": _text(hwnd)[:200]}
    if cls == "#32770":  # a dialog: its controls tell the Run dialog and file dialogs apart (titles are localised)
        controls = _controls(hwnd)
        info["children"] = [c for _, c, _ in controls]
        info["controls"] = [[c, i] for _, c, i in controls]
        box, box_id = _file_name_box(hwnd, controls)
        if box:
            info["filename"] = _control_text(box)
            info["filename_id"] = box_id
            if box_id == 1148:
                ok = next((h for h, c, i in controls if i == _OK_BUTTON_ID and c.lower() == "button"), None)
                info["ok_text"] = _control_text(ok) if ok else None
            if isinstance(info["filename"], str) and save_dialog(info):
                info.update(_disk_facts(hwnd, controls, info["filename"]))
        elif look_owner:
            own = _owner(hwnd)
            if own and own != hwnd and _class(own) == "#32770":
                owner = window_info(own, look_owner=False)
                if owner is not None:
                    info["owner"] = {k: v for k, v in owner.items() if k not in ("focus", "focus_text")}
    if wants_command_line(proc):
        info["cmdline"] = process_command_line(pid)  # None: could not be read
    if tid and (proc.lower() == "explorer.exe" or cls == "#32770"):
        chain, focused = _focus_chain(tid, hwnd)
        info["focus"] = chain
        if focused and chain and chain[0].lower() in _TEXT_CLASSES:
            info["focus_text"] = _control_text(focused)
    return info


def foreground_info() -> Optional[Dict]:
    return window_info(api.GetForegroundWindow())


_TASKBARS = frozenset({"shell_traywnd", "shell_secondarytraywnd"})


def _window_rect(hwnd) -> List[int]:
    r = W.RECT()
    if not api.GetWindowRect(hwnd, ctypes.byref(r)):
        return [0, 0, 0, 0]
    return [r.left, r.top, r.right, r.bottom]


def tray_point(parts: List[Tuple[str, bool, List[int]]], x: int, y: int) -> bool:
    """Whether (x, y) is in the notification area of a taskbar: inside a visible ``TrayNotifyWnd`` and not inside the
    Start button (the ``Start`` child, visible or not - Windows 11 draws the button with XAML over an invisible
    child that still has its rectangle). ``parts``: (class, visible, [left, top, right, bottom]) of the taskbar's
    descendants."""
    def inside(r: List[int]) -> bool:
        return r[0] <= x < r[2] and r[1] <= y < r[3]
    if any(c.lower() == "start" and inside(r) for c, _, r in parts):
        return False
    return any(c.lower() == "traynotifywnd" and vis and inside(r) for c, vis, r in parts)


def window_info_at(x: int, y: int) -> Optional[Dict]:
    """:func:`window_info` of the top-level window under (x, y); on a taskbar also ``tray_area``: whether the point is
    in its notification area (:func:`tray_point`)."""
    h = api.WindowFromPoint(W.POINT(x, y))
    if not h:
        return None
    root = api.GetAncestor(h, api.GA_ROOT) or h
    info = window_info(root)
    if info is not None:
        info["handle"] = int(root)  # which window exactly (click_element: the element's own window, not a twin)
        info["pid"] = _thread_process(root)[1]
        info["owners"] = _owner_chain(root)  # click_element: an owned popup of the listed window is still its own
    if info is not None and str(info.get("class") or "").lower() in _TASKBARS:
        parts = [(c, bool(api.IsWindowVisible(ch)), _window_rect(ch)) for ch, c, _ in _controls(root, 64)]
        info["tray_area"] = tray_point(parts, x, y)
    return info


def _cloaked(hwnd, fail_closed: bool = False) -> bool:
    """Whether DWM cloaks the window (another virtual desktop, a suspended UWP app). When the answer cannot be had,
    ``fail_closed`` (the host's visibility rule) says "cloaked"; a window list leaves such a window in."""
    if api.DwmGetWindowAttribute is None:
        return fail_closed
    val = W.DWORD()
    if api.DwmGetWindowAttribute(hwnd, api.DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val)) != 0:
        return fail_closed
    return bool(val.value)


def _off_every_monitor(hwnd) -> bool:
    """Whether the window's rectangle touches no monitor at all (placed at -30000,-30000, say). Unknown: True."""
    try:
        x, y, w, h = _rect(hwnd)
        r = W.RECT(x, y, x + max(w, 1), y + max(h, 1))
        return not api.MonitorFromRect(ctypes.byref(r), api.MONITOR_DEFAULTTONULL)
    except Exception:
        return True


TRANSPARENT_BELOW = 8  # a constant alpha below this draws (almost) nothing: 1 of 255 is as good as 0


def _fully_transparent(hwnd) -> bool:
    """Whether the window is layered with a constant alpha below :data:`TRANSPARENT_BELOW` (it is "visible" but draws
    nothing a person could see). A layered window
    that cannot be queried (per-pixel alpha, UpdateLayeredWindow) is not counted as transparent."""
    try:
        if not api.GetWindowLongW(hwnd, api.GWL_EXSTYLE) & api.WS_EX_LAYERED:
            return False
        key, alpha, flags = W.DWORD(), ctypes.c_ubyte(), W.DWORD()
        if not api.GetLayeredWindowAttributes(hwnd, ctypes.byref(key), ctypes.byref(alpha), ctypes.byref(flags)):
            return False
        return bool(flags.value & api.LWA_ALPHA) and alpha.value < TRANSPARENT_BELOW
    except Exception:
        return False


def _rect(hwnd) -> List[int]:
    r = W.RECT()
    ok = False
    if api.DwmGetWindowAttribute is not None:
        ok = api.DwmGetWindowAttribute(hwnd, api.DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(r),
                                       ctypes.sizeof(r)) == 0
    if not ok:
        api.GetWindowRect(hwnd, ctypes.byref(r))
    return [r.left, r.top, r.right - r.left, r.bottom - r.top]


def _root_owner(hwnd):
    return api.GetAncestor(hwnd, api.GA_ROOTOWNER) or hwnd


def list_windows() -> List[Dict]:
    out: List[Dict] = []
    fg = api.GetForegroundWindow()
    fg_root = _root_owner(fg) if fg else None

    def cb(hwnd, lparam):
        try:
            if not api.IsWindowVisible(hwnd):
                return True
            title = _text(hwnd)
            if not title:
                return True
            ex = api.GetWindowLongW(hwnd, api.GWL_EXSTYLE)
            if (ex & api.WS_EX_TOOLWINDOW) and not (ex & api.WS_EX_APPWINDOW):
                return True
            cls = _class(hwnd)
            if cls in _SKIP_CLASSES or _cloaked(hwnd):
                return True
            pid = W.DWORD()
            api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            out.append({
                "handle": int(hwnd),
                "title": title,
                "process": process_name(pid.value),
                "pid": int(pid.value),
                "class": cls,  # for the host shell rule (focus_window); not shown to the model
                "rect": _rect(hwnd),
                "minimized": bool(api.IsIconic(hwnd)),
                "maximized": bool(api.IsZoomed(hwnd)),
                "foreground": bool(fg) and (hwnd == fg or hwnd == fg_root),
                "active": bool(fg) and hwnd == fg,  # exactly the foreground window (not its owner)
            })
        except Exception:  # a window can disappear mid-enumeration
            pass
        return True

    proc = api.WNDENUMPROC(cb)
    api.EnumWindows(proc, 0)
    return out


def _norm_proc(name: str) -> str:
    n = name.strip().lower()
    return n[:-4] if n.endswith(".exe") else n


def find_window(title: Optional[str], process: Optional[str]) -> Dict:
    if not title and not process:
        raise BackendError("give a window title (substring) or a process name")
    wins = list_windows()
    t = (title or "").strip().lower()
    p = _norm_proc(process) if process else None
    matches = [w for w in wins
               if (not t or t in w["title"].lower()) and (p is None or _norm_proc(w["process"]) == p)]
    if not matches:
        names = ", ".join(repr(w["title"][:40]) for w in wins[:12])
        raise BackendError("no window matches%s%s. Open windows: %s"
                           % (" title~%r" % title if title else "", " process=%r" % process if process else "",
                              names or "(none)"))
    exact = [w for w in matches if t and w["title"].lower() == t]
    return (exact or matches)[0]  # EnumWindows order = z-order, topmost first


def ui_window(handle: Optional[int], title: Optional[str], process: Optional[str]) -> int:
    """The top-level window whose UI elements are listed: ``handle`` (must be a visible top-level window), else the
    first window matching ``title`` / ``process`` like focus_window picks it, else the foreground window."""
    if handle is not None:
        if not api.IsWindow(handle) or not api.IsWindowVisible(handle) or \
                int(api.GetAncestor(handle, api.GA_ROOT) or 0) != int(handle):
            raise BackendError("no visible top-level window has the handle %d (it may have closed)" % handle)
        return int(handle)
    if title or process:
        return int(find_window(title, process)["handle"])
    fg = api.GetForegroundWindow()
    if not fg:
        raise BackendError("there is no foreground window right now (switching windows, or a secure desktop); take a "
                           "screenshot and try again")
    return int(api.GetAncestor(fg, api.GA_ROOT) or fg)


def ensure_on_screen(hwnd) -> None:
    """Raise SafetyError unless the top-level window ``hwnd`` is shown on the current desktop: not minimized, not
    cloaked (DWM cloaks windows of other virtual desktops and suspended UWP windows; unknown counts as cloaked), still
    visible, on at least one monitor (not parked at -30000,-30000) and not fully transparent (layered, alpha 0).
    Used on the host, where listing elements must not read what the user cannot see; the world does not apply it."""
    if not api.IsWindow(hwnd) or not api.IsWindowVisible(hwnd):
        raise SafetyError("refused on the user's real desktop: that window is not visible any more.")
    if api.IsIconic(hwnd):
        raise SafetyError("refused on the user's real desktop: the window is minimized - its elements are not "
                          "listed while the user cannot see it. Restore it first (focus_window) or ask the user.")
    if _cloaked(hwnd, fail_closed=True):
        raise SafetyError("refused on the user's real desktop: the window is hidden (on another virtual desktop or "
                          "suspended) - its elements are not listed while the user cannot see it.")
    if _off_every_monitor(hwnd):
        raise SafetyError("refused on the user's real desktop: the window is positioned outside every monitor - its "
                          "elements are not listed while the user cannot see it.")
    if _fully_transparent(hwnd):
        raise SafetyError("refused on the user's real desktop: the window is fully transparent - its elements are "
                          "not listed while the user cannot see it.")


def _is_foreground(hwnd) -> bool:
    fg = api.GetForegroundWindow()
    return bool(fg) and (fg == hwnd or _root_owner(fg) == _root_owner(hwnd))


def _wait_foreground(hwnd, timeout: float = 0.6) -> bool:
    end = time.monotonic() + timeout
    while True:
        if _is_foreground(hwnd):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.03)


def focus(title: Optional[str] = None, process: Optional[str] = None) -> Dict:
    """Bring a matching window to the foreground and verify; raise if it did not work."""
    win = find_window(title, process)
    hwnd = win["handle"]  # plain int: ctypes converts it for HWND arguments and it compares cleanly
    if not api.IsWindow(hwnd):
        raise BackendError("window closed before it could be focused")
    # Restore only when minimized: SW_RESTORE on a maximized window would un-maximize it.
    if api.IsIconic(hwnd):
        api.ShowWindow(hwnd, api.SW_RESTORE)
    if _is_foreground(hwnd):
        return dict(win, foreground=True, method="already")
    api.SetForegroundWindow(hwnd)
    if _wait_foreground(hwnd, 0.3):
        return dict(win, foreground=True, method="direct")
    # Attach to the foreground thread's input queue, which lifts the foreground lock.
    fg = api.GetForegroundWindow()
    fg_tid = api.GetWindowThreadProcessId(fg, None) if fg else 0
    my_tid = api.GetCurrentThreadId()
    attached = bool(fg_tid and fg_tid != my_tid and api.AttachThreadInput(my_tid, fg_tid, True))
    try:
        api.BringWindowToTop(hwnd)
        api.SetForegroundWindow(hwnd)
    finally:
        if attached:
            api.AttachThreadInput(my_tid, fg_tid, False)
    if _wait_foreground(hwnd):
        return dict(win, foreground=True, method="attach")
    nudge_foreground_lock()
    api.SetForegroundWindow(hwnd)
    if _wait_foreground(hwnd):
        return dict(win, foreground=True, method="input-nudge")
    raise BackendError("could not bring %r to the foreground (Windows refused). Do not type into it: "
                       "take a screenshot and click its title bar or taskbar button instead." % win["title"])
