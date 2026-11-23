"""Windows UI Automation through raw COM vtable calls (ctypes only - no comtypes, nothing to install).

Why ctypes COM and not a PowerShell helper with System.Windows.Automation: no process is started per query (a
PowerShell start costs 0.5-2 s and runs into execution policies, Constrained Language Mode and AppLocker; starting a
shell from the server would also sit oddly with the host rule that shells are off-limits); the result is the same
structured data without parsing a child's output; and the IUIAutomation interfaces have been stable (their vtable
layout is part of the published ABI) since Windows 7, so a stock Windows 10/11 - and Windows Sandbox - has them. The
fragile part of raw vtable calls is getting an index wrong, so every index below is the position of the method's
name in the interface's method list as declared in UIAutomationClient.h (tests check the lists), not a bare number.

What is read: per element only the cached properties ProcessId, Name, ControlType, AutomationId, ClassName,
BoundingRectangle, IsEnabled, HasKeyboardFocus, IsOffscreen and IsPassword - one cross-process call per expanded
element (``FindAllBuildCache`` on its children with a cache request). No pattern is ever requested: no Value, no
Text, no Invoke - this module cannot read a field's content or press anything.

Time bounds: each query runs on a worker thread (:class:`claude_arms.uia.Bounded`, a hard timeout, one stuck
worker at most); the walk stops by itself at its own deadline; and with ``IUIAutomation2`` (Windows 8+) the
connection and transaction timeouts of every call are set to at most 2 s, so a hung app usually lets go by itself.
"""

from __future__ import annotations

import ctypes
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


def vindex(methods: List[str], name: str) -> int:
    return methods.index(name)


CLSID_CUIAUTOMATION8 = "{e22ad333-b25f-460c-83d0-0581107395c9}"  # Windows 8+: also IUIAutomation2..
CLSID_CUIAUTOMATION = "{ff48dba4-60ef-4201-aa87-54103eef594e}"
IID_IUIAUTOMATION = "{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"
IID_IUIAUTOMATION2 = "{34723aff-0c9d-49d0-9896-7ab52df8cd8a}"

# UIA_<X>PropertyId
PROP_BOUNDING_RECTANGLE, PROP_PROCESS_ID, PROP_CONTROL_TYPE, PROP_NAME = 30001, 30002, 30003, 30005
PROP_HAS_KEYBOARD_FOCUS, PROP_IS_ENABLED, PROP_AUTOMATION_ID, PROP_CLASS_NAME = 30008, 30010, 30011, 30012
PROP_IS_PASSWORD, PROP_IS_OFFSCREEN = 30019, 30022
CACHED_PROPERTIES = (PROP_PROCESS_ID, PROP_NAME, PROP_CONTROL_TYPE, PROP_AUTOMATION_ID, PROP_CLASS_NAME, PROP_BOUNDING_RECTANGLE,
                     PROP_IS_ENABLED, PROP_HAS_KEYBOARD_FOCUS, PROP_IS_OFFSCREEN, PROP_IS_PASSWORD)
TREESCOPE_CHILDREN = 2
CLSCTX_INPROC_SERVER = 1
COINIT_MULTITHREADED = 0
RPC_E_CHANGED_MODE = -2147417850  # 0x80010106
MAX_BSTR = 4096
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


def read_element(el: int) -> Dict:
    """The raw properties of an element from its cache (:func:`claude_arms.uia.element_record` turns them into a
    record; ``pid`` is only for the foreign-subtree check of the walk). Never a value or text pattern."""
    ct = ctypes.c_int()
    hr = vcall(el, vindex(_E, "get_CachedControlType"), (ctypes.POINTER(ctypes.c_int),), ctypes.byref(ct))
    r = W.RECT()
    rect_ok = vcall(el, vindex(_E, "get_CachedBoundingRectangle"), (ctypes.POINTER(W.RECT),), ctypes.byref(r)) >= 0
    password = _cached_bool(el, "IsPassword")
    return {"pid": _cached_int(el, "ProcessId"), "control_type": int(ct.value) if hr >= 0 else None,
            # a password field's name is not even read (element_record replaces it anyway)
            "name": "" if password else _cached_bstr(el, "Name"),
            "automation_id": _cached_bstr(el, "AutomationId"), "class": _cached_bstr(el, "ClassName"),
            "ltrb": (r.left, r.top, r.right, r.bottom) if rect_ok else None,
            "enabled": _cached_bool(el, "IsEnabled"), "focused": _cached_bool(el, "HasKeyboardFocus"),
            "offscreen": _cached_bool(el, "IsOffscreen"), "password": password is True}


def _children(el: int, condition: int, cache: int) -> List[int]:
    """The control-view children of ``el`` with their properties cached (one cross-process call)."""
    arr = _out_ptr(el, _E, "FindAllBuildCache", TREESCOPE_CHILDREN, condition, cache,
                   argtypes=(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p))
    if not arr:
        return []
    out: List[int] = []
    try:
        n = ctypes.c_int()
        _check(vcall(arr, vindex(IUIAUTOMATIONELEMENTARRAY, "get_Length"), (ctypes.POINTER(ctypes.c_int),),
                     ctypes.byref(n)), "get_Length")
        for i in range(max(0, min(n.value, uia.MAX_VISIT))):
            p = ctypes.c_void_p()
            if vcall(arr, vindex(IUIAUTOMATIONELEMENTARRAY, "GetElement"),
                     (ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)), i, ctypes.byref(p)) >= 0 and p.value:
                out.append(p.value)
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


def query_window(hwnd: int, query: Dict, root_pid: int = 0) -> Dict:
    """Walk the control view below the top-level window ``hwnd`` (on the calling thread; COM is initialised here).
    Subtrees of other processes than ``root_pid`` (owned windows of another process, which UI Automation lists as
    children of their owner) are skipped (:func:`claude_arms.uia.make_foreign`). Returns
    :func:`claude_arms.uia.walk`'s result."""
    foreign = uia.make_foreign(root_pid)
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
        node, root = root, 0  # released by the walk
        return uia.walk(node, lambda el: _children(el, condition, cache), read_element, query, deadline,
                        release=release, foreign=foreign)
    finally:
        for p in (root, condition, cache, auto):
            release(p)
        if hr_init >= 0:  # S_OK / S_FALSE; not after RPC_E_CHANGED_MODE
            _CoUninitialize()


_RUNNER = uia.Bounded()  # one per process: a stuck worker blocks queries from every backend instance


def run_query(hwnd: int, query: Dict, root_pid: int = 0) -> Dict:
    """:func:`query_window` on a worker thread with the query's hard timeout (:class:`claude_arms.uia.Bounded`)."""
    return _RUNNER.run(lambda: query_window(hwnd, query, root_pid), query["timeout"])
