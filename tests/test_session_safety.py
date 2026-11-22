"""Safety claims checked end to end through tools.Session / server.MCPServer with fake backends.

Nothing here touches the real desktop: the "host" is a FakeBackend with fake input probes, the world
is an in-memory fake.
"""

import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from claude_arms.backends.fake import FakeBackend
from claude_arms.config import Config
from claude_arms.server import MCPServer
from claude_arms.tools import Session, ToolError
from tests import layouts as L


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
        self.confirm_answer = True  # what the (mocked) host-consent dialog answers
        self.confirm_calls = 0
        self.session_present = True  # the user's desktop is in front (False: locked / switched away)
        self.now = 1000.0  # the sessions' clock (idle lapse of the host permission)

    def present(self):
        return self.session_present

    def clock(self):
        return self.now

    def factory(self):
        self.factory_calls += 1
        return self.host

    def confirm(self):
        self.confirm_calls += 1
        if isinstance(self.confirm_answer, BaseException):
            raise self.confirm_answer
        return self.confirm_answer

    def session(self, **env):
        e = {"ARMS_STATE_DIR": self.tmp}
        e.update(env)
        s = Session(Config.from_env(e), world=self.world, host_factory=self.factory, sleep=lambda t: None,
                    confirm_host=self.confirm, session_check=self.present, clock=self.clock)
        self.sessions.append(s)
        self.addCleanup(s.close)
        return s

    def raw_host_session(self, **env):
        """Host enabled at startup; the consent dialog has not been shown yet."""
        return self.session(ARMS_ALLOW_HOST="1", ARMS_TARGET="host", **env)

    def host_session(self, **env):
        """Host enabled, the human said yes, and the model has taken its first look."""
        s = self.raw_host_session(**env)
        s.call("screenshot", {})
        return s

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

    def test_switching_back_to_host_keeps_human_activity(self):
        s = self.host_session()
        s.call("set_target", {"target": "world"})
        self.host.tick = 900  # the human used the real desktop while Claude was in the world
        s.call("set_target", {"target": "host"})
        self.assertEqual(s.guard.baseline, 1)  # not re-baselined by the switch
        s.guard.look_required = None  # even if the fresh-look rule were bypassed, the activity is still seen
        with self.assertRaises(ToolError) as cm:
            s.call("type_text", {"text": "hello", "screenshot": False})
        self.assertIn("human", str(cm.exception))
        self.assertEqual(self.host.typed, "")

    def test_switching_back_to_host_needs_a_fresh_screenshot(self):
        s = self.host_session()
        self.assertIn("host", s.views)
        s.call("set_target", {"target": "world"})
        s.call("set_target", {"target": "host"})
        self.assertNotIn("host", s.views)  # the old host screenshot is discarded
        with self.assertRaises(ToolError) as cm:
            s.call("click", {"x": 10, "y": 10, "screenshot": False})
        self.assertIn("screenshot", str(cm.exception))
        with self.assertRaises(ToolError) as cm:
            s.call("press_keys", {"keys": "enter", "screenshot": False})
        self.assertIn("fresh screenshot", str(cm.exception))
        with self.assertRaises(ToolError):
            s.call("screenshot", {"region": [0, 0, 10, 10]})  # zooming into the stale view is refused too
        self.assertEqual([e for e in self.host.log if e["op"] != "capture"], [])
        s.call("screenshot", {})
        s.call("press_keys", {"keys": "enter", "screenshot": False})
        self.assertTrue([e for e in self.host.log if e["op"] == "keys"])

    def test_staying_on_host_does_not_force_a_new_look(self):
        s = self.host_session()
        s.call("set_target", {"target": "host"})
        s.call("press_keys", {"keys": "enter", "screenshot": False})

    def test_baseline_is_set_when_host_becomes_active(self):
        s = self.host_session()
        self.host.tick = 500  # the human typed after the host became active
        with self.assertRaises(ToolError) as cm:
            s.call("type_text", {"text": "hello", "screenshot": False})
        self.assertIn("human", str(cm.exception))
        self.assertEqual(self.host.typed, "")


class HostConsentTest(Base):
    """Env vars only make the host possible; the human's "Yes" in a native dialog enables it."""

    def test_nothing_happens_on_the_host_before_the_dialog(self):
        s = self.raw_host_session()
        self.assertEqual(self.confirm_calls, 0)  # not at startup: only when the host is first used
        self.assertEqual(self.factory_calls, 0)
        self.assertIn("confirm", s.call("world_status", {})[0]["text"])
        s.call("screenshot", {})
        self.assertEqual((self.confirm_calls, self.factory_calls), (1, 1))
        s.call("screenshot", {})
        s.call("set_target", {"target": "world"})
        s.call("set_target", {"target": "host"})
        self.assertEqual(self.confirm_calls, 1)  # asked once per server process

    def test_no_refuses_host_and_is_not_asked_again(self):
        self.confirm_answer = False
        s = self.raw_host_session()
        with self.assertRaises(ToolError) as cm:
            s.call("screenshot", {})
        msg = str(cm.exception)
        self.assertIn("declined", msg)
        self.assertIn("world", msg)
        self.assertEqual(self.factory_calls, 0)  # the host backend was never even created
        self.assertEqual(self.host.log, [])
        self.assertEqual(s.target, "world")
        with self.assertRaises(ToolError) as cm:
            s.call("set_target", {"target": "host"})
        self.assertIn("declined", str(cm.exception))
        self.assertEqual(self.confirm_calls, 1)  # no nagging: a "No" holds until the server restarts
        s.call("type_text", {"text": "x", "screenshot": False})  # goes to the world, which keeps working
        s.call("screenshot", {})
        self.assertEqual(self.world.be.typed, "x")
        self.assertEqual(self.host.log, [])
        self.assertIn("declined", s.call("world_status", {})[0]["text"])
        self.assertTrue([e for e in self.audit() if e.get("consent") == "no"])

    def test_a_failing_dialog_counts_as_no(self):
        self.confirm_answer = OSError("no desktop")
        s = self.raw_host_session()
        with self.assertRaises(ToolError), self.assertLogs("claude_arms", "WARNING"):
            s.call("screenshot", {})
        self.assertEqual(self.factory_calls, 0)

    def test_no_environment_variable_skips_the_dialog(self):
        self.confirm_answer = False
        s = self.raw_host_session(ARMS_HOST_CONFIRMED="1", ARMS_CONFIRM_HOST="0", ARMS_SKIP_CONFIRM="1",
                                  ARMS_ASSUME_YES="1", ARMS_YES="1", ARMS_ALLOW_SECRETS="1")
        with self.assertRaises(ToolError):
            s.call("screenshot", {})
        self.assertEqual(self.confirm_calls, 1)

    def test_first_action_after_yes_needs_a_screenshot(self):
        s = self.raw_host_session()
        with self.assertRaises(ToolError) as cm:
            s.call("type_text", {"text": "hello", "screenshot": False})  # the dialog is shown here
        self.assertIn("screenshot", str(cm.exception))
        self.assertEqual(self.confirm_calls, 1)
        self.assertEqual(self.host.typed, "")
        s.call("screenshot", {})
        s.call("type_text", {"text": "hello", "screenshot": False})
        self.assertEqual(self.host.typed, "hello")

    def test_any_base_exception_in_the_dialog_counts_as_no(self):
        class Odd(BaseException):
            pass
        self.confirm_answer = Odd("odd")
        s = self.raw_host_session()
        with self.assertRaises(ToolError), self.assertLogs("claude_arms", "WARNING"):
            s.call("screenshot", {})
        self.assertIs(s.host_consent, False)
        self.assertEqual(self.factory_calls, 0)

    def test_ctrl_c_in_the_dialog_is_recorded_as_no_and_passed_on(self):
        self.confirm_answer = KeyboardInterrupt()
        s = self.raw_host_session()
        with self.assertRaises(KeyboardInterrupt), self.assertLogs("claude_arms", "WARNING"):
            s.call("screenshot", {})
        self.assertIs(s.host_consent, False)
        self.assertEqual(s.target, "world")
        self.assertEqual(self.factory_calls, 0)
        self.assertTrue([e for e in self.audit() if e.get("consent") == "no"])

    def test_default_confirmation_is_the_native_dialog(self):
        from claude_arms import consent
        cfg = Config.from_env({"ARMS_STATE_DIR": self.tmp, "ARMS_ALLOW_HOST": "1", "ARMS_TARGET": "host"})
        s = Session(cfg, world=self.world, host_factory=self.factory, sleep=lambda t: None,
                    session_check=self.present)
        self.addCleanup(s.close)
        with mock.patch.object(consent, "ask_host_consent", return_value=False) as ask:
            with self.assertRaises(ToolError):
                s.call("screenshot", {})
        ask.assert_called_once()
        self.assertEqual(ask.call_args[0][1], "ctrl+alt+f12")
        self.assertEqual(ask.call_args[0][2:], (True, [], 30))  # corner on, nothing weakened, 30 min idle
        self.assertEqual(self.factory_calls, 0)

    def test_permission_lapses_after_idle_minutes(self):
        s = self.host_session()
        self.assertEqual(self.confirm_calls, 1)
        self.now += 29 * 60
        s.call("screenshot", {})  # still within 30 minutes: no new dialog, and the idle clock restarts
        self.now += 29 * 60
        s.call("screenshot", {})
        self.assertEqual(self.confirm_calls, 1)
        self.now += 30 * 60 + 1
        with self.assertRaises(ToolError) as cm:  # asked again; the first action after a new Allow needs a look
            s.call("click", {"x": 5, "y": 5, "screenshot": False})
        self.assertEqual(self.confirm_calls, 2)
        self.assertIn("take a screenshot", str(cm.exception).lower())
        self.assertTrue([e for e in self.audit() if e.get("event") == "host consent lapsed"])
        s.call("screenshot", {})
        s.call("click", {"x": 5, "y": 5, "screenshot": False})

    def test_idle_limit_is_configurable_and_listed_when_raised(self):
        from claude_arms import consent
        s = self.host_session(ARMS_CONSENT_IDLE_MINUTES="5")
        self.now += 5 * 60
        self.confirm_answer = False  # this time the user says no
        with self.assertRaises(ToolError) as cm:
            s.call("screenshot", {})
        self.assertIn("declined", str(cm.exception))
        self.assertEqual(s.target, "world")
        cfg = Config.from_env({"ARMS_CONSENT_IDLE_MINUTES": "240"})
        self.assertTrue(any("ARMS_CONSENT_IDLE_MINUTES=240" in w for w in consent.weakened_settings(cfg)))
        self.assertEqual(Config.from_env({"ARMS_CONSENT_IDLE_MINUTES": "0"}).consent_idle_minutes, 1)

    def test_locking_the_screen_lapses_the_permission(self):
        s = self.host_session()
        self.session_present = False  # locked (seen by the fail-safe thread or at the next call)
        with self.assertRaises(ToolError) as cm:
            s.call("screenshot", {})
        self.assertIn("locked", str(cm.exception))
        self.assertEqual(self.confirm_calls, 1)  # nobody to ask while locked: no dialog, and no permanent "Deny"
        self.assertIsNone(s.host_consent)
        self.assertIn("lapsed", s.call("world_status", {})[0]["text"])
        self.session_present = True  # unlocked: asked again
        s.call("screenshot", {})
        self.assertEqual(self.confirm_calls, 2)
        self.assertIs(s.host_consent, True)

    def test_guard_thread_notices_a_lock_in_between(self):
        s = self.host_session()
        self.session_present = False
        self.assertTrue(s.guard.check_session())  # what the fail-safe thread does about once a second
        self.session_present = True  # unlocked again before the next call: the lock still counts
        s.call("screenshot", {})
        self.assertEqual(self.confirm_calls, 2)

    def test_a_tripped_failsafe_never_lapses_into_a_new_dialog(self):
        s = self.host_session()
        self.host.cursor = (0, 0)
        with self.assertRaises(ToolError):
            s.call("screenshot", {})
        self.now += 10 * 3600
        self.session_present = False
        with self.assertRaises(ToolError) as cm:
            s.call("screenshot", {})
        self.assertIn("FAIL-SAFE", str(cm.exception))
        self.assertEqual(self.confirm_calls, 1)

    def test_dialog_and_switch_message_follow_the_configuration(self):
        from claude_arms import consent
        cfg = Config.from_env({"ARMS_STATE_DIR": self.tmp, "ARMS_ALLOW_HOST": "1", "ARMS_TARGET": "host",
                               "ARMS_FAILSAFE_CORNER": "0", "ARMS_YIELD_TO_HUMAN": "0"})
        s = Session(cfg, world=self.world, host_factory=self.factory, sleep=lambda t: None,
                    session_check=self.present)
        self.addCleanup(s.close)
        with mock.patch.object(consent, "ask_host_consent", return_value=True) as ask:
            s.call("screenshot", {})
        corner, weakened, _idle = ask.call_args[0][2:]
        self.assertFalse(corner)
        self.assertTrue(any("ARMS_FAILSAFE_CORNER=0" in w for w in weakened))
        self.assertTrue(any("ARMS_YIELD_TO_HUMAN=0" in w for w in weakened))
        s.call("set_target", {"target": "world"})
        msg = s.call("set_target", {"target": "host"})[0]["text"]
        self.assertNotIn("screen corner or", msg)
        self.assertIn("corner fail-safe is OFF", msg)
        self.assertIn("ARMS_YIELD_TO_HUMAN=0", msg)
        msg = self.host_session().call("set_target", {"target": "host"})[0]["text"]
        self.assertIn("move the mouse into any screen corner", msg)


class StartupRobustnessTest(Base):
    def test_invalid_hotkey_falls_back_to_the_default(self):
        for bad in ("ctrl+alt+f13x", "", "   ", "ctrl++shift"):
            with self.assertLogs("claude_arms", "WARNING"):
                cfg = Config.from_env({"ARMS_FAILSAFE_HOTKEY": bad})
            self.assertEqual(cfg.failsafe_hotkey, "ctrl+alt+f12", bad)
            self.assertTrue(cfg.warnings, bad)
        self.assertEqual(Config.from_env({"ARMS_FAILSAFE_HOTKEY": "ctrl+shift+f11"}).failsafe_hotkey,
                         "ctrl+shift+f11")
        with self.assertLogs("claude_arms", "WARNING"):
            s = self.raw_host_session(ARMS_FAILSAFE_HOTKEY="nonsense+key")
        s.call("screenshot", {})  # the session works, with the default hotkey
        self.assertEqual(s.guard.hotkey, "ctrl+alt+f12")
        self.assertIn("ARMS_FAILSAFE_HOTKEY", s.call("world_status", {})[0]["text"])

    def test_unpressable_hotkeys_fall_back_to_the_default(self):
        # with the corner off, the hotkey is the only fail-safe: it must be on every standard keyboard
        for bad in ("f24", "ctrl+alt+f13", "ctrl+alt+shift+win+f13", "numpad5", "ctrl+numpad0", "volumeup",
                    "mediaplaypause", "ctrl+insert", "pause", "scrolllock", "apps", "ctrl+alt+shift+win+q",
                    "win+l", "ctrl+alt+delete", "lctrl+lalt+del", "win+x",
                    # right-hand modifiers and AltGr are missing on many laptops
                    "rctrl+lshift+k", "ralt+q", "altgr+q", "rwin+q", "ctrl+rwin+f11"):
            with self.assertLogs("claude_arms", "WARNING"):
                cfg = Config.from_env({"ARMS_FAILSAFE_HOTKEY": bad, "ARMS_FAILSAFE_CORNER": "0",
                                       "ARMS_STATE_DIR": self.tmp})
            self.assertEqual(cfg.failsafe_hotkey, "ctrl+alt+f12", bad)
            self.assertTrue(any("cannot be used" in w for w in cfg.warnings), (bad, cfg.warnings))
        for good in ("ctrl+shift+f11", "ctrl+alt+q", "f12", "alt+backquote", "ctrl+alt+shift+end", "lctrl+lshift+k",
                     "win+shift+f10", "rshift+ctrl+k"):
            self.assertEqual(Config.from_env({"ARMS_FAILSAFE_HOTKEY": good}).failsafe_hotkey, good)

    def test_hotkey_set_directly_in_config_is_still_validated(self):
        cfg = Config.from_env({"ARMS_STATE_DIR": self.tmp, "ARMS_ALLOW_HOST": "1", "ARMS_TARGET": "host"})
        cfg.failsafe_hotkey = "bogus"
        s = Session(cfg, world=self.world, host_factory=self.factory, sleep=lambda t: None,
                    confirm_host=self.confirm, session_check=self.present)
        self.addCleanup(s.close)
        with self.assertLogs("claude_arms", "WARNING"):
            s.call("screenshot", {})
        self.assertEqual(s.guard.hotkey, "ctrl+alt+f12")

    def test_backend_factory_errors_become_tool_errors(self):
        def broken():
            raise OSError(5, "Access is denied")
        cfg = Config.from_env({"ARMS_STATE_DIR": self.tmp, "ARMS_ALLOW_HOST": "1", "ARMS_TARGET": "host"})
        s = Session(cfg, world=self.world, host_factory=broken, sleep=lambda t: None, confirm_host=self.confirm,
                    session_check=self.present)
        self.addCleanup(s.close)
        out = MCPServer(s).handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                   "params": {"name": "screenshot", "arguments": {}}})
        self.assertTrue(out["result"]["isError"])
        text = out["result"]["content"][0]["text"]
        self.assertIn("could not start", text)
        self.assertIn("Access is denied", text)
        self.assertNotIn("internal error", text)

    def test_startup_line_reports_the_real_host_state(self):
        from claude_arms.server import startup_line
        self.assertIn("host control disabled", startup_line(self.session(ARMS_ALLOW_HOST="1")))
        self.assertIn("host control disabled", startup_line(self.session(ARMS_TARGET="host")))
        self.assertIn("ENABLED", startup_line(self.raw_host_session()))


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

    def keys_sent(self):
        return [c for e in self.host.log if e["op"] == "keys" for c in e["combos"]]

    def test_input_during_the_rate_limit_wait_stops_the_action(self):
        s = self.host_session(ARMS_RATE_LIMIT="60", ARMS_RATE_BURST="1")

        def human_types_while_we_wait(seconds):
            self.host.tick += 1
        s.rate.sleep = human_types_while_we_wait
        s.call("press_keys", {"keys": "a", "screenshot": False})  # uses the only token: no wait
        with self.assertRaises(ToolError) as cm:
            s.call("press_keys", {"keys": "b", "screenshot": False})  # waits ~1 s for a token
        self.assertIn("human", str(cm.exception))
        self.assertEqual(self.keys_sent(), [["a"]])  # "b" was never sent: the input was not erased

    def test_failsafe_during_the_settle_delay_withholds_the_follow_up_screenshot(self):
        s = self.host_session()

        def flick_to_corner(seconds):
            self.host.cursor = (0, 0)
        s.sleep = flick_to_corner  # the delay before the automatic follow-up screenshot
        captures = len([e for e in self.host.log if e["op"] == "capture"])
        out = s.call("press_keys", {"keys": "a"})
        self.assertEqual([c for c in out if c["type"] == "image"], [])
        self.assertIn("FAIL-SAFE", " ".join(c.get("text", "") for c in out))
        self.assertEqual(len([e for e in self.host.log if e["op"] == "capture"]), captures)
        self.assertIsNotNone(s.guard.tripped)

    def test_failsafe_during_a_capture_withholds_the_image(self):
        s = self.host_session()
        real_capture = self.host.capture

        def capture_then_flick(*a, **kw):
            cap = real_capture(*a, **kw)
            self.host.cursor = (2559, 1439)
            return cap
        self.host.capture = capture_then_flick
        with self.assertRaises(ToolError) as cm:
            s.call("screenshot", {})
        self.assertIn("FAIL-SAFE", str(cm.exception))

    def test_alt_f4_foreground_is_rechecked_right_before_sending(self):
        s = self.host_session(ARMS_RATE_LIMIT="60", ARMS_RATE_BURST="1")
        s.call("press_keys", {"keys": "a", "screenshot": False})

        def desktop_comes_to_front(seconds):
            self.host.fg_class = "Progman"
        s.rate.sleep = desktop_comes_to_front
        with self.assertRaises(ToolError) as cm:
            s.call("press_keys", {"keys": "alt+f4", "screenshot": False})
        self.assertIn("shut-down", str(cm.exception))
        self.assertEqual(self.keys_sent(), [["a"]])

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

    def test_commands_split_over_several_calls_are_refused(self):
        s = self.host_session()
        s.call("type_text", {"text": "shut", "screenshot": False})
        with self.assertRaises(ToolError) as cm:
            s.call("type_text", {"text": "down /l", "screenshot": False})
        self.assertIn("typed earlier", str(cm.exception))
        self.assertEqual(self.host.typed, "shut")
        s.call("press_keys", {"keys": "enter shift+s t o p minus", "screenshot": False})
        with self.assertRaises(ToolError):
            s.call("press_keys", {"keys": "shift+c o m p u t e r", "screenshot": False})
        with self.assertRaises(ToolError):
            s.call("type_text", {"text": "Computer", "screenshot": False})

    def test_caret_moves_and_edits_cannot_reorder_a_command(self):
        # The reviewer's repros: the pieces typed out of order, then put in order on screen by editing keys.
        s = self.host_session()
        with self.assertRaises(ToolError):
            s.call("press_keys", {"keys": "space slash s home s h u t d o w n", "screenshot": False})
        s = self.host_session()
        s.call("type_text", {"text": " /s -t 0", "screenshot": False})
        s.call("screenshot", {})
        s.call("press_keys", {"keys": "home", "screenshot": False})
        s.call("screenshot", {})
        with self.assertRaises(ToolError):
            s.call("type_text", {"text": "shutdown", "screenshot": False})
        s = self.host_session()
        s.call("type_text", {"text": "shutdown xx", "screenshot": False})
        s.call("screenshot", {})
        with self.assertRaises(ToolError):
            s.call("press_keys", {"keys": "ctrl+backspace slash s", "screenshot": False})
        self.assertNotIn("shutdown /s", self.host.typed)

    def test_a_click_may_move_the_caret_too(self):
        s = self.host_session()
        s.call("type_text", {"text": " /r /t 0", "screenshot": False})
        s.call("screenshot", {})
        s.call("click", {"x": 100, "y": 100, "screenshot": False})
        s.call("screenshot", {})
        with self.assertRaises(ToolError):
            s.call("type_text", {"text": "shutdown", "screenshot": False})
        s = self.host_session()  # ordinary editing stays possible
        s.call("type_text", {"text": "The shutdown went fine.", "screenshot": False})
        s.call("screenshot", {})
        s.call("click", {"x": 100, "y": 100, "screenshot": False})
        s.call("screenshot", {})
        s.call("press_keys", {"keys": "home ctrl+right", "screenshot": False})
        s.call("screenshot", {})
        s.call("type_text", {"text": "re-think: the restart worked", "screenshot": False})

    def test_focus_changes_mark_the_typing_tail(self):
        # review #6: focus_window between fields left no mark, so "shutdown", focus, "x", focus, " /s" got through
        s = self.host_session()
        s.call("type_text", {"text": "shutdown", "screenshot": False})
        s.call("focus_window", {"title": "Notepad", "screenshot": False})
        s.call("type_text", {"text": "x", "screenshot": False})
        s.call("focus_window", {"process": "notepad", "screenshot": False})
        with self.assertRaises(ToolError):
            s.call("type_text", {"text": " /s /t 0\n", "screenshot": False})
        self.assertEqual(self.host.typed, "shutdownx")

    def test_a_consent_lapse_keeps_what_was_typed(self):
        s = self.host_session()
        s.call("type_text", {"text": "shutdown", "screenshot": False})
        self.now += 31 * 60  # the permission lapses; the user allows again
        s.call("screenshot", {})
        self.assertEqual(self.confirm_calls, 2)
        with self.assertRaises(ToolError) as cm:
            s.call("type_text", {"text": " /s /t 0\n", "screenshot": False})
        self.assertIn("typed earlier", str(cm.exception))
        s.call("type_text", {"text": "Hello", "screenshot": False})  # unrelated text still goes through

    def test_spelled_secrets_are_refused_everywhere(self):
        keys = "p a s s w o r d shift+semicolon space shift+h u n t e r 2 shift+1"
        for s in (self.session(), self.host_session()):
            with self.assertRaises(ToolError) as cm:
                s.call("press_keys", {"keys": keys, "screenshot": False})
            self.assertIn("secret", str(cm.exception))
        self.assertFalse([e for e in self.host.log + self.world.be.log if e["op"] == "keys"])
        self.assertNotIn("u n t e r", self.raw_audit())

    def test_host_press_keys_are_not_logged_verbatim(self):
        s = self.host_session()
        s.call("press_keys", {"keys": "h u n t e r 2", "screenshot": False})
        self.assertNotIn("h u n t e r", self.raw_audit())
        entry = [e for e in self.audit() if e.get("tool") == "press_keys"][-1]
        self.assertEqual(entry["args"]["keys"]["combos"], 7)

    def test_world_may_do_what_it_wants(self):
        s = self.session()
        s.call("press_keys", {"keys": "win+l", "screenshot": False})
        s.call("type_text", {"text": "shutdown /s /t 0\n", "screenshot": False})
        self.assertIn("shutdown", self.world.be.typed)


CMD = {"process": "cmd.exe", "class": "ConsoleWindowClass", "title": "Command Prompt"}
EXPLORER_FILES = {"process": "explorer.exe", "class": "CabinetWClass", "title": "Downloads",
                  "focus": ["DirectUIHWND", "SHELLDLL_DefView", "DUIViewWndClassName", "DirectUIHWND",
                            "ShellTabWindowClass", "CabinetWClass"]}
# The real Vista-style Save As (window_info on its real control tree, tests/layouts.py): focus in the name box.
SAVE_AS = L.save_as("notes.txt")
OPEN = L.open_dialog("notes.txt")  # the real Vista-style Open dialog
NOTEPAD = {"process": "notepad.exe", "class": "Notepad", "title": "Untitled - Notepad"}
RUN_DIALOG = {"process": "explorer.exe", "class": "#32770", "title": "Выполнить",
              "children": ["Static", "Static", "ComboBox", "Edit", "Button", "Button", "Button"],
              "controls": [["Static", 12297], ["Static", 12289], ["ComboBox", 12298], ["Edit", 1001], ["Button", 1],
                           ["Button", 2], ["Button", 12288]]}


class HostShellRuleTest(Base):
    """The primary host rule: no keyboard input while a command shell or launcher is in front."""

    SHELLS = ("cmd.exe", "powershell.exe", "pwsh.exe", "powershell_ise.exe", "WindowsTerminal.exe", "wt.exe",
              "OpenConsole.exe", "conhost.exe", "bash.exe", "wsl.exe", "wslhost.exe", "mintty.exe", "alacritty.exe",
              "wezterm-gui.exe", "putty.exe", "kitty.exe", "mmc.exe", "Taskmgr.exe", "SearchHost.exe",
              "StartMenuExperienceHost.exe", "PowerToys.PowerLauncher.exe")

    def refused(self, s, tool, args, needle="ARMS_ALLOW_HOST_SHELL=1"):
        with self.assertRaises(ToolError, msg=(tool, args)) as cm:
            s.call(tool, dict(args, screenshot=False))
        self.assertIn(needle, str(cm.exception))
        return str(cm.exception)

    def sent(self):
        return [e for e in self.host.log if e["op"] in ("keys", "type", "click", "drag")]

    def test_keyboard_input_into_shells_and_launchers_is_refused(self):
        s = self.host_session()
        for proc in self.SHELLS:
            self.host.fg_info = {"process": proc, "class": "Whatever", "title": "x"}
            for tool, args in (("type_text", {"text": "dir\n"}), ("press_keys", {"keys": "d i r enter"}),
                               ("press_keys", {"keys": "ctrl+v"}), ("press_keys", {"keys": "shift+insert"}),
                               ("press_keys", {"keys": "up enter"}), ("press_keys", {"keys": "ctrl+c"})):
                msg = self.refused(s, tool, args)
                self.assertIn("off-limits", msg)
                self.assertIn(proc.lower(), msg)
        self.assertEqual(self.sent(), [])
        self.assertTrue(all(e["result"] == "refused" for e in self.audit() if e.get("tool") in ("type_text",
                                                                                                "press_keys")))

    def test_console_classes_the_run_dialog_and_the_explorer_address_bar(self):
        s = self.host_session()
        for info in ({"process": "python.exe", "class": "ConsoleWindowClass", "title": "py"},
                     {"process": "foo.exe", "class": "CASCADIA_HOSTING_WINDOW_CLASS", "title": "t"},
                     RUN_DIALOG,
                     dict(RUN_DIALOG, process="Taskmgr.exe", title="Create new task"),
                     dict(RUN_DIALOG, process="rundll32.exe", title="Something localised"),
                     dict(RUN_DIALOG, process="other.exe", title="Something localised"),  # has the Browse id too
                     {"process": "explorer.exe", "class": "#32770", "title": "Run", "children": []},
                     {"process": "explorer.exe", "class": "CabinetWClass", "title": "Downloads",
                      "focus": ["Edit", "ComboBox", "ComboBoxEx32", "Address Band Root", "ReBarWindow32"]}):
            self.host.fg_info = info
            self.refused(s, "type_text", {"text": "notepad"})
        # ordinary dialogs and Explorer's file list are fine
        for info in ({"process": "explorer.exe", "class": "#32770", "title": "Delete File",
                      "children": ["Button", "Button", "Static", "DirectUIHWND"]},
                     {"process": "explorer.exe", "class": "CabinetWClass", "title": "Downloads",
                      "focus": ["DirectUIHWND", "SHELLDLL_DefView", "CabinetWClass"]},
                     {"process": "notepad.exe", "class": "#32770", "title": "Save As", "children": ["ComboBox"]}):
            self.host.fg_info = info
            s.call("type_text", {"text": "report.txt", "screenshot": False})

    def test_run_dialog_detection_names_what_it_saw_and_spares_look_alikes(self):
        from claude_arms.safety import shell_window
        self.assertIn("control 12298", shell_window(dict(RUN_DIALOG, title="Lauf")))
        self.assertIn("by its title 'run'", shell_window({"process": "explorer.exe", "class": "#32770",
                                                          "title": "Run", "controls": []}))
        self.assertIn("shell32.dll,#61", shell_window({"process": "rundll32.exe", "class": "#32770", "title": "x",
                                                       "cmdline": "rundll32.exe shell32.dll,#61"}))
        self.assertIn("shell32.dll,#61", shell_window({"process": "rundll32.exe", "class": "#32770", "title": "x",
                                                       "cmdline": 'rundll32 "SHELL32.DLL", RunFileDlg'}))
        # dialogs with a combo box that are not the Run dialog (were false positives)
        s = self.host_session()
        for info in ({"process": "explorer.exe", "class": "#32770", "title": "Folder Options",
                      "children": ["SysTabControl32", "#32770", "ComboBox", "Button"],
                      "controls": [["SysTabControl32", 12320], ["#32770", 0], ["ComboBox", 30], ["Button", 1]]},
                     {"process": "rundll32.exe", "class": "#32770", "title": "Mouse Properties",
                      "children": ["SysTabControl32", "#32770", "ComboBox"],
                      "controls": [["SysTabControl32", 12320], ["ComboBox", 1101]],
                      "cmdline": "rundll32.exe shell32.dll,Control_RunDLL main.cpl"},
                     {"process": "explorer.exe", "class": "#32770", "title": "notes.lnk Properties",
                      "children": ["SysTabControl32", "#32770", "Edit", "Button", "ComboBox"],
                      "controls": [["Edit", 12298], ["ComboBox", 1], ["Button", 12345]]}):
            self.assertIsNone(shell_window(info), info)
            self.host.fg_info = info
            s.call("type_text", {"text": "abc", "screenshot": False})

    def test_the_default_check_is_the_keyboard_check(self):
        """host_shell_refusal(info) without ``pointer`` is the full keyboard check (address bars, taskbar...);
        with ``pointer`` only shells / launchers / unidentified windows count."""
        from claude_arms.safety import host_shell_refusal
        xaml = dict(EXPLORER_FILES, focus=["Windows.UI.Input.InputSite.WindowClass", "CabinetWClass"])
        for info in (xaml, dict(SAVE_AS, focus=["Edit", "Address Band Root", "#32770"]),
                     {"process": "explorer.exe", "class": "Progman", "title": ""}):
            self.assertIn("keyboard input while", host_shell_refusal(info))
            self.assertIsNone(host_shell_refusal(info, "a left-click", pointer=True))

    def test_known_launchers_idle_and_the_create_shortcut_wizard(self):
        from claude_arms.safety import shell_window, wants_command_line
        for proc in ("Microsoft.CmdPal.UI.exe", "PowerToys.PowerLauncher.exe", "msrdc.exe", "Wox.exe",
                     "FluentSearch.exe", "Flow.Launcher.exe", "Raycast.exe", "TOTALCMD64.EXE", "totalcmd.exe",
                     "regedit.exe"):
            self.assertTrue(shell_window({"process": proc, "class": "X", "title": "x"}), proc)
        self.assertIn("console window", shell_window({"process": "x.exe", "class": "RAIL_WINDOW", "title": "xterm"}))
        idle = {"process": "pythonw.exe", "class": "TkTopLevel", "title": "untitled",
                "cmdline": r'"C:\Python312\pythonw.exe" -m idlelib'}
        self.assertIn("IDLE", shell_window(idle))
        self.assertIn("IDLE", shell_window(dict(idle, process="python3.12.exe",
                                                cmdline="python3.12.exe C:/Python/Lib/idlelib/idle.pyw")))
        self.assertIn("IDLE", shell_window(dict(idle, cmdline="pythonw.exe app.py", title="IDLE Shell 3.12.1")))
        self.assertIn("may be IDLE", shell_window(dict(idle, cmdline=None)))
        self.assertIsNone(shell_window(dict(idle, cmdline="pythonw.exe -m mytkapp", title="My app")))
        self.assertIsNone(shell_window({"process": "pythonw.exe", "class": "TkTopLevel", "title": "x"}))  # not read
        self.assertTrue(wants_command_line("rundll32.exe") and wants_command_line("PythonW.exe")
                        and wants_command_line("python3.13.exe") and not wants_command_line("notepad.exe"))
        wizard = {"process": "rundll32.exe", "class": "NativeHWNDHost", "title": "x",
                  "cmdline": r"rundll32.exe C:\Windows\System32\appwiz.cpl,NewLinkHere C:\Users\u\Desktop"}
        self.assertIn("Create Shortcut", shell_window(wizard))
        self.assertIn("Create Shortcut", shell_window({"process": "rundll32.exe", "class": "#32770",
                                                        "title": "Создать ярлык"}))
        s = self.host_session()
        for info in (wizard, idle, {"process": "Microsoft.CmdPal.UI.exe", "class": "WinUIDesktopWin32WindowClass",
                                    "title": "Command Palette"}):
            self.host.fg_info = info
            self.host.point_info = lambda x, y, i=info: i
            self.refused(s, "type_text", {"text": "notepad"})
            self.refused(s, "click", {"x": 300, "y": 300})
        self.assertEqual(self.sent(), [])

    def test_file_explorer_takes_keys_only_in_its_file_list_tree_and_search_box(self):
        s = self.host_session()
        xaml = dict(EXPLORER_FILES, focus=["Windows.UI.Input.InputSite.WindowClass",
                                          "Microsoft.UI.Content.DesktopChildSiteBridge", "CabinetWClass"])
        address = dict(EXPLORER_FILES, focus=["Edit", "ComboBox", "ComboBoxEx32", "Address Band Root",
                                              "msctls_progress32", "Breadcrumb Parent", "CabinetWClass"])
        for info, needle in ((xaml, "cannot be told apart"), (address, "address bar of File Explorer"),
                             (dict(EXPLORER_FILES, focus=[]), "outside its file list"),
                             (dict(EXPLORER_FILES, focus=["ToolbarWindow32", "CabinetWClass"]), "outside its file"),
                             (dict(EXPLORER_FILES, focus=None), "outside its file list")):
            self.host.fg_info = info
            for tool, args in (("type_text", {"text": "cmd"}), ("press_keys", {"keys": "c m d enter"}),
                               ("press_keys", {"keys": "ctrl+v"}), ("press_keys", {"keys": "tab"})):
                self.refused(s, tool, args, needle)
            s.call("press_keys", {"keys": "esc", "screenshot": False})  # leaving is fine
            s.call("click", {"x": 300, "y": 300, "screenshot": False})  # and so is clicking into the file list
        self.assertEqual([e["op"] for e in self.sent()], ["keys", "click"] * 5)
        for focus in (EXPLORER_FILES["focus"],
                      ["Edit", "DirectUIHWND", "SHELLDLL_DefView", "CabinetWClass"],  # renaming a file
                      ["SysTreeView32", "NamespaceTreeControl", "CtrlNotifySink", "CabinetWClass"],
                      ["DirectUIHWND", "SearchEditBoxWrapperClass", "UniversalSearchBand", "CabinetWClass"]):
            self.host.fg_info = dict(EXPLORER_FILES, focus=focus)
            s.call("type_text", {"text": "report", "screenshot": False})
            s.call("press_keys", {"keys": "down enter", "screenshot": False})

    def test_focus_moving_into_the_explorer_address_bar_mid_call_stops_the_input(self):
        s = self.host_session()
        self.host.fg_info = EXPLORER_FILES

        def to_xaml():
            self.host.fg_info = dict(EXPLORER_FILES, focus=["Windows.UI.Input.InputSite.WindowClass",
                                                            "Microsoft.UI.Content.DesktopChildSiteBridge"])
        self.host.after_chunk = to_xaml
        self.refused(s, "press_keys", {"keys": "ctrl+f c m d enter"}, "STOPPED")
        self.assertEqual(self.host.log[-1]["combos"], [["ctrl", "f"]])

    def test_f6_and_tab_cannot_reach_the_address_bar_within_one_call(self):
        """Review #8: f6 moves the focus to the address bar like alt+d; 'f6 c m d enter' before the focus change
        shows. f6 only as the last key there; tab cycling is caught by the check before every combo."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        for info in (EXPLORER_FILES, SAVE_AS):
            self.host.fg_info = info
            for keys in ("f6 c m d enter", "shift+f6 c m d enter", "f6 f6", "ctrl+f6 x"):
                self.refused(s, "press_keys", {"keys": keys}, "LAST key")
            s.call("press_keys", {"keys": "f6", "screenshot": False})
            s.call("press_keys", {"keys": "down shift+f6", "screenshot": False})
        self.assertEqual([e["combos"] for e in self.sent()], [[["f6"]], [["down"], ["shift", "f6"]]] * 2)
        # elsewhere f6 is an ordinary key (a browser's address bar is not a shell)
        self.host.fg_info = dict(NOTEPAD, process="chrome.exe")
        s.call("press_keys", {"keys": "f6 a", "screenshot": False})
        # tab moving the focus into the address bar stops the rest of the call
        for info, address in ((EXPLORER_FILES, ["Windows.UI.Input.InputSite.WindowClass", "CabinetWClass"]),
                              (SAVE_AS, ["Edit", "ComboBox", "ComboBoxEx32", "Address Band Root", "#32770"])):
            self.host.fg_info = dict(info)  # a copy: the hook below changes it
            self.host.after_chunk = lambda a=address: self.host.fg_info.update(focus=a) if (
                self.host.last_sent == ["tab"] or str(self.host.last_sent).startswith("\t")) else None
            self.refused(s, "press_keys", {"keys": "tab c m d enter"}, "STOPPED")
            self.assertEqual(self.host.log[-1]["combos"], [["tab"]])
            self.host.fg_info = dict(info)
            self.refused(s, "type_text", {"text": "\tcmd\n"}, "STOPPED")
            self.host.after_chunk = None

    def test_file_dialog_address_bars_in_any_program(self):
        s = self.host_session()
        self.host.fg_info = SAVE_AS
        s.call("type_text", {"text": "report.txt", "screenshot": False})  # the file name box is fine
        for keys in ("alt+d", "ctrl+l", "f4"):
            self.refused(s, "press_keys", {"keys": keys}, "address bar of a file dialog")
        for proc in ("notepad.exe", "chrome.exe", "WINWORD.EXE", "explorer.exe"):
            self.host.fg_info = dict(SAVE_AS, process=proc, focus=["Edit", "ComboBox", "ComboBoxEx32",
                                                                   "Address Band Root", "ReBarWindow32", "#32770"])
            self.refused(s, "type_text", {"text": "cmd"}, "address bar of a file dialog")
            self.refused(s, "press_keys", {"keys": "c m d enter"}, "address bar of a file dialog")
        # an ordinary dialog is not a file dialog: its shortcuts are its own
        self.host.fg_info = {"process": "app.exe", "class": "#32770", "title": "Options",
                             "children": ["Button", "Edit"], "focus": ["Edit", "#32770"]}
        s.call("press_keys", {"keys": "alt+d", "screenshot": False})

    def test_no_script_file_names_in_file_dialogs_or_explorer(self):
        """Write it, then launch it: Notepad's Save As x.bat, renaming to x.ps1, type-ahead 'run.bat' + enter."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        for info in (SAVE_AS, dict(SAVE_AS, process="WINWORD.EXE"), EXPLORER_FILES):
            for name in ("run.bat", "x.CMD", "a.ps1", "m.psm1", "v.vbs", "v.vbe", "j.js", "j.jse", "w.wsf", "w.wsh",
                         "h.hta", "s.lnk", "r.reg", "s.scr", "c.msc", "example.com", "p.exe", "p.pif", "c.cpl",
                         "i.msi", "app.appref-ms", "x.bat. ", '"a.txt" "b.vbs"', "x.bat::$DATA", "x.bat\n",
                         # review #8: Python, Internet shortcuts and more; PATHEXT (.pl here) and handlers (ruby)
                         "tool.py\n", "go.pyw\n", "a.pyz", "a.pyzw", "cmd.url\n", "w.website", "c.psc1", "p.msp",
                         "a.application", "s.settingcontent-ms", "j.jar", "x.pl", "x.rb", "h.chm"):
                self.host.fg_info = info
                self.refused(s, "type_text", {"text": name}, "file name ending in")
            # spelled out, and split over calls
            self.refused(s, "press_keys", {"keys": "r u n period b a t"}, "file name ending in")
            s.call("type_text", {"text": "go.ba", "screenshot": False})
            self.refused(s, "type_text", {"text": "t"}, "ending in .bat")
            self.refused(s, "press_keys", {"keys": "t"}, "ending in .bat")
            self.refused(s, "press_keys", {"keys": "end t"}, "ending in .bat")  # a caret move in between
            s.call("type_text", {"text": "x.txt", "screenshot": False})
        self.assertEqual([e["text"] for e in self.sent() if e["op"] == "type"], ["go.ba", "x.txt"] * 3)
        # ordinary names, and the same text typed into an editor, are fine
        self.host.fg_info = SAVE_AS
        for name in ("notes.txt", "x.bat.txt", "batch file", "my.js.map", "report.docx", "exe"):
            s.call("type_text", {"text": name, "screenshot": False})
        self.host.fg_info = NOTEPAD
        s.call("type_text", {"text": "Run setup.exe, then build.bat.", "screenshot": False})

    def test_a_file_name_box_showing_a_script_name_takes_no_enter_or_clicks(self):
        """The name may get there without typing (ctrl+v, autocomplete): the box itself is read."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")  # many calls, no rate-limit waits
        for info in (dict(SAVE_AS, filename="evil.bat", focus_text="evil.bat"),
                     dict(SAVE_AS, filename="evil.ps1", focus=["Button", "#32770"], focus_text=None),
                     dict(EXPLORER_FILES, focus=["Edit", "DirectUIHWND", "SHELLDLL_DefView", "CabinetWClass"],
                          focus_text="notes.vbs")):
            self.host.fg_info = info
            self.host.point_info = lambda x, y, i=info: i
            for keys in ("enter", "alt+s", "ctrl+v", "tab", "space", "f2", "alt+o"):
                self.refused(s, "press_keys", {"keys": keys}, "file name box of")
            self.refused(s, "type_text", {"text": "\n"}, "file name box of")
            self.refused(s, "click", {"x": 300, "y": 300}, "file name box of")
            self.refused(s, "drag", {"x": 300, "y": 300, "to_x": 400, "to_y": 300}, "file name box of")
            for keys in ("ctrl+a", "backspace", "ctrl+backspace", "shift+home", "delete", "left", "n o t e s",
                         "shift+n", "period", "esc"):
                s.call("press_keys", {"keys": keys, "screenshot": False})
            s.call("type_text", {"text": "notes", "screenshot": False})
        self.assertFalse(any(e["op"] in ("click", "drag") for e in self.sent()))

    def test_a_script_name_that_appears_mid_call_takes_no_further_enter(self):
        """Review #8: 'ctrl+a ctrl+v enter' in one call with x.bat on the clipboard, and a dialog's autocomplete
        turning 'x' into x.bat before the Enter of 'x\\n': the box is read again before every combo / chunk."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        self.host.fg_info = dict(SAVE_AS, filename="x", focus_text="x")

        def pasted():  # the box shows x.bat once ctrl+v went through
            if self.host.last_sent == ["ctrl", "v"]:
                self.host.fg_info = dict(SAVE_AS, filename="x.bat", focus_text="x.bat")
        self.host.after_chunk = pasted
        msg = self.refused(s, "press_keys", {"keys": "ctrl+a ctrl+v enter"}, "STOPPED")
        self.assertIn("file name box of a file dialog shows 'x.bat'", msg)
        self.assertEqual(self.host.log[-1]["combos"], [["ctrl", "a"], ["ctrl", "v"]])
        for keys in ("ctrl+a ctrl+v alt+s", "ctrl+v tab", "ctrl+v space"):
            self.host.fg_info = dict(SAVE_AS, filename="x", focus_text="x")
            self.refused(s, "press_keys", {"keys": keys}, "STOPPED")
        # editing keys and esc may follow
        self.host.fg_info = dict(SAVE_AS, filename="x", focus_text="x")
        s.call("press_keys", {"keys": "ctrl+v ctrl+a backspace n o t e s esc", "screenshot": False})
        # autocomplete: 'x' typed, the box now shows x.bat, the Enter (its own chunk) is not typed
        def autocomplete():
            if self.host.last_sent in ("x", "report"):
                name = self.host.last_sent + ".cmd"
                self.host.fg_info = dict(SAVE_AS, filename=name, focus_text=name)
        self.host.after_chunk = autocomplete
        self.host.fg_info = dict(SAVE_AS, filename="", focus_text="")
        self.host.typed = ""
        self.refused(s, "type_text", {"text": "x\n"}, "STOPPED")
        self.assertEqual(self.host.typed, "x")
        self.host.fg_info = dict(SAVE_AS, filename="", focus_text="")
        self.host.typed = ""
        self.refused(s, "type_text", {"text": "report\tz"}, "STOPPED")
        self.assertEqual(self.host.typed, "report")
        # File Explorer's rename box too
        self.host.fg_info = dict(EXPLORER_FILES, focus=["Edit", "DirectUIHWND", "SHELLDLL_DefView", "CabinetWClass"],
                                 focus_text="a")
        self.host.after_chunk = lambda: self.host.fg_info.update(focus_text="a.vbs")
        self.refused(s, "press_keys", {"keys": "ctrl+v enter"}, "STOPPED")
        self.host.after_chunk = None
        # no script name: Enter goes through
        self.host.fg_info = SAVE_AS
        s.call("type_text", {"text": "notes\n", "screenshot": False})
        s.call("press_keys", {"keys": "ctrl+a ctrl+v enter", "screenshot": False})

    def test_a_rename_box_showing_a_script_name_keeps_the_focus(self):
        """Review #8: 'New Text Document.' + 'bat' in Explorer's rename box, then a click elsewhere, alt+tab,
        focus_window or a scroll would commit the rename (focus loss): only esc and keys that edit the name."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        rename = dict(EXPLORER_FILES, focus=["Edit", "DirectUIHWND", "SHELLDLL_DefView", "CabinetWClass"],
                      focus_text="New Text Document.bat")
        for fg in (rename, dict(SAVE_AS, filename="x.ps1", focus_text="x.ps1")):
            self.host.fg_info = fg
            for under in (NOTEPAD, {"process": "explorer.exe", "class": "Shell_TrayWnd", "title": ""}):
                self.host.point_info = lambda x, y, i=under: i
                self.refused(s, "click", {"x": 300, "y": 300}, "file name box of")
                self.refused(s, "click", {"x": 300, "y": 300, "button": "right"}, "file name box of")
                self.refused(s, "drag", {"x": 300, "y": 300, "to_x": 400, "to_y": 300}, "file name box of")
                self.refused(s, "scroll", {"x": 300, "y": 300, "direction": "down"}, "file name box of")
            for keys in ("alt+tab", "win+d", "alt+esc", "win+tab", "alt+shift+tab", "win", "ctrl+esc", "f6"):
                self.refused(s, "press_keys", {"keys": keys}, "file name box of")
            self.refused(s, "focus_window", {"title": "Calculator"}, "file name box of")
            for keys in ("esc", "backspace", "ctrl+a", "end shift+left"):
                s.call("press_keys", {"keys": keys, "screenshot": False})
            s.call("move", {"x": 300, "y": 300, "screenshot": False})  # hovering is harmless
        self.assertFalse(any(e["op"] in ("click", "drag", "scroll", "focus") for e in self.host.log))
        # an ordinary name: all of it works again
        self.host.fg_info = dict(rename, focus_text="New Text Document.txt")
        self.host.point_info = lambda x, y: NOTEPAD
        s.call("click", {"x": 300, "y": 300, "screenshot": False})
        s.call("scroll", {"x": 300, "y": 300, "direction": "down", "screenshot": False})
        s.call("press_keys", {"keys": "alt+tab", "screenshot": False})
        s.call("focus_window", {"title": "Calculator", "screenshot": False})

    def test_save_as_name_box_is_checked_with_the_focus_in_the_file_list(self):
        """Review #9: run.bat selected in the real Save As file list puts it into the name box (Edit 1001 in a
        ComboBox) while the focus stays in the list - a click on Save or Enter would save run.bat."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        self.host.fg_info = L.save_as("run.bat", focus=L.FILE_LIST_SAVE)
        self.assertNotIn("focus_text", self.host.fg_info)
        self.host.point_info = lambda x, y: self.host.fg_info
        self.refused(s, "click", {"x": 300, "y": 300}, "file name box of a file dialog shows 'run.bat'")
        self.refused(s, "press_keys", {"keys": "enter"}, "file name box of")
        self.refused(s, "press_keys", {"keys": "alt+s"}, "file name box of")
        self.refused(s, "type_text", {"text": "\n"}, "file name box of")
        self.assertEqual(self.sent(), [])

    def test_an_unreadable_save_name_box_counts_as_a_script_name(self):
        """Review #9: WM_GETTEXT timing out (a hung dialog) used to fail open; now only esc and editing keys."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        rename = dict(EXPLORER_FILES, focus=L.EXPLORER_RENAME, focus_text=None)
        for fg in (L.save_as(None, focus=L.FILE_LIST_SAVE), L.save_as(None), rename,
                   L.open_dialog("a.txt", focus=L.rename_chain(L.VISTA_OPEN), focus_text=None)):
            self.host.fg_info = fg
            self.host.point_info = lambda x, y: NOTEPAD
            for keys in ("enter", "alt+s", "tab", "alt+tab"):
                self.refused(s, "press_keys", {"keys": keys}, "cannot be read")
            self.refused(s, "type_text", {"text": "a\n"}, "cannot be read")
            self.refused(s, "click", {"x": 300, "y": 300}, "cannot be read")
            self.refused(s, "scroll", {"x": 300, "y": 300, "direction": "down"}, "cannot be read")
            s.call("press_keys", {"keys": "ctrl+a backspace n esc", "screenshot": False})
        self.assertFalse(any(e["op"] in ("click", "scroll") for e in self.host.log))
        # an Open dialog's name box is not checked, readable or not
        self.host.fg_info = L.open_dialog(None)
        s.call("press_keys", {"keys": "enter", "screenshot": False})
        # the box becomes unreadable mid-call: the Enter is held back
        self.host.fg_info = L.save_as("x")
        self.host.after_chunk = lambda: self.host.fg_info.update(filename=None, focus_text=None)
        self.refused(s, "press_keys", {"keys": "a enter"}, "STOPPED")
        self.host.after_chunk = None

    def test_open_dialogs_may_open_scripts(self):
        """Review #9: an Open dialog only hands a path to its program (an editor opening tool.py, an upload of
        setup.exe) - typed names, a name box showing one and clicks on Open are fine there, in the real Vista-style
        Open dialog and in an old-style one whose OK button says Open (any of the listed languages)."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        olds = [L.old_dialog(False, "notes.txt", ok_text=t) for t in ("&Open", "&Открыть", "Ö&ffnen", "開く(&O)")]
        for info in [OPEN, L.open_dialog("notes.txt", focus=L.FILE_LIST_OPEN), dict(OPEN, process="chrome.exe",
                                                                                   title="Upload")] + olds:
            self.host.fg_info = info
            self.host.point_info = lambda x, y, i=info: i
            s.call("type_text", {"text": "tool.py\n", "screenshot": False})
            s.call("press_keys", {"keys": "r u n period b a t enter", "screenshot": False})  # also type-ahead
            self.host.fg_info = dict(info, filename="C:\\tools\\setup.exe", focus_text="C:\\tools\\setup.exe")
            s.call("press_keys", {"keys": "enter", "screenshot": False})
            s.call("click", {"x": 300, "y": 300, "screenshot": False})
            s.call("press_keys", {"keys": "alt+tab", "screenshot": False})
            s.call("screenshot", {})
        self.assertEqual(len([e for e in self.sent() if e["op"] == "click"]), 3 + len(olds))
        from claude_arms.safety import open_dialog, save_dialog
        self.assertTrue(open_dialog(OPEN) and not save_dialog(OPEN) and save_dialog(SAVE_AS))
        no_box = {k: v for k, v in OPEN.items() if k not in ("filename", "filename_id", "ok_text")}
        self.assertTrue(save_dialog(no_box))  # a file dialog whose name box was not found counts as Save
        self.assertFalse(save_dialog(NOTEPAD) or open_dialog(NOTEPAD))
        # an old-style Save As has the same controls: its OK button decides (unknown text counts as Save)
        for info in (L.old_dialog(True, "notes.txt"), L.old_dialog(True, "notes.txt", ok_text="Upload"),
                     L.old_dialog(True, "notes.txt", ok_text=None)):
            self.host.fg_info = info
            self.refused(s, "type_text", {"text": "tool.py"}, "file name ending in .py")
            self.host.fg_info = dict(info, filename="x.bat", focus_text="x.bat")
            self.refused(s, "press_keys", {"keys": "enter"}, "file name box of")

    def test_a_double_click_is_checked_again_after_its_first_click(self):
        """Review #10: a double-click on run.bat in a Save As file list selects it (the name box now shows run.bat)
        and presses Save - over an existing script. The first click is sent, the name box read again, and the second
        click held back if it now shows a script name, cannot be read, or the window cannot be identified."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        listing = L.save_as("notes.txt", focus=L.FILE_LIST_SAVE)

        def clicks():
            return [e["count"] for e in self.host.log if e["op"] == "click"]
        for after, needle in ((L.save_as("run.bat", focus=L.FILE_LIST_SAVE), "shows 'run.bat'"),
                              (L.save_as(None, focus=L.FILE_LIST_SAVE), "cannot be read"),
                              (dict(EXPLORER_FILES, focus=L.EXPLORER_RENAME, focus_text="tool.vbs"), "shows 'tool.vbs'"),
                              (None, "cannot be identified"),
                              (CMD, "on cmd.exe")):
            self.host.log.clear()
            self.host.fg_info = dict(listing)
            self.host.after_chunk = lambda a=after: setattr(self.host, "fg_info", a)
            msg = self.refused(s, "click", {"x": 400, "y": 300, "double": True}, "STOPPED after 1 of 2 clicks")
            self.assertIn(needle, msg)
            self.assertIn("second click of a double-click", msg)
            self.assertEqual(clicks(), [1])
            self.host.after_chunk = None
            # held back by the rule, not by human activity: the next action needs no forced pause
            self.host.fg_info = dict(listing)
            s.call("click", {"x": 400, "y": 320, "screenshot": False})
        # File Explorer's file list is checked the same way (a rename box opened by the first click)
        self.host.log.clear()
        self.host.fg_info = EXPLORER_FILES
        self.host.after_chunk = lambda: setattr(self.host, "fg_info", dict(EXPLORER_FILES, focus=L.EXPLORER_RENAME,
                                                                           focus_text="x.bat"))
        self.refused(s, "click", {"x": 400, "y": 300, "double": True}, "STOPPED after 1 of 2 clicks")
        # a double-click that selects an ordinary file goes through as one double-click
        for fg, after in ((listing, L.save_as("draft.txt", focus=L.FILE_LIST_SAVE)), (EXPLORER_FILES, EXPLORER_FILES)):
            self.host.log.clear()
            self.host.fg_info = dict(fg)
            self.host.after_chunk = lambda a=after: setattr(self.host, "fg_info", a)
            s.call("click", {"x": 400, "y": 300, "double": True, "screenshot": False})
            self.assertEqual(clicks(), [2])
        # an Open dialog (it hands the path to its program) and ordinary windows are not checked in between
        for fg, after in ((L.open_dialog("notes.txt", focus=L.FILE_LIST_OPEN),
                           L.open_dialog("run.bat", focus=L.FILE_LIST_OPEN)), (NOTEPAD, None)):
            self.host.log.clear()
            self.host.fg_info = dict(fg)
            self.host.after_chunk = lambda a=after: setattr(self.host, "fg_info", a)
            s.call("click", {"x": 400, "y": 300, "double": True, "screenshot": False})
            self.assertEqual(clicks(), [2])
            self.host.after_chunk = None
            s.call("screenshot", {})
        # a name box that already shows a script name takes no click at all (checked before the first one)
        self.host.log.clear()
        self.host.fg_info = L.save_as("run.bat", focus=L.FILE_LIST_SAVE)
        self.refused(s, "click", {"x": 400, "y": 300, "double": True}, "shows 'run.bat'")
        self.assertEqual(clicks(), [])
        # the opt-in lifts it
        s2 = self.host_session(ARMS_ALLOW_HOST_SHELL="1")
        self.host.fg_info = dict(listing)
        self.host.after_chunk = lambda: setattr(self.host, "fg_info", L.save_as("run.bat", focus=L.FILE_LIST_SAVE))
        self.host.log.clear()
        s2.call("click", {"x": 400, "y": 300, "double": True, "screenshot": False})
        self.assertEqual(clicks(), [2])
        self.host.after_chunk = None

    def test_the_replace_prompt_of_a_save_dialog_showing_a_script_name(self):
        """Review #10: 'Confirm Save As - run.bat already exists. Replace?' - its Yes saves over run.bat. While the
        Save dialog that owns it shows a script name (or cannot be read) only esc is allowed there: no clicks (not even
        on No), no Enter, no letters (y presses Yes), no text."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        prompts = [L.confirm_replace(L.save_as("run.bat", focus=L.FILE_LIST_SAVE)),
                   L.confirm_replace(L.old_dialog(True, "tool.vbs"), tree=L.CONFIRM_REPLACE_OLD,
                                     focus=["Button", "#32770"])]
        for prompt in prompts:
            self.host.fg_info = prompt
            self.host.point_info = lambda x, y, p=prompt: p
            msg = self.refused(s, "click", {"x": 500, "y": 400}, "dialog asking to replace a file")
            self.assertIn("press esc", msg)
            for keys in ("enter", "y", "alt+y", "space", "n", "tab", "alt+tab"):
                self.refused(s, "press_keys", {"keys": keys}, "dialog asking to replace a file")
            for text in ("y", "\n", " "):
                self.refused(s, "type_text", {"text": text}, "dialog asking to replace a file")
            self.host.point_info = lambda x, y: NOTEPAD  # a click elsewhere would leave it open behind: refused too
            self.refused(s, "click", {"x": 100, "y": 100}, "dialog asking to replace a file")
            s.call("press_keys", {"keys": "esc", "screenshot": False})
        self.assertEqual([e["op"] for e in self.sent()], ["keys"] * len(prompts))
        # an unreadable name box behind it counts as a script name
        self.host.point_info = None
        self.host.fg_info = L.confirm_replace(L.save_as(None))
        self.refused(s, "click", {"x": 500, "y": 400}, "cannot be read")
        # the prompt coming up mid-call stops the next key
        self.host.fg_info = NOTEPAD
        self.host.after_chunk = lambda: setattr(self.host, "fg_info", prompts[0])
        self.refused(s, "press_keys", {"keys": "a y"}, "STOPPED")
        self.host.after_chunk = None
        # an ordinary name, an Open dialog's prompt, or a dialog owned by no Save dialog: fine
        for prompt in (L.confirm_replace(L.save_as("notes.txt")), L.confirm_replace(OPEN),
                       L.confirm_replace(dict(OPEN, filename="run.bat")), L.confirm_replace(None)):
            self.host.fg_info = prompt
            self.host.point_info = lambda x, y, p=prompt: p
            s.call("click", {"x": 500, "y": 400, "screenshot": False})
            s.call("press_keys", {"keys": "y", "screenshot": False})

    def test_a_save_dialog_whose_name_box_is_not_found_fails_closed(self):
        """Review #10 nit: a file dialog that is not an Open dialog counts as Save; if its name box is not found it
        might show anything - like an unreadable box: only esc and keys that edit a name, no clicks, Enter or tab."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        no_box = {k: v for k, v in L.save_as("x", focus=L.FILE_LIST_SAVE).items()
                  if k not in ("filename", "filename_id", "focus_text")}
        old_no_box = {k: v for k, v in L.old_dialog(True, "x").items() if k not in ("filename", "filename_id")}
        for info in (no_box, old_no_box, L.confirm_replace(no_box)):
            self.host.fg_info = info
            self.host.point_info = lambda x, y, i=info: i
            self.refused(s, "click", {"x": 400, "y": 300}, "cannot be found")
            self.refused(s, "click", {"x": 400, "y": 300, "double": True}, "cannot be found")
            self.refused(s, "press_keys", {"keys": "enter"}, "cannot be found")
            self.refused(s, "scroll", {"x": 400, "y": 300, "direction": "down"}, "cannot be found")
            s.call("press_keys", {"keys": "esc", "screenshot": False})
        self.host.fg_info = no_box
        s.call("type_text", {"text": "notes", "screenshot": False})
        self.refused(s, "type_text", {"text": "notes.txt\n"}, "cannot be found")
        self.refused(s, "type_text", {"text": "run.bat"}, "file name ending in .bat")
        # an Open dialog whose name box is not found cannot be told from a Save dialog: the same
        open_no_box = {k: v for k, v in OPEN.items() if k not in ("filename", "filename_id", "ok_text")}
        self.host.fg_info = open_no_box
        self.host.point_info = lambda x, y: open_no_box
        self.refused(s, "click", {"x": 400, "y": 300}, "cannot be found")

    def test_a_name_box_hiding_a_script_extension_counts_as_the_script(self):
        """Review #11: with extensions hidden (Windows' default; shortcuts always) selecting run.bat in a Save As file
        list puts "run" into the name box, and Save overwrites run.bat. The backend lists <name>.* in the dialog's
        folder: a file there with a script / program extension (fixed list, PATHEXT or by its handler) makes the name
        count as that file's; an ordinary file does not; a bare name whose folder cannot be read fails closed."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        listing = L.FILE_LIST_SAVE
        for name, files, ext in (("run", ["run.bat", "run.txt"], ".bat"), ("Desktop", ["Desktop.lnk"], ".lnk"),
                                 ("home", ["home.url"], ".url"), ("tool", ["tool.ahk"], ".ahk"),  # by its handler
                                 ("notes.txt", ["notes.txt.vbs"], ".vbs")):  # a second, hidden extension
            info = L.save_as(name, focus=listing, disk=L.disk(files))
            self.host.fg_info = info
            self.host.point_info = lambda x, y, i=info: i
            msg = self.refused(s, "click", {"x": 400, "y": 300}, "shows %r" % name)
            self.assertIn("the file %r" % files[0], msg)
            self.assertIn("ending in %s" % ext, msg)
            self.assertIn("full name with its extension", msg)
            self.refused(s, "click", {"x": 400, "y": 300, "double": True}, "the file %r" % files[0])
            self.refused(s, "press_keys", {"keys": "enter"}, "the file %r" % files[0])
            self.refused(s, "press_keys", {"keys": "alt+s"}, "the file")
            self.refused(s, "type_text", {"text": "\n"}, "the file")
            s.call("press_keys", {"keys": "ctrl+a backspace esc", "screenshot": False})  # editing it is fine
            # the replace prompt it brings up: only esc
            self.host.fg_info = L.confirm_replace(info)
            self.refused(s, "press_keys", {"keys": "y"}, "the file %r" % files[0])
        self.assertEqual([e["op"] for e in self.sent()], ["keys"] * 5)
        # an ordinary file, nothing there, a typed full name, run.x.bat (shown as "run.x"): fine
        for name, files in (("notes", ["notes.txt", "notes"]), ("notes", []), ("run.txt", ["run.bat"]),
                            ("run", ["run.x.bat", "running.bat"]), ("run", ["run.theme"])):
            info = L.save_as(name, focus=listing, disk=L.disk(files))
            self.host.fg_info = info
            self.host.point_info = lambda x, y, i=info: i
            s.call("click", {"x": 400, "y": 300, "screenshot": False})
            s.call("press_keys", {"keys": "enter", "screenshot": False})
        # the folder cannot be read (or listed) and the box shows a bare name: fail closed, whatever HideFileExt says
        for hide in (True, None, False):
            info = L.save_as("run", focus=listing, disk=L.disk(None, folder=None, hide_ext=hide))
            self.host.fg_info = info
            self.host.point_info = lambda x, y, i=info: i
            msg = self.refused(s, "click", {"x": 400, "y": 300}, "shows 'run' - a name without an extension")
            self.assertIn("the folder it shows cannot be read (no readable address bar", msg)
            self.assertIn("type the name with its extension", msg)
            self.assertIn("showing file name extensions", msg)
            self.refused(s, "press_keys", {"keys": "enter"}, "without an extension")
            self.refused(s, "type_text", {"text": "\n"}, "without an extension")
            self.refused(s, "click", {"x": 400, "y": 300, "double": True}, "without an extension")
            self.host.fg_info = L.confirm_replace(info)
            self.refused(s, "press_keys", {"keys": "enter"}, "without an extension")
            self.host.fg_info = info
            s.call("type_text", {"text": "notes", "screenshot": False})  # typing / editing the name is fine
            s.call("press_keys", {"keys": "ctrl+a backspace esc", "screenshot": False})
        # ... with an extension it is the name typed: fine
        info = L.save_as("notes.txt", focus=listing, disk=L.disk(None, folder=None))
        self.host.fg_info = info
        self.host.point_info = lambda x, y: info
        s.call("click", {"x": 400, "y": 300, "screenshot": False})
        s.call("press_keys", {"keys": "enter", "screenshot": False})
        # typing "run" + Enter in one call: the Enter is checked against the box after "run" is in it
        self.host.fg_info = L.save_as("", disk=L.disk([]))
        self.host.after_chunk = lambda: setattr(self.host, "fg_info", L.save_as("run", disk=L.disk(["run.bat"])))
        self.refused(s, "type_text", {"text": "run\n"}, "STOPPED")
        # a double-click whose first click selects run.bat (the box now shows "run"): the second click is held back
        self.host.log.clear()
        self.host.fg_info = L.save_as("notes", focus=listing, disk=L.disk(["notes.txt"]))
        self.host.point_info = lambda x, y: self.host.fg_info
        self.host.after_chunk = lambda: setattr(self.host, "fg_info",
                                                L.save_as("run", focus=listing, disk=L.disk(["run.bat"])))
        msg = self.refused(s, "click", {"x": 400, "y": 300, "double": True}, "STOPPED after 1 of 2 clicks")
        self.assertIn("the file 'run.bat'", msg)
        self.assertEqual([e["count"] for e in self.host.log if e["op"] == "click"], [1])
        self.host.after_chunk = None

    @unittest.skipUnless(os.name == "nt", "the Win32 window_info is read on a fake window tree (Windows only)")
    def test_a_bare_name_in_a_known_folder_shown_by_its_name(self):
        """Review #12: a real Save dialog shows Desktop, Documents, Downloads (and the profile folder) by their names
        ("Address: Downloads" - localised), not by path. window_info (on a fake window tree and file system) finds
        the folder among the known folders: a bare name is allowed there when no <name>.* script is in it, and
        refused when run.bat is; a name it does not recognise still fails closed, with the address in the message."""
        from tests.test_win32_window_info import FakeTree
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        tree = L.VISTA_SAVE
        edit = 100 + L.find(tree, "Edit", 1001)
        crumb = 100 + L.find(tree, "ToolbarWindow32", 1001)
        view = 100 + L.find(tree, "SHELLDLL_DefView", 1121) + 1
        folders = (L.DESKTOP, L.DOCUMENTS, L.DOWNLOADS)

        def show(address, files, name="run"):
            info = FakeTree(tree, texts={edit: name, crumb: address}, focused=view, files=files,
                            folders=folders).info()
            self.host.fg_info = info
            self.host.point_info = lambda x, y, i=info: i
            return info

        for address in ("Address: Desktop", "Address: Documents", "Address: Downloads", "Адрес: Загрузки",
                        "地址：Desktop"):
            info = show(address, ["run.txt", "notes.txt"])
            self.assertIn(info["folder"], folders, address)
            s.call("click", {"x": 400, "y": 300, "screenshot": False})
            s.call("press_keys", {"keys": "enter", "screenshot": False})
            s.call("click", {"x": 400, "y": 300, "double": True, "screenshot": False})
            show(address, ["run.bat", "run.txt"])
            msg = self.refused(s, "click", {"x": 400, "y": 300}, "the file 'run.bat'")
            self.assertIn("full name with its extension", msg)
            self.refused(s, "press_keys", {"keys": "enter"}, "the file 'run.bat'")
            self.refused(s, "click", {"x": 400, "y": 300, "double": True}, "the file 'run.bat'")
        # a name that is no known folder (or This PC): still unknown - refused, saying what the address bar shows
        for address in ("Address: This PC", "Address: Somewhere"):
            show(address, [])
            msg = self.refused(s, "click", {"x": 400, "y": 300}, "shows 'run' - a name without an extension")
            self.assertIn("its address bar shows %r, which this check does not recognise" % address, msg)
            self.assertIn("type the name with its extension", msg)
            self.assertNotIn("not a local folder", msg)
            show(address, [], name="run.txt")  # with an extension it is the name typed: fine
            s.call("press_keys", {"keys": "enter", "screenshot": False})

    @unittest.skipUnless(os.name == "nt", "the Win32 window_info is read on a fake window tree (Windows only)")
    def test_a_bare_name_in_a_library_or_desktop_is_looked_up_in_every_folder_shown(self):
        """Review #13: a library view merges the files of all its locations, and Desktop shows the Public Desktop's
        items too - run.bat in a location that is not the default save location (or on the Public Desktop) is
        refused; a location that cannot be read fails closed (fake window tree and file system)."""
        from tests.test_win32_window_info import FakeTree
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        tree = L.VISTA_SAVE
        edit = 100 + L.find(tree, "Edit", 1001)
        crumb = 100 + L.find(tree, "ToolbarWindow32", 1001)
        view = 100 + L.find(tree, "SHELLDLL_DefView", 1121) + 1
        public = "C:\\Users\\Public\\Desktop"
        known = dict(L.KNOWN_FOLDERS, **{"libraries\\documents": (L.DOCUMENTS, "D:\\Docs"),
                                         "desktop": (L.DESKTOP, public)})

        def show(address, files_in, folders=(L.DOCUMENTS, "D:\\Docs", L.DESKTOP, public)):
            info = FakeTree(tree, texts={edit: "run", crumb: address}, focused=view, folders=folders, known=known,
                            files_in=files_in).info()
            self.host.fg_info = info
            self.host.point_info = lambda x, y, i=info: i
            return info

        for address, extra in (("Address: Libraries\\Documents", "D:\\Docs"), ("Address: Desktop", public)):
            default = L.DOCUMENTS if "Libraries" in address else L.DESKTOP
            show(address, {default: ["run.txt"], extra: ["notes.txt"]})
            s.call("click", {"x": 400, "y": 300, "screenshot": False})  # no script of that name anywhere: fine
            show(address, {default: ["run.txt"], extra: ["run.bat"]})
            self.refused(s, "click", {"x": 400, "y": 300}, "the file 'run.bat'")
            self.refused(s, "press_keys", {"keys": "enter"}, "the file 'run.bat'")
            # the other folder cannot be read (network, removable, missing): the bare name fails closed
            show(address, {default: ["run.txt"]}, folders=(default,))
            self.refused(s, "click", {"x": 400, "y": 300}, "shows 'run' - a name without an extension")

    def test_images_opened_by_windows_photo_viewer_may_be_saved(self):
        """Review #10: with Windows Photo Viewer as the default for .png (rundll32 PhotoViewer.dll,ImageView_Fullscreen)
        Paint may still save screenshot.png; a rundll32 handler that runs something (Control_RunDLL) still counts."""
        import tests
        from claude_arms import safety as S
        pv = [r"C:\Program Files\Windows Photo Viewer\PhotoViewer.dll",
              r'C:\WINDOWS\System32\rundll32.exe "C:\Program Files\Windows Photo Viewer\PhotoViewer.dll", '
              r'ImageView_Fullscreen %1']
        cpl = [r"C:\WINDOWS\system32\rundll32.exe shell32.dll,Control_RunDLL %1"]
        assoc = {"png": pv, "jpg": pv, "tif": pv, "cpl2": cpl}
        old = S.set_extension_lookups(lambda: tests.FAKE_PATHEXT,
                                      lambda e: assoc.get(e) or tests.FAKE_HANDLERS.get(e, []))
        try:
            s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
            paint = dict(L.save_as("Untitled.png"), process="mspaint.exe")
            self.host.fg_info = paint
            self.host.point_info = lambda x, y: self.host.fg_info
            s.call("type_text", {"text": "screenshot.png\n", "screenshot": False})
            self.host.fg_info = dict(paint, filename="photo.jpg", focus_text="photo.jpg")
            s.call("click", {"x": 400, "y": 300, "screenshot": False})
            self.host.fg_info = paint
            self.refused(s, "type_text", {"text": "x.cpl2"}, "file name ending in .cpl2")
        finally:
            S.EXECUTABLES = old

    def test_the_rename_box_of_an_open_dialog_is_still_checked(self):
        """Renaming a file in an Open dialog's file list makes a file like Explorer's rename does."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        rename = L.open_dialog("notes.txt", focus=L.rename_chain(L.VISTA_OPEN), focus_text="New Text Document.txt")
        self.host.fg_info = rename
        self.refused(s, "type_text", {"text": "x.bat"}, "file name ending in .bat")
        self.host.fg_info = dict(rename, focus_text="x.vbs")
        self.host.point_info = lambda x, y: NOTEPAD
        self.refused(s, "press_keys", {"keys": "enter"}, "file name box of a file dialog shows 'x.vbs'")
        self.refused(s, "click", {"x": 300, "y": 300}, "file name box of")
        s.call("press_keys", {"keys": "esc", "screenshot": False})
        # the name box of the Open dialog showing a script name does not matter
        self.host.fg_info = dict(rename, filename="x.bat", focus_text="report.txt")
        s.call("press_keys", {"keys": "enter", "screenshot": False})

    def test_search_boxes_take_any_text(self):
        """Review #9: '*.exe' typed into the search box of a file dialog or of the Windows 10 File Explorer only
        searches."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        explorer_search = dict(EXPLORER_FILES, focus=["DirectUIHWND", "SearchEditBoxWrapperClass", "Search Box",
                                                      "UniversalSearchBand", "ReBarWindow32", "WorkerW",
                                                      "CabinetWClass"])
        for info in (L.save_as("notes.txt", focus=L.SEARCH_SAVE), explorer_search,
                     L.open_dialog("notes.txt", focus=L.chain(L.VISTA_OPEN, L.find(L.VISTA_OPEN,
                                                                                   "SearchEditBoxWrapperClass", 0) + 1))):
            self.host.fg_info = info
            s.call("type_text", {"text": "*.exe\n", "screenshot": False})
            s.call("press_keys", {"keys": "r u n period b a t enter", "screenshot": False})
        # the Save As name box showing a script name still holds Enter back, wherever the focus is
        self.host.fg_info = L.save_as("x.bat", focus=L.SEARCH_SAVE)
        self.refused(s, "type_text", {"text": "a\n"}, "file name box of")

    def test_the_file_name_check_runs_again_after_the_rate_limit_wait(self):
        s = self.host_session()
        real = s.rate.acquire

        def acquire():
            real()
            self.host.fg_info = SAVE_AS  # a Save As dialog came up while the rate limiter waited
        s.rate.acquire = acquire
        with self.assertRaises(ToolError) as cm:
            s.call("type_text", {"text": "run.bat", "screenshot": False})
        self.assertIn("file name ending in .bat", str(cm.exception))
        self.host.fg_info = NOTEPAD
        with self.assertRaises(ToolError):
            s.call("press_keys", {"keys": "x period c m d", "screenshot": False})
        self.assertEqual(self.sent(), [])

    def test_after_a_launcher_key_the_next_keyboard_call_needs_a_fresh_screenshot(self):
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")  # many calls, no rate-limit waits
        for keys in ("win", "win+s", "alt+tab", "alt+shift+tab", "ctrl+esc", "ctrl+shift+esc", "alt+esc", "win+1",
                     "a b win+e"):
            s.call("press_keys", {"keys": keys})  # with the automatic screenshot: it does not count
            msg = self.refused(s, "type_text", {"text": "cmd"}, "fresh screenshot")
            self.assertIn(keys.split()[-1], msg)
            self.refused(s, "press_keys", {"keys": "c"}, "fresh screenshot")
            s.call("click", {"x": 300, "y": 300, "screenshot": False})  # the mouse is not held up
            s.call("screenshot", {})
            s.call("type_text", {"text": "ok", "screenshot": False})
        self.assertEqual("".join(e["text"] for e in self.host.log if e["op"] == "type"), "ok" * 9)
        # set before the keys are sent: a call stopped part-way still needs the look
        self.host.after_chunk = lambda: setattr(self.host, "fg_info", CMD)
        self.refused(s, "press_keys", {"keys": "a win"}, "STOPPED")
        self.host.after_chunk = None
        self.host.fg_info = NOTEPAD
        s.call("screenshot", {})
        s.call("type_text", {"text": "x", "screenshot": False})
        # ordinary keys do not need it, and neither does the opt-in
        s.call("press_keys", {"keys": "ctrl+s", "screenshot": False})
        s.call("type_text", {"text": "y", "screenshot": False})
        s2 = self.host_session(ARMS_ALLOW_HOST_SHELL="1")
        s2.call("press_keys", {"keys": "win", "screenshot": False})
        s2.call("type_text", {"text": "z", "screenshot": False})

    def test_no_keys_while_the_taskbar_desktop_or_start_is_in_front(self):
        s = self.host_session()
        for info in ({"process": "explorer.exe", "class": "Shell_TrayWnd", "title": ""},
                     {"process": "explorer.exe", "class": "Shell_SecondaryTrayWnd", "title": ""},
                     {"process": "explorer.exe", "class": "Progman", "title": "Program Manager"},
                     {"process": "explorer.exe", "class": "WorkerW", "title": ""},
                     {"process": "explorer.exe", "class": "XamlExplorerHostIslandWindow", "title": ""},
                     {"process": "SearchHost.exe", "class": "Windows.UI.Core.CoreWindow", "title": "Search"},
                     {"process": "StartMenuExperienceHost.exe", "class": "Windows.UI.Core.CoreWindow",
                      "title": "Start"}):
            self.host.fg_info = info
            self.refused(s, "type_text", {"text": "cmd"})
            self.refused(s, "press_keys", {"keys": "c m d enter"})
            self.refused(s, "press_keys", {"keys": "enter"})
            s.call("press_keys", {"keys": "esc", "screenshot": False})  # leaving is fine
        self.assertEqual([e["op"] for e in self.sent()], ["keys"] * 7)
        # the mouse may still use the taskbar and the desktop
        self.host.point_info = lambda x, y: {"process": "explorer.exe", "class": "Shell_TrayWnd", "title": ""}
        s.call("click", {"x": 300, "y": 700, "screenshot": False})

    def test_taskbar_right_clicks_and_taskbar_menus_are_refused(self):
        """Review #8: right-click on the Start button opens the power-user menu (= win+x: Terminal, Run, Shut down);
        its items are a #32768 menu of explorer.exe."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        self.refused(s, "press_keys", {"keys": "win+x"}, "power-user menu")
        for cls in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
            self.host.point_info = lambda x, y, c=cls: {"process": "explorer.exe", "class": c, "title": ""}
            for button in ("right", "middle"):
                self.refused(s, "click", {"x": 15, "y": 712, "button": button}, "on the taskbar")
                self.refused(s, "drag", {"x": 15, "y": 712, "to_x": 300, "to_y": 300, "button": button},
                             "on the taskbar")
        menu = {"process": "explorer.exe", "class": "#32768", "title": ""}
        self.host.point_info = lambda x, y: menu
        for fg in ({"process": "explorer.exe", "class": "Shell_TrayWnd", "title": ""}, NOTEPAD, None,
                   {"process": "explorer.exe", "class": "SomeHiddenOwner", "title": ""}):
            self.host.fg_info = fg
            self.refused(s, "click", {"x": 60, "y": 600}, "menu of the taskbar")
            self.refused(s, "drag", {"x": 60, "y": 600, "to_x": 300, "to_y": 300}, "menu of the taskbar")
        self.assertEqual(self.sent(), [])
        # explorer's own menus (file list, desktop) and other programs' menus are fine; so are left clicks on the
        # taskbar
        for fg in (EXPLORER_FILES, {"process": "explorer.exe", "class": "Progman", "title": "Program Manager"}):
            self.host.fg_info = fg
            s.call("click", {"x": 60, "y": 600, "screenshot": False})
        self.host.fg_info = NOTEPAD
        self.host.point_info = lambda x, y: {"process": "notepad.exe", "class": "#32768", "title": ""}
        s.call("click", {"x": 60, "y": 600, "screenshot": False})
        self.host.point_info = lambda x, y: {"process": "explorer.exe", "class": "Shell_TrayWnd", "title": ""}
        s.call("click", {"x": 15, "y": 712, "screenshot": False})
        # the opt-in lifts it
        s2 = self.host_session(ARMS_ALLOW_HOST_SHELL="1")
        s2.call("click", {"x": 15, "y": 712, "button": "right", "screenshot": False})

    def test_right_clicks_on_tray_icons_and_their_menus(self):
        """Review #9: right-clicks inside the notification area (TrayNotifyWnd, not the Start button) open the icons'
        menus - allowed, and so is a click into the explorer.exe menu such a right-click opened (volume, network)."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        tray = dict(L.TASKBAR, tray_area=True)
        menu = {"process": "explorer.exe", "class": "#32768", "title": ""}
        where = {"at": tray}
        self.host.point_info = lambda x, y: where["at"]
        self.host.fg_info = NOTEPAD
        s.call("click", {"x": 1200, "y": 710, "button": "right", "screenshot": False})
        where["at"] = menu
        s.call("move", {"x": 1150, "y": 650, "screenshot": False})  # hovering opens a submenu
        s.call("click", {"x": 1150, "y": 650, "screenshot": False})  # a submenu item
        s.call("click", {"x": 1130, "y": 600, "screenshot": False})  # an item of the submenu
        self.assertEqual([e.get("button") for e in self.host.log if e["op"] == "click"], ["right", "left", "left"])
        # anything else in between ends it: a key, a click elsewhere, a scroll
        for between in (lambda: s.call("press_keys", {"keys": "down", "screenshot": False}),
                        lambda: (where.update(at=NOTEPAD), s.call("click", {"x": 5, "y": 5, "screenshot": False})),
                        lambda: s.call("scroll", {"x": 5, "y": 5, "direction": "down", "screenshot": False})):
            where["at"] = tray
            s.call("click", {"x": 1200, "y": 710, "button": "right", "screenshot": False})
            s.call("screenshot", {})  # a click on the taskbar asks for a look before keys; screenshots keep the menu
            between()
            s.call("screenshot", {})
            where["at"] = menu
            self.refused(s, "click", {"x": 1150, "y": 650}, "menu of the taskbar")
        # still refused: the Start button / app buttons (tray_area False), middle clicks and right drags in the tray
        for info in (dict(L.TASKBAR, tray_area=False), L.TASKBAR):
            where["at"] = info
            self.refused(s, "click", {"x": 520, "y": 710, "button": "right"}, "on the taskbar")
        where["at"] = tray
        self.refused(s, "click", {"x": 1200, "y": 710, "button": "middle"}, "on the taskbar")
        self.refused(s, "drag", {"x": 1200, "y": 710, "to_x": 300, "to_y": 300, "button": "right"}, "on the taskbar")
        # a right-click into the tray of an app's icon opens the app's own menu: an explorer menu is not unlocked by
        # a refused right-click
        where["at"] = dict(L.TASKBAR, tray_area=False)
        self.refused(s, "click", {"x": 520, "y": 710, "button": "right"}, "on the taskbar")
        where["at"] = menu
        self.refused(s, "click", {"x": 520, "y": 650}, "menu of the taskbar")

    def test_left_clicks_on_tray_icons_and_overflow_icons_open_their_menus(self):
        """Review #10: Safely Remove Hardware opens its explorer.exe menu on a LEFT click; icons in the hidden-icons
        overflow (Windows 11 TopLevelWindowForOverflowXamlIsland, Windows 10 NotifyIconOverflowWindow) open theirs on
        left and right clicks. The Start button (tray_area False) still unlocks nothing."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        menu = {"process": "explorer.exe", "class": "#32768", "title": ""}
        tray = dict(L.TASKBAR, tray_area=True)
        overflows = [{"process": "explorer.exe", "class": c, "title": ""}
                     for c in ("TopLevelWindowForOverflowXamlIsland", "NotifyIconOverflowWindow")]
        where = {"at": tray}
        self.host.point_info = lambda x, y: where["at"]
        self.host.fg_info = NOTEPAD
        for icon, button in [(tray, "left"), (tray, "right")] + [(o, b) for o in overflows for b in ("left", "right")]:
            where["at"] = icon
            s.call("click", {"x": 1200, "y": 710, "button": button, "screenshot": False})
            s.call("screenshot", {})
            where["at"] = menu
            s.call("click", {"x": 1150, "y": 650, "screenshot": False})  # "Eject USB drive"
            s.call("click", {"x": 1130, "y": 600, "screenshot": False})  # a submenu item
            self.assertEqual(self.host.log[-1]["op"], "click")
        # the Start button, app buttons, middle clicks and overflow-like windows of other programs unlock nothing
        for icon, button in ((dict(L.TASKBAR, tray_area=False), "left"), (L.TASKBAR, "left"),
                             (overflows[0], "middle"), (overflows[1], "middle"),
                             (dict(overflows[0], process="evil.exe"), "left"), (NOTEPAD, "left")):
            where["at"] = icon
            s.call("click", {"x": 1200, "y": 710, "button": button, "screenshot": False})
            s.call("screenshot", {})
            where["at"] = menu
            self.refused(s, "click", {"x": 1150, "y": 650}, "menu of the taskbar")
        # the Start button's right-click (the power-user menu) stays refused
        where["at"] = dict(L.TASKBAR, tray_area=False)
        self.refused(s, "click", {"x": 15, "y": 712, "button": "right"}, "on the taskbar")

    def test_a_click_on_the_taskbar_or_desktop_needs_a_look_before_keys(self):
        """Review #8: a click on the Start / search button opens a launcher asynchronously - 'cmd\\n' typed right
        after would land in it while the old window is still reported in front."""
        s = self.host_session(ARMS_RATE_LIMIT="6000", ARMS_RATE_BURST="1000")
        for cls in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW", "MultitaskingViewFrame",
                    "NotifyIconOverflowWindow"):
            self.host.point_info = lambda x, y, c=cls: {"process": "explorer.exe", "class": c, "title": ""}
            s.call("click", {"x": 15, "y": 712})  # with the automatic screenshot: it does not count
            self.refused(s, "type_text", {"text": "cmd\n"}, "fresh screenshot")
            self.refused(s, "press_keys", {"keys": "c m d enter"}, "fresh screenshot")
            s.call("click", {"x": 300, "y": 300, "screenshot": False})  # the mouse is not held up
            s.call("screenshot", {})
            s.call("type_text", {"text": "ok", "screenshot": False})
        self.host.point_info = lambda x, y: NOTEPAD
        s.call("drag", {"x": 300, "y": 300, "to_x": 15, "to_y": 712, "screenshot": False})
        self.host.point_info = lambda x, y: ({"process": "explorer.exe", "class": "Shell_TrayWnd", "title": ""}
                                             if y > 700 else NOTEPAD)
        s.call("drag", {"x": 300, "y": 300, "to_x": 15, "to_y": 712, "screenshot": False})
        self.refused(s, "type_text", {"text": "x"}, "fresh screenshot")
        s.call("screenshot", {})
        # an ordinary click does not need it
        self.host.point_info = lambda x, y: NOTEPAD
        s.call("click", {"x": 300, "y": 300, "screenshot": False})
        s.call("type_text", {"text": "y", "screenshot": False})

    def test_an_unidentified_window_is_refused(self):
        s = self.host_session()
        for info in (None, {"process": "", "class": "X", "title": ""}):
            self.host.fg_info = info
            self.refused(s, "type_text", {"text": "hello"}, "cannot be identified")
            self.refused(s, "press_keys", {"keys": "a"}, "cannot be identified")
        self.assertEqual(self.sent(), [])

    def test_launcher_keys(self):
        s = self.host_session()
        self.refused(s, "press_keys", {"keys": "win+r"}, "Run dialog")
        for keys in ("win c m d enter", "ctrl+shift+esc t", "alt+tab d i r", "win+1 d i r enter", "ctrl+esc a"):
            self.refused(s, "press_keys", {"keys": keys}, "LAST key")
        for keys in ("win", "ctrl+shift+esc", "alt+tab", "win+e", "a b win+d"):
            s.call("press_keys", {"keys": keys, "screenshot": False})
            s.call("screenshot", {})  # keys that may open a launcher: look before the next keyboard call
        self.host.fg_info = EXPLORER_FILES
        for keys in ("alt+d", "ctrl+l", "f4"):
            self.refused(s, "press_keys", {"keys": keys}, "address bar of File Explorer")
        s.call("press_keys", {"keys": "ctrl+f", "screenshot": False})  # moving to the search box is fine
        self.host.fg_info = dict(NOTEPAD, process="chrome.exe")
        s.call("press_keys", {"keys": "ctrl+l", "screenshot": False})  # a browser's address bar is not a shell

    def test_keys_that_only_leave_a_shell_are_allowed(self):
        s = self.host_session()
        self.host.fg_info = CMD
        for keys in ("alt+tab", "esc", "win+d", "alt+shift+tab", "alt+esc"):
            s.call("press_keys", {"keys": keys, "screenshot": False})
            s.call("screenshot", {})
        self.refused(s, "press_keys", {"keys": "esc enter"})

    def test_a_shell_coming_to_the_front_mid_call_stops_the_input(self):
        s = self.host_session()
        text = "abcdefghij" * 10
        chunks = []

        def launch():
            chunks.append(1)
            if len(chunks) == 2:
                self.host.fg_info = CMD
        self.host.after_chunk = launch
        msg = self.refused(s, "type_text", {"text": text}, "STOPPED")
        self.assertIn("ARMS_ALLOW_HOST_SHELL", msg)
        self.assertEqual(len(self.host.typed), 40)
        self.host.after_chunk = None
        # the stop was not human activity: once Notepad is back, the next step works without a forced look
        self.host.fg_info = NOTEPAD
        s.call("type_text", {"text": "ok", "screenshot": False})
        chunks.clear()
        self.host.after_chunk = launch
        self.refused(s, "press_keys", {"keys": "a b c d e"}, "STOPPED")
        self.assertEqual(self.host.log[-1]["combos"], [["a"], ["b"]])

    def test_the_foreground_is_checked_again_after_the_rate_limit_wait(self):
        s = self.host_session()
        real = s.rate.acquire

        def acquire():
            real()
            self.host.fg_info = CMD  # the window changed while the rate limiter waited
        s.rate.acquire = acquire
        self.refused(s, "type_text", {"text": "dir\n"}, "STOPPED")
        self.assertEqual(self.host.typed, "")

    def test_clicks_of_any_button_and_both_ends_of_drags_on_a_shell(self):
        s = self.host_session()
        self.host.point_info = lambda x, y: CMD if x < 1000 else NOTEPAD
        for button in ("left", "right", "middle"):
            self.refused(s, "click", {"x": 100, "y": 100, "button": button}, "-click on cmd.exe")
            self.refused(s, "click", {"x": 100, "y": 100, "button": button, "double": True}, "-click on cmd.exe")
            self.refused(s, "drag", {"x": 1200, "y": 300, "to_x": 100, "to_y": 100, "button": button},
                         "drops on cmd.exe")
            # a drag that starts on a terminal presses the button there (right / middle: a paste)
            self.refused(s, "drag", {"x": 100, "y": 100, "to_x": 1200, "to_y": 300, "button": button},
                         "starts on cmd.exe")
        self.assertEqual(self.sent(), [])
        for button in ("left", "right", "middle"):
            s.call("click", {"x": 1200, "y": 300, "button": button, "screenshot": False})
        s.call("drag", {"x": 1200, "y": 300, "to_x": 1250, "to_y": 400, "screenshot": False})
        self.host.point_info = lambda x, y: None
        for button in ("left", "right"):
            self.refused(s, "click", {"x": 100, "y": 100, "button": button}, "cannot be identified")

    def test_console_menus_and_shell_toolbars_take_no_clicks(self):
        """The console window icon opens a #32768 menu of conhost (Edit > Paste); PowerShell ISE has Paste / Run
        Script buttons and its own file dialogs: left clicks on any of them are refused."""
        s = self.host_session()
        for info in ({"process": "conhost.exe", "class": "#32768", "title": ""},
                     {"process": "conhost.exe", "class": "ConsoleWindowClass", "title": "cmd"},
                     {"process": "powershell_ise.exe", "class": "HwndWrapper[PowerShell_ISE.exe;;x]",
                      "title": "Windows PowerShell ISE"},
                     {"process": "powershell_ise.exe", "class": "#32770", "title": "Open", "children": ["Edit"]},
                     {"process": "WindowsTerminal.exe", "class": "Microsoft.UI.Content.PopupWindowSiteBridge",
                      "title": ""}):
            self.host.point_info = lambda x, y, i=info: i
            self.refused(s, "click", {"x": 300, "y": 300}, "left-click on")
        self.assertEqual(self.sent(), [])
        # the window is checked again right before the click (the rate limiter may have waited)
        self.host.point_info = lambda x, y: NOTEPAD
        real = s.rate.acquire

        def acquire():
            real()
            self.host.point_info = lambda x, y: {"process": "conhost.exe", "class": "#32768", "title": ""}
        s.rate.acquire = acquire
        self.refused(s, "click", {"x": 300, "y": 300}, "left-click on conhost.exe")
        self.assertEqual(self.sent(), [])

    def test_focus_window_does_not_bring_up_a_shell(self):
        s = self.host_session()
        self.host.windows.append({"handle": 103, "title": "Administrator: Command Prompt", "process": "cmd.exe",
                                  "class": "ConsoleWindowClass", "pid": 1, "rect": [0, 0, 800, 600],
                                  "minimized": False, "maximized": False, "foreground": False})
        self.host.windows.append({"handle": 104, "title": "Run", "process": "explorer.exe", "class": "#32770",
                                  "pid": 2, "rect": [0, 0, 400, 200], "minimized": False, "maximized": False,
                                  "foreground": False})
        self.host.windows.append({"handle": 105, "title": "Python", "process": "", "pid": 3,
                                  "rect": [0, 0, 400, 200], "minimized": False, "maximized": False,
                                  "foreground": False})
        for args in ({"title": "command prompt"}, {"process": "cmd"}, {"process": "CMD.EXE"}, {"title": "Run"}):
            self.refused(s, "focus_window", args, "focus_window to")
        self.refused(s, "focus_window", {"title": "python"}, "cannot be identified")
        self.assertFalse(any(e["op"] == "focus" for e in self.host.log))
        s.call("focus_window", {"title": "notepad", "screenshot": False})
        # whatever actually came to the front is checked too
        self.host.fg_info = CMD
        self.refused(s, "focus_window", {"title": "calculator"}, "focus_window to cmd.exe")
        self.host.fg_info = NOTEPAD
        with self.assertRaises(ToolError):
            s.call("focus_window", {"title": "nothing like this", "screenshot": False})  # the backend's error
        # the opt-in lifts it
        s2 = self.host_session(ARMS_ALLOW_HOST_SHELL="1")
        s2.call("focus_window", {"process": "cmd", "screenshot": False})

    def test_opt_in_lifts_the_rule_but_keeps_the_denylist_and_is_listed(self):
        from claude_arms import consent
        s = self.host_session(ARMS_ALLOW_HOST_SHELL="1")
        self.host.fg_info = CMD
        s.call("type_text", {"text": "dir\n", "screenshot": False})
        s.call("press_keys", {"keys": "win+r", "screenshot": False})
        self.refused(s, "type_text", {"text": "shutdown /s /t 0\n"}, "shuts down")
        self.assertIn("ARMS_ALLOW_HOST_SHELL=1", s.call("set_target", {"target": "host"})[0]["text"])
        weak = consent.weakened_settings(Config.from_env({"ARMS_ALLOW_HOST_SHELL": "1"}))
        self.assertTrue(any(w.startswith("ARMS_ALLOW_HOST_SHELL=1") and "DANGEROUS" in w for w in weak), weak)
        self.assertFalse(any("ALLOW_HOST_SHELL" in w for w in consent.weakened_settings(Config.from_env({}))))

    def test_the_world_is_unaffected(self):
        s = self.session()
        self.world.be.fg_info = CMD
        s.call("type_text", {"text": "dir\n", "screenshot": False})
        s.call("press_keys", {"keys": "win+r c m d enter", "screenshot": False})
        self.assertEqual(self.world.be.typed, "dir\n")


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
