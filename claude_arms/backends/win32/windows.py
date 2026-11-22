"""Top-level window enumeration and reliable focusing (with verification)."""

from __future__ import annotations

import ctypes
import ntpath
import time
from ctypes import wintypes as W
from typing import Dict, List, Optional

from . import api
from .inputs import nudge_foreground_lock
from ..base import BackendError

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


def _child_classes(hwnd, limit: int = 128) -> List[str]:
    out: List[str] = []

    def cb(child, lparam):
        out.append(_class(child))
        return len(out) < limit

    proc = api.WNDENUMPROC(cb)
    api.EnumChildWindows(hwnd, proc, 0)
    return out


def _focus_chain(tid: int, top, limit: int = 16) -> List[str]:
    """Classes from the thread's focused control up to ``top``."""
    gti = api.GUITHREADINFO()
    gti.cbSize = ctypes.sizeof(gti)
    if not api.GetGUIThreadInfo(tid, ctypes.byref(gti)) or not gti.hwndFocus:
        return []
    out: List[str] = []
    h = gti.hwndFocus
    while h and len(out) < limit:
        out.append(_class(h))
        if h == top:
            break
        h = api.GetAncestor(h, api.GA_PARENT)
    return out


def window_info(hwnd) -> Optional[Dict]:
    """What the host shell rule needs about the top-level window ``hwnd`` (see Backend.foreground_info)."""
    if not hwnd:
        return None
    pid = W.DWORD()
    tid = api.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    cls = _class(hwnd)
    info: Dict = {"process": process_name_now(pid.value), "class": cls, "title": _text(hwnd)[:200]}
    if cls == "#32770":  # a dialog: its controls tell the Run dialog apart (titles are localised)
        info["children"] = _child_classes(hwnd)
    if info["process"].lower() == "explorer.exe" and tid:
        info["focus"] = _focus_chain(tid, hwnd)
    return info


def foreground_info() -> Optional[Dict]:
    return window_info(api.GetForegroundWindow())


def window_info_at(x: int, y: int) -> Optional[Dict]:
    h = api.WindowFromPoint(W.POINT(x, y))
    if not h:
        return None
    return window_info(api.GetAncestor(h, api.GA_ROOT) or h)


def _cloaked(hwnd) -> bool:
    if api.DwmGetWindowAttribute is None:
        return False
    val = W.DWORD()
    if api.DwmGetWindowAttribute(hwnd, api.DWMWA_CLOAKED, ctypes.byref(val), ctypes.sizeof(val)) != 0:
        return False
    return bool(val.value)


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
