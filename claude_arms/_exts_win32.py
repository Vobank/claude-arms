"""Read-only Windows lookups for the host file-name rule (safety.ExecutableExtensions).

* :func:`pathext` - the machine-wide PATHEXT from the registry
  (HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment), not the server's own environment (which
  a repository's settings could have set).
* :func:`handlers` - what opening a file with an extension runs (AssocQueryStringW, ASSOCSTR_EXECUTABLE and
  ASSOCSTR_COMMAND).

Both only read. Any failure gives an empty answer (the fixed list in safety.py still applies).
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes as W
from typing import List

_ENV_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
ASSOCF_NOTRUNCATE = 0x20
ASSOCF_INIT_IGNOREUNKNOWN = 0x400
ASSOCSTR_COMMAND = 1
ASSOCSTR_EXECUTABLE = 2

_assoc = None


def pathext() -> List[str]:
    """Extensions in the machine PATHEXT, lower case without the dot; [] if it cannot be read."""
    if sys.platform != "win32":
        return []
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _ENV_KEY, 0, winreg.KEY_READ) as k:
            value, _ = winreg.QueryValueEx(k, "PATHEXT")
    except OSError:
        return []
    return [p.strip().strip(".").lower() for p in str(value).split(";") if p.strip().strip(".")]


def _assoc_fn():
    global _assoc
    if _assoc is None:
        fn = ctypes.WinDLL("shlwapi").AssocQueryStringW
        fn.restype = ctypes.c_long  # HRESULT
        fn.argtypes = [W.DWORD, W.DWORD, W.LPCWSTR, W.LPCWSTR, W.LPWSTR, ctypes.POINTER(W.DWORD)]
        _assoc = fn
    return _assoc


def _query(what: int, ext: str) -> str:
    size = W.DWORD(1024)
    buf = ctypes.create_unicode_buffer(size.value)
    hr = _assoc_fn()(ASSOCF_NOTRUNCATE | ASSOCF_INIT_IGNOREUNKNOWN, what, "." + ext, None, buf, ctypes.byref(size))
    return buf.value if hr == 0 else ""


def handlers(ext: str) -> List[str]:
    """The program (ASSOCSTR_EXECUTABLE) and the command line (ASSOCSTR_COMMAND) that open a ``.ext`` file; empty
    strings dropped; [] if there is no association or it cannot be read."""
    if sys.platform != "win32" or not ext:
        return []
    out = []
    for what in (ASSOCSTR_EXECUTABLE, ASSOCSTR_COMMAND):
        try:
            v = _query(what, ext)
        except (OSError, AttributeError, ValueError):
            v = ""
        if v:
            out.append(v)
    return out
