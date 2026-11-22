"""Real window layouts for the host shell rule tests.

The control trees of the common file dialogs were read on Windows 11 (build 26300) from real dialogs opened on a
private, never-shown desktop (GetSaveFileNameW / GetOpenFileNameW with OFN_EXPLORER; "old style" = the same with a
hook procedure, as programs with a custom template get it), listing EnumChildWindows order, class, control id and
parent of every control. The taskbar children were read from the real Shell_TrayWnd. Info dicts are what
``backends.win32.windows.window_info`` reports for them (checked in test_win32_window_info).
"""

from typing import Dict, List, Optional, Sequence, Tuple

# (depth, class, control id, text): depth 1 = a direct child of the dialog; EnumChildWindows order.
Node = Tuple[int, str, int, str]

_ADDRESS_AND_SEARCH: List[Node] = [
    (1, "WorkerW", 0, ""),
    (2, "ReBarWindow32", 40965, ""),
    (3, "TravelBand", 0, ""),
    (4, "ToolbarWindow32", 0, "Navigation buttons"),
    (3, "UpBand", 0, ""),
    (4, "ToolbarWindow32", 0, "Up band"),
    (3, "Address Band Root", 41477, ""),
    (4, "msctls_progress32", 0, ""),
    (5, "Breadcrumb Parent", 0, ""),
    # also id 1001: not the file name box. A known folder is shown by its name (a real Windows 11 Save dialog shows
    # "Address: Desktop", "Address: Documents", "Address: Downloads", the account name for the profile folder), an
    # ordinary folder by its path ("Address: C:\\Users\\u\\Documents\\sub")
    (6, "ToolbarWindow32", 1001, "Address: Documents"),
    (5, "ToolbarWindow32", 0, "Address band"),
    (3, "SeparatorBand", 0, ""),
    (3, "UniversalSearchBand", 0, ""),
    (4, "Search Box", 0, ""),
    (5, "SearchEditBoxWrapperClass", 0, ""),
    (6, "DirectUIHWND", 0, ""),
    (3, "SeparatorBand", 0, ""),
]

_VISTA_VIEW: List[Node] = [
    (3, "CtrlNotifySink", 0, ""),
    (4, "NamespaceTreeControl", 0, "Namespace Tree Control"),
    (5, "Static", 0, "Namespace Tree Control"),
    (5, "SysTreeView32", 100, "Navigation Pane"),
    (3, "CtrlNotifySink", 0, ""),
    (4, "SHELLDLL_DefView", 1121, "ShellView"),
    (5, "DirectUIHWND", 0, ""),
    (6, "CtrlNotifySink", 0, ""),
    (7, "ScrollBar", 0, ""),
    (6, "CtrlNotifySink", 0, ""),
    (7, "ScrollBar", 0, ""),
]

_VISTA_BOTTOM = [
    (1, "ScrollBar", -1, ""),
    (1, "Static", 1092, ""),
    (1, "Static", 1091, ""),
    (1, "Static", 1093, ""),
    (1, "ListBox", 1120, ""),
    (1, "Static", 1095, ""),
    (1, "Button", 1038, "&Help"),
]

# Vista-style Save As (IFileSaveDialog): the name box is Edit 1001 in a ComboBox with id 0; no 1148, no 1136.
VISTA_SAVE: List[Node] = (
    [(1, "DUIViewWndClassName", 0, ""),
     (2, "DirectUIHWND", 0, ""),
     (3, "FloatNotifySink", 0, ""),
     (4, "ComboBox", 0, "draft.txt"),
     (5, "Edit", 1001, "draft.txt")]
    + _VISTA_VIEW
    + [(3, "FloatNotifySink", 0, ""),
       (4, "Button", 0, ""),
       (3, "FloatNotifySink", 0, ""),
       (4, "ComboBox", 0, "Text"),
       (1, "ToolbarWindow32", 0, ""),
       (1, "Button", 1, "&Save"),
       (1, "Button", 2, "Cancel")]
    + _VISTA_BOTTOM + _ADDRESS_AND_SEARCH)

# Vista-style Open (IFileOpenDialog): ComboBoxEx32 / ComboBox / Edit, all id 1148; the file type box is 1136.
VISTA_OPEN: List[Node] = (
    [(1, "DUIViewWndClassName", 0, ""),
     (2, "DirectUIHWND", 0, "")]
    + _VISTA_VIEW[:5]
    + [(4, "Shell Preview Extension Host", 0, "Shell Preview Extension Host"),
       (3, "CtrlNotifySink", 0, "")]
    + _VISTA_VIEW[5:]
    + [(1, "Static", 1090, "File &name:"),
       (1, "ComboBoxEx32", 1148, "draft.txt"),
       (2, "ComboBox", 1148, ""),
       (3, "Edit", 1148, "draft.txt"),
       (1, "Static", 1089, "Files of &type:"),
       (1, "ComboBox", 1136, "Text"),
       (1, "Button", 1, "&Open"),
       (1, "Button", 2, "Cancel")]
    + _VISTA_BOTTOM + _ADDRESS_AND_SEARCH)


def _old_style(ok: str, type_label: str, look: str) -> List[Node]:
    return [(1, "Static", 1091, look),
            (1, "ComboBox", 1137, "Documents"),
            (1, "Static", 1088, ""),
            (1, "ToolbarWindow32", 1088, ""),
            (1, "ToolbarWindow32", 1184, ""),
            (1, "ListBox", 1120, ""),
            (1, "SHELLDLL_DefView", 1121, ""),
            (2, "SysListView32", 1, "FolderView"),
            (3, "SysHeader32", 0, ""),
            (1, "Static", 1090, "File &name:"),
            (1, "ComboBoxEx32", 1148, "draft.txt"),
            (2, "ComboBox", 1148, ""),
            (3, "Edit", 1148, "draft.txt"),
            (1, "Static", 1089, type_label),
            (1, "ComboBox", 1136, "Text"),
            (1, "Button", 1040, "Open as &read-only"),
            (1, "Button", 1, ok),
            (1, "Button", 2, "Cancel"),
            (1, "Button", 1038, "&Help"),
            (1, "#32770", 0, "")]


# Old-style (hooked / templated) dialogs: Save As and Open have the same controls; only the texts differ.
OLD_SAVE: List[Node] = _old_style("&Save", "Save as &type:", "Save &in:")
OLD_OPEN: List[Node] = _old_style("&Open", "Files of &type:", "Look &in:")


def parents(tree: Sequence[Node]) -> List[Optional[int]]:
    """Index of each node's parent (None: the dialog)."""
    out: List[Optional[int]] = []
    stack: List[int] = []
    for i, (depth, _, _, _) in enumerate(tree):
        del stack[depth - 1:]
        out.append(stack[-1] if stack else None)
        stack.append(i)
    return out


def find(tree: Sequence[Node], cls: str, cid: int, nth: int = 0) -> int:
    hits = [i for i, n in enumerate(tree) if n[1] == cls and n[2] == cid]
    return hits[nth]


def chain(tree: Sequence[Node], index: int, top: str = "#32770") -> List[str]:
    """Classes from node ``index`` up to the dialog (the focus chain window_info reports)."""
    par = parents(tree)
    out = []
    i: Optional[int] = index
    while i is not None:
        out.append(tree[i][1])
        i = par[i]
    return out + [top]


def rename_chain(tree: Sequence[Node]) -> List[str]:
    """Focus chain of the rename box of the dialog's file list: an Edit created in the view's DirectUIHWND."""
    view = find(tree, "SHELLDLL_DefView", 1121)
    return ["Edit"] + chain(tree, view + 1)


DOCUMENTS = "C:\\Users\\u\\Documents"  # the folder in the address bar of the Vista-style layouts ("Documents")
DESKTOP = "C:\\Users\\u\\Desktop"
DOWNLOADS = "C:\\Users\\u\\Downloads"
# The known folders by the names an address bar shows for them (case-folded; claude_arms._exts_win32.known_folders);
# "Документы" etc.: a Russian Windows.
KNOWN_FOLDERS = {"desktop": DESKTOP, "documents": DOCUMENTS, "downloads": DOWNLOADS, "u user": "C:\\Users\\u",
                 "libraries\\documents": DOCUMENTS, "рабочий стол": DESKTOP, "документы": DOCUMENTS,
                 "загрузки": DOWNLOADS}  # "загрузки": the Downloads folder of a Russian Windows


def disk(named: Optional[List[str]] = None, folder: Optional[str] = DOCUMENTS, hide_ext: Optional[bool] = True,
         address: Optional[str] = None) -> Dict:
    """The keys window_info adds for a Save dialog with a readable name box: the folder it shows, HideFileExt and the
    files ``<name>.*`` in that folder (None: not listed); with an unknown folder also the address bar's text."""
    out = {"folder": folder, "hide_ext": hide_ext, "named_files": named}
    if folder is None:
        out["address"] = address
    return out


def dialog_info(tree: Sequence[Node], focus: Sequence[str], filename: Optional[str], filename_id: int,
                ok_text: Optional[str] = None, focus_text: Optional[str] = "(none)", process: str = "notepad.exe",
                title: str = "Save As", disk: Optional[Dict] = None) -> Dict:
    """What window_info reports for a dialog with this tree (``focus_text`` "(none)": no edit box has the focus;
    ``disk``: the keys of :func:`disk`, left out by default - the safety rule then does not look at the folder)."""
    info: Dict = {"process": process, "class": "#32770", "title": title,
                  "children": [n[1] for n in tree], "controls": [[n[1], n[2]] for n in tree],
                  "focus": list(focus), "filename": filename, "filename_id": filename_id}
    if filename_id == 1148:
        info["ok_text"] = ok_text
    if disk is not None:
        info.update(disk)
    if focus_text != "(none)":
        info["focus_text"] = focus_text
    return info


NAME_BOX_SAVE = chain(VISTA_SAVE, find(VISTA_SAVE, "Edit", 1001))
NAME_BOX_OPEN = chain(VISTA_OPEN, find(VISTA_OPEN, "Edit", 1148))
FILE_LIST_SAVE = chain(VISTA_SAVE, find(VISTA_SAVE, "SHELLDLL_DefView", 1121) + 1)
FILE_LIST_OPEN = chain(VISTA_OPEN, find(VISTA_OPEN, "SHELLDLL_DefView", 1121) + 1)
SEARCH_SAVE = chain(VISTA_SAVE, find(VISTA_SAVE, "SearchEditBoxWrapperClass", 0) + 1)
ADDRESS_EDIT = ["Edit", "ComboBox", "ComboBoxEx32", "Address Band Root", "ReBarWindow32", "WorkerW", "#32770"]


def save_as(name: Optional[str] = "notes.txt", focus: Sequence[str] = NAME_BOX_SAVE, **kw) -> Dict:
    """The real Vista-style Save As (focus in its name box by default; then the focused text is the name)."""
    if "focus_text" not in kw:
        kw["focus_text"] = name if list(focus) == NAME_BOX_SAVE else "(none)"
    return dialog_info(VISTA_SAVE, focus, name, 1001, **kw)


def open_dialog(name: Optional[str] = "notes.txt", focus: Sequence[str] = NAME_BOX_OPEN, **kw) -> Dict:
    """The real Vista-style Open dialog."""
    if "focus_text" not in kw:
        kw["focus_text"] = name if list(focus) == NAME_BOX_OPEN else "(none)"
    kw.setdefault("ok_text", "&Open")
    kw.setdefault("title", "Open")
    return dialog_info(VISTA_OPEN, focus, name, 1148, **kw)


def old_dialog(save: bool, name: Optional[str] = "notes.txt", ok_text: Optional[str] = None, **kw) -> Dict:
    tree = OLD_SAVE if save else OLD_OPEN
    focus = chain(tree, find(tree, "Edit", 1148))
    kw.setdefault("focus_text", name)
    return dialog_info(tree, focus, name, 1148, ok_text=ok_text if ok_text is not None else
                       ("&Save" if save else "&Open"), title="Save As" if save else "Open", **kw)


# The "Confirm Save As - x already exists. Do you want to replace it?" prompt of a Save dialog (a task dialog, owned by
# the Save dialog: GW_OWNER): no file dialog markers, Yes / No buttons (IDYES 6, IDNO 7). Modelled on the task dialog
# layout, not read from a real one.
CONFIRM_REPLACE: List[Node] = [
    (1, "DirectUIHWND", 0, ""),
    (2, "CtrlNotifySink", 0, ""),
    (3, "Button", 6, "&Yes"),
    (2, "CtrlNotifySink", 0, ""),
    (3, "Button", 7, "&No"),
]
# The old-style prompt (a message box owned by an old-style Save As dialog).
CONFIRM_REPLACE_OLD: List[Node] = [(1, "Static", 20, ""), (1, "Static", 65535, "x already exists."),
                                   (1, "Button", 6, "&Yes"), (1, "Button", 7, "&No")]


def confirm_replace(owner: Optional[Dict], tree: Sequence[Node] = CONFIRM_REPLACE,
                    focus: Sequence[str] = ("Button", "CtrlNotifySink", "DirectUIHWND", "#32770")) -> Dict:
    """What window_info reports for the replace prompt in front, owned by the dialog ``owner`` (None: no owner)."""
    info: Dict = {"process": (owner or {}).get("process", "notepad.exe"), "class": "#32770",
                  "title": "Confirm Save As", "children": [n[1] for n in tree], "controls": [[n[1], n[2]] for n in tree],
                  "focus": list(focus)}
    if owner is not None:
        info["owner"] = {k: v for k, v in owner.items() if k not in ("focus", "focus_text")}
    return info


EXPLORER_RENAME = ["Edit", "DirectUIHWND", "SHELLDLL_DefView", "DUIViewWndClassName", "DirectUIHWND",
                   "ShellTabWindowClass", "CabinetWClass"]

# The children of the real Windows 11 taskbar (Shell_TrayWnd, 2560 px wide, centred icons): (class, visible,
# [left, top, right, bottom]). The Start button is drawn with XAML over the invisible "Start" child.
WIN11_TASKBAR_PARTS = [
    ("Windows.UI.Composition.DesktopWindowContentBridge", False, [0, 1438, 2560, 1496]),
    ("Windows.UI.Input.InputSite.WindowClass", False, [0, 1438, 0, 1438]),
    ("Windows.UI.Core.CoreWindow", False, [0, 1438, 65535, 66973]),
    ("Start", False, [1036, 1438, 1081, 1484]),
    ("TrayDummySearchControl", True, [0, 1438, 0, 1438]),
    ("TrayNotifyWnd", True, [2300, 1438, 2560, 1496]),
    ("ReBarWindow32", True, [1081, 1438, 1345, 1484]),
    ("MSTaskSwWClass", True, [1081, 1438, 1345, 1484]),
    ("MSTaskListWClass", False, [1081, 1438, 1345, 1484]),
]
# A Windows 10 taskbar (1920 px wide, at the bottom; modelled on its classic window tree, not read here): the Start
# button is a visible "Start" child at the left; TrayNotifyWnd holds the overflow chevron, the icons (SysPager /
# ToolbarWindow32), the input indicator, the clock, the Action Center button and the Show desktop strip.
WIN10_TASKBAR_PARTS = [
    ("Start", True, [0, 1040, 48, 1080]),
    ("TrayDummySearchControl", True, [48, 1040, 392, 1080]),
    ("TrayButton", True, [392, 1040, 440, 1080]),  # Task View
    ("ReBarWindow32", True, [440, 1040, 1620, 1080]),
    ("MSTaskSwWClass", True, [440, 1040, 1620, 1080]),
    ("MSTaskListWClass", True, [440, 1040, 1620, 1080]),
    ("TrayNotifyWnd", True, [1620, 1040, 1920, 1080]),
    ("Button", True, [1620, 1040, 1644, 1080]),  # the "Show hidden icons" chevron
    ("SysPager", True, [1644, 1040, 1740, 1080]),
    ("ToolbarWindow32", True, [1644, 1040, 1740, 1080]),
    ("TrayInputIndicatorWClass", True, [1740, 1040, 1800, 1080]),
    ("TrayClockWClass", True, [1800, 1040, 1880, 1080]),
    ("TrayButton", True, [1880, 1040, 1915, 1080]),  # Action Center
    ("TrayShowDesktopButtonWClass", True, [1915, 1040, 1920, 1080]),
]
# The same taskbar docked vertically at the left edge (62 px wide): Start at the top, the notification area at the
# bottom with the clock and the Show desktop strip.
WIN10_VERTICAL_TASKBAR_PARTS = [
    ("Start", True, [0, 0, 62, 48]),
    ("TrayDummySearchControl", False, [0, 48, 0, 48]),
    ("ReBarWindow32", True, [0, 96, 62, 800]),
    ("MSTaskSwWClass", True, [0, 96, 62, 800]),
    ("TrayNotifyWnd", True, [0, 800, 62, 1080]),
    ("ToolbarWindow32", True, [0, 820, 62, 990]),
    ("TrayClockWClass", True, [0, 1000, 62, 1050]),
    ("TrayShowDesktopButtonWClass", True, [0, 1075, 62, 1080]),
]
TASKBAR = {"process": "explorer.exe", "class": "Shell_TrayWnd", "title": ""}
