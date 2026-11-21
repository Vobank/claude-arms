"""The guest must never power off the real host: OS shutdown happens only inside Windows Sandbox.

Regression: test_world starts a fake guest on the host with --allow-os-shutdown, and world_stop
asks it to shut the OS down. Before the guard this ran `shutdown /s /t 0` and powered the PC off.
"""

import logging
import unittest
from unittest import mock

from claude_arms.backends.fake import FakeBackend
from claude_arms.guest import server as G


class ShutdownGuardTest(unittest.TestCase):
    def setUp(self):
        logging.getLogger("claude_arms.guest").setLevel(logging.CRITICAL)
        self.guest = G.Guest(FakeBackend(), "t" * 32, allow_os_shutdown=True)
        self.guest.server = None
        sleep = mock.patch.object(G.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def run_shutdown(self, username):
        with mock.patch.dict(G.os.environ, {"USERNAME": username}), \
             mock.patch.object(G.subprocess, "Popen") as popen:
            self.guest.shutdown_soon(True)
        return popen

    def test_host_is_never_shut_down(self):
        for user in ("fromo", "Administrator", "", "WDAGUtilityAccountX"):
            self.assertFalse(self.run_shutdown(user).called, user)

    def test_sandbox_still_shuts_down(self):
        popen = self.run_shutdown("WDAGUtilityAccount")
        popen.assert_called_once()
        self.assertEqual(popen.call_args[0][0][:2], ["shutdown", "/s"])

    def test_agent_only_stop_never_touches_os(self):
        with mock.patch.dict(G.os.environ, {"USERNAME": "WDAGUtilityAccount"}), \
             mock.patch.object(G.subprocess, "Popen") as popen:
            self.guest.shutdown_soon(False)
        self.assertFalse(popen.called)


if __name__ == "__main__":
    unittest.main()
