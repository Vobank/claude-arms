"""Monitors and GDI screen capture (BitBlt / StretchBlt with HALFTONE)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes as W
from typing import List, Tuple

from . import api
from ..base import BackendError, Capture
from ...geometry import Monitor, Rect, order_monitors
from ... import png


def virtual_screen() -> Rect:
    return Rect(api.GetSystemMetrics(api.SM_XVIRTUALSCREEN), api.GetSystemMetrics(api.SM_YVIRTUALSCREEN),
                api.GetSystemMetrics(api.SM_CXVIRTUALSCREEN), api.GetSystemMetrics(api.SM_CYVIRTUALSCREEN))


def monitors() -> List[Monitor]:
    raw = []

    def cb(hmon, hdc, lprect, lparam):
        info = api.MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        if api.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            dpi = 96
            if api.GetDpiForMonitor is not None:
                dx, dy = W.UINT(), W.UINT()
                if api.GetDpiForMonitor(hmon, api.MDT_EFFECTIVE_DPI, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                    dpi = int(dx.value) or 96
            raw.append((Rect(r.left, r.top, r.right - r.left, r.bottom - r.top),
                        bool(info.dwFlags & api.MONITORINFOF_PRIMARY), dpi))
        return True

    proc = api.MONITORENUMPROC(cb)  # keep a reference for the duration of the call
    api.EnumDisplayMonitors(None, None, proc, 0)
    if not raw:
        vs = virtual_screen()
        if vs.w <= 0 or vs.h <= 0:
            raise BackendError("no monitors found (is this a desktop session?)")
        raw.append((vs, True, 96))
    return order_monitors(raw)


def cursor_pos() -> Tuple[int, int]:
    pt = W.POINT()
    if not api.GetCursorPos(ctypes.byref(pt)):
        raise BackendError("GetCursorPos failed (desktop locked or no input desktop?)")
    return pt.x, pt.y


def _draw_cursor(memdc, src: Rect, width: int, height: int) -> None:
    ci = api.CURSORINFO()
    ci.cbSize = ctypes.sizeof(ci)
    if not api.GetCursorInfo(ctypes.byref(ci)) or not (ci.flags & api.CURSOR_SHOWING) or not ci.hCursor:
        return
    px, py = ci.ptScreenPos.x, ci.ptScreenPos.y
    if not src.contains(px, py):
        return
    hx = hy = 0
    ii = api.ICONINFO()
    if api.GetIconInfo(ci.hCursor, ctypes.byref(ii)):
        hx, hy = ii.xHotspot, ii.yHotspot
        if ii.hbmMask:
            api.DeleteObject(ii.hbmMask)
        if ii.hbmColor:
            api.DeleteObject(ii.hbmColor)
    x = int((px - src.x) * width / src.w) - hx
    y = int((py - src.y) * height / src.h) - hy
    api.DrawIconEx(memdc, x, y, ci.hCursor, 0, 0, 0, None, api.DI_NORMAL)


def capture(src: Rect, width: int, height: int, cursor: bool = True) -> Capture:
    """Capture physical rectangle ``src`` scaled to ``width`` x ``height`` (HALFTONE)."""
    if width <= 0 or height <= 0 or src.w <= 0 or src.h <= 0:
        raise BackendError("empty capture area")
    if width * height > 40_000_000:
        raise BackendError("capture too large")
    screen_dc = api.GetDC(None)
    if not screen_dc:
        raise BackendError("cannot access the screen (GetDC failed): is the desktop locked?")
    mem_dc = hbmp = old = None
    try:
        mem_dc = api.CreateCompatibleDC(screen_dc)
        if not mem_dc:
            raise BackendError("CreateCompatibleDC failed")
        bmi = api.BITMAPINFO()
        h = bmi.bmiHeader
        h.biSize = ctypes.sizeof(api.BITMAPINFOHEADER)
        h.biWidth = width
        h.biHeight = -height  # top-down rows
        h.biPlanes = 1
        h.biBitCount = 32
        h.biCompression = api.BI_RGB
        bits = ctypes.c_void_p()
        hbmp = api.CreateDIBSection(screen_dc, ctypes.byref(bmi), api.DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        if not hbmp or not bits.value:
            raise BackendError("CreateDIBSection failed (out of memory?)")
        old = api.SelectObject(mem_dc, hbmp)
        rop = api.SRCCOPY | api.CAPTUREBLT
        if (width, height) == (src.w, src.h):
            ok = api.BitBlt(mem_dc, 0, 0, width, height, screen_dc, src.x, src.y, rop)
        else:
            api.SetStretchBltMode(mem_dc, api.HALFTONE)
            api.SetBrushOrgEx(mem_dc, 0, 0, None)  # required after selecting HALFTONE
            ok = api.StretchBlt(mem_dc, 0, 0, width, height, screen_dc, src.x, src.y, src.w, src.h, rop)
        if not ok:
            raise BackendError("screen capture failed (error %d): the desktop may be locked or a UAC "
                               "prompt may be showing" % api.last_error())
        if cursor:
            try:
                _draw_cursor(mem_dc, src, width, height)
            except Exception:  # cursor overlay is cosmetic
                pass
        api.GdiFlush()
        data = ctypes.string_at(bits.value, width * height * 4)
    finally:
        if mem_dc and old:
            api.SelectObject(mem_dc, old)
        if hbmp:
            api.DeleteObject(hbmp)
        if mem_dc:
            api.DeleteDC(mem_dc)
        api.ReleaseDC(None, screen_dc)
    rgb = png.bgra_to_rgb(data, width, height)
    blank = rgb.count(0) == len(rgb)
    return Capture(png.encode_rgb(rgb, width, height), width, height, blank)
