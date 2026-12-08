"""Showing the world a project: .wsb mapping (always read-only), refused folders, boot-script copy, secret exclusions."""

import json
import os
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET

from claude_arms.backends.base import BackendError
from claude_arms.config import Config
from claude_arms.world import project as PJ
from claude_arms.world import sandbox as SB
from claude_arms.world.manager import WorldManager

ENV = {"USERPROFILE": r"C:\Users\alice", "SystemRoot": r"C:\Windows", "ProgramFiles": r"C:\Program Files"}

# Test folders live under build/test-tmp of the checkout, not %TEMP%: the system temp folder is inside the user
# profile's AppData, which validate_project refuses (as it should).
TMP_BASE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "build", "test-tmp")


def mkdtemp():
    os.makedirs(TMP_BASE, exist_ok=True)
    return tempfile.mkdtemp(dir=TMP_BASE)


def tmpdir():
    os.makedirs(TMP_BASE, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=TMP_BASE)


def _lay(tmp, project=None, mode="snapshot"):
    return SB.SandboxLayout(python_dir=r"C:\Python313", package_dir=os.path.join(tmp, "claude_arms"),
                            boot_dir=os.path.join(tmp, "boot"), exchange_dir=os.path.join(tmp, "exchange"),
                            wsb_path=os.path.join(tmp, "x.wsb"), project_dir=project, project_mode=mode)


class WsbProjectTest(unittest.TestCase):
    def maps(self, project, mode="snapshot"):
        root = ET.fromstring(SB.build_wsb(_lay("T", project, mode)))
        return {m.findtext("SandboxFolder"): (m.findtext("HostFolder"), m.findtext("ReadOnly"))
                for m in root.iter("MappedFolder")}

    def test_project_is_mapped_read_only_in_both_modes(self):
        for mode in ("snapshot", "live"):
            m = self.maps(r"C:\code\app", mode)
            self.assertEqual(m[r"C:\project"], (r"C:\code\app", "true"))
            self.assertEqual([v[1] for v in m.values()].count("false"), 1)  # still only the exchange is writable

    def test_no_project_no_mapping(self):
        self.assertNotIn(r"C:\project", self.maps(None))

    def test_paths_with_spaces_unicode_and_ampersand(self):
        p = "C:\\code\\My App & Tools\\\u043f\u0440\u043e\u0435\u043a\u0442 \u2713 'x'"
        self.assertEqual(self.maps(p)[r"C:\project"], (p, "true"))  # round-trips through valid XML


class RefusedPathsTest(unittest.TestCase):
    def refused(self, p):
        with self.assertRaises(PJ.ProjectError, msg=p):
            PJ.validate_project(p, ENV, must_exist=False)

    def test_dangerous_paths(self):
        for p in ("C:\\", "c:/", r"C:\Users\alice", r"C:\Users\alice\\", r"C:\Users", r"C:\Windows",
                  r"C:\Windows\System32", r"C:\Program Files", r"C:\Program Files\App", r"C:\ProgramData",
                  r"C:\Users\alice\.ssh", r"C:\Users\alice\code\.aws\x", r"C:\Users\alice\.gnupg",
                  r"\\server\share\proj", ""):
            self.refused(p)

    def test_fine_paths(self):
        self.assertEqual(PJ.validate_project(r"C:\Users\alice\code\app", ENV, must_exist=False),
                         r"C:\Users\alice\code\app")
        self.assertEqual(PJ.validate_project(r"D:\proj", ENV, must_exist=False), r"D:\proj")

    def test_credential_folder_at_top_level_and_missing_folder(self):
        with tmpdir() as tmp:
            self.assertEqual(PJ.validate_project(tmp, ENV, home=r"C:\Users\nobody"), os.path.normpath(tmp))
            os.mkdir(os.path.join(tmp, ".config"))  # common in projects: fine
            PJ.validate_project(tmp, ENV, home=r"C:\Users\nobody")
            os.mkdir(os.path.join(tmp, ".ssh"))
            with self.assertRaises(PJ.ProjectError) as cm:
                PJ.validate_project(tmp, ENV, home=r"C:\Users\nobody")
            self.assertIn(".ssh", str(cm.exception))
            with self.assertRaises(PJ.ProjectError):
                PJ.validate_project(os.path.join(tmp, "nope"), ENV, home=r"C:\Users\nobody")

    def test_mode(self):
        self.assertEqual(PJ.check_mode("COPY"), "snapshot")
        self.assertEqual(PJ.check_mode(""), "snapshot")
        self.assertEqual(PJ.check_mode("ReadOnly"), "live")
        self.assertEqual(PJ.check_mode("live"), "live")
        with self.assertRaises(PJ.ProjectError):
            PJ.check_mode("rw")


class BootCopyTest(unittest.TestCase):
    def cfg(self, src):
        line = [ln for ln in src.splitlines() if ln.startswith("CFG = ")][0]
        ns = {}
        exec(line, {"json": json}, ns)
        return ns["CFG"]

    def test_copy_step_only_in_copy_mode(self):
        for mode in (None, "live"):
            self.assertNotIn("project", self.cfg(SB.build_boot_script(47801, "auto", mode)))
        src = SB.build_boot_script(47801, "auto", "snapshot")
        compile(src, "boot.py", "exec")
        p = self.cfg(src)["project"]
        self.assertEqual((p["src"], p["dst"]), (r"C:\project", r"C:\work\project"))
        self.assertEqual(p["status"], PJ.COPY_STATUS)
        self.assertIn("guest_copy(", src)
        self.assertLess(src.index("subprocess.Popen(args"), src.index("guest_copy("))  # the agent starts first

    def test_secret_files_are_not_copied(self):
        with tmpdir() as tmp:
            src, dst = os.path.join(tmp, "s"), os.path.join(tmp, "d")
            os.makedirs(os.path.join(src, "sub"))
            keep = ["app.py", "sub/main.js", "package.json", "environment.md"]
            keep.append("id_rsa.pub")  # public keys are not secret
            drop = [".env", ".env.local", "sub/server.pem", "api.key", "id_rsa", ".npmrc", ".pypirc", ".netrc"]
            for n in keep + drop:
                with open(os.path.join(src, n), "w") as f:
                    f.write("x")
            status = os.path.join(tmp, "status.json")
            self.assertEqual(PJ.guest_copy(src, dst, status), (len(keep), len(keep)))
            got = sorted(os.path.relpath(os.path.join(r, f), dst).replace("\\", "/")
                         for r, _, fs in os.walk(dst) for f in fs)
            self.assertEqual(got, sorted(keep))
            with open(status) as f:
                self.assertEqual(json.load(f), {"state": "done", "files": len(keep), "bytes": len(keep)})


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        self.tmp = mkdtemp()
        self.src = os.path.join(self.tmp, "src")
        self.dst = os.path.join(self.tmp, "dst")
        for n in ("app.py", "sub/m.js", ".env", ".env.local", "k.pem", ".git/config", ".git/HEAD",
                  "node_modules/x/i.js", ".venv/p.py", "dist/o.js", "build/b", "target/t", "__pycache__/c.pyc"):
            f = os.path.join(self.src, *n.split("/"))
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "w") as fh:
                fh.write("12345")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def listing(self):
        return sorted(os.path.relpath(os.path.join(r, f), self.dst).replace("\\", "/")
                      for r, _, fs in os.walk(self.dst) for f in fs)

    def test_default_filters(self):
        self.assertEqual(PJ.make_snapshot(self.src, self.dst), (2, 10))
        self.assertEqual(self.listing(), ["app.py", "sub/m.js"])

    def test_git_and_deps_opt_in(self):
        PJ.make_snapshot(self.src, self.dst, git=True)
        self.assertEqual(self.listing(), [".git/HEAD", ".git/config", "app.py", "sub/m.js"])
        shutil.rmtree(self.dst)
        PJ.make_snapshot(self.src, self.dst, include_deps=True)
        got = self.listing()
        for n in ("node_modules/x/i.js", ".venv/p.py", "dist/o.js", "build/b", "target/t", "__pycache__/c.pyc"):
            self.assertIn(n, got)
        self.assertNotIn(".env", got)
        self.assertNotIn(".git/HEAD", got)

    def test_size_guards_clean_up(self):
        with self.assertRaises(PJ.ProjectError) as cm:
            PJ.make_snapshot(self.src, self.dst, max_files=1)
        self.assertIn("subfolder", str(cm.exception))
        self.assertFalse(os.path.exists(self.dst))
        with self.assertRaises(PJ.ProjectError):
            PJ.make_snapshot(self.src, self.dst, max_bytes=6)
        self.assertEqual((PJ.MAX_SNAPSHOT_BYTES, PJ.MAX_SNAPSHOT_FILES), (2 * 1024 ** 3, 50000))

    def test_manager_maps_the_snapshot_not_the_real_folder_and_cleans_up(self):
        seen = {}

        def prep(lay, port, bind, mem, vgpu, project=None, project_mode="snapshot"):
            seen["project"], seen["mode"] = project, project_mode
            seen["files"] = sorted(os.listdir(project)) if project and os.path.isdir(project) else None
        state = os.path.join(self.tmp, "state")
        wm = WorldManager(Config.from_env({"ARMS_STATE_DIR": state}), launcher=lambda p: None,
                          sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        from unittest import mock
        with mock.patch.object(SB, "prepare", prep):
            wm.start(timeout=0.1, poll=0.05, project=self.src)
            self.assertNotEqual(seen["project"], PJ.validate_project(self.src))
            self.assertEqual(seen["project"], wm._snapshot_dir)
            self.assertEqual(seen["files"], ["app.py", "sub"])
            self.assertIn("snapshot", wm._summary("starting")["snapshot"])
            wm.stop()
            self.assertFalse(os.path.exists(wm._snapshot_dir))  # cleaned up on world_stop
            wm.start(timeout=0.1, poll=0.05, project=self.src, project_mode="live")
            self.assertEqual((seen["project"], seen["mode"]), (PJ.validate_project(self.src), "live"))
            self.assertIn("warning", wm._summary("starting"))
            self.assertFalse(os.path.exists(wm._snapshot_dir))


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = mkdtemp()
        self.proj = os.path.join(self.tmp, "my proj")
        os.mkdir(self.proj)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def wm(self, env=None):
        e = {"ARMS_STATE_DIR": self.tmp}
        e.update(env or {})
        return WorldManager(Config.from_env(e), launcher=lambda p: None, sandbox_exe=lambda: "x",
                            sandbox_procs=lambda: [])

    def test_status_shows_project_and_mode(self):
        wm = self.wm()
        wm._project, wm._project_mode = self.proj, "snapshot"
        s = wm._summary("running")["project"]
        self.assertIn(self.proj, s)
        self.assertIn(r"C:\work\project", s)
        self.assertIn(".env", s)
        self.assertNotIn("warning", wm._summary("running"))
        wm._project_mode = "live"
        self.assertIn("nothing can be written back", wm._summary("running")["project"])
        self.assertIn("secrets under other names", wm._summary("running")["warning"])

    def test_container_status_reports_mount(self):
        wm = self.wm({"ARMS_WORLD_URL": "http://172.17.0.2:47801"})
        yes = wm._summary("running", {"project_mount": True})["project_mount"]
        no = wm._summary("running", {"project_mount": False})["project_mount"]
        self.assertIn("exists", yes)
        self.assertIn("does not exist", no)
        self.assertIn(":/project:ro", no)

    def test_start_refuses_bad_project_before_launching(self):
        launched = []
        wm = WorldManager(Config.from_env({"ARMS_STATE_DIR": self.tmp}), launcher=launched.append,
                          sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        for bad, mode in ((os.path.abspath(os.sep), "copy"), (self.proj, "rw")):
            with self.assertRaises(BackendError):
                wm.start(timeout=1, poll=0.01, project=bad, project_mode=mode)
        self.assertEqual(launched, [])

    def test_env_default_and_doctor(self):
        cfg = Config.from_env({"ARMS_WORLD_PROJECT": self.proj, "ARMS_WORLD_PROJECT_MODE": "snapshot"})
        self.assertEqual((cfg.world_project, cfg.world_project_mode), (self.proj, "snapshot"))
        from claude_arms import doctor
        rows = doctor.run_checks({"ARMS_STATE_DIR": os.path.join(self.tmp, "state"), "ARMS_WORLD_PROJECT": self.proj,
                                  "ARMS_WORLD_PROJECT_MODE": "snapshot"}, sandbox_exe=lambda: "x",
                                 docker=lambda: (None, ""))
        row = [r for r in rows if r[1] == "World project"][0]
        self.assertEqual(row[0], "ok")
        self.assertIn(r"C:\work\project", row[2])
        rows = doctor.run_checks({"ARMS_STATE_DIR": self.tmp, "ARMS_WORLD_PROJECT": "C:\\"},
                                 sandbox_exe=lambda: "x", docker=lambda: (None, ""))
        self.assertEqual([r for r in rows if r[1] == "World project"][0][0], "fail")


if __name__ == "__main__":
    unittest.main()
