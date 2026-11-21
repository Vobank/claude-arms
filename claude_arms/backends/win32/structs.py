"""Win32 structures and pure builders for SendInput (no system calls here).

Kept separate from :mod:`.api` so the INPUT layout and the event planning can be
unit-tested without touching the desktop.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes as W
from typing import List, Sequence

from ...geometry import Rect
from ... import keys as K

ULONG_PTR = ctypes.c_size_t

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

WHEEL_DELTA = 120

# Tag on every injected event (dwExtraInfo) so it can be told apart in hooks/logs: "ARMS".
ARMS_EXTRA_INFO = 0x41524D53

BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", W.LONG), ("dy", W.LONG), ("mouseData", W.DWORD), ("dwFlags", W.DWORD),
                ("time", W.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", W.WORD), ("wScan", W.WORD), ("dwFlags", W.DWORD), ("time", W.DWORD),
                ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", W.DWORD), ("wParamL", W.WORD), ("wParamH", W.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", W.DWORD), ("u", _INPUTUNION)]


def normalize_abs(x: int, y: int, virtual: Rect):
    """Physical pixel -> SendInput absolute coordinates (0..65535) over the virtual desktop.

    Windows maps a normalised value back as ``n * size / 65536``; aiming at the centre
    of the pixel makes that land exactly on it. (The caller still verifies with
    GetCursorPos and corrects with SetCursorPos, in case a driver rounds differently.)
    """
    def norm(v: int, origin: int, size: int) -> int:
        if size <= 1:
            return 0
        n = int((v - origin + 0.5) * 65536.0 / size)
        return max(0, min(65535, n))
    return norm(x, virtual.x, virtual.w), norm(y, virtual.y, virtual.h)


def mouse_move_abs(x: int, y: int, virtual: Rect) -> INPUT:
    nx, ny = normalize_abs(x, y, virtual)
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = MOUSEINPUT(nx, ny, 0, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                        0, ARMS_EXTRA_INFO)
    return inp


def mouse_button(button: str, down: bool) -> INPUT:
    if button not in BUTTON_FLAGS:
        raise ValueError("button must be one of %s" % ", ".join(BUTTON_FLAGS))
    flag = BUTTON_FLAGS[button][0 if down else 1]
    inp = INPUT(type=INPUT_MOUSE)
    inp.mi = MOUSEINPUT(0, 0, 0, flag, 0, ARMS_EXTRA_INFO)
    return inp


def mouse_wheel(notches: int, horizontal: bool = False) -> INPUT:
    """``notches`` > 0 scrolls up (vertical) or right (horizontal), per Win32 convention."""
    inp = INPUT(type=INPUT_MOUSE)
    data = (notches * WHEEL_DELTA) & 0xFFFFFFFF
    inp.mi = MOUSEINPUT(0, 0, data, MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL,
                        0, ARMS_EXTRA_INFO)
    return inp


def key_vk(vk: int, down: bool, extended: bool = False, scan: int = 0) -> INPUT:
    flags = (0 if down else KEYEVENTF_KEYUP) | (KEYEVENTF_EXTENDEDKEY if extended else 0)
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(vk, scan, flags, 0, ARMS_EXTRA_INFO)
    return inp


def key_unicode(unit: int, down: bool) -> INPUT:
    if not 0 <= unit <= 0xFFFF:
        raise ValueError("UTF-16 code unit out of range")
    flags = KEYEVENTF_UNICODE | (0 if down else KEYEVENTF_KEYUP)
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.ki = KEYBDINPUT(0, unit, flags, 0, ARMS_EXTRA_INFO)
    return inp


def combo_inputs(names: Sequence[str], scan_of=lambda vk: 0) -> List[INPUT]:
    """INPUTs for one key combo: keys down in order, then up in reverse."""
    out = []
    for name, down in K.combo_events(list(names)):
        vk, ext = K.VK[name]
        out.append(key_vk(vk, down, ext, scan_of(vk)))
    return out


def text_inputs(text: str, scan_of=lambda vk: 0) -> List[List[INPUT]]:
    """INPUT batches for typing ``text``; each batch keeps surrogate pairs together."""
    batches: List[List[INPUT]] = []
    cur: List[INPUT] = []
    plan = K.text_plan(text)
    i = 0
    while i < len(plan):
        kind, val = plan[i]
        group = [plan[i]]
        if kind == "unicode" and 0xD800 <= val <= 0xDBFF and i + 1 < len(plan):
            group.append(plan[i + 1])
            i += 1
        for k, v in group:
            if k == "vk":
                cur += [key_vk(v, True, False, scan_of(v)), key_vk(v, False, False, scan_of(v))]
            else:
                cur += [key_unicode(v, True), key_unicode(v, False)]
        i += 1
        if len(cur) >= 40:
            batches.append(cur)
            cur = []
    if cur:
        batches.append(cur)
    return batches
