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
            {"name": "Group", "control_type": 50026, "rect": [300, 450, 300, 60], "children": [row("Edit row", 310)]},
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


class IdRecordTest(unittest.TestCase):
    def test_runtime_id_text(self):
        self.assertEqual(uia.runtime_id_text([42, 197066, 4]), "r2a.301ca.4")
        self.assertEqual(uia.runtime_id_text([42, -1]), "r2a.ffffffff")
        for bad in (None, [], "x", [1, "2"], [True], list(range(40))):
            self.assertEqual(uia.runtime_id_text(bad), "")
        self.assertEqual(uia.element_record({"id": "r1.2"}, 1)["id"], "r1.2")
        self.assertEqual(uia.element_record({"id": "bad id!"}, 1)["id"], "")
        self.assertEqual(uia.normalize_query({"id": "r1.2"})["id"], "r1.2")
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
            process_name_now=lambda pid: state["process"])
        return be

    def run_query(self, be, on_screen=True, during=None, check=None):
        from claude_arms.backends.win32 import uia as WU

        def fake_query(hwnd, query, pid=0, process=""):
            if during:
                during()
            return {"elements": [], "truncated": [], "visited": 0, "skipped_foreign": 0, "errors": 0}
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
    def setUp(self):
        super().setUp()
        self.host.ui = {101: window(NOTEPAD, handle=101)}
        self.s = self.host_session()

    def at(self, **over):
        info = dict(NOTEPAD, handle=555, title="dropdown", pid=4242, owners=[101])
        info.update(over)
        self.host.point_info = lambda x, y: info

    def click(self):
        return self.s.call("click_element", {"name": "Save", "screenshot": False})

    def test_an_owned_window_of_the_same_process_is_allowed(self):
        self.at()
        self.click()
        self.assertEqual(len(self.clicks(self.host)), 1)

    def test_other_cases_stay_refused(self):
        for over in ({"pid": 5000}, {"owners": []}, {"owners": [202]}, {"owners": [999, 202]}, {"pid": None},
                     {"owners": "101"}):
            self.at(**over)
            with self.assertRaises(ToolError, msg=over) as cm:
                self.click()
            self.assertIn("covered by another window", str(cm.exception))
        self.assertFalse(self.clicks(self.host))

    def test_the_other_guards_still_apply_to_the_owned_window(self):
        self.at(process="cmd.exe", **{"class": "ConsoleWindowClass"})  # a shell, even owned by the listed window
        with self.assertRaises(ToolError):
            self.click()
        self.at(process="consent.exe")
        with self.assertRaises(ToolError):
            self.click()
        self.assertFalse(self.clicks(self.host))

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
    def tree(self, pid=200, extra=None):
        content = {"name": "Calculator", "class": "Windows.UI.Core.CoreWindow", "control_type": 50032, "pid": pid,
                   "rect": [200, 200, 400, 400], "children": [
                       dict(row("Seven", 300), pid=pid), dict(row("Equals", 400), pid=pid)]}
        out = [row("Title bar button", 250, pid=100), content]
        return out + (extra or [])

    def frame(self, tree):
        return window({"process": "ApplicationFrameHost.exe", "class": "ApplicationFrameWindow", "title": "Calculator",
                       "pid": 100}, children=tree)

    def names(self, be):
        res = be.ui_elements(uia.normalize_query({"limit": 50, "control_type": "Button"}))
        return [e["name"] for e in res["elements"]], res

    def test_the_hosted_app_is_read(self):
        be = FakeBackend()
        be.ui_procs = {200: "CalculatorApp.exe"}
        be.ui = {101: self.frame(self.tree())}
        names, res = self.names(be)
        self.assertEqual(names, ["Title bar button", "Seven", "Equals"])
        self.assertEqual(res["skipped_foreign"], 0)

    def test_only_one_hosted_process_and_only_for_the_frame_host(self):
        be = FakeBackend()
        be.ui_procs = {200: "CalculatorApp.exe", 300: "other.exe"}
        second = {"name": "Second", "class": "Windows.UI.Core.CoreWindow", "control_type": 50032, "pid": 300,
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

    def test_the_hosted_process_still_passes_the_window_checks(self):
        be = FakeBackend()
        be.ui_procs = {200: "consent.exe"}
        be.ui = {101: self.frame(self.tree())}
        names, _ = self.names(be)
        self.assertNotIn("Seven", names)
        be.ui_procs = {200: "powershell.exe"}  # a shell is refused on the host
        be.ui = {101: self.frame(self.tree())}
        res = be.ui_elements(dict(uia.normalize_query({"limit": 50}), on_screen_only=True, hide_secrets=True))
        self.assertNotIn("Seven", json.dumps(res))
        be.ui_procs = {200: ""}  # unknown program: not read
        be.ui = {101: self.frame(self.tree())}
        self.assertNotIn("Seven", self.names(be)[0])

    def test_the_predicate_alone(self):
        f = uia.make_foreign(100, "ApplicationFrameHost.exe", lambda pid: pid == 200)
        cw = {"pid": 200, "class": "Windows.UI.Core.CoreWindow"}
        self.assertFalse(f({"pid": 100}))
        self.assertTrue(f({"pid": 200}))  # content before any CoreWindow is not adopted
        self.assertFalse(f(cw))
        self.assertFalse(f({"pid": 200}))
        self.assertTrue(f({"pid": 300, "class": "Windows.UI.Core.CoreWindow"}))
        self.assertTrue(uia.make_foreign(100, "notepad.exe", lambda pid: True)(cw))
        self.assertTrue(uia.make_foreign(100, "ApplicationFrameHost.exe")(cw))  # no checker: nothing adopted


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
