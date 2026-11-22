"""window_info's lookups on the real control trees of the common file dialogs (tests/layouts.py) - the Win32 calls
are replaced by a fake window tree; nothing is read from or sent to the desktop."""

import sys
import unittest
from unittest import mock

from tests import layouts as L

if sys.platform == "win32":
    from claude_arms.backends.win32 import windows as WN

DIALOG = 1


class FakeTree:
    """A dialog (hwnd 1) with the controls of ``tree`` (hwnd 100 + index); ``owner``: another FakeTree (with its own
    ``dialog`` / ``base`` handles) that owns this dialog (GW_OWNER)."""

    def __init__(self, tree, title="Save As", texts=None, focused=None, process="notepad.exe", dialog=DIALOG,
                 base=100, owner=None):
        self.tree, self.title, self.process = tree, title, process
        self.dialog, self.base, self.owner = dialog, base, owner
        self.par = L.parents(tree)
        self.texts = dict(texts or {})  # hwnd -> text (None: WM_GETTEXT fails)
        self.focused = focused

    def _who(self, h):
        o = self.owner
        if o is not None and (h == o.dialog or o.base <= h < o.base + len(o.tree)):
            return o
        return self

    def h(self, index):
        return self.base + index

    def _node(self, h):
        return self.tree[h - self.base]

    def cls(self, h):
        f = self._who(h)
        return "#32770" if h == f.dialog else f._node(h)[1]

    def text(self, h):
        f = self._who(h)
        return f.title if h == f.dialog else f._node(h)[3]

    def control_text(self, h, limit=520):
        f = self._who(h)
        if h in f.texts:
            return f.texts[h]
        return self.text(h)

    def parent(self, h):
        f = self._who(h)
        if h == f.dialog:
            return 0
        p = f.par[h - f.base]
        return f.dialog if p is None else f.h(p)

    def controls(self, hwnd, limit=160):
        f = self._who(hwnd)
        assert hwnd == f.dialog
        return [(f.h(i), n[1], n[2]) for i, n in enumerate(f.tree)][:limit]

    def owner_of(self, hwnd):
        return self.owner.dialog if self.owner is not None and hwnd == self.dialog else 0

    def patches(self):
        return [mock.patch.object(WN, "_thread_process", lambda hwnd: (7, 42)),
                mock.patch.object(WN, "process_name_now", lambda pid: self.process),
                mock.patch.object(WN, "_class", self.cls),
                mock.patch.object(WN, "_text", self.text),
                mock.patch.object(WN, "_control_text", self.control_text),
                mock.patch.object(WN, "_parent", self.parent),
                mock.patch.object(WN, "_controls", self.controls),
                mock.patch.object(WN, "_owner", self.owner_of),
                mock.patch.object(WN, "_focused", lambda tid: self.focused)]

    def info(self):
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            return WN.window_info(self.dialog)
        finally:
            for p in reversed(ps):
                p.stop()


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class FileNameBoxLookupTest(unittest.TestCase):
    def test_vista_save_as_reads_the_edit_1001_in_the_combo_box(self):
        """Review #9: the real Save As has no 1148 / 1152 - its name box is Edit 1001 inside a ComboBox (id 0);
        found whatever has the focus (here: the file list, as after clicking run.bat in it)."""
        tree = L.VISTA_SAVE
        edit = L.find(tree, "Edit", 1001)
        view = L.find(tree, "SHELLDLL_DefView", 1121) + 1
        fake = FakeTree(tree, texts={100 + edit: "run.bat"}, focused=100 + view)
        info = fake.info()
        self.assertEqual((info["filename"], info["filename_id"]), ("run.bat", 1001))
        self.assertNotIn("ok_text", info)
        self.assertEqual(info["focus"], L.FILE_LIST_SAVE)
        self.assertNotIn("focus_text", info)
        self.assertEqual(info, L.save_as("run.bat", focus=L.FILE_LIST_SAVE))
        # focus in the name box: the focused text is read too
        fake.focused = 100 + edit
        self.assertEqual(fake.info(), L.save_as("run.bat", L.NAME_BOX_SAVE))

    def test_the_address_bar_with_id_1001_is_not_the_name_box(self):
        tree = L.VISTA_SAVE
        name = L.find(tree, "Edit", 1001)
        # the name box is missing: the address bar's ToolbarWindow32 1001 is not taken for it
        no_name = [n for i, n in enumerate(tree) if i not in (name, name - 1)]
        self.assertNotIn("filename", FakeTree(no_name).info())
        # an Edit 1001 in a ComboBox under "Address Band Root" (the address bar being edited) is not it either
        root = L.find(tree, "Address Band Root", 41477)
        address_edit = [(4, "ComboBoxEx32", 0, ""), (5, "ComboBox", 0, ""), (6, "Edit", 1001, "cmd")]
        both = list(tree[:root + 1]) + address_edit + list(tree[root + 1:])
        without_name = [n for n in both if not (n[1] == "Edit" and n[2] == 1001 and n[0] == 5)]
        self.assertNotIn("filename", FakeTree(without_name).info())
        # the address bar's edit comes before the name box here: the name box is still the one read
        first = list(tree[:name - 1]) + list(tree[name + 1:])
        at = L.find(first, "Address Band Root", 41477) + 1
        first = first[:at] + address_edit + first[at:] + [(1, "FloatNotifySink", 0, ""), (2, "ComboBox", 0, ""),
                                                          (3, "Edit", 1001, "x.txt")]
        info = FakeTree(first).info()
        self.assertEqual((info["filename"], info["filename_id"]), ("x.txt", 1001))

    def test_vista_open_and_old_style_dialogs_use_1148_and_read_the_ok_button(self):
        for tree, ok, title in ((L.VISTA_OPEN, "&Open", "Open"), (L.OLD_SAVE, "&Save", "Save As"),
                                (L.OLD_OPEN, "&Open", "Open")):
            edit = L.find(tree, "Edit", 1148)
            info = FakeTree(tree, title=title, focused=100 + edit).info()
            self.assertEqual((info["filename"], info["filename_id"], info["ok_text"]), ("draft.txt", 1148, ok))
            self.assertEqual(info["focus"], L.chain(tree, edit))
            self.assertEqual(info["focus_text"], "draft.txt")
        self.assertEqual(FakeTree(L.VISTA_OPEN, title="Open", focused=100 + L.find(L.VISTA_OPEN, "Edit", 1148))
                         .info(), L.open_dialog("draft.txt"))
        self.assertEqual(FakeTree(L.OLD_SAVE, focused=100 + L.find(L.OLD_SAVE, "Edit", 1148)).info(),
                         L.old_dialog(True, "draft.txt"))

    def test_an_unreadable_name_box_is_reported_as_none(self):
        tree = L.VISTA_SAVE
        edit = L.find(tree, "Edit", 1001)
        info = FakeTree(tree, texts={100 + edit: None}).info()
        self.assertIn("filename", info)
        self.assertIsNone(info["filename"])
        self.assertEqual(info["filename_id"], 1001)

    def test_the_rename_box_in_a_dialogs_file_list(self):
        tree = L.VISTA_OPEN + [(6, "Edit", 0, "a.txt")]  # appended last: only its parent matters
        view = L.find(tree, "SHELLDLL_DefView", 1121) + 1
        tree = list(tree)
        tree.insert(view + 1, tree.pop())
        info = FakeTree(tree, title="Open", focused=100 + view + 1).info()
        self.assertEqual(info["focus"], L.rename_chain(L.VISTA_OPEN))
        self.assertEqual(info["focus_text"], "a.txt")


    def test_a_prompt_owned_by_a_save_dialog_reports_its_owner(self):
        """Review #10: the 'Confirm Save As ... Replace?' prompt has no file name box of its own - the name box of
        the Save dialog that owns it (GW_OWNER) is read with it."""
        save = L.VISTA_SAVE
        owner = FakeTree(save, texts={1000 + L.find(save, "Edit", 1001): "run.bat"}, dialog=2, base=1000)
        yes = 100 + L.find(L.CONFIRM_REPLACE, "Button", 6)
        info = FakeTree(L.CONFIRM_REPLACE, title="Confirm Save As", focused=yes, owner=owner).info()
        self.assertEqual(info, L.confirm_replace(L.save_as("run.bat")))
        self.assertEqual(info["owner"]["filename"], "run.bat")
        self.assertNotIn("focus", info["owner"])
        # unreadable name box of the owner: None, like the dialog's own
        owner.texts = {1000 + L.find(save, "Edit", 1001): None}
        info = FakeTree(L.CONFIRM_REPLACE, title="Confirm Save As", focused=yes, owner=owner).info()
        self.assertIsNone(info["owner"]["filename"])
        # no owner, or a file dialog itself: no "owner" key (a file dialog's owner is its program's window)
        self.assertNotIn("owner", FakeTree(L.CONFIRM_REPLACE, title="Confirm Save As", focused=yes).info())
        self.assertNotIn("owner", FakeTree(save, owner=FakeTree(L.CONFIRM_REPLACE, dialog=2, base=1000)).info())


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class TrayAreaTest(unittest.TestCase):
    def test_tray_point_on_the_real_windows_11_taskbar(self):
        parts = L.WIN11_TASKBAR_PARTS
        for x, y in ((2301, 1440), (2450, 1470), (2559, 1495)):
            self.assertTrue(WN.tray_point(parts, x, y), (x, y))
        for x, y in ((1050, 1460),  # the Start button (an invisible child under the XAML button)
                     (1200, 1460),  # app buttons
                     (20, 1460),  # widgets
                     (2299, 1460), (2400, 1437), (2560, 1460)):
            self.assertFalse(WN.tray_point(parts, x, y), (x, y))
        # a Start button inside the tray rectangle (whatever the layout) wins
        self.assertFalse(WN.tray_point(parts + [("Start", False, [2300, 1438, 2350, 1496])], 2310, 1460))
        # an invisible TrayNotifyWnd does not count
        hidden = [(c, v and c != "TrayNotifyWnd", r) for c, v, r in parts]
        self.assertFalse(WN.tray_point(hidden, 2450, 1470))

    def test_tray_point_on_windows_10_and_vertical_taskbars(self):
        """Review #10: Windows 10 has a visible Start child and the clock / Show desktop strip inside TrayNotifyWnd;
        a vertical taskbar has the notification area at the bottom."""
        parts = L.WIN10_TASKBAR_PARTS
        for x, y in ((1630, 1060),  # the overflow chevron
                     (1700, 1060),  # icons
                     (1840, 1060),  # the clock
                     (1917, 1060)):  # Show desktop
            self.assertTrue(WN.tray_point(parts, x, y), (x, y))
        for x, y in ((20, 1060),  # Start
                     (200, 1060),  # search
                     (410, 1060),  # Task View
                     (1000, 1060),  # app buttons
                     (1840, 1039)):  # above the taskbar
            self.assertFalse(WN.tray_point(parts, x, y), (x, y))
        parts = L.WIN10_VERTICAL_TASKBAR_PARTS
        for x, y in ((30, 900), (30, 1020), (30, 1077)):
            self.assertTrue(WN.tray_point(parts, x, y), (x, y))
        for x, y in ((30, 20), (30, 400), (62, 900)):
            self.assertFalse(WN.tray_point(parts, x, y), (x, y))

    def test_window_info_at_reports_tray_area_on_taskbars_only(self):
        handles = {200 + i: p for i, p in enumerate(L.WIN11_TASKBAR_PARTS)}
        for cls, expect in (("Shell_TrayWnd", True), ("Notepad", None)):
            with mock.patch.object(WN.api, "WindowFromPoint", lambda pt: 300), \
                    mock.patch.object(WN.api, "GetAncestor", lambda h, how: 99), \
                    mock.patch.object(WN, "window_info", lambda h, c=cls: {"process": "explorer.exe", "class": c}), \
                    mock.patch.object(WN, "_controls", lambda h, limit=160: [(k, v[0], 0) for k, v in handles.items()]), \
                    mock.patch.object(WN.api, "IsWindowVisible", lambda h: handles[h][1]), \
                    mock.patch.object(WN, "_window_rect", lambda h: handles[h][2]):
                info = WN.window_info_at(2450, 1470)
            self.assertEqual(info.get("tray_area"), expect)


if __name__ == "__main__":
    unittest.main()
