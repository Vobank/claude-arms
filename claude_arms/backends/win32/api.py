"""ctypes bindings for the Win32 functions claude-arms uses (with explicit prototypes).

Every function gets ``argtypes``/``restype`` so 64-bit handles are never truncated.
Importing this module on a non-Windows system raises ImportError.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes as W

if sys.platform != "win32":  # pragma: no cover
    raise ImportError("the win32 backend only works on Windows")

from .structs import INPUT

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
try:
    shcore = ctypes.WinDLL("shcore", use_last_error=True)
except OSError:  # pragma: no cover - Windows 7
    shcore = None
try:
    dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
except OSError:  # pragma: no cover
    dwmapi = None

HMONITOR = W.HANDLE
HCURSOR = W.HANDLE
HBITMAP = W.HANDLE
HGDIOBJ = W.HANDLE


def _proto(dll, name, restype, *argtypes):
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("rcMonitor", W.RECT), ("rcWork", W.RECT),
                ("dwFlags", W.DWORD), ("szDevice", W.WCHAR * 32)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG),
                ("biPlanes", W.WORD), ("biBitCount", W.WORD), ("biCompression", W.DWORD),
                ("biSizeImage", W.DWORD), ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG),
                ("biClrUsed", W.DWORD), ("biClrImportant", W.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", W.DWORD * 3)]


class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("flags", W.DWORD), ("hCursor", HCURSOR), ("ptScreenPos", W.POINT)]


class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", W.BOOL), ("xHotspot", W.DWORD), ("yHotspot", W.DWORD),
                ("hbmMask", HBITMAP), ("hbmColor", HBITMAP)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.UINT), ("dwTime", W.DWORD)]


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", W.DWORD), ("cntUsage", W.DWORD), ("th32ProcessID", W.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", W.DWORD),
                ("cntThreads", W.DWORD), ("th32ParentProcessID", W.DWORD),
                ("pcPriClassBase", W.LONG), ("dwFlags", W.DWORD), ("szExeFile", W.WCHAR * 260)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("flags", W.DWORD), ("hwndActive", W.HWND), ("hwndFocus", W.HWND),
                ("hwndCapture", W.HWND), ("hwndMenuOwner", W.HWND), ("hwndMoveSize", W.HWND),
                ("hwndCaret", W.HWND), ("rcCaret", W.RECT)]


MONITORENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, HMONITOR, W.HDC, ctypes.POINTER(W.RECT), W.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

# --- user32 ---------------------------------------------------------------------------
SetProcessDpiAwarenessContext = None
if hasattr(user32, "SetProcessDpiAwarenessContext"):
    SetProcessDpiAwarenessContext = _proto(user32, "SetProcessDpiAwarenessContext", W.BOOL, W.HANDLE)
SetProcessDPIAware = _proto(user32, "SetProcessDPIAware", W.BOOL)
GetSystemMetrics = _proto(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
EnumDisplayMonitors = _proto(user32, "EnumDisplayMonitors", W.BOOL, W.HDC, ctypes.POINTER(W.RECT),
                             MONITORENUMPROC, W.LPARAM)
GetMonitorInfoW = _proto(user32, "GetMonitorInfoW", W.BOOL, HMONITOR, ctypes.POINTER(MONITORINFOEXW))
MonitorFromRect = _proto(user32, "MonitorFromRect", HMONITOR, ctypes.POINTER(W.RECT), W.DWORD)
GetLayeredWindowAttributes = _proto(user32, "GetLayeredWindowAttributes", W.BOOL, W.HWND,
                                    ctypes.POINTER(W.DWORD), ctypes.POINTER(ctypes.c_ubyte),
                                    ctypes.POINTER(W.DWORD))
GetDC = _proto(user32, "GetDC", W.HDC, W.HWND)
ReleaseDC = _proto(user32, "ReleaseDC", ctypes.c_int, W.HWND, W.HDC)
GetCursorPos = _proto(user32, "GetCursorPos", W.BOOL, ctypes.POINTER(W.POINT))
SetCursorPos = _proto(user32, "SetCursorPos", W.BOOL, ctypes.c_int, ctypes.c_int)
GetCursorInfo = _proto(user32, "GetCursorInfo", W.BOOL, ctypes.POINTER(CURSORINFO))
GetIconInfo = _proto(user32, "GetIconInfo", W.BOOL, W.HICON, ctypes.POINTER(ICONINFO))
DrawIconEx = _proto(user32, "DrawIconEx", W.BOOL, W.HDC, ctypes.c_int, ctypes.c_int, W.HICON,
                    ctypes.c_int, ctypes.c_int, W.UINT, W.HBRUSH, W.UINT)
SendInput = _proto(user32, "SendInput", W.UINT, W.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
MapVirtualKeyW = _proto(user32, "MapVirtualKeyW", W.UINT, W.UINT, W.UINT)
GetAsyncKeyState = _proto(user32, "GetAsyncKeyState", W.SHORT, ctypes.c_int)
GetLastInputInfo = _proto(user32, "GetLastInputInfo", W.BOOL, ctypes.POINTER(LASTINPUTINFO))
EnumWindows = _proto(user32, "EnumWindows", W.BOOL, WNDENUMPROC, W.LPARAM)
EnumChildWindows = _proto(user32, "EnumChildWindows", W.BOOL, W.HWND, WNDENUMPROC, W.LPARAM)
GetGUIThreadInfo = _proto(user32, "GetGUIThreadInfo", W.BOOL, W.DWORD, ctypes.POINTER(GUITHREADINFO))
IsWindow = _proto(user32, "IsWindow", W.BOOL, W.HWND)
IsWindowVisible = _proto(user32, "IsWindowVisible", W.BOOL, W.HWND)
IsIconic = _proto(user32, "IsIconic", W.BOOL, W.HWND)
IsZoomed = _proto(user32, "IsZoomed", W.BOOL, W.HWND)
GetWindowTextLengthW = _proto(user32, "GetWindowTextLengthW", ctypes.c_int, W.HWND)
GetWindowTextW = _proto(user32, "GetWindowTextW", ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
GetClassNameW = _proto(user32, "GetClassNameW", ctypes.c_int, W.HWND, W.LPWSTR, ctypes.c_int)
GetWindowThreadProcessId = _proto(user32, "GetWindowThreadProcessId", W.DWORD, W.HWND,
                                  ctypes.POINTER(W.DWORD))
GetWindowRect = _proto(user32, "GetWindowRect", W.BOOL, W.HWND, ctypes.POINTER(W.RECT))
GetWindowLongW = _proto(user32, "GetWindowLongW", W.LONG, W.HWND, ctypes.c_int)
GetAncestor = _proto(user32, "GetAncestor", W.HWND, W.HWND, W.UINT)
GetWindow = _proto(user32, "GetWindow", W.HWND, W.HWND, W.UINT)
GetForegroundWindow = _proto(user32, "GetForegroundWindow", W.HWND)
SetForegroundWindow = _proto(user32, "SetForegroundWindow", W.BOOL, W.HWND)
BringWindowToTop = _proto(user32, "BringWindowToTop", W.BOOL, W.HWND)
ShowWindow = _proto(user32, "ShowWindow", W.BOOL, W.HWND, ctypes.c_int)
AttachThreadInput = _proto(user32, "AttachThreadInput", W.BOOL, W.DWORD, W.DWORD, W.BOOL)
WindowFromPoint = _proto(user32, "WindowFromPoint", W.HWND, W.POINT)
GetDlgCtrlID = _proto(user32, "GetDlgCtrlID", ctypes.c_int, W.HWND)
# Read-only queries of other programs' controls (WM_GETTEXT), with a timeout so a hung program cannot stall us.
SendMessageTimeoutW = _proto(user32, "SendMessageTimeoutW", W.LPARAM, W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT,
                             W.UINT, ctypes.POINTER(ctypes.c_size_t))

# --- gdi32 ----------------------------------------------------------------------------
CreateCompatibleDC = _proto(gdi32, "CreateCompatibleDC", W.HDC, W.HDC)
DeleteDC = _proto(gdi32, "DeleteDC", W.BOOL, W.HDC)
CreateDIBSection = _proto(gdi32, "CreateDIBSection", HBITMAP, W.HDC, ctypes.POINTER(BITMAPINFO), W.UINT,
                          ctypes.POINTER(ctypes.c_void_p), W.HANDLE, W.DWORD)
SelectObject = _proto(gdi32, "SelectObject", HGDIOBJ, W.HDC, HGDIOBJ)
DeleteObject = _proto(gdi32, "DeleteObject", W.BOOL, HGDIOBJ)
BitBlt = _proto(gdi32, "BitBlt", W.BOOL, W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                W.HDC, ctypes.c_int, ctypes.c_int, W.DWORD)
StretchBlt = _proto(gdi32, "StretchBlt", W.BOOL, W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ctypes.c_int, W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.DWORD)
SetStretchBltMode = _proto(gdi32, "SetStretchBltMode", ctypes.c_int, W.HDC, ctypes.c_int)
SetBrushOrgEx = _proto(gdi32, "SetBrushOrgEx", W.BOOL, W.HDC, ctypes.c_int, ctypes.c_int,
                       ctypes.POINTER(W.POINT))
GdiFlush = _proto(gdi32, "GdiFlush", W.BOOL)

# --- kernel32 -------------------------------------------------------------------------
GetCurrentThreadId = _proto(kernel32, "GetCurrentThreadId", W.DWORD)
GetTickCount = _proto(kernel32, "GetTickCount", W.DWORD)
OpenProcess = _proto(kernel32, "OpenProcess", W.HANDLE, W.DWORD, W.BOOL, W.DWORD)
CloseHandle = _proto(kernel32, "CloseHandle", W.BOOL, W.HANDLE)
QueryFullProcessImageNameW = _proto(kernel32, "QueryFullProcessImageNameW", W.BOOL, W.HANDLE, W.DWORD,
                                    W.LPWSTR, ctypes.POINTER(W.DWORD))
CreateToolhelp32Snapshot = _proto(kernel32, "CreateToolhelp32Snapshot", W.HANDLE, W.DWORD, W.DWORD)
Process32FirstW = _proto(kernel32, "Process32FirstW", W.BOOL, W.HANDLE, ctypes.POINTER(PROCESSENTRY32W))
Process32NextW = _proto(kernel32, "Process32NextW", W.BOOL, W.HANDLE, ctypes.POINTER(PROCESSENTRY32W))

# --- ntdll (optional): a process's command line (ProcessCommandLineInformation, Windows 8.1+) ---------------
NtQueryInformationProcess = None
try:
    ntdll = ctypes.WinDLL("ntdll")
    NtQueryInformationProcess = _proto(ntdll, "NtQueryInformationProcess", ctypes.c_long, W.HANDLE, W.ULONG,
                                       ctypes.c_void_p, W.ULONG, ctypes.POINTER(W.ULONG))
except (OSError, AttributeError):  # pragma: no cover
    pass


class UNICODE_STRING(ctypes.Structure):
    _fields_ = [("Length", W.USHORT), ("MaximumLength", W.USHORT), ("Buffer", ctypes.c_void_p)]


# --- shcore / dwmapi (optional) -------------------------------------------------------
SetProcessDpiAwareness = GetDpiForMonitor = None
if shcore is not None:
    SetProcessDpiAwareness = _proto(shcore, "SetProcessDpiAwareness", ctypes.c_long, ctypes.c_int)
    GetDpiForMonitor = _proto(shcore, "GetDpiForMonitor", ctypes.c_long, HMONITOR, ctypes.c_int,
                              ctypes.POINTER(W.UINT), ctypes.POINTER(W.UINT))
DwmGetWindowAttribute = None
if dwmapi is not None:
    DwmGetWindowAttribute = _proto(dwmapi, "DwmGetWindowAttribute", ctypes.c_long, W.HWND, W.DWORD,
                                   ctypes.c_void_p, W.DWORD)

# --- constants ------------------------------------------------------------------------
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
MONITORINFOF_PRIMARY = 1
MDT_EFFECTIVE_DPI = 0
DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
PROCESS_PER_MONITOR_DPI_AWARE = 2
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
HALFTONE = 4
BI_RGB = 0
DIB_RGB_COLORS = 0
CURSOR_SHOWING = 1
DI_NORMAL = 3
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
LWA_ALPHA = 0x2
MONITOR_DEFAULTTONULL = 0
WS_EX_APPWINDOW = 0x00040000
GA_PARENT = 1
GA_ROOT = 2
GA_ROOTOWNER = 3
GW_OWNER = 4
SW_RESTORE = 9
DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TH32CS_SNAPPROCESS = 0x00000002
INVALID_HANDLE_VALUE = W.HANDLE(-1).value
MAPVK_VK_TO_VSC = 0
ERROR_ACCESS_DENIED = 5
WM_GETTEXT = 0x000D
SMTO_BLOCK = 0x0001
SMTO_ABORTIFHUNG = 0x0002
PROCESS_COMMAND_LINE_INFORMATION = 60
STATUS_INFO_LENGTH_MISMATCH = -1073741820  # 0xC0000004 as a signed NTSTATUS

_dpi_mode = None


def ensure_dpi_awareness() -> str:
    """Make this process per-monitor DPI aware (once) so all coordinates are physical pixels."""
    global _dpi_mode
    if _dpi_mode is not None:
        return _dpi_mode
    mode = "unaware"
    if SetProcessDpiAwarenessContext is not None:
        if SetProcessDpiAwarenessContext(W.HANDLE(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)):
            mode = "per-monitor-v2"
        elif ctypes.get_last_error() == ERROR_ACCESS_DENIED:
            mode = "already-set"  # set earlier by a manifest or another library
    if mode == "unaware" and SetProcessDpiAwareness is not None:
        if SetProcessDpiAwareness(PROCESS_PER_MONITOR_DPI_AWARE) == 0:
            mode = "per-monitor"
    if mode == "unaware" and SetProcessDPIAware():
        mode = "system"
    _dpi_mode = mode
    return mode


def last_error() -> int:
    return ctypes.get_last_error()
