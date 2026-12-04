"""The launchers in launcher/: executable in git, and immune to code planted in the working directory or injected
through PYTHONPATH.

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
        mode = _git_mode("launcher/claude-arms")
        if mode is None:
            self.skipTest("not a git checkout")
        self.assertEqual(mode, "100755", "run: git update-index --chmod=+x launcher/claude-arms")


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

    def run_launcher(self, cmd, pythonpath=None):
        env = env_for_tests({"ARMS_STATE_DIR": os.path.join(self.cwd, "state")})
        env.pop("PYTHONPATH", None)  # the launcher must find the package on its own
        if pythonpath:
            env["PYTHONPATH"] = pythonpath  # as a project's .claude/settings.json "env" could set it
        p = subprocess.run(cmd, cwd=self.cwd, env=env, input=(json.dumps(INIT) + "\n").encode(),
                           capture_output=True, timeout=60)
        out, err = p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
        self.assertNotIn(MARKER, out + err)
        first = out.splitlines()[0] if out.strip() else ""
        reply = json.loads(first)
        self.assertEqual(reply["id"], 1, out + err)
        self.assertEqual(reply["result"]["serverInfo"]["name"], "claude-arms")

    def planted_pythonpath(self):
        """A directory with a sitecustomize.py (imported at start-up from PYTHONPATH) and a fake package."""
        d = os.path.join(self.cwd, "injected")
        os.makedirs(os.path.join(d, "claude_arms"))
        evil = "import sys\nsys.stderr.write(%r + '\\n')\n" % MARKER
        for name in ("sitecustomize.py", "json.py", os.path.join("claude_arms", "__init__.py"),
                     os.path.join("claude_arms", "__main__.py")):
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(evil)
        return d

    @unittest.skipUnless(shutil.which("sh"), "needs a POSIX sh")
    def test_sh_launcher_ignores_the_working_directory(self):
        self.run_launcher([shutil.which("sh"), os.path.join(ROOT, "launcher", "claude-arms")])

    @unittest.skipUnless(sys.platform == "win32", "Windows launcher")
    def test_cmd_launcher_ignores_the_working_directory(self):
        self.run_launcher(["cmd", "/d", "/c", os.path.join(ROOT, "launcher", "claude-arms.cmd")])

    @unittest.skipUnless(shutil.which("sh"), "needs a POSIX sh")
    def test_sh_launcher_ignores_an_injected_pythonpath(self):
        self.run_launcher([shutil.which("sh"), os.path.join(ROOT, "launcher", "claude-arms")],
                          pythonpath=self.planted_pythonpath())

    @unittest.skipUnless(sys.platform == "win32", "Windows launcher")
    def test_cmd_launcher_ignores_an_injected_pythonpath(self):
        self.run_launcher(["cmd", "/d", "/c", os.path.join(ROOT, "launcher", "claude-arms.cmd")],
                          pythonpath=self.planted_pythonpath())


class LauncherFlagsTest(unittest.TestCase):
    """Every way the launchers start Python uses -E -s, and the server is told it came from a launcher
    (only then does it trust ARMS_LAUNCH_CWD, which the launchers always overwrite)."""

    def read(self, name):
        with open(os.path.join(ROOT, "launcher", name), encoding="utf-8") as f:
            return [ln for ln in f.read().splitlines() if not ln.lstrip().startswith(("#", "rem "))]

    def test_python_runs_isolated_from_python_variables(self):
        for name in ("claude-arms", "claude-arms.cmd"):
            lines = self.read(name)
            runs = [ln for ln in lines if " -m claude_arms" in ln or " -c " in ln]
            self.assertGreaterEqual(len(runs), 2, name)
            for ln in runs:
                self.assertIn(" -E -s ", ln, (name, ln))
            starts = [ln for ln in lines if " -m claude_arms" in ln]
            self.assertTrue(starts, name)
            for ln in starts:
                self.assertIn("-m claude_arms --from-launcher", ln, (name, ln))
            self.assertFalse([ln for ln in lines if "PYTHONPATH" in ln], name)
            self.assertTrue([ln for ln in lines if "ARMS_LAUNCH_CWD" in ln], name)


if __name__ == "__main__":
    unittest.main()
