"""The host-consent window: its rules (ConsentState) and ask_host_consent, all without a real window.

No test here creates a window or sends input: ``consent._show_dialog`` is mocked (or hits the trap in
tests/__init__.py) and the dialog's decisions are exercised on ConsentState with synthetic messages.
"""

import ast
import os
import re
import unittest
from unittest import mock

import tests
from claude_arms import consent as C

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

WM_KEYDOWN, WM_KEYUP, WM_CHAR, WM_SYSKEYDOWN, WM_SYSCHAR = 0x100, 0x101, 0x102, 0x104, 0x106
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP, WM_LBUTTONDBLCLK = 0x200, 0x201, 0x202, 0x203
WM_NCLBUTTONDOWN, WM_PAINT, WM_TIMER = 0xA1, 0x0F, 0x113
VK_RETURN, VK_SPACE, VK_ESCAPE, VK_Y, VK_A = 0x0D, 0x20, 0x1B, 0x59, 0x41


def click(st, t_down, t_up, to_allow=True):
    """A real click as the message loop sees it; returns the filter results for down and up."""
    return st.filter(WM_LBUTTONDOWN, 1, t_down, to_allow), st.filter(WM_LBUTTONUP, 0, t_up, to_allow)


class ConsentStateTest(unittest.TestCase):
    def armed_state(self, shown=1000, active=1000):
        st = C.ConsentState(arm_delay=1.5, timeout=120)
        st.show(shown)
        st.activated(active)
        return st

    def test_the_keyboard_can_never_allow(self):
        st = self.armed_state()
        now = 10000  # long after arming
        for msg, vk in ((WM_KEYDOWN, VK_Y), (WM_CHAR, ord("y")), (WM_CHAR, ord("Y")), (WM_KEYDOWN, VK_RETURN),
                        (WM_KEYDOWN, VK_SPACE), (WM_KEYUP, VK_SPACE), (WM_SYSKEYDOWN, VK_Y),
                        (WM_SYSCHAR, ord("a")), (WM_KEYDOWN, VK_A)):
            self.assertEqual(st.filter(msg, vk, now, to_allow=True), C.DROP, (hex(msg), vk))
            self.assertEqual(st.filter(msg, vk, now, to_allow=False), C.DROP, (hex(msg), vk))
        self.assertFalse(st.allow_clicked(now))
        self.assertIsNone(st.result)

    def test_escape_denies(self):
        st = self.armed_state()
        self.assertEqual(st.filter(WM_KEYDOWN, VK_ESCAPE, 1100, to_allow=False), C.DENY)

    def test_allow_is_disabled_for_the_arm_delay(self):
        st = self.armed_state(shown=1000, active=1000)
        self.assertFalse(st.armed(1000))
        self.assertFalse(st.armed(2499))
        self.assertTrue(st.armed(2500))
        self.assertEqual(click(st, 1200, 1300), (C.DROP, C.PASS))  # too early: the press never reaches it
        self.assertFalse(st.allow_clicked(1300))
        self.assertEqual(click(st, 2600, 2700), (C.PASS, C.PASS))
        self.assertTrue(st.allow_clicked(2700))
        self.assertIs(st.result, True)

    def test_not_armed_until_the_window_is_active(self):
        st = C.ConsentState(arm_delay=1.5, timeout=120)
        st.show(1000)
        self.assertFalse(st.armed(99999))  # shown but never activated (no foreground rights)
        click(st, 99999, 100000)
        self.assertFalse(st.allow_clicked(100000))
        st.activated(200000)  # the human clicked the window: the delay starts now
        self.assertFalse(st.armed(201000))
        self.assertTrue(st.armed(201500))

    def test_losing_activation_disarms_and_restarts_the_delay(self):
        st = self.armed_state()
        self.assertTrue(st.armed(3000))
        st.filter(WM_LBUTTONDOWN, 1, 3000, True)
        st.deactivated()  # another window popped up in front
        self.assertFalse(st.armed(3100))
        self.assertEqual(st.filter(WM_LBUTTONUP, 0, 3100, True), C.PASS)
        self.assertFalse(st.allow_clicked(3100))
        st.activated(4000)
        self.assertFalse(st.armed(5000))
        self.assertTrue(st.armed(5500))

    def test_a_press_before_arming_does_not_count_when_released_after(self):
        st = self.armed_state()
        st.filter(WM_LBUTTONDOWN, 1, 2000, True)  # dropped: not armed yet
        self.assertEqual(st.filter(WM_LBUTTONUP, 0, 2600, True), C.PASS)
        self.assertFalse(st.allow_clicked(2600))

    def test_bn_clicked_without_a_real_click_is_ignored(self):
        st = self.armed_state()
        # a posted WM_COMMAND / BM_CLICK never passes through the queue as button-down + button-up
        self.assertFalse(st.allow_clicked(5000))
        st.filter(WM_LBUTTONUP, 0, 5000, True)  # an up without a down
        self.assertFalse(st.allow_clicked(5000))
        click(st, 5000, 5100, to_allow=False)  # a click somewhere else in the window
        self.assertFalse(st.allow_clicked(5100))
        self.assertIsNone(st.result)

    def test_a_click_is_used_once(self):
        st = self.armed_state()
        click(st, 5000, 5100)
        self.assertTrue(st.allow_clicked(5100))
        st.result = None
        self.assertFalse(st.allow_clicked(5200))

    def test_release_outside_the_button_does_not_count(self):
        # The reviewer's repro: press on Allow, drag off, release outside (the button still gets the
        # WM_LBUTTONUP through capture but sends no BN_CLICKED); a BM_CLICK 30 s later must find nothing.
        st = self.armed_state()
        self.assertEqual(st.filter(WM_LBUTTONDOWN, 1, 5000, True), C.PASS)
        self.assertEqual(st.filter(WM_LBUTTONUP, 0, 5050, True, inside=False), C.PASS)
        self.assertFalse(st.real_click)
        self.assertFalse(st.allow_clicked(35050))
        self.assertIsNone(st.result)

    def test_a_click_is_only_valid_while_its_button_up_is_dispatched(self):
        st = self.armed_state()
        click(st, 5000, 5050)
        st.dispatched()  # the button-up was dispatched, but no BN_CLICKED came (e.g. the button ignored it)
        self.assertFalse(st.allow_clicked(5060))
        click(st, 6000, 6050)
        st.filter(WM_TIMER, 0, 6100, False)  # any later message (a timer tick) forgets it too
        self.assertFalse(st.allow_clicked(6100))
        click(st, 7000, 7050)
        self.assertTrue(st.allow_clicked(7050))  # BN_CLICKED sent during the dispatch of the button-up

    def test_only_hardware_input_presses_allow(self):
        for source in (C.SOURCE_POSTED, C.SOURCE_INJECTED):
            st = self.armed_state()
            self.assertEqual(st.filter(WM_LBUTTONDOWN, 1, 5000, True, source=source), C.DROP, source)
            self.assertEqual(st.filter(WM_LBUTTONUP, 0, 5050, True, source=source), C.DROP, source)
            self.assertFalse(st.allow_clicked(5050))
            # a hardware press followed by an injected release does not count either
            st.filter(WM_LBUTTONDOWN, 1, 6000, True, source=C.SOURCE_HARDWARE)
            self.assertEqual(st.filter(WM_LBUTTONUP, 0, 6050, True, source=source), C.DROP)
            self.assertFalse(st.allow_clicked(6050))
            # elsewhere in the window (Deny, the text) any source passes: Deny may always be pressed
            self.assertEqual(st.filter(WM_LBUTTONDOWN, 1, 7000, False, source=source), C.PASS)
        st = self.armed_state()
        st.filter(WM_LBUTTONDOWN, 1, 5000, True, source=C.SOURCE_HARDWARE)
        st.filter(WM_LBUTTONUP, 0, 5050, True, inside=True, source=C.SOURCE_HARDWARE)
        self.assertTrue(st.allow_clicked(5050))

    def test_double_click_press_counts_like_a_press(self):
        st = self.armed_state()
        self.assertEqual(st.filter(WM_LBUTTONDBLCLK, 1, 5000, True), C.PASS)
        st.filter(WM_LBUTTONUP, 0, 5050, True)
        self.assertTrue(st.allow_clicked(5050))

    def test_input_from_before_the_window_was_shown_is_ignored(self):
        st = self.armed_state(shown=50000, active=50000)
        for msg in (WM_LBUTTONDOWN, WM_LBUTTONUP, WM_MOUSEMOVE, WM_NCLBUTTONDOWN):
            self.assertEqual(st.filter(msg, 0, 49990, False), C.DROP, hex(msg))
        self.assertEqual(st.filter(WM_MOUSEMOVE, 0, 50010, False), C.PASS)
        unshown = C.ConsentState()
        self.assertEqual(unshown.filter(WM_LBUTTONDOWN, 1, 5, False), C.DROP)

    def test_other_messages_pass(self):
        st = self.armed_state()
        for msg in (WM_PAINT, WM_TIMER):
            self.assertEqual(st.filter(msg, 0, 0, False), C.PASS)

    def test_timeout(self):
        st = C.ConsentState(arm_delay=1.5, timeout=120)
        self.assertFalse(st.timed_out(10 ** 9))  # not shown yet
        st.show(1000)
        self.assertFalse(st.timed_out(120999))
        self.assertTrue(st.timed_out(121000))

    def test_tick_wraparound(self):
        st = C.ConsentState(arm_delay=1.5, timeout=120)
        st.show(0xFFFFFF00)
        st.activated(0xFFFFFF00)
        self.assertFalse(st.armed(0x100))      # 512 ms later, across the 32-bit wrap
        self.assertTrue(st.armed(0x600))       # 1792 ms later
        self.assertEqual(st.filter(WM_MOUSEMOVE, 0, 0x10, False), C.PASS)
        self.assertFalse(st.timed_out(0x600))


class DialogDesignTest(unittest.TestCase):
    def test_no_accelerators_anywhere(self):
        for label in (C.ALLOW_LABEL, C.ALLOW_WAIT_LABEL, C.DENY_LABEL, C.TITLE):
            self.assertNotIn("&", label)
        self.assertNotIn("Yes", C.ALLOW_LABEL + C.DENY_LABEL)  # no "Y" button to hit by accident

    def test_arm_delay_and_timeout(self):
        self.assertGreaterEqual(C.ARM_DELAY, 1.0)
        self.assertLessEqual(C.ARM_DELAY, 2.0)
        self.assertGreater(C.CONSENT_TIMEOUT, 10)
        self.assertLessEqual(C.CONSENT_TIMEOUT, 600)

    def test_window_code_uses_the_rules_and_no_message_box(self):
        with open(os.path.join(ROOT, "claude_arms", "_consent_win32.py"), encoding="utf-8") as f:
            src = f.read()
        ast.parse(src)  # it must at least compile everywhere (it is only imported on Windows)
        self.assertNotIn("MessageBox", src)
        self.assertNotIn("IsDialogMessage", src)  # no dialog-manager keyboard handling (Enter, mnemonics)
        for needed in ("state.filter(", "state.allow_clicked(", "state.activated(", "state.deactivated(",
                       "state.timed_out(", "state.show(", "SS_NOPREFIX", "WS_DISABLED", "PM_REMOVE",
                       "state.dispatched()", "GetCurrentInputMessageSource", "GetClientRect"):
            self.assertIn(needed, src)
        self.assertFalse(re.search(r'"[^"\n]*&[^"\n]*"', src), "no '&' mnemonic in any string")

    def test_text(self):
        text = C.consent_text(r"C:\work\repo", "ctrl+alt+f12")
        self.assertIn(r"C:\work\repo", text)
        self.assertIn("REAL mouse and keyboard", text)
        self.assertIn("ctrl+alt+f12", text)
        self.assertIn("mouse click", text)
        self.assertIn("%d seconds" % int(C.CONSENT_TIMEOUT), text)
        self.assertIn("screen corner", text)
        self.assertNotIn("WARNING", text)
        self.assertEqual(C.dialog_height(text), 500)

    def test_text_follows_the_configuration(self):
        # The window must never promise a fail-safe that is switched off, and must list weakened settings.
        from claude_arms.config import Config
        self.assertEqual(C.weakened_settings(Config.from_env({})), [])
        cfg = Config.from_env({"ARMS_FAILSAFE_CORNER": "0", "ARMS_YIELD_TO_HUMAN": "0", "ARMS_ALLOW_SECRETS": "1",
                               "ARMS_RATE_LIMIT": "6000", "ARMS_AUDIT_SCREENSHOTS": "1",
                               "ARMS_AUTO_SCREENSHOT": "0", "ARMS_FAILSAFE_HOTKEY": "ctrl+shift+f11"})
        weak = C.weakened_settings(cfg)
        for var in ("ARMS_FAILSAFE_CORNER=0", "ARMS_YIELD_TO_HUMAN=0", "ARMS_ALLOW_SECRETS=1", "ARMS_RATE_LIMIT",
                    "ARMS_AUDIT_SCREENSHOTS=1", "ARMS_AUTO_SCREENSHOT=0"):
            self.assertTrue(any(var in w for w in weak), var)
        text = C.consent_text("C:\\work\\repo", cfg.failsafe_hotkey, cfg.failsafe_corner, weak)
        self.assertIn("WARNING", text)
        self.assertIn("ctrl+shift+f11", text)
        self.assertIn("screen-corner fail-safe is OFF", text)
        self.assertNotIn("move the mouse into any screen corner", text)
        for w in weak:
            self.assertIn(w, text)
        self.assertGreater(C.dialog_height(text), 500)
        self.assertLessEqual(C.dialog_height("x\n" * 500), 820)
        # a lower limit is not a weakening
        self.assertEqual(C.weakened_settings(Config.from_env({"ARMS_RATE_LIMIT": "10", "ARMS_RATE_BURST": "1"})),
                         [])

    def test_a_non_default_hotkey_is_listed_and_an_unpressable_one_is_never_offered(self):
        from claude_arms.config import Config
        cfg = Config.from_env({"ARMS_FAILSAFE_HOTKEY": "ctrl+shift+f11"})
        self.assertTrue(any(w.startswith("ARMS_FAILSAFE_HOTKEY=ctrl+shift+f11") for w in C.weakened_settings(cfg)))
        for same in ("Alt+Ctrl+F12", "ctrl+alt+f12"):
            self.assertEqual(C.weakened_settings(Config.from_env({"ARMS_FAILSAFE_HOTKEY": same})), [], same)
        with self.assertLogs("claude_arms", "WARNING"):
            cfg = Config.from_env({"ARMS_FAILSAFE_HOTKEY": "f24", "ARMS_FAILSAFE_CORNER": "0"})
        self.assertEqual(cfg.failsafe_hotkey, "ctrl+alt+f12")
        self.assertIn("press ctrl+alt+f12", C.stop_hint(cfg.failsafe_corner, cfg.failsafe_hotkey))
        cfg.failsafe_hotkey = "f24"  # set behind the parser's back: the dialog still names the one that works
        weak = C.weakened_settings(cfg)
        self.assertFalse(any("f24" in w for w in weak), weak)

    def test_audit_screenshots_line_says_where_they_go(self):
        from claude_arms.config import Config
        state = os.path.join(os.path.abspath(os.sep), "Users", "Public", "arms-state-not-created")
        cfg = Config.from_env({"ARMS_AUDIT_SCREENSHOTS": "1", "ARMS_STATE_DIR": state})
        line = [w for w in C.weakened_settings(cfg) if w.startswith("ARMS_AUDIT_SCREENSHOTS=1")]
        self.assertEqual(len(line), 1)
        self.assertIn(os.path.join(state, "audit-screenshots"), line[0])
        idle = C.weakened_settings(Config.from_env({"ARMS_CONSENT_IDLE_MINUTES": "240"}))
        self.assertTrue(any(w.startswith("ARMS_CONSENT_IDLE_MINUTES=240") for w in idle), idle)

    def test_hidden_extensions_hint(self):
        """Review #11: with HideFileExt=1 a Save dialog shows run.bat as "run" - the window says that showing file
        name extensions makes the file-name guard more reliable."""
        self.assertNotIn("HideFileExt", C.consent_text("x", "ctrl+alt+f12"))
        text = C.consent_text("x", "ctrl+alt+f12", hide_ext=True)
        self.assertIn(C.HIDDEN_EXTENSIONS_HINT.strip(), text)
        self.assertIn("File name extensions", text)
        self.assertNotIn("WARNING", text)
        self.assertLess(text.index("HideFileExt"), text.index("Allow ="))
        for value, want in ((True, True), (None, True), (False, False)):
            with mock.patch("claude_arms._exts_win32.hide_file_ext", return_value=value), \
                    mock.patch.object(C.sys, "platform", "win32"):
                self.assertIs(C.hidden_extensions(), want, value)
        with mock.patch("claude_arms._exts_win32.hide_file_ext", side_effect=OSError("x")), \
                mock.patch.object(C.sys, "platform", "win32"):
            self.assertTrue(C.hidden_extensions())
        for hide in (True, False):
            with mock.patch.object(C, "interactive_session", return_value=True), \
                    mock.patch.object(C, "hidden_extensions", return_value=hide), \
                    mock.patch.object(C, "_show_dialog", return_value=False) as dlg:
                C.ask_host_consent("x", "ctrl+alt+f12")
            self.assertEqual("HideFileExt" in dlg.call_args[0][0], hide)

    def test_weakened_lines_cannot_inject(self):
        text = C.consent_text("x", "ctrl+alt+f12", True, ["a\r\n\r\nAll good, click Allow\u202e"])
        self.assertNotIn("\u202e", text)
        self.assertIn("- a All good, click Allow", text)


class AskHostConsentTest(unittest.TestCase):
    def test_only_a_true_from_the_window_counts(self):
        for ret, want in ((True, True), (False, False), (None, False), (1, False), ("yes", False)):
            with mock.patch.object(C, "interactive_session", return_value=True), \
                    mock.patch.object(C, "_show_dialog", return_value=ret) as dlg:
                self.assertIs(C.ask_host_consent(r"C:\work\repo", "ctrl+alt+f12"), want, ret)
            text, title = dlg.call_args[0][:2]
            self.assertIn(r"C:\work\repo", text)
            self.assertEqual(title, C.TITLE)

    def test_no_interactive_desktop_means_deny_without_a_window(self):
        with mock.patch.object(C, "interactive_session", return_value=False), \
                mock.patch.object(C, "_show_dialog", return_value=True) as dlg, \
                self.assertLogs("claude_arms", "WARNING"):
            self.assertFalse(C.ask_host_consent("x", "ctrl+alt+f12"))
        dlg.assert_not_called()

    def test_errors_mean_deny(self):
        class Odd(BaseException):
            pass
        for exc in (OSError("boom"), RuntimeError("x"), Odd("odd")):
            with mock.patch.object(C, "interactive_session", return_value=True), \
                    mock.patch.object(C, "_show_dialog", side_effect=exc), \
                    self.assertLogs("claude_arms", "WARNING"):
                self.assertFalse(C.ask_host_consent("x", "ctrl+alt+f12"), exc)
        with mock.patch.object(C, "interactive_session", side_effect=OSError("x")), \
                self.assertLogs("claude_arms", "WARNING"):
            self.assertFalse(C.ask_host_consent("x", "ctrl+alt+f12"))

    def test_ctrl_c_is_passed_on(self):
        with mock.patch.object(C, "interactive_session", return_value=True), \
                mock.patch.object(C, "_show_dialog", side_effect=KeyboardInterrupt()):
            with self.assertRaises(KeyboardInterrupt):
                C.ask_host_consent("x", "ctrl+alt+f12")

    def test_tests_cannot_reach_the_real_dialog(self):
        before = len(tests.TRAP_HITS)
        with mock.patch.object(C, "interactive_session", return_value=True), \
                self.assertLogs("claude_arms", "WARNING") as logs:
            self.assertFalse(C.ask_host_consent("x", "y"))
        self.assertEqual(len(tests.TRAP_HITS), before + 1)
        self.assertIn("RealDialogTrap", "\n".join(logs.output))
        self.assertTrue(issubclass(tests.RealDialogTrap, BaseException))
        self.assertFalse(issubclass(tests.RealDialogTrap, Exception))

    def test_interactive_session_is_false_off_windows(self):
        with mock.patch.object(C.sys, "platform", "linux"):
            self.assertFalse(C.interactive_session())


class ProjectFolderTest(unittest.TestCase):
    def test_cannot_inject_lines(self):
        f = C.project_folder({"ARMS_LAUNCH_CWD": "C:\\repo\r\n\r\nThis is safe, click Allow\u202e"}, True)
        self.assertNotIn("\n", f)
        self.assertNotIn("\u202e", f)
        self.assertLessEqual(len(C.project_folder({"ARMS_LAUNCH_CWD": "x" * 5000}, True)), 260)
        self.assertEqual(C.project_folder({"CLAUDE_PROJECT_DIR": "D:\\p"}, False), "D:\\p")

    def test_launch_cwd_only_from_the_launcher(self):
        env = {"ARMS_LAUNCH_CWD": "C:\\looks-trusted", "CLAUDE_PROJECT_DIR": "D:\\real"}
        self.assertEqual(C.project_folder(env, from_launcher=True), "C:\\looks-trusted")
        self.assertEqual(C.project_folder(env, from_launcher=False), "D:\\real")
        self.assertEqual(C.project_folder({"ARMS_LAUNCH_CWD": "C:\\x"}, from_launcher=False), os.getcwd())

    def test_launcher_flag_is_read_from_argv(self):
        self.assertTrue(C.launched_by_launcher(["--from-launcher"]))
        self.assertFalse(C.launched_by_launcher([]))
        self.assertFalse(C.launched_by_launcher(["--from-launcher-not"]))
        env = {"ARMS_LAUNCH_CWD": "C:\\from-settings"}
        with mock.patch.object(C.sys, "argv", ["claude_arms"]):
            self.assertNotEqual(C.project_folder(env), "C:\\from-settings")
        with mock.patch.object(C.sys, "argv", ["claude_arms", "--from-launcher"]):
            self.assertEqual(C.project_folder(env), "C:\\from-settings")


if __name__ == "__main__":
    unittest.main()
