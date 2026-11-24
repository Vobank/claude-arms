"""Recipes (claude_arms.recipes, record_recipe / stop_recipe / run_recipe / list_recipes): what is recorded and how,
what makes a recording unsavable, the store's validation, and replays that re-resolve every step and go through the
ordinary tool paths with all their checks.

Fake backends only (tests.test_session_safety): nothing here touches the real desktop.
"""

import json
import os
import unittest
from unittest import mock

from claude_arms import recipes as R
from claude_arms import uia
from claude_arms.safety import RateLimiter
from claude_arms.tools import TOOL_NAMES, ToolError
from tests.test_session_safety import Base

NOTEPAD = {"process": "notepad.exe", "class": "Notepad", "title": "Untitled - Notepad", "pid": 4242}
CMD = {"process": "cmd.exe", "class": "ConsoleWindowClass", "title": "Command Prompt"}


def tree(save_rect=(300, 200, 80, 30)):
    """A fresh element tree (fresh dicts: the fake backend gives them new runtime ids, like a restarted app)."""
    return [
        {"name": "Menu", "control_type": 50010, "automation_id": "menubar", "rect": [210, 160, 600, 24], "children": [
            {"name": "File", "control_type": 50011, "rect": [210, 160, 40, 24]}]},
        {"name": "Toolbar", "control_type": 50033, "automation_id": "toolbar", "rect": [210, 190, 900, 60],
         "children": [
             {"name": "Save", "control_type": 50000, "automation_id": "saveBtn", "rect": list(save_rect)},
             {"name": "Open", "control_type": 50000, "automation_id": "openBtn", "rect": [400, 200, 80, 30]}]},
        {"name": "Text editor", "control_type": 50004, "automation_id": "15", "rect": [210, 300, 900, 300]},
        {"name": "Password", "control_type": 50004, "automation_id": "pw", "password": True,
         "rect": [210, 620, 300, 24]},
        {"name": "Sidebar", "control_type": 50033, "automation_id": "side", "rect": [210, 700, 900, 80],
         "children": [
             {"name": "Save", "control_type": 50000, "automation_id": "saveBtn", "rect": [600, 720, 80, 30]}]},
    ]


def window(info=NOTEPAD, children=None, handle=101):
    return {"handle": handle, "rect": [200, 150, 1200, 800], "info": dict(info),
            "tree": tree() if children is None else children}


def text(content):
    return "\n".join(c.get("text", "") for c in content if c.get("type") == "text")


def listing(content):
    t = text(content)
    return json.loads(t[t.index("\n[") + 1:]) if "\n[" in t else []


class PatternTest(unittest.TestCase):
    def test_patterns(self):
        m = R.match_pattern
        self.assertTrue(m("*", ""))
        self.assertTrue(m("*Notepad*", "Untitled - NOTEPAD"))
        self.assertTrue(m("Save", "save"))
        self.assertFalse(m("Save", "Save as"))
        self.assertTrue(m("Save*", "Save as"))
        self.assertTrue(m("a*b*c", "aXXbYYc"))
        self.assertFalse(m("a*b*c", "aXXbYY"))
        self.assertTrue(m("", ""))
        self.assertFalse(m("", "x"))
        lit = R.escape_pattern("*Untitled\\x")
        self.assertTrue(m(lit, "*untitled\\x"))
        self.assertFalse(m(lit, "Untitled\\x"))
        self.assertTrue(m("straße", "STRASSE"))
        # linear: a hostile pattern does not backtrack for long
        self.assertFalse(m("*a" * 200 + "b", "a" * 400))

    def test_templates(self):
        tpl, used = R.templatize("Dear Bob, {x} report.txt for Bob", {"who": "Bob", "file": "report.txt"})
        self.assertEqual(tpl, "Dear {who}, {{x}} {file} for {who}")
        self.assertEqual(sorted(used), ["file", "who"])
        self.assertEqual(R.placeholders(tpl), ["who", "file"])
        self.assertEqual(R.render(tpl, {"who": "Ann", "file": "a.txt"}), "Dear Ann, {x} a.txt for Ann")
        with self.assertRaises(R.RecipeError):
            R.render(tpl, {"who": "Ann"})
        with self.assertRaises(R.RecipeError):
            R.placeholders("lone { brace")

    def test_names_and_params(self):
        self.assertEqual(R.check_name("Save-Note_1"), "save-note_1")
        for bad in ("", "../x", "a b", "-x", "x" * 65, None, "con.json"):
            with self.assertRaises(R.RecipeError, msg=bad):
                R.check_name(bad)
        with self.assertRaises(R.RecipeError):
            R.check_params({"1x": "v"})
        with self.assertRaises(R.RecipeError):
            R.check_params({"x": 5})
        with self.assertRaises(R.RecipeError):
            R.check_params({"p%d" % i: "v" for i in range(R.MAX_PARAMS + 1)})


class WalkPathTest(unittest.TestCase):
    def test_walk_records_ancestor_paths(self):
        root = {"children": tree()}
        res = uia.walk(root, lambda n: n.get("children") or [],
                       lambda n: dict(n, runtime_id=[42, id(n) & 0xFFFF]), uia.normalize_query({}), 1e18)
        by = {(e["name"], tuple(e["path"])) for e in res["elements"]}
        self.assertIn(("Save", ("Pane#toolbar",)), by)
        self.assertIn(("Save", ("Pane#side",)), by)
        self.assertIn(("File", ("MenuBar#menubar",)), by)
        self.assertIn(("Text editor", ()), by)
        for e in res["elements"]:
            self.assertEqual(len(e["path"]), e["depth"] - 1)
        # records re-normalised from a backend keep a valid path and drop a malformed one
        self.assertEqual(uia.element_record({"name": "x", "path": ["Pane#a"]}, 2)["path"], ["Pane#a"])
        self.assertEqual(uia.element_record({"name": "x", "path": "Pane"}, 2)["path"], [])
        self.assertEqual(uia.element_record({"name": "x", "path": ["x" * 500]}, 2)["path"], [])


class RecipeBase(Base):
    def wsession(self, **env):
        s = self.session(**env)
        self.world.be.ui = {101: window()}
        s.call("screenshot", {})
        return s

    def ops(self, be, op):
        return [e for e in be.log if e["op"] == op]

    def element_id(self, s, **query):
        els = listing(s.call("list_elements", query))
        self.assertEqual(len(els), 1, els)
        return els[0]["id"]

    def record_save_note(self, s):
        s.call("record_recipe", {"name": "save-note", "params": {"body": "hello world"}})
        s.call("focus_window", {"process": "notepad", "screenshot": False})
        s.call("click_element", {"name": "Text editor", "screenshot": False})
        s.call("type_text", {"text": "Note: hello world!", "screenshot": False})
        side = [e for e in listing(s.call("list_elements", {"automation_id": "saveBtn"}))]
        self.assertEqual(len(side), 2)
        s.call("click_element", {"id": side[0]["id"], "screenshot": False})  # the toolbar's Save
        s.call("press_keys", {"keys": "ctrl+s", "screenshot": False})
        s.call("wait", {"ms": 10, "screenshot": False})
        return s.call("stop_recipe", {})

    def stored(self, name):
        with open(os.path.join(self.tmp, "recipes", name + ".json"), encoding="utf-8") as f:
            return json.load(f)


class RecordTest(RecipeBase):
    def test_tools_are_listed(self):
        for t in ("record_recipe", "stop_recipe", "run_recipe", "list_recipes"):
            self.assertIn(t, TOOL_NAMES)

    def test_recording_is_structural(self):
        s = self.wsession()
        out = self.record_save_note(s)
        self.assertIn("Saved the recipe 'save-note' (6 step(s), params: body)", text(out))
        r = self.stored("save-note")
        self.assertEqual(r["format"], R.FORMAT)
        self.assertEqual(r["recorded_on"], "world")
        self.assertEqual(r["params"], ["body"])
        steps = r["steps"]
        self.assertEqual([x["do"] for x in steps],
                         ["focus_window", "click_element", "type_text", "click_element", "press_keys", "wait"])
        self.assertEqual(steps[0]["window"], {"process": "notepad.exe", "title": "*"})
        self.assertEqual(steps[1]["element"], {"type": "Edit", "automation_id": "15", "name": "Text editor",
                                               "path": []})
        self.assertEqual(steps[2]["text"], "Note: {body}!")
        self.assertEqual(steps[3]["element"], {"type": "Button", "automation_id": "saveBtn", "name": "Save",
                                               "path": ["Pane#toolbar"]})
        raw = json.dumps(r)
        # no pixels, no per-process ids, no handles
        for needle in ('"rect"', '"x"', '"id"', '"handle"', "r2a.", "hello world"):
            self.assertNotIn(needle, raw)
        self.assertEqual(steps[4]["keys"], "ctrl+s")
        self.assertEqual(steps[5]["ms"], 10)

    def test_title_given_by_the_model_becomes_a_substring_pattern(self):
        s = self.wsession()
        s.call("record_recipe", {"name": "t"})
        s.call("click_element", {"title": "Notepad", "automation_id": "openBtn", "screenshot": False})
        s.call("stop_recipe", {})
        step = self.stored("t")["steps"][0]
        self.assertEqual(step["window"]["title"], "*Notepad*")
        self.assertEqual(step["element"]["name"], "Open")  # addressed by automation id only: the shown name

    def test_looking_is_not_recorded_and_failed_calls_are_not_steps(self):
        s = self.wsession()
        s.call("record_recipe", {"name": "look"})
        s.call("screenshot", {})
        s.call("list_windows", {})
        s.call("list_elements", {})
        with self.assertRaises(ToolError):
            s.call("click_element", {"name": "No such thing", "screenshot": False})
        with self.assertRaises(ToolError):
            s.call("stop_recipe", {})  # nothing recorded
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "recipes", "look.json")))

    def test_pixel_actions_make_the_recording_unsavable(self):
        for tool, args in (("click", {"x": 100, "y": 100}), ("move", {"x": 10, "y": 10}),
                           ("drag", {"x": 1, "y": 1, "to_x": 5, "to_y": 5}),
                           ("scroll", {"x": 10, "y": 10, "direction": "down"})):
            s = self.wsession()
            s.call("record_recipe", {"name": "px"})
            s.call("click_element", {"name": "Text editor", "screenshot": False})
            s.call(tool, dict(args, screenshot=False))
            with self.assertRaises(ToolError) as cm:
                s.call("stop_recipe", {})
            self.assertIn("NOT saved", str(cm.exception))
            self.assertIn("pixel coordinates", str(cm.exception))
            self.assertFalse(os.path.exists(os.path.join(self.tmp, "recipes", "px.json")), tool)
            self.assertIsNone(s.recording)

    def test_target_changes_make_the_recording_unsavable(self):
        s = self.host_session()
        s.call("record_recipe", {"name": "w"})
        s.call("set_target", {"target": "world"})
        with self.assertRaises(ToolError) as cm:
            s.call("stop_recipe", {})
        self.assertIn("changed the target", str(cm.exception))

    def test_discard(self):
        s = self.wsession()
        s.call("record_recipe", {"name": "d"})
        s.call("press_keys", {"keys": "ctrl+s", "screenshot": False})
        self.assertIn("discarded", text(s.call("stop_recipe", {"discard": True})))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "recipes", "d.json")))
        with self.assertRaises(ToolError):
            s.call("stop_recipe", {})

    def test_one_recording_at_a_time_and_no_run_meanwhile(self):
        s = self.wsession()
        self.record_save_note(s)
        s.call("record_recipe", {"name": "x"})
        with self.assertRaises(ToolError):
            s.call("record_recipe", {"name": "y"})
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "save-note", "params": {"body": "b"}})
        self.assertIn("stop_recipe", str(cm.exception))

    def test_existing_name_needs_overwrite(self):
        s = self.wsession()
        self.record_save_note(s)
        with self.assertRaises(ToolError) as cm:
            s.call("record_recipe", {"name": "SAVE-NOTE"})
        self.assertIn("overwrite", str(cm.exception))
        s.call("record_recipe", {"name": "save-note", "overwrite": True})
        s.call("press_keys", {"keys": "ctrl+s", "screenshot": False})
        s.call("stop_recipe", {})
        self.assertEqual(len(self.stored("save-note")["steps"]), 1)

    def test_old_world_agent_without_paths(self):
        s = self.wsession()
        real = self.world.be.ui_elements

        def no_paths(query, window_check=None):
            res = real(query, window_check)
            for e in res["elements"]:
                e.pop("path", None)
            return res
        self.world.be.ui_elements = no_paths
        s.call("record_recipe", {"name": "old"})
        s.call("click_element", {"automation_id": "openBtn", "screenshot": False})
        with self.assertRaises(ToolError) as cm:
            s.call("stop_recipe", {})
        self.assertIn("ancestors are unknown", str(cm.exception))


class SecretTest(RecipeBase):
    TOKEN = "ghp_" + "a1B2c3D4e5F6g7H8i9J0" * 2

    def test_secret_example_values_are_refused(self):
        s = self.wsession()
        with self.assertRaises(ToolError) as cm:
            s.call("record_recipe", {"name": "x", "params": {"tok": self.TOKEN}})
        self.assertIn("secret", str(cm.exception))
        self.assertIsNone(s.recording)
        self.assertNotIn(self.TOKEN, self.raw_audit())

    def test_secret_text_is_never_recorded(self):
        s = self.wsession(ARMS_ALLOW_SECRETS="1")  # the user allowed typing it: still never stored in a recipe
        s.call("record_recipe", {"name": "sec"})
        s.call("click_element", {"name": "Text editor", "screenshot": False})
        s.call("type_text", {"text": self.TOKEN, "screenshot": False})
        self.assertIn(self.TOKEN, self.world.be.typed)
        with self.assertRaises(ToolError) as cm:
            s.call("stop_recipe", {})
        self.assertIn("looks like a secret", str(cm.exception))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "recipes", "sec.json")))

    def test_spelled_secret_keys_are_never_recorded(self):
        s = self.wsession(ARMS_ALLOW_SECRETS="1")
        s.call("record_recipe", {"name": "sec"})
        s.call("press_keys", {"keys": "p a s s w o r d shift+semicolon space h u n t e r 2 x", "screenshot": False})
        with self.assertRaises(ToolError):
            s.call("stop_recipe", {})

    def test_typing_after_clicking_a_password_field_is_not_recorded(self):
        s = self.wsession()
        s.call("record_recipe", {"name": "pw"})
        s.call("click_element", {"automation_id": "pw", "screenshot": False})
        s.call("type_text", {"text": "plain words", "screenshot": False})
        with self.assertRaises(ToolError) as cm:
            s.call("stop_recipe", {})
        self.assertIn("password field", str(cm.exception))

    def test_typing_into_a_focused_password_field_is_not_recorded(self):
        s = self.wsession()
        t = tree()
        t[3]["focused"] = True
        self.world.be.ui = {101: window(children=t)}
        s.call("record_recipe", {"name": "pw"})
        s.call("type_text", {"text": "plain words", "screenshot": False})
        with self.assertRaises(ToolError) as cm:
            s.call("stop_recipe", {})
        self.assertIn("password field", str(cm.exception))

    def test_navigation_keys_after_a_password_field_are_fine(self):
        s = self.wsession()
        s.call("record_recipe", {"name": "nav"})
        s.call("click_element", {"automation_id": "pw", "screenshot": False})
        s.call("press_keys", {"keys": "tab", "screenshot": False})
        s.call("stop_recipe", {})
        self.assertEqual(len(self.stored("nav")["steps"]), 2)

    def test_unreadable_window_fails_closed(self):
        s = self.wsession()
        s.call("record_recipe", {"name": "u"})
        self.world.be.ui = {}  # no foreground window to check
        s.call("type_text", {"text": "plain words", "screenshot": False})
        with self.assertRaises(ToolError) as cm:
            s.call("stop_recipe", {})
        self.assertIn("password field", str(cm.exception))

    def test_tampered_files_with_secrets_are_not_used(self):
        s = self.wsession()
        self.record_save_note(s)
        p = os.path.join(self.tmp, "recipes", "save-note.json")
        r = self.stored("save-note")
        r["steps"][2]["text"] = "password: " + self.TOKEN
        r["params"] = []
        with open(p, "w", encoding="utf-8") as f:
            json.dump(r, f)
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "save-note"})
        self.assertIn("secret", str(cm.exception))
        self.assertIn("NOT usable", text(s.call("list_recipes", {})))


class StoreTest(RecipeBase):
    def test_validation_of_files(self):
        s = self.wsession()
        self.record_save_note(s)
        folder = os.path.join(self.tmp, "recipes")
        good = self.stored("save-note")
        cases = {
            "coords": dict(good, steps=[dict(good["steps"][1], x=10)]),
            "unknown-step": dict(good, steps=[{"do": "click", "x": 1, "y": 2}]),
            "bad-type": dict(good, steps=[dict(good["steps"][1], element=dict(good["steps"][1]["element"],
                                                                              type="Rocket"))]),
            "undeclared": dict(good, params=[]),
            "waits": dict(good, params=[], steps=[{"do": "wait", "ms": 60000}] * 6),
            "too-many": dict(good, params=[], steps=[{"do": "wait", "ms": 1}] * (R.MAX_STEPS + 1)),
            "bad-keys": dict(good, params=[], steps=[{"do": "press_keys", "keys": "ctrl+nonsense"}]),
            "other-name": dict(good, name="else"),
        }
        for name, body in cases.items():
            with open(os.path.join(folder, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(dict(body, name=body["name"] if name == "other-name" else name), f)
        with open(os.path.join(folder, "junk.json"), "w", encoding="utf-8") as f:
            f.write("{not json")
        with open(os.path.join(folder, "big.json"), "w", encoding="utf-8") as f:
            f.write(" " * (R.MAX_FILE + 10))
        listed = text(s.call("list_recipes", {"steps": True}))
        for name in list(cases) + ["junk", "big"]:
            self.assertIn("- %s: NOT usable" % name, listed)
            with self.assertRaises(ToolError, msg=name):
                s.call("run_recipe", {"name": name})
        self.assertIn("- save-note: 6 step(s), params: body", listed)
        self.assertIn("2. left-click Edit#15 'Text editor'", listed)

    def test_listing_when_empty(self):
        s = self.wsession()
        self.assertIn("No recipes", text(s.call("list_recipes", {})))
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "nope"})
        self.assertIn("no recipe named", str(cm.exception))

    def test_recipe_count_is_bounded(self):
        s = self.wsession()
        with mock.patch.object(R, "MAX_RECIPES", 1):
            self.record_save_note(s)
            s.call("record_recipe", {"name": "second"})
            s.call("press_keys", {"keys": "ctrl+s", "screenshot": False})
            with self.assertRaises(ToolError) as cm:
                s.call("stop_recipe", {})
            self.assertIn("limit", str(cm.exception))


class RunWorldTest(RecipeBase):
    def test_replay_re_resolves_by_structure(self):
        s = self.wsession()
        self.record_save_note(s)
        be = self.world.be
        # the app "restarted": new runtime ids, the Save button moved
        be.ui = {101: window(children=tree(save_rect=(800, 200, 100, 40)))}
        be.log.clear()
        typed_before = len(be.typed)
        out = s.call("run_recipe", {"name": "save-note", "params": {"body": "bye"}, "screenshot": False})
        self.assertIn("all 6 step(s) done", text(out))
        clicks = self.ops(be, "click")
        self.assertEqual([(c["x"], c["y"]) for c in clicks], [(660, 450), (850, 220)])  # Edit, moved Save
        self.assertEqual(be.typed[typed_before:], "Note: bye!")
        self.assertEqual(self.ops(be, "keys")[-1]["combos"], [["ctrl", "s"]])
        self.assertEqual(len(self.ops(be, "focus")), 1)
        # every click went through click_element's point check
        self.assertEqual(len(self.ops(be, "element_at_point")), 4)  # before and after the rate limiter, per click
        tagged = [e for e in self.audit() if e.get("recipe") == "save-note" and e.get("result") == "ok"
                  and e["tool"] != "run_recipe"]
        self.assertEqual([e["tool"] for e in tagged],
                         ["focus_window", "click_element", "type_text", "click_element", "press_keys"])
        self.assertNotIn("bye", json.dumps([e for e in self.audit() if e.get("tool") == "run_recipe"])
                         .replace('"preview": "bye"', ""))

    def test_follow_up_screenshot(self):
        s = self.wsession()
        self.record_save_note(s)
        out = s.call("run_recipe", {"name": "save-note", "params": {"body": "x1"}})
        self.assertTrue(any(c.get("type") == "image" for c in out))

    def test_needs_a_screenshot_first(self):
        s = self.wsession()
        self.record_save_note(s)
        s.views.clear()
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "save-note", "params": {"body": "x1"}})
        self.assertIn("screenshot", str(cm.exception))

    def test_params_must_match(self):
        s = self.wsession()
        self.record_save_note(s)
        self.world.be.log.clear()
        for params in ({}, {"body": "a", "extra": "b"}):
            with self.assertRaises(ToolError) as cm:
                s.call("run_recipe", {"name": "save-note", "params": params})
            self.assertIn("takes the params body", str(cm.exception))
        with self.assertRaises(ToolError) as cm:  # a secret param stops the run before the first step
            s.call("run_recipe", {"name": "save-note", "params": {"body": SecretTest.TOKEN}})
        self.assertIn("not started", str(cm.exception))
        self.assertEqual([e for e in self.world.be.log if e["op"] not in ("capture",)], [])

    def test_ambiguous_window_stops_before_anything(self):
        s = self.wsession()
        self.record_save_note(s)
        be = self.world.be
        be.windows.append({"handle": 103, "title": "notes.txt - Notepad", "process": "notepad.exe", "pid": 77,
                           "rect": [0, 0, 100, 100], "minimized": False, "maximized": False, "foreground": False})
        be.log.clear()
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "save-note", "params": {"body": "b1"}})
        msg = str(cm.exception)
        self.assertIn("STOPPED at step 1 of 6", msg)
        self.assertIn("ambiguous: 2 windows", msg)
        self.assertIn("No step was done", msg)
        self.assertFalse(self.ops(be, "focus") + self.ops(be, "click") + self.ops(be, "type"))

    def test_missing_element_stops_there(self):
        s = self.wsession()
        self.record_save_note(s)
        t = tree()
        del t[1]["children"][0]  # the toolbar's Save is gone; the sidebar's (other path) must not stand in
        self.world.be.ui = {101: window(children=t)}
        self.world.be.log.clear()
        typed_before = len(self.world.be.typed)
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "save-note", "params": {"body": "b1"}})
        msg = str(cm.exception)
        self.assertIn("STOPPED at step 4 of 6", msg)
        self.assertIn("no element matches", msg)
        self.assertIn("Steps 1-3 were done", msg)
        self.assertEqual(len(self.ops(self.world.be, "click")), 1)
        self.assertEqual(self.world.be.typed[typed_before:], "Note: b1!")
        self.assertFalse(self.ops(self.world.be, "keys"))

    def test_ambiguous_element_stops(self):
        s = self.wsession()
        self.record_save_note(s)
        t = tree()
        t[1]["children"].append({"name": "Save", "control_type": 50000, "automation_id": "saveBtn",
                                 "rect": [500, 200, 80, 30]})
        self.world.be.ui = {101: window(children=t)}
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "save-note", "params": {"body": "b1"}})
        self.assertIn("ambiguous: 2 elements match", str(cm.exception))
        self.assertIn("step 4 of 6", str(cm.exception))

    def test_renamed_element_stops(self):
        s = self.wsession()
        self.record_save_note(s)
        t = tree()
        t[1]["children"][0]["name"] = "Speichern"
        self.world.be.ui = {101: window(children=t)}
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "save-note", "params": {"body": "b1"}})
        self.assertIn("step 4 of 6", str(cm.exception))

    def test_point_check_still_applies(self):
        s = self.wsession()
        self.record_save_note(s)
        self.world.be.ui_point_error = "COM failure"
        self.world.be.log.clear()
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "save-note", "params": {"body": "b1"}})
        self.assertIn("step 2 of 6", str(cm.exception))
        self.assertIn("click point", str(cm.exception))
        self.assertFalse(self.ops(self.world.be, "click"))

    def test_rate_limit_still_applies(self):
        s = self.wsession()
        self.record_save_note(s)
        s.rate = RateLimiter(1, 1)  # one action, then a minute's wait: refused, not slept through
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "save-note", "params": {"body": "b1"}})
        self.assertIn("rate limit", str(cm.exception))
        self.assertIn("STOPPED at step 2", str(cm.exception))


class RunHostTest(RecipeBase):
    def make_recipe(self, steps, name="r", params=(), ctx=None):
        ctx = ctx or {"process": "notepad.exe", "title": "Untitled - Notepad"}
        steps = [dict(x, context=dict(ctx)) if x["do"] in ("type_text", "press_keys") and "context" not in x else x
                 for x in steps]
        store = R.Store(os.path.join(self.tmp, "recipes"))
        store.save({"format": R.FORMAT, "name": name, "recorded_on": "world", "params": list(params),
                    "steps": steps}, overwrite=True)

    def test_host_needs_the_explicit_option(self):
        self.make_recipe([{"do": "press_keys", "keys": "ctrl+s"}])
        s = self.host_session()
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "r"})
        self.assertIn("only in the parallel world", str(cm.exception))
        self.assertFalse([e for e in self.host.log if e["op"] != "capture"])
        s.call("run_recipe", {"name": "r", "on_host": True, "screenshot": False})
        self.assertEqual(self.host.log[-1], {"op": "keys", "combos": [["ctrl", "s"]]})

    def test_option_does_not_bypass_consent(self):
        self.make_recipe([{"do": "press_keys", "keys": "ctrl+s"}])
        self.confirm_answer = False
        s = self.raw_host_session()
        with self.assertRaises(ToolError):
            s.call("run_recipe", {"name": "r", "on_host": True})
        self.assertFalse([e for e in self.host.log if e["op"] != "capture"])

    def test_option_does_not_bypass_the_shell_rule(self):
        self.make_recipe([{"do": "type_text", "text": "dir"}],
                         ctx={"process": "cmd.exe", "title": "Command Prompt"})
        s = self.host_session()
        self.host.fg_info = dict(CMD)
        self.host.fg_class = "ConsoleWindowClass"
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "r", "on_host": True})
        self.assertIn("STOPPED at step 1", str(cm.exception))
        self.assertEqual(self.host.typed, "")

    def test_human_activity_stops_the_run(self):
        self.make_recipe([{"do": "wait", "ms": 100}, {"do": "type_text", "text": "hello there"}])
        s = self.host_session()

        def human(t):
            self.host.tick = 900  # the user touched the keyboard during the wait step
        s.sleep = human
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "r", "on_host": True, "screenshot": False})
        msg = str(cm.exception)
        self.assertIn("STOPPED at step 2 of 2", msg)
        self.assertIn("human", msg)
        self.assertEqual(self.host.typed, "")

    def test_failsafe_stops_the_run(self):
        self.make_recipe([{"do": "press_keys", "keys": "ctrl+s"}])
        s = self.host_session()
        s.guard.trip("test")
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "r", "on_host": True})
        self.assertIn("FAIL-SAFE", str(cm.exception))
        self.assertFalse(self.ops(self.host, "keys"))

    def test_partial_input_while_recording_on_host(self):
        s = self.host_session()
        s.call("record_recipe", {"name": "part"})
        chunks = []

        def human():
            chunks.append(1)
            if len(chunks) == 2:
                self.host.human_typing = True
        self.host.after_chunk = human
        clock = [0.0]

        def tick():
            clock[0] += 0.1
            return clock[0]
        s.guard.clock = tick
        self.host.ui = {101: window()}
        with self.assertRaises(ToolError):
            s.call("type_text", {"text": "abcdefghij" * 30, "screenshot": False})
        with self.assertRaises(ToolError) as cm:
            s.call("stop_recipe", {})
        self.assertIn("stopped part-way", str(cm.exception))


class ReviewFixesTest(RecipeBase):
    def test_click_by_control_type_records_the_shown_name(self):
        s = self.wsession()
        s.call("record_recipe", {"name": "m"})
        s.call("click_element", {"control_type": "MenuBar", "screenshot": False})
        s.call("stop_recipe", {})
        self.assertEqual(self.stored("m")["steps"][0]["element"]["name"], "Menu")

    def test_click_by_index_records_the_shown_name(self):
        s = self.wsession()
        s.call("record_recipe", {"name": "m"})
        s.call("click_element", {"automation_id": "saveBtn", "index": 1, "expected_name": "Save",
                                 "screenshot": False})
        s.call("stop_recipe", {})
        self.assertEqual(self.stored("m")["steps"][0]["element"]["name"], "Save")

    def test_replay_does_not_click_another_button(self):
        s = self.wsession()
        t = tree()
        del t[1]["children"][0]["automation_id"]
        del t[1]["children"][1]
        t[4]["children"] = []
        self.world.be.ui = {101: window(children=t)}  # the only Button at that path: "Save", no id
        s.call("record_recipe", {"name": "b"})
        s.call("click_element", {"control_type": "Button", "screenshot": False})
        s.call("stop_recipe", {})
        t2 = tree()
        t2[1]["children"] = [{"name": "Delete", "control_type": 50000, "rect": [300, 200, 80, 30]}]
        self.world.be.ui = {101: window(children=t2)}
        self.world.be.log.clear()
        with self.assertRaises(ToolError):
            s.call("run_recipe", {"name": "b"})
        self.assertFalse(self.ops(self.world.be, "click"))

    def test_unnamed_unidentified_element_is_not_recorded(self):
        s = self.wsession()
        t = tree()
        t.append({"name": "", "control_type": 50000, "rect": [900, 900, 40, 40]})
        self.world.be.ui = {101: window(children=t)}
        s.call("record_recipe", {"name": "u"})
        els = [e for e in listing(s.call("list_elements", {"control_type": "Button"})) if not e["name"]]
        self.assertEqual(len(els), 1, els)
        out = s.call("click_element", {"id": els[0]["id"], "screenshot": False})
        self.assertIn("cannot be recorded", text(out))
        with self.assertRaises(ToolError) as cm:
            s.call("stop_recipe", {})
        self.assertIn("NOT saved", str(cm.exception))
        self.assertIn("no name and no automation id", str(cm.exception))

    def record_click_enter(self, s):
        s.call("record_recipe", {"name": "ce"})
        s.call("click_element", {"automation_id": "openBtn", "screenshot": False})
        s.call("press_keys", {"keys": "enter", "screenshot": False})
        s.call("stop_recipe", {})

    def test_typing_steps_record_the_foreground_window(self):
        s = self.wsession()
        self.record_save_note(s)
        r = self.stored("save-note")
        self.assertEqual(r["steps"][2]["context"], {"process": "notepad.exe", "title": "Untitled - Notepad"})
        self.assertEqual(r["steps"][4]["context"], {"process": "notepad.exe", "title": "Untitled - Notepad"})

    def test_unexpected_dialog_stops_before_enter(self):
        s = self.wsession()
        self.record_click_enter(s)
        be = self.world.be
        real = be.click

        def click_then_dialog(*a, **k):
            real(*a, **k)
            be.fg_info = {"process": "notepad.exe", "class": "#32770", "title": "Confirm Delete"}
        be.click = click_then_dialog
        be.log.clear()
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "ce"})
        self.assertIn("STOPPED at step 2 of 2", str(cm.exception))
        self.assertIn("foreground", str(cm.exception))
        self.assertFalse(self.ops(be, "keys"))

    def test_other_program_in_front_stops_typing(self):
        s = self.wsession()
        s.call("record_recipe", {"name": "tt"})
        s.call("type_text", {"text": "hello there", "screenshot": False})
        s.call("stop_recipe", {})
        be = self.world.be
        be.fg_info = {"process": "calc.exe", "class": "X", "title": "Untitled - Notepad"}
        be.log.clear()
        typed = len(be.typed)
        with self.assertRaises(ToolError) as cm:
            s.call("run_recipe", {"name": "tt"})
        self.assertIn("STOPPED at step 1", str(cm.exception))
        self.assertEqual(len(be.typed), typed)

    def test_unknown_foreground_stops(self):
        s = self.wsession()
        self.record_click_enter(s)
        self.world.be.fg_info = None
        self.world.be.log.clear()
        with self.assertRaises(ToolError):
            s.call("run_recipe", {"name": "ce"})
        self.assertFalse(self.ops(self.world.be, "keys"))

    def test_title_with_a_parameter_is_templated(self):
        s = self.wsession()
        self.world.be.fg_info = {"process": "notepad.exe", "class": "Notepad", "title": "report.txt - Notepad"}
        s.call("record_recipe", {"name": "tp", "params": {"file": "report.txt"}})
        s.call("press_keys", {"keys": "ctrl+s", "screenshot": False})
        s.call("stop_recipe", {})
        r = self.stored("tp")
        self.assertEqual(r["params"], ["file"])
        self.assertEqual(r["steps"][0]["context"]["title"], "{file} - Notepad")
        self.world.be.fg_info = {"process": "notepad.exe", "class": "Notepad", "title": "other.txt - Notepad"}
        self.world.be.log.clear()
        s.call("run_recipe", {"name": "tp", "params": {"file": "other.txt"}, "screenshot": False})
        self.assertEqual(len(self.ops(self.world.be, "keys")), 1)
        with self.assertRaises(ToolError):
            s.call("run_recipe", {"name": "tp", "params": {"file": "third.txt"}, "screenshot": False})

    def test_typing_step_without_context_is_invalid(self):
        with self.assertRaises(R.RecipeError):
            R.validate({"format": R.FORMAT, "name": "x", "recorded_on": "world", "params": [],
                        "steps": [{"do": "press_keys", "keys": "enter"}]})

    def test_store_refuses_links(self):
        s = self.wsession()
        self.record_save_note(s)
        folder = os.path.join(self.tmp, "recipes")
        store = R.Store(folder)
        good = self.stored("save-note")
        with mock.patch.object(R, "is_link", lambda p: os.path.basename(p) == "save-note.json"):
            with self.assertRaises(R.RecipeError):
                store.load("save-note")
            with self.assertRaises(R.RecipeError):
                store.save(good, True)
        with mock.patch.object(R, "is_link", lambda p: p == folder):
            with self.assertRaises(R.RecipeError):
                store.load("save-note")
            with self.assertRaises(R.RecipeError):
                store.names()
            with self.assertRaises(R.RecipeError):
                store.save(good, True)
        self.assertEqual(store.load("save-note")["name"], "save-note")

    def test_tmp_names_are_unique(self):
        s = self.wsession()
        self.record_save_note(s)
        store = R.Store(os.path.join(self.tmp, "recipes"))
        good = self.stored("save-note")
        seen = []
        real = os.replace
        with mock.patch.object(os, "replace", side_effect=lambda a, b: (seen.append(a), real(a, b))[1]):
            store.save(good, True)
            store.save(good, True)
        self.assertEqual(len(set(seen)), 2)
        self.assertEqual([f for f in os.listdir(store.folder) if f.endswith(".tmp")], [])

    def test_short_example_is_refused_and_whole_tokens_only(self):
        s = self.wsession()
        with self.assertRaises(ToolError):
            s.call("record_recipe", {"name": "sh", "params": {"x": "ab"}})
        tpl, used = R.templatize("a table and ab", {"w": "abc"})
        self.assertEqual(tpl, "a table and ab")
        tpl, used = R.templatize("a tableau and table", {"w": "table"})
        self.assertEqual(tpl, "a tableau and {w}")
        self.assertEqual(used, ["w"])
        tpl, _ = R.templatize("x report.txt, y", {"f": "report.txt"})
        self.assertEqual(tpl, "x {f}, y")

    def test_click_query_asks_for_onscreen_elements_only(self):
        s = self.wsession()
        self.record_save_note(s)
        queries = []
        real = self.world.be.ui_elements

        def spy(query, window_check=None):
            queries.append(dict(query))
            return real(query, window_check)
        self.world.be.ui_elements = spy
        s.call("run_recipe", {"name": "save-note", "params": {"body": "x1"}, "screenshot": False})
        self.assertTrue(queries)
        self.assertTrue(all(q.get("offscreen") is False for q in queries), queries)

    def test_truncated_walk_stops_the_click(self):
        s = self.wsession()
        self.record_save_note(s)
        for why in ("errors", "time", "nodes", "limit"):
            real = self.world.be.ui_elements

            def trunc(query, window_check=None, _why=why, _real=real):
                res = _real(query, window_check)
                res["truncated"] = list(res["truncated"]) + [_why]
                return res
            self.world.be.ui_elements = trunc
            self.world.be.log.clear()
            with self.assertRaises(ToolError, msg=why) as cm:
                s.call("run_recipe", {"name": "save-note", "params": {"body": "x1"}, "screenshot": False})
            self.assertIn("could not be read completely", str(cm.exception), why)
            self.assertFalse(self.ops(self.world.be, "click"), why)

    def test_unknown_or_empty_foreground_at_record_time_is_unsavable(self):
        for fg in (None, {}, {"process": "", "title": "x"}):
            for tool, args in (("press_keys", {"keys": "ctrl+s"}), ("type_text", {"text": "hello there"})):
                s = self.wsession()
                s.call("record_recipe", {"name": "fgx", "overwrite": True})
                self.world.be.fg_info = fg
                s.call(tool, dict(args, screenshot=False)) if fg is not None else self._try(s, tool, args)
                self.assertTrue(s.recording.problems, (fg, tool))
                with self.assertRaises(ToolError) as cm:
                    s.call("stop_recipe", {})
                self.assertIn("foreground window could not be identified", str(cm.exception))
                self.world.be.fg_info = {"process": "notepad.exe", "class": "Notepad", "title": "Untitled - Notepad"}

    def _try(self, s, tool, args):
        try:
            s.call(tool, dict(args, screenshot=False))
        except ToolError:
            pass

    def test_unknown_or_empty_foreground_at_replay_sends_nothing(self):
        s = self.wsession()
        s.call("record_recipe", {"name": "two"})
        s.call("type_text", {"text": "hello there", "screenshot": False})
        s.call("stop_recipe", {})
        s.call("record_recipe", {"name": "keys"})
        s.call("press_keys", {"keys": "ctrl+s", "screenshot": False})
        s.call("stop_recipe", {})
        be = self.world.be
        for fg in (None, {}, {"process": "", "title": "Untitled - Notepad"}):
            be.fg_info = fg
            be.log.clear()
            typed = len(be.typed)
            for name in ("two", "keys"):
                with self.assertRaises(ToolError, msg=repr(fg)) as cm:
                    s.call("run_recipe", {"name": name, "screenshot": False})
                self.assertIn("STOPPED at step 1", str(cm.exception))
                self.assertIn("cannot be identified", str(cm.exception), repr(fg))
            self.assertEqual(len(be.typed), typed)
            self.assertFalse(self.ops(be, "keys"))

    def test_context_must_be_text(self):
        for title in (5, None, ["x"], {"a": 1}):
            with self.assertRaises(R.RecipeError, msg=repr(title)):
                R.validate({"format": R.FORMAT, "name": "x", "recorded_on": "world", "params": [],
                            "steps": [{"do": "press_keys", "keys": "enter",
                                       "context": {"process": "a.exe", "title": title}}]})
        with self.assertRaises(R.RecipeError):
            R.validate({"format": R.FORMAT, "name": "x", "recorded_on": "world", "params": [],
                        "steps": [{"do": "press_keys", "keys": "enter", "context": {"process": 7, "title": "t"}}]})

    def test_unhashable_params_are_a_recipe_error(self):
        for params in ([["x"]], [{}], [1], "x", [None]):
            with self.assertRaises(R.RecipeError, msg=repr(params)):
                R.validate({"format": R.FORMAT, "name": "x", "recorded_on": "world", "params": params,
                            "steps": [{"do": "wait", "ms": 1}]})

    def test_load_wraps_odd_files(self):
        s = self.wsession()
        folder = os.path.join(self.tmp, "recipes")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "odd.json"), "w", encoding="utf-8") as f:
            json.dump({"format": R.FORMAT, "name": "odd", "recorded_on": "world", "params": [["x"]],
                       "steps": [{"do": "wait", "ms": 1}]}, f)
        self.assertIn("- odd: NOT usable", text(s.call("list_recipes", {})))
        with self.assertRaises(ToolError):
            s.call("run_recipe", {"name": "odd"})

    def test_click_with_any_name_and_no_automation_id_is_invalid(self):
        step = {"do": "click_element", "window": {"process": "notepad.exe", "title": "*"},
                "element": {"type": "Button", "automation_id": "", "name": "*", "path": []},
                "button": "left", "double": False, "modifiers": ""}
        with self.assertRaises(R.RecipeError):
            R.validate({"format": R.FORMAT, "name": "x", "recorded_on": "world", "params": [], "steps": [step]})
        ok = dict(step, element=dict(step["element"], automation_id="saveBtn"))
        R.validate({"format": R.FORMAT, "name": "x", "recorded_on": "world", "params": [], "steps": [ok]})

    def test_truncated_password_check_fails_closed_when_recording(self):
        be = self.world.be
        for why in ("errors", "time", "nodes", "limit", "depth"):
            s = self.wsession()
            real = be.ui_elements

            def trunc(query, window_check=None, _why=why, _real=real):
                res = _real(query, window_check)
                res["truncated"] = list(res["truncated"]) + [_why]
                return res
            be.ui_elements = trunc
            try:
                s.call("record_recipe", {"name": "tr", "overwrite": True})
                s.call("press_keys", {"keys": "a", "screenshot": False})
                self.assertTrue(any("could not be read completely" in p for p in s.recording.problems), why)
                with self.assertRaises(ToolError, msg=why) as cm:
                    s.call("stop_recipe", {})
                self.assertIn("NOT saved", str(cm.exception))
            finally:
                be.ui_elements = real

    def test_record_refuses_a_link_at_the_recipe_path(self):
        s = self.wsession()
        with mock.patch.object(R, "is_link", lambda p: os.path.basename(p) == "lnk.json"):
            for ow in (False, True):
                with self.assertRaises(ToolError, msg=str(ow)) as cm:
                    s.call("record_recipe", {"name": "lnk", "overwrite": ow})
                self.assertIn("link", str(cm.exception))
        self.assertIsNone(s.recording)

    def test_click_without_name_and_automation_id_is_invalid(self):
        step = {"do": "click_element", "window": {"process": "notepad.exe", "title": "*"},
                "element": {"type": "Button", "automation_id": "", "name": "", "path": []},
                "button": "left", "double": False, "modifiers": ""}
        with self.assertRaises(R.RecipeError):
            R.validate({"format": R.FORMAT, "name": "x", "recorded_on": "world", "params": [], "steps": [step]})

    def test_foreign_subtree_makes_password_check_unverifiable(self):
        s = self.wsession()
        t = tree()
        t.append({"name": "Hosted", "control_type": 50004, "automation_id": "hp", "password": True, "pid": 9999,
                  "rect": [210, 650, 300, 24]})
        self.world.be.ui = {101: window(children=t)}
        s.call("record_recipe", {"name": "fo"})
        s.call("type_text", {"text": "plain words", "screenshot": False})
        self.assertTrue(any("could not be read completely" in p for p in s.recording.problems), s.recording.problems)
        with self.assertRaises(ToolError) as cm:
            s.call("stop_recipe", {})
        self.assertIn("NOT saved", str(cm.exception))

    def test_wildcard_only_name_without_automation_id_is_invalid(self):
        for name in ("*", " * ", "**", ""):
            step = {"do": "click_element", "window": {"process": "notepad.exe", "title": "*"},
                    "element": {"type": "Button", "automation_id": "", "name": name, "path": []},
                    "button": "left", "double": False, "modifiers": ""}
            with self.assertRaises(R.RecipeError, msg=repr(name)):
                R.validate({"format": R.FORMAT, "name": "x", "recorded_on": "world", "params": [], "steps": [step]})

    def test_failed_follow_up_screenshot_makes_the_recording_unsavable(self):
        from claude_arms.backends.base import BackendUnavailable
        s = self.wsession()
        s.call("record_recipe", {"name": "fu"})
        s.call("click_element", {"automation_id": "openBtn", "screenshot": False})
        be = self.world.be

        def boom(*a, **k):
            raise BackendUnavailable("the world went away")
        be.capture = boom
        with self.assertRaises(ToolError):
            s.call("press_keys", {"keys": "ctrl+s"})  # the keys went out; the screenshot after them fails
        self.assertTrue(self.ops(be, "keys"))
        self.assertIsNotNone(s.recording)
        self.assertTrue(any("sent but the call failed afterwards" in p for p in s.recording.problems),
                        s.recording.problems)

    def test_rec_ctx_is_reset_for_every_call(self):
        from claude_arms.backends.base import BackendUnavailable
        s = self.wsession()
        s.call("record_recipe", {"name": "rc"})
        be = self.world.be

        def boom(*a, **k):
            raise BackendUnavailable("the world went away")
        be.capture = boom
        with self.assertRaises(ToolError):
            s.call("press_keys", {"keys": "ctrl+s"})
        sent = [p for p in s.recording.problems if "sent but the call failed afterwards" in p]
        self.assertEqual(len(sent), 1, s.recording.problems)
        before = list(s.recording.problems)
        with self.assertRaises(ToolError):  # fails before any input is sent
            s.call("click_element", {"name": "No such thing", "screenshot": False})
        self.assertEqual(s.recording.problems, before)

    def test_unexpected_exception_is_audited(self):
        s = self.wsession()
        self.record_click_enter(s)
        with mock.patch.object(type(s), "t_press_keys", side_effect=RuntimeError("boom")):
            with self.assertRaises(ToolError) as cm:
                s.call("run_recipe", {"name": "ce", "screenshot": False})
        self.assertIn("STOPPED at step 2", str(cm.exception))
        stopped = [e for e in self.audit() if e.get("result") == "stopped"]
        self.assertEqual(len(stopped), 1)
        self.assertIsNone(s.running_recipe)


if __name__ == "__main__":
    unittest.main()
