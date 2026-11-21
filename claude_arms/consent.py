"""The human's own "yes" before claude-arms touches the real desktop.

``ARMS_ALLOW_HOST=1`` + ``ARMS_TARGET=host`` only make host control *possible*: environment variables can
come from a cloned repository's ``.claude/settings.json`` or from a ``settings.local.json`` that a tricked
model wrote. So on the first host activation in every server process a native, topmost Windows dialog
asks the person at the keyboard. Only "Yes" enables the host for that process; "No", closing the dialog
or any error refuses it. There is deliberately no environment variable or argument that skips it, and
nothing in claude-arms ever answers it.

Limit (see SECURITY.md): a model that also has a shell tool can act on the desktop by other means; this
gate protects the arms path from accidental or injected escalation and from repo-supplied configuration.
"""

from __future__ import annotations

import os
import re
import sys
from typing import Mapping, Optional

MB_YESNO = 0x00000004
MB_ICONWARNING = 0x00000030
MB_DEFBUTTON2 = 0x00000100        # "No" is the default button: Enter or Space do not say yes
MB_SETFOREGROUND = 0x00010000
MB_TOPMOST = 0x00040000
FLAGS = MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2 | MB_TOPMOST | MB_SETFOREGROUND
IDYES = 6

TITLE = "claude-arms: allow control of your real mouse and keyboard?"

_UNSAFE = re.compile("[\x00-\x1f\x7f-\x9f​-‏‪-‮⁦-⁩﻿]+")


def project_folder(env: Optional[Mapping[str, str]] = None) -> str:
    """The folder Claude Code was started in (the launchers record it before they leave it)."""
    env = os.environ if env is None else env
    folder = env.get("ARMS_LAUNCH_CWD") or env.get("CLAUDE_PROJECT_DIR") or os.getcwd()
    folder = _UNSAFE.sub(" ", folder).strip()  # no line breaks or bidi tricks inside the dialog text
    return folder if len(folder) <= 260 else folder[:120] + " ... " + folder[-120:]


def consent_text(folder: str, hotkey: str) -> str:
    return (
        "Claude (the claude-arms MCP server) wants to control the REAL mouse and keyboard of this PC "
        "and see its screen.\n\n"
        "Project folder:\n%s\n\n"
        "Host control was turned on by the settings ARMS_ALLOW_HOST=1 and ARMS_TARGET=host. A project's own "
        "settings can set these too, so click Yes only if YOU set them and expect Claude to use your desktop "
        "now.\n\n"
        "Yes = allow it until this MCP server stops.\n"
        "No = refuse; Claude keeps working in the parallel world (sandbox) only.\n\n"
        "You can stop it at any time: move the mouse into any screen corner or press %s."
        % (folder, hotkey))


def _message_box(text: str, title: str, flags: int) -> int:
    """MessageBoxW; 0 where there is no Windows desktop (which counts as "No")."""
    if sys.platform != "win32":
        return 0
    import ctypes
    from ctypes import wintypes

    fn = ctypes.WinDLL("user32", use_last_error=True).MessageBoxW
    fn.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    fn.restype = ctypes.c_int
    return int(fn(None, text, title, flags))


def ask_host_consent(folder: str, hotkey: str) -> bool:
    """Ask the human; True only if they clicked "Yes". Blocks until the dialog is answered."""
    try:
        return _message_box(consent_text(folder, hotkey), TITLE, FLAGS) == IDYES
    except Exception:
        return False
