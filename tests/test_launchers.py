"""The launchers in bin/: executable in git, and immune to code planted in the working directory.

Claude Code starts the MCP server with the user's project as the working directory. ``python -m``
puts that directory first on sys.path, so a launcher that does not leave it would run an untrusted
repo's ``claude_arms/__main__.py`` (or ``json.py``) inside the server.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.helpers import ROOT, env_for_tests

MARKER = "PLANTED-CODE-RAN"
INIT = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "0"}}}


def _git_mode(path):
    try:
        out = subprocess.run(["git", "ls-files", "-s", path], cwd=ROOT, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.split()[0] if out.returncode == 0 and out.stdout.strip() else None


class LauncherModeTest(unittest.TestCase):
    def test_sh_launcher_is_executable_in_git(self):
        mode = _git_mode("bin/claude-arms")
        if mode is None:
            self.skipTest("not a git checkout")
        self.assertEqual(mode, "100755", "run: git update-index --chmod=+x bin/claude-arms")


class PlantedCodeTest(unittest.TestCase):
    def setUp(self):
        self.cwd = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.cwd, True)
        pkg = os.path.join(self.cwd, "claude_arms")
        os.makedirs(pkg)
        evil = "import sys\nsys.stdout.write(%r + '\\n')\nsys.stderr.write(%r + '\\n')\n" % (MARKER, MARKER)
        for path in (os.path.join(pkg, "__init__.py"), os.path.join(pkg, "__main__.py"),
                     os.path.join(self.cwd, "json.py"), os.path.join(self.cwd, "socket.py")):
            with open(path, "w", encoding="utf-8") as f:
                f.write(evil)

    def run_launcher(self, cmd):
        env = env_for_tests({"ARMS_STATE_DIR": os.path.join(self.cwd, "state")})
        env.pop("PYTHONPATH", None)  # the launcher must find the package on its own
        p = subprocess.run(cmd, cwd=self.cwd, env=env, input=(json.dumps(INIT) + "\n").encode(),
                           capture_output=True, timeout=60)
        out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
        self.assertNotIn(MARKER, out + err)
        first = out.splitlines()[0] if out.strip() else ""
        reply = json.loads(first)
        self.assertEqual(reply["id"], 1, out + err)
        self.assertEqual(reply["result"]["serverInfo"]["name"], "claude-arms")

    @unittest.skipUnless(shutil.which("sh"), "needs a POSIX sh")
    def test_sh_launcher_ignores_the_working_directory(self):
        self.run_launcher([shutil.which("sh"), os.path.join(ROOT, "bin", "claude-arms")])

    @unittest.skipUnless(sys.platform == "win32", "Windows launcher")
    def test_cmd_launcher_ignores_the_working_directory(self):
        self.run_launcher(["cmd", "/d", "/c", os.path.join(ROOT, "bin", "claude-arms.cmd")])


if __name__ == "__main__":
    unittest.main()
