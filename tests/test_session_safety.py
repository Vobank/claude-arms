"""Safety claims checked end to end through tools.Session / server.MCPServer with fake backends.

Nothing here touches the real desktop: the "host" is a FakeBackend with fake input probes, the world
is an in-memory fake.
"""

import json
import os
import shutil
import tempfile
import unittest

from claude_arms.backends.fake import FakeBackend
from claude_arms.config import Config
from claude_arms.server import MCPServer
from claude_arms.tools import Session, ToolError


class FakeHost(FakeBackend):
    """A fake real desktop: input-activity tick and key state are controlled by the test."""

    def __init__(self):
        super().__init__()
        self.tick = 1
        self.human_typing = False  # each read of the tick then shows fresh input
        self.down = set()
        self.after_chunk = None  # called by FakeBackend after each typed chunk / key combo

    def last_input_tick(self):
        if self.human_typing:
            self.tick += 1
        return self.tick

    def key_down(self, vk):
        return vk in self.down


class FakeWorld:
    def __init__(self):
        self.be = FakeBackend()

    def backend(self):
        return self.be

    def drop(self):
        pass

    def status(self):
        return {"state": "running", "kind": "fake"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.host = FakeHost()
        self.world = FakeWorld()
        self.factory_calls = 0
        self.sessions = []

    def factory(self):
        self.factory_calls += 1
        return self.host

    def session(self, **env):
        e = {"ARMS_STATE_DIR": self.tmp}
        e.update(env)
        s = Session(Config.from_env(e), world=self.world, host_factory=self.factory, sleep=lambda t: None)
        self.sessions.append(s)
        self.addCleanup(s.close)
        return s

    def host_session(self, **env):
        return self.session(ARMS_ALLOW_HOST="1", ARMS_TARGET="host", **env)

    def raw_audit(self):
        with open(os.path.join(self.tmp, "audit.jsonl"), encoding="utf-8") as f:
            return f.read()

    def audit(self):
        path = os.path.join(self.tmp, "audit.jsonl")
        with open(path, encoding="utf-8") as f:
            return [json.loads(x) for x in f]


class HostGatingTest(Base):
    def test_host_disabled_by_default(self):
        s = self.session()
        self.assertEqual(s.target, "world")
        with self.assertRaises(ToolError) as cm:
            s.call("set_target", {"target": "host"})
        self.assertIn("ARMS_ALLOW_HOST", str(cm.exception))
        self.assertEqual(self.factory_calls, 0)
        self.assertEqual(s.target, "world")

    def test_target_host_without_allow_is_ignored(self):
        s = self.session(ARMS_TARGET="host")
        self.assertEqual(s.target, "world")
        self.assertEqual(self.factory_calls, 0)
        self.assertIn("ARMS_ALLOW_HOST", json.dumps(s.notes))

    def test_allow_host_alone_does_not_let_the_model_switch(self):
        s = self.session(ARMS_ALLOW_HOST="1")
        with self.assertRaises(ToolError) as cm:
            s.call("set_target", {"target": "host"})
        msg = str(cm.exception)
        self.assertIn("ARMS_TARGET=host", msg)
        self.assertIn("restart", msg.lower())
        self.assertEqual(self.factory_calls, 0)
        self.assertEqual(s.target, "world")
        self.assertEqual(self.host.log, [])

    def test_started_on_host_can_switch_back_and_forth(self):
        s = self.host_session()
        self.assertEqual(s.target, "host")
        s.call("set_target", {"target": "world"})
        self.assertEqual(s.target, "world")
        s.call("set_target", {"target": "host"})
        self.assertEqual(s.target, "host")

    def test_baseline_is_set_when_host_becomes_active(self):
        s = self.host_session()
        self.host.tick = 500  # the human typed after the server started
        with self.assertRaises(ToolError) as cm:
            s.call("type_text", {"text": "hello", "screenshot": False})
        self.assertIn("human", str(cm.exception))
        self.assertEqual(self.host.typed, "")


class FailSafeTest(Base):
    def test_tripped_failsafe_refuses_every_host_call(self):
        s = self.host_session()
        s.call("screenshot", {})
        s.guard.trip("test")
        for name, args in (("screenshot", {}), ("list_windows", {}), ("wait", {"ms": 0}),
                           ("focus_window", {"title": "Notepad"}), ("click", {"x": 10, "y": 10}),
                           ("type_text", {"text": "x"}), ("press_keys", {"keys": "enter"}),
                           ("set_target", {"target": "host"})):
            with self.assertRaises(ToolError, msg=name) as cm:
                s.call(name, args)
            self.assertIn("FAIL-SAFE", str(cm.exception), name)
        self.assertEqual([e for e in self.host.log if e["op"] != "capture"], [])
        # the world is unaffected
        s.call("set_target", {"target": "world"})
        s.call("screenshot", {})

    def test_reset_is_not_a_tool(self):
        s = self.host_session()
        from claude_arms.tools import TOOL_NAMES
        self.assertFalse([n for n in TOOL_NAMES if "reset" in n or "arm" in n])
        self.assertIsNotNone(s.guard)

    def test_corner_of_a_secondary_monitor_trips(self):
        s = self.host_session()
        s.call("screenshot", {})
        self.host.cursor = (-1920, 1079)  # bottom-left corner of the left monitor
        with self.assertRaises(ToolError) as cm:
            s.call("screenshot", {})
        self.assertIn("FAIL-SAFE", str(cm.exception))


class AbortMidActionTest(Base):
    TEXT = "abcdefghij" * 30  # 300 characters, many chunks

    def test_failsafe_mid_type_stops_typing(self):
        s = self.host_session()
        chunks = []

        def flick():
            chunks.append(1)
            if len(chunks) == 3:
                self.host.cursor = (2559, 0)  # top-right corner of the primary monitor
        self.host.after_chunk = flick
        with self.assertRaises(ToolError) as cm:
            s.call("type_text", {"text": self.TEXT, "screenshot": False})
        msg = str(cm.exception)
        self.assertIn("STOPPED", msg)
        self.assertLess(len(self.host.typed), len(self.TEXT))
        self.assertIn("%d of %d" % (len(self.host.typed), len(self.TEXT)), msg)
        self.assertIsNotNone(s.guard.tripped)
        with self.assertRaises(ToolError):
            s.call("screenshot", {})
        self.assertEqual(self.audit()[-2]["result"], "aborted")

    def test_human_typing_mid_type_stops_and_is_not_erased(self):
        s = self.host_session()
        chunks = []

        def human():
            chunks.append(1)
            if len(chunks) == 2:
                self.host.human_typing = True
        self.host.after_chunk = human
        clock = [0.0]

        def tick():  # 0.1 s passes between any two looks at the clock
            clock[0] += 0.1
            return clock[0]
        s.guard.clock = tick
        with self.assertRaises(ToolError) as cm:
            s.call("type_text", {"text": self.TEXT, "screenshot": False})
        self.assertIn("STOPPED", str(cm.exception))
        self.assertIn("human", str(cm.exception))
        typed = len(self.host.typed)
        self.assertLess(typed, len(self.TEXT))
        self.host.human_typing = False
        # the human activity is not wiped by the action's cleanup: the next step is refused too
        with self.assertRaises(ToolError) as cm:
            s.call("press_keys", {"keys": "enter", "screenshot": False})
        self.assertIn("human", str(cm.exception))
        self.assertEqual(len(self.host.typed), typed)

    def test_input_during_the_follow_up_delay_is_not_erased(self):
        s = self.host_session(ARMS_SETTLE_MS="400")
        s.call("screenshot", {})

        def sleep(d):
            if d == 0.4:  # the human clicks while we wait for the UI to settle
                self.host.tick += 1
        s.sleep = sleep
        s.call("press_keys", {"keys": "a"})  # returns a follow-up screenshot
        with self.assertRaises(ToolError) as cm:
            s.call("press_keys", {"keys": "b", "screenshot": False})
        self.assertIn("human", str(cm.exception))
        s.call("screenshot", {})  # the model looks again: it may go on
        s.call("press_keys", {"keys": "c", "screenshot": False})

    def test_mouse_moved_while_typing_stops(self):
        s = self.host_session()

        def human():
            self.host.cursor = (900, 700)
        self.host.after_chunk = human
        with self.assertRaises(ToolError) as cm:
            s.call("type_text", {"text": self.TEXT, "screenshot": False})
        self.assertIn("mouse moved", str(cm.exception))

    def test_failsafe_hotkey_mid_key_sequence(self):
        s = self.host_session()

        def hotkey():
            self.host.down = {0x11, 0x12, 0x7B}
        self.host.after_chunk = hotkey
        with self.assertRaises(ToolError) as cm:
            s.call("press_keys", {"keys": "down down down down", "screenshot": False})
        self.assertIn("1 of 4", str(cm.exception))

    def test_world_actions_are_not_interrupted(self):
        s = self.session()
        s.call("type_text", {"text": self.TEXT, "screenshot": False})
        self.assertEqual(self.world.be.typed, self.TEXT)


class DenylistTest(Base):
    def test_dangerous_combos_refused_on_host(self):
        s = self.host_session()
        for keys in ("win+l", "win+x u u", "ctrl+alt+delete", "ctrl+alt+del", "lwin+L", "alt+ctrl+delete"):
            with self.assertRaises(ToolError, msg=keys) as cm:
                s.call("press_keys", {"keys": keys, "screenshot": False})
            self.assertIn("ask the user", str(cm.exception).lower(), keys)
        self.assertFalse([e for e in self.host.log if e["op"] == "keys"])

    def test_alt_f4_depends_on_the_foreground(self):
        s = self.host_session()
        s.call("press_keys", {"keys": "alt+f4", "screenshot": False})  # Notepad in front: fine
        for cls in ("Progman", "WorkerW", "Shell_TrayWnd", None):
            self.host.fg_class = cls
            with self.assertRaises(ToolError, msg=cls):
                s.call("press_keys", {"keys": "alt+f4", "screenshot": False})
        self.host.fg_class = "Notepad"
        with self.assertRaises(ToolError):
            s.call("press_keys", {"keys": "alt+f4 alt+f4", "screenshot": False})

    def test_power_commands_refused_on_host(self):
        s = self.host_session()
        for text in ("shutdown /s /t 0\n", "Stop-Computer -Force", "rundll32.exe user32.dll,LockWorkStation"):
            with self.assertRaises(ToolError, msg=text) as cm:
                s.call("type_text", {"text": text, "screenshot": False})
            self.assertIn("ask the user", str(cm.exception).lower())
        self.assertEqual(self.host.typed, "")
        with self.assertRaises(ToolError):  # typed key by key
            s.call("press_keys", {"keys": "s h u t d o w n space slash s enter", "screenshot": False})

    def test_world_may_do_what_it_wants(self):
        s = self.session()
        s.call("press_keys", {"keys": "win+l", "screenshot": False})
        s.call("type_text", {"text": "shutdown /s /t 0\n", "screenshot": False})
        self.assertIn("shutdown", self.world.be.typed)


class RateAndAuditTest(Base):
    def test_rate_limit_is_wired(self):
        s = self.session(ARMS_RATE_LIMIT="1", ARMS_RATE_BURST="1")
        s.call("press_keys", {"keys": "a", "screenshot": False})
        with self.assertRaises(ToolError) as cm:
            s.call("press_keys", {"keys": "b", "screenshot": False})
        self.assertIn("rate limit", str(cm.exception))
        self.assertEqual(self.audit()[-1]["result"], "rate-limited")

    def test_host_audit_keeps_no_text(self):
        s = self.host_session()
        s.call("type_text", {"text": "meeting notes for friday", "screenshot": False})
        raw = self.raw_audit()
        self.assertNotIn("meeting", raw)
        entry = [e for e in self.audit() if e.get("tool") == "type_text"][-1]
        self.assertEqual(entry["args"]["text"]["chars"], 24)
        self.assertNotIn("preview", entry["args"]["text"])

    def test_secret_never_reaches_the_log(self):
        s = self.session()
        with self.assertRaises(ToolError):
            s.call("type_text", {"text": "pass: Tr0ub4dor&3xyz", "screenshot": False})
        raw = self.raw_audit()
        self.assertNotIn("Tr0ub4dor", raw)

    def test_broken_audit_log_is_reported(self):
        blocker = os.path.join(self.tmp, "blocker")
        open(blocker, "w").close()
        s = self.session(ARMS_AUDIT_LOG=os.path.join(blocker, "audit.jsonl"))
        out = s.call("press_keys", {"keys": "a", "screenshot": False})
        self.assertIn("AUDIT LOG", " ".join(c.get("text", "") for c in out))
        with self.assertRaises(ToolError) as cm:
            s.call("press_keys", {"keys": "nokey", "screenshot": False})
        self.assertIn("AUDIT LOG", str(cm.exception))


class MCPRobustnessTest(Base):
    def server(self, **env):
        return MCPServer(self.session(**env))

    def test_empty_batch_gets_an_error(self):
        out = json.loads(self.server().handle_line(b"[]"))
        self.assertEqual(out["error"]["code"], -32600)

    def test_deep_nesting_is_a_parse_error(self):
        out = json.loads(self.server().handle_line(b"[" * 100000 + b"]" * 100000))
        self.assertEqual(out["error"]["code"], -32700)

    def test_huge_numbers_are_rejected_cleanly(self):
        srv = self.server()
        srv.session.call("screenshot", {})
        for args in ({"region": [1e400, 0, 10, 10]}, {"region": [0, 0, -1e400, 10]}):
            line = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                               "params": {"name": "screenshot", "arguments": args}})
            line = line.replace("Infinity", "1e400")
            out = json.loads(srv.handle_line(line.encode()))
            self.assertTrue(out["result"]["isError"])
            self.assertNotIn("internal error", out["result"]["content"][0]["text"])
        line = b'{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"click","arguments":{"x":1e400,"y":NaN}}}'
        out = json.loads(srv.handle_line(line))
        self.assertTrue(out["result"]["isError"])
        self.assertNotIn("internal error", out["result"]["content"][0]["text"])

    def test_screenshot_description_uses_configured_max_side(self):
        srv = self.server(ARMS_MAX_SIDE="1600")
        tools = srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
        desc = [t for t in tools if t["name"] == "screenshot"][0]["description"]
        self.assertIn("1600", desc)
        self.assertNotIn("1280", desc)


if __name__ == "__main__":
    unittest.main()
