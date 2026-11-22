"""The human's own "yes" before claude-arms touches the real desktop.

``ARMS_ALLOW_HOST=1`` + ``ARMS_TARGET=host`` only make host control *possible*: environment variables can
come from a cloned repository's ``.claude/settings.json`` or from a ``settings.local.json`` that a tricked
model wrote. So on the first host activation in every server process a native, topmost Windows window
asks the person at the keyboard. Only a mouse click on "Allow" enables the host for that process; "Deny",
Esc, closing the window, no answer within :data:`CONSENT_TIMEOUT`, no interactive desktop or any error
refuses it. There is deliberately no environment variable or argument that skips it, and nothing in
claude-arms ever answers it.

Why not ``MessageBoxW``: its "Yes" has the accelerator Y, so a key the human was typing into another window
when the box appeared (or any stray input) could answer it. This window is built so that only a deliberate
click can say yes:

* no button has an accelerator (no ``&`` in any label; the text is ``SS_NOPREFIX``);
* the keyboard can never allow - every key message is dropped, except Esc, which denies;
* "Allow" stays disabled until the window has been the active window for :data:`ARM_DELAY` seconds, and it is
  disabled again whenever the window loses activation;
* input queued before the window was shown is flushed, and any input message stamped earlier is ignored;
* "Allow" counts only after a real button-down *and* button-up on it came through the message queue while
  armed (a posted ``WM_COMMAND`` or ``BM_CLICK`` alone does not).

Limit (see SECURITY.md): a model that also has a shell tool can act on the desktop by other means; this
gate protects the arms path from accidental or injected escalation and from repo-supplied configuration.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from typing import Mapping, Optional, Sequence

log = logging.getLogger("claude_arms")

TITLE = "claude-arms: allow control of your real mouse and keyboard?"
ALLOW_LABEL = "Allow"
ALLOW_WAIT_LABEL = "Allow (wait...)"
DENY_LABEL = "Deny"

ARM_DELAY = 1.5           # s the window must be active before "Allow" can be clicked
CONSENT_TIMEOUT = 120.0   # s without an answer = "Deny"

# The launchers pass this flag; only then is ARMS_LAUNCH_CWD (which they always overwrite) trusted.
LAUNCHER_FLAG = "--from-launcher"

# Window messages (winuser.h)
WM_KEYFIRST, WM_KEYLAST = 0x0100, 0x0109
WM_KEYDOWN = 0x0100
WM_MOUSEFIRST, WM_MOUSELAST = 0x0200, 0x020E
WM_NCMOUSEFIRST, WM_NCMOUSELAST = 0x00A0, 0x00AD
WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x0201, 0x0202, 0x0203
VK_ESCAPE = 0x1B

PASS, DROP, DENY = "pass", "drop", "deny"

_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩﻿]+")


def launched_by_launcher(argv: Optional[Sequence[str]] = None) -> bool:
    argv = sys.argv[1:] if argv is None else argv
    return LAUNCHER_FLAG in argv


def project_folder(env: Optional[Mapping[str, str]] = None, from_launcher: Optional[bool] = None) -> str:
    """The folder Claude Code was started in. ``ARMS_LAUNCH_CWD`` counts only when our own launcher set it
    (it passes :data:`LAUNCHER_FLAG` and always overwrites the variable); otherwise it could come from any
    settings file and would put a misleading folder into the dialog."""
    env = os.environ if env is None else env
    from_launcher = launched_by_launcher() if from_launcher is None else from_launcher
    folder = (env.get("ARMS_LAUNCH_CWD") if from_launcher else None) or env.get("CLAUDE_PROJECT_DIR") \
        or os.getcwd()
    folder = _UNSAFE.sub(" ", folder).strip()  # no line breaks or bidi tricks inside the dialog text
    return folder if len(folder) <= 260 else folder[:120] + " ... " + folder[-120:]


def consent_text(folder: str, hotkey: str) -> str:
    return (
        "Claude (the claude-arms MCP server) wants to control the REAL mouse and keyboard of this PC "
        "and see its screen.\n\n"
        "Project folder:\n%s\n\n"
        "Host control was turned on by the settings ARMS_ALLOW_HOST=1 and ARMS_TARGET=host. A project's own "
        "settings can set these too, so click Allow only if YOU set them and expect Claude to use your desktop "
        "now.\n\n"
        "Allow = allow it until this MCP server stops. It works only with a mouse click, a moment after this "
        "window became active.\n"
        "Deny (or Esc, or closing this window) = refuse; Claude keeps working in the parallel world (sandbox) "
        "only. No answer within %d seconds also means Deny.\n\n"
        "You can stop it at any time: move the mouse into any screen corner or press %s."
        % (folder, int(CONSENT_TIMEOUT), hotkey))


def _tick_diff(a: int, b: int) -> int:
    """a - b for GetTickCount values (32-bit, wraps after 49.7 days)."""
    return ((a - b + 0x80000000) & 0xFFFFFFFF) - 0x80000000


class ConsentState:
    """The dialog's rules without any Win32 (unit-tested); times are GetTickCount milliseconds."""

    def __init__(self, arm_delay: float = ARM_DELAY, timeout: float = CONSENT_TIMEOUT) -> None:
        self.arm_ms = int(arm_delay * 1000)
        self.timeout_ms = int(timeout * 1000)
        self.shown_at: Optional[int] = None
        self.armed_at: Optional[int] = None   # "Allow" clickable from this tick on (None: window not active)
        self.pressed = False                  # a real button-down on "Allow" while armed
        self.real_click = False               # ... followed by a real button-up on it
        self.result: Optional[bool] = None

    def show(self, now: int) -> None:
        self.shown_at = now

    def activated(self, now: int) -> None:
        self.armed_at = now + self.arm_ms
        self.pressed = self.real_click = False

    def deactivated(self) -> None:
        self.armed_at = None
        self.pressed = self.real_click = False

    def armed(self, now: int) -> bool:
        return self.armed_at is not None and _tick_diff(now, self.armed_at) >= 0

    def timed_out(self, now: int) -> bool:
        return self.shown_at is not None and _tick_diff(now, self.shown_at) >= self.timeout_ms

    def filter(self, message: int, wparam: int, time: int, to_allow: bool) -> str:
        """What the message loop does with one queued message: PASS it on, DROP it, or DENY."""
        if WM_KEYFIRST <= message <= WM_KEYLAST:
            if message == WM_KEYDOWN and wparam == VK_ESCAPE:
                return DENY
            return DROP  # the keyboard can never allow (no Y / Enter / Space / Alt+mnemonic)
        mouse = WM_MOUSEFIRST <= message <= WM_MOUSELAST or WM_NCMOUSEFIRST <= message <= WM_NCMOUSELAST
        if not mouse:
            return PASS
        if self.shown_at is None or _tick_diff(time, self.shown_at) < 0:
            return DROP  # input from before the window was shown
        if to_allow:
            if message in (WM_LBUTTONDOWN, WM_LBUTTONDBLCLK):
                self.real_click = False
                self.pressed = self.armed(time)
                if not self.pressed:
                    return DROP
            elif message == WM_LBUTTONUP:
                self.real_click = self.pressed and self.armed(time)
                self.pressed = False
        return PASS

    def allow_clicked(self, now: int) -> bool:
        """BN_CLICKED from "Allow": accepted only after a real, armed click."""
        ok = self.real_click and self.armed(now)
        self.real_click = False
        if ok:
            self.result = True
        return ok


def interactive_session() -> bool:
    """True if this process can show a window that a human at the console can answer.

    False for session 0 / services, a non-interactive window station, or when there is no input desktop
    (locked workstation, UAC secure desktop): then no dialog is possible and the answer is "Deny".
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes as W

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        u32 = ctypes.WinDLL("user32", use_last_error=True)
        k32.GetCurrentProcessId.restype = W.DWORD
        k32.ProcessIdToSessionId.argtypes = [W.DWORD, ctypes.POINTER(W.DWORD)]
        k32.ProcessIdToSessionId.restype = W.BOOL
        sid = W.DWORD()
        if not k32.ProcessIdToSessionId(k32.GetCurrentProcessId(), ctypes.byref(sid)) or sid.value == 0:
            return False

        class USEROBJECTFLAGS(ctypes.Structure):
            _fields_ = [("fInherit", W.BOOL), ("fReserved", W.BOOL), ("dwFlags", W.DWORD)]

        u32.GetProcessWindowStation.restype = W.HANDLE
        u32.GetUserObjectInformationW.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD,
                                                  ctypes.POINTER(W.DWORD)]
        u32.GetUserObjectInformationW.restype = W.BOOL
        ws = u32.GetProcessWindowStation()
        flags, needed = USEROBJECTFLAGS(), W.DWORD()
        if not ws or not u32.GetUserObjectInformationW(ws, 1, ctypes.byref(flags), ctypes.sizeof(flags),
                                                       ctypes.byref(needed)):  # UOI_FLAGS
            return False
        if not flags.dwFlags & 0x0001:  # WSF_VISIBLE
            return False
        u32.OpenInputDesktop.argtypes = [W.DWORD, W.BOOL, W.DWORD]
        u32.OpenInputDesktop.restype = W.HANDLE
        u32.CloseDesktop.argtypes = [W.HANDLE]
        desk = u32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP: fails while locked
        if not desk:
            return False
        u32.CloseDesktop(desk)
        return True
    except Exception:
        return False


def _show_dialog(text: str, title: str, arm_delay: float = ARM_DELAY, timeout: float = CONSENT_TIMEOUT) -> bool:
    """The native consent window (see the module docstring). True only after a real, armed click on Allow."""
    if sys.platform != "win32":
        return False
    from . import _consent_win32
    return _consent_win32.run(text, title, ConsentState(arm_delay, timeout))


def ask_host_consent(folder: str, hotkey: str) -> bool:
    """Ask the human; True only if they clicked "Allow". Blocks until answered or timed out.

    Anything else is "Deny" - also a BaseException raised inside the dialog code (KeyboardInterrupt and
    SystemExit are passed on after that, so the caller records the refusal and still stops).
    """
    try:
        if not interactive_session():
            log.warning("host consent: no interactive desktop (service, locked screen or secure desktop) - "
                        "no dialog can be shown, so host control is denied")
            return False
        return _show_dialog(consent_text(folder, hotkey), TITLE) is True
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as e:  # noqa: B036 - never let an odd error turn into anything but "Deny"
        log.warning("host consent dialog failed (%s: %s) - host control denied", type(e).__name__, e)
        return False
