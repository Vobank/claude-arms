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
  armed, the release with the pointer still inside the button, and only for the ``BN_CLICKED`` sent while that
  release is dispatched (a posted ``WM_COMMAND`` or ``BM_CLICK``, now or later, does not);
* button messages on "Allow" that Windows does not report as coming from hardware
  (``GetCurrentInputMessageSource``: posted messages, ``SendInput``) are dropped.

Limit (see SECURITY.md): a model that also has a shell tool can act on the desktop by other means; this
gate protects the arms path from accidental or injected escalation and from repo-supplied configuration.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from typing import List, Mapping, Optional, Sequence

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

# Where an input message came from (GetCurrentInputMessageSource, Windows 8+).
SOURCE_HARDWARE, SOURCE_INJECTED, SOURCE_POSTED, SOURCE_UNKNOWN = "hardware", "injected", "posted", "unknown"

from .sanitize import UNSAFE as _UNSAFE  # noqa: E402  (kept next to its use below); control, bidi and invisible format characters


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


def _short(path: str) -> str:
    """A path for the dialog: no line breaks or bidi tricks, long ones shortened in the middle."""
    path = _UNSAFE.sub(" ", path).strip()
    return path if len(path) <= 260 else path[:120] + " ... " + path[-120:]


DEFAULT_RATE, DEFAULT_BURST = 120, 20
DEFAULT_IDLE_MINUTES = 30


def weakened_settings(cfg) -> List[str]:
    """The settings of ``cfg`` (a :class:`claude_arms.config.Config`) that make host control less safe or less
    private than the defaults, one line each, for the consent window. A project's settings can set them too, so
    the human must see them before clicking Allow."""
    from .config import DEFAULT_HOTKEY, is_default_hotkey, valid_hotkey
    out = []
    if getattr(cfg, "allow_host_shell", False):
        out.append("ARMS_ALLOW_HOST_SHELL=1 (DANGEROUS): Claude may type into command prompts, PowerShell, terminals, "
                   "the Run dialog and Task Manager on this PC - commands there run with your rights, and only a "
                   "weak text filter stands in the way.")
    if not getattr(cfg, "failsafe_corner", True):
        out.append("ARMS_FAILSAFE_CORNER=0: moving the mouse into a screen corner does NOT stop Claude (only the "
                   "hotkey does).")
    hotkey = valid_hotkey(getattr(cfg, "failsafe_hotkey", DEFAULT_HOTKEY))[0]  # the one the guard will use
    if not is_default_hotkey(hotkey):
        out.append("ARMS_FAILSAFE_HOTKEY=%s: the stop hotkey is %s instead of %s - check that you can press it on "
                   "this keyboard." % (hotkey[:40], hotkey[:40], DEFAULT_HOTKEY))
    if not getattr(cfg, "yield_to_human", True):
        out.append("ARMS_YIELD_TO_HUMAN=0: Claude does NOT pause when you use the mouse or keyboard; it keeps "
                   "acting while you work.")
    if getattr(cfg, "allow_secrets", False):
        out.append("ARMS_ALLOW_SECRETS=1: Claude may type text that looks like passwords, keys or one-time codes.")
    rate, burst = getattr(cfg, "rate_per_minute", DEFAULT_RATE), getattr(cfg, "rate_burst", DEFAULT_BURST)
    if rate > DEFAULT_RATE or burst > DEFAULT_BURST:
        out.append("ARMS_RATE_LIMIT / ARMS_RATE_BURST raised: up to %d actions per minute, %d at once (default "
                   "%d / %d)." % (rate, burst, DEFAULT_RATE, DEFAULT_BURST))
    idle = getattr(cfg, "consent_idle_minutes", DEFAULT_IDLE_MINUTES)
    if idle > DEFAULT_IDLE_MINUTES:
        out.append("ARMS_CONSENT_IDLE_MINUTES=%d: this permission lapses only after %d minutes without use "
                   "(default %d)." % (idle, idle, DEFAULT_IDLE_MINUTES))
    if getattr(cfg, "audit_screenshots", False):
        state_dir = getattr(cfg, "state_dir", "")
        where = (" in %s" % _short(os.path.join(state_dir, "audit-screenshots"))) if state_dir else ""
        out.append("ARMS_AUDIT_SCREENSHOTS=1: screenshots of your real desktop are saved to disk%s." % where)
    if not getattr(cfg, "auto_screenshot", True):
        out.append("ARMS_AUTO_SCREENSHOT=0: Claude does not see the result of each action unless it asks.")
    # Where each came from when it was the family profile (~/.claude/vobank.conf), not this session's environment:
    # that file is global and outlives the session, so the human must know to look there.
    src = dict(getattr(cfg, "profile_sources", ()) or ())
    for i, line in enumerate(out):
        names = [n for n in re.findall(r"ARMS_[A-Z_]+", line.split(":", 1)[0]) if n in src]  # "A / B raised: ..."
        if names:
            out[i] = line + " [from %s]" % ", ".join(src[n] for n in names)
    host = [k for k in ("ARMS_ALLOW_HOST", "ARMS_TARGET") if k in src]
    if host:
        out.insert(0, "%s set in the family profile (%s), not in this session's environment." % (
            " and ".join(host), ", ".join(src[k] for k in host)))
    return out


def stop_hint(corner: bool, hotkey: str) -> str:
    """How the human stops host control with these settings (the hotkey cannot be turned off)."""
    if corner:
        return "move the mouse into any screen corner or press %s" % hotkey
    return "press %s (the screen-corner fail-safe is OFF)" % hotkey


HIDDEN_EXTENSIONS_HINT = (
    "Hint: Windows hides file name extensions on this PC (HideFileExt=1), so a Save dialog shows an existing "
    "script run.bat as \"run\". The guard that stops Claude from saving over scripts looks the name up in the "
    "dialog's folder, and refuses when it cannot; showing extensions (File Explorer > View > Show > File name "
    "extensions) makes it more reliable.\n\n")


def hidden_extensions() -> bool:
    """Whether Windows hides known file name extensions for this user (HideFileExt; unknown counts as hidden, Windows'
    default). Read-only."""
    if sys.platform != "win32":
        return False
    try:
        from ._exts_win32 import hide_file_ext
        return hide_file_ext() is not False
    except Exception:
        return True


def consent_text(folder: str, hotkey: str, corner: bool = True, weakened: Sequence[str] = (),
                 idle_minutes: int = DEFAULT_IDLE_MINUTES, hide_ext: bool = False) -> str:
    """The dialog text. Everything that depends on the configuration (how to stop it, weakened settings) is
    built from it, so the window never promises a fail-safe that is switched off. ``hide_ext``: Windows hides file
    name extensions - a hint says that showing them makes the file-name guard more reliable."""
    warn = ""
    if weakened:
        warn = ("WARNING - safety settings weakened for this session (check that YOU set them):\n%s\n\n"
                % "\n".join("- " + _UNSAFE.sub(" ", w) for w in weakened))
    if hide_ext:
        warn += HIDDEN_EXTENSIONS_HINT
    return (
        "Claude (the claude-arms MCP server) wants to control the REAL mouse and keyboard of this PC "
        "and see its screen.\n\n"
        "Project folder:\n%s\n\n"
        "Host control was turned on by the settings ARMS_ALLOW_HOST=1 and ARMS_TARGET=host. A project's own "
        "settings or the family profile (vobank.conf) can set these too, so click Allow only if YOU set them and "
        "expect Claude to use your desktop "
        "now.\n\n"
        "%s"
        "Allow = allow it until this MCP server stops, the screen is locked, or Claude has not used your desktop "
        "for %d minutes (then you are asked again). It works only with a mouse click, a moment after this "
        "window became active.\n"
        "Deny (or Esc, or closing this window) = refuse; Claude keeps working in the parallel world (sandbox) "
        "only. No answer within %d seconds also means Deny.\n\n"
        "You can stop it at any time: %s."
        % (folder, warn, idle_minutes, int(CONSENT_TIMEOUT), stop_hint(corner, hotkey)))


def dialog_height(text: str, chars_per_line: int = 88, line_px: int = 15) -> int:
    """Window height (px) that fits ``text`` in the dialog's static control (an estimate, 500-820)."""
    lines = sum(max(1, -(-len(par) // chars_per_line)) for par in text.split("\n"))
    return max(500, min(820, 140 + line_px * lines))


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

    def filter(self, message: int, wparam: int, time: int, to_allow: bool, inside: bool = True,
               source: str = SOURCE_UNKNOWN) -> str:
        """What the message loop does with one queued message: PASS it on, DROP it, or DENY.

        ``inside``: for a button-up on "Allow", whether the pointer was inside the button. ``source``: where the
        input came from (GetCurrentInputMessageSource); only :data:`SOURCE_HARDWARE` presses and releases on
        "Allow" count (:data:`SOURCE_UNKNOWN` means the API is missing and is accepted).
        """
        # A click counts only for the BN_CLICKED the button sends while its own button-up is being dispatched;
        # the next message (or dispatched()) forgets it, so a later BM_CLICK / WM_COMMAND finds nothing.
        self.real_click = False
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
            button = message in (WM_LBUTTONDOWN, WM_LBUTTONDBLCLK, WM_LBUTTONUP)
            if button and source not in (SOURCE_HARDWARE, SOURCE_UNKNOWN):
                self.pressed = False  # posted or injected (SendInput) - not a human's own mouse button
                return DROP
            if message in (WM_LBUTTONDOWN, WM_LBUTTONDBLCLK):
                self.pressed = self.armed(time)
                if not self.pressed:
                    return DROP
            elif message == WM_LBUTTONUP:
                # pressed on Allow, dragged off and released outside: the button sends no BN_CLICKED, and this
                # release must not leave a click behind for one that comes later
                self.real_click = self.pressed and self.armed(time) and inside
                self.pressed = False
        return PASS

    def dispatched(self) -> None:
        """Called after each message has been dispatched: a click is valid only during its own button-up."""
        self.real_click = False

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


def ask_host_consent(folder: str, hotkey: str, corner: bool = True, weakened: Sequence[str] = (),
                     idle_minutes: int = DEFAULT_IDLE_MINUTES, hide_ext: Optional[bool] = None) -> bool:
    """Ask the human; True only if they clicked "Allow". Blocks until answered or timed out. ``hide_ext`` None:
    :func:`hidden_extensions` decides whether the window shows the hint about file name extensions.

    Anything else is "Deny" - also a BaseException raised inside the dialog code (KeyboardInterrupt and
    SystemExit are passed on after that, so the caller records the refusal and still stops).
    """
    try:
        if not interactive_session():
            log.warning("host consent: no interactive desktop (service, locked screen or secure desktop) - "
                        "no dialog can be shown, so host control is denied")
            return False
        if hide_ext is None:
            hide_ext = hidden_extensions()
        return _show_dialog(consent_text(folder, hotkey, corner, weakened, idle_minutes, hide_ext), TITLE) is True
    except (KeyboardInterrupt, SystemExit):
        raise
    except BaseException as e:  # noqa: B036 - never let an odd error turn into anything but "Deny"
        log.warning("host consent dialog failed (%s: %s) - host control denied", type(e).__name__, e)
        return False
