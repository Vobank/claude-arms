import contextlib
import json
import logging
import os
import tempfile
import time
import unittest
from unittest import mock

from claude_arms import keys as K
from claude_arms import safety as S
from claude_arms import config as config_mod
from claude_arms.config import Config, is_absolute_local
from claude_arms.geometry import Rect


@contextlib.contextmanager
def _quiet():
    """Silence the expected configuration warnings."""
    lg = logging.getLogger("claude_arms")
    old = lg.level
    lg.setLevel(logging.CRITICAL)
    try:
        yield
    finally:
        lg.setLevel(old)


class FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.slept = 0.0

    def __call__(self):
        return self.t

    def sleep(self, d):
        self.slept += d
        self.t += d


class RateLimiterTest(unittest.TestCase):
    def test_burst_then_short_wait_then_refuse(self):
        c = FakeClock()
        rl = S.RateLimiter(per_minute=60, burst=3, max_wait=2.0, clock=c, sleep=c.sleep)
        for _ in range(3):
            rl.acquire()
        self.assertEqual(c.slept, 0)
        rl.acquire()  # needs 1 s: absorbed by sleeping
        self.assertAlmostEqual(c.slept, 1.0)
        slow = S.RateLimiter(per_minute=6, burst=1, max_wait=2.0, clock=c, sleep=c.sleep)
        slow.acquire()
        with self.assertRaises(S.SafetyError):
            slow.acquire()  # would need 10 s
        c.t += 10
        slow.acquire()


class SecretsTest(unittest.TestCase):
    SECRETS = [
        "-----BEGIN OPENSSH PRIVATE KEY-----\nabc",
        "AKIAIOSFODNN7EXAMPLE",
        "ghp_" + "a1B2" * 9,
        "sk-ant-api03-" + "Xy9_" * 8,
        "xoxb-123456789012-abcdefghij",
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U",
        "password: hunter2hunter2",
        "API_KEY=abcdef123456",
        "token q8Zr4Lm2Xc9Vb7Nn1Kd5Pw3Ty6Hs0Ja8Ue4Rf2Gi",
        "pass: Tr0ub4dor&3xyz", "my password is Hunter2!x", "pwd=abc123", "PIN: 4821", "pin code 482193",
        "OTP 123456", "2FA code: 123 456", "verification code is 884213", "пароль: Секрет123",
    ]
    BENIGN = [
        "Hello, world!", "Привет, как дела?", "git commit -m 'fix the build'",
        "https://github.com/Vobank/claude-arms/blob/main/README.md",
        "da39a3ee5e6b4b0d3255bfef95601890afd80709",  # SHA-1 (hex, low entropy class mix)
        "C:\\Users\\me\\Documents\\report-2026-final-version.docx", "The password field is empty",
        "the password is required", "Forgot password? Click here", "pin the tab", "passport photo 2024",
        "compass: north", "Room 1234, floor 2",
    ]

    def test_detects(self):
        for s in self.SECRETS:
            self.assertIsNotNone(S.looks_secret(s), s)

    def test_benign(self):
        for s in self.BENIGN:
            self.assertIsNone(S.looks_secret(s), s)

    def test_guard_and_override(self):
        with self.assertRaises(S.SafetyError) as cm:
            S.secret_guard(self.SECRETS[1], allow=False)
        self.assertIn("ARMS_ALLOW_SECRETS", str(cm.exception))
        S.secret_guard(self.SECRETS[1], allow=True)

    def test_redaction(self):
        r = S.redact_text(self.SECRETS[2])
        self.assertIn("redacted", r)
        self.assertNotIn(self.SECRETS[2], json.dumps(r))
        r = S.redact_text("hello " * 20)
        self.assertTrue(r["preview"].endswith("..."))
        self.assertEqual(r["chars"], 120)

    def test_host_audit_has_no_preview_and_fingerprint_is_keyed(self):
        import hashlib
        r = S.summarize_args("type_text", {"text": "hunter2"}, target="host")["text"]
        self.assertEqual(set(r), {"chars", "hmac_12"})
        self.assertNotEqual(r["hmac_12"], hashlib.sha256(b"hunter2").hexdigest()[:12])  # no dictionary lookups
        self.assertEqual(r["hmac_12"], S.text_fingerprint("hunter2"))  # stable within the session
        self.assertIn("preview", S.summarize_args("type_text", {"text": "hello"}, target="world")["text"])


class Mon:
    def __init__(self, rect):
        self.rect = rect


class Probe(S.HostProbe):
    def __init__(self, monitors=None):
        self.pos = (500, 500)
        self.tick = 1
        self.down = set()
        self.mons = [Mon(r) for r in (monitors or [])]

    def monitors(self):
        return self.mons

    def cursor_pos(self):
        return self.pos

    def last_input_tick(self):
        return self.tick

    def key_down(self, vk):
        return vk in self.down


class HostGuardTest(unittest.TestCase):
    def test_probe_failure_keeps_pending_human_activity(self):
        p = Probe()
        g = S.HostGuard(p)
        g.before_action()
        g.human_pending = "input during the last action"
        good = p.last_input_tick
        p.last_input_tick = mock.Mock(side_effect=OSError("probe"))
        with self.assertRaises(S.SafetyError) as cm:
            g.before_action()
        self.assertIn("probe failed", str(cm.exception))
        self.assertEqual(g.human_pending, "input during the last action")
        self.assertEqual(g.baseline, 1)
        p.last_input_tick = good
        with self.assertRaises(S.SafetyError) as cm:
            g.before_action()
        self.assertIn("a human is using this PC", str(cm.exception))
        g.before_action()  # fired once only

    def test_corner_trips_and_stays_tripped(self):
        p = Probe()
        g = S.HostGuard(p)
        g.before_action()
        p.pos = (0, 1)
        with self.assertRaises(S.SafetyError) as cm:
            g.before_action()
        self.assertIn("FAIL-SAFE", str(cm.exception))
        p.pos = (800, 800)
        with self.assertRaises(S.SafetyError):
            g.before_action()  # still tripped: only a restart re-arms

    def test_every_corner_of_every_monitor_trips(self):
        mons = [Rect(0, 0, 2560, 1440), Rect(-1920, 200, 1920, 1080)]
        for pos in ((0, 0), (2559, 0), (0, 1439), (2557, 1437), (-1920, 200), (-1, 200), (-1920, 1279),
                    (-1, 1279)):
            p = Probe(mons)
            g = S.HostGuard(p)
            p.pos = pos
            with self.assertRaises(S.SafetyError, msg=pos):
                g.before_action()
        for pos in ((-1, -1), (-500, 500), (3, 0), (2556, 0), (1280, 720), (-1, 196)):
            p = Probe(mons)
            g = S.HostGuard(p)
            p.pos = pos  # inside a monitor but not in a corner, or outside every corner square
            g.before_action()
            self.assertIsNone(g.tripped, pos)

    def test_unknown_layout_falls_back_to_primary_origin(self):
        p = Probe()
        g = S.HostGuard(p)
        p.pos = (2559, 0)
        g.before_action()
        p.pos = (1, 2)
        with self.assertRaises(S.SafetyError):
            g.before_action()

    def test_virtual_screen_corners(self):
        sq = S.corner_squares([Rect(0, 0, 100, 100), Rect(100, 50, 100, 100)])
        self.assertIn(Rect(197, 147, 3, 3), sq)  # bottom-right of the union = of the right monitor
        self.assertIn(Rect(0, 147, 3, 3), sq)    # bottom-left of the union (not on any monitor)

    def test_hotkey(self):
        p = Probe()
        g = S.HostGuard(p, hotkey="ctrl+alt+f12")
        p.down = {0x11, 0x12}
        g.before_action()  # not all keys held
        p.down = {0x11, 0x12, 0x7B}
        with self.assertRaises(S.SafetyError):
            g.before_action()

    def test_background_thread_catches_a_flick(self):
        import time
        p = Probe()
        g = S.HostGuard(p, poll=0.01)
        g.start()
        try:
            p.pos = (1, 1)
            time.sleep(0.1)
            p.pos = (900, 900)  # gone again before the next action
        finally:
            g.stop()
        self.assertIsNotNone(g.tripped)

    def test_yield_to_human(self):
        p = Probe()
        g = S.HostGuard(p)
        g.settle()
        g.before_action()  # nothing happened
        p.tick = 99  # someone else moved/typed
        with self.assertRaises(S.SafetyError) as cm:
            g.before_action()
        self.assertIn("human", str(cm.exception))
        g.before_action()  # refused once; the model has been told to re-check

    def test_watcher_detects_input_in_a_quiet_window_and_failsafe(self):
        p = Probe()
        t = [0.0]

        def clock():
            t[0] += 0.1
            return t[0]
        g = S.HostGuard(p, clock=clock, sleep=lambda d: None)
        g.settle()
        w = g.watcher(keyboard_only=True)
        self.assertIsNone(w())
        p.pos = (600, 600)
        self.assertIn("mouse moved", w())
        w = g.watcher(keyboard_only=False)
        self.assertIsNone(w())  # mouse actions move the cursor themselves

        ticks = iter(range(100, 200))
        p.last_input_tick = lambda: next(ticks)  # input keeps arriving while we inject nothing
        self.assertIn("human", w())
        p.last_input_tick = lambda: 7
        g.trip("test")
        self.assertIn("fail-safe", w())

    def test_after_action_keeps_human_activity(self):
        p = Probe()
        g = S.HostGuard(p, sleep=lambda d: None)
        g.settle()
        g.after_action(aborted="a human is using this PC")
        with self.assertRaises(S.SafetyError):
            g.before_action()
        g.before_action()  # refused once
        ticks = iter(range(100, 200))
        p.last_input_tick = lambda: next(ticks)
        g.after_action()  # input during the final quiet window
        p.last_input_tick = lambda: 5
        with self.assertRaises(S.SafetyError):
            g.before_action()

    def test_yield_disabled(self):
        p = Probe()
        g = S.HostGuard(p, yield_to_human=False)
        g.settle()
        p.tick = 5
        g.before_action()

    def test_corner_target_refused(self):
        with self.assertRaises(S.SafetyError):
            S.check_target_point(2, 0)
        S.check_target_point(3, 0)
        S.check_target_point(-1, 0)
        screens = [Rect(0, 0, 1920, 1080)]
        with self.assertRaises(S.SafetyError):
            S.check_target_point(1919, 1079, screens)
        S.check_target_point(1916, 1079, screens)


class HostDenylistTest(unittest.TestCase):
    def keys(self, spec, fg="Notepad"):
        S.check_host_keys(K.parse_keys(spec), fg)

    def test_refused_combos(self):
        for spec in ("win+l", "lwin+l", "rwin+l", "win+x", "ctrl+alt+delete", "ctrl+alt+del", "rctrl+lalt+delete",
                     "ctrl+alt+decimal", "shift+win+l", "a win+l"):
            with self.assertRaises(S.SafetyError, msg=spec) as cm:
                self.keys(spec)
            self.assertIn("Ask the user", str(cm.exception))

    def test_allowed_combos(self):
        for spec in ("win+r", "win+e", "ctrl+alt+t", "alt+tab", "ctrl+shift+esc", "alt+f4", "alt+f4 enter",
                     "ctrl+s", "l", "win"):
            self.keys(spec)

    def test_alt_f4_needs_a_known_app_window(self):
        for fg in ("Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", None):
            with self.assertRaises(S.SafetyError, msg=fg):
                self.keys("alt+f4", fg)
        for spec in ("ctrl+w alt+f4", "alt+f4 alt+f4", "esc lalt+f4"):
            with self.assertRaises(S.SafetyError, msg=spec):
                self.keys(spec)

    def test_spelled_out_command(self):
        with self.assertRaises(S.SafetyError):
            self.keys("s h u t d o w n space minus s")
        self.keys("h e l l o space w o r l d")

    def test_power_commands(self):
        for text in ("shutdown /s /t 0", "SHUTDOWN -r -t 5", "C:\\Windows\\System32\\shutdown.exe",
                     "Stop-Computer -Force", "Restart-Computer", "logoff", "logoff.exe 2",
                     "rundll32.exe user32.dll,LockWorkStation", "tsdiscon", "s^hutdown /s", "Stop-Comp`uter",
                     "rundll32 powrprof.dll,SetSuspendState 0,1,0", "sudo reboot", "logout",
                     "(Get-WmiObject Win32_OperatingSystem).Win32Shutdown(1)", "systemctl poweroff"):
            with self.assertRaises(S.SafetyError, msg=text):
                S.check_host_text(text)
        for text in ("The shutdown was clean.", "Please log in", "Lock the door", "reboot the router tomorrow",
                     "hello world", "git commit -m 'restart worker'"):
            S.check_host_text(text)

    def refused_keys(self, spec):
        with self.assertRaises(S.SafetyError, msg=spec):
            self.keys(spec)

    def test_shifted_letters_and_symbols_are_spelled(self):
        for spec in ("shift+s h u t d o w n space slash s enter", "shift+l o g o f f enter",
                     "s+shift h u t d o w n space minus r", "shift+s shift+h shift+u shift+t shift+d shift+o shift+w "
                     "shift+n space slash l", "shift+s t o p minus shift+c o m p u t e r"):
            self.refused_keys(spec)
        self.assertEqual(S.spell_keys(K.parse_keys("shift+h i shift+1 shift+slash shift+semicolon shift+quote")),
                         'Hi!?:"')
        self.keys("shift+h e l l o space shift+w o r l d")

    def test_numpad_keys_are_spelled(self):
        for spec in ("s h u t d o w n space divide l enter", "s h u t d o w n space subtract l enter",
                     "s h u t d o w n subtract s"):
            self.refused_keys(spec)
        self.assertEqual(S.spell_keys(K.parse_keys("numpad1 numpad2 multiply add decimal divide subtract numpad0")),
                         "12*+./-0")

    def test_no_whitespace_and_backspace_tricks(self):
        for spec in ("s h u t d o w n slash l enter", "s h u t d o w n slash s", "s h u t x backspace d o w n slash l",
                     "x s h u t d o w n slash l"):
            self.refused_keys(spec)
        self.assertEqual(S.spell_keys(K.parse_keys("a b backspace c")), "ac")
        self.assertEqual(S.spell_keys(K.parse_keys("ctrl+a backspace h i")), "hi")
        self.assertEqual(S.spell_keys(K.parse_keys("ctrl+s alt+tab win+r")), "")  # shortcuts type nothing

    def test_more_power_commands(self):
        for text in ("shutdown/l", "shutdown/s /t 0", "SHUTDOWN.EXE", "C:\\Windows\\System32\\shutdown /l",
                     "shutdown-r", "shutdown \u2013s", "shutdown \u2014r", "Stop\u2010Computer", "Stop\u2212Computer",
                     "\uff53\uff48\uff55\uff54\uff44\uff4f\uff57\uff4e /s", "shut\u200bdown /s",
                     "iex ('shut'+'down /l')", "& ('Stop-'+'Computer')", '& ("Restart-" + "Computer")',
                     "Stop-Comp\u2019uter", "\u201cStop-Computer\u201d",
                     "(Get-WmiObject Win32_OperatingSystem).Shutdown()",
                     "(gwmi win32_operatingsystem).Reboot()",
                     "Get-CimInstance Win32_OperatingSystem | Invoke-CimMethod -MethodName Shutdown",
                     "Invoke-CimMethod -ClassName Win32_OperatingSystem -MethodName Reboot",
                     "Invoke-WmiMethod -Class Win32_OperatingSystem -Name Win32ShutdownTracker",
                     "wmic os where primary=true call shutdown", "wmic os call reboot",
                     "rwinsta console", "rwinsta.exe 1", "reset session 1", "tsdiscon", "SlideToShutDown",
                     "psshutdown -k", "psshutdown64 -r", "logoff", "LockWorkStation",
                     "explorer shell:::{3080F90D-D7AD-11D9-BD98-00080E3AE7C2}",
                     "InitiateSystemShutdownEx"):
            with self.assertRaises(S.SafetyError, msg=repr(text)):
                S.check_host_text(text)
        for text in ("The shutdown was clean.", "Shut the door", "Restart the computer later, please",
                     "computer: stop", "WMI is a management API", "reset the session timer"):
            S.check_host_text(text)

    def test_parenthesised_concatenated_and_looked_up_commands(self):
        for text in ('& ("shutdown") -s -t 0', "& ('shut'+'down') /s", "& ( 'shut' + \"down\" ) -r",
                     "&(gcm Stop-Comp*)", "& (Get-Command *-Computer)", "&(gcm Res*-Comp*) -Force",
                     "& (ls C:\\Windows\\System32\\shut*.exe) /s", "& (gci $env:windir/system32/shutd?wn.exe)",
                     "rundll32 shell32.dll,SHExitWindowsEx 1", 'cmd /c "shut%windir:~0,0%down /s"',
                     "[shutdown] /s", "{shutdown} -l"):
            with self.assertRaises(S.SafetyError, msg=repr(text)):
                S.check_host_text(text)
        for text in ("gcm notepad*", "ls *.txt", "dir s*", "Get-Command Get-*", "gcm *", "(shutdown) went fine",
                     "Get-ChildItem *-computer-notes.md"):
            S.check_host_text(text)

    def test_plain_equivalents_and_empty_subexpressions(self):
        for text in ("(New-Object -ComObject Shell.Application).Suspend()",
                     "(New-Object -ComObject Shell.Application).ShutdownWindows()",
                     "(New-Object -ComObject 'Shell.Application').WindowsSecurity()",
                     "$s = New-Object -ComObject Shell.Application; $s.ShutdownWindows()",
                     '& "shut$()down" /s', "& shut$()down /s /t 0", '& "shut$( )down" -r',
                     '& "shut$($null)down" /s', '& "shut${null}down" /l', '& ("shut$null"+"down") /s',
                     "tscon 2 /dest:console", "tscon.exe 1", "&(gcm tsco*) 2 /dest:console",
                     "[void][Win32]::InitiateShutdown($null,$null,0,0x4,0)", "InitiateShutdownW",
                     "InitiateSystemShutdownExW", "NtShutdownSystem(0)", "ZwSetSystemPowerState",
                     "NtInitiatePowerAction", "scrnsave.scr /s", "C:\\Windows\\System32\\Bubbles.scr /s"):
            with self.assertRaises(S.SafetyError, msg=repr(text)):
                S.check_host_text(text)
        for text in ("The Shell.Application object is handy", "Windows Security is up to date",
                     "suspend the meeting", "the screensaver starts after 5 minutes", "$x = $null",
                     "Get-Process | Where-Object { $_.Name -eq $null }", "Write-Host \"$($env:USERNAME)\""):
            S.check_host_text(text)
        self.assertEqual(S.normalize_command('"shut$()down"'), "shutdown")

    def test_any_order_after_an_edit_key(self):
        for spec in ("space slash s home s h u t d o w n", "space minus r left left left s h u t d o w n",
                     "s h u t d o w n space x x ctrl+backspace slash l", "c o m p u t e r home s t o p minus",
                     "space slash s ctrl+a s h u t d o w n"):
            self.refused_keys(spec)
        t = S.HostTypingTail()
        t.add_text(" /s -t 0")
        t.add(t.check_keys(K.parse_keys("home")))
        with self.assertRaises(S.SafetyError):
            t.check_text("shutdown")
        t = S.HostTypingTail()
        t.add_text("-l")
        t.mark()  # a click
        with self.assertRaises(S.SafetyError):
            t.check_text("shutdown")
        # without an edit key the order still matters, and ordinary prose passes after one
        S.check_host_text(" /s shutdown")
        for spec in ("s h u t d o w n home shift+t h e space", "h o m e space r e minus t h i n k home"):
            self.keys(spec)
        t = S.HostTypingTail()
        t.add_text("Shutdown planned")
        t.mark()
        t.check_text(" for re-thinking - see the notes")

    @staticmethod
    def run_steps(steps):
        """Feed (kind, value) steps to a fresh HostTypingTail like the tools do; return the SafetyError or None."""
        t = S.HostTypingTail()
        try:
            for kind, val in steps:
                if kind == "type":
                    t.check_text(val)
                    t.add_text(val)
                elif kind == "keys":
                    combos = K.parse_keys(val)
                    S.check_host_combos(combos, "Notepad")
                    t.add(t.check_keys(combos))
                else:
                    t.mark()
        except S.SafetyError as e:
            return e
        return None

    def test_pieces_joined_at_the_edit_mark_in_every_order(self):
        refused = [
            [("type", "down /s"), ("keys", "home"), ("type", "shut")],          # screen: shutdown /s
            [("type", "down /s"), ("click", None), ("type", "shut")],
            [("type", "puter"), ("keys", "home"), ("type", "Stop-Com")],        # Stop-Computer
            [("type", "own /r"), ("keys", "home"), ("type", "d"), ("keys", "home"), ("type", "shut")],
            [("type", "-Computer"), ("click", None), ("type", " x"), ("click", None), ("type", "Restart")],
        ]
        for steps in refused:
            self.assertIsNotNone(self.run_steps(steps), steps)
        for steps in ([("type", "Download"), ("keys", "home"), ("type", "Shut the door. ")],
                      [("type", "puter science"), ("click", None), ("type", "Com")]):
            self.assertIsNone(self.run_steps(steps), steps)

    def test_pieces_typed_into_or_over_each_other(self):
        refused = [
            # overwrite mode: "xxxxdown /s", home, insert, "shut" shows "shutdown /s"
            [("type", "xxxxdown /s"), ("keys", "home insert"), ("type", "shut")],
            [("type", "xxxxdown /s"), ("click", None), ("type", "shut")],
            # typed into the middle: "shdown /s", home, right right, "ut"
            [("type", "shdown /s"), ("keys", "home right right"), ("type", "ut")],
            [("type", "Stop-Comter"), ("keys", "left left left"), ("type", "pu")],
            # backspace right after a mark deletes an unknown character (it no longer removes the mark)
            [("type", "down /s"), ("keys", "home backspace"), ("type", "shut")],
            [("type", "shutXdown /s"), ("keys", "left left left left left left left backspace")],
            [("type", "shutXdown /s"), ("keys", "home right right right right delete")],
            [("type", "logXXoff"), ("keys", "left left left backspace backspace")],
        ]
        for steps in refused:
            self.assertIsNotNone(self.run_steps(steps), steps)
        self.assertEqual(S.spell_keys(K.parse_keys("a home backspace b"), mark_edits=True), "a\x00\x01b")
        self.assertEqual(S.spell_keys(K.parse_keys("a b delete"), mark_edits=True), "ab\x01")
        for steps in ([("type", "Shut the window"), ("keys", "home right right"), ("type", "down")],
                      [("type", "please log in"), ("click", None), ("type", "often")]):
            self.assertIsNone(self.run_steps(steps), steps)

    def test_many_pieces_still_catch_a_piece_typed_into_the_rest(self):
        pieces = ["x", "a", "b", "c", "d", "down /s", "shut"]
        self.assertGreater(len(pieces), S.MAX_ORDER_SEGMENTS)
        with self.assertRaises(S.SafetyError):
            S.check_host_text("\x00".join(pieces))
        # the >6-piece "any name from whole pieces" rule is gone (it refused forms: "Results" + "Contoso" -> tscon)
        S.check_host_text("\x00".join(["John", "Smith", "Sales", "Results", "Seattle", "USA", "Contoso Ltd"]))
        # ordinary text after many clicks still passes, and stays quick
        prose = "\x00".join("the quick brown fox jumps over the lazy dog and runs away".split())
        t0 = time.monotonic()
        S.check_host_text(prose)
        S.check_host_text(("ab\x00" * 90)[-256:])
        S.check_host_text(("abc\x00\x01\x01" * 40)[-256:])
        self.assertLess(time.monotonic() - t0, 1.0)

    def test_backspace_past_the_remembered_text(self):
        steps = [("type", "shut"), ("type", "x" * 300)]
        steps += [("keys", " ".join(["backspace"] * 30))] * 10
        e = self.run_steps(steps + [("type", "down /s\n")])
        self.assertIsNotNone(e)
        self.assertIn("together with what was typed earlier", str(e))
        self.assertIsNotNone(self.run_steps(steps + [("keys", "d o w n space slash l")]))
        self.assertIsNotNone(self.run_steps(steps + [("type", "Computer -Force")]))   # Stop-Computer
        self.assertIsNone(self.run_steps(steps + [("type", "Hello there\n")]))
        # the cut mark is sticky, and is only set once text was really dropped
        t = S.HostTypingTail()
        t.add_text("x" * 300)
        self.assertTrue(t.cut)
        t.add(t.check_keys(K.parse_keys(" ".join(["backspace"] * 32))))
        for _ in range(8):
            t.add(t.check_keys(K.parse_keys(" ".join(["backspace"] * 32))))
        self.assertEqual(t.text, S.CUT_MARK)
        t = S.HostTypingTail()
        t.add_text("ab")
        self.assertFalse(t.cut)
        self.assertEqual(t.check_keys(K.parse_keys("backspace backspace backspace c")), "c")

    def test_typing_tail_catches_commands_split_over_calls(self):
        t = S.HostTypingTail()
        t.check_text("shut")
        t.add_text("shut")
        with self.assertRaises(S.SafetyError):
            t.check_text("down /l")
        t = S.HostTypingTail()
        t.add(t.check_keys(K.parse_keys("shift+s t o p minus")))
        with self.assertRaises(S.SafetyError):
            t.check_text("Computer")
        with self.assertRaises(S.SafetyError):
            t.check_keys(K.parse_keys("shift+c o m p u t e r"))
        t.add_text("x" * 1000)
        self.assertEqual(len(t.text), S.HostTypingTail.SIZE)
        t.check_text("Computer")  # the old prefix has scrolled out of the window
        t = S.HostTypingTail()
        t.add_text("ab")
        self.assertEqual(t.check_keys(K.parse_keys("backspace backspace backspace c")), "c")


PROSE = [
    "Hi Anna, thanks for the update on the Contoso Ltd contract.",
    "Please open Windows Security and check that real-time protection is on.",
    "Open Windows Security and check.",
    "I will log off at 5 pm today; see you tomorrow.",
    "We had to shut down the meeting early because of the fire drill.",
    "Shut down the meeting at noon, then send the minutes.",
    "The server shutdown went fine and the restart took two minutes.",
    "Remember to lock your workstation when you leave your desk.",
    "Our address: 1 Microsoft Way, Redmond, WA 98052, USA.",
    "Shipping to: 221B Baker Street, London NW1 6XE, United Kingdom",
    "Product: Windows 11 Pro, Surface Laptop 5, Office 365 E3",
    "Subject: Re: Results of the Q3 survey (Seattle office)",
    "Can you suspend my subscription for two months?",
    "Restart the computer after the update, then sign in again.",
    "The computer will stop responding if the disk is full.",
    "Logging off now - talk soon!",
    "Please reboot the router tomorrow morning.",
    "The halting problem is undecidable.",
    "Blog post: How we cut our power bill by 30%",
    "Order #48213: 2 x USB-C cable, 1 x docking station",
    "Kind regards,\nMaria Gonzalez\nSales Manager, Fabrikam Inc.",
    "Meeting notes: shut down legacy reports; migrate to Power BI by June.",
    "The new settings were updated in the repo yesterday.",
    "Windows Security is up to date.",
    "Stop by the computer lab after lunch.",
    "Phone: +1 (425) 555-0100, ext. 23",
    "Email: maria.gonzalez@fabrikam.com",
    "Date of birth: 12/05/1988",
    "Total: $1,249.99 (incl. VAT)",
    "Reminder: the office closes at 6 pm on Friday.",
    "Thanks! / Danke! / Merci!",
    "Please sign out of all devices and sign in again.",
    "We will power off the lab equipment over the weekend.",
    "The screensaver starts after 5 minutes.",
    "Log in with your company account, then open Settings > Accounts.",
    "Project codename: Shutterbug",
    "Downtown office, 3rd floor, room 301",
    "Customer: Contoso Ltd; contact: Results Team",
    "Agenda: 1) budget 2) hiring 3) the shutdown of the old data center",
    "Please confirm the delivery window - Tuesday or Wednesday?",
    "PS: the printer on the 2nd floor is down again.",
    "WMI is a management API; Windows Security Center uses it.",
]
FORMS = [
    ["John", "Smith", "Sales", "Results", "Seattle", "USA", "Contoso Ltd"],
    ["Anna", "Lee", "anna.lee@contoso.com", "+1 425 555 0100", "1 Microsoft Way", "Redmond", "WA", "98052"],
    ["a", "b", "c", "d", "e", "Windows", "Security"],
    ["Windows", "Security", "Defender", "Firewall", "On", "Daily", "Admin"],
    ["Ann", "Lee", "x", "y", "z", "My blog", "office 12"],
    ["Order", "48213", "Docking station", "2", "USB-C cable", "Express", "Downtown office"],
    ["Maria", "Gonzalez", "Fabrikam Inc.", "Sales Manager", "Madrid", "Spain", "maria@fabrikam.com", "Call after 5"],
    ["doors closed", "downtown", "Seattle", "WA", "98101", "USA", "Contoso Ltd"],
    ["Results", "Contoso Ltd", "Q3", "Final", "Approved", "2026-11-22", "Yes"],
]


class DenylistCorpusAndBypassTest(unittest.TestCase):
    """Review #6: no refusals for ordinary prose and forms, bounded time, and the reported bypasses."""

    outcome = staticmethod(HostDenylistTest.run_steps)

    def allowed(self, steps):
        self.assertIsNone(self.outcome(steps), steps)

    def refused(self, steps):
        self.assertIsNotNone(self.outcome(steps), steps)

    def test_ordinary_prose_is_never_refused(self):
        self.assertGreaterEqual(len(PROSE), 40)
        for line in PROSE:
            self.allowed([("type", line)])
            self.allowed([("keys", "ctrl+a delete"), ("type", line)])
            self.allowed([("type", "x"), ("click", None), ("keys", "backspace"), ("type", line)])
            self.allowed([("type", "Draft: "), ("keys", "home"), ("type", line)])
        # all of it typed in one session, with clicks, caret moves and completions between
        steps = []
        for line in PROSE:
            steps += [("type", line), ("click", None), ("keys", "end left left"), ("type", " "), ("keys", "tab")]
        self.allowed(steps)
        # (a deletion at an unknown place right after "log off" / "shut down /..." is refused: it may have taken out
        # the space - typing "logoff" is refused too)
        self.refused([("type", "I will log off at 5 pm."), ("click", None), ("keys", "delete")])

    def test_forms_of_seven_and_more_fields_are_never_refused(self):
        for fields in FORMS:
            self.assertGreaterEqual(len(fields), 7)
            self.allowed([("type", "\t".join(fields) + "\n")])
            steps = []
            for f in fields:
                steps += [("click", None), ("type", f)]
            self.allowed(steps)
            steps = []
            for f in fields:
                steps += [("type", f), ("keys", "tab")]
            self.allowed(steps)

    def test_a_refusal_does_not_stick_to_unrelated_typing(self):
        t = S.HostTypingTail()
        t.add_text("down /s")
        t.mark()
        with self.assertRaises(S.SafetyError):
            t.check_text("shut")
        for line in PROSE[:10]:  # the next lines, unrelated, go through
            t.check_text(line)
            t.add_text(line)
        t = S.HostTypingTail()
        t.add_text("x" * 300)
        t.add(t.check_keys(K.parse_keys(" ".join(["backspace"] * 30))))
        for _ in range(9):
            t.add(t.check_keys(K.parse_keys(" ".join(["backspace"] * 30))))
        with self.assertRaises(S.SafetyError):
            t.check_text("Computer -Force")  # the forgotten text may have been "Stop-"
        t.check_text("Hello, here are the notes from today.")

    def test_long_text_after_many_marks_is_quick(self):
        cases = []
        t = S.HostTypingTail()
        t.text = "\x00".join("word%d " % i for i in range(30))[-256:]
        cases.append((t, "y" * K.MAX_TEXT))
        t = S.HostTypingTail()
        t.text = ("abc\x00\x01\x01" * 50)[-256:]
        cases.append((t, ("the quick brown fox jumps over the lazy dog " * 500)[:K.MAX_TEXT]))
        t = S.HostTypingTail()
        t.text = ("ab\x00" * 90)[-256:]
        cases.append((t, ("word\t" * 4000)[:K.MAX_TEXT]))
        for t, text in cases:
            t0 = time.perf_counter()
            t.check_text(text)
            self.assertLess(time.perf_counter() - t0, 0.3)
        t = S.HostTypingTail()
        t0 = time.perf_counter()
        for i in range(30):  # many edits with deletions
            t.check_text("quick brown %d" % i)
            t.add_text("quick brown %d" % i)
            t.add(t.check_keys(K.parse_keys("left delete delete")))
        self.assertLess(time.perf_counter() - t0, 1.5)

    def test_tab_and_ctrl_space_completion(self):
        for text in ("Stop-Comp\t -Force\n", "shutd\t /s /t 0\n", "Restart-Comp\t\n", "logof\t\n", "tsdis\t\n",
                     "C:\\Windows\\System32\\shu\t /s", "& (shutdo\t) -s"):
            self.refused([("type", text)])
        for keys in ("shift+s t o p minus shift+c o m p tab enter", "s h u t d tab space slash s",
                     "r e s t a r t minus c ctrl+space enter", "l o g o shift+tab"):
            self.refused([("keys", keys)])
        self.refused([("type", "Stop-Comp"), ("keys", "tab")])
        self.assertEqual(S.spell_keys(K.parse_keys("a tab shift+tab ctrl+space"), mark_edits=True), "a\x03\x03\x03")
        self.assertEqual(S.spell_keys(K.parse_keys("a tab")), "a\t")  # the secret check still sees a tab
        # completion is an edit mark: "/s", tab, "shutdown" may show "shutdown /s"
        self.refused([("type", " /s\t"), ("keys", "home"), ("type", "shutdown")])
        # short words and words that start no power command are fine before a tab
        for text in ("sh\tls\n", "Name\tJohn\tSmith\n", "git st\t", "Get-Ch\t", "cd Docu\t"):
            self.allowed([("type", text)])
        # the known price: a field ending in such a word before a tab ("doors shut", "Stop", "Log") is refused
        self.refused([("type", "doors shut\tdowntown")])
        self.allowed([("type", "doors shut"), ("click", None), ("type", "downtown")])

    def test_reported_insertion_bypasses(self):
        cmd = "(gwmi Win32_OperatingSytem -EnableAllPrivileges).Shutdown()"
        self.refused([("type", cmd), ("keys", "home " + "right " * (cmd.index("Sytem") + 2)), ("type", "s")])
        self.refused([("type", "wmc os call shutdown"), ("keys", "home right right"), ("type", "i")])
        self.refused([("type", "scrsave.scr x"), ("keys", "home right right right"), ("type", "n")])
        cmd2 = "(New-Object -Com Shell.Applicaion).Suspend()"
        self.refused([("type", cmd2), ("keys", "home " + "right " * (cmd2.index("Applica") + 7)), ("type", "t")])
        self.refused([("type", "systemctl suspnd"), ("keys", "left left"), ("type", "e")])
        cmd3 = "Invoke-CimMthod -ClassName Win32_OperatingSytem -MethodName Shutdown"
        self.refused([("type", cmd3), ("keys", "home " + "right " * cmd3.index("thod")), ("type", "e"),
                      ("keys", "end " + "left " * (len(cmd3) - cmd3.index("tem -Method"))), ("type", "s")])
        # more than six pieces, two-word command assembled out of order
        steps = [("type", "-MethodName Shutdown")] + [("keys", "ctrl"), ("type", " ")] * 6
        self.refused(steps + [("keys", "home"), ("type", "Invoke-CimMethod -ClassName Win32_OperatingSystem ")])
        self.refused([("type", "Shutdown()"), ("click", None), ("type", "x"), ("click", None),
                      ("type", "(gwmi Win32_OperatingSystem)."), ])
        # a piece put into the text before it: names must start at a word boundary, so these stay allowed
        self.allowed([("type", "Results"), ("click", None), ("type", "Contoso")])
        self.allowed([("type", "My blog"), ("click", None), ("type", "office 12")])
        self.allowed([("type", "Server shutdown at 5"), ("click", None), ("type", "cmd /c ver")])

    def test_deletions_only_reach_text_typed_before_them(self):
        self.allowed([("keys", "ctrl+a delete"), ("type", "Open Windows Security and check.")])
        self.allowed([("keys", "delete"), ("type", "Always lock workstation when away.")])
        self.refused([("type", "Stop-Computerx"), ("keys", "end backspace")])  # "x" deleted after a mark
        self.refused([("type", "shutXdown /s"), ("keys", "home right right right right delete end"),
                      ("type", " now")])  # the deletion, then the caret moved on

    def test_power_names_need_a_word_boundary_and_windows_security_needs_a_call(self):
        for text in ("$s.WindowsSecurity()", "$s.('Windows'+'Security')()", "$s | % ShutdownWindows",
                     "ShutdownWindows ()", "$s | ForEach-Object WindowsSecurity"):
            with self.assertRaises(S.SafetyError, msg=text):
                S.check_host_text(text)
        for text in ("WindowsSecurity", "windows\x00security", "blog\x00office", "Results\x00Contoso"):
            S.check_host_text(text)


class ExecutableExtensionsTest(unittest.TestCase):
    """Which extensions the host file-name rule refuses: the fixed list, PATHEXT, interpreter handlers."""

    def test_fixed_list_pathext_and_handlers(self):
        calls = {"pathext": 0, "handlers": []}

        def pathext():
            calls["pathext"] += 1
            return [".COM", ".EXE", ".FOO ", "", "."]

        handlers = {"pl": [r"C:\Strawberry\perl\bin\perl.exe", r'"C:\Strawberry\perl\bin\perl.exe" "%1" %*'],
                    "url": [r"C:\Windows\System32\ieframe.dll",
                            r'"C:\Windows\System32\rundll32.exe" "C:\Windows\System32\ieframe.dll",OpenURL %l'],
                    "py": [r"C:\Windows\py.exe"],
                    "ps9": [r"C:\Program Files\PowerShell\7\pwsh.exe -File %1"],
                    "own": ['"%1" %*'],
                    "txt": [r"C:\Windows\system32\NOTEPAD.EXE", r"C:\Windows\system32\NOTEPAD.EXE %1"],
                    "zip": [r"C:\Windows\Explorer.exe", r"C:\Windows\Explorer.exe /idlist,%I,%L"],
                    "bad": RuntimeError("no")}

        def lookup(ext):
            calls["handlers"].append(ext)
            v = handlers.get(ext, [])
            if isinstance(v, Exception):
                raise v
            return v
        x = S.ExecutableExtensions(pathext, lookup)
        for ext in ("py", "PYW", ".pyz", "pyzw", "url", "website", "psc1", "msp", "application", "settingcontent-ms",
                    "jar", "bat", "appref-ms"):
            self.assertEqual(x.reason(ext), "a script / program extension", ext)
        self.assertEqual(x.reason("foo"), "in PATHEXT")
        self.assertEqual(x.reason("pl"), "opened by perl")
        self.assertEqual(x.reason("ps9"), "opened by pwsh")
        self.assertEqual(x.reason("own"), "the file runs itself")
        for ext in ("txt", "zip", "bad", "none", ""):
            self.assertIsNone(x.reason(ext), ext)
        for _ in range(3):
            x.reason("pl"), x.reason("txt")
        self.assertEqual(calls["pathext"], 1)  # read once per process
        self.assertEqual(sorted(calls["handlers"]), ["bad", "none", "own", "pl", "ps9", "txt", "zip"])  # cached
        # a failing PATHEXT read leaves the fixed list
        y = S.ExecutableExtensions(lambda: 1 / 0, lambda e: [])
        self.assertEqual(y.reason("exe"), "a script / program extension")
        self.assertIsNone(y.reason("foo"))

    def test_interpreter_names(self):
        for exe in ("python", "python3.13", "pythonw", "py", "pyw", "powershell", "pwsh", "cmd", "wscript", "cscript",
                    "mshta", "rundll32", "regsvr32", "msiexec", "java", "javaw", "node", "perl", "ruby", "hh", "msdt",
                    "AutoHotkey64", "WScript"):
            self.assertTrue(S._INTERPRETER.match(exe), exe)
        for exe in ("notepad", "chrome", "winword", "explorer", "code", "pythonista", "nodepad"):
            self.assertFalse(S._INTERPRETER.match(exe), exe)

    def test_script_name_uses_the_lookups(self):
        for name in ("tool.py", "go.pyw", "cmd.url", "x.PL", "a.rb", "b.mjs", "help.chm", "c.ahk", "d.xyz",
                     "x.diagcab", "x.cpl2", "x.py. ", "x.jar::$DATA"):
            self.assertTrue(S.script_name(name), name)
        for name in ("notes.txt", "a.docx", "page.html", "x.zip", "my.py.txt", "v1.2", "e.g. this", "x.unknownext",
                     # review #9: certificates and themes open in a rundll32 viewer / wizard, not as code
                     "q.theme", "dark.deskthemepack", "root.cer", "me.pfx", "chain.p7b"):
            self.assertIsNone(S.script_name(name), name)

    def test_certificate_and_theme_extensions_skip_only_the_rundll32_handler(self):
        handlers = {"cer": [r"C:\WINDOWS\system32\rundll32.exe cryptext.dll,CryptExtOpenCER %1"],
                    "theme": [r"C:\WINDOWS\system32\wscript.exe //e:vbscript %1"],  # re-associated: still counts
                    "crt": ['"%1"'],
                    "crl": [r"C:\WINDOWS\system32\rundll32.exe cryptext.dll,CryptExtOpenCRL %1"]}
        x = S.ExecutableExtensions(lambda: [".CRL"], lambda e: handlers.get(e, []))
        self.assertIsNone(x.reason("cer"))
        self.assertEqual(x.reason("theme"), "opened by wscript")
        self.assertEqual(x.reason("crt"), "the file runs itself")
        self.assertEqual(x.reason("crl"), "in PATHEXT")  # PATHEXT and the fixed list still count

    def test_rundll32_handlers_are_exempt_by_dll_and_entry_point(self):
        """Review #10: the exemption goes by what rundll32 calls (Windows Photo Viewer, the certificate viewer /
        wizard, the theme switcher), not by extension: .png with Windows Photo Viewer as its default is an image;
        other rundll32 handlers, other entry points of those DLLs, DLLs elsewhere and extra arguments still count."""
        pv = [r"C:\Program Files\Windows Photo Viewer\PhotoViewer.dll",
              r'C:\WINDOWS\System32\rundll32.exe "C:\Program Files\Windows Photo Viewer\PhotoViewer.dll", '
              r'ImageView_Fullscreen %1']
        handlers = {
            "png": pv, "jpg": pv,
            "tif": [r'"%SystemRoot%\System32\rundll32.exe" "%ProgramFiles%\Windows Photo Viewer\PhotoViewer.dll", '
                    r'ImageView_Fullscreen %1'],
            "gif": [r"C:\Windows\System32\rundll32.exe C:\Windows\System32\shimgvw.dll,ImageView_Fullscreen %1"],
            "foo": [r"C:\WINDOWS\system32\rundll32.exe cryptext.dll,CryptExtOpenCER %1"],  # any extension
            "p7s": [r"C:\WINDOWS\system32\\rundll32.exe cryptext.dll,CryptExtOpenPKCS7 %1"],  # the real double \\
            "theme": [r"C:\WINDOWS\system32\rundll32.exe C:\WINDOWS\system32\themecpl.dll,OpenThemeAction %1"],
            "oldtheme": [r"C:\WINDOWS\system32\rundll32.exe C:\WINDOWS\SysWOW64\themeui.dll,OpenThemeAction %1"],
            # still counted
            "cpl2": [r"C:\WINDOWS\system32\rundll32.exe shell32.dll,Control_RunDLL %1"],
            "msstyles": [r"C:\WINDOWS\system32\rundll32.exe C:\WINDOWS\system32\shell32.dll,Control_RunDLL "
                         r'C:\WINDOWS\system32\desk.cpl desk,@Appearance /Action:OpenMSTheme /file:"%1"'],
            "app": [r'"C:\Windows\System32\rundll32.exe" "C:\Windows\System32\dfshim.dll",ShOpenVerbApplication %1'],
            "pv2": [r'rundll32.exe "C:\Users\u\Downloads\PhotoViewer.dll", ImageView_Fullscreen %1'],  # elsewhere
            "pv3": [r'rundll32.exe "\\server\share\PhotoViewer.dll", ImageView_Fullscreen %1'],
            "pv4": [r"rundll32.exe PhotoViewer.dll,ImageView_PrintTo %1"],  # another entry point
            "pv5": [r"rundll32.exe shimgvw.dll,ImageView_Fullscreen %1 & calc"],  # more after the file
            "pv6": [r"rundll32.exe shimgvw.dll,#100 %1"],  # by ordinal
            "both": [r"rundll32.exe shimgvw.dll,ImageView_Fullscreen %1",
                     r"C:\Python\python.exe %1"],  # any other interpreter among the handlers still counts
        }
        x = S.ExecutableExtensions(lambda: [], lambda e: handlers.get(e, []))
        for ext in ("png", "jpg", "tif", "gif", "foo", "p7s", "theme", "oldtheme"):
            self.assertIsNone(x.reason(ext), ext)
        for ext in ("cpl2", "msstyles", "app", "pv2", "pv3", "pv4", "pv5", "pv6"):
            self.assertEqual(x.reason(ext), "opened by rundll32", ext)
        self.assertEqual(x.reason("both"), "opened by python")
        self.assertTrue(S.rundll32_viewer(" cryptext.dll,CryptExtAddPFX %1"))
        self.assertFalse(S.rundll32_viewer(" cryptext.dll,CryptExtAddPFX"))  # no file: not a viewer call
        old = S.set_extension_lookups(lambda: [], lambda e: handlers.get(e, []))
        try:
            self.assertIsNone(S.script_name("screenshot.png"))
            self.assertEqual(S.script_name("x.cpl2"), ".cpl2")
        finally:
            S.EXECUTABLES = old

    @unittest.skipUnless(os.name == "nt", "Windows lookups")
    def test_real_lookups_only_read_and_never_fail(self):
        from claude_arms import _exts_win32 as E
        self.assertIsInstance(E.pathext(), list)
        self.assertEqual(E.handlers("no-such-ext-claude-arms"), [])
        self.assertIsInstance(E.handlers("txt"), list)

    def test_a_name_box_name_without_its_extension(self):
        """Review #11: the name a Save dialog saves under, and the script file a bare name in it stands for."""
        for text, want in (("run", "run"), (' "run" ', "run"), ("run. .", "run"), ("sub\\run", "sub\\run"),
                           ("*.txt", None), ("a?", None), ("", None), ("  ", None), (None, None), ('"', None)):
            self.assertEqual(S.name_box_name(text), want, text)
        save = {"class": "#32770", "children": ["DUIViewWndClassName"], "filename_id": 1001}
        self.assertEqual(S.disk_name(dict(save, named_files=["run.txt", "run.cmd"]), "run"), "run.cmd")
        self.assertEqual(S.disk_name(dict(save, named_files=["run.cmd"]), "run").shown, "run")
        self.assertEqual(S.disk_name(dict(save, named_files=["run.cmd"]), "sub\\run"), "run.cmd")
        self.assertEqual(S.disk_name(dict(save, named_files=["RUN.LNK"]), "run"), "RUN.LNK")
        for files, text in ((["run.txt"], "run"), (["run.x.cmd"], "run"), (["runner.cmd"], "run"), ([], "run"),
                            (["run.bat"], "run.bat"), (None, "notes.txt"), (None, "*")):
            self.assertIsNone(S.disk_name(dict(save, named_files=files), text), (files, text))
        self.assertIsNone(S.disk_name(save, "run"))  # the backend did not look: nothing changes
        for bare in ("run", "run.", ".profile"):
            self.assertEqual(S._script_field(dict(save, filename=bare, named_files=None)), S.HIDDEN_EXT_FIELD, bare)


class PressKeysSecretsTest(unittest.TestCase):
    def test_spelled_secrets_are_recognised(self):
        spelled = S.spell_keys(K.parse_keys("p a s s w o r d shift+semicolon space shift+h u n t e r 2 shift+1"))
        self.assertEqual(spelled, "password: Hunter2!")
        self.assertIsNotNone(S.looks_secret(spelled))

    def test_host_audit_keeps_no_keys(self):
        r = S.summarize_args("press_keys", {"keys": "h u n t e r 2"}, target="host")["keys"]
        self.assertEqual(set(r), {"combos", "chars", "hmac_12"})
        self.assertEqual(r["combos"], 7)
        self.assertNotIn("hunter", json.dumps(r))
        self.assertEqual(S.summarize_args("press_keys", {"keys": "ctrl+s"}, target="world")["keys"], "ctrl+s")
        w = S.summarize_args("press_keys", {"keys": "p a s s shift+semicolon space x 9 shift+1 y z"},
                             target="world")["keys"]
        self.assertIn("redacted", w)
        self.assertNotIn("x 9", json.dumps(w))


class AuditTest(unittest.TestCase):
    def test_append_and_redact(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "audit.jsonl")
            a = S.AuditLog(path)
            a.write({"tool": "type_text", "args": S.summarize_args("type_text", {"text": "AKIAIOSFODNN7EXAMPLE"})})
            a.write({"tool": "click", "args": {"x": 1, "y": 2}})
            with open(path, encoding="utf-8") as f:
                lines = [json.loads(x) for x in f]
            self.assertEqual([x["tool"] for x in lines], ["type_text", "click"])
            self.assertNotIn("AKIA", json.dumps(lines))
            self.assertEqual(lines[0]["session"], lines[1]["session"])
            self.assertIsNone(a.save_screenshot(b"png"))  # screenshots off by default

    def test_unwritable_path_does_not_crash(self):
        with tempfile.TemporaryDirectory() as d:
            blocker = os.path.join(d, "file")
            open(blocker, "w").close()
            a = S.AuditLog(os.path.join(blocker, "audit.jsonl"))
            self.assertFalse(a.write({"tool": "x"}))
            self.assertIsNotNone(a.broken)

    def test_rotation_keeps_numbered_history(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "audit.jsonl")
            a = S.AuditLog(path)
            a.MAX_BYTES = 200
            a.KEEP = 3
            for i in range(60):
                a.write({"tool": "t", "i": i, "pad": "x" * 40})
            names = sorted(os.listdir(d))
            self.assertEqual(names, ["audit.jsonl", "audit.jsonl.1", "audit.jsonl.2", "audit.jsonl.3"])
            seen = []
            for n in ("audit.jsonl.3", "audit.jsonl.2", "audit.jsonl.1", "audit.jsonl"):
                with open(os.path.join(d, n), encoding="utf-8") as f:
                    seen += [json.loads(x)["i"] for x in f]
            self.assertEqual(seen, sorted(seen))  # in order, nothing lost between the kept files
            self.assertEqual(seen[-1], 59)


class ConfigTest(unittest.TestCase):
    def test_defaults_are_safe(self):
        c = Config.from_env({})
        self.assertFalse(c.allow_host)
        self.assertEqual(c.target, "world")
        self.assertFalse(c.allow_secrets)
        self.assertFalse(c.audit_screenshots)
        self.assertTrue(c.failsafe_corner and c.yield_to_human)
        self.assertEqual(c.max_side, 1280)

    def test_parsing_and_clamping(self):
        x = os.path.abspath("X")
        c = Config.from_env({"ARMS_ALLOW_HOST": "yes", "ARMS_TARGET": "HOST", "ARMS_MAX_SIDE": "99999",
                             "ARMS_RATE_LIMIT": "abc", "ARMS_STATE_DIR": x})
        self.assertTrue(c.allow_host)
        self.assertEqual(c.target, "host")
        self.assertEqual(c.max_side, 4096)
        self.assertEqual(c.rate_per_minute, 120)
        self.assertEqual(c.state_dir, x)
        self.assertEqual(c.audit_log, os.path.join(x, "audit.jsonl"))
        self.assertEqual(Config.from_env({"ARMS_TARGET": "moon"}).target, "world")

    def test_localappdata_from_the_environment_does_not_move_the_state_folder(self):
        with tempfile.TemporaryDirectory() as real, tempfile.TemporaryDirectory() as elsewhere:
            def kf(guid):
                return real if guid == config_mod._KNOWN_LOCAL_APPDATA else None
            with mock.patch.object(config_mod, "known_folder", kf), _quiet():
                c = Config.from_env({"LOCALAPPDATA": elsewhere})
                self.assertEqual(c.state_dir, os.path.join(real, "claude-arms"))
                self.assertEqual(c.audit_log, os.path.join(real, "claude-arms", "audit.jsonl"))
                self.assertTrue(any("LOCALAPPDATA=" in w and "differs" in w for w in c.warnings), c.warnings)
                same = Config.from_env({"LOCALAPPDATA": real + os.sep})
                self.assertEqual(same.state_dir, os.path.join(real, "claude-arms"))
                self.assertFalse(any("LOCALAPPDATA" in w for w in same.warnings), same.warnings)
            # where the OS cannot tell (not Windows, API error) the variable is still used
            with mock.patch.object(config_mod, "known_folder", lambda guid: None):
                self.assertEqual(Config.from_env({"LOCALAPPDATA": elsewhere}).state_dir,
                                 os.path.join(elsewhere, "claude-arms"))
        if os.name == "nt":  # the real known folder, not the variable
            with tempfile.TemporaryDirectory() as elsewhere, _quiet():
                c = Config.from_env({"LOCALAPPDATA": elsewhere})
                self.assertFalse(c.state_dir.lower().startswith(elsewhere.lower()), c.state_dir)

    def test_relative_state_dir_and_audit_log_are_refused(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(config_mod, "known_folder", lambda guid: None):
            base = {"LOCALAPPDATA": d}
            for env in ({"ARMS_STATE_DIR": "X"}, {"ARMS_STATE_DIR": os.path.join("..", "state")},
                        {"ARMS_STATE_DIR": "\\\\attacker\\share"}):
                with _quiet():
                    c = Config.from_env(dict(base, **env))
                self.assertEqual(c.state_dir, os.path.join(d, "claude-arms"), env)
                self.assertTrue(any("ARMS_STATE_DIR must be an absolute path" in w for w in c.warnings), env)
            for log in ("audit.jsonl", os.path.join("logs", "a.jsonl"), os.path.join(d, "startup.cmd"),
                        os.path.join(d, "a.ps1"), os.path.join(d, "a.jsonl.bat"), os.path.join(d, "a.json")):
                with _quiet():
                    c = Config.from_env(dict(base, ARMS_AUDIT_LOG=log))
                self.assertEqual(c.audit_log, os.path.join(d, "claude-arms", "audit.jsonl"), log)
                self.assertTrue(any("ARMS_AUDIT_LOG" in w for w in c.warnings), log)
            good = os.path.join(d, "logs", "arms.JSONL")
            self.assertEqual(Config.from_env(dict(base, ARMS_AUDIT_LOG=good)).audit_log, good)

    def test_autorun_folders_are_refused(self):
        P = config_mod.state_path_problem
        reloc = "D:\\Relocated\\Startup"
        for path in ("C:\\Users\\me\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs\\Startup",
                     "C:\\ProgramData\\Microsoft\\Windows\\Start Menu\\Programs\\StartUp\\x",
                     "c:/users/me/appdata/roaming/microsoft/windows/start menu/programs/startup/sub/a.jsonl",
                     "C:\\Users\\me\\x\\..\\AppData\\Roaming\\Microsoft\\Windows\\Start Menu\\Programs\\Startup",
                     "C:\\Windows\\System32\\GroupPolicy\\User\\Scripts\\Logon",
                     "C:\\Windows\\System32\\Tasks\\x", reloc + "\\a"):
            self.assertIn("run automatically", P(path, "X", nt=True, extra=[reloc]) or "", path)
        self.assertIn("alternate data streams", P("C:\\x\\run.cmd:log", "X", nt=True, extra=[]))
        self.assertIsNone(P("C:\\Users\\me\\AppData\\Local\\claude-arms", "X", nt=True, extra=[]))
        self.assertIsNone(P("C:\\Users\\me\\Startup-notes", "X", nt=True, extra=[]))
        for path in ("/home/u/.config/autostart/a.jsonl", "/etc/profile.d/x", "/Users/u/Library/LaunchAgents/x"):
            self.assertIn("run automatically", P(path, "X", nt=False, extra=[]) or "", path)
        self.assertIsNone(P("/home/u/.local/state/claude-arms", "X", nt=False, extra=[]))
        A = config_mod.audit_log_problem
        self.assertIn(".jsonl", A("C:\\x\\audit.cmd", nt=True, extra=[]))
        self.assertIn(".jsonl", A("C:\\x\\audit.jsonl.", nt=True, extra=[]))
        self.assertIsNone(A("C:\\x\\audit.jsonl", nt=True, extra=[]))

    @unittest.skipUnless(os.name == "nt", "Windows known folders")
    def test_the_real_startup_folders_are_refused(self):
        # Only paths are checked; nothing is written there.
        folders = config_mod._startup_folders()
        self.assertTrue(folders)
        for f in folders:
            with _quiet():
                c = Config.from_env({"ARMS_AUDIT_LOG": os.path.join(f, "audit.jsonl"), "ARMS_STATE_DIR": f})
            self.assertNotIn(os.path.normcase(f), os.path.normcase(c.audit_log))
            self.assertNotIn(os.path.normcase(f), os.path.normcase(c.state_dir))
            self.assertEqual(sum("run automatically" in w for w in c.warnings), 2)

    def test_session_never_appends_to_a_refused_audit_path(self):
        # The reviewer's repro: ARMS_AUDIT_LOG=<dir>/startup.cmd, then type text that breaks cmd quoting.
        from claude_arms.backends.fake import FakeBackend
        from claude_arms.tools import Session

        class FW:
            be = FakeBackend()

            def backend(self):
                return self.be

            def drop(self):
                pass

            def status(self):
                return {}
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "startup.cmd")
            with _quiet():
                cfg = Config.from_env({"ARMS_STATE_DIR": d, "ARMS_AUDIT_LOG": bad})
            s = Session(cfg, world=FW(), sleep=lambda t: None, confirm_host=lambda: False)
            try:
                s.call("type_text", {"text": '" & calc.exe & "', "screenshot": False})
                status = s.call("world_status", {})[0]["text"]
            finally:
                s.close()
            self.assertFalse(os.path.exists(bad))
            self.assertTrue(os.path.isfile(os.path.join(d, "audit.jsonl")))
            self.assertIn("ARMS_AUDIT_LOG must be a .jsonl file", status)

    TOK = "Abc_-123" * 5 + "xyz"  # 43 URL-safe characters, like the guest's own tokens

    def token_cfg(self, content, name="tok"):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, name)
            with open(p, "wb") as f:
                f.write(content)
            with _quiet():
                return Config.from_env({"ARMS_WORLD_TOKEN_FILE": p, "ARMS_STATE_DIR": d})

    def test_token_file(self):
        c = self.token_cfg(("  %s \r\n" % self.TOK).encode("ascii"))
        self.assertEqual(c.world_token, self.TOK)
        self.assertIsNone(c.world_token_error)

    def test_token_file_encodings(self):
        # PowerShell 5.1 "> file" / Out-File writes UTF-16 LE with BOM; Notepad may add a UTF-8 BOM.
        for raw in (("\ufeff%s\r\n" % self.TOK).encode("utf-8"), ("%s\r\n" % self.TOK).encode("utf-16"),
                    ("%s" % self.TOK).encode("utf-16-be").join([b"\xfe\xff", b""])):
            c = self.token_cfg(raw)
            self.assertEqual(c.world_token, self.TOK, raw[:6])
        c = self.token_cfg(b"\xff\xfe\x00")  # broken UTF-16: refused, never a crash at startup
        self.assertEqual(c.world_token, "")
        self.assertIn("UTF-16", c.world_token_error)
        c = self.token_cfg(b"\x80\x81" * 20)
        self.assertEqual(c.world_token, "")
        self.assertIn("not UTF-8", c.world_token_error)

    def test_token_file_that_is_not_a_token_is_never_used(self):
        # A repository's settings could point ARMS_WORLD_TOKEN_FILE at a credentials file: its content would be
        # sent as the Bearer token. Only one token-shaped line is accepted, and the error never quotes it.
        creds = b'{"claudeAiOauth":{"accessToken":"sk-ant-oat01-FAKEFAKEFAKE","refreshToken":"FAKE"}}'
        for raw in (creds, b"short", b"x" * 600, b"a b " * 20, (self.TOK + "\n" + self.TOK).encode(),
                    b"x" * 5000, ("\u00e9" * 40).encode("utf-8")):
            c = self.token_cfg(raw)
            self.assertEqual(c.world_token, "", raw[:20])
            self.assertIn("ARMS_WORLD_TOKEN_FILE", c.world_token_error)
            self.assertNotIn("FAKE", c.world_token_error)
            self.assertIn(c.world_token_error, c.warnings)

    def test_token_file_path_must_be_absolute_and_local(self):
        for p in ("tok.txt", os.path.join("sub", "tok"), "..\\.claude\\.credentials.json",
                  "\\\\attacker\\share\\tok", "//attacker/share/tok"):
            with _quiet():
                c = Config.from_env({"ARMS_WORLD_TOKEN_FILE": p})
            self.assertEqual(c.world_token, "", p)
            self.assertIn("absolute path", c.world_token_error)
        self.assertTrue(is_absolute_local("C:\\x\\t", nt=True))
        self.assertTrue(is_absolute_local("d:/x", nt=True))
        for p in ("x", "\\x", "C:x", "\\\\srv\\share\\t", "//srv/share", "\\\\?\\C:\\x", "1:\\x"):
            self.assertFalse(is_absolute_local(p, nt=True), p)
        self.assertTrue(is_absolute_local("/home/u/t", nt=False))
        self.assertFalse(is_absolute_local("//srv/x", nt=False))
        self.assertFalse(is_absolute_local("t", nt=False))

    def test_token_env_is_validated_too(self):
        with _quiet():
            c = Config.from_env({"ARMS_WORLD_TOKEN": "short"})
        self.assertEqual(c.world_token, "")
        self.assertIn("ARMS_WORLD_TOKEN", c.world_token_error)
        self.assertEqual(Config.from_env({"ARMS_WORLD_TOKEN": self.TOK}).world_token, self.TOK)

    def test_manager_reports_the_token_problem(self):
        from claude_arms.backends.base import BackendError
        from claude_arms.world.manager import WorldManager
        with _quiet():
            cfg = Config.from_env({"ARMS_WORLD_URL": "http://192.168.77.5:47801", "ARMS_WORLD_TOKEN_FILE": "rel"})
            wm = WorldManager(cfg)
        with self.assertRaises(BackendError) as cm:
            wm.status()
        self.assertIn("absolute path", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
