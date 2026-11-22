"""Read-only Windows lookups for the host file-name rule (safety.ExecutableExtensions).

* :func:`pathext` - the machine-wide PATHEXT from the registry
  (HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment), not the server's own environment (which
  a repository's settings could have set).
* :func:`handlers` - what opening a file with an extension runs (AssocQueryStringW, ASSOCSTR_EXECUTABLE and
  ASSOCSTR_COMMAND).

* :func:`hide_file_ext` - whether File Explorer and the file dialogs hide known extensions (HKCU ...\\Explorer\\Advanced
  HideFileExt; Windows' default is to hide them).
* :func:`usable_folder` / :func:`named_files` - whether a path is a local folder that exists, and the names of the
  files ``<name>.*`` in it (one FindFirstFileExW query, at most :data:`MAX_NAMED` names): with extensions hidden a
  Save dialog's name box shows "run" for run.bat.

All only read. Any failure gives an empty / unknown answer (the fixed list in safety.py still applies; an unknown
folder makes safety.py fail closed for a bare name).
"""

from __future__ import annotations

import ctypes
import ntpath
import os
import sys
from ctypes import wintypes as W
from typing import List, Optional

_ENV_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
_ADVANCED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
MAX_NAMED = 64
DRIVE_REMOTE = 4
_LOCAL_DRIVES = frozenset({2, 3, 5, 6})  # removable, fixed, CD-ROM, RAM disk
ERROR_FILE_NOT_FOUND = 2
ERROR_NO_MORE_FILES = 18
FIND_EX_INFO_BASIC = 1
FIND_EX_SEARCH_NAME_MATCH = 0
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


def hide_file_ext() -> Optional[bool]:
    """Whether known file name extensions are hidden for the current user (HideFileExt; a missing value means hidden,
    Windows' default); None if it cannot be read."""
    if sys.platform != "win32":
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _ADVANCED_KEY, 0, winreg.KEY_READ) as k:
            try:
                value, _ = winreg.QueryValueEx(k, "HideFileExt")
            except FileNotFoundError:
                return True
    except OSError:
        return None
    try:
        return int(value) != 0
    except (TypeError, ValueError):
        return None


_k32 = None


def _kernel32():
    global _k32
    if _k32 is None:
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.GetDriveTypeW.restype = W.UINT
        k.GetDriveTypeW.argtypes = [W.LPCWSTR]
        k.FindFirstFileExW.restype = W.HANDLE
        k.FindFirstFileExW.argtypes = [W.LPCWSTR, ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                       W.DWORD]
        k.FindNextFileW.restype = W.BOOL
        k.FindNextFileW.argtypes = [W.HANDLE, ctypes.c_void_p]
        k.FindClose.restype = W.BOOL
        k.FindClose.argtypes = [W.HANDLE]
        _k32 = k
    return _k32


def usable_folder(path: str) -> bool:
    """Whether ``path`` is an absolute path (drive letter, no UNC) of a folder on a local drive that exists - network
    folders are not looked into (a query could hang)."""
    if sys.platform != "win32" or not path:
        return False
    drive, rest = ntpath.splitdrive(path)
    if len(drive) != 2 or drive[1] != ":" or not rest.startswith(("\\", "/")):
        return False
    try:
        if _kernel32().GetDriveTypeW(drive + "\\") not in _LOCAL_DRIVES:
            return False
        return os.path.isdir(path)
    except (OSError, AttributeError, ValueError):
        return False


def named_files(folder: str, name: str) -> Optional[List[str]]:
    """Names of the files and folders ``<name>.*`` in ``folder`` (one FindFirstFileExW query); [] if there is none;
    None if the folder cannot be read, ``name`` holds wildcards or more than :data:`MAX_NAMED` names match."""
    if sys.platform != "win32" or not name or any(c in name for c in "*?<>|\"/\\:"):
        return None
    data = W.WIN32_FIND_DATAW()
    k = _kernel32()
    pattern = ntpath.join(folder, name + ".*")
    try:
        h = k.FindFirstFileExW(pattern, FIND_EX_INFO_BASIC, ctypes.byref(data), FIND_EX_SEARCH_NAME_MATCH, None, 0)
    except (OSError, ValueError):
        return None
    if not h or h == W.HANDLE(-1).value:
        return [] if ctypes.get_last_error() == ERROR_FILE_NOT_FOUND else None
    out: List[str] = []
    try:
        while True:
            if data.cFileName not in (".", ".."):
                out.append(data.cFileName)
                if len(out) > MAX_NAMED:
                    return None
            if not k.FindNextFileW(h, ctypes.byref(data)):
                return out if ctypes.get_last_error() == ERROR_NO_MORE_FILES else None
    finally:
        k.FindClose(h)
