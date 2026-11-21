"""The guest must never power off the real host: OS shutdown happens only inside Windows Sandbox.

Regression: test_world starts a fake guest on the host with --allow-os-shutdown, and world_stop
asks it to shut the OS down. Before the guard this ran `shutdown /s /t 0` and powered the PC off
(three times on 2026-11-21). The guard needs all of: a real (non-fake) backend, USERNAME and the
process token's account both equal to WDAGUtilityAccount.
"""

import logging
import ntpath
import types
import unittest
from unittest import mock

from claude_arms.backends.fake import FakeBackend
from claude_arms.guest import server as G

SANDBOX = "WDAGUtilityAccount"


class ShutdownGuardTest(unittest.TestCase):
    def setUp(self):
        logging.getLogger("claude_arms.guest").setLevel(logging.CRITICAL)
        sleep = mock.patch.object(G.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def guest(self, backend):
        g = G.Guest(backend, "t" * 32, allow_os_shutdown=True)
        g.server = None
        return g

    def run_shutdown(self, env_user, token_user, backend=None, os_shutdown=True):
        g = self.guest(backend or types.SimpleNamespace(name="win32"))
        with mock.patch.dict(G.os.environ, {"USERNAME": env_user}), \
             mock.patch.object(G, "_process_account", return_value=token_user), \
             mock.patch.object(G.subprocess, "Popen") as popen:
            g.shutdown_soon(os_shutdown)
        return popen

    def test_host_is_never_shut_down(self):
        for user in ("fromo", "Administrator", "", "WDAGUtilityAccountX"):
            self.assertFalse(self.run_shutdown(user, user).called, user)

    def test_spoofed_environment_is_not_enough(self):
        self.assertFalse(self.run_shutdown(SANDBOX, "fromo").called)
        self.assertFalse(self.run_shutdown("fromo", SANDBOX).called)
        self.assertFalse(self.run_shutdown(SANDBOX, "").called)   # token unreadable: refuse

    def test_fake_backend_never_shuts_down_even_in_a_sandbox(self):
        self.assertFalse(self.run_shutdown(SANDBOX, SANDBOX, backend=FakeBackend()).called)

    def test_sandbox_still_shuts_down(self):
        popen = self.run_shutdown(SANDBOX, SANDBOX)
        popen.assert_called_once()
        args = popen.call_args[0][0]
        self.assertTrue(args[0].lower().endswith(ntpath.join("system32", "shutdown.exe")), args[0])
        self.assertTrue(ntpath.isabs(args[0]))
        self.assertEqual(args[1:3], ["/s", "/t"])

    def test_agent_only_stop_never_touches_os(self):
        self.assertFalse(self.run_shutdown(SANDBOX, SANDBOX, os_shutdown=False).called)

    def test_this_machine_is_not_a_sandbox(self):
        # The real check, unpatched, on whatever machine runs the tests.
        self.assertFalse(G.running_in_windows_sandbox())


if __name__ == "__main__":
    unittest.main()
