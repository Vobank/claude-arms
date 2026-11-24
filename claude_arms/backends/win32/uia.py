"""Windows UI Automation through raw COM vtable calls (ctypes only - no comtypes, nothing to install).

Why ctypes COM and not a PowerShell helper with System.Windows.Automation: no process is started per query (a
PowerShell start costs 0.5-2 s and runs into execution policies, Constrained Language Mode and AppLocker; starting a
shell from the server would also sit oddly with the host rule that shells are off-limits); the result is the same
structured data without parsing a child's output; and the IUIAutomation interfaces have been stable (their vtable
layout is part of the published ABI) since Windows 7, so a stock Windows 10/11 - and Windows Sandbox - has them. The
fragile part of raw vtable calls is getting an index wrong, so every index below is the position of the method's
name in the interface's method list as declared in UIAutomationClient.h (tests check the lists), not a bare number.

What is read: per element only the cached properties ProcessId, Name, ControlType, AutomationId, ClassName,
BoundingRectangle, IsEnabled, HasKeyboardFocus, IsOffscreen, IsPassword and RuntimeId (the element's identity, a
SAFEARRAY of ints, read from the cache with GetCachedPropertyValue and freed with VariantClear) and
NativeWindowHandle (the window an element lives in, so that a click can check what is at the point) - one cross-process
call per expanded element (``FindAllBuildCache`` on its children with a cache request). No pattern is ever requested: no Value, no
Text, no Invoke - this module cannot read a field's content or press anything.

Time bounds: each query runs on a worker thread (:class:`claude_arms.uia.Bounded`, a hard timeout, one stuck
worker at most); the walk stops by itself at its own deadline; and with ``IUIAutomation2`` (Windows 8+) the
connection and transaction timeouts of every call are set to at most 2 s, so a hung app usually lets go by itself.
"""

from __future__ import annotations

import ctypes
import os
import time
import uuid
from ctypes import wintypes as W
from typing import Any, Dict, List, Optional

from ..base import BackendError
from ... import uia

# --- method lists (UIAutomationClient.h, in vtable order) -------------------------------------------------------
_IUNKNOWN = ["QueryInterface", "AddRef", "Release"]
IUIAUTOMATION = _IUNKNOWN + [
    "CompareElements", "CompareRuntimeIds", "GetRootElement", "ElementFromHandle", "ElementFromPoint",
    "GetFocusedElement", "GetRootElementBuildCache", "ElementFromHandleBuildCache", "ElementFromPointBuildCache",
    "GetFocusedElementBuildCache", "CreateTreeWalker", "get_ControlViewWalker", "get_ContentViewWalker",
    "get_RawViewWalker", "get_RawViewCondition", "get_ControlViewCondition", "get_ContentViewCondition",
    "CreateCacheRequest", "CreateTrueCondition", "CreateFalseCondition", "CreatePropertyCondition",
    "CreatePropertyConditionEx", "CreateAndCondition", "CreateAndConditionFromArray",
    "CreateAndConditionFromNativeArray", "CreateOrCondition", "CreateOrConditionFromArray",
    "CreateOrConditionFromNativeArray", "CreateNotCondition", "AddAutomationEventHandler",
    "RemoveAutomationEventHandler", "AddPropertyChangedEventHandlerNativeArray", "AddPropertyChangedEventHandler",
    "RemovePropertyChangedEventHandler", "AddStructureChangedEventHandler", "RemoveStructureChangedEventHandler",
    "AddFocusChangedEventHandler", "RemoveFocusChangedEventHandler", "RemoveAllEventHandlers",
    "IntNativeArrayToSafeArray", "IntSafeArrayToNativeArray", "RectToVariant", "VariantToRect",
    "SafeArrayToRectNativeArray", "CreateProxyFactoryEntry", "get_ProxyFactoryMapping",
    "GetPropertyProgrammaticName", "GetPatternProgrammaticName", "PollForPotentialSupportedPatterns",
    "PollForPotentialSupportedProperties", "CheckNotSupported", "get_ReservedNotSupportedValue",
    "get_ReservedMixedAttributeValue", "ElementFromIAccessible", "ElementFromIAccessibleBuildCache",
]
IUIAUTOMATION2 = IUIAUTOMATION + [
    "get_AutoSetFocus", "put_AutoSetFocus", "get_ConnectionTimeout", "put_ConnectionTimeout",
    "get_TransactionTimeout", "put_TransactionTimeout",
]
_ELEMENT_PROPS = [
    "ProcessId", "ControlType", "LocalizedControlType", "Name", "AcceleratorKey", "AccessKey", "HasKeyboardFocus",
    "IsKeyboardFocusable", "IsEnabled", "AutomationId", "ClassName", "HelpText", "Culture", "IsControlElement",
    "IsContentElement", "IsPassword", "NativeWindowHandle", "ItemType", "IsOffscreen", "Orientation", "FrameworkId",
    "IsRequiredForForm", "ItemStatus", "BoundingRectangle", "LabeledBy", "AriaRole", "AriaProperties",
    "IsDataValidForForm", "ControllerFor", "DescribedBy", "FlowsTo", "ProviderDescription",
]
IUIAUTOMATIONELEMENT = _IUNKNOWN + [
    "SetFocus", "GetRuntimeId", "FindFirst", "FindAll", "FindFirstBuildCache", "FindAllBuildCache",
    "BuildUpdatedCache", "GetCurrentPropertyValue", "GetCurrentPropertyValueEx", "GetCachedPropertyValue",
    "GetCachedPropertyValueEx", "GetCurrentPatternAs", "GetCachedPatternAs", "GetCurrentPattern", "GetCachedPattern",
    "GetCachedParent", "GetCachedChildren",
] + ["get_Current" + p for p in _ELEMENT_PROPS] + ["get_Cached" + p for p in _ELEMENT_PROPS]
IUIAUTOMATIONCACHEREQUEST = _IUNKNOWN + [
    "AddProperty", "AddPattern", "Clone", "get_TreeScope", "put_TreeScope", "get_TreeFilter", "put_TreeFilter",
    "get_AutomationElementMode", "put_AutomationElementMode",
]
IUIAUTOMATIONELEMENTARRAY = _IUNKNOWN + ["get_Length", "GetElement"]
IUIAUTOMATIONTREEWALKER = _IUNKNOWN + [
    "GetParentElement", "GetFirstChildElement", "GetLastChildElement", "GetNextSiblingElement",
    "GetPreviousSiblingElement", "NormalizeElement", "GetParentElementBuildCache", "GetFirstChildElementBuildCache",
    "GetLastChildElementBuildCache", "GetNextSiblingElementBuildCache", "GetPreviousSiblingElementBuildCache",
    "NormalizeElementBuildCache", "get_Condition",
]


def vindex(methods: List[str], name: str) -> int:
    return methods.index(name)


CLSID_CUIAUTOMATION8 = "{e22ad333-b25f-460c-83d0-0581107395c9}"  # Windows 8+: also IUIAutomation2..
CLSID_CUIAUTOMATION = "{ff48dba4-60ef-4201-aa87-54103eef594e}"
IID_IUIAUTOMATION = "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"
IID_IUIAUTOMATION2 = "{34723aff-0c9d-49d0-9896-7ab52df8cd8a}"

# UIA_<X>PropertyId
PROP_RUNTIME_ID = 30000
PROP_BOUNDING_RECTANGLE, PROP_PROCESS_ID, PROP_CONTROL_TYPE, PROP_NAME = 30001, 30002, 30003, 30005
PROP_HAS_KEYBOARD_FOCUS, PROP_IS_ENABLED, PROP_AUTOMATION_ID, PROP_CLASS_NAME = 30008, 30010, 30011, 30012
PROP_IS_PASSWORD, PROP_NATIVE_WINDOW_HANDLE, PROP_IS_OFFSCREEN = 30019, 30020, 30022
CACHED_PROPERTIES = (PROP_RUNTIME_ID, PROP_PROCESS_ID, PROP_NAME, PROP_CONTROL_TYPE, PROP_AUTOMATION_ID,
                     PROP_CLASS_NAME, PROP_BOUNDING_RECTANGLE, PROP_IS_ENABLED, PROP_HAS_KEYBOARD_FOCUS,
                     PROP_IS_OFFSCREEN, PROP_IS_PASSWORD, PROP_NATIVE_WINDOW_HANDLE)
TREESCOPE_CHILDREN = 2
CLSCTX_INPROC_SERVER = 1
COINIT_MULTITHREADED = 0
RPC_E_CHANGED_MODE = -2147417850  # 0x80010106
MAX_BSTR = 4096
VT_I4, VT_ARRAY = 3, 0x2000
MAX_RUNTIME_ID = 16
CALL_TIMEOUT_MS = 2000


class GUID(ctypes.Structure):
    _fields_ = [("Data1", W.DWORD), ("Data2", W.WORD), ("Data3", W.WORD), ("Data4", ctypes.c_ubyte * 8)]


def guid(text: str) -> GUID:
    """A GUID structure from its "{...}" text (the in-memory layout is the little-endian form)."""
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


_ole32 = ctypes.WinDLL("ole32")
_oleaut32 = ctypes.WinDLL("oleaut32")
_CoInitializeEx = _ole32.CoInitializeEx
_CoInitializeEx.restype, _CoInitializeEx.argtypes = ctypes.c_long, [ctypes.c_void_p, W.DWORD]
_CoUninitialize = _ole32.CoUninitialize
_CoUninitialize.restype, _CoUninitialize.argtypes = None, []
_CoCreateInstance = _ole32.CoCreateInstance
_CoCreateInstance.restype = ctypes.c_long
_CoCreateInstance.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, W.DWORD, ctypes.POINTER(GUID),
                              ctypes.POINTER(ctypes.c_void_p)]
SysStringLen = _oleaut32.SysStringLen
SysStringLen.restype, SysStringLen.argtypes = W.UINT, [ctypes.c_void_p]
SysFreeString = _oleaut32.SysFreeString
SysFreeString.restype, SysFreeString.argtypes = None, [ctypes.c_void_p]


class VARIANT(ctypes.Structure):
    """vt + 3 reserved words, then the union (two pointers wide, as for VT_RECORD): 16 bytes on x86, 24 on x64."""
    _fields_ = [("vt", W.WORD), ("r1", W.WORD), ("r2", W.WORD), ("r3", W.WORD), ("data", ctypes.c_void_p * 2)]


VariantClear = _oleaut32.VariantClear
VariantClear.restype, VariantClear.argtypes = ctypes.c_long, [ctypes.POINTER(VARIANT)]
SafeArrayGetDim = _oleaut32.SafeArrayGetDim
SafeArrayGetDim.restype, SafeArrayGetDim.argtypes = W.UINT, [ctypes.c_void_p]
SafeArrayGetVartype = _oleaut32.SafeArrayGetVartype
SafeArrayGetVartype.restype = ctypes.c_long
SafeArrayGetVartype.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ushort)]
SafeArrayGetLBound = _oleaut32.SafeArrayGetLBound
SafeArrayGetLBound.restype = ctypes.c_long
SafeArrayGetLBound.argtypes = [ctypes.c_void_p, W.UINT, ctypes.POINTER(ctypes.c_long)]
SafeArrayGetUBound = _oleaut32.SafeArrayGetUBound
SafeArrayGetUBound.restype = ctypes.c_long
SafeArrayGetUBound.argtypes = [ctypes.c_void_p, W.UINT, ctypes.POINTER(ctypes.c_long)]
SafeArrayDestroy = _oleaut32.SafeArrayDestroy
SafeArrayDestroy.restype, SafeArrayDestroy.argtypes = ctypes.c_long, [ctypes.c_void_p]
SafeArrayGetElement = _oleaut32.SafeArrayGetElement
SafeArrayGetElement.restype = ctypes.c_long
SafeArrayGetElement.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_long), ctypes.c_void_p]

_PROTOS: Dict[tuple, Any] = {}


def vcall(ptr: int, index: int, argtypes: tuple, *args) -> int:
    """Call method ``index`` of the COM interface at ``ptr`` (``this`` first); its HRESULT as a signed int."""
    if not ptr:
        raise BackendError("UI Automation: call on a null interface")
    proto = _PROTOS.get(argtypes)
    if proto is None:
        proto = _PROTOS[argtypes] = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)
    vtbl = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0]
    fn = proto(ctypes.cast(vtbl, ctypes.POINTER(ctypes.c_void_p))[index])
    return fn(ptr, *args)


def release(ptr: Optional[int]) -> None:
    if ptr:
        ctypes.WINFUNCTYPE(W.ULONG, ctypes.c_void_p)(
            ctypes.cast(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))[2])(ptr)


def _check(hr: int, what: str) -> None:
    if hr < 0:
        raise BackendError("UI Automation: %s failed (HRESULT 0x%08X)" % (what, hr & 0xFFFFFFFF))


def _out_ptr(ptr: int, methods: List[str], name: str, *args, argtypes: tuple = ()) -> int:
    out = ctypes.c_void_p()
    _check(vcall(ptr, vindex(methods, name), argtypes + (ctypes.POINTER(ctypes.c_void_p),), *args,
                 ctypes.byref(out)), name)
    return out.value or 0


def read_bstr(p: Optional[int]) -> str:
    """The text of a BSTR (at most :data:`MAX_BSTR` characters), freed afterwards."""
    if not p:
        return ""
    try:
        n = min(int(SysStringLen(p)), MAX_BSTR)
        return ctypes.wstring_at(p, n) if n > 0 else ""
    finally:
        SysFreeString(p)


_E = IUIAUTOMATIONELEMENT


def _cached_bstr(el: int, prop: str) -> str:
    out = ctypes.c_void_p()
    hr = vcall(el, vindex(_E, "get_Cached" + prop), (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(out))
    return read_bstr(out.value) if hr >= 0 else ""


def _cached_bool(el: int, prop: str) -> Optional[bool]:
    out = W.BOOL()
    hr = vcall(el, vindex(_E, "get_Cached" + prop), (ctypes.POINTER(W.BOOL),), ctypes.byref(out))
    return bool(out.value) if hr >= 0 else None


def _cached_int(el: int, prop: str) -> Optional[int]:
    out = ctypes.c_int()
    hr = vcall(el, vindex(_E, "get_Cached" + prop), (ctypes.POINTER(ctypes.c_int),), ctypes.byref(out))
    return int(out.value) if hr >= 0 else None


def _cached_hwnd(el: int) -> int:
    """The element's own window handle (UIA_NativeWindowHandlePropertyId; 0 for elements that are not a window)."""
    out = ctypes.c_void_p()
    hr = vcall(el, vindex(_E, "get_CachedNativeWindowHandle"), (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(out))
    return int(out.value or 0) if hr >= 0 else 0


def _safearray_ints(psa: int) -> Optional[List[int]]:
    """The ints of a one-dimensional SAFEARRAY of 32-bit ints (1..MAX_RUNTIME_ID of them); the array stays the caller's.
    Fails closed (None) for any other element type."""
    lo, hi = ctypes.c_long(), ctypes.c_long()
    vt = ctypes.c_ushort()
    if (SafeArrayGetDim(psa) != 1
            or SafeArrayGetVartype(psa, ctypes.byref(vt)) < 0 or vt.value != VT_I4
            or SafeArrayGetLBound(psa, 1, ctypes.byref(lo)) < 0
            or SafeArrayGetUBound(psa, 1, ctypes.byref(hi)) < 0):
        return None
    n = hi.value - lo.value + 1
    if not 0 < n <= MAX_RUNTIME_ID:
        return None
    out: List[int] = []
    for i in range(lo.value, hi.value + 1):
        v = ctypes.c_int()
        if SafeArrayGetElement(psa, ctypes.byref(ctypes.c_long(i)), ctypes.byref(v)) < 0:
            return None
        out.append(int(v.value))
    return out


def _cached_runtime_id(el: int) -> Optional[List[int]]:
    """The element's RuntimeId (UIA_RuntimeIdPropertyId) from its cache: a SAFEARRAY of ints in a VARIANT, copied out
    and then freed (VariantClear destroys the array). None if it is not available or not of that shape."""
    var = VARIANT()
    hr = vcall(el, vindex(_E, "GetCachedPropertyValue"), (ctypes.c_int, ctypes.POINTER(VARIANT)), PROP_RUNTIME_ID,
               ctypes.byref(var))
    if hr < 0:
        return None
    try:
        if var.vt != VT_ARRAY | VT_I4 or not var.data[0]:
            return None
        return _safearray_ints(var.data[0])
    finally:
        VariantClear(ctypes.byref(var))


def read_element(el: int, no_pids: bool = False) -> Dict:
    """The raw properties of an element from its cache (:func:`claude_arms.uia.element_record` turns them into a
    record; ``pid`` is only for the foreign-subtree check of the walk). Never a value or text pattern. ``no_pids``:
    UI Automation reports no process ids in this session (Windows Sandbox) - an element with a window of its own then
    gets that window's process from Win32."""
    ct = ctypes.c_int()
    hr = vcall(el, vindex(_E, "get_CachedControlType"), (ctypes.POINTER(ctypes.c_int),), ctypes.byref(ct))
    r = W.RECT()
    rect_ok = vcall(el, vindex(_E, "get_CachedBoundingRectangle"), (ctypes.POINTER(W.RECT),), ctypes.byref(r)) >= 0
    password = _cached_bool(el, "IsPassword")
    native = _cached_hwnd(el)
    from . import windows
    pid = _cached_int(el, "ProcessId")
    if no_pids and not (isinstance(pid, int) and pid > 0) and uia.valid_hwnd(native):
        # An element with its own window belongs to that window's process (0 if the window is gone: foreign); one
        # without gets its parent's in the walk (claude_arms.uia.inherit_pid).
        pid = windows.window_pid(native)
    return {"pid": pid, "runtime_id": _cached_runtime_id(el),
            "control_type": int(ct.value) if hr >= 0 else None,
            # the element's own window, and the top-level window it lives in (click_element: what is at the point)
            "native_hwnd": native, "hwnd": windows.root_of(native) if native else 0,
            # a password field's name is not even read (element_record replaces it anyway)
            "name": "" if password else _cached_bstr(el, "Name"),
            "automation_id": _cached_bstr(el, "AutomationId"), "class": _cached_bstr(el, "ClassName"),
            "ltrb": (r.left, r.top, r.right, r.bottom) if rect_ok else None,
            "enabled": _cached_bool(el, "IsEnabled"), "focused": _cached_bool(el, "HasKeyboardFocus"),
            "offscreen": _cached_bool(el, "IsOffscreen"), "password": password is True}


def _children(el: int, condition: int, cache: int, stats: Optional[Dict] = None) -> List[int]:
    """The control-view children of ``el`` with their properties cached (one cross-process call). A child that
    cannot be fetched from the array (or an array longer than the cap) is counted in ``stats["errors"]``: the
    listing is then partial and says so."""
    if stats is None:
        stats = {"errors": 0}
    arr = _out_ptr(el, _E, "FindAllBuildCache", TREESCOPE_CHILDREN, condition, cache,
                   argtypes=(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p))
    if not arr:
        return []
    out: List[int] = []
    try:
        n = ctypes.c_int()
        _check(vcall(arr, vindex(IUIAUTOMATIONELEMENTARRAY, "get_Length"), (ctypes.POINTER(ctypes.c_int),),
                     ctypes.byref(n)), "get_Length")
        if n.value > uia.MAX_VISIT:
            stats["errors"] += 1
        for i in range(max(0, min(n.value, uia.MAX_VISIT))):
            p = ctypes.c_void_p()
            if vcall(arr, vindex(IUIAUTOMATIONELEMENTARRAY, "GetElement"),
                     (ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)), i, ctypes.byref(p)) >= 0 and p.value:
                out.append(p.value)
            else:
                stats["errors"] += 1
    except BaseException:
        for p in out:
            release(p)
        raise
    finally:
        release(arr)
    return out


def _create_automation(timeout_ms: int) -> int:
    """An IUIAutomation (CUIAutomation8 if available, else CUIAutomation), with the IUIAutomation2 call timeouts set."""
    out = ctypes.c_void_p()
    iid = guid(IID_IUIAUTOMATION)
    hr = -1
    for clsid in (CLSID_CUIAUTOMATION8, CLSID_CUIAUTOMATION):
        hr = _CoCreateInstance(ctypes.byref(guid(clsid)), None, CLSCTX_INPROC_SERVER, ctypes.byref(iid),
                               ctypes.byref(out))
        if hr >= 0 and out.value:
            break
    _check(hr, "creating the UI Automation client")
    auto = out.value
    v2 = ctypes.c_void_p()
    if vcall(auto, 0, (ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)), ctypes.byref(guid(IID_IUIAUTOMATION2)),
             ctypes.byref(v2)) >= 0 and v2.value:
        try:
            ms = max(200, min(CALL_TIMEOUT_MS, timeout_ms))
            vcall(v2.value, vindex(IUIAUTOMATION2, "put_ConnectionTimeout"), (W.DWORD,), ms)
            vcall(v2.value, vindex(IUIAUTOMATION2, "put_TransactionTimeout"), (W.DWORD,), ms)
        finally:
            release(v2.value)
    return auto


def query_window(hwnd: int, query: Dict, root_pid: int = 0, root_process: str = "") -> Dict:
    """Walk the control view below the top-level window ``hwnd`` (on the calling thread; COM is initialised here).
    Subtrees of other processes than ``root_pid`` (owned windows of another process, which UI Automation lists as
    children of their owner) are skipped (:func:`claude_arms.uia.make_foreign`). Returns
    :func:`claude_arms.uia.walk`'s result. For a UWP frame (ApplicationFrameHost.exe) the one hosted app process
    below it is accepted as well, if its CoreWindow is a child of this frame and passes the window check with its
    real class and title (:func:`claude_arms.uia.make_foreign`); ``res["hosted"]`` lists what was adopted."""
    from . import windows
    foreign = uia.make_foreign(root_pid, root_process, uia.hosted_app_check(
        windows.process_name_now, bool(query.get("on_screen_only")), os.getpid(),
        lambda h: windows.hosted_hwnd_info(h, hwnd)))
    stats = {"errors": 0}
    start = time.monotonic()
    deadline = start + query["timeout"] * uia.COOPERATIVE_SHARE
    hr_init = _CoInitializeEx(None, COINIT_MULTITHREADED)
    auto = cache = condition = root = 0
    try:
        auto = _create_automation(int(query["timeout"] * 1000))
        cache = _out_ptr(auto, IUIAUTOMATION, "CreateCacheRequest")
        for prop in CACHED_PROPERTIES:
            _check(vcall(cache, vindex(IUIAUTOMATIONCACHEREQUEST, "AddProperty"), (ctypes.c_int,), prop),
                   "AddProperty")
        condition = _out_ptr(auto, IUIAUTOMATION, "get_ControlViewCondition")
        root = _out_ptr(auto, IUIAUTOMATION, "ElementFromHandleBuildCache", hwnd, cache,
                        argtypes=(W.HWND, ctypes.c_void_p))
        if not root:
            raise BackendError("UI Automation has no element for that window (it may have closed)")
        # No-pid mode only when UI Automation reports process 0 for the window itself (Windows Sandbox: every
        # ProcessId is 0, read successfully) and never on the host (on_screen_only): a failed read (None) or the
        # host keeps every element without a process foreign, as before.
        root_uia_pid = _cached_int(root, "ProcessId")
        no_pids = root_uia_pid == 0 and not isinstance(root_uia_pid, bool) and not query.get("on_screen_only")
        node, root = root, 0  # released by the walk
        res = uia.walk(node, lambda el: _children(el, condition, cache, stats),
                       (lambda el: read_element(el, True)) if no_pids else read_element, query, deadline,
                       release=release, foreign=foreign, root_hwnd=hwnd, inherit_from=root_pid if no_pids else 0)
        res["hosted"] = [list(a) for a in foreign.adopted]  # [pid, hwnd]: the backend re-checks them after the read
        if stats["errors"]:  # children that could not be fetched were skipped silently: the result is partial
            res["errors"] += stats["errors"]
            if "errors" not in res["truncated"]:
                res["truncated"].append("errors")
        return res
    finally:
        for p in (root, condition, cache, auto):
            release(p)
        if hr_init >= 0:  # S_OK / S_FALSE; not after RPC_E_CHANGED_MODE
            _CoUninitialize()


_RUNNER = uia.Bounded()  # one per process: a stuck worker blocks queries from every backend instance


def run_query(hwnd: int, query: Dict, root_pid: int = 0, root_process: str = "") -> Dict:
    """:func:`query_window` on a worker thread with the query's hard timeout (:class:`claude_arms.uia.Bounded`)."""
    return _RUNNER.run(lambda: query_window(hwnd, query, root_pid, root_process), query["timeout"])


MAX_POINT_DEPTH = 25  # how many parents are followed from the element at a point up to the element meant
POINT_TIMEOUT = 3.0


def _runtime_id_of(el: int) -> Optional[List[int]]:
    """The current RuntimeId of an element (IUIAutomationElement::GetRuntimeId: a SAFEARRAY* that is destroyed here)."""
    psa = ctypes.c_void_p()
    if vcall(el, vindex(_E, "GetRuntimeId"), (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(psa)) < 0 or not psa.value:
        return None
    try:
        return _safearray_ints(psa.value)
    finally:
        SafeArrayDestroy(psa.value)


def _masked(ids: Optional[List[int]]) -> Optional[tuple]:
    return tuple(v & 0xFFFFFFFF for v in ids) if ids else None


PASSIVE_TYPES = (50020, 50006)  # Text, Image


def _control_type_of(el: int) -> int:
    """The current ControlType of an element (0 when it cannot be read: not passive, so the check refuses)."""
    ct = ctypes.c_int()
    if vcall(el, vindex(_E, "get_CurrentControlType"), (ctypes.POINTER(ctypes.c_int),), ctypes.byref(ct)) < 0:
        return 0
    return int(ct.value)


def _current_bstr(el: int, prop: str) -> str:
    """A CURRENT string property (``Name``, ``AutomationId``, ``ClassName``) of a live element; the BSTR is freed."""
    out = ctypes.c_void_p()
    hr = vcall(el, vindex(_E, "get_Current" + prop), (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(out))
    return read_bstr(out.value) if hr >= 0 else ""


def _current_is_password(el: int) -> bool:
    out = W.BOOL()
    return vcall(el, vindex(_E, "get_CurrentIsPassword"), (ctypes.POINTER(W.BOOL),), ctypes.byref(out)) >= 0         and bool(out.value)


def _identity_id(el: int, base: str) -> str:
    """The element id the walk would give ``el`` now (:func:`claude_arms.uia.element_id` over the CURRENT control
    type, automation id, name and class, read like :func:`read_element` reads them); ``base`` is the runtime id text."""
    password = _current_is_password(el)
    ct = _control_type_of(el)
    return uia.element_id(base, uia.control_type_name(ct) if ct else "Unknown", _current_bstr(el, "AutomationId"),
                          uia.PASSWORD_NAME if password else _current_bstr(el, "Name"), _current_bstr(el, "ClassName"))


def point_matches_on_thread(x: int, y: int, runtime_id: List[int], timeout: float, exact: bool = False,
                            element_id: Optional[str] = None) -> bool:
    """Whether the element UI Automation finds at the screen point (x, y) (IUIAutomation::ElementFromPoint) IS the
    element with ``runtime_id`` or a descendant of it (its parents, by the control-view walker, are followed at most
    :data:`MAX_POINT_DEPTH` times) - but only when the hit element and every one between it and the target is passive
    (Text / Image); with ``exact`` only the element itself counts. Runs on the calling thread (COM
    initialised here); every COM pointer is released.
    ``element_id`` (the id the walk gave): when the RuntimeId of the element at the point (or of an ancestor) matches,
    that element's CURRENT type, automation id, name and class must still hash to the same id - a positional legacy
    RuntimeId (a list box item, a tab) can move to the neighbour after the walk, and the RuntimeId alone would
    accept it. A different identity is "no match" (the caller refuses).
    Any failure raises :class:`BackendError` - the caller refuses."""
    want = _masked(runtime_id)
    if not want:
        raise BackendError("UI Automation: no element identity to compare")
    hr_init = _CoInitializeEx(None, COINIT_MULTITHREADED)
    auto = walker = cur = 0
    try:
        auto = _create_automation(int(timeout * 1000))
        walker = _out_ptr(auto, IUIAUTOMATION, "get_ControlViewWalker")
        # ElementFromPoint(POINT pt, IUIAutomationElement **element): POINT is passed BY VALUE (on x64 an 8-byte
        # structure travels in one register; ctypes follows the platform's calling convention for a Structure).
        cur = _out_ptr(auto, IUIAUTOMATION, "ElementFromPoint", W.POINT(int(x), int(y)), argtypes=(W.POINT,))
        for _ in range(MAX_POINT_DEPTH + 1):
            if not cur:
                return False
            got = _masked(_runtime_id_of(cur))
            if got is None:
                raise BackendError("UI Automation: could not read the identity of the element at the point")
            if got == want:
                if element_id is None:
                    return True
                base = element_id.split("-", 1)[0]
                return _identity_id(cur, base) == element_id
            if exact or _control_type_of(cur) not in PASSIVE_TYPES:
                return False  # an interactive element (button, link, tab...) lies on the way down to the target
            child, cur = cur, 0  # released below, whatever GetParentElement does
            try:
                cur = _out_ptr(walker, IUIAUTOMATIONTREEWALKER, "GetParentElement", child,
                               argtypes=(ctypes.c_void_p,))
            finally:
                release(child)
        return False
    finally:
        for p in (cur, walker, auto):
            release(p)
        if hr_init >= 0:
            _CoUninitialize()


def run_point_check(x: int, y: int, runtime_id: List[int], timeout: float = POINT_TIMEOUT,
                    exact: bool = False, element_id: Optional[str] = None) -> bool:
    """:func:`point_matches_on_thread` on a worker thread with a hard timeout (the same runner as the walk)."""
    return bool(_RUNNER.run(lambda: point_matches_on_thread(x, y, runtime_id, timeout, exact, element_id), timeout))
