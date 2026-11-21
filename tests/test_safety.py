import json
import os
import tempfile
import unittest

from claude_arms import safety as S
from claude_arms.config import Config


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
    ]
    BENIGN = [
        "Hello, world!", "Привет, как дела?", "git commit -m 'fix the build'",
        "https://github.com/Vobank/claude-arms/blob/main/README.md",
        "da39a3ee5e6b4b0d3255bfef95601890afd80709",  # SHA-1 (hex, low entropy class mix)
        "C:\\Users\\me\\Documents\\report-2026-final-version.docx", "The password field is empty",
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


class Probe(S.HostProbe):
    def __init__(self):
        self.pos = (500, 500)
        self.tick = 1
        self.down = set()

    def cursor_pos(self):
        return self.pos

    def last_input_tick(self):
        return self.tick

    def key_down(self, vk):
        return vk in self.down


class HostGuardTest(unittest.TestCase):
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

    def test_negative_coordinates_are_not_the_corner(self):
        p = Probe()
        g = S.HostGuard(p)
        p.pos = (-1, -1)  # a monitor left/above the primary one
        g.before_action()
        self.assertIsNone(g.tripped)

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
            a.write({"tool": "x"})
            self.assertIsNotNone(a.broken)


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
        c = Config.from_env({"ARMS_ALLOW_HOST": "yes", "ARMS_TARGET": "HOST", "ARMS_MAX_SIDE": "99999",
                             "ARMS_RATE_LIMIT": "abc", "ARMS_STATE_DIR": "X"})
        self.assertTrue(c.allow_host)
        self.assertEqual(c.target, "host")
        self.assertEqual(c.max_side, 4096)
        self.assertEqual(c.rate_per_minute, 120)
        self.assertEqual(c.audit_log, os.path.join("X", "audit.jsonl"))
        self.assertEqual(Config.from_env({"ARMS_TARGET": "moon"}).target, "world")

    def test_token_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "tok")
            with open(p, "w") as f:
                f.write("  secret-token-value \n")
            self.assertEqual(Config.from_env({"ARMS_WORLD_TOKEN_FILE": p}).world_token, "secret-token-value")


if __name__ == "__main__":
    unittest.main()
