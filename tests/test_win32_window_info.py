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
                 base=100, owner=None, files=None, folders=(L.DOCUMENTS,), hide_ext=True, known=None, files_in=None):
        self.tree, self.title, self.process = tree, title, process
        self.files = list(files or [])  # names in every folder of ``folders`` (the fake file system)
        self.files_in = dict(files_in or {})  # folder -> its own names (instead of ``files``)
        self.folders, self.hide_ext = set(folders), hide_ext
        self.known = dict(L.KNOWN_FOLDERS if known is None else known)  # the known folders by display name
        self.listed = []  # (folder, name) of every directory query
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

    def named_files(self, folder, name):
        self.listed.append((folder, name))
        if folder not in self.folders:
            return None
        files = self.files_in.get(folder, self.files)
        return [f for f in files if f.lower().startswith(name.lower() + ".")]

    def patches(self):
        return [mock.patch.object(WN, "_thread_process", lambda hwnd: (7, 42)),
                mock.patch.object(WN, "process_name_now", lambda pid: self.process),
                mock.patch.object(WN, "_class", self.cls),
                mock.patch.object(WN, "_text", self.text),
                mock.patch.object(WN, "_control_text", self.control_text),
                mock.patch.object(WN, "_parent", self.parent),
                mock.patch.object(WN, "_controls", self.controls),
                mock.patch.object(WN, "_owner", self.owner_of),
                mock.patch.object(WN, "_focused", lambda tid: self.focused),
                mock.patch.object(WN, "_usable_folder", lambda path: path in self.folders),
                mock.patch.object(WN, "_named_files", self.named_files),
                mock.patch.object(WN, "_hide_ext", lambda: self.hide_ext),
                mock.patch.object(WN, "_known_folders", lambda: self.known)]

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
        self.assertEqual(info, L.save_as("run.bat", focus=L.FILE_LIST_SAVE, disk=L.disk([])))
        # focus in the name box: the focused text is read too
        fake.focused = 100 + edit
        self.assertEqual(fake.info(), L.save_as("run.bat", L.NAME_BOX_SAVE, disk=L.disk([])))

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
                         L.old_dialog(True, "draft.txt", disk=L.disk(None, folder=None)))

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


    def test_a_save_dialog_reports_its_folder_and_the_files_its_name_may_stand_for(self):
        """Review #11: with extensions hidden the name box shows "run" for run.bat - window_info reads the folder from
        the address bar ("Address: C:\\..." - localised prefixes too) and lists <name>.* there (one query)."""
        tree = L.VISTA_SAVE
        edit = 100 + L.find(tree, "Edit", 1001)
        crumb = 100 + L.find(tree, "ToolbarWindow32", 1001)
        files = ["run.bat", "run.x.bat", "notes.txt"]
        fake = FakeTree(tree, texts={edit: "run"}, files=files)
        info = fake.info()
        self.assertEqual((info["folder"], info["hide_ext"]), (L.DOCUMENTS, True))
        self.assertEqual(info["named_files"], ["run.bat", "run.x.bat"])
        self.assertEqual(fake.listed, [(L.DOCUMENTS, "run")])  # bounded: one directory query per read
        for address in ("Адрес: C:\\Users\\u\\Documents", "Adresse : C:\\Users\\u\\Documents", L.DOCUMENTS):
            fake.texts = {edit: "notes", crumb: address}
            info = fake.info()
            self.assertEqual((info["folder"], info["named_files"]), (L.DOCUMENTS, ["notes.txt"]), address)
        # quotes, trailing dots and spaces are dropped like Windows does; a path in the box is followed
        fake.folders.add("C:\\Users\\u\\Documents\\sub")
        for text, where, name in (('"run" ', L.DOCUMENTS, "run"), ("run. ", L.DOCUMENTS, "run"),
                                  ("sub\\run", "C:\\Users\\u\\Documents\\sub", "run"),
                                  ("C:\\Users\\u\\Documents\\sub\\x", "C:\\Users\\u\\Documents\\sub", "x")):
            fake.listed.clear()
            fake.texts = {edit: text}
            fake.info()
            self.assertEqual(fake.listed, [(where, name)], text)
        # a wildcard (a filter, not a name) or an empty box: nothing to look up
        for text in ("*.txt", "", "  "):
            fake.listed.clear()
            fake.texts = {edit: text}
            self.assertEqual(fake.info()["named_files"], [], text)
            self.assertEqual(fake.listed, [])
        # the address bar names no existing local folder ("This PC", a network folder, a name that is no known folder,
        # a known folder that is not a usable folder): unknown, and the address text is passed on for the message
        fake.known["music"] = "C:\\Users\\u\\Music"  # not in fake.folders
        for address in ("Address: This PC", "Address: \\\\server\\share", "Address: Network", "Address: Music",
                        "Address: C:\\Users\\u\\Documents\\gone", "Address: Libraries\\Videos"):
            fake.texts = {edit: "run", crumb: address}
            info = fake.info()
            self.assertEqual((info["folder"], info["named_files"], info["address"]), (None, None, address), address)
        for address in ("", None):
            fake.texts = {edit: "run", crumb: address}
            info = fake.info()
            self.assertEqual((info["folder"], info["named_files"], info["address"]), (None, None, None), address)
        # ... unless the box holds a full path to a local folder
        fake.texts = {edit: "C:\\Users\\u\\Documents\\run", crumb: None}
        self.assertEqual(fake.info()["named_files"], ["run.bat", "run.x.bat"])
        # the address bar's edit box (open while the address is edited) is read when the breadcrumb is not usable
        root = L.find(tree, "Address Band Root", 41477)
        edited = (list(tree[:root + 1]) + [(4, "ComboBoxEx32", 0, ""), (5, "ComboBox", 0, ""),
                                          (6, "Edit", 0, L.DOCUMENTS)] + list(tree[root + 1:]))
        fake2 = FakeTree(edited, texts={100 + L.find(edited, "Edit", 1001): "run",
                                        100 + L.find(edited, "ToolbarWindow32", 1001): "Address: This PC"}, files=files)
        self.assertEqual((fake2.info()["folder"], fake2.info()["named_files"]), (L.DOCUMENTS, ["run.bat", "run.x.bat"]))
        # HideFileExt is passed on; Open dialogs and unreadable name boxes get none of this
        fake.texts, fake.hide_ext = {edit: "run"}, False
        self.assertIs(fake.info()["hide_ext"], False)
        fake.listed.clear()
        for info in (FakeTree(L.VISTA_OPEN, title="Open", files=files).info(),
                     FakeTree(tree, texts={edit: None}).info()):
            self.assertFalse({"folder", "hide_ext", "named_files"} & set(info))
        # an old-style Save As shows only a folder name: the folder is unknown
        info = FakeTree(L.OLD_SAVE, texts={100 + L.find(L.OLD_SAVE, "Edit", 1148): "run"}, files=files).info()
        self.assertEqual((info["folder"], info["named_files"]), (None, None))

    def test_known_folders_shown_by_their_names_are_found(self):
        """Review #12: a real Save dialog shows a known folder by its (localised) name - "Address: Desktop",
        "Address: Documents", "Address: Downloads", the account name for the profile folder - so the folder is looked
        up among the known folders by that name (case-insensitively; a full-width "：" separates the prefix too)."""
        tree = L.VISTA_SAVE
        edit = 100 + L.find(tree, "Edit", 1001)
        crumb = 100 + L.find(tree, "ToolbarWindow32", 1001)
        folders = (L.DESKTOP, L.DOCUMENTS, L.DOWNLOADS, "C:\\Users\\u")
        fake = FakeTree(tree, files=["run.bat", "notes.txt"], folders=folders)
        for address, folder in (("Address: Desktop", L.DESKTOP), ("Address: Documents", L.DOCUMENTS),
                                ("Address: Downloads", L.DOWNLOADS), ("Address: U User", "C:\\Users\\u"),
                                ("Address: Libraries\\Documents", L.DOCUMENTS),
                                ("Адрес: Рабочий стол", L.DESKTOP), ("Adresse : Documents", L.DOCUMENTS),
                                ("地址：Загрузки", L.DOWNLOADS), ("アドレス： Desktop", L.DESKTOP),
                                ("Downloads", L.DOWNLOADS)):  # the address bar's edit box: no prefix
            fake.listed.clear()
            fake.texts = {edit: "run", crumb: address}
            info = fake.info()
            self.assertEqual((info["folder"], info["named_files"]), (folder, ["run.bat"]), address)
            self.assertNotIn("address", info)
            self.assertEqual(fake.listed, [(folder, "run")], address)
        # a path wins over a name; a path that is not a usable folder is not looked up by name
        fake.known["c:\\users\\u\\gone"] = L.DESKTOP
        fake.texts = {edit: "run", crumb: "Address: C:\\Users\\u\\gone"}
        self.assertIsNone(fake.info()["folder"])
        # no known folders could be read: a name stays unknown (a bare name then fails closed in safety.py)
        fake.known = {}
        fake.texts = {edit: "run", crumb: "Address: Downloads"}
        info = fake.info()
        self.assertEqual((info["folder"], info["named_files"], info["address"]), (None, None, "Address: Downloads"))

    def test_merged_views_are_looked_up_in_every_folder(self):
        """Review #13: a library view shows the files of all its locations and Desktop also those of the Public
        Desktop - a bare name is looked up in each (the folder it saves into is the first); one that cannot be read
        makes the view unknown."""
        tree = L.VISTA_SAVE
        edit = 100 + L.find(tree, "Edit", 1001)
        crumb = 100 + L.find(tree, "ToolbarWindow32", 1001)
        public = "C:\\Users\\Public\\Desktop"
        known = dict(L.KNOWN_FOLDERS, **{"libraries\\documents": (L.DOCUMENTS, "D:\\Docs"),
                                         "desktop": (L.DESKTOP, public)})
        fake = FakeTree(tree, folders=(L.DOCUMENTS, "D:\\Docs", L.DESKTOP, public), known=known,
                        files_in={L.DOCUMENTS: ["run.txt"], "D:\\Docs": ["run.bat"], L.DESKTOP: ["notes.txt"],
                                  public: ["run.lnk"]})
        for address, folders, named in (("Address: Libraries\\Documents", [L.DOCUMENTS, "D:\\Docs"],
                                         ["run.txt", "run.bat"]),
                                        ("Address: Desktop", [L.DESKTOP, public], ["run.lnk"])):
            fake.listed.clear()
            fake.texts = {edit: "run", crumb: address}
            info = fake.info()
            self.assertEqual((info["folder"], info["named_files"]), (folders[0], named), address)
            self.assertEqual(fake.listed, [(f, "run") for f in folders], address)
        # a name with a sub-folder is saved below the default save location only
        fake.listed.clear()
        fake.texts = {edit: "sub\\run", crumb: "Address: Libraries\\Documents"}
        fake.folders.add(L.DOCUMENTS + "\\sub")
        self.assertEqual(fake.info()["named_files"], [])
        self.assertEqual(fake.listed, [(L.DOCUMENTS + "\\sub", "run")])
        # one location that cannot be listed: the names are unknown (a bare name fails closed)
        fake.folders.discard(L.DOCUMENTS + "\\sub")
        fake.texts = {edit: "run", crumb: "Address: Libraries\\Documents"}
        with mock.patch.object(fake, "named_files", lambda f, n: None if f == "D:\\Docs" else []):
            self.assertIsNone(fake.info()["named_files"])
        # one location that is no usable folder (network, removable, missing): the folder is unknown
        fake.folders.discard(public)
        fake.texts = {edit: "run", crumb: "Address: Desktop"}
        info = fake.info()
        self.assertEqual((info["folder"], info["named_files"], info["address"]), (None, None, "Address: Desktop"))
        # more folders than a view may merge: unknown
        many = tuple("C:\\L%d" % i for i in range(9))
        fake = FakeTree(tree, folders=many, known={"libraries\\big": many})
        fake.texts = {edit: "run", crumb: "Address: Libraries\\Big"}
        self.assertIsNone(fake.info()["folder"])

    def test_a_prompt_owned_by_a_save_dialog_reports_its_owner(self):
        """Review #10: the 'Confirm Save As ... Replace?' prompt has no file name box of its own - the name box of
        the Save dialog that owns it (GW_OWNER) is read with it."""
        save = L.VISTA_SAVE
        owner = FakeTree(save, texts={1000 + L.find(save, "Edit", 1001): "run.bat"}, dialog=2, base=1000)
        yes = 100 + L.find(L.CONFIRM_REPLACE, "Button", 6)
        info = FakeTree(L.CONFIRM_REPLACE, title="Confirm Save As", focused=yes, owner=owner).info()
        self.assertEqual(info, L.confirm_replace(L.save_as("run.bat", disk=L.disk([]))))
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
class FolderLookupTest(unittest.TestCase):
    """The read-only lookups behind ``named_files`` on a temporary folder (nothing else is read or written)."""

    def test_named_files_lists_name_dot_anything_in_one_query(self):
        import os
        import shutil
        import tempfile
        from claude_arms import _exts_win32 as E
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        for n in ("run.bat", "run.x.bat", "run", "running.bat", "notes.txt"):
            open(os.path.join(tmp, n), "w").close()
        self.assertTrue(E.usable_folder(tmp))
        self.assertEqual(sorted(E.named_files(tmp, "run")), ["run", "run.bat", "run.x.bat"])
        self.assertEqual(E.named_files(tmp, "notes"), ["notes.txt"])
        self.assertEqual(E.named_files(tmp, "nothing"), [])
        for bad in ("r*", "r?n", "a\\b", "x:y", ""):
            self.assertIsNone(E.named_files(tmp, bad), bad)
        self.assertIsNone(E.named_files(os.path.join(tmp, "missing"), "run"))
        for path in (os.path.join(tmp, "missing"), os.path.join(tmp, "run.bat"), "relative\\dir", "\\\\server\\share",
                     "\\no-drive", "C:no-slash", ""):
            self.assertFalse(E.usable_folder(path), path)
        self.assertIn(E.hide_file_ext(), (True, False, None))

    def setUp(self):
        from claude_arms import _exts_win32 as E
        E._reset_lookups()
        self.addCleanup(E._reset_lookups)

    def test_removable_cd_rom_and_cloud_only_folders_are_not_looked_into(self):
        """Review #12: a removable / CD-ROM drive or a folder whose contents are elsewhere (cloud-only, offline) could
        stall the listing - such folders count as unknown (fake drive types and attributes)."""
        from claude_arms import _exts_win32 as E
        drives = {"C:\\": 3, "R:\\": 6, "E:\\": 2, "F:\\": 5, "N:\\": 4}
        attrs = {"C:\\d": 0x10, "R:\\d": 0x10, "E:\\d": 0x10, "F:\\d": 0x10, "N:\\d": 0x10, "C:\\file": 0x20,
                 "C:\\cloud": 0x10 | 0x400000, "C:\\offline": 0x10 | 0x1000, "C:\\recall": 0x10 | 0x40000,
                 "C:\\pinned": 0x10 | 0x80000}
        with mock.patch.object(E, "_drive_type", lambda root: drives.get(root, 0)), \
                mock.patch.object(E, "_attributes", attrs.get):
            for path, ok in (("C:\\d", True), ("R:\\d", True), ("E:\\d", False), ("F:\\d", False), ("N:\\d", False),
                             ("C:\\file", False), ("C:\\missing", False), ("C:\\cloud", False),
                             ("C:\\offline", False), ("C:\\recall", False), ("C:\\pinned", True)):
                self.assertIs(E.usable_folder(path), ok, path)

    def test_folder_lookups_are_cached_and_bounded_in_time(self):
        """Review #12 (c): one action reads the window in front several times - a listing is kept for a moment; a
        lookup that stalls counts as unknown after LOOKUP_TIMEOUT, and while it is stuck others are unknown at once."""
        import threading
        import time
        from claude_arms import _exts_win32 as E
        calls = []

        def listing(folder, name):
            calls.append((folder, name))
            return [name + ".txt"]
        with mock.patch.object(E, "_list_named", listing):
            for _ in range(3):
                self.assertEqual(E.named_files("C:\\d", "run"), ["run.txt"])
            self.assertEqual(E.named_files("C:\\D", "RUN"), ["run.txt"])  # case-insensitive, like the file system
            self.assertEqual(calls, [("C:\\d", "run")])
            self.assertEqual(E.named_files("C:\\d", "notes"), ["notes.txt"])
            with mock.patch.object(E, "CACHE_SECONDS", 0.0):
                E.named_files("C:\\d", "run")
            self.assertEqual(len(calls), 3)
        release = threading.Event()

        def stuck(folder, name):
            release.wait(5)
            return ["run.bat"]
        with mock.patch.object(E, "_list_named", stuck), mock.patch.object(E, "LOOKUP_TIMEOUT", 0.2), \
                mock.patch.object(E, "_folder_ok", lambda path: True):
            t = time.monotonic()
            self.assertIsNone(E.named_files("E:\\d", "run"))  # unknown: a bare name fails closed
            self.assertLess(time.monotonic() - t, 1.0)
            t = time.monotonic()
            self.assertIsNone(E.named_files("C:\\d", "other"))
            self.assertIs(E.usable_folder("C:\\d"), False)
            self.assertLess(time.monotonic() - t, 0.1)  # while one is stuck: unknown at once
            release.set()
            for _ in range(50):
                if not E._lookup_stuck[0]:
                    break
                time.sleep(0.02)
            self.assertEqual(E._lookup_stuck[0], 0)
            E._reset_lookups()
            self.assertIs(E.usable_folder("C:\\d"), True)
        # the total time spent waiting is bounded too
        with mock.patch.object(E, "_list_named", lambda f, n: time.sleep(0.15) or []), \
                mock.patch.object(E, "LOOKUP_BUDGET", 0.25):
            t = time.monotonic()
            got = [E.named_files("C:\\d", "n%d" % i) for i in range(10)]
            self.assertLess(time.monotonic() - t, 0.8)
            self.assertEqual(got[:2], [[], []])
            self.assertEqual(got[-1], None)


class KnownFolderMapTest(unittest.TestCase):
    """Review #12: the map of known folders by the names an address bar shows (pure functions; one read-only call)."""

    def test_name_map_drops_paths_empty_names_and_ambiguous_names(self):
        from claude_arms import _exts_win32 as E
        entries = [(["Desktop", "Desktop"], "C:\\Users\\u\\OneDrive\\Desktop"),
                   (["Documents", "Documents"], "C:\\Users\\u\\Documents"),
                   (["C:\\Users\\Public\\Documents", "Public Documents"], "C:\\Users\\Public\\Documents"),
                   (["Libraries\\Documents", "Documents"], "c:\\users\\u\\documents\\"),  # the same folder
                   (["Libraries\\Music", "Music"], "D:\\Music"), (["Music"], "C:\\Users\\u\\Music"),  # ambiguous
                   (["::{018D5C66-4533-4307-9B53-224DE2ED1FE6}", ""], "C:\\Users\\u\\OneDrive"),
                   (["Vova Vova"], "C:\\Users\\u"), (["Saved Games"], None), (["  "], "C:\\x")]
        self.assertEqual(E.name_map(entries), {
            "desktop": "C:\\Users\\u\\OneDrive\\Desktop", "documents": "C:\\Users\\u\\Documents",
            "public documents": "C:\\Users\\Public\\Documents", "libraries\\documents": "c:\\users\\u\\documents",
            "libraries\\music": "D:\\Music", "vova vova": "C:\\Users\\u"})
        # merged views: a tuple of paths (duplicates dropped); one folder missing - the view is left out
        entries = [(["Desktop"], ("C:\\Users\\u\\Desktop", "C:\\Users\\Public\\Desktop\\")),
                   (["Libraries\\Documents"], ("C:\\Users\\u\\Documents", "c:\\users\\u\\documents")),
                   (["Libraries\\Music"], ("C:\\Users\\u\\Music", None)), (["Libraries\\Pictures"], ()),
                   (["Libraries\\Videos"], tuple("C:\\V%d" % i for i in range(9))),
                   (["Desktop"], ("C:\\Users\\u\\Desktop", "C:\\Users\\Public\\Desktop"))]  # the same view again
        self.assertEqual(E.name_map(entries), {
            "desktop": ("C:\\Users\\u\\Desktop", "C:\\Users\\Public\\Desktop"),
            "libraries\\documents": "C:\\Users\\u\\Documents"})
        # a name for a merged view and for its save folder alone means the union (review #14: the Documents folder
        # and a Documents library that also shows D:\Docs) - more folders can only add refusals
        self.assertEqual(E.name_map([(["Desktop"], ("C:\\D", "C:\\P")), (["Desktop"], "C:\\D")]),
                         {"desktop": ("C:\\D", "C:\\P")})
        self.assertEqual(E.name_map([(["Documents"], "C:\\U\\Documents"),
                                     (["Libraries\\Documents", "Documents"], ("C:\\U\\Documents", "D:\\Docs"))]),
                         {"documents": ("C:\\U\\Documents", "D:\\Docs"),
                          "libraries\\documents": ("C:\\U\\Documents", "D:\\Docs")})
        # two different save folders under one name stay ambiguous
        self.assertEqual(E.name_map([(["Docs"], "C:\\A"), (["Docs"], "C:\\B")]), {})

    def test_library_folders(self):
        """Review #13: a library view merges the files of every location in it - all are read (the default save
        location first); one location that cannot be resolved makes the library unknown."""
        from claude_arms import _exts_win32 as E
        def known(guid):
            return {"FDD39AD0-238F-46AF-ADB4-6C85480369C7": "C:\\Users\\u\\Documents",
                    "ED4824AF-DCE4-45A8-81E2-FC7965083634": "C:\\Users\\Public\\Documents"}.get(guid.strip("{}").upper())

        def lib(*locations):
            body = "".join(
                "<searchConnectorDescription><isDefaultSaveLocation>%s</isDefaultSaveLocation><simpleLocation>"
                "<url>%s</url></simpleLocation></searchConnectorDescription>" % loc for loc in locations)
            return ('<?xml version="1.0" encoding="UTF-8"?><libraryDescription '
                    'xmlns="http://schemas.microsoft.com/windows/2009/library"><searchConnectorDescriptionList>%s'
                    '</searchConnectorDescriptionList></libraryDescription>' % body)
        kf = "knownfolder:{FDD39AD0-238F-46AF-ADB4-6C85480369C7}"
        pub = "knownfolder:{ED4824AF-DCE4-45A8-81E2-FC7965083634}"
        self.assertEqual(E.library_folders(lib(("true", kf)), known), ("C:\\Users\\u\\Documents",))
        self.assertEqual(E.library_folders(lib(("false", kf), ("true", "D:\\Docs")), known),
                         ("D:\\Docs", "C:\\Users\\u\\Documents"))
        self.assertEqual(E.library_folders(lib(("true", kf), ("false", pub), ("false", "D:\\Docs\\")), known),
                         ("C:\\Users\\u\\Documents", "C:\\Users\\Public\\Documents", "D:\\Docs"))
        no_url = lib(("true", kf)).replace("</searchConnectorDescriptionList>", "<searchConnectorDescription>"
                                           "<isDefaultSaveLocation>false</isDefaultSaveLocation>"
                                           "</searchConnectorDescription></searchConnectorDescriptionList>")
        nine = lib(("true", kf), *[("false", "D:\\L%d" % i) for i in range(8)])
        for text in (lib(("false", kf)), lib(("true", kf), ("true", "D:\\Docs")), lib(("true", "\\\\server\\x")),
                     lib(("true", "knownfolder:{00000000-0000-0000-0000-000000000000}")), lib(), "<not xml",
                     lib(("true", kf), ("false", "\\\\server\\share")),  # a network location among them
                     lib(("true", kf), ("false", "knownfolder:{00000000-0000-0000-0000-000000000000}")),
                     no_url, nine):
            self.assertIsNone(E.library_folders(text, known), text)

    def test_known_folder_entries_merge_desktop_with_the_public_desktop(self):
        """Review #13: the Desktop view also shows the Public Desktop's items - "Desktop" maps to both, and to
        nothing if the Public Desktop cannot be read (fake shell calls)."""
        from claude_arms import _exts_win32 as E
        guids = dict(E.KNOWN_FOLDERS)
        paths = {guids["Desktop"]: "C:\\Users\\u\\Desktop", guids["PublicDesktop"]: "C:\\Users\\Public\\Desktop"}
        names = {guids["Desktop"]: ["Desktop", "Desktop"],
                 guids["PublicDesktop"]: ["C:\\Users\\Public\\Desktop", "Public Desktop"]}
        got = self._entries(E, paths, names)
        self.assertEqual(E.name_map(got)["desktop"], ("C:\\Users\\u\\Desktop", "C:\\Users\\Public\\Desktop"))
        self.assertEqual(E.name_map(got)["public desktop"], "C:\\Users\\Public\\Desktop")
        del paths[guids["PublicDesktop"]]
        self.assertNotIn("desktop", E.name_map(self._entries(E, paths, names)))

    def test_library_is_known_only_by_its_libraries_address(self):
        """Review #15: "Documents" is the Documents folder's own address; only "Libraries\\Documents" stands for the
        library (a fake .library-ms file with an extra location), whatever other display names the shell reports."""
        import os
        import tempfile
        from claude_arms import _exts_win32 as E
        lib_guid = dict(E.KNOWN_LIBRARIES)["DocumentsLibrary"]
        xml = ('<?xml version="1.0" encoding="UTF-8"?><libraryDescription '
               'xmlns="http://schemas.microsoft.com/windows/2009/library"><searchConnectorDescriptionList>'
               '<searchConnectorDescription><isDefaultSaveLocation>true</isDefaultSaveLocation><simpleLocation>'
               '<url>C:\\Users\\u\\Documents</url></simpleLocation></searchConnectorDescription>'
               '<searchConnectorDescription><isDefaultSaveLocation>false</isDefaultSaveLocation><simpleLocation>'
               '<url>D:\\Docs</url></simpleLocation></searchConnectorDescription>'
               '</searchConnectorDescriptionList></libraryDescription>')
        with tempfile.TemporaryDirectory() as tmp:
            file = os.path.join(tmp, "Documents.library-ms")
            with open(file, "w", encoding="utf-8") as f:
                f.write(xml)
            names = {lib_guid: ["Libraries\\Documents", "Documents"]}
            got = E.name_map(self._entries(E, {lib_guid: file}, names))
        self.assertEqual(got, {"libraries\\documents": ("C:\\Users\\u\\Documents", "D:\\Docs")})
        self.assertNotIn("documents", got)

    def _entries(self, E, paths, names):
        """_read_known_folders with fake shell calls: ``paths`` (GUID -> known-folder path), ``names`` (GUID ->
        display names)."""
        import ctypes

        class Fns:
            def SHGetKnownFolderPath(self, g, flags, token, out):
                text = str(uuid_of(g)).upper()
                if text not in paths:
                    return -1
                out._obj.value = paths[text]
                return 0

            def SHGetKnownFolderIDList(self, g, flags, token, out):
                text = str(uuid_of(g)).upper()
                if text not in names:
                    return -1
                out._obj.value = 1 + list(names).index(text)
                return 0

            def SHGetNameFromIDList(self, pidl, sigdn, out):
                text = list(names)[pidl.value - 1]
                out._obj.value = names[text][0 if sigdn == E.SIGDN_DESKTOPABSOLUTEEDITING else 1]
                return 0

            def SHGetPathFromIDListW(self, pidl, buf):
                return 0

        class Ole:
            def CoTaskMemFree(self, p):
                pass

        import uuid

        def uuid_of(ref):
            return uuid.UUID(bytes_le=bytes(ctypes.string_at(ctypes.addressof(ref._obj), 16)))
        with mock.patch.object(E, "_shell_fns", lambda: (Fns(), Ole())):
            return E._read_known_folders()

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_known_folders_reads_absolute_paths(self):
        from claude_arms import _exts_win32 as E
        got = E.known_folders()  # read-only shell queries, on a thread of its own
        self.assertIsInstance(got, dict)
        for name, path in got.items():
            self.assertEqual(name, name.casefold())
            for p in (path,) if isinstance(path, str) else path:  # a merged view (library, Desktop): a tuple
                self.assertTrue(len(p) > 2 and p[1] == ":" or p.startswith("\\\\"), p)
        if got:
            self.assertIs(E.known_folders(), got)  # read once per process


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class KnownFolderBuildTest(unittest.TestCase):
    """Review #13: building the known-folder map (with a fake reader): bounded, one build thread at a time, and no
    action waits again after a build hung."""

    def setUp(self):
        import threading
        from claude_arms import _exts_win32 as E
        self.E = E
        saved = (E._known, E._known_failed_at, E._known_job, E._known_hung)
        E._reset_known()
        self.calls = []
        self.gates = []  # one Event per build: set -> that build returns its map
        self.results = []  # what each build returns (default: a map)
        self.threading = threading

        def restore():
            for g in self.gates:
                g.set()
            if E._known_job is not None:
                E._known_job[0].join(2)
            with E._known_lock:
                E._known, E._known_failed_at, E._known_job, E._known_hung = saved
        self.addCleanup(restore)
        patch = mock.patch.object(E, "_read_known_map", self.reader)
        patch.start()
        self.addCleanup(patch.stop)

    def reader(self):
        i = len(self.calls)
        self.calls.append(i)
        gate = self.gates[i] if i < len(self.gates) else None
        if gate is not None:
            gate.wait(5)
        result = self.results[i] if i < len(self.results) else {"desktop": "C:\\D"}
        if isinstance(result, Exception):
            raise result
        return result

    def builders(self):
        return [t for t in self.threading.enumerate() if t.name == "arms-known-folders" and t.is_alive()]

    def wait_idle(self):
        if self.E._known_job is not None:
            self.E._known_job[0].join(2)

    def timed(self):
        import time
        t = time.monotonic()
        got = self.E.known_folders()
        return got, time.monotonic() - t

    def test_a_hung_build_times_out_and_no_second_thread_starts_while_it_runs(self):
        E = self.E
        self.gates = [self.threading.Event()]
        with mock.patch.object(E, "KNOWN_FOLDERS_TIMEOUT", 0.2), mock.patch.object(E, "KNOWN_FOLDERS_RETRY", 0.0):
            got, took = self.timed()
            self.assertEqual(got, {})  # unknown after the timeout: a bare name fails closed
            self.assertTrue(0.15 < took < 1.0, took)
            for _ in range(20):  # retries while it is still running: unknown at once, no thread pile-up
                got, took = self.timed()
                self.assertEqual(got, {})
                self.assertLess(took, 0.05)
            self.assertEqual(self.calls, [0])
            self.assertEqual(len(self.builders()), 1)
            self.gates[0].set()  # it finishes late: its map is used
            self.wait_idle()
            self.assertEqual(E.known_folders(), {"desktop": "C:\\D"})
            self.assertEqual(self.calls, [0])

    def test_after_a_hang_a_retry_does_not_block_the_action(self):
        E = self.E
        self.gates = [self.threading.Event(), self.threading.Event()]
        self.results = [{}, {"desktop": "C:\\D"}]  # the hung build ends without a map; the retry gets one
        with mock.patch.object(E, "KNOWN_FOLDERS_TIMEOUT", 0.2), mock.patch.object(E, "KNOWN_FOLDERS_RETRY", 0.0):
            self.assertEqual(self.timed()[0], {})
            self.gates[0].set()
            self.wait_idle()
            got, took = self.timed()  # a new build starts, but is not waited for
            self.assertEqual(got, {})
            self.assertLess(took, 0.05)
            self.assertEqual(self.calls, [0, 1])
            got, took = self.timed()  # still in flight: unknown at once, no third build
            self.assertEqual((got, self.calls), ({}, [0, 1]))
            self.assertLess(took, 0.05)
            self.assertLessEqual(len(self.builders()), 1)
            self.gates[1].set()
            self.wait_idle()
            self.assertEqual(E.known_folders(), {"desktop": "C:\\D"})

    def test_a_failed_build_is_retried_only_after_the_retry_interval(self):
        E = self.E
        self.results = [RuntimeError("no shell"), {}, {"documents": "C:\\Docs"}]
        self.assertEqual(E.known_folders(), {})  # failed quickly: unknown
        for _ in range(5):
            self.assertEqual(E.known_folders(), {})
        self.assertEqual(self.calls, [0])  # not tried again within KNOWN_FOLDERS_RETRY
        with mock.patch.object(E, "KNOWN_FOLDERS_RETRY", 0.0):
            self.assertEqual(E.known_folders(), {})  # an empty map counts as a failure too
            self.assertEqual(E.known_folders(), {"documents": "C:\\Docs"})  # no hang: waited for as usual
            self.assertEqual(self.calls, [0, 1, 2])
            self.assertEqual(E.known_folders(), {"documents": "C:\\Docs"})  # read once
            self.assertEqual(self.calls, [0, 1, 2])

    def test_a_second_caller_does_not_wait_for_a_build_in_flight(self):
        E = self.E
        self.gates = [self.threading.Event()]
        first = []
        t = self.threading.Thread(target=lambda: first.append(E.known_folders()))
        t.start()
        for _ in range(100):
            if self.calls:
                break
            self.threading.Event().wait(0.01)
        got, took = self.timed()
        self.assertEqual(got, {})
        self.assertLess(took, 0.05)
        self.gates[0].set()
        t.join(5)
        self.assertEqual(first, [{"desktop": "C:\\D"}])
        self.assertEqual(self.calls, [0])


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
