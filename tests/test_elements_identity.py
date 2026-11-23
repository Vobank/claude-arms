"""UI elements, strict-review round 2: element identity (ids), refusing clicks after a partial or changed walk,
host visibility (off-monitor / transparent windows), the Win32 after-read re-check, the guest's refusal end to end,
same-process owned popups, UWP frames and the name / secret rules.

Nothing here drives a real desktop: fake backends, a fake COM array, and mocks of the Win32 calls.
"""

import ctypes
import json
import logging
import secrets
import sys
import types
import unittest
from unittest import mock

from claude_arms import uia
from claude_arms.backends.base import BackendError, Refused
from claude_arms.backends.fake import FakeBackend
from claude_arms.backends.remote import RemoteBackend
from claude_arms.guest import server as G
from claude_arms.safety import SafetyError
from claude_arms.tools import ToolError
from tests.test_elements import NOTEPAD, listing, text, window
from tests.test_session_safety import Base

BTN = 50000


def row(name, x, **kw):
    return dict({"name": name, "control_type": BTN, "rect": [x, 400, 80, 30]}, **kw)


def three():
    """Keep, a group holding "Edit row", and "Delete all" (the reviewer's repro)."""
    return [row("Keep", 300),
            {"name": "Group", "control_type": 50026, "rect": [300, 450, 300, 60], "children": [row("Edit row", 310, rect=[310, 460, 80, 30])]},
            row("Delete all", 600)]


class Clicks:
    def clicks(self, be):
        return [e for e in be.log if e["op"] == "click"]


class IdentityTest(Base, Clicks):
    def setUp(self):
        super().setUp()
        self.s = self.session()
        self.tree = three()
        self.world.be.ui = {101: window(NOTEPAD, children=self.tree)}
        self.s.call("screenshot", {})

    def listed(self, **q):
        return listing(self.s.call("list_elements", dict({"control_type": "Button"}, **q)))

    def test_every_element_has_a_stable_unique_id(self):
        first, second = self.listed(), self.listed()
        self.assertEqual([e["name"] for e in first], ["Keep", "Edit row", "Delete all"])
        ids = [e["id"] for e in first]
        self.assertEqual(len(set(ids)), 3)
        self.assertEqual(ids, [e["id"] for e in second])  # the same element, the same id, in the next walk
        for i in ids:
            self.assertTrue(uia.valid_id(i), i)

    def test_click_by_id_goes_to_that_element_even_if_the_list_shifted(self):
        shown = self.listed()
        delete_id = shown[2]["id"]
        self.tree.insert(0, row("Inserted", 100))  # the UI changed after the listing: numbers shifted
        self.s.call("click_element", {"id": delete_id, "screenshot": False})
        self.assertEqual(self.clicks(self.world.be)[-1]["x"], 640)  # "Delete all", not whatever is #3 now

    def test_a_removed_element_is_refused_not_replaced(self):
        shown = self.listed()
        edit_id = shown[1]["id"]
        del self.tree[1]  # "Edit row" is gone
        with self.assertRaises(ToolError) as cm:
            self.s.call("click_element", {"id": edit_id, "screenshot": False})
        self.assertIn("no element with that id", str(cm.exception))
        self.assertFalse(self.clicks(self.world.be))

    def test_id_with_the_wrong_expected_name_is_refused(self):
        shown = self.listed()
        with self.assertRaises(ToolError):
            self.s.call("click_element", {"id": shown[0]["id"], "expected_name": "Delete all"})
        self.s.call("click_element", {"id": shown[0]["id"], "expected_name": "Keep", "screenshot": False})
        self.assertEqual(len(self.clicks(self.world.be)), 1)

    def test_id_and_index_must_agree(self):
        shown = self.listed()
        with self.assertRaises(ToolError) as cm:
            self.s.call("click_element", {"control_type": "Button", "index": 1, "id": shown[2]["id"]})
        self.assertIn("not the element with that id", str(cm.exception))
        self.s.call("click_element", {"control_type": "Button", "index": 3, "id": shown[2]["id"],
                                      "screenshot": False})
        self.assertEqual(self.clicks(self.world.be)[-1]["x"], 640)

    def test_bad_ids_are_refused(self):
        for bad in ("../x", "a b", "x" * 500, 5):
            with self.assertRaises(ToolError, msg=bad):
                self.s.call("click_element", {"id": bad})
        self.assertFalse(self.clicks(self.world.be))

    def test_index_needs_the_name_that_was_seen(self):
        self.listed()
        with self.assertRaises(ToolError) as cm:
            self.s.call("click_element", {"control_type": "Button", "index": 2})
        self.assertIn("expected_name", str(cm.exception))
        self.assertFalse(self.clicks(self.world.be))

    def test_index_shifted_by_a_removed_element_is_refused(self):
        self.listed()
        del self.tree[1]  # now #2 is "Delete all"
        with self.assertRaises(ToolError) as cm:
            self.s.call("click_element", {"control_type": "Button", "index": 2, "expected_name": "Edit row"})
        self.assertIn("nothing was clicked", str(cm.exception))
        self.assertFalse(self.clicks(self.world.be))

    def test_reviewers_repro_a_failing_subtree_during_the_click_call(self):
        delete_id = self.listed()[2]["id"]
        be = self.world.be
        real_walk = uia.walk

        def walk(root, children, *a, **kw):
            def bad(n):
                if n.get("name") == "Group":
                    raise BackendError("gone")  # a child walk fails once during the click call
                return children(n)
            return real_walk(root, bad, *a, **kw)
        with mock.patch.object(uia, "walk", walk):
            for args in ({"control_type": "Button", "index": 2, "expected_name": "Delete all"},  # even a "match"
                         {"control_type": "Button", "index": 2, "expected_name": "Edit row"},
                         {"name": "Delete all"}, {"id": delete_id}):
                with self.assertRaises(ToolError, msg=args) as cm:
                    self.s.call("click_element", args)
                self.assertIn("could not be read completely", str(cm.exception))
        self.assertFalse(self.clicks(be))

    def test_time_and_node_budget_also_refuse(self):
        shown = self.listed()
        for cut in ("time", "nodes"):
            real = uia.walk

            def walk(*a, _cut=cut, **kw):
                res = real(*a, **kw)
                res["truncated"].append(_cut)
                return res
            with mock.patch.object(uia, "walk", walk):
                with self.assertRaises(ToolError, msg=cut):
                    self.s.call("click_element", {"id": shown[2]["id"]})
        self.assertFalse(self.clicks(self.world.be))

    def test_a_lone_match_from_a_depth_limited_walk_is_refused(self):
        self.tree[1]["children"][0]["children"] = [row("Deep", 400)]
        with self.assertRaises(ToolError) as cm:
            self.s.call("click_element", {"name": "Keep", "max_depth": 2})
        self.assertIn("stopped early", str(cm.exception))
        self.assertFalse(self.clicks(self.world.be))
        self.s.call("click_element", {"name": "Keep", "max_depth": 8, "screenshot": False})
        self.assertEqual(len(self.clicks(self.world.be)), 1)

    def test_the_id_is_carried_by_the_guest_protocol_too(self):
        logging.getLogger("claude_arms.guest").setLevel(logging.CRITICAL)
        token = secrets.token_urlsafe(32)
        fb = FakeBackend()
        fb.ui = {101: window(NOTEPAD, children=three())}
        srv = G.make_server(fb, token, "127.0.0.1", 0)
        G.serve_in_thread(srv)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        be = RemoteBackend("http://127.0.0.1:%d" % srv.server_address[1], token)
        res = be.ui_elements(uia.normalize_query({"control_type": "Button"}))
        ids = [e["id"] for e in res["elements"]]
        self.assertEqual(len(set(ids)), 3)
        only = be.ui_elements(uia.normalize_query({"id": ids[2]}))
        self.assertEqual([e["name"] for e in only["elements"]], ["Delete all"])
        with self.assertRaises(BackendError):
            be.ui_elements({"id": "../x", "timeout": 4.0})  # not normalised: the guest answers 400


class PositionalIdTest(Base, Clicks):
    """Legacy Win32 controls (list boxes, tabs, menus) have positional runtime ids: (..., 0xfffffffc, index)."""

    def setUp(self):
        super().setUp()
        self.s = self.session()
        self.items = [dict(row(n, 300 + 100 * i), control_type=50007, positional=True)
                      for i, n in enumerate(("Alpha", "Beta", "Gamma"))]
        self.world.be.ui = {101: window(NOTEPAD, children=self.items)}
        self.s.call("screenshot", {})

    def ids(self):
        return {e["name"]: e["id"] for e in listing(self.s.call("list_elements", {}))}

    def test_deleting_item_zero_does_not_send_the_old_id_to_the_neighbour(self):
        before = self.ids()
        del self.items[0]  # Beta is now item 0, Gamma item 1 - and Gamma's runtime id is the old id of Beta
        after = self.ids()
        self.assertEqual(before["Beta"].split("-")[0], after["Gamma"].split("-")[0])  # the shift is real ...
        self.assertNotEqual(before["Beta"], after["Gamma"])                          # ... the id still differs
        with self.assertRaises(ToolError) as cm:
            self.s.call("click_element", {"id": before["Beta"], "screenshot": False})
        self.assertIn("no element with that id", str(cm.exception))
        self.assertFalse(self.clicks(self.world.be))
        for name in ("Beta", "Gamma"):  # a fresh listing's ids work
            self.s.call("click_element", {"id": after[name], "screenshot": False})
        self.assertEqual([c["x"] for c in self.clicks(self.world.be)], [440, 540])

    def test_a_renamed_element_with_the_same_runtime_id_is_refused(self):
        before = self.ids()
        self.items[1]["name"] = "Delete everything"
        with self.assertRaises(ToolError):
            self.s.call("click_element", {"id": before["Beta"], "screenshot": False})
        self.items[1]["name"] = "Beta"
        self.items[1]["class"] = "Other"
        with self.assertRaises(ToolError):
            self.s.call("click_element", {"id": before["Beta"], "screenshot": False})
        self.assertFalse(self.clicks(self.world.be))
        del self.items[1]["class"]
        self.s.call("click_element", {"id": before["Beta"], "screenshot": False})  # unchanged: fine
        self.assertEqual(len(self.clicks(self.world.be)), 1)

    def test_inserting_at_the_front_is_refused_too(self):
        before = self.ids()
        self.items.insert(0, dict(row("New", 200), control_type=50007, positional=True))
        with self.assertRaises(ToolError):  # Gamma's old runtime id now belongs to Beta
            self.s.call("click_element", {"id": before["Gamma"], "screenshot": False})
        self.assertFalse(self.clicks(self.world.be))


class IdRecordTest(unittest.TestCase):
    def test_the_longest_runtime_id_still_fits(self):
        rid = [0xFFFFFFF0 + i for i in range(16)]
        rec = uia.element_record({"runtime_id": rid, "name": "x", "control_type": BTN}, 1)
        self.assertEqual(len(rec["id"]), 1 + 16 * 8 + 15 + 1 + uia.ID_HASH_LEN)
        self.assertLessEqual(len(rec["id"]), uia.MAX_ID)
        self.assertTrue(uia.valid_id(rec["id"]))
        self.assertEqual(uia.normalize_query({"id": rec["id"]})["id"], rec["id"])
        self.assertFalse(uia.valid_id("r" + "f" * uia.MAX_ID))  # still strict: too long
        for bad in ("r1.2 ", "r1.2/x", "r1.2\n", "", "\u00e9"):
            self.assertFalse(uia.valid_id(bad), bad)

    def test_the_hash_binds_type_automation_id_name_and_class(self):
        base = dict(runtime_id=[42, 7], name="n", automation_id="a", control_type=BTN, **{"class": "c"})
        ref = uia.element_record(base, 1)["id"]
        self.assertEqual(ref, uia.element_record(dict(base), 5)["id"])  # stable
        for change in ({"name": "m"}, {"automation_id": "b"}, {"class": "d"}, {"control_type": 50002}):
            self.assertNotEqual(ref, uia.element_record(dict(base, **change), 1)["id"], change)
        self.assertEqual(uia.element_record({"runtime_id": []}, 1)["id"], "")  # no runtime id, no id
        self.assertTrue(ref.startswith("r2a.7-"))

    def test_runtime_id_text(self):
        self.assertEqual(uia.runtime_id_text([42, 197066, 4]), "r2a.301ca.4")
        self.assertEqual(uia.runtime_id_text([42, -1]), "r2a.ffffffff")
        for bad in (None, [], "x", [1, "2"], [True], list(range(40))):
            self.assertEqual(uia.runtime_id_text(bad), "")
        self.assertEqual(uia.element_record({"id": "r1.2-ab"}, 1)["id"], "r1.2-ab")
        self.assertEqual(uia.element_record({"id": "bad id!"}, 1)["id"], "")
        self.assertEqual(uia.normalize_query({"id": "r1.2-ab"})["id"], "r1.2-ab")
        with self.assertRaises(ValueError):
            uia.normalize_query({"id": "no spaces"})


class VisibleNameTest(Base):
    TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" * 2

    def test_a_name_filter_matches_only_the_shown_text(self):
        long_name = "x" * 160 + " needle"
        self.world.be.ui = {101: window(NOTEPAD, children=[row(long_name, 300)])}
        s = self.session()
        self.assertEqual(listing(s.call("list_elements", {"name": "needle"})), [])
        self.assertEqual(len(listing(s.call("list_elements", {"name": "xxxx"}))), 1)
        s.call("screenshot", {})
        with self.assertRaises(ToolError):
            s.call("click_element", {"name": "needle"})

    def test_a_secret_straddling_the_cut_is_hidden_on_the_host(self):
        name = "y" * 140 + " " + self.TOKEN  # the first 150 characters hold only the start of the token
        self.host.ui = {101: window(NOTEPAD, children=[row(name, 300), row("Plain", 400)])}
        s = self.host_session()
        out = listing(s.call("list_elements", {}))
        self.assertEqual([e["name"] for e in out], [uia.HIDDEN_NAME, "Plain"])
        self.assertNotIn("ghp_", text(s.call("list_elements", {})))
        self.assertEqual(listing(s.call("list_elements", {"name": "ghp_"})), [])
        # the world hides nothing
        self.world.be.ui = {101: window(NOTEPAD, children=[row(name, 300)])}
        self.assertIn("ghp_", text(self.session().call("list_elements", {})))


class HostVisibilityTest(Base):
    def test_off_monitor_and_transparent_windows_are_refused_on_the_host(self):
        for flag in ("off_monitor", "transparent"):
            win = window(NOTEPAD)
            win[flag] = True
            self.host.ui = {101: win}
            self.world.be.ui = {101: dict(win)}
            with self.assertRaises(ToolError, msg=flag):
                self.host_session().call("list_elements", {"handle": 101})
            self.assertTrue(listing(self.session().call("list_elements", {"handle": 101})), flag)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_win32_rules(self):
        from claude_arms.backends.win32 import windows
        base = dict(IsWindow=True, IsWindowVisible=True, IsIconic=False)
        with mock.patch.multiple(windows.api, **{k: mock.Mock(return_value=v) for k, v in base.items()}), \
                mock.patch.object(windows, "_cloaked", return_value=False):
            with mock.patch.object(windows, "_off_every_monitor", return_value=True), \
                    mock.patch.object(windows, "_fully_transparent", return_value=False):
                with self.assertRaises(SafetyError) as cm:
                    windows.ensure_on_screen(1)
                self.assertIn("outside every monitor", str(cm.exception))
            with mock.patch.object(windows, "_off_every_monitor", return_value=False), \
                    mock.patch.object(windows, "_fully_transparent", return_value=True):
                with self.assertRaises(SafetyError) as cm:
                    windows.ensure_on_screen(1)
                self.assertIn("transparent", str(cm.exception))
            with mock.patch.object(windows, "_off_every_monitor", return_value=False), \
                    mock.patch.object(windows, "_fully_transparent", return_value=False):
                windows.ensure_on_screen(1)

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_win32_probes(self):
        from claude_arms.backends.win32 import windows
        with mock.patch.object(windows, "_rect", return_value=[-30000, -30000, 300, 200]), \
                mock.patch.object(windows.api, "MonitorFromRect", return_value=0):
            self.assertTrue(windows._off_every_monitor(1))
        with mock.patch.object(windows, "_rect", return_value=[10, 10, 300, 200]), \
                mock.patch.object(windows.api, "MonitorFromRect", return_value=77):
            self.assertFalse(windows._off_every_monitor(1))

        def attrs(alpha, flags, ok=1):
            def fn(hwnd, key, a, f):
                a._obj.value, f._obj.value = alpha, flags
                return ok
            return fn
        with mock.patch.object(windows.api, "GetWindowLongW", return_value=windows.api.WS_EX_LAYERED):
            with mock.patch.object(windows.api, "GetLayeredWindowAttributes", side_effect=attrs(0, 2)):
                self.assertTrue(windows._fully_transparent(1))
            with mock.patch.object(windows.api, "GetLayeredWindowAttributes", side_effect=attrs(0, 1)):
                self.assertFalse(windows._fully_transparent(1))  # alpha not in use
            with mock.patch.object(windows.api, "GetLayeredWindowAttributes", side_effect=attrs(7, 2)):
                self.assertTrue(windows._fully_transparent(1))  # drawn at 7/255: not visible to a person
            with mock.patch.object(windows.api, "GetLayeredWindowAttributes", side_effect=attrs(8, 2)):
                self.assertFalse(windows._fully_transparent(1))
            with mock.patch.object(windows.api, "GetLayeredWindowAttributes", side_effect=attrs(200, 2)):
                self.assertFalse(windows._fully_transparent(1))
            with mock.patch.object(windows.api, "GetLayeredWindowAttributes", side_effect=attrs(0, 2, 0)):
                self.assertFalse(windows._fully_transparent(1))  # per-pixel alpha: cannot be asked
        with mock.patch.object(windows.api, "GetWindowLongW", return_value=0):
            self.assertFalse(windows._fully_transparent(1))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_cloaked_fails_closed_on_the_host_only(self):
        from claude_arms.backends.win32 import windows
        with mock.patch.object(windows.api, "DwmGetWindowAttribute", return_value=1):  # the call fails
            self.assertFalse(windows._cloaked(1))  # a window list keeps the window
            self.assertTrue(windows._cloaked(1, fail_closed=True))
        with mock.patch.object(windows.api, "DwmGetWindowAttribute", None):
            self.assertFalse(windows._cloaked(1))
            self.assertTrue(windows._cloaked(1, fail_closed=True))


class AfterReadTest(Base):
    def test_fake_rechecks_after_the_read(self):
        be = self.world.be
        win = window(NOTEPAD)
        be.ui = {101: win}
        s = self.session()
        be.ui_hook = lambda: win["info"].update(process="consent.exe")  # becomes a security prompt
        with self.assertRaises(ToolError):
            s.call("list_elements", {})
        be.ui_hook = None
        win["info"].update(process="notepad.exe")
        be.ui_hook = lambda: be.ui.update({101: dict(win)})  # replaced by another window object (a reused handle)
        with self.assertRaises(ToolError) as cm:
            s.call("list_elements", {})
        self.assertIn("changed while", str(cm.exception))

    def test_fake_host_rechecks_visibility_after_the_read(self):
        win = window(NOTEPAD)
        self.host.ui = {101: win}
        self.host.ui_hook = lambda: win.update(minimized=True)
        with self.assertRaises(ToolError) as cm:
            self.host_session().call("list_elements", {})
        self.assertIn("cannot see it", str(cm.exception))


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Win32AfterReadTest(unittest.TestCase):
    """Win32Backend.ui_elements with injected fakes for the window functions and the COM query."""

    def make(self, **over):
        from claude_arms.backends.win32 import Win32Backend
        be = Win32Backend.__new__(Win32Backend)
        state = {"alive": True, "pid": 4242, "process": "notepad.exe", "screen_checks": 0}
        state.update(over)
        self.state = state

        def thread_process(h):
            return 1, state["pid"]

        def ensure(h):
            state["screen_checks"] += 1
            if state.get("hide_after") and state["screen_checks"] > 1:
                raise SafetyError("hidden now")
        be._api = types.SimpleNamespace(IsWindow=lambda h: state["alive"])
        be._windows = types.SimpleNamespace(
            ui_window=lambda h, t, p: 101, ensure_on_screen=ensure,
            window_info=lambda h: {"process": "notepad.exe", "class": "Notepad", "title": "t"},
            _thread_process=thread_process, _rect=lambda h: [0, 0, 10, 10],
            process_name_now=lambda pid: state["process"],
            hosted_hwnd_info=lambda h, frame: state.get("hosted_info"))
        return be

    def run_query(self, be, on_screen=True, during=None, check=None, hosted=None):
        from claude_arms.backends.win32 import uia as WU

        def fake_query(hwnd, query, pid=0, process=""):
            if during:
                during()
            return {"elements": [], "truncated": [], "visited": 0, "skipped_foreign": 0, "errors": 0,
                    "hosted": hosted or []}
        with mock.patch.object(WU, "run_query", fake_query):
            return be.ui_elements({"on_screen_only": on_screen}, window_check=check)

    def test_untouched_window_passes_and_checks_twice(self):
        checks = []
        be = self.make()
        res = self.run_query(be, check=checks.append)
        self.assertEqual(res["window"]["pid"], 4242)
        self.assertEqual(len(checks), 2)  # before and after the read
        self.assertEqual(self.state["screen_checks"], 2)

    def test_a_closed_window_discards_the_answer(self):
        be = self.make()
        with self.assertRaises(BackendError) as cm:
            self.run_query(be, during=lambda: self.state.update(alive=False))
        self.assertIn("changed while", str(cm.exception))

    def test_a_replaced_window_pid_discards_the_answer(self):
        be = self.make()
        with self.assertRaises(BackendError):
            self.run_query(be, during=lambda: self.state.update(pid=9999))

    def test_the_window_check_runs_again_with_the_program_now(self):
        be = self.make()
        seen = []

        def check(info):
            seen.append(info["process"])
            if info["process"] == "consent.exe":
                raise SafetyError("security prompt")
        with self.assertRaises(SafetyError):
            self.run_query(be, during=lambda: self.state.update(process="consent.exe"), check=check)
        self.assertEqual(seen, ["notepad.exe", "consent.exe"])

    def test_an_adopted_uwp_window_is_rechecked_after_the_read(self):
        good = {"pid": 200, "process": "CalculatorApp.exe", "class": "Windows.UI.Core.CoreWindow", "title": "Calc",
                "child_of_frame": True}
        seen = []

        def check(info):
            seen.append((info["process"], info["class"], info["title"]))
            if info["process"] == "consent.exe":
                raise SafetyError("security prompt")
        res = self.run_query(self.make(hosted_info=good), check=check, hosted=[[200, 900]])
        self.assertNotIn("hosted", res)
        self.assertEqual(seen[-1], ("CalculatorApp.exe", "Windows.UI.Core.CoreWindow", "Calc"))  # real class / title
        for bad in (None, dict(good, child_of_frame=False), dict(good, pid=1),
                    dict(good, process="ApplicationFrameHost.exe")):
            with self.assertRaises(BackendError, msg=bad):  # gone, moved, replaced, or the frame host itself
                self.run_query(self.make(hosted_info=bad), hosted=[[200, 900]])
        with self.assertRaises(SafetyError):
            self.run_query(self.make(hosted_info=dict(good, process="consent.exe")), check=check, hosted=[[200, 900]])

    def test_the_host_rechecks_that_the_window_is_still_on_screen(self):
        be = self.make(hide_after=True)
        with self.assertRaises(SafetyError):
            self.run_query(be)
        be = self.make(hide_after=True)
        self.run_query(be, on_screen=False)  # the world does not apply it


class RemoteRefusalTest(unittest.TestCase):
    def test_a_guest_refusal_is_a_refused_not_a_plain_failure(self):
        logging.getLogger("claude_arms.guest").setLevel(logging.CRITICAL)
        token = secrets.token_urlsafe(32)
        fb = FakeBackend()
        fb.ui = {101: window({"process": "consent.exe", "class": "X", "title": "UAC"})}
        srv = G.make_server(fb, token, "127.0.0.1", 0)
        G.serve_in_thread(srv)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        be = RemoteBackend("http://127.0.0.1:%d" % srv.server_address[1], token)
        with self.assertRaises(Refused) as cm:
            be.ui_elements(uia.normalize_query({}))
        self.assertIn("security prompt", str(cm.exception))
        # ... and a refusal after the read (the window turned into a prompt meanwhile) too
        fb.ui = {101: window(NOTEPAD)}
        fb.ui_hook = lambda: fb.ui[101]["info"].update(process="consent.exe")
        with self.assertRaises(Refused):
            be.ui_elements(uia.normalize_query({}))


class OwnedPopupTest(Base, Clicks):
    """An owned window of the listed one is only "the listed window's own" for elements that live IN it."""

    def setUp(self):
        super().setUp()
        self.main = [row("Save", 300), row("Other", 500)]
        self.inside = [row("Save", 300, hwnd=555), row("Other", 500)]
        self.host.ui = {101: window(NOTEPAD, handle=101, children=self.main)}
        self.s = self.host_session()

    def at(self, **over):
        info = dict(NOTEPAD, handle=555, title="dropdown", pid=4242, owners=[101])
        info.update(over)
        self.host.point_info = lambda x, y: info

    def popup_listed(self):
        self.host.ui = {101: window(NOTEPAD, handle=101, children=self.inside)}

    def click(self):
        return self.s.call("click_element", {"name": "Save", "screenshot": False})

    def test_an_element_inside_the_owned_popup_is_allowed(self):
        self.popup_listed()
        self.at()
        self.click()
        self.assertEqual(len(self.clicks(self.host)), 1)

    def test_a_popup_over_an_element_of_the_main_window_is_refused(self):
        # Notepad's own "Save changes?" box over a listed element: same process, owned by the listed window ...
        self.at(title="Notepad - Save changes?")
        with self.assertRaises(ToolError) as cm:
            self.click()
        self.assertIn("covered by another window", str(cm.exception))
        self.assertIn("Save changes?", str(cm.exception))  # ... named, so the model can list it
        self.assertFalse(self.clicks(self.host))

    def test_the_popup_at_the_point_must_be_the_elements_own_window(self):
        self.popup_listed()
        self.at(handle=556)  # a different owned window over the popup's element
        with self.assertRaises(ToolError):
            self.click()
        self.at(handle=101)  # the main window at the point while the element lives in a popup
        with self.assertRaises(ToolError):
            self.click()
        self.assertFalse(self.clicks(self.host))

    def test_other_cases_stay_refused(self):
        self.popup_listed()
        for over in ({"pid": 5000}, {"owners": []}, {"owners": [202]}, {"owners": [999, 202]}, {"pid": None},
                     {"owners": "101"}):
            self.at(**over)
            with self.assertRaises(ToolError, msg=over) as cm:
                self.click()
            self.assertIn("covered by another window", str(cm.exception))
        self.assertFalse(self.clicks(self.host))

    def test_the_other_guards_still_apply_to_the_owned_window(self):
        self.popup_listed()
        self.at(process="cmd.exe", **{"class": "ConsoleWindowClass"})  # a shell, even owned by the listed window
        with self.assertRaises(ToolError):
            self.click()
        self.at(process="consent.exe")
        with self.assertRaises(ToolError):
            self.click()
        self.assertFalse(self.clicks(self.host))

    def test_an_unknown_element_window_never_gets_the_popup_allowance(self):
        # no handle known for the element: the walk fills in the listed window's, so a popup at the point covers it
        self.host.ui = {101: window(NOTEPAD, handle=101, children=[dict(row("Save", 300), hwnd=0)])}
        self.at()
        with self.assertRaises(ToolError):
            self.click()

    def test_the_walk_carries_the_nearest_known_window_down(self):
        tree = [{"name": "Popup list", "control_type": 50008, "rect": [200, 380, 400, 200], "hwnd": 555,
                 "children": [row("Save", 300)]}, row("Other", 500)]
        self.host.ui = {101: window(NOTEPAD, handle=101, children=tree)}
        out = listing(self.s.call("list_elements", {}))
        self.assertEqual([e["name"] for e in out], ["Popup list", "Save", "Other"])
        self.at()
        self.click()  # "Save" inherits 555 from the list that holds it
        self.assertEqual(len(self.clicks(self.host)), 1)

    def test_unowned_combolbox_and_menu_of_the_same_process_are_allowed(self):
        for cls in ("ComboLBox", "#32768"):
            self.popup_listed()
            self.at(owners=[], **{"class": cls})
            self.click()
        self.assertEqual(len(self.clicks(self.host)), 2)

    def test_unowned_popups_stay_refused_when_not_safe(self):
        self.popup_listed()
        for over in ({"pid": 5000}, {"handle": 556}, {"process": "consent.exe"}, {"class": "Foo", "owners": []}):
            self.at(**dict({"owners": [], "class": "ComboLBox"}, **over))
            with self.assertRaises(ToolError, msg=over):
                self.click()
        self.assertFalse(self.clicks(self.host))
        self.host.ui = {101: window(NOTEPAD, handle=101, children=self.main)}  # element of the main window
        self.at(owners=[], **{"class": "ComboLBox"})
        with self.assertRaises(ToolError) as cm:
            self.click()
        self.assertIn("class ComboLBox", str(cm.exception))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_win32_reports_pid_and_owners(self):
        from claude_arms.backends.win32 import windows
        owners = {55: 44, 44: 33, 33: 0}
        with mock.patch.object(windows.api, "WindowFromPoint", return_value=55), \
                mock.patch.object(windows.api, "GetAncestor", return_value=55), \
                mock.patch.object(windows, "window_info", return_value={"process": "notepad.exe", "class": "x"}), \
                mock.patch.object(windows, "_thread_process", return_value=(1, 4242)), \
                mock.patch.object(windows, "_owner", side_effect=lambda h: owners.get(int(h), 0)):
            info = windows.window_info_at(1, 2)
        self.assertEqual((info["handle"], info["pid"], info["owners"]), (55, 4242, [44, 33]))
        with mock.patch.object(windows, "_owner", side_effect=lambda h: 55 if int(h) == 55 else 55):
            self.assertEqual(windows._owner_chain(55), [])  # a cycle back to itself


class UwpFrameTest(Base):
    CW = "Windows.UI.Core.CoreWindow"

    def tree(self, pid=200, extra=None, hwnd=900):
        content = {"name": "Calculator", "class": self.CW, "control_type": 50032, "pid": pid, "native_hwnd": hwnd,
                   "rect": [200, 200, 400, 400], "children": [
                       dict(row("Seven", 300), pid=pid), dict(row("Equals", 400), pid=pid)]}
        out = [row("Title bar button", 250, pid=100), content]
        return out + (extra or [])

    def hosted(self, be, **over):
        """The real windows of the hosted app (frame handle 101)."""
        be.ui_procs = {200: "CalculatorApp.exe", 300: "other.exe"}
        be.ui_hwnds = {900: dict({"class": self.CW, "title": "Calculator", "process": "CalculatorApp.exe", "pid": 200,
                                  "parent": 101}, **over),
                       901: {"class": self.CW, "title": "Other", "process": "other.exe", "pid": 300, "parent": 101}}
        return be

    def frame(self, tree):
        return window({"process": "ApplicationFrameHost.exe", "class": "ApplicationFrameWindow", "title": "Calculator",
                       "pid": 100}, children=tree)

    def names(self, be):
        res = be.ui_elements(uia.normalize_query({"limit": 50, "control_type": "Button"}))
        return [e["name"] for e in res["elements"]], res

    def test_the_hosted_app_is_read(self):
        be = self.hosted(FakeBackend())
        be.ui = {101: self.frame(self.tree())}
        names, res = self.names(be)
        self.assertEqual(names, ["Title bar button", "Seven", "Equals"])
        self.assertEqual(res["skipped_foreign"], 0)

    def test_only_one_hosted_process_and_only_for_the_frame_host(self):
        be = self.hosted(FakeBackend())
        second = {"name": "Second", "class": self.CW, "control_type": 50032, "pid": 300, "native_hwnd": 901,
                  "children": [dict(row("Sneaky", 500), pid=300)]}
        be.ui = {101: self.frame(self.tree(extra=[second]))}
        names, res = self.names(be)
        self.assertNotIn("Sneaky", names)
        self.assertEqual(res["skipped_foreign"], 1)
        # an ordinary app window never adopts a foreign "CoreWindow"
        be.ui = {101: window(NOTEPAD, children=self.tree())}
        names, _ = self.names(be)
        self.assertEqual(names, [])  # pid 100 differs from notepad's 4242 and 200 is foreign
        # a frame whose content is not a CoreWindow keeps the old rule
        plain = self.tree()
        plain[1]["class"] = "Chrome_WidgetWin_1"
        be.ui = {101: self.frame(plain)}
        names, _ = self.names(be)
        self.assertNotIn("Seven", names)

    def test_adoption_needs_the_real_window_to_be_a_child_of_this_frame(self):
        for over in ({"parent": 999}, {"parent": 0}, {"pid": 300}, {"process": "ApplicationFrameHost.exe"}):
            be = self.hosted(FakeBackend(), **over)
            be.ui = {101: self.frame(self.tree())}
            self.assertNotIn("Seven", self.names(be)[0], over)
        be = self.hosted(FakeBackend())
        be.ui = {101: self.frame(self.tree(hwnd=777))}  # a window nobody can look at
        self.assertNotIn("Seven", self.names(be)[0])
        be.ui = {101: self.frame(self.tree(hwnd=None))}  # no window handle at all
        self.assertNotIn("Seven", self.names(be)[0])

    def test_a_lookalike_cannot_be_adopted_in_walk_order(self):
        # a CoreWindow of another process comes first in tree order but is not a child of this frame: it is skipped
        # and does not take the one adoption away from the real app
        be = self.hosted(FakeBackend())
        be.ui_hwnds[901]["parent"] = 5555
        fake = {"name": "Lookalike", "class": self.CW, "control_type": 50032, "pid": 300, "native_hwnd": 901,
                "children": [dict(row("Sneaky", 500), pid=300)]}
        be.ui = {101: self.frame([fake] + self.tree())}
        names, res = self.names(be)
        self.assertEqual(names, ["Title bar button", "Seven", "Equals"])
        self.assertEqual(res["skipped_foreign"], 1)

    def test_the_hosted_process_still_passes_the_window_checks(self):
        be = self.hosted(FakeBackend())
        be.ui_hwnds[900]["process"] = "consent.exe"
        be.ui = {101: self.frame(self.tree())}
        names, _ = self.names(be)
        self.assertNotIn("Seven", names)
        be = self.hosted(FakeBackend(), process="powershell.exe")  # a shell is refused on the host
        be.ui = {101: self.frame(self.tree())}
        res = be.ui_elements(dict(uia.normalize_query({"limit": 50}), on_screen_only=True, hide_secrets=True))
        self.assertNotIn("Seven", json.dumps(res))
        be = self.hosted(FakeBackend(), process="")  # unknown program: not read
        be.ui_procs = {}
        be.ui = {101: self.frame(self.tree())}
        self.assertNotIn("Seven", self.names(be)[0])

    def test_the_real_class_and_title_are_what_the_window_check_sees(self):
        # a shell hiding behind a CoreWindow-looking element: its REAL class is a console's
        be = self.hosted(FakeBackend(), process="cmd.exe", **{"class": "ConsoleWindowClass"})
        be.ui = {101: self.frame(self.tree())}
        res = be.ui_elements(dict(uia.normalize_query({"limit": 50}), on_screen_only=True, hide_secrets=True))
        self.assertNotIn("Seven", json.dumps(res))

    def test_the_adopted_process_is_rechecked_after_the_read(self):
        from claude_arms.safety import check_ui_window
        calls = []

        def make():
            be = self.hosted(FakeBackend())
            be.ui = {101: self.frame(self.tree())}
            calls.clear()
            be.ui_hook = lambda: calls.append(1) or (len(calls) >= 3 and change(be))
            return be

        def run(be):
            return be.ui_elements(uia.normalize_query({"limit": 50}),
                                  window_check=lambda info: check_ui_window(info, False, None))
        # the app turns into a security prompt while its elements are read (after it was adopted)
        change = lambda be: be.ui_hwnds[900].update(process="consent.exe")  # noqa: E731
        with self.assertRaises(SafetyError):
            run(make())
        # or its window is moved out of the frame / replaced
        change = lambda be: be.ui_hwnds[900].update(parent=4)  # noqa: E731
        with self.assertRaises(BackendError):
            run(make())
        change = lambda be: None  # noqa: E731
        self.assertIn("Seven", json.dumps(run(make())))

    def test_the_predicate_alone(self):
        ok = lambda pid, hwnd: (pid, hwnd) == (200, 900)  # noqa: E731
        f = uia.make_foreign(100, "ApplicationFrameHost.exe", ok)
        cw = {"pid": 200, "class": self.CW, "native_hwnd": 900}
        self.assertFalse(f({"pid": 100}))
        self.assertTrue(f({"pid": 200}))  # content before any CoreWindow is not adopted
        self.assertTrue(f(dict(cw, native_hwnd=901)))  # its window is not accepted
        self.assertTrue(f({"pid": 200, "class": self.CW}))  # no window handle
        self.assertEqual(f.adopted, [])
        self.assertFalse(f(cw))
        self.assertEqual(f.adopted, [(200, 900)])
        self.assertFalse(f({"pid": 200}))
        self.assertTrue(f({"pid": 300, "class": self.CW, "native_hwnd": 900}))
        self.assertTrue(uia.make_foreign(100, "notepad.exe", ok)(cw))
        self.assertTrue(uia.make_foreign(100, "ApplicationFrameHost.exe")(cw))  # no checker: nothing adopted
        self.assertTrue(uia.make_foreign(100, "ApplicationFrameHost.exe", lambda *a: 1 / 0)(cw))  # a failing checker


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class Win32ChildrenTest(unittest.TestCase):
    """_children over a fake IUIAutomationElementArray: a GetElement that fails is an error, not silence."""

    def test_failed_get_element_is_counted(self):
        from claude_arms.backends.win32 import uia as WU
        arr_type = WU.IUIAUTOMATIONELEMENTARRAY
        vtbl = (ctypes.c_void_p * len(arr_type))()
        keep = []
        W = ctypes.wintypes

        def put(name, proto, fn):
            cb = proto(fn)
            keep.append(cb)
            vtbl[WU.vindex(arr_type, name)] = ctypes.cast(cb, ctypes.c_void_p).value
        put("get_Length", ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)),
            lambda this, out: (out.__setitem__(0, 3), 0)[1])

        def get_element(this, i, out):
            if i == 1:
                return -2147467259
            out[0] = 0x1000 + i
            return 0
        put("GetElement", ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int,
                                             ctypes.POINTER(ctypes.c_void_p)), get_element)
        put("Release", ctypes.WINFUNCTYPE(W.ULONG, ctypes.c_void_p), lambda this: 0)
        obj = ctypes.c_void_p(ctypes.addressof(vtbl))
        keep += [vtbl, obj]
        stats = {"errors": 0}
        with mock.patch.object(WU, "_out_ptr", return_value=ctypes.addressof(obj)):
            kids = WU._children(1, 2, 3, stats)
        self.assertEqual(kids, [0x1000, 0x1002])
        self.assertEqual(stats["errors"], 1)


if __name__ == "__main__":
    unittest.main()


class HiddenIdentityTest(Base, Clicks):
    """Round 4: secret-looking names are hashed unredacted under a per-process key; unowned drop-downs."""
    SECRETS = ("sk-ant-AAAAAAAAAAAAAAAAAAAAAAAAAAAA1", "sk-ant-BBBBBBBBBBBBBBBBBBBBBBBBBBBB2",
               "sk-ant-CCCCCCCCCCCCCCCCCCCCCCCCCCCC3")

    def setUp(self):
        super().setUp()
        self.tree = [{"name": n, "control_type": 50007, "rect": [300, 400 + 30 * i, 200, 25],
                      "runtime_id": [42, 7, 0xFFFFFFFC, i]} for i, n in enumerate(self.SECRETS)]
        self.host.ui = {101: window(NOTEPAD, handle=101, children=self.tree)}
        self.s = self.host_session()

    def test_hidden_names_get_distinct_ids_and_a_stale_id_is_refused(self):
        shown = listing(self.s.call("list_elements", {"control_type": "ListItem"}))
        self.assertEqual({e["name"] for e in shown}, {uia.HIDDEN_NAME})
        ids = [e["id"] for e in shown]
        self.assertEqual(len(set(ids)), 3)
        old_b = ids[1]
        del self.tree[0]  # LB_DELETESTRING 0: positions shift
        for i, node in enumerate(self.tree):
            node["runtime_id"] = [42, 7, 0xFFFFFFFC, i]
            node["rect"] = [300, 400 + 30 * i, 200, 25]
        with self.assertRaises(ToolError) as cm:
            self.s.call("click_element", {"id": old_b, "screenshot": False})
        self.assertIn("no element with that id", str(cm.exception))
        self.assertFalse(self.clicks(self.host))

    def test_the_hash_depends_on_the_process_key_and_not_on_the_redacted_text(self):
        from claude_arms import safety
        args = ("r1.2", "ListItem", "", self.SECRETS[0], "")
        a = uia.element_id(*args)
        self.assertEqual(a, uia.element_id(*args))
        self.assertNotEqual(a, uia.element_id("r1.2", "ListItem", "", uia.HIDDEN_NAME, ""))
        with mock.patch.object(safety, "_HASH_KEY", b"k" * 32):
            self.assertNotEqual(a, uia.element_id(*args))
        import hashlib
        unkeyed = hashlib.sha256(chr(31).join(args[1:]).encode()).hexdigest()[:uia.ID_HASH_LEN]
        self.assertNotEqual(a, "r1.2-" + unkeyed)  # not brute-forceable without the key

    def test_the_tail_beyond_the_name_limit_is_part_of_the_identity(self):
        long_a = "x" * (uia.NAME_LIMIT + 50) + "A"
        long_b = "x" * (uia.NAME_LIMIT + 50) + "B"
        ra = uia.element_record({"name": long_a, "control_type": 50000, "runtime_id": [1]}, 1)
        rb = uia.element_record({"name": long_b, "control_type": 50000, "runtime_id": [1]}, 1)
        self.assertNotEqual(ra["id"], rb["id"])

