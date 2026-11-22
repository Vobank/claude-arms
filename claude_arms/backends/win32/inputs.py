"""Input injection with SendInput (mouse, key combos, Unicode text)."""

from __future__ import annotations

import ctypes
import time
from typing import List, Optional, Sequence

from . import api, structs as S
from .screen import cursor_pos, virtual_screen
from ..base import AbortCheck, BackendError, check_abort
from ... import keys as K


def send(inputs: Sequence[S.INPUT]) -> None:
    n = len(inputs)
    if n == 0:
        return
    arr = (S.INPUT * n)(*inputs)
    sent = api.SendInput(n, arr, ctypes.sizeof(S.INPUT))
    if sent != n:
        err = api.last_error()
        raise BackendError(
            "input was blocked (SendInput sent %d/%d, error %d). Typical causes: the desktop is locked, "
            "a UAC/secure-desktop prompt is open, or the target window runs elevated (as administrator)."
            % (sent, n, err))


def scan_code(vk: int) -> int:
    return int(api.MapVirtualKeyW(vk, api.MAPVK_VK_TO_VSC)) & 0xFF


def move_to(x: int, y: int) -> None:
    send([S.mouse_move_abs(x, y, virtual_screen())])
    # Absolute normalisation can be off by a pixel on some layouts: verify and correct.
    for _ in range(3):
        cx, cy = cursor_pos()
        if (cx, cy) == (x, y):
            return
        api.SetCursorPos(x, y)
        time.sleep(0.005)


def _hold(modifiers: Sequence[str], down: bool) -> None:
    names = list(modifiers) if down else list(reversed(modifiers))
    send([S.key_vk(K.VK[m][0], down, K.VK[m][1], scan_code(K.VK[m][0])) for m in names])


def click(x: int, y: int, button: str = "left", count: int = 1, modifiers: Sequence[str] = (),
          between: Optional[AbortCheck] = None) -> None:
    if button not in S.BUTTON_FLAGS:
        raise BackendError("button must be left, right or middle")
    move_to(x, y)
    time.sleep(0.03)
    if modifiers:
        _hold(modifiers, True)
        time.sleep(0.02)
    try:
        for i in range(count):
            if i:
                check_abort(between, i, count, "clicks")  # e.g. what the first click selected (the host rule)
            send([S.mouse_button(button, True), S.mouse_button(button, False)])
            if i + 1 < count:
                time.sleep(0.03 if between is not None else 0.04)  # well inside the double-click time
    finally:
        if modifiers:
            time.sleep(0.02)
            _hold(modifiers, False)


def drag(x1: int, y1: int, x2: int, y2: int, button: str = "left", steps: int = 12,
         abort: Optional[AbortCheck] = None) -> None:
    move_to(x1, y1)
    time.sleep(0.05)
    check_abort(abort, 0, steps, "drag steps")
    send([S.mouse_button(button, True)])
    try:  # the button is always released, also when the drag is aborted
        time.sleep(0.08)
        for i in range(1, steps + 1):
            check_abort(abort, i - 1, steps, "drag steps")
            xi = x1 + (x2 - x1) * i // steps
            yi = y1 + (y2 - y1) * i // steps
            send([S.mouse_move_abs(xi, yi, virtual_screen())])
            time.sleep(0.015)
        move_to(x2, y2)
        time.sleep(0.08)
    finally:
        send([S.mouse_button(button, False)])


def scroll(x: int, y: int, dx: int, dy: int, abort: Optional[AbortCheck] = None) -> None:
    move_to(x, y)
    time.sleep(0.03)
    # Win32: positive wheel = up / right. Our API: positive dy = down, positive dx = right.
    notches = ([S.mouse_wheel(-1 if dy > 0 else 1) for _ in range(abs(dy))]
               + [S.mouse_wheel(1 if dx > 0 else -1, horizontal=True) for _ in range(abs(dx))])
    for i, wheel in enumerate(notches):
        check_abort(abort, i, len(notches), "wheel notches")
        send([wheel])
        time.sleep(0.02)


def press_keys(combos: List[List[str]], abort: Optional[AbortCheck] = None) -> None:
    # Each combo is one SendInput batch (all keys down, then up), so stopping between combos
    # never leaves a key held down.
    for i, combo in enumerate(combos):
        check_abort(abort, i, len(combos), "key combos")
        send(S.combo_inputs(combo, scan_code))
        if i + 1 < len(combos):
            time.sleep(0.05)


def type_text(text: str, abort: Optional[AbortCheck] = None) -> None:
    done = 0
    for piece in K.text_chunks(text):
        check_abort(abort, done, len(text), "characters")
        for batch in S.text_inputs(piece, scan_code):
            send(batch)
            time.sleep(0.01)
        done += len(piece)


def nudge_foreground_lock() -> None:
    """Inject a no-op key (VK 0xE8 is unassigned) so the next SetForegroundWindow is allowed."""
    send([S.key_vk(0xE8, True), S.key_vk(0xE8, False)])
