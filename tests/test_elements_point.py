"""UI elements, strict-review round 5: the click point is checked with UI Automation (a sibling control or a web
modal drawn over a still-listed element is refused), and the audit fingerprint no longer doubles as an oracle for
element ids. Fake backends, a fake COM layer, and the guest protocol over loopback - no real desktop.
"""

import hashlib
import hmac
import logging
import secrets
import unittest
from unittest import mock

from claude_arms import safety as S, uia
from claude_arms.backends.base import BackendError
from claude_arms.backends.fake import FakeBackend
from claude_arms.backends.remote import RemoteBackend
from claude_arms.guest import server as G
from claude_arms.tools import ToolError
from tests.test_elements import NOTEPAD, listing, window
from tests.test_elements_identity import Clicks, row
from tests.test_session_safety import Base


def overlap_tree():
    """"Over" is drawn over "Under" (same rectangle, later sibling); "Inner" lies inside "Box"."""
    return [row("Under", 300), row("Over", 300),
            {"name": "Box", "control_type": 50026, "rect": [300, 500, 200, 60],
             "children": [row("Inner", 310, rect=[310, 510, 60, 20])]}]


class PointCheckTest(Base, Clicks):
    def setUp(self):
        super().setUp()
        self.s = self.session()
        self.world.be.ui = {101: window(NOTEPAD, children=overlap_tree())}
        self.s.call("screenshot", {})

    def ids(self):
        return {e["name"]: e["id"] for e in listing(self.s.call("list_elements", {"control_type": "Button"}))}

    def test_an_element_covered_by_a_sibling_is_refused(self):
        ids = self.ids()
        with self.assertRaises(ToolError) as cm:
            self.s.call("click_element", {"id": ids["Under"], "screenshot": False})
        self.assertIn("drawn over", str(cm.exception))
        self.assertFalse(self.clicks(self.world.be))

    def test_the_covering_element_itself_is_clicked(self):
        self.s.call("click_element", {"id": self.ids()["Over"], "screenshot": False})
        self.assertEqual(len(self.clicks(self.world.be)), 1)

    def test_a_descendant_at_a_leaf_targets_point_is_allowed(self):
        # a button whose center is covered by its own child: the element at the point is below the target
        tree = [{"name": "Btn", "control_type": 50000, "rect": [300, 500, 200, 60],
                 "children": [dict(row("Inner", 310, rect=[300, 500, 200, 60]), control_type=50020)]}]
        self.world.be.ui = {101: window(NOTEPAD, children=tree)}
        btns = listing(self.s.call("list_elements", {"name": "Btn"}))
        self.s.call("click_element", {"id": btns[0]["id"], "screenshot": False})
        self.assertEqual(len(self.clicks(self.world.be)), 1)

    def test_a_container_is_refused_when_something_inside_it_is_at_the_point(self):
        # round 6: a cookie banner inside a Document / Pane / Group is a descendant, so it passed before
        self.world.be.ui[101]["tree"][2]["children"][0]["rect"] = [300, 500, 200, 60]
        groups = listing(self.s.call("list_elements", {"control_type": "Group"}))
        with self.assertRaises(ToolError) as cm:
            self.s.call("click_element", {"id": groups[0]["id"], "screenshot": False})
        self.assertIn("inner element", str(cm.exception))
        self.assertFalse(self.clicks(self.world.be))

    def test_a_container_that_is_itself_at_the_point_is_clicked(self):
        groups = listing(self.s.call("list_elements", {"control_type": "Group"}))
        self.s.call("click_element", {"id": groups[0]["id"], "screenshot": False})  # the child lies elsewhere
        self.assertEqual(len(self.clicks(self.world.be)), 1)

    def test_the_world_checks_again_after_the_rate_limiter(self):
        ids = self.ids()
        calls = []
        orig = FakeBackend.element_at_point_matches

        def count(be, *a, **k):
            calls.append(1)
            return orig(be, *a, **k)
        with mock.patch.object(FakeBackend, "element_at_point_matches", count):
            self.s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertEqual(len(calls), 2)

    def test_a_failing_check_refuses(self):
        ids = self.ids()
        self.world.be.ui_point_error = "UI Automation: ElementFromPoint failed (HRESULT 0x80004005)"
        with self.assertRaises(ToolError) as cm:
            self.s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertIn("could not be checked", str(cm.exception))
        self.assertFalse(self.clicks(self.world.be))

    def test_a_backend_without_the_check_refuses(self):
        ids = self.ids()
        with mock.patch.object(FakeBackend, "element_at_point_matches", side_effect=BackendError("not supported")):
            with self.assertRaises(ToolError):
                self.s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertFalse(self.clicks(self.world.be))

    def test_the_name_path_is_checked_too(self):
        with self.assertRaises(ToolError):
            self.s.call("click_element", {"name": "Under", "screenshot": False})
        self.assertFalse(self.clicks(self.world.be))

    def test_the_host_is_checked_too(self):
        self.host.ui = {101: window(NOTEPAD, children=overlap_tree())}
        s = self.session(ARMS_ALLOW_HOST="1", ARMS_TARGET="host")
        s.call("screenshot", {})
        ids = {e["name"]: e["id"] for e in listing(s.call("list_elements", {"control_type": "Button"}))}
        with self.assertRaises(ToolError):
            s.call("click_element", {"id": ids["Under"], "screenshot": False})
        self.assertFalse(self.clicks(self.host))

    def host_with_tree(self):
        self.host.ui = {101: window(NOTEPAD, children=overlap_tree())}
        s = self.session(ARMS_ALLOW_HOST="1", ARMS_TARGET="host")
        s.call("screenshot", {})
        ids = {e["name"]: e["id"] for e in listing(s.call("list_elements", {"control_type": "Button"}))}
        return s, ids

    def test_the_window_is_judged_after_a_slow_point_check(self):
        s, ids = self.host_with_tree()
        orig = FakeBackend.element_at_point_matches

        def slow_then_covered(be, *a, **k):
            r = orig(be, *a, **k)  # the (slow) UI Automation call; meanwhile another window opens over the point
            be.point_info = lambda x, y: dict(NOTEPAD, handle=999, title="Other")
            return r
        with mock.patch.object(FakeBackend, "element_at_point_matches", slow_then_covered):
            with self.assertRaises(ToolError) as cm:
                s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertIn("covered by another window", str(cm.exception))
        self.assertFalse(self.clicks(self.host))

    def test_human_input_during_the_point_check_stops_the_click(self):
        s, ids = self.host_with_tree()
        orig = FakeBackend.element_at_point_matches

        calls = []

        def human_moves(be, *a, **k):
            r = orig(be, *a, **k)
            calls.append(1)
            if len(calls) == 2:  # the check after the rate limiter and the human yield: right before the click
                be.human_typing = True
            return r
        with mock.patch.object(FakeBackend, "element_at_point_matches", human_moves):
            with self.assertRaises(ToolError) as cm:
                s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertIn("STOPPED", str(cm.exception))
        self.assertFalse(self.clicks(self.host))

    def test_the_id_carries_its_runtime_id(self):
        self.assertEqual(uia.runtime_id_from_id("r2a.fffffffc.1-abcdef"), [42, 0xfffffffc, 1])
        self.assertIsNone(uia.runtime_id_from_id("x1-ab"))
        self.assertIsNone(uia.runtime_id_from_id("r-ab"))
        self.assertIsNone(uia.runtime_id_from_id(None))


class GuestPointCheckTest(unittest.TestCase):
    def test_the_world_gets_the_same_check_over_the_protocol(self):
        logging.getLogger("claude_arms.guest").setLevel(logging.CRITICAL)
        token = secrets.token_urlsafe(32)
        fb = FakeBackend()
        fb.ui = {101: window(NOTEPAD, children=overlap_tree())}
        srv = G.make_server(fb, token, "127.0.0.1", 0)
        G.serve_in_thread(srv)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        url = "http://127.0.0.1:%d" % srv.server_address[1]
        be = RemoteBackend(url, token)
        els = {e["name"]: e for e in be.ui_elements(uia.normalize_query({"control_type": "Button"}))["elements"]}

        def rid(n):
            return uia.runtime_id_from_id(els[n]["id"])
        def eid(n):
            return els[n]["id"]
        self.assertFalse(be.element_at_point_matches(rid("Under"), 340, 415, element_id=eid("Under")))
        self.assertTrue(be.element_at_point_matches(rid("Over"), 340, 415, element_id=eid("Over")))
        with self.assertRaises(BackendError):  # no id: nothing to compare the identity with
            be.element_at_point_matches(rid("Over"), 340, 415)
        fb.ui_point_error = "boom"
        with self.assertRaises(BackendError):
            be.element_at_point_matches(rid("Over"), 340, 415, element_id=eid("Over"))
        with self.assertRaises(BackendError):  # malformed input: 400
            be.call("POST", "/v1/element_at_point", {"runtime_id": "x", "x": 1, "y": 2})
        with self.assertRaises(BackendError):  # authenticated like /v1/elements
            RemoteBackend(url, "wrong-token").element_at_point_matches([42, 1000], 1, 2)


class ShiftedPositionalIdTest(Base, Clicks):
    """Between the walk and the click a legacy positional RuntimeId can move to the neighbour (round 10)."""

    def setUp(self):
        super().setUp()
        self.s = self.session()
        self.items = [dict(row(n, 300 + 100 * i), control_type=50007, positional=True)
                      for i, n in enumerate(("Alpha", "Beta", "Gamma"))]
        self.world.be.ui = {101: window(NOTEPAD, children=self.items)}
        self.s.call("screenshot", {})
        self.ids = {e["name"]: e["id"] for e in listing(self.s.call("list_elements", {}))}

    def shift_on_first_check(self):
        orig = FakeBackend.element_at_point_matches
        calls = []

        def shifting(be, *a, **k):
            calls.append(1)
            if len(calls) == 1:  # after the walk: item 0 is deleted, Gamma slides into Beta's place and runtime id
                del self.items[0]
                self.items[1]["rect"] = [400, 400, 80, 30]
                self.items[0]["rect"] = [300, 400, 80, 30]
            return orig(be, *a, **k)
        return mock.patch.object(FakeBackend, "element_at_point_matches", shifting), calls

    def test_the_shift_is_refused_at_the_point_check(self):
        patch, calls = self.shift_on_first_check()
        with patch:
            with self.assertRaises(ToolError) as cm:
                self.s.call("click_element", {"id": self.ids["Beta"], "screenshot": False})
        self.assertIn("changed", str(cm.exception))
        self.assertEqual(len(calls), 1)  # refused by the first check, before the rate limiter
        self.assertFalse(self.clicks(self.world.be))

    def test_the_fake_point_check_compares_the_identity(self):
        be = self.world.be
        rid = uia.runtime_id_from_id(self.ids["Beta"])
        self.assertTrue(be.element_at_point_matches(rid, 440, 415, element_id=self.ids["Beta"]))
        self.assertFalse(be.element_at_point_matches(rid, 440, 415, element_id=self.ids["Alpha"]))  # other identity
        self.items[1]["name"] = "Renamed"
        self.assertFalse(be.element_at_point_matches(rid, 440, 415, element_id=self.ids["Beta"]))

    def test_mutation_guard_without_the_identity_the_shift_would_pass(self):
        # the old behaviour (RuntimeId only) accepts the shifted neighbour: this is what the identity check closes
        patch, _ = self.shift_on_first_check()
        rid = uia.runtime_id_from_id(self.ids["Beta"])
        with patch:
            self.assertTrue(self.world.be.element_at_point_matches(rid, 440, 415))  # no element_id: runtime id only
        self.assertFalse(self.world.be.element_at_point_matches(rid, 440, 415, element_id=self.ids["Beta"]))


class ComFailureTest(unittest.TestCase):
    """The real backend's walk up from the element at the point, over a fake COM layer: a failure raises (the click is
    then refused) and every pointer is released."""

    def setUp(self):
        from claude_arms.backends.win32 import uia as WU
        self.WU = WU
        self.released = []

    def run_check(self, chain, rid, fail_parent=False, exact=False, types=None, element_id=None, now_id=None):
        """``chain``: the runtime ids of the element at the point and then its parents (None: unreadable)."""
        elems = {i + 1: c for i, c in enumerate(chain)}  # fake pointer -> runtime id
        ctypes_ = {i + 1: (types[i] if types else 50020) for i in range(len(chain))}  # default: all Text
        self.type_reads = []
        self.identity_reads = []

        def identity(p, base):
            self.identity_reads.append((p, base))
            return now_id

        def ctype(p):
            self.type_reads.append(p)
            return ctypes_[p]

        def out_ptr(ptr, methods, name, *args, argtypes=()):
            if name == "get_ControlViewWalker":
                return 900
            if name == "ElementFromPoint":
                return 1
            if name == "GetParentElement":
                if fail_parent:
                    raise BackendError("GetParentElement failed")
                nxt = args[0] + 1
                return nxt if nxt in elems else 0
            raise AssertionError(name)
        WU = self.WU
        with mock.patch.object(WU, "_CoInitializeEx", return_value=0), mock.patch.object(WU, "_CoUninitialize"), \
                mock.patch.object(WU, "_create_automation", return_value=800), \
                mock.patch.object(WU, "_out_ptr", side_effect=out_ptr), \
                mock.patch.object(WU, "_runtime_id_of", side_effect=lambda p: elems.get(p)), \
                mock.patch.object(WU, "_control_type_of", side_effect=ctype),                 mock.patch.object(WU, "_identity_id", side_effect=identity), \
                mock.patch.object(WU, "release", side_effect=self.released.append):
            return WU.point_matches_on_thread(5, 6, rid, 2.0, exact, element_id)

    def test_the_element_or_an_ancestor_at_the_point(self):
        self.assertTrue(self.run_check([[1, 1], [1, 2], [1, 3]], [1, 3]))  # hit -> parent -> grandparent = target
        self.assertTrue({1, 2, 3, 800, 900}.issubset(set(self.released)))
        self.assertEqual(len(self.released), len(set(self.released)))  # none twice

    def test_a_sibling_at_the_point_does_not_match(self):
        self.assertFalse(self.run_check([[1, 1], [1, 2]], [9, 9]))

    def test_an_unreadable_identity_raises(self):
        with self.assertRaises(BackendError):
            self.run_check([None], [1, 1])
        self.assertTrue({1, 800, 900}.issubset(set(self.released)))

    def test_a_failing_parent_call_raises_and_releases_everything(self):
        with self.assertRaises(BackendError):
            self.run_check([[1, 1], [1, 2]], [1, 2], fail_parent=True)
        self.assertEqual(self.released.count(1), 1)  # the hit element is released exactly once
        self.assertTrue({800, 900}.issubset(set(self.released)))

    def test_the_depth_is_bounded(self):
        chain = [[1, i] for i in range(100)]
        self.assertFalse(self.run_check(chain, [1, 99]))

    def test_no_identity_raises(self):
        with self.assertRaises(BackendError):
            self.run_check([[1, 1]], [])


class ComIdentityTest(unittest.TestCase):
    """win32: a RuntimeId match is not enough - the element's current identity must hash to the id's hash."""

    def setUp(self):
        self.t = ComFailureTest("test_the_depth_is_bounded")
        self.t.setUp()

    def test_same_runtime_id_and_same_identity_matches(self):
        self.assertTrue(self.t.run_check([[1, 1]], [1, 1], element_id="r1.1-abc", now_id="r1.1-abc"))
        self.assertEqual(self.t.identity_reads, [(1, "r1.1")])  # the base is the id's runtime id text

    def test_same_runtime_id_but_another_identity_does_not(self):
        self.assertFalse(self.t.run_check([[1, 1]], [1, 1], element_id="r1.1-abc", now_id="r1.1-def"))
        # an ancestor reached through a passive element is held to it too
        self.assertFalse(self.t.run_check([[1, 1], [1, 2]], [1, 2], element_id="r1.2-abc", now_id="r1.2-def"))

    def test_the_identity_is_read_only_for_the_element_that_matches(self):
        self.t.run_check([[1, 1], [1, 2]], [1, 9], element_id="r1.9-abc", now_id="x")
        self.assertEqual(self.t.identity_reads, [])

    def test_without_an_id_nothing_is_read(self):
        self.assertTrue(self.t.run_check([[1, 1]], [1, 1]))
        self.assertEqual(self.t.identity_reads, [])

    def test_the_identity_hash_reads_current_properties_like_the_walk(self):
        from claude_arms.backends.win32 import uia as WU
        props = {"AutomationId": "a", "Name": "n", "ClassName": "c"}
        with mock.patch.object(WU, "_current_is_password", return_value=False),                 mock.patch.object(WU, "_control_type_of", return_value=50000),                 mock.patch.object(WU, "_current_bstr", side_effect=lambda el, p: props[p]):
            got = WU._identity_id(7, "r1.2")
        want = uia.element_record({"runtime_id": [1, 2], "control_type": 50000, "name": "n", "automation_id": "a",
                                   "class": "c"}, 0)["id"]
        self.assertEqual(got, want)
        with mock.patch.object(WU, "_current_is_password", return_value=True),                 mock.patch.object(WU, "_control_type_of", return_value=50004),                 mock.patch.object(WU, "_current_bstr", side_effect=lambda el, p: props[p]):
            got = WU._identity_id(7, "r1.2")
        want = uia.element_record({"runtime_id": [1, 2], "control_type": 50004, "name": "secret", "automation_id": "a",
                                   "class": "c", "password": True}, 0)["id"]
        self.assertEqual(got, want)  # a password field's name is never read: the placeholder is hashed


class DomainSeparationTest(unittest.TestCase):
    def test_the_fingerprint_is_not_an_oracle_for_element_ids(self):
        ident = "\x1f".join(("Button", "", "Delete account", "Button"))
        hashed = uia.element_id("r1", "Button", "", "Delete account", "Button").split("-")[1]
        self.assertNotEqual(S.text_fingerprint("element-id\0" + ident), hashed[:12])
        self.assertNotEqual(S.text_fingerprint("element-id\0" + ident), S.keyed_digest("element-id", ident)[:12])

    def test_digests_of_different_domains_differ(self):
        self.assertNotEqual(S.keyed_digest("a", "x"), S.keyed_digest("b", "x"))
        self.assertNotEqual(S.keyed_digest("fingerprint", "x")[:12], S.text_fingerprint("x"))

    def test_the_fingerprint_is_still_stable_and_keyed(self):
        self.assertEqual(S.text_fingerprint("hunter2"), S.text_fingerprint("hunter2"))
        plain = hmac.new(S._HASH_KEY, b"hunter2", hashlib.sha256).hexdigest()[:12]
        self.assertNotEqual(S.text_fingerprint("hunter2"), plain)


# --- strict-review round 7 ---------------------------------------------------------------------------------------

def typed_tree(ctype, inner_type=50000):
    """One element of ``ctype`` with a child (of ``inner_type``) over its whole rectangle: the point is the child's."""
    return [{"name": "Outer", "control_type": ctype, "rect": [300, 500, 200, 60],
             "children": [{"name": "Inner", "control_type": inner_type, "rect": [300, 500, 200, 60]}]}]


class LeafAllowlistTest(Base, Clicks):
    """Only leaf-like control types may be hit through a descendant; everything else needs an exact hit."""

    def clicked(self, ctype, inner_type=50000):
        self.world.be.log.clear()
        s = self.session()
        self.world.be.ui = {101: window(NOTEPAD, children=typed_tree(ctype, inner_type))}
        s.call("screenshot", {})
        els = listing(s.call("list_elements", {"name": "Outer"}))
        try:
            s.call("click_element", {"id": els[0]["id"], "screenshot": False})
        except ToolError as e:
            self.assertIn("inner element", str(e))
            self.assertFalse(self.clicks(self.world.be))
            return False
        self.assertEqual(len(self.clicks(self.world.be)), 1)
        return True

    def test_a_tab_whose_center_is_its_own_close_button_is_refused(self):
        self.assertFalse(self.clicked(50019, 50000))  # TabItem -> Button

    def test_a_tab_whose_center_is_its_label_is_clicked(self):
        self.assertTrue(self.clicked(50019, 50020))   # TabItem -> Text
        self.assertTrue(self.clicked(50019, 50006))   # TabItem -> Image

    def test_a_text_with_an_inner_hyperlink_is_refused(self):
        self.assertFalse(self.clicked(50020, 50005))

    def test_a_button_with_an_inner_text_is_clicked(self):
        self.assertTrue(self.clicked(50000, 50020))

    def test_any_interactive_or_container_inner_type_is_refused(self):
        for outer in (50000, 50018, 50010, 50025, 99999):
            for inner in (50000, 50005, 50019, 50011, 50004, 50003, 50026, 50033, 50025, 50038, 99999):
                self.assertFalse(self.clicked(outer, inner), (outer, inner))

    def test_a_deep_path_through_a_group_is_refused(self):
        # target <- Group <- Text (the hit): the Group on the path is not passive
        self.assertFalse(self.deep((50026, 50020)))
        self.assertTrue(self.deep((50020, 50006)))  # Text, Image only: fine

    def deep(self, types):
        s = self.session()
        node = {"name": "Leaf", "control_type": types[-1], "rect": [300, 500, 200, 60]}
        for t in reversed(types[:-1]):
            node = {"name": "Mid", "control_type": t, "rect": [300, 500, 200, 60], "children": [node]}
        tree = [{"name": "Outer", "control_type": 50000, "rect": [300, 500, 200, 60], "children": [node]}]
        self.world.be.ui = {101: window(NOTEPAD, children=tree)}
        s.call("screenshot", {})
        self.world.be.log.clear()
        els = listing(s.call("list_elements", {"name": "Outer"}))
        try:
            s.call("click_element", {"id": els[0]["id"], "screenshot": False})
        except ToolError:
            self.assertFalse(self.clicks(self.world.be))
            return False
        return True

    def test_the_path_check_is_what_decides(self):
        # mutation guard: with the passive filter disabled the Group path would pass
        from claude_arms.backends import fake
        with mock.patch.object(fake, "PASSIVE_TYPES", (50020, 50006, 50026)):
            self.assertTrue(self.deep((50026, 50020)))
        self.assertFalse(self.deep((50026, 50020)))

    def test_a_guest_that_is_out_of_date_refuses_the_click(self):
        s = self.session()
        self.world.be.ui = {101: window(NOTEPAD, children=typed_tree(50000, 50020))}
        s.call("screenshot", {})
        els = listing(s.call("list_elements", {"name": "Outer"}))
        err = BackendError("the world agent did not confirm the strict point check; the guest is out of "
                           "date: update the world and try again")
        with mock.patch.object(FakeBackend, "element_at_point_matches", side_effect=err):
            with self.assertRaises(ToolError) as cm:
                s.call("click_element", {"id": els[0]["id"], "screenshot": False})
        self.assertIn("update the world", str(cm.exception))
        self.assertFalse(self.clicks(self.world.be))


class WireExactTest(unittest.TestCase):
    """exact over the guest protocol: the guest honours and validates it, the backend sends it, an old guest refuses."""

    def setUp(self):
        logging.getLogger("claude_arms.guest").setLevel(logging.CRITICAL)
        self.token = secrets.token_urlsafe(32)
        self.fb = FakeBackend()
        self.fb.ui = {101: window(NOTEPAD, children=typed_tree(50018, 50020))}
        srv = G.make_server(self.fb, self.token, "127.0.0.1", 0)
        G.serve_in_thread(srv)
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        self.url = "http://127.0.0.1:%d" % srv.server_address[1]
        self.be = RemoteBackend(self.url, self.token)
        els = self.be.ui_elements(uia.normalize_query({"name": "Outer"}))["elements"]
        self.eid = els[0]["id"]
        self.rid = uia.runtime_id_from_id(self.eid)

    def test_exact_reaches_the_guest_and_is_honoured(self):
        e = self.eid
        self.assertTrue(self.be.element_at_point_matches(self.rid, 340, 530, element_id=e))  # a descendant is hit
        self.assertFalse(self.be.element_at_point_matches(self.rid, 340, 530, exact=True, element_id=e))  # not the element
        self.assertTrue(self.be.element_at_point_matches(self.rid, 340, 530, exact=False, element_id=e))

    def test_the_guest_answers_with_the_request_it_checked(self):
        r = self.be.call("POST", "/v1/element_at_point", {"runtime_id": self.rid, "x": 340, "y": 530, "exact": True,
                                                           "element_id": self.eid})
        self.assertIs(r["exact"], True)
        self.assertEqual(r["element_id"], self.eid)
        self.assertEqual(r["runtime_id"], list(self.rid))
        r = self.be.call("POST", "/v1/element_at_point", {"runtime_id": self.rid, "x": 340, "y": 530,
                                                           "element_id": self.eid})
        self.assertIs(r["exact"], False)

    def test_the_guest_rejects_a_non_boolean_exact(self):
        for bad in ("yes", 1, 0, None, [], {}):
            with self.assertRaises(BackendError, msg=repr(bad)):
                self.be.call("POST", "/v1/element_at_point",
                             {"runtime_id": self.rid, "x": 340, "y": 530, "exact": bad,
                              "element_id": self.eid})

    def test_an_old_guest_that_does_not_echo_exact_is_refused(self):
        old = {"match": True}  # what a guest without "exact" answers
        with mock.patch.object(RemoteBackend, "call", return_value=old):
            with self.assertRaises(BackendError) as cm:
                self.be.element_at_point_matches(self.rid, 340, 530, exact=True, element_id=self.eid)
        self.assertIn("out of date", str(cm.exception))
        self.assertIn("update the world", str(cm.exception))

    def test_a_wrong_echo_is_refused(self):
        for echo in ({"match": True, "exact": False, "runtime_id": list(self.rid)},
                     {"match": True, "exact": True, "runtime_id": list(self.rid)},  # no "passive": an old guest
                     {"match": True, "exact": True, "runtime_id": [1, 2], "passive": True},
                     {"match": True, "exact": 1, "runtime_id": list(self.rid), "passive": True},
                     {"match": True, "exact": True, "passive": 1, "runtime_id": list(self.rid)},
                     {"match": True, "exact": True, "runtime_id": list(self.rid), "passive": True},  # no element_id: old
                     {"match": True, "exact": True, "runtime_id": list(self.rid), "passive": True,
                      "element_id": "r1-ffffffffffff"},
                     {"match": True, "exact": True}):
            with mock.patch.object(RemoteBackend, "call", return_value=echo):
                with self.assertRaises(BackendError, msg=str(echo)):
                    self.be.element_at_point_matches(self.rid, 340, 530, exact=True, element_id=self.eid)

    def test_the_guest_rejects_a_missing_or_foreign_element_id(self):
        for bad in (None, "r1-abc", 5, "r2a.1-" + "0" * uia.ID_HASH_LEN):
            body = {"runtime_id": self.rid, "x": 340, "y": 530, "element_id": bad}
            with self.assertRaises(BackendError, msg=repr(bad)):
                self.be.call("POST", "/v1/element_at_point", body)

    def test_a_shifted_positional_id_is_refused_by_the_guest(self):
        items = [dict(row(n, 300 + 100 * i), control_type=50007, positional=True) for i, n in enumerate("ABC")]
        self.fb.ui = {101: window(NOTEPAD, children=items)}
        els = {e["name"]: e for e in self.be.ui_elements(uia.normalize_query({}))["elements"]}
        b = els["B"]
        rid = uia.runtime_id_from_id(b["id"])
        self.assertTrue(self.be.element_at_point_matches(rid, 440, 415, element_id=b["id"]))
        del items[0]
        items[1]["rect"], items[0]["rect"] = list(items[0]["rect"]), [200, 400, 80, 30]  # C moves up into B's place
        self.assertFalse(self.be.element_at_point_matches(rid, 440, 415, element_id=b["id"]))


class ComExactTest(unittest.TestCase):
    """win32: with exact only the element at the point itself counts (kills dropping the early return)."""

    def setUp(self):
        self.t = ComFailureTest("test_the_depth_is_bounded")
        self.t.setUp()

    def test_a_descendant_counts_only_without_exact(self):
        chain = [[1, 1], [1, 2]]  # at the point: [1,1], whose parent is the target [1,2]
        self.assertTrue(self.t.run_check(chain, [1, 2]))
        self.assertTrue(self.t.run_check(chain, [1, 2], exact=False))
        self.assertFalse(self.t.run_check(chain, [1, 2], exact=True))

    def test_the_element_itself_counts_with_exact(self):
        self.assertTrue(self.t.run_check([[1, 1], [1, 2]], [1, 1], exact=True))


class HostRound7Test(Base, Clicks):
    def host_session(self):
        self.host.ui = {101: window(NOTEPAD, children=overlap_tree())}
        s = self.session(ARMS_ALLOW_HOST="1", ARMS_TARGET="host")
        s.call("screenshot", {})
        ids = {e["name"]: e["id"] for e in listing(s.call("list_elements", {"control_type": "Button"}))}
        return s, ids

    def test_a_trip_during_the_point_check_stops_the_click(self):
        # the fail-safe / human watcher (abort) is asked right before the click, not only the tick comparison
        s, ids = self.host_session()
        orig = FakeBackend.element_at_point_matches
        calls = []

        def trip(be, *a, **k):
            r = orig(be, *a, **k)
            calls.append(1)
            if len(calls) == 2:
                s.guard.tripped = "test corner"
            return r
        with mock.patch.object(FakeBackend, "element_at_point_matches", trip):
            with self.assertRaises(ToolError) as cm:
                s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertIn("STOPPED", str(cm.exception))
        self.assertFalse(self.clicks(self.host))

    def test_human_input_during_a_refused_click_stays_pending(self):
        s, ids = self.host_session()
        orig = FakeBackend.element_at_point_matches
        calls = []

        def human_then_covered(be, *a, **k):
            calls.append(1)
            if len(calls) == 2:  # the slow check after the rate limiter: the human touches the mouse, and it is covered
                self.host.tick += 1
                return False
            return orig(be, *a, **k)
        with mock.patch.object(FakeBackend, "element_at_point_matches", human_then_covered):
            with self.assertRaises(ToolError) as cm:
                s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertIn("drawn over", str(cm.exception))
        with self.assertRaises(ToolError) as cm:  # the next action is refused once: a human is using the PC
            s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertIn("human", str(cm.exception))
        self.assertFalse(self.clicks(self.host))

    def test_a_failed_probe_inside_the_click_check_is_named_a_probe_failure(self):
        s, ids = self.host_session()
        s.guard.keep_human_input(S.PROBE_FAILED)  # what human_since_check returns when the probe throws
        with self.assertRaises(ToolError) as cm:
            s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertIn("input probe failed", str(cm.exception))
        self.assertNotIn("a human is using", str(cm.exception))
        self.assertFalse(self.clicks(self.host))

    def test_a_refused_click_without_human_input_leaves_nothing_pending(self):
        s, ids = self.host_session()
        with self.assertRaises(ToolError):
            s.call("click_element", {"id": ids["Under"], "screenshot": False})
        self.assertIsNone(s.guard.human_pending)

    def test_a_broken_input_probe_fails_closed(self):
        s, ids = self.host_session()
        good = self.host.last_input_tick

        def broken():
            raise OSError("GetLastInputInfo failed")
        s.guard.baseline = good()
        self.host.last_input_tick = broken
        self.assertIn("probe failed", s.guard.human_since_check())
        self.host.last_input_tick = good
        self.assertIsNone(s.guard.human_since_check())
        s.guard.yield_to_human = False  # not yielding to humans: the probe is not consulted at all
        self.host.last_input_tick = broken
        self.assertIsNone(s.guard.human_since_check())


class BoundedBusyTest(unittest.TestCase):
    """A worker that has finished its query but not yet exited is not "stuck" (the flaky PositionalIdTest)."""

    def test_a_finished_worker_that_is_still_alive_is_not_busy(self):
        import threading
        b = uia.Bounded()

        class Lingering:
            def is_alive(self):
                return True
        done = threading.Event()
        b._worker, b._done = Lingering(), done
        self.assertTrue(b.busy())  # the query is still running
        done.set()
        self.assertFalse(b.busy())  # the query is done, the thread is about to exit

    def test_back_to_back_queries_are_never_refused(self):
        b = uia.Bounded()
        for i in range(2000):
            self.assertEqual(b.run(lambda: i, 5.0), i)

    def test_a_really_stuck_query_still_refuses(self):
        import threading
        b, release = uia.Bounded(), threading.Event()
        self.addCleanup(release.set)
        with self.assertRaises(uia.UIATimeout):
            b.run(lambda: release.wait(10), 0.05)
        with self.assertRaises(BackendError) as cm:
            b.run(lambda: 1, 1.0)
        self.assertIn("still stuck", str(cm.exception))


# --- strict-review round 8 ---------------------------------------------------------------------------------------

class ComPathTest(unittest.TestCase):
    """win32: every element between the hit and the target must be passive (Text / Image)."""

    def setUp(self):
        self.t = ComFailureTest("test_the_depth_is_bounded")
        self.t.setUp()

    def test_an_interactive_element_on_the_path_refuses(self):
        chain = [[1, 1], [1, 2], [1, 3]]  # hit -> parent -> target
        self.assertTrue(self.t.run_check(chain, [1, 3], types=[50020, 50006, 50000]))
        self.assertFalse(self.t.run_check(chain, [1, 3], types=[50000, 50020, 50000]))  # the hit is a Button
        self.assertFalse(self.t.run_check(chain, [1, 3], types=[50020, 50026, 50000]))  # a Group in the middle
        self.assertFalse(self.t.run_check(chain, [1, 3], types=[50005, 50020, 50000]))  # a Hyperlink hit

    def test_the_target_type_is_not_read_and_exact_reads_nothing(self):
        self.t.run_check([[1, 1], [1, 2]], [1, 2], types=[50020, 50000])
        self.assertEqual(self.t.type_reads, [1])  # only the hit; the target's own type does not matter
        self.t.run_check([[1, 1], [1, 2]], [1, 1], exact=True)
        self.assertEqual(self.t.type_reads, [])

    def test_an_unreadable_type_is_not_passive(self):
        self.assertFalse(self.t.run_check([[1, 1], [1, 2]], [1, 2], types=[0, 50000]))


class FailClosedRound8Test(Base, Clicks):
    def host_session(self):
        self.host.ui = {101: window(NOTEPAD, children=overlap_tree())}
        s = self.session(ARMS_ALLOW_HOST="1", ARMS_TARGET="host", ARMS_ALLOW_HOST_SHELL="1")
        s.call("screenshot", {})
        ids = {e["name"]: e["id"] for e in listing(s.call("list_elements", {"control_type": "Button"}))}
        return s, ids

    def test_an_unknown_window_at_the_point_refuses_on_the_host(self):
        s, ids = self.host_session()
        with mock.patch.object(FakeBackend, "window_info_at", side_effect=BackendError("boom")):
            with self.assertRaises(ToolError) as cm:
                s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertIn("could not be determined", str(cm.exception))
        self.assertFalse(self.clicks(self.host))

    def test_a_broken_input_probe_refuses_the_action(self):
        s, ids = self.host_session()
        with mock.patch.object(type(self.host), "last_input_tick", side_effect=OSError("probe")):
            with self.assertRaises(ToolError) as cm:
                s.call("click_element", {"id": ids["Over"], "screenshot": False})
        self.assertIn("input probe failed", str(cm.exception))
        self.assertFalse(self.clicks(self.host))
