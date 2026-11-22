"""The Win32 window behind :func:`claude_arms.consent._show_dialog` (ctypes, standard library only).

All decisions live in :class:`claude_arms.consent.ConsentState`; this module only creates the window, runs
its message loop through ``ConsentState.filter`` and reports the result. Tests never import it (they cannot
show a real window); it is imported lazily, on Windows, when the dialog is really shown.
"""

from __future__ import annotations

import ctypes
import itertools
from ctypes import wintypes as W

from .consent import (ALLOW_LABEL, ALLOW_WAIT_LABEL, DENY, DENY_LABEL, DROP, SOURCE_HARDWARE, SOURCE_INJECTED,
                      SOURCE_POSTED, SOURCE_UNKNOWN, WM_KEYFIRST, WM_KEYLAST, WM_LBUTTONUP, WM_MOUSEFIRST,
                      WM_MOUSELAST, ConsentState, dialog_height)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)

WM_DESTROY, WM_ACTIVATE, WM_CLOSE, WM_QUIT, WM_SETFONT = 0x0002, 0x0006, 0x0010, 0x0012, 0x0030
WM_COMMAND, WM_TIMER = 0x0111, 0x0113
PM_REMOVE = 0x0001
WS_POPUP, WS_CAPTION, WS_SYSMENU, WS_VISIBLE, WS_CHILD = 0x80000000, 0x00C00000, 0x00080000, 0x10000000, 0x40000000
WS_DISABLED, WS_TABSTOP = 0x08000000, 0x00010000
WS_EX_DLGMODALFRAME, WS_EX_TOPMOST, WS_EX_APPWINDOW = 0x00000001, 0x00000008, 0x00040000
SS_LEFT, SS_NOPREFIX, BS_PUSHBUTTON, BN_CLICKED = 0x0000, 0x0080, 0x0000, 0
SW_SHOWNORMAL, SM_CXSCREEN, SM_CYSCREEN, COLOR_BTNFACE, DEFAULT_GUI_FONT = 1, 0, 1, 15, 17
ID_ALLOW, ID_DENY, ID_TIMER = 101, 102, 1
WIDTH = 660  # the height follows the text (consent.dialog_height): weakened settings add lines

_counter = itertools.count(1)


IMO_UNAVAILABLE, IMO_HARDWARE = 0, 1  # INPUT_MESSAGE_ORIGIN_ID (IMO_INJECTED = 2, IMO_SYSTEM = 4)


class INPUT_MESSAGE_SOURCE(ctypes.Structure):
    _fields_ = [("deviceType", ctypes.c_int), ("originId", ctypes.c_int)]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", W.UINT), ("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON),
                ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH), ("lpszMenuName", W.LPCWSTR),
                ("lpszClassName", W.LPCWSTR), ("hIconSm", W.HICON)]


def _api():
    u32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    g32 = ctypes.WinDLL("gdi32", use_last_error=True)
    sig = {
        "RegisterClassExW": (W.ATOM, [ctypes.POINTER(WNDCLASSEXW)]),
        "UnregisterClassW": (W.BOOL, [W.LPCWSTR, W.HINSTANCE]),
        "CreateWindowExW": (W.HWND, [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
                                     ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]),
        "DefWindowProcW": (LRESULT, [W.HWND, W.UINT, W.WPARAM, W.LPARAM]),
        "DestroyWindow": (W.BOOL, [W.HWND]),
        "IsWindow": (W.BOOL, [W.HWND]),
        "ShowWindow": (W.BOOL, [W.HWND, ctypes.c_int]),
        "UpdateWindow": (W.BOOL, [W.HWND]),
        "SetForegroundWindow": (W.BOOL, [W.HWND]),
        "GetForegroundWindow": (W.HWND, []),
        "EnableWindow": (W.BOOL, [W.HWND, W.BOOL]),
        "IsWindowEnabled": (W.BOOL, [W.HWND]),
        "SetWindowTextW": (W.BOOL, [W.HWND, W.LPCWSTR]),
        "SetFocus": (W.HWND, [W.HWND]),
        "SetTimer": (ctypes.c_size_t, [W.HWND, ctypes.c_size_t, W.UINT, W.LPVOID]),
        "KillTimer": (W.BOOL, [W.HWND, ctypes.c_size_t]),
        "GetMessageW": (W.BOOL, [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]),
        "PeekMessageW": (W.BOOL, [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT, W.UINT]),
        "TranslateMessage": (W.BOOL, [ctypes.POINTER(W.MSG)]),
        "DispatchMessageW": (LRESULT, [ctypes.POINTER(W.MSG)]),
        "PostQuitMessage": (None, [ctypes.c_int]),
        "SendMessageW": (LRESULT, [W.HWND, W.UINT, W.WPARAM, W.LPARAM]),
        "GetSystemMetrics": (ctypes.c_int, [ctypes.c_int]),
        "LoadCursorW": (W.HANDLE, [W.HINSTANCE, W.LPVOID]),
        "GetSysColorBrush": (W.HBRUSH, [ctypes.c_int]),
        "GetClientRect": (W.BOOL, [W.HWND, ctypes.POINTER(W.RECT)]),
    }
    for name, (res, args) in sig.items():
        fn = getattr(u32, name)
        fn.restype, fn.argtypes = res, args
    try:  # Windows 8+
        u32.GetCurrentInputMessageSource.restype = W.BOOL
        u32.GetCurrentInputMessageSource.argtypes = [ctypes.POINTER(INPUT_MESSAGE_SOURCE)]
    except AttributeError:
        pass
    k32.GetModuleHandleW.restype, k32.GetModuleHandleW.argtypes = W.HMODULE, [W.LPCWSTR]
    k32.GetTickCount.restype, k32.GetTickCount.argtypes = W.DWORD, []
    g32.GetStockObject.restype, g32.GetStockObject.argtypes = W.HANDLE, [ctypes.c_int]
    return u32, k32, g32


def _input_source(u32) -> str:
    """Where the message just retrieved by GetMessage came from: hardware, injected (SendInput, the system),
    posted (PostMessage: no input source at all), or unknown (the API does not exist)."""
    fn = getattr(u32, "GetCurrentInputMessageSource", None)
    if fn is None:
        return SOURCE_UNKNOWN
    src = INPUT_MESSAGE_SOURCE()
    if not fn(ctypes.byref(src)) or src.originId == IMO_UNAVAILABLE:
        return SOURCE_POSTED
    return SOURCE_HARDWARE if src.originId == IMO_HARDWARE else SOURCE_INJECTED


def _inside(u32, hwnd, lparam: int) -> bool:
    """Whether the client coordinates in a mouse message's lParam lie inside ``hwnd``'s client area."""
    rc = W.RECT()
    if not u32.GetClientRect(hwnd, ctypes.byref(rc)):
        return False
    x = ctypes.c_short(lparam & 0xFFFF).value
    y = ctypes.c_short((lparam >> 16) & 0xFFFF).value
    return rc.left <= x < rc.right and rc.top <= y < rc.bottom


def run(text: str, title: str, state: ConsentState) -> bool:
    u32, k32, g32 = _api()
    tick = k32.GetTickCount
    hinst = k32.GetModuleHandleW(None)
    cls_name = "claude-arms-consent-%d" % next(_counter)
    ctl = {"allow": None, "deny": None}
    HEIGHT = dialog_height(text)  # noqa: N806 - replaces the old module constant

    def set_allow(enabled: bool) -> None:
        h = ctl["allow"]
        if h and bool(u32.IsWindowEnabled(h)) != enabled:
            u32.EnableWindow(h, enabled)
            u32.SetWindowTextW(h, ALLOW_LABEL if enabled else ALLOW_WAIT_LABEL)

    def finish(hwnd, result: bool) -> None:
        if state.result is None:
            state.result = result
        u32.DestroyWindow(hwnd)

    def wndproc(hwnd, msg, wparam, lparam):
        try:
            if msg == WM_ACTIVATE:
                if wparam & 0xFFFF:
                    state.activated(tick())
                else:
                    state.deactivated()
                    set_allow(False)
            elif msg == WM_TIMER:
                now = tick()
                if state.timed_out(now):
                    finish(hwnd, False)
                else:
                    set_allow(state.armed(now))
                return 0
            elif msg == WM_COMMAND:
                cid, code = wparam & 0xFFFF, (wparam >> 16) & 0xFFFF
                if code == BN_CLICKED and cid == ID_DENY:
                    finish(hwnd, False)
                elif code == BN_CLICKED and cid == ID_ALLOW and lparam == (ctl["allow"] or 0):
                    if state.allow_clicked(tick()):
                        finish(hwnd, True)
                return 0
            elif msg == WM_CLOSE:
                finish(hwnd, False)
                return 0
            elif msg == WM_DESTROY:
                u32.KillTimer(hwnd, ID_TIMER)
                u32.PostQuitMessage(0)
                return 0
        except Exception:
            state.result = False if state.result is None else state.result
        return u32.DefWindowProcW(hwnd, msg, wparam, lparam)

    proc = WNDPROC(wndproc)  # kept alive for the whole function
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.lpfnWndProc = proc
    wc.hInstance = hinst
    wc.hCursor = u32.LoadCursorW(None, ctypes.c_void_p(32512))  # IDC_ARROW
    wc.hbrBackground = u32.GetSysColorBrush(COLOR_BTNFACE)
    wc.lpszClassName = cls_name
    if not u32.RegisterClassExW(ctypes.byref(wc)):
        raise ctypes.WinError(ctypes.get_last_error())
    hwnd = None
    try:
        x = max(0, (u32.GetSystemMetrics(SM_CXSCREEN) - WIDTH) // 2)
        y = max(0, (u32.GetSystemMetrics(SM_CYSCREEN) - HEIGHT) // 2)
        hwnd = u32.CreateWindowExW(WS_EX_DLGMODALFRAME | WS_EX_TOPMOST | WS_EX_APPWINDOW, cls_name, title,
                                   WS_POPUP | WS_CAPTION | WS_SYSMENU, x, y, WIDTH, HEIGHT,
                                   None, None, hinst, None)
        if not hwnd:
            raise ctypes.WinError(ctypes.get_last_error())
        font = g32.GetStockObject(DEFAULT_GUI_FONT)

        def child(cls, label, style, cx, cy, w, h, cid):
            c = u32.CreateWindowExW(0, cls, label, WS_CHILD | WS_VISIBLE | style, cx, cy, w, h, hwnd,
                                    W.HMENU(cid), hinst, None)
            if not c:
                raise ctypes.WinError(ctypes.get_last_error())
            u32.SendMessageW(c, WM_SETFONT, font or 0, 1)
            return c

        child("STATIC", text, SS_LEFT | SS_NOPREFIX, 18, 16, WIDTH - 52, HEIGHT - 130, 0)
        ctl["allow"] = child("BUTTON", ALLOW_WAIT_LABEL, BS_PUSHBUTTON | WS_TABSTOP | WS_DISABLED,
                             WIDTH - 360, HEIGHT - 96, 150, 34, ID_ALLOW)
        ctl["deny"] = child("BUTTON", DENY_LABEL, BS_PUSHBUTTON | WS_TABSTOP, WIDTH - 190, HEIGHT - 96, 150, 34,
                            ID_DENY)

        msg = W.MSG()
        # Input that was queued for this thread before the window is shown never reaches it.
        for lo, hi in ((WM_KEYFIRST, WM_KEYLAST), (WM_MOUSEFIRST, WM_MOUSELAST)):
            while u32.PeekMessageW(ctypes.byref(msg), None, lo, hi, PM_REMOVE):
                pass
        state.show(tick())
        u32.ShowWindow(hwnd, SW_SHOWNORMAL)
        u32.UpdateWindow(hwnd)
        u32.SetForegroundWindow(hwnd)
        u32.SetFocus(ctl["deny"])
        if u32.GetForegroundWindow() == hwnd and state.armed_at is None:
            state.activated(tick())
        u32.SetTimer(hwnd, ID_TIMER, 100, None)

        while True:
            r = u32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r == 0 or r == -1:
                break
            to_allow = bool(ctl["allow"]) and msg.hWnd == ctl["allow"]
            inside = True
            if to_allow and msg.message == WM_LBUTTONUP:
                inside = _inside(u32, ctl["allow"], msg.lParam or 0)
            action = state.filter(msg.message, msg.wParam or 0, msg.time, to_allow, inside, _input_source(u32))
            if action == DROP:
                continue
            if action == DENY:
                if u32.IsWindow(hwnd):
                    finish(hwnd, False)
                continue
            u32.TranslateMessage(ctypes.byref(msg))
            u32.DispatchMessageW(ctypes.byref(msg))
            state.dispatched()  # a click is valid only for the BN_CLICKED sent while its button-up is dispatched
        hwnd = None if not u32.IsWindow(hwnd) else hwnd
    finally:
        if hwnd and u32.IsWindow(hwnd):
            u32.DestroyWindow(hwnd)
            leftover = W.MSG()
            u32.PeekMessageW(ctypes.byref(leftover), None, WM_QUIT, WM_QUIT, PM_REMOVE)  # ours, not the caller's
        u32.UnregisterClassW(cls_name, hinst)
    return state.result is True
