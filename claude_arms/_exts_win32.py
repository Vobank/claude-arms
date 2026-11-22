"""Read-only Windows lookups for the host file-name rule (safety.ExecutableExtensions).

* :func:`pathext` - the machine-wide PATHEXT from the registry
  (HKLM\\SYSTEM\\CurrentControlSet\\Control\\Session Manager\\Environment), not the server's own environment (which
  a repository's settings could have set).
* :func:`handlers` - what opening a file with an extension runs (AssocQueryStringW, ASSOCSTR_EXECUTABLE and
  ASSOCSTR_COMMAND).

* :func:`hide_file_ext` - whether File Explorer and the file dialogs hide known extensions (HKCU ...\\Explorer\\Advanced
  HideFileExt; Windows' default is to hide them).
* :func:`usable_folder` / :func:`named_files` - whether a path is a folder that exists on a fixed local drive (not
  cloud-only / offline), and the names of the files ``<name>.*`` in it (one FindFirstFileExW query, at most
  :data:`MAX_NAMED` names): with extensions hidden a Save dialog's name box shows "run" for run.bat. Both are bounded
  in time and cached for a moment (:func:`_bounded`).
* :func:`known_folders` - the user's known folders (Desktop, Documents, Downloads ...) by the names a Save dialog's
  address bar shows for them ("Address: Downloads", the account name for the profile folder, "Libraries\\Documents"):
  SHGetKnownFolderIDList + SHGetNameFromIDList, the path from SHGetKnownFolderPath. A view that merges several
  folders maps to all of them: a library to every location in its .library-ms file (the default save location first),
  Desktop to the user's Desktop and the Public Desktop.

All only read. Any failure gives an empty / unknown answer (the fixed list in safety.py still applies; an unknown
folder makes safety.py fail closed for a bare name).
"""

from __future__ import annotations

import ctypes
import ntpath
import sys
import threading
import time
import uuid
from ctypes import wintypes as W
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

_ENV_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"
_ADVANCED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
MAX_NAMED = 64
DRIVE_REMOTE = 4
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
        k.GetFileAttributesW.restype = W.DWORD
        k.GetFileAttributesW.argtypes = [W.LPCWSTR]
        k.FindFirstFileExW.restype = W.HANDLE
        k.FindFirstFileExW.argtypes = [W.LPCWSTR, ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                       W.DWORD]
        k.FindNextFileW.restype = W.BOOL
        k.FindNextFileW.argtypes = [W.HANDLE, ctypes.c_void_p]
        k.FindClose.restype = W.BOOL
        k.FindClose.argtypes = [W.HANDLE]
        _k32 = k
    return _k32


# Folder lookups run on every check of a key combo, so each is bounded: it runs on a thread of its own and counts as
# unknown (a bare name then fails closed) if it takes longer than LOOKUP_TIMEOUT; while one is still stuck, or once
# LOOKUP_BUDGET seconds were spent waiting within the last LOOKUP_WINDOW seconds, further lookups are unknown at once.
# Answers are kept for CACHE_SECONDS (one action reads the window in front several times).
LOOKUP_TIMEOUT = 0.5
LOOKUP_BUDGET = 1.0
LOOKUP_WINDOW = 2.0
CACHE_SECONDS = 1.5
_lookup_lock = threading.Lock()
_lookup_cache: Dict[Tuple, Tuple[float, object]] = {}
_lookup_spent: List[Tuple[float, float]] = []  # (when, seconds waited)
_lookup_stuck = [0]  # lookups still running after their timeout


def _reset_lookups() -> None:
    """Forget cached answers, the time spent and stuck lookups (tests)."""
    with _lookup_lock:
        _lookup_cache.clear()
        del _lookup_spent[:]
        _lookup_stuck[0] = 0


def _bounded(key: Tuple, fn, unknown):
    """``fn()`` - cached for :data:`CACHE_SECONDS`, on a thread of its own within :data:`LOOKUP_TIMEOUT`; ``unknown``
    if it raised, took too long, another lookup is stuck or the time budget is spent."""
    now = time.monotonic()
    with _lookup_lock:
        hit = _lookup_cache.get(key)
        if hit is not None and now - hit[0] < CACHE_SECONDS:
            return hit[1]
        _lookup_spent[:] = [s for s in _lookup_spent if now - s[0] < LOOKUP_WINDOW]
        if _lookup_stuck[0] or sum(s[1] for s in _lookup_spent) >= LOOKUP_BUDGET:
            return unknown
    box: List[object] = []
    done = threading.Event()
    late = [False]

    def run() -> None:
        try:
            box.append(fn())
        except Exception:
            pass
        finally:
            with _lookup_lock:
                if late[0]:
                    _lookup_stuck[0] -= 1
                done.set()

    threading.Thread(target=run, name="arms-folder-lookup", daemon=True).start()
    finished = done.wait(LOOKUP_TIMEOUT)
    with _lookup_lock:
        _lookup_spent.append((now, time.monotonic() - now))
        if not finished and not done.is_set():
            late[0] = True
            _lookup_stuck[0] += 1
            return unknown
        if not box:
            return unknown
        if len(_lookup_cache) > 256:
            _lookup_cache.clear()
        _lookup_cache[key] = (time.monotonic(), box[0])
        return box[0]


FIXED_DRIVES = frozenset({3, 6})  # DRIVE_FIXED, DRIVE_RAMDISK - not removable / CD-ROM drives (a query can stall)
FILE_ATTRIBUTE_DIRECTORY = 0x10
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
# A folder whose contents are (partly) elsewhere - cloud-only / not yet downloaded, offline - is not listed.
SLOW_ATTRIBUTES = FILE_ATTRIBUTE_OFFLINE | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF


def _drive_type(root: str) -> int:
    return int(_kernel32().GetDriveTypeW(root))


def _attributes(path: str) -> Optional[int]:
    a = _kernel32().GetFileAttributesW(path)
    return None if a == INVALID_FILE_ATTRIBUTES else int(a)


def _folder_ok(path: str) -> bool:
    drive = ntpath.splitdrive(path)[0]
    if _drive_type(drive + "\\") not in FIXED_DRIVES:
        return False
    a = _attributes(path)
    return a is not None and bool(a & FILE_ATTRIBUTE_DIRECTORY) and not a & SLOW_ATTRIBUTES


def usable_folder(path: str) -> bool:
    """Whether ``path`` is an absolute path (drive letter, no UNC) of a folder that exists on a fixed local drive and
    whose contents are on it - network, removable and CD-ROM drives and cloud-only / offline folders are not looked
    into (a query could stall). Bounded and cached (:func:`_bounded`); False if unknown."""
    if sys.platform != "win32" or not path:
        return False
    drive, rest = ntpath.splitdrive(path)
    if len(drive) != 2 or drive[1] != ":" or not rest.startswith(("\\", "/")):
        return False
    return bool(_bounded(("folder", path.casefold()), lambda: _folder_ok(path), False))


def named_files(folder: str, name: str) -> Optional[List[str]]:
    """Names of the files and folders ``<name>.*`` in ``folder`` (one FindFirstFileExW query); [] if there is none;
    None if the folder cannot be read, ``name`` holds wildcards or more than :data:`MAX_NAMED` names match.
    Bounded and cached (:func:`_bounded`): None if it takes too long."""
    if sys.platform != "win32" or not name or any(c in name for c in "*?<>|\"/\\:"):
        return None
    got = _bounded(("named", folder.casefold(), name.casefold()), lambda: _list_named(folder, name), None)
    return list(got) if isinstance(got, (list, tuple)) else None


def _list_named(folder: str, name: str) -> Optional[List[str]]:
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


# Known folders. A Vista-style file dialog's address bar shows a folder by its desktop-absolute editing name
# (SIGDN_DESKTOPABSOLUTEEDITING; checked on real Windows 11 dialogs): an ordinary folder by its path, but the user's
# Desktop, Documents, Downloads, Pictures, Music, Videos by their (localised) names, the profile folder by the
# account's display name (FOLDERID_UsersFiles) and a library as "Libraries\<name>". Both that name and the normal
# display name (SIGDN_NORMALDISPLAY) are mapped to the folder's path; a name that stands for two different folders is
# left out (ambiguous: unknown). The Public folders and a few more known folders are read too, only so that a name
# they share with one of the user's folders counts as ambiguous.
KNOWN_FOLDERS: Tuple[Tuple[str, str], ...] = (
    ("Desktop", "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"),
    ("Documents", "FDD39AD0-238F-46AF-ADB4-6C85480369C7"),
    ("Downloads", "374DE290-123F-4565-9164-39C4925E467B"),
    ("Pictures", "33E28130-4E1E-4676-835A-98395C3BC3BB"),
    ("Music", "4BD8D571-6D19-48D3-BE97-422220080E43"),
    ("Videos", "18989B1D-99B5-455B-841C-AB7C74E4DDFC"),
    ("Profile", "5E6C858F-0E22-4760-9AFE-EA3317B67173"),
    ("UsersFiles", "F3CE0F7C-4901-4ACC-8648-D5D44B04EF8F"),  # the profile folder as shown under Desktop
    # Not the OneDrive root (FOLDERID_SkyDrive): its names - SHGetNameFromIDList and SHGetKnownFolderItem ->
    # IShellItem::GetDisplayName, both SIGDNs (checked on Windows 11) - are only "::{018D5C66-...}", nothing an
    # address bar shows, so it cannot be found by name (unknown: a bare name fails closed). Folders redirected into
    # OneDrive (Desktop, Documents, Pictures) are found by their own names.
    ("PublicDesktop", "C4AA340D-F20F-4863-AFEF-F87EF2E6BA25"),
    ("PublicDocuments", "ED4824AF-DCE4-45A8-81E2-FC7965083634"),
    ("Public", "DFDF76A2-C82A-4D63-906A-5644AC457385"),
    ("PublicDownloads", "3D644C9B-1FB8-4F30-9B45-F670235F79C0"),
    ("PublicMusic", "3214FAB5-9757-4298-BB61-92A9DEAA44FF"),
    ("PublicPictures", "B6EBFB86-6907-413C-9AF7-4FC2ABF07CC5"),
    ("PublicVideos", "2400183A-6185-49FB-A2D8-4A392A602BA3"),
    ("SavedGames", "4C5C32FF-BB9D-43B0-B5B4-2D72E54EAAA4"),
    ("Favorites", "1777F761-68AD-4D8A-87BD-30B759FA33DD"),
    ("Links", "BFB9D5E0-C6A9-404C-B2B2-AE6DB6AF4968"),
    ("Contacts", "56784854-C6CB-462B-8169-88E350ACB882"),
    ("Objects3D", "31C0DD25-9439-4F12-BF41-7FF4EDA38722"),
    ("Screenshots", "B7BEDE81-DF94-4682-A7D8-57A52620B86F"),
    ("CameraRoll", "AB5FB87B-7CE2-4F83-915D-550846C9537B"),
)
# Views that merge several folders: Desktop also shows the items of the Public Desktop, so "Desktop" stands for both
# (the user's Desktop first: files are saved there). A view whose extra folder cannot be read is left out (unknown).
MERGED_VIEWS: Dict[str, Tuple[str, ...]] = {"Desktop": ("PublicDesktop",)}
# Libraries: their own path is a .library-ms file; a library view shows the files of every location in it, and files
# are saved into its default save location (:func:`library_folders`).
KNOWN_LIBRARIES: Tuple[Tuple[str, str], ...] = (
    ("DocumentsLibrary", "7B0DB17D-9CD2-4A93-9733-46CC89022E7C"),
    ("MusicLibrary", "2112AB0A-C86A-4FFE-A368-0DE96E47012E"),
    ("PicturesLibrary", "A990AE9F-A03B-4E80-94BC-9912D7504104"),
    ("VideosLibrary", "491E922F-5643-4AF4-A7EB-4E7A138D8174"),
)
SIGDN_NORMALDISPLAY = 0
SIGDN_DESKTOPABSOLUTEEDITING = ctypes.c_int(0x8004C000).value
KNOWN_FOLDERS_TIMEOUT = 3.0  # seconds the first build of the map is waited for (once per process)
KNOWN_FOLDERS_RETRY = 30.0  # seconds before a failed build is tried again
MAX_VIEW_FOLDERS = 8  # folders one view (a library, Desktop) may merge; more: the view counts as unknown

_known: Optional[Dict[str, "FolderPaths"]] = None
_known_failed_at = 0.0
_known_lock = threading.Lock()
_known_job: Optional[Tuple[threading.Thread, List]] = None  # the build thread in flight (or last) and its result box
_known_hung = False  # a build outlived KNOWN_FOLDERS_TIMEOUT: later builds are not waited for


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", W.DWORD), ("Data2", W.WORD), ("Data3", W.WORD), ("Data4", ctypes.c_ubyte * 8)]


def _guid(text: str) -> _GUID:
    g = _GUID()
    ctypes.memmove(ctypes.byref(g), uuid.UUID(text).bytes_le, 16)
    return g


def _looks_like_path(name: str) -> bool:
    return name.startswith(("\\", "/")) or (len(name) >= 2 and name[1] == ":")


FolderPaths = Union[str, Tuple[str, ...]]  # one folder, or the folders a merged view (a library, Desktop) shows


def _path_tuple(path) -> Optional[Tuple[str, ...]]:
    """``path`` (a path or a sequence of paths) as a tuple of normalised paths without duplicates; None if it is
    empty, holds more than :data:`MAX_VIEW_FOLDERS` paths or any of them is missing (that view cannot be read)."""
    if isinstance(path, str):
        path = (path,)
    if not path or not isinstance(path, (list, tuple)) or len(path) > MAX_VIEW_FOLDERS:
        return None
    out: List[str] = []
    for p in path:
        if not isinstance(p, str) or not p:
            return None
        p = ntpath.normpath(p)
        if p.casefold() not in [q.casefold() for q in out]:
            out.append(p)
    return tuple(out)


def name_map(entries: Iterable[Tuple[Sequence[str], object]]) -> Dict[str, FolderPaths]:
    """Display name (case-folded) -> folder path from ``entries`` (names, path); ``path`` may be a tuple of paths for
    a view that merges several folders (a library's locations, Desktop with the Public Desktop) - then the value is
    that tuple (the folder files are saved into first). Names that are empty or are paths themselves (an address bar
    showing a path is read as a path) are skipped, and so are entries without a path or with a path that is missing
    (:func:`_path_tuple`); a name given for two different paths is left out."""
    out: Dict[str, FolderPaths] = {}
    seen: Dict[str, Tuple[str, ...]] = {}
    clash = set()
    for names, path in entries:
        paths = _path_tuple(path)
        if paths is None:
            continue
        folded = tuple(p.casefold() for p in paths)
        for n in names:
            if not isinstance(n, str) or not n.strip() or _looks_like_path(n.strip()):
                continue
            key = n.strip().casefold()
            if key in seen and seen[key] != folded:
                if seen[key][0] == folded[0]:
                    # Same save location (the Documents folder and a Documents library that also shows D:\Docs):
                    # look into the union. More folders can only add refusals, never remove one.
                    prev = out.get(key)
                    prev_paths = (prev,) if isinstance(prev, str) else tuple(prev or ())
                    merged = prev_paths + tuple(p for p in paths if p.casefold() not in seen[key])
                    seen[key] = seen[key] + tuple(p.casefold() for p in paths if p.casefold() not in seen[key])
                    out[key] = merged[0] if len(merged) == 1 else merged
                else:
                    clash.add(key)
            if key not in seen:
                seen[key] = folded
                out[key] = paths[0] if len(paths) == 1 else paths
    for key in clash:
        del out[key]
    return out


def library_folders(xml_text: str, known_path) -> Optional[Tuple[str, ...]]:
    """The folders a library shows, from the text of its .library-ms file: the url of every location
    (simpleLocation) - "knownfolder:{GUID}" (``known_path(guid)`` gives its path) or a drive path -, the default save
    location (isDefaultSaveLocation true) first. None if there is no default save location or more than one, a
    location has no url or one that cannot be resolved to a local drive path (a network path, an unknown known folder
    ...), or there are more than :data:`MAX_VIEW_FOLDERS` locations: the library view merges files from all of them,
    so one location that cannot be read makes the whole view unknown."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return None

    def local(tag) -> str:
        return str(tag).rsplit("}", 1)[-1]

    def resolve(url: str) -> Optional[str]:
        if url.lower().startswith("knownfolder:"):
            got = known_path(url[len("knownfolder:"):].strip())
        else:
            got = url
        if isinstance(got, str) and ntpath.isabs(got) and len(got) > 2 and got[1] == ":":
            return got  # a drive path (no UNC)
        return None

    default: List[str] = []
    others: List[str] = []
    for el in root.iter():
        if local(el.tag) != "searchConnectorDescription":
            continue
        urls = [u.text.strip() for loc in el if local(loc.tag) == "simpleLocation"
                for u in loc if local(u.tag) == "url" and u.text and u.text.strip()]
        if len(urls) != 1:
            return None  # a location without a url (or with several): it cannot be read
        path = resolve(urls[0])
        if path is None:
            return None
        flag = [c for c in el if local(c.tag) == "isDefaultSaveLocation"]
        (default if flag and (flag[0].text or "").strip().lower() == "true" else others).append(path)
        if len(default) + len(others) > MAX_VIEW_FOLDERS:
            return None
    if len(default) != 1:
        return None
    return _path_tuple(default + others)


def _shell_fns():
    s32 = ctypes.WinDLL("shell32")
    ole = ctypes.WinDLL("ole32")
    s32.SHGetKnownFolderPath.restype = ctypes.c_long
    s32.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_GUID), W.DWORD, W.HANDLE, ctypes.POINTER(ctypes.c_wchar_p)]
    s32.SHGetKnownFolderIDList.restype = ctypes.c_long
    s32.SHGetKnownFolderIDList.argtypes = [ctypes.POINTER(_GUID), W.DWORD, W.HANDLE, ctypes.POINTER(ctypes.c_void_p)]
    s32.SHGetNameFromIDList.restype = ctypes.c_long
    s32.SHGetNameFromIDList.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_wchar_p)]
    s32.SHGetPathFromIDListW.restype = W.BOOL
    s32.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p, W.LPWSTR]
    ole.CoTaskMemFree.restype = None
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoInitializeEx.restype = ctypes.c_long
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, W.DWORD]
    ole.CoUninitialize.restype = None
    ole.CoUninitialize.argtypes = []
    return s32, ole


def _read_known_folders() -> List[Tuple[List[str], object]]:
    """(names, path) of :data:`KNOWN_FOLDERS` and :data:`KNOWN_LIBRARIES`; for a view that merges several folders
    (:data:`MERGED_VIEWS`, a library with more than one location) the path is a tuple of paths, with None in it for a
    folder that cannot be read (name_map then leaves the view out). Needs COM on the calling thread."""
    s32, ole = _shell_fns()

    def known_path(text: str) -> Optional[str]:
        try:
            g = _guid(text)
        except ValueError:
            return None
        p = ctypes.c_wchar_p()
        hr = s32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p))
        try:
            return p.value if hr == 0 and p.value else None
        finally:
            if p:
                ole.CoTaskMemFree(p)

    def names_and_pidl_path(text: str) -> Tuple[List[str], Optional[str]]:
        g = _guid(text)
        pidl = ctypes.c_void_p()
        if s32.SHGetKnownFolderIDList(ctypes.byref(g), 0, None, ctypes.byref(pidl)) != 0 or not pidl:
            return [], None
        try:
            names = []
            for sigdn in (SIGDN_DESKTOPABSOLUTEEDITING, SIGDN_NORMALDISPLAY):
                n = ctypes.c_wchar_p()
                if s32.SHGetNameFromIDList(pidl, sigdn, ctypes.byref(n)) == 0 and n:
                    names.append(n.value or "")
                    ole.CoTaskMemFree(n)
            buf = ctypes.create_unicode_buffer(1024)
            path = buf.value if s32.SHGetPathFromIDListW(pidl, buf) and buf.value else None
            return names, path
        finally:
            ole.CoTaskMemFree(pidl)

    guids = dict(KNOWN_FOLDERS)
    out: List[Tuple[List[str], object]] = []
    for key, text in KNOWN_FOLDERS:
        names, pidl_path = names_and_pidl_path(text)
        path: object = known_path(text) or pidl_path  # FOLDERID_UsersFiles has no known-folder path
        if key in MERGED_VIEWS:
            path = (path,) + tuple(known_path(guids[extra]) for extra in MERGED_VIEWS[key])
        out.append((names, path))
    for _, text in KNOWN_LIBRARIES:
        names, _ = names_and_pidl_path(text)
        # The address bar shows a library as "Libraries\Documents"; its plain display name ("Documents") is the
        # Documents folder's own address, so it is not mapped here (review #15: it pulled the library's other,
        # possibly unreadable locations into every save in plain Documents).
        names = [n for n in names if "\\" in n]
        file = known_path(text)
        path = None
        if file and file.lower().endswith(".library-ms"):
            try:
                with open(file, "r", encoding="utf-8-sig") as f:
                    path = library_folders(f.read(1 << 20), known_path)
            except (OSError, UnicodeDecodeError, ValueError):
                path = None
        out.append((names, path))
    return out


def _read_known_map() -> Dict[str, FolderPaths]:
    """:func:`name_map` of the known folders, with COM initialised on the calling thread (a build thread of its own,
    never the caller's)."""
    _, ole = _shell_fns()
    hr = ole.CoInitializeEx(None, 0x2 | 0x4)  # COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE
    try:
        return name_map(_read_known_folders())
    finally:
        if hr in (0, 1):
            ole.CoUninitialize()


def _start_known_build() -> Tuple[threading.Thread, List]:
    """Start reading the known folders on a thread of its own; the thread and the box its map lands in (only a
    non-empty map; nothing if reading failed)."""
    box: List[Dict[str, FolderPaths]] = []

    def run() -> None:
        try:
            got = _read_known_map()
            if got:
                box.append(got)
        except Exception:
            pass

    t = threading.Thread(target=run, name="arms-known-folders", daemon=True)
    t.start()
    return t, box


def _reset_known() -> None:
    """Forget the map, a failed or running build and a hang (tests; a running thread is left to finish)."""
    global _known, _known_failed_at, _known_job, _known_hung
    with _known_lock:
        _known, _known_failed_at, _known_job, _known_hung = None, 0.0, None, False


def known_folders() -> Dict[str, FolderPaths]:
    """The user's known folders by the names a file dialog's address bar may show for them (case-folded name ->
    path, or a tuple of paths for a view that merges several folders: :func:`name_map`), read once per process; {}
    (unknown) if they cannot be read yet.

    Read on a thread of its own (:func:`_start_known_build`). Only one build runs at a time: while one is in flight
    (a slow first build seen by another caller, or one that hangs) the answer is {} at once and no other thread is
    started; a build that finishes late is still used. The first build is waited for up to
    :data:`KNOWN_FOLDERS_TIMEOUT`; once one outlived that, later builds are not waited for at all (the action gets {}
    and the map is used from the next call on). A failed build is tried again after :data:`KNOWN_FOLDERS_RETRY` s."""
    global _known, _known_failed_at, _known_job, _known_hung
    if sys.platform != "win32":
        return {}
    if _known is not None:
        return _known
    with _known_lock:
        if _known is not None:
            return _known
        if _known_job is not None:
            t, box = _known_job
            if box:  # a build that finished after its caller stopped waiting
                _known, _known_job = box[0], None
                return _known
            if t.is_alive():
                return {}  # in flight (perhaps hung): unknown at once, no second thread
            _known_job = None  # it ended without a map
        if _known_failed_at and time.monotonic() - _known_failed_at < KNOWN_FOLDERS_RETRY:
            return {}
        job = _known_job = _start_known_build()
        wait = 0.0 if _known_hung else KNOWN_FOLDERS_TIMEOUT
    t, box = job
    if wait:
        t.join(wait)
    with _known_lock:
        if box:
            if _known is None:
                _known = box[0]
            if _known_job is job:
                _known_job = None
            return _known
        _known_failed_at = time.monotonic()
        if t.is_alive():
            if wait:
                _known_hung = True  # it outlived the timeout: later builds are not waited for
        elif _known_job is job:
            _known_job = None
        return {}
