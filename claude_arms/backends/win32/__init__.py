"""The Win32 backend: a real Windows desktop driven through GDI and SendInput (ctypes only).

Used directly for the host desktop (opt-in) and by the guest agent inside the
parallel world.
"""

from __future__ import annotations

import ctypes
from typing import Dict, List, Optional, Sequence, Tuple

from ..base import AbortCheck, Backend, BackendError, Capture
from ...geometry import Monitor, Rect
from ... import keys as K


class Win32Backend(Backend):
    name = "win32"

    def __init__(self) -> None:
        from . import api  # import lazily: fails cleanly off Windows
        self._api = api
        self.dpi_mode = api.ensure_dpi_awareness()
        from . import inputs, screen, windows
        self._inputs, self._screen, self._windows = inputs, screen, windows

    # --- screen ---
    def monitors(self) -> List[Monitor]:
        return self._screen.monitors()

    def capture(self, src: Rect, width: int, height: int, cursor: bool = True) -> Capture:
        return self._screen.capture(src, width, height, cursor)

    def cursor_pos(self) -> Tuple[int, int]:
        return self._screen.cursor_pos()

    # --- input ---
    def move(self, x: int, y: int) -> None:
        self._inputs.move_to(x, y)

    def click(self, x: int, y: int, button: str = "left", count: int = 1,
              modifiers: Sequence[str] = (), between: Optional[AbortCheck] = None) -> None:
        self._inputs.click(x, y, button, count, [K.canonical(m) for m in modifiers], between=between)

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left",
             abort: Optional[AbortCheck] = None) -> None:
        self._inputs.drag(x1, y1, x2, y2, button, abort=abort)

    def scroll(self, x: int, y: int, dx: int, dy: int, abort: Optional[AbortCheck] = None) -> None:
        self._inputs.scroll(x, y, dx, dy, abort=abort)

    def press_keys(self, combos: List[List[str]], abort: Optional[AbortCheck] = None) -> None:
        self._inputs.press_keys([[K.canonical(k) for k in c] for c in combos], abort=abort)

    def type_text(self, text: str, abort: Optional[AbortCheck] = None) -> None:
        self._inputs.type_text(text, abort=abort)

    # --- windows ---
    def list_windows(self) -> List[Dict]:
        return self._windows.list_windows()

    def focus_window(self, title: Optional[str] = None, process: Optional[str] = None) -> Dict:
        return self._windows.focus(title, process)

    def foreground_class(self) -> Optional[str]:
        return self._windows.foreground_class()

    def foreground_info(self) -> Optional[Dict]:
        return self._windows.foreground_info()

    def window_info_at(self, x: int, y: int) -> Optional[Dict]:
        return self._windows.window_info_at(x, y)

    # --- UI elements (UI Automation, read-only) ---
    def ui_elements(self, query: Dict, window_check=None) -> Dict:
        hwnd = self._windows.ui_window(query.get("handle"), query.get("title"), query.get("process"))
        if query.get("on_screen_only"):  # the host: only what the user can see (the world lists any window)
            self._windows.ensure_on_screen(hwnd)
        info = self._windows.window_info(hwnd) or {}
        _, pid = self._windows._thread_process(hwnd)
        info = dict(info, handle=int(hwnd), pid=pid, rect=self._windows._rect(hwnd))
        if window_check is not None:
            window_check(dict(info))  # before a single element is read
        from . import uia
        from ... import uia as core_uia
        res = uia.run_query(int(hwnd), query, pid, str(info.get("process") or ""))
        # After the read: still the same window (a handle can be destroyed and reused), checked once more.
        _, pid_now = self._windows._thread_process(hwnd)
        if not self._api.IsWindow(hwnd) or pid_now != pid:
            raise BackendError("the window changed while its elements were read (it closed or was replaced); "
                               "nothing was returned. Take a screenshot and try again.")
        if window_check is not None:
            window_check(dict(info, process=self._windows.process_name_now(pid_now) or info.get("process")))
        for hosted_pid, hosted_hwnd in res.pop("hosted", None) or ():  # a UWP frame's app window: again as well
            now = core_uia.hosted_window(lambda h: self._windows.hosted_hwnd_info(h, hwnd), self._windows.process_name_now,
                                    hosted_pid, hosted_hwnd)
            if now is None:
                raise BackendError("the window changed while its elements were read (it closed or was replaced); "
                                   "nothing was returned. Take a screenshot and try again.")
            if window_check is not None:
                window_check(now)
        if query.get("on_screen_only"):
            self._windows.ensure_on_screen(hwnd)
        res["window"] = {k: info.get(k) for k in ("handle", "title", "process", "class", "pid", "rect")}
        return res

    def element_at_point_matches(self, runtime_id, x: int, y: int, exact: bool = False,
                                 element_id: Optional[str] = None) -> bool:
        from . import uia
        return uia.run_point_check(int(x), int(y), list(runtime_id), exact=bool(exact), element_id=element_id)

    # --- host-only probes used by the safety guard ---
    def last_input_tick(self) -> int:
        info = self._api.LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not self._api.GetLastInputInfo(ctypes.byref(info)):
            return 0
        return int(info.dwTime)

    def key_down(self, vk: int) -> bool:
        return bool(self._api.GetAsyncKeyState(vk) & 0x8000)

    def window_at(self, x: int, y: int) -> int:
        from ctypes import wintypes as W
        h = self._api.WindowFromPoint(W.POINT(x, y))
        return int(self._api.GetAncestor(h, self._api.GA_ROOT) or 0) if h else 0


def is_supported() -> bool:
    import sys
    return sys.platform == "win32"


__all__ = ["Win32Backend", "BackendError", "is_supported"]
