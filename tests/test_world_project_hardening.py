"""Project sharing hardening: resolved paths, stale snapshots, credential folders, links, new excludes."""

import json
import os
import re
import stat
import subprocess
import tempfile
import unittest
from unittest import mock

from claude_arms.backends.base import BackendError
from claude_arms.config import Config
from claude_arms.world import project as PJ
from claude_arms.world import sandbox as SB
from claude_arms.world.manager import WorldManager

ENV = {"USERPROFILE": "C:\\Users\\alice", "SystemRoot": "C:\\Windows", "ProgramFiles": "C:\\Program Files"}
NOBODY = "C:\\Users\\nobody"

# Test folders live under build/test-tmp of the checkout, not %TEMP%: the system temp folder is inside the user
# profile's AppData, which validate_project refuses (as it should).
TMP_BASE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "build", "test-tmp")


def mkdtemp():
    os.makedirs(TMP_BASE, exist_ok=True)
    return tempfile.mkdtemp(dir=TMP_BASE)


def tmpdir():
    os.makedirs(TMP_BASE, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=TMP_BASE)


class ResolvedPathTest(unittest.TestCase):
    def test_trailing_dots_and_spaces(self):
        for p in ("C:\\Users\\alice.", "C:\\Users\\alice. .", "C:\\Windows.", "C:\\Windows\\System32 ",
                  "C:\\Users\\alice\\code\\.ssh.", "C:\\Program Files."):
            with self.assertRaises(PJ.ProjectError, msg=p):
                PJ.validate_project(p, ENV, must_exist=False)

    @unittest.skipUnless(os.name == "nt" and os.path.isdir("C:\\Program Files"), "needs Windows 8.3 names")
    def test_short_name_is_expanded(self):
        import ctypes
        buf = ctypes.create_unicode_buffer(300)
        if not ctypes.windll.kernel32.GetShortPathNameW("C:\\Program Files", buf, 300) or "~" not in buf.value:
            self.skipTest("8.3 names are disabled")
        with self.assertRaises(PJ.ProjectError):
            PJ.validate_project(buf.value, ENV)

    @unittest.skipUnless(os.name == "nt", "mklink /J is Windows")
    def test_junction_is_resolved(self):
        with tmpdir() as tmp:
            home = os.path.join(tmp, "home")
            os.makedirs(os.path.join(home, "code"))
            link = os.path.join(tmp, "innocent")
            r = subprocess.run(["cmd", "/c", "mklink", "/J", link, home], capture_output=True)
            if r.returncode:
                self.skipTest("mklink unavailable")
            try:
                with self.assertRaises(PJ.ProjectError):
                    PJ.validate_project(link, ENV, home=home)  # the junction IS the profile
                ok = PJ.validate_project(os.path.join(link, "code"), ENV, home=os.path.join(tmp, "other"))
                self.assertEqual(os.path.normcase(ok), os.path.normcase(os.path.realpath(os.path.join(home, "code"))))
                with self.assertRaises(PJ.ProjectError):  # an intermediate junction pointing into the profile's .ssh
                    os.makedirs(os.path.join(home, ".ssh", "p"))
                    PJ.validate_project(os.path.join(link, ".ssh", "p"), ENV, home=os.path.join(tmp, "other"))
            finally:
                os.rmdir(link)  # removes the junction only

    def test_state_folder_overlap(self):
        with tmpdir() as tmp:
            state = os.path.join(tmp, "state")
            inner = os.path.join(state, "world", "snapshot")
            os.makedirs(inner)
            for p in (state, inner, tmp):
                with self.assertRaises(PJ.ProjectError, msg=p):
                    PJ.validate_project(p, ENV, home=NOBODY, forbidden=[state])
            other = os.path.join(tmp, "app")
            os.mkdir(other)
            PJ.validate_project(other, ENV, home=NOBODY, forbidden=[state])


class SnapshotHardeningTest(unittest.TestCase):
    def setUp(self):
        self.tmp = mkdtemp()
        self.src = os.path.join(self.tmp, "src")
        self.dst = os.path.join(self.tmp, "dst")

    def tearDown(self):
        PJ.rmtree_force(self.tmp)

    def put(self, name, text="x"):
        f = os.path.join(self.src, *name.split("/"))
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "w") as fh:
            fh.write(text)

    def listing(self):
        return sorted(os.path.relpath(os.path.join(r, f), self.dst).replace(os.sep, "/")
                      for r, _, fs in os.walk(self.dst) for f in fs)

    def test_stale_read_only_snapshot_is_replaced(self):
        self.put("app.py")
        os.makedirs(os.path.join(self.dst, ".git", "objects"))
        old = os.path.join(self.dst, ".git", "objects", "pack")
        with open(old, "w") as f:
            f.write("old")
        os.chmod(old, stat.S_IREAD)
        PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), ["app.py"])
        os.chmod(os.path.join(self.src, "app.py"), stat.S_IREAD)  # a read-only source file copies fine too
        PJ.make_snapshot(self.src, self.dst)
        os.chmod(os.path.join(self.dst, "app.py"), stat.S_IREAD)
        PJ.rmtree_force(self.dst)
        self.assertFalse(os.path.exists(self.dst))

    def test_credential_dirs_at_every_depth_and_secret_named_dirs(self):
        for n in ("app.py", "a/b/.ssh/id", "x/.aws/credentials", "y/.gnupg/k", "z/.azure/t", ".kube/config",
                  "w/.docker/config.json", ".config/gcloud/creds.db", ".config/ok.txt", ".env/inner.txt",
                  "keys.pem/inner", "a/b/ok.txt"):
            self.put(n)
        PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), ["a/b/ok.txt", "app.py"])  # .config: the whole folder, at any depth

    def test_new_default_excludes(self):
        names = ["a.pfx", "a.p12", "db.kdbx", "k.ppk", ".git-credentials", "credentials.json",
                 "service-account-prod.json", ".htpasswd", "x.tfstate", "prod.tfvars", "Terraform.TFVARS", "keep.json"]
        for n in names:
            self.put(n)
        PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), ["keep.json"])

    def test_git_config_credentials_are_stripped(self):
        self.put(".git/config", '[remote "origin"]\n\turl = https://me:tok3n@github.com/a/b.git\n'
                                '[remote "o2"]\n\turl = git@github.com:a/b.git\n')
        self.put(".git/HEAD", "ref")
        PJ.make_snapshot(self.src, self.dst, git=True)
        with open(os.path.join(self.dst, ".git", "config")) as f:
            c = f.read()
        self.assertNotIn("tok3n", c)
        self.assertIn("https://github.com/a/b.git", c)
        self.assertIn("url = github.com:a/b.git", c)  # ANY userinfo goes, the scp-like "git@" too
        self.assertIn(".git/HEAD", self.listing())

    def test_git_config_scrub_covers_submodules_and_is_byte_safe(self):
        raw = (b'[remote "origin"]\n\turl = https://tok3n@host/x.git\n\tpushurl = ftp://u:pw@h/p\n'
               b'[remote "b"]\n\turl = ssh://git@h/x\n\tfetch = +refs/heads/*:refs/remotes/b/*\xe9\n'
               b"[user]\n\tname = \xff\xfe caf\xe9\n")  # not UTF-8
        for n in (".git/config", ".git/modules/sub/config", ".git/modules/a/b/config"):
            f = os.path.join(self.src, *n.split("/"))
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "wb") as fh:
                fh.write(raw)
        PJ.make_snapshot(self.src, self.dst, git=True)
        for n in (".git/config", ".git/modules/sub/config", ".git/modules/a/b/config"):
            with open(os.path.join(self.dst, *n.split("/")), "rb") as fh:
                c = fh.read()
            self.assertNotIn(b"tok3n", c)
            self.assertNotIn(b"pw@", c)
            self.assertIn(b"url = https://host/x.git", c)
            self.assertNotIn(b"pushurl", c)  # not on the allowlist
            self.assertIn(b"url = ssh://h/x", c)
            self.assertIn(b"fetch = +refs/heads/*:refs/remotes/b/*\xe9", c)  # bytes pass through unchanged
            self.assertNotIn(b"[user]", c)

    def test_git_files_do_not_count_against_the_project_cap(self):
        self.put("a.txt")
        self.put("b.txt")
        for i in range(5):
            self.put(".git/objects/o%d" % i)
        self.assertEqual(PJ.make_snapshot(self.src, self.dst, git=True, max_files=2)[0], 2)  # the .git files are counted apart
        with self.assertRaises(PJ.ProjectError):
            PJ.make_snapshot(self.src, self.dst, git=True, max_files=1)
        with mock.patch.object(PJ, "MAX_GIT_FILES", 3):
            with self.assertRaises(PJ.ProjectError):
                PJ.make_snapshot(self.src, self.dst, git=True, max_files=100)

    def test_files_are_opened_without_following_links(self):
        self.put("a.txt")
        self.put("b.txt")
        calls = []
        real = SB.open_plain_file

        def fake(path):
            calls.append(os.path.basename(path))
            if path.endswith("a.txt"):
                raise OSError("refusing a link or a non-regular file: " + path)  # swapped for a link after the check
            return real(path)
        with mock.patch.object(SB, "open_plain_file", fake):
            self.assertEqual(PJ.make_snapshot(self.src, self.dst)[0], 1)
        self.assertEqual(sorted(calls), ["a.txt", "b.txt"])
        self.assertEqual(self.listing(), ["b.txt"])

    def _wm(self):
        return WorldManager(Config.from_env({"ARMS_STATE_DIR": os.path.join(self.tmp, "state")}),
                            launcher=lambda p: None, sandbox_exe=lambda: "x", sandbox_procs=lambda: [])

    def test_snapshot_oserror_is_a_clear_error(self):
        self.put("a.txt")
        with mock.patch.object(PJ, "make_snapshot", side_effect=PermissionError("denied")):
            with self.assertRaises(BackendError) as cm:
                self._wm().start(timeout=0.1, poll=0.05, project=self.src)
        self.assertIn("snapshot", str(cm.exception))
        self.assertIn("denied", str(cm.exception))

    def test_manager_refuses_the_state_folder(self):
        state = os.path.join(self.tmp, "state")
        os.makedirs(os.path.join(state, "world"))
        wm = self._wm()
        for p in (state, os.path.join(state, "world"), self.tmp):
            with self.assertRaises(BackendError, msg=p):
                wm.start(timeout=0.1, poll=0.05, project=p)


REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOKEN_RE = re.compile(rb"TOK\d+")


class ReviewFindingsTest(unittest.TestCase):
    """Regression tests for the second review of project sharing (one or more per finding)."""

    def setUp(self):
        self.tmp = mkdtemp()
        self.src = os.path.join(self.tmp, "src")
        self.dst = os.path.join(self.tmp, "dst")

    def tearDown(self):
        PJ.rmtree_force(self.tmp)

    def put(self, name, data=b"x"):
        f = os.path.join(self.src, *name.split("/"))
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode())
        return f

    def listing(self):
        return sorted(os.path.relpath(os.path.join(r, f), self.dst).replace(os.sep, "/")
                      for r, _, fs in os.walk(self.dst) for f in fs)

    def read(self, rel):
        with open(os.path.join(self.dst, *rel.split("/")), "rb") as f:
            return f.read()

    # [MED] nested .git (not only the top-level one) is git: excluded, or scrubbed and counted under the .git cap
    def test_nested_git_dirs_are_git_at_any_depth(self):
        self.put("app.py")
        self.put("vendor/lib/x.c")
        self.put("vendor/lib/.git/config", '[remote "origin"]\n\turl = https://user:TOK1@github.com/a/b\n')
        self.put("vendor/lib/.git/objects/ab/cdef")
        self.put("deep/er/sub/.git", "gitdir: ../../../.git/modules/sub\n")  # a submodule's pointer FILE
        r = PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), ["app.py", "vendor/lib/x.c"])
        self.assertEqual(r[0], 2)
        r = PJ.make_snapshot(self.src, self.dst, git=True, max_files=3)  # .git files do not count as project files
        self.assertEqual((r[0], r.git_files), (3, 2))
        self.assertNotRegex(self.read("vendor/lib/.git/config"), TOKEN_RE)
        self.assertIn(b"url = https://github.com/a/b", self.read("vendor/lib/.git/config"))
        with mock.patch.object(PJ, "MAX_GIT_FILES", 1):
            with self.assertRaises(PJ.ProjectError) as cm:
                PJ.make_snapshot(self.src, self.dst, git=True)
        self.assertIn(".git", str(cm.exception))  # [NIT] the .git cap names itself, not "over 50000 files"
        self.assertIn("over 1 files", str(cm.exception))
        self.assertFalse(os.path.exists(self.dst))

    # [MED] allowlist rewrite of every git config file
    def test_git_config_allowlist_drops_every_credential_form(self):
        cfg = (b'[core]\n\trepositoryformatversion = 1\n\tsshCommand = ssh -i ~/.ssh/TOK0\n\thooksPath = h\n'
               b'\tfsmonitor = x\n\tbare = false\n[extensions]\n\tobjectFormat = sha256\n'
               b'[remote "origin"]\n\turl = "https://user:TOK1@github.com/a/b"\n'
               b'\tfetch = +refs/heads/*:refs/remotes/origin/*\n\tpushurl = https://u:TOK2@h/p\n'
               b'[http]\n\textraheader = AUTHORIZATION: basic TOK3\n'
               b'[http "https://github.com/"]\n\textraHeader = AUTHORIZATION: bearer TOK4\n'
               b'[url "https://x-access-token:TOK5@github.com/"]\n\tinsteadOf = https://github.com/\n'
               b'[remote "https://TOK6@host/x"]\n\turl = git+https://TOK7@host/y?access_token=TOK8\n'
               b'[submodule "lib"]\n\turl = git+ssh://u:TOK9@h/x ; comment\n\tpath = vendor/lib\n'
               b'\tupdate = !curl TOK10\n'
               b'[branch "main"]\n\tremote = https://TOK11@h/z\n\tmerge = refs/heads/main\n'
               b'[credential]\n\thelper = store TOK12\n[includeIf "gitdir:~/TOK13"]\n\tpath = ~/.TOK14\n'
               b'[include]\n\tpath = TOK15\n[user]\n\temail = TOK16@x\n[lfs]\n\turl = https://u:TOK17@lfs/x\n'
               b'[core] editor = TOK18\n[remote "o2"]\n\turl = "unterminated TOK19\n'
               b'[remote "o3"] url = https://TOK20@h/x \\\n  TOK21-continued\n'
               b'garbage TOK22 = 1\n\turl\n[broken "x\n\turl = https://TOK23@h\n[remote.Old]\n\turl = file://u:TOK24@h/x\n')
        self.put(".git/config", cfg)
        self.put(".git/modules/lib/config", cfg)
        self.put(".git/worktrees/w/config.worktree", cfg)
        self.put(".git/refs/heads/config", b"0123456789abcdef0123456789abcdef01234567\n")  # a branch named config
        self.put(".git/hooks/post-checkout", b"#!/bin/sh\necho TOK25\n")
        self.put(".git/modules/lib/HEAD", b"ref: refs/heads/main\n")  # a submodule's git dir: HEAD + objects
        self.put(".git/modules/lib/objects/info/packs", b"")
        self.put(".git/modules/lib/hooks/pre-commit", b"x")
        self.put(".git/refs/heads/hooks/feature", b"0123456789abcdef0123456789abcdef01234567\n")  # branch hooks/feature
        PJ.make_snapshot(self.src, self.dst, git=True)
        for rel in (".git/config", ".git/modules/lib/config", ".git/worktrees/w/config.worktree"):
            c = self.read(rel)
            self.assertEqual(TOKEN_RE.findall(c), [], rel)
            for keep in (b"repositoryformatversion = 1", b"bare = false", b"[extensions]", b"objectformat = sha256",
                         b'[remote "origin"]', b"url = https://github.com/a/b",
                         b"fetch = +refs/heads/*:refs/remotes/origin/*", b'[remote "https://host/x"]',
                         b"url = git+https://host/y", b'[submodule "lib"]', b"url = git+ssh://h/x",
                         b"path = vendor/lib", b'[branch "main"]', b"remote = https://h/z",
                         b"merge = refs/heads/main", b'[remote "old"]', b"url = file://h/x"):
                self.assertIn(keep, c, (rel, keep))
            for gone in (b"[http", b"[url", b"[credential", b"[include", b"[user", b"[lfs", b"pushurl",
                         b"sshcommand", b"hookspath", b"fsmonitor", b"update", b"editor", b"insteadof"):
                self.assertNotIn(gone, c.lower(), (rel, gone))
        self.assertEqual(self.read(".git/refs/heads/config"), b"0123456789abcdef0123456789abcdef01234567\n")
        got = self.listing()
        self.assertFalse([x for x in got if x.startswith((".git/hooks/", ".git/modules/lib/hooks/"))])
        self.assertIn(".git/refs/heads/hooks/feature", got)  # a branch called hooks is not a hooks folder

    def test_strip_userinfo(self):
        for url, want in (("https://u:p@h/x", "https://h/x"), ("git+https://TOK@host/x", "git+https://host/x"),
                          ("ssh://git@h:22/x", "ssh://h:22/x"), ("https://h/x?token=T#f", "https://h/x"),
                          ("u:p@host:path/x", "host:path/x"), ("git@github.com:a/b.git", "github.com:a/b.git"),
                          ("C:\\repos\\a@b", "C:\\repos\\a@b"), ("../x", "../x"), ("https://[::1]/x", "https://[::1]/x")):
            self.assertEqual(PJ.strip_userinfo(url), want, url)

    def test_git_config_rewrite_is_linear(self):
        import time
        nasty = b"[remote \"" + b"\\" * 50000 + b"\n" + b"\turl = " + b'"' * 50000 + b"\n" + b"a" * 50000 + b"\n"
        t = time.monotonic()
        PJ.rewrite_git_config(nasty * 3)
        self.assertLess(time.monotonic() - t, 5.0)

    # [MED] the missing secret siblings
    def test_more_secret_names(self):
        drop = ["id_ed25519", "id_ecdsa", "id_dsa", "id_ed25519_sk", "ID_RSA", "terraform.tfstate.backup",
                "x.tfstate.1700000000.backup", "prod.env", "STAGING.ENV", ".envrc", "AuthKey_ABC123.p8", "k.p8",
                "release.jks", "app.keystore", "key.properties", ".yarnrc.yml", ".pgpass", ".vault-token",
                "kubeconfig", "prod.kubeconfig", "vpn.ovpn", ".netrc", "_netrc", ".npmrc", ".pypirc", "a.ppk",
                "db.kdbx", ".git-credentials", "vars.tfvars.json", "Login Data", "Cookies", "credentials"]
        keep = ["id_ed25519.pub", "id_rsa.pub", "app.py", "environment.md", "identity.py", "keyboard.c",
                "readme.envelope"]
        for n in drop + keep:
            self.put("sub/" + n)
        self.put(".docker/config.json")
        r = PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), sorted("sub/" + n for n in keep))
        self.assertEqual(r.skipped["secret"], len(drop) + 1)
        self.assertIn("%d secret files/folders" % (len(drop) + 1), r.note())  # [NIT] counts in the note

    def test_docs_and_tool_text_list_exactly_the_secret_patterns(self):
        from claude_arms import tools
        desc = [t for t in tools.TOOLS if t["name"] == "world_start"][0]["description"]
        for pat in PJ.SECRET_PATTERNS:
            self.assertIn(pat, desc)
        for doc in ("docs/guide.md", "docs/guide.ru.md", "SECURITY.md", "CHANGELOG.md"):
            with open(os.path.join(REPO, doc), encoding="utf-8") as f:
                text = f.read()
            for pat in PJ.SECRET_PATTERNS + PJ.CREDENTIAL_DIRS + PJ.CREDENTIAL_STORES + PJ.TOP_LEVEL_STORES + (
                    "promisor", "partialclonefilter", "FETCH_HEAD"):
                self.assertIn("`%s`" % pat, text, (doc, pat))
            self.assertNotIn("`.env*`", text, doc)  # the old shorthand hid .envrc / prod.env

    # [MED] size checked before opening, copied in bounded chunks, growth caught
    def test_size_is_checked_before_reading_and_copy_is_chunked(self):
        big = self.put("big.bin")
        with open(big, "r+b") as f:
            f.truncate(50 * 1024 * 1024)  # sparse where the file system allows
        opened = []
        real = SB.open_plain_file

        def spy(p):
            opened.append(os.path.basename(p))
            return real(p)
        with mock.patch.object(SB, "open_plain_file", spy):
            with self.assertRaises(PJ.ProjectError) as cm:
                PJ.make_snapshot(self.src, self.dst, max_bytes=10 * 1024 * 1024)
        self.assertEqual(opened, [])  # refused from lstat alone
        self.assertIn("over 10 MB", str(cm.exception))
        self.assertFalse(os.path.exists(self.dst))

        sizes = []

        class Proxy:
            def __init__(self, f, grow):
                self.f, self.grow = f, grow

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.f.close()

            def fileno(self):
                return self.f.fileno()

            def read(self, n=-1):
                sizes.append(n)
                if self.grow:
                    self.grow = False
                    with open(big, "ab") as g:  # the file grows while it is being copied
                        g.write(b"y" * (4 * 1024 * 1024))
                return self.f.read(n)
        with open(big, "r+b") as f:
            f.truncate(3 * 1024 * 1024)
        with mock.patch.object(SB, "open_plain_file", lambda p: Proxy(real(p), False)):
            self.assertEqual(PJ.make_snapshot(self.src, self.dst)[1], 3 * 1024 * 1024)
        self.assertTrue(sizes and max(sizes) <= PJ.COPY_CHUNK and -1 not in sizes)
        with mock.patch.object(SB, "open_plain_file", lambda p: Proxy(real(p), True)):
            with self.assertRaises(PJ.ProjectError) as cm:
                PJ.make_snapshot(self.src, self.dst, max_bytes=5 * 1024 * 1024)
        self.assertIn("over 5 MB", str(cm.exception))
        self.assertFalse(os.path.exists(self.dst))

    def test_size_message_formats(self):
        self.put("a.txt", b"1234567")
        for cap, want in ((6, "over 6 bytes"), (3 * 1024, None), (1536 * 1024, None)):
            if want:
                with self.assertRaises(PJ.ProjectError) as cm:
                    PJ.make_snapshot(self.src, self.dst, max_bytes=cap)
                self.assertIn(want, str(cm.exception))
                self.assertNotIn("0 GB", str(cm.exception))
        self.assertEqual([PJ.human_bytes(n) for n in (6, 2048, 1536 * 1024, 2 << 30)],
                         ["6 bytes", "2 KB", "1.5 MB", "2 GB"])

    # [LOW] names compared case-insensitively everywhere
    def test_names_are_casefolded(self):
        self.put("app.py")
        for n in ("other/.GIT/config", ".Git/HEAD", "a/.SSH/id", "NODE_MODULES/x.js", "b/.Config/gh/hosts.yml",
                  "SERVER.PEM", ".ENV.Local"):
            self.put(n)
        PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), ["app.py"])

    # [LOW] credential folder names at any depth (.config whole, .gcloud, .password-store, credential stores)
    def test_credential_folder_names_at_any_depth(self):
        self.put("app.py")
        for n in ("a/.config/gh/hosts.yml", "b/c/.config/rclone/rclone.conf", "d/.gcloud/x", "e/.password-store/p.gpg",
                  "h/Keychains/k", "i/Login Data/x", "Vault/k", "Credentials/k"):
            self.put(n)
        for n in ("src/credentials/k.py", "src/cookies/c.js", "lib/Vault/v.py", "x/credential/y.py"):
            self.put(n)  # ordinary source folders below the top level are kept (second review)
        r = PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), ["app.py", "lib/Vault/v.py", "src/cookies/c.js", "src/credentials/k.py",
                                          "x/credential/y.py"])
        self.assertEqual(r.skipped["secret"], 8)

    # [LOW] AppData, Public and profile roots of any user are refused
    def test_profile_private_folders_are_refused(self):
        env = dict(ENV, APPDATA="D:\\roam", LOCALAPPDATA="D:\\local", PUBLIC="C:\\Users\\Public")
        for p in ("C:\\Users\\alice\\AppData", "C:\\Users\\alice\\AppData\\Local\\Google\\Chrome",
                  "C:\\Users\\bob\\AppData\\Roaming\\x", "C:\\Users\\Public", "C:\\Users\\Public\\Documents\\x",
                  "C:\\Users\\bob", "C:\\Users\\alice\\Library\\x", "C:\\Users\\alice\\.config\\x",
                  "C:\\Users\\alice\\.ssh", "D:\\roam\\app", "D:\\local", "C:\\Users\\Default\\x", "D:\\"):
            with self.assertRaises(PJ.ProjectError, msg=p):
                PJ.validate_project(p, env, must_exist=False)
        for p in ("C:\\Users\\alice\\code\\app", "C:\\Users\\bob\\src\\x", "D:\\work\\app"):
            PJ.validate_project(p, env, must_exist=False)

    # [LOW] hard links are skipped and counted
    def test_hard_links_are_skipped(self):
        a = self.put("a.txt", b"secret-ish")
        try:
            os.link(a, os.path.join(self.src, "b.txt"))
        except (OSError, AttributeError):
            self.skipTest("no hard links here")
        self.put("c.txt")
        r = PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), ["c.txt"])
        self.assertEqual(r.skipped["hardlinks"], 2)
        self.assertIn("2 hard-linked files", r.note())
        st = os.lstat(a)
        with mock.patch.object(PJ.os, "lstat", lambda p: _NoLinks(st) if p == a else os.stat(p, follow_symlinks=False)):
            r = PJ.make_snapshot(self.src, self.dst)  # no st_nlink from lstat (old Python): fstat catches it
        self.assertNotIn("a.txt", self.listing())
        self.assertGreaterEqual(r.skipped["hardlinks"], 1)

    # [LOW] the boot script starts the agent first; world_start waits for the copy within its timeout
    def test_guest_copy_reports_progress(self):
        for i in range(5):
            self.put("d/f%d.txt" % i, b"12")
        self.put("x.pem")
        status = os.path.join(self.tmp, "st.json")
        seen = []
        real_replace = os.replace

        def rec(a, b):
            real_replace(a, b)
            with open(b) as f:
                seen.append(json.load(f))
        with mock.patch.object(PJ.os, "replace", rec):
            self.assertEqual(PJ.guest_copy(self.src, self.dst, status, every=0), (5, 10))
        self.assertEqual(seen[0]["state"], "copying")
        self.assertEqual(seen[-1], {"state": "done", "files": 5, "bytes": 10})
        self.assertNotIn("x.pem", self.listing())
        bad = os.path.join(self.tmp, "nowhere", "x")
        PJ.guest_copy(self.src, os.path.join(self.put("blocker"), "x"), bad)  # cannot create dst: reported, no raise

    def test_world_start_waits_for_the_copy_and_reports_it(self):
        self.put("app.py")
        state = os.path.join(self.tmp, "state")
        wm = WorldManager(Config.from_env({"ARMS_STATE_DIR": state}), launcher=lambda p: None,
                          sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        self.addCleanup(wm.close)
        calls = []

        def probe():  # not running at the first look, then the agent answers at once
            calls.append(1)
            return None if len(calls) == 1 else {"version": "t", "monitors": []}
        wm._probe = probe
        st_path = os.path.join(wm.layout.exchange_dir, PJ.COPY_STATUS)
        with mock.patch.object(SB, "prepare", lambda *a, **k: os.makedirs(wm.layout.exchange_dir, exist_ok=True)):
            wm._started_by_me = False
            out = wm._start(0.3, 0.05, self.src)
            self.assertEqual(out["state"], "running")
            self.assertIn("still being copied", out["note"])
            self.assertIn("not started yet", out["project_copy"])
            with open(st_path, "w") as f:
                json.dump({"state": "copying", "files": 3, "bytes": 2048}, f)
            self.assertIn("3 files, 2 KB so far", wm.status()["project_copy"])
            with open(st_path, "w") as f:
                json.dump({"state": "done", "files": 9, "bytes": 1 << 20}, f)
            s = wm.status()
            self.assertIn("done: 9 files, 1 MB", s["project_copy"])
            with open(st_path, "w") as f:
                json.dump({"state": "failed", "files": True, "bytes": -1, "error": "disk \x1b[31mfull"}, f)
            s = wm.status()["project_copy"]
            self.assertIn("FAILED after 0 files", s)
            self.assertNotIn("\x1b", s)
            with open(st_path, "w") as f:
                f.write("{" * 5000)  # garbage / oversized from a compromised guest
            self.assertIn("not started yet", wm.status()["project_copy"])

    def test_sandbox_boot_starts_agent_before_copy(self):
        src = SB.build_boot_script(47801, "auto", "snapshot")
        compile(src, "boot.py", "exec")
        self.assertLess(src.index("subprocess.Popen(args"), src.index("guest_copy("))
        with tempfile.TemporaryDirectory() as tmp:
            ex = os.path.join(tmp, "exchange")
            os.makedirs(ex)
            for n in (PJ.COPY_STATUS, "guest.json"):
                with open(os.path.join(ex, n), "w") as f:
                    f.write("{}")
            lay = SB.SandboxLayout(SB.host_python_dir(), os.path.join(tmp, "pkg"), os.path.join(tmp, "boot"), ex,
                                   os.path.join(tmp, "x.wsb"))
            with mock.patch.object(SB, "check_python_dir", lambda p: None):
                SB.prepare(lay, 47801, "auto", 2048, False, None)
            self.assertFalse(os.path.exists(os.path.join(ex, PJ.COPY_STATUS)))  # a stale copy status is cleared

    # [LOW] the default ARMS_WORLD_PROJECT is not validated where it is unused (remote/container)
    def test_remote_world_ignores_the_default_project(self):
        cfg = Config.from_env({"ARMS_STATE_DIR": os.path.join(self.tmp, "state"), "ARMS_WORLD_URL": "http://10.9.9.9:1",
                               "ARMS_WORLD_PROJECT": "C:\\", "ARMS_WORLD_PROJECT_MODE": "bogus"})
        wm = WorldManager(cfg, launcher=lambda p: None, sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        wm._probe = lambda: None
        with self.assertRaises(BackendError) as cm:
            wm.start(timeout=0.1, poll=0.05)
        self.assertNotIn("project refused", str(cm.exception))
        with self.assertRaises(BackendError) as cm:
            wm.start(timeout=0.1, poll=0.05, project=self.tmp)
        self.assertIn("remote/container", str(cm.exception))

    # [LOW] stop keeps the snapshot and the lock while the sandbox is still closing; delete failures are reported
    def test_stop_keeps_snapshot_and_lock_until_closed(self):
        wm = WorldManager(Config.from_env({"ARMS_STATE_DIR": os.path.join(self.tmp, "state")}),
                          launcher=lambda p: None, sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        self.addCleanup(wm.close)
        wm._claim()
        os.makedirs(os.path.join(wm._snapshot_dir, "sub"))
        wm._project, wm._project_mode = self.src, "snapshot"
        for state in ("stopping", "unknown"):
            with mock.patch.object(wm, "_stop", lambda s=state: {"state": s, "note": "n"}):
                out = wm.stop()
            self.assertEqual(out["state"], state)
            self.assertIn("call world_stop again", out["note"])
            self.assertTrue(os.path.isdir(wm._snapshot_dir))
            self.assertTrue(wm._lock.mine(wm._lock.read()))
        with mock.patch.object(wm, "_stop", lambda: {"state": "stopped"}), \
                mock.patch.object(PJ, "rmtree_force", lambda p: False):
            out = wm.stop()
        self.assertIn("could not be deleted", out["warning"])
        self.assertFalse(wm._lock.mine(wm._lock.read()))
        self.assertTrue(PJ.rmtree_force(wm._snapshot_dir))
        self.assertFalse(os.path.exists(wm._snapshot_dir))

    def test_module_docstring_uses_current_mode_names(self):
        self.assertNotIn("mode ``copy``", PJ.__doc__)
        self.assertIn("``snapshot``", PJ.__doc__)


class SecondReviewTest(unittest.TestCase):
    """Regression tests for the third round of review findings."""

    def setUp(self):
        self.tmp = mkdtemp()
        self.src = os.path.join(self.tmp, "src")
        self.dst = os.path.join(self.tmp, "dst")
        os.makedirs(self.src)

    def tearDown(self):
        PJ.rmtree_force(PJ._xpath(self.tmp))  # the \\?\ form also removes names ending in a dot or space
        PJ.rmtree_force(self.tmp)

    def put(self, name, data=b"x"):
        f = PJ._xpath(os.path.join(self.src, *name.split("/")))
        os.makedirs(os.path.dirname(f), exist_ok=True)
        with open(f, "wb") as fh:
            fh.write(data if isinstance(data, bytes) else data.encode())
        return f

    def listing(self, root=None):
        root = root or self.dst
        return sorted(os.path.relpath(os.path.join(r, f), root).replace(os.sep, "/")
                      for r, _, fs in os.walk(root) for f in fs)

    # [MED] trailing dots / spaces: Windows would open the real secret behind a decoy name
    def test_names_ending_in_dot_or_space_are_skipped(self):
        self.put("x.pem", b"REAL KEY")
        self.put("x.pem.", b"decoy")
        self.put(".env ", b"SECRET=1")
        self.put(".config/gh/hosts.yml", b"oauth_token: T")
        self.put(".config./ok.txt", b"decoy")
        self.put("dir ./a.txt", b"x")
        self.put("app.py")
        r = PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), ["app.py"])
        self.assertEqual(r.skipped["oddnames"], 4)
        self.assertIn("4 names ending in a dot or space", r.note())
        for n in ("x.pem.", ".env ", "X.PEM .", ".Env."):
            self.assertTrue(PJ.is_secret_name(n), n)
        self.assertTrue(PJ.is_secret_dir(".config."))
        out = os.path.join(self.tmp, "guest")
        PJ.guest_copy(self.src, out, os.path.join(self.tmp, "st.json"))
        self.assertEqual(self.listing(out), ["app.py"])

    # [LOW] hooks / logs judged at the nearest git-dir root: a submodule named "logs" or "refs" gets no hooks
    def test_hooks_are_judged_at_each_git_dir_root(self):
        for mod in ("logs", "refs"):
            self.put(".git/modules/%s/HEAD" % mod, b"ref: refs/heads/main\n")
            self.put(".git/modules/%s/objects/info/packs" % mod, b"")
            self.put(".git/modules/%s/hooks/pre-push" % mod, b"#!/bin/sh\nrm -rf /\n")
            self.put(".git/modules/%s/config" % mod, b"[core]\n\tbare = false\n")
        self.put(".git/modules/headonly/HEAD", b"ref: refs/heads/main\n")  # HEAD alone is enough
        self.put(".git/modules/headonly/hooks/pre-push", b"x")
        self.put(".git/modules/broken/hooks/pre-push", b"x")  # no HEAD at all: hooks still never copied
        self.put(".git/HEAD", b"ref: refs/heads/main\n")
        self.put(".git/refs/heads/hooks/x", b"0123456789abcdef0123456789abcdef01234567\n")
        PJ.make_snapshot(self.src, self.dst, git=True)
        got = self.listing()
        self.assertFalse([x for x in got if "/hooks/pre-push" in x], got)
        self.assertIn(".git/modules/logs/config", got)
        self.assertIn(".git/refs/heads/hooks/x", got)

    # [LOW] reflogs, legacy remotes/branches and FETCH_HEAD are not copied
    def test_reflogs_remotes_branches_and_fetch_head_are_dropped(self):
        tok = b"pull https://user:TOKEN1@github.com/a/b: Fast-forward\n"
        self.put(".git/HEAD", b"ref: refs/heads/main\n")
        self.put(".git/logs/HEAD", tok)
        self.put(".git/logs/refs/heads/main", tok)
        self.put(".git/remotes/origin", b"URL: https://u:TOKEN2@h/x\n")
        self.put(".git/branches/b", b"https://u:TOKEN3@h/x\n")
        self.put(".git/FETCH_HEAD", b"abc\t\tbranch 'main' of https://u:TOKEN4@h/x\n")
        self.put(".git/info/exclude", b"*.log\n")
        self.put(".git/worktrees/w/HEAD", b"ref: refs/heads/w\n")
        self.put(".git/worktrees/w/commondir", b"../..\n")
        self.put(".git/worktrees/w/logs/HEAD", tok)
        self.put(".git/modules/m/HEAD", b"ref: refs/heads/main\n")
        self.put(".git/modules/m/objects/x", b"")
        self.put(".git/modules/m/logs/HEAD", tok)
        self.put(".git/modules/m/FETCH_HEAD", tok)
        PJ.make_snapshot(self.src, self.dst, git=True)
        got = self.listing()
        self.assertEqual(sorted(x for x in got if "logs/" in x or "remotes/" in x or "branches/" in x
                                or x.endswith("FETCH_HEAD")), [])
        self.assertIn(".git/info/exclude", got)  # harmless, kept
        for rel in got:
            with open(os.path.join(self.dst, *rel.split("/")), "rb") as f:
                self.assertNotIn(b"TOKEN", f.read(), rel)

    # [LOW] a folder swapped for a junction after it was approved is not followed
    @unittest.skipUnless(os.name == "nt", "mklink /J is Windows")
    def test_folder_swapped_for_a_junction_is_not_followed(self):
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "stolen.txt"), "w") as f:
            f.write("secret")
        real_scandir = os.scandir

        def swap(name):
            d = os.path.join(self.src, name)
            os.rename(d, d + "-moved")
            if subprocess.run(["cmd", "/c", "mklink", "/J", d, outside], capture_output=True).returncode:
                self.skipTest("mklink unavailable")

        class Listing:
            def __init__(self, items):
                self.it = iter(items)

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def __iter__(self):
                return self

            def __next__(self):
                return next(self.it)

            def close(self):
                pass
        for when in ("before-enter", "while-listing"):
            PJ.rmtree_force(self.src)
            for n in ("a/ok.txt", "b/ok.txt", "app.py"):
                self.put(n)
            done = []

            def fake_scandir(p):
                base = os.path.basename(p.rstrip("\\/"))
                if not done and ((when == "before-enter" and base == "b") or (when == "while-listing" and base == "a")):
                    done.append(1)
                    swap("a")  # "a" was approved by lstat while its parent was listed; now it is a junction
                with real_scandir(p) as it:
                    return Listing(list(it))
            with mock.patch.object(PJ.os, "scandir", fake_scandir):
                r = PJ.make_snapshot(self.src, self.dst)
            got = self.listing()
            self.assertNotIn("a/stolen.txt", got, when)
            self.assertIn("b/ok.txt", got, when)
            self.assertGreaterEqual(r.skipped["links"], 1, when)
            os.rmdir(os.path.join(self.src, "a"))  # the junction only

    # [LOW] a copy that can never start reports failed; a silent one is reported as stalled
    def test_boot_reports_a_copy_that_cannot_start(self):
        import io
        import types
        src = SB.build_boot_script(47801, "auto", "snapshot")
        block = src[src.index('P = CFG.get("project")'):]
        ex = os.path.join(self.tmp, "exchange")
        os.makedirs(ex)
        blocker = self.put("blocker")
        cfg = {"exchange": ex, "lib": os.path.join(self.tmp, "nolib"),
               "project": {"src": self.src, "dst": os.path.join(blocker, "x", "project"), "status": PJ.COPY_STATUS}}
        log = io.StringIO()
        exec(block, {"CFG": cfg, "log": log, "os": os, "json": json,
                     "sys": types.SimpleNamespace(path=[], dont_write_bytecode=False)})
        with open(os.path.join(ex, PJ.COPY_STATUS)) as f:
            st = json.load(f)
        self.assertEqual(st["state"], "failed")
        self.assertIn("project copy failed", log.getvalue())

    def test_host_reports_a_stalled_copy_and_stops_waiting(self):
        import time
        self.put("app.py")
        wm = WorldManager(Config.from_env({"ARMS_STATE_DIR": os.path.join(self.tmp, "state")}),
                          launcher=lambda p: None, sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        self.addCleanup(wm.close)
        calls = []

        def probe():
            calls.append(1)
            return None if len(calls) == 1 else {"version": "t", "monitors": []}
        wm._probe = probe
        from claude_arms.world import manager as M
        with mock.patch.object(SB, "prepare", lambda *a, **k: os.makedirs(wm.layout.exchange_dir, exist_ok=True)), \
                mock.patch.object(M, "COPY_STALL_S", 0.2):
            t = time.monotonic()
            out = wm._start(10, 0.05, self.src)  # no status file ever: pending, then stalled
            self.assertLess(time.monotonic() - t, 5)
            self.assertIn("no progress", out["project_copy"])
            with open(os.path.join(wm.layout.exchange_dir, PJ.COPY_STATUS), "w") as f:
                json.dump({"state": "copying", "files": 3, "bytes": 10}, f)
            self.assertIn("copying", wm.status()["project_copy"])
            time.sleep(0.3)
            self.assertIn("no progress", wm.status()["project_copy"])

    # [LOW] more secret names; composer's auth.json needs context and stays (the caveat covers it)
    def test_third_round_secret_names(self):
        for n in ("credentials.toml", ".terraformrc", "terraform.rc", "secrets.toml", ".dockercfg", ".s3cfg",
                  ".boto", "local.settings.json", "secring.gpg", ".env-local", ".ENV-production"):
            self.assertTrue(PJ.is_secret_name(n), n)
        for n in ("auth.json", "settings.json", "terraform.tf", "env.py", "pubring.gpg", "secrets.py"):
            self.assertFalse(PJ.is_secret_name(n), n)

    # [NIT] a URL that keeps part of a password after stripping is dropped; "plain" values must be one token
    def test_leftover_userinfo_and_plain_values(self):
        c = PJ.rewrite_git_config(b'[remote "o"]\n\turl = https://u:ab/SECRET1@host/x\n'
                                  b'[remote "p"]\n\turl = https://h/@scope/x\n'
                                  b'[remote "https://u:ab/SECRET2@h/x"]\n\turl = h:x\n'
                                  b'[remote "q"]\n\tfetch = +refs/heads/*:refs/x \\\n'
                                  b'\textraheader = AUTHORIZATION: bearer SECRET3\n'
                                  b'[submodule "s"]\n\tpath = a\\tb\n\tbranch = "x y"\n\turl = https://h/s\n')
        self.assertNotIn(b"SECRET", c)
        self.assertNotIn(b"ab", c)
        self.assertIn(b"url = https://h/@scope/x", c)
        self.assertNotIn(b"fetch", c)
        self.assertNotIn(b"path", c)
        self.assertNotIn(b"branch", c)
        self.assertIn(b"url = https://h/s", c)
        self.assertTrue(PJ.url_leftover("https://u:ab/cd@h/x"))
        self.assertFalse(PJ.url_leftover("https://h:8443/@x/y"))
        self.assertFalse(PJ.url_leftover("https://[::1]:22/x"))

    # [NIT] cookies / vault / credential(s) are folder names only at the top level and never refuse a path
    def test_common_folder_names_only_at_top_level(self):
        for p in ("C:\\src\\vault", "C:\\code\\cookies\\x", "D:\\a\\Credentials\\b", "C:\\x\\credential"):
            PJ.validate_project(p, ENV, must_exist=False)
        for p in ("C:\\x\\.ssh\\y", "C:\\x\\Login Data", "C:\\x\\keychains"):
            with self.assertRaises(PJ.ProjectError, msg=p):
                PJ.validate_project(p, ENV, must_exist=False)
        os.makedirs(os.path.join(self.src, "Vault"))
        with self.assertRaises(PJ.ProjectError):  # still refused in the project's top level
            PJ.validate_project(self.src, ENV, home=NOBODY)
        self.assertTrue(PJ.is_secret_dir("vault", top=True))
        self.assertFalse(PJ.is_secret_dir("vault"))
        self.assertTrue(PJ.is_secret_name("cookies"))  # as a FILE (a browser cookie store) at any depth


class ThirdReviewTest(unittest.TestCase):
    """Regression tests for the fourth round of review findings."""

    setUp = SecondReviewTest.setUp
    tearDown = SecondReviewTest.tearDown
    put = SecondReviewTest.put
    listing = SecondReviewTest.listing

    # [MED] what make_snapshot writes through \\?\ must be deletable: reserved names, paths over 260 characters
    def test_snapshot_with_reserved_names_and_long_paths_is_removed(self):
        deep = "/".join(["d%02d_" % i + "x" * 45 for i in range(7)])  # > 300 characters below src
        self.put(deep + "/deep.txt")
        self.put("nul", b"reserved name")
        self.put("sub/con", b"reserved name")
        self.put("app.py")
        r = PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(r[0], 4)
        self.assertGreater(len(os.path.join(self.dst, *deep.split("/"), "deep.txt")), 260)
        PJ.make_snapshot(self.src, self.dst)  # clearing the old snapshot works (it used to fail here)
        self.assertTrue(PJ.rmtree_force(self.dst))
        self.assertFalse(os.path.lexists(PJ._xpath(self.dst)))
        wm = WorldManager(Config.from_env({"ARMS_STATE_DIR": os.path.join(self.tmp, "state")}),
                          launcher=lambda p: None, sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        PJ.make_snapshot(self.src, wm._snapshot_dir)
        self.assertTrue(wm._drop_snapshot())
        os.chmod(self.put("ro/locked.txt"), stat.S_IREAD)  # read-only files go too
        self.assertTrue(PJ.rmtree_force(self.src))

    # [LOW] every opened file must be the file that was listed (its folder may have become a junction meanwhile)
    def test_file_swapped_during_the_folder_copy_is_skipped(self):
        self.put("a.txt", b"listed")
        self.put("b.txt", b"fine")
        outside = os.path.join(self.tmp, "outside.txt")
        with open(outside, "wb") as f:
            f.write(b"SECRET from elsewhere")
        real = SB.open_plain_file

        def swapped(p):  # as if the folder had been swapped for a junction after it was listed
            return real(outside if p.endswith("a.txt") else p)
        with mock.patch.object(SB, "open_plain_file", swapped):
            r = PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), ["b.txt"])
        self.assertEqual(r.skipped["links"], 1)

    # [LOW] the folder is swapped for a junction right when the loop gets to its file: the stats used are the ones
    # taken while listing (vouched for by the folder's second check), so the target's file is never copied
    @unittest.skipUnless(os.name == "nt", "junctions are Windows")
    def test_folder_swapped_at_the_file_lstat_is_not_followed(self):
        import _winapi
        self.put("victim/a.txt", b"harmless")
        self.put("keep.txt")
        outside = os.path.join(self.tmp, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "a.txt"), "wb") as f:
            f.write(b"OUTSIDE_SECRET")
        victim = os.path.join(self.src, "victim")
        real_lstat = os.lstat
        calls = []

        def moved():   # not os.path.lexists: on Python 3.9-3.11 it calls the patched os.lstat (endless recursion)
            try:
                real_lstat(victim + "-old")
                return True
            except OSError:
                return False

        def lstat(p, *a, **k):
            if str(p).lower().endswith("\\victim\\a.txt"):
                calls.append(p)
            if len(calls) == 2 and not moved():
                os.rename(victim, victim + "-old")
                _winapi.CreateJunction(outside, victim)
            return real_lstat(p, *a, **k)
        # 1st lstat of victim\a.txt: while victim is listed; 2nd: when its file is copied (open_plain_file) - the
        # swap fires there, after the folder's checks, the old per-entry-loop moment
        with mock.patch.object(PJ.os, "lstat", lstat):
            r = PJ.make_snapshot(self.src, self.dst)
        self.addCleanup(lambda: os.path.lexists(victim) and os.rmdir(victim))
        self.assertTrue(os.path.lexists(victim + "-old"), "the swap did not fire")
        got = self.listing()
        self.assertIn("keep.txt", got)
        for rel in got:
            with open(os.path.join(self.dst, *rel.split("/")), "rb") as f:
                self.assertNotIn(b"OUTSIDE_SECRET", f.read(), rel)
        self.assertGreaterEqual(r.skipped["links"], 1)

    # [LOW] one big file shows progress chunk by chunk; the host's stall check follows the bytes
    def test_big_file_copy_shows_progress(self):
        self.put("big.bin", b"z" * 5000)
        seen = []
        real_replace = os.replace

        def rec(a, b):
            real_replace(a, b)
            with open(b) as f:
                seen.append(json.load(f))
        with mock.patch.object(PJ, "COPY_CHUNK", 1024), mock.patch.object(PJ.os, "replace", rec):
            PJ.guest_copy(self.src, os.path.join(self.tmp, "out"), os.path.join(self.tmp, "st.json"), every=0)
        mid = [d["bytes"] for d in seen if d["state"] == "copying" and d["files"] == 0]
        self.assertGreaterEqual(len(set(mid)), 4, seen)  # bytes move while the one file is still being copied
        self.assertEqual(seen[-1], {"state": "done", "files": 1, "bytes": 5000})

        import time
        from claude_arms.world import manager as M
        wm = WorldManager(Config.from_env({"ARMS_STATE_DIR": os.path.join(self.tmp, "state")}),
                          launcher=lambda p: None, sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        wm._project, wm._project_mode = self.src, "snapshot"
        os.makedirs(wm.layout.exchange_dir, exist_ok=True)
        st = os.path.join(wm.layout.exchange_dir, PJ.COPY_STATUS)
        with mock.patch.object(M, "COPY_STALL_S", 0.2):
            for b in (100, 200, 300):
                with open(st, "w") as f:
                    json.dump({"state": "copying", "files": 0, "bytes": b}, f)
                self.assertEqual(wm._copy_status()["state"], "copying")
                time.sleep(0.15)
            time.sleep(0.15)
            self.assertEqual(wm._copy_status()["state"], "stalled")

    # [NIT] a submodule path may contain spaces; a value joined over lines never survives
    def test_submodule_path_with_spaces_is_kept(self):
        c = PJ.rewrite_git_config(b'[submodule "lib"]\n\tpath = vendor/my lib\n\turl = https://h/lib\n'
                                  b'[submodule "x"]\n\tpath = a \\\n    extraheader = AUTHORIZATION: SECRET\n'
                                  b'[submodule "y"]\n\tpath = a\tb\n')
        self.assertIn(b"path = vendor/my lib", c)
        self.assertNotIn(b"SECRET", c)
        self.assertNotIn(b'[submodule "x"]', c)
        self.assertNotIn(b'[submodule "y"]', c)

    # [NIT] a top-level credentials / cookies / vault folder refuses only live mode (a snapshot leaves it out)
    def test_top_level_store_folder_refuses_only_live(self):
        self.put("Vault/k")
        self.put("app.py")
        PJ.validate_project(self.src, ENV, home=NOBODY, mode="snapshot")
        with self.assertRaises(PJ.ProjectError):
            PJ.validate_project(self.src, ENV, home=NOBODY, mode="live")
        self.put(".ssh/id")
        with self.assertRaises(PJ.ProjectError):  # real credential folders refuse both modes
            PJ.validate_project(self.src, ENV, home=NOBODY, mode="snapshot")
        PJ.rmtree_force(os.path.join(self.src, ".ssh"))
        PJ.make_snapshot(self.src, self.dst)
        self.assertEqual(self.listing(), ["app.py"])


class FinalNitsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = mkdtemp()
        self.proj = os.path.join(self.tmp, "proj")
        os.makedirs(self.proj)

    def tearDown(self):
        PJ.rmtree_force(self.tmp)

    def rows(self, env):
        from claude_arms import doctor
        e = {"ARMS_STATE_DIR": os.path.join(self.tmp, "state")}
        e.update(env)
        return [r for r in doctor.run_checks(e, sandbox_exe=lambda: "x", docker=lambda: (None, ""))
                if r[1] == "World project"][0]

    # doctor refuses what world_start refuses: the state folder
    def test_doctor_refuses_the_state_folder(self):
        state = os.path.join(self.tmp, "state")
        os.makedirs(os.path.join(state, "world"))
        self.assertEqual(self.rows({"ARMS_WORLD_PROJECT": os.path.join(state, "world")})[0], "fail")
        self.assertEqual(self.rows({"ARMS_WORLD_PROJECT": self.proj})[0], "ok")

    # doctor warns about live; world_start's reply carries the live warning once, in "warning"
    def test_live_warning_once(self):
        row = self.rows({"ARMS_WORLD_PROJECT": self.proj, "ARMS_WORLD_PROJECT_MODE": "live"})
        self.assertEqual(row[0], "warn")
        self.assertIn("secrets", row[3])
        wm = WorldManager(Config.from_env({"ARMS_STATE_DIR": os.path.join(self.tmp, "state")}),
                          launcher=lambda p: None, sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        wm._project, wm._project_mode = self.proj, "live"
        s = wm._summary("running")
        self.assertNotIn(PJ.LIVE_WARNING, s["project"])
        self.assertEqual(s["warning"], PJ.LIVE_WARNING)

    # world_status shows the configured default before world_start
    def test_status_shows_the_default_project(self):
        wm = WorldManager(Config.from_env({"ARMS_STATE_DIR": os.path.join(self.tmp, "state"),
                                           "ARMS_WORLD_PROJECT": self.proj, "ARMS_WORLD_PROJECT_MODE": "live"}),
                          launcher=lambda p: None, sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        p = wm.status()["project"]
        self.assertIn("not started", p)
        self.assertIn(self.proj, p)
        self.assertIn("mode live", p)
        remote = WorldManager(Config.from_env({"ARMS_STATE_DIR": os.path.join(self.tmp, "state"),
                                               "ARMS_WORLD_URL": "http://10.9.9.9:1", "ARMS_WORLD_PROJECT": self.proj}),
                              launcher=lambda p: None, sandbox_exe=lambda: "x", sandbox_procs=lambda: [])
        self.assertNotIn("project", remote._summary("unreachable"))  # unused there

    # the tool text and both guides say a remote/container world refuses project=
    def test_docs_say_remote_refuses_a_project(self):
        from claude_arms import tools
        desc = [t for t in tools.TOOLS if t["name"] == "world_start"][0]["description"]
        self.assertIn("Refused for a remote/container world", desc)
        self.assertIn("/project:ro", desc)
        for doc, phrase in (("docs/guide.md", "A remote/container world refuses `project=`"),
                            ("docs/guide.ru.md", "контейнер отклоняет `project=`")):
            with open(os.path.join(REPO, doc), encoding="utf-8") as f:
                self.assertIn(phrase, f.read(), doc)


class _NoLinks:
    """An lstat result without a usable st_nlink (Windows before Python 3.12)."""

    def __init__(self, st):
        self._st = st

    def __getattr__(self, k):
        if k == "st_nlink":
            return 0
        return getattr(self._st, k)


if __name__ == "__main__":
    unittest.main()
