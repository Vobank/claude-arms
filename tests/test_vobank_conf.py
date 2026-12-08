"""The family profile loader (claude_arms/vobank_conf.py, identical to fresh-web's) and how Config uses it."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

from claude_arms import doctor, vobank_conf
from claude_arms.config import PROFILE_KEYS, PROFILE_SAFE, PROFILE_WEAKENING, Config

KNOWN = frozenset({"FW_REGION", "FW_RENDER", "FW_ALLOW_PRIVATE"})
WEAK = frozenset({"FW_ALLOW_PRIVATE"})


class LoaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env = {"CLAUDE_CONFIG_DIR": str(self.dir)}

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, text, name="vobank.conf", mode="w"):
        p = self.dir / name
        if mode == "wb":
            p.write_bytes(text)
        else:
            with open(p, "w", encoding="utf-8", newline="") as f:   # Path.write_text(newline=) is 3.10+
                f.write(text)
        return p

    def load(self):
        return vobank_conf.load("fresh-web", "FW_", KNOWN, WEAK, self.env)

    def test_path_follows_claude_config_dir(self):
        self.assertEqual(vobank_conf.profile_path(self.env), self.dir / "vobank.conf")
        self.assertEqual(vobank_conf.profile_path({}), Path.home() / ".claude" / "vobank.conf")

    def test_no_file_or_no_section_is_empty_and_quiet(self):
        prof = self.load()
        self.assertEqual((prof.values, prof.notes), ({}, []))
        self.write("[arms]\nallow_host = 1\n")
        prof = self.load()
        self.assertEqual((prof.values, prof.notes), ({}, []))

    def test_keys_map_to_variables_with_their_line(self):
        self.write("# family profile\n[fresh-web]\nregion = de-DE\n; comment\nRender: off\n[arms]\nregion = x\n")
        prof = self.load()
        self.assertEqual(prof.values, {"FW_REGION": "de-DE", "FW_RENDER": "off"})
        self.assertEqual(prof.sources, {"FW_REGION": "vobank.conf:3", "FW_RENDER": "vobank.conf:5"})

    def test_environment_wins_even_when_set_empty(self):
        self.write("[fresh-web]\nregion = de-DE\nrender = off\n")
        merged = self.load().merged({"FW_REGION": "fr-FR", "FW_RENDER": ""})
        self.assertEqual((merged["FW_REGION"], merged["FW_RENDER"]), ("fr-FR", ""))

    def test_unknown_and_secret_keys_are_ignored_with_a_note(self):
        self.write("[fresh-web]\nregoin = de-DE\nbrave_api_key = abc\nregion = it-IT\n")
        prof = self.load()
        self.assertEqual(prof.values, {"FW_REGION": "it-IT"})
        self.assertTrue(any("unknown key 'regoin'" in n and "vobank.conf:2" in n for n in prof.notes), prof.notes)
        self.assertTrue(any("looks like a secret" in n for n in prof.notes), prof.notes)
        self.assertFalse(any("abc" in n for n in prof.notes))  # a secret's value is never echoed

    def test_a_broken_file_is_ignored_as_a_whole(self):
        self.write("region = de-DE\n[fresh-web]\nrender = off\n")  # a key before any section
        prof = self.load()
        self.assertEqual(prof.values, {})
        self.assertTrue(any("does not parse" in n for n in prof.notes), prof.notes)
        self.write(b"[fresh-web]\nregion = \xff\xfe\n", mode="wb")
        prof = self.load()
        self.assertEqual(prof.values, {})
        self.assertTrue(any("cannot be read" in n for n in prof.notes), prof.notes)

    def test_bom_crlf_quotes_and_duplicates(self):
        self.write("﻿[fresh-web]\r\nregion = \"de-DE\"\r\nregion = pl-PL\r\n")
        prof = self.load()
        self.assertEqual(prof.values, {"FW_REGION": "pl-PL"})
        self.assertEqual(prof.sources["FW_REGION"], "vobank.conf:3")

    def test_a_huge_file_is_not_read(self):
        self.write("[fresh-web]\nregion = de-DE\n" + "# x\n" * 20000)
        prof = self.load()
        self.assertEqual(prof.values, {})
        self.assertTrue(any("larger than" in n for n in prof.notes), prof.notes)

    def test_a_linked_profile_is_ignored(self):
        real = self.write("[fresh-web]\nregion = de-DE\n", name="elsewhere.conf")
        try:
            os.symlink(real, self.dir / "vobank.conf")
        except (OSError, NotImplementedError):
            self.skipTest("no symbolic links here")
        prof = self.load()
        self.assertEqual(prof.values, {})
        self.assertTrue(any("symbolic link" in n for n in prof.notes), prof.notes)

    def test_review_strictness(self):
        # Non-ASCII keys never map to a variable ("allow_ſecrets".upper() is "ALLOW_SECRETS")
        self.write("[fresh-web]\nallow_ſrivate = 1\nregion = de-DE\n")
        prof = self.load()
        self.assertEqual(prof.values, {"FW_REGION": "de-DE"})
        # inline comments; section names in any case; a key ends at the first "=" or ":" (line numbers too)
        self.write("[FRESH-WEB]\nregion = de-DE   # German\nrender: off ; no JS\n[fresh-web]\nallow_private: a=b\n")
        prof = self.load()
        self.assertEqual(prof.values, {"FW_REGION": "de-DE", "FW_RENDER": "off", "FW_ALLOW_PRIVATE": "a=b"})
        self.assertEqual(prof.sources["FW_ALLOW_PRIVATE"], "vobank.conf:5")
        # a defaults section would apply to every product: the file is refused
        self.write("[\x00defaults]\nallow_private = 1\n[fresh-web]\n")
        prof = self.load()
        self.assertEqual(prof.values, {})
        self.assertTrue(any("defaults section" in n for n in prof.notes), prof.notes)
        # a relative CLAUDE_CONFIG_DIR would make the current folder (a repository) the profile's place
        self.assertIsNone(vobank_conf.profile_path({"CLAUDE_CONFIG_DIR": "."}))
        prof = vobank_conf.load("fresh-web", "FW_", KNOWN, WEAK, {"CLAUDE_CONFIG_DIR": "cfg"})
        self.assertEqual(prof.values, {})
        self.assertTrue(any("relative" in n for n in prof.notes), prof.notes)
        # a directory in the file's place is not read
        (self.dir / "vobank.conf").unlink()
        (self.dir / "vobank.conf").mkdir()
        prof = self.load()
        self.assertEqual(prof.values, {})
        self.assertTrue(prof.notes, "a directory named vobank.conf gets a note")

    def test_verification_round(self):
        # the Kelvin sign lower-cases to "k": a non-ASCII key never maps, even to a real variable
        self.write("[fresh-web]\nrendKr = off\nrenderK = off\n")
        self.assertEqual(self.load().values, {})
        # a header with a comment counts for line numbers; continuation lines are not keys
        self.write("[fresh-web]   # mine\nregion = de-DE\n  continued\nrender = off\n")
        prof = self.load()
        self.assertNotIn("FW_REGION", prof.values)  # its value has a line break (continuation): refused
        self.assertTrue(any(n.startswith("vobank.conf:2:") and "line break" in n for n in prof.notes), prof.notes)
        self.assertEqual(prof.sources.get("FW_RENDER"), "vobank.conf:4")
        # a [DEFAULT] section is reported, not silently dropped
        self.write("[DEFAULT]\nregion = de-DE\n[fresh-web]\n")
        prof = self.load()
        self.assertEqual(prof.values, {})
        self.assertTrue(any("[DEFAULT]" in n for n in prof.notes), prof.notes)
        # control characters in a key are never echoed
        self.write("[fresh-web]\nx\x1b[2J = 1\n")
        prof = self.load()
        self.assertFalse(any("\x1b" in n for n in prof.notes), prof.notes)

    @unittest.skipUnless(hasattr(os, "mkfifo"), "POSIX FIFOs")
    def test_a_fifo_does_not_block(self):
        os.mkfifo(self.dir / "vobank.conf")
        prof = self.load()  # would block forever without O_NONBLOCK
        self.assertEqual(prof.values, {})
        self.assertTrue(any("not a regular file" in n for n in prof.notes), prof.notes)

    def test_what_the_file_decides_excludes_the_environment(self):
        self.write("[fresh-web]\nregion = de-DE\nrender = off\n")
        prof = self.load()
        self.assertEqual(prof.from_file({"FW_RENDER": "auto"}), {"FW_REGION": "vobank.conf:2"})

    @unittest.skipIf(sys.platform.startswith("win"), "POSIX permissions")
    def test_weakening_keys_need_a_file_only_the_user_can_write(self):
        p = self.write("[fresh-web]\nallow_private = 1\nregion = de-DE\n")
        os.chmod(p, 0o666)
        prof = self.load()
        self.assertEqual(prof.values, {"FW_REGION": "de-DE"})
        self.assertTrue(any("can weaken safety" in n for n in prof.notes), prof.notes)
        os.chmod(p, 0o600)
        self.assertEqual(self.load().values, {"FW_REGION": "de-DE", "FW_ALLOW_PRIVATE": "1"})


class ConfigTests(unittest.TestCase):
    def test_config_takes_the_profile_under_the_environment(self):
        with tempfile.TemporaryDirectory() as d:
            env = {"CLAUDE_CONFIG_DIR": d}
            Path(d, "vobank.conf").write_text("[arms]\nmax_side = 900\nsettle_ms = 50\nallow_host = 1\n"
                                              "world_token = abc\nnonsense = 1\n", encoding="utf-8")
            prof = vobank_conf.load("arms", "ARMS_", PROFILE_KEYS, PROFILE_WEAKENING, env)
            c = Config.from_env({"ARMS_SETTLE_MS": "70"}, prof)
            self.assertEqual((c.max_side, c.settle_ms, c.allow_host, c.world_token), (900, 70, True, ""))
            self.assertIn(("ARMS_MAX_SIDE", "vobank.conf:2"), c.profile_sources)
            self.assertTrue(any("vobank.conf" in w and "nonsense" in w for w in c.warnings), c.warnings)
            self.assertTrue(any("looks like a secret" in w for w in c.warnings), c.warnings)
            self.assertFalse(any("abc" in w for w in c.warnings))

    def test_every_profile_key_can_be_set_env_names_the_true_source_and_consent_shows_it(self):
        from claude_arms import consent
        with tempfile.TemporaryDirectory() as d:
            env = {"CLAUDE_CONFIG_DIR": d}
            keys = sorted(k[len("ARMS_"):].lower() for k in PROFILE_KEYS)
            Path(d, "vobank.conf").write_text("[arms]\n" + "".join("%s = 1\n" % k for k in keys), encoding="utf-8")
            prof = vobank_conf.load("arms", "ARMS_", PROFILE_KEYS, PROFILE_WEAKENING, env)
            self.assertEqual(set(prof.values), set(PROFILE_KEYS), prof.notes)  # failsafe_hotkey, allow_secrets too
            Path(d, "vobank.conf").write_text("[arms]\nallow_host = 1\ntarget = host\nyield_to_human = 0\n"
                                              "allow_secrets = 1\n", encoding="utf-8")
            prof = vobank_conf.load("arms", "ARMS_", PROFILE_KEYS, PROFILE_WEAKENING, env)
            c = Config.from_env({"ARMS_ALLOW_SECRETS": "1"}, prof)
            src = dict(c.profile_sources)
            self.assertNotIn("ARMS_ALLOW_SECRETS", src)  # the environment set it: the file is not blamed
            lines = consent.weakened_settings(c)
            self.assertTrue(lines[0].startswith("ARMS_ALLOW_HOST and ARMS_TARGET set in the family profile"), lines)
            self.assertTrue(any(ln.startswith("ARMS_YIELD_TO_HUMAN=0") and ln.endswith("[from vobank.conf:4]")
                                for ln in lines), lines)
            self.assertTrue(any(ln.startswith("ARMS_ALLOW_SECRETS=1") and "[from" not in ln for ln in lines), lines)
            self.assertIn("family profile (vobank.conf)", consent.consent_text("/p", "ctrl+alt+end", True, lines))

    def test_consent_marks_any_setting_named_on_the_line(self):
        from claude_arms import consent
        with tempfile.TemporaryDirectory() as d:
            Path(d, "vobank.conf").write_text("[arms]\nallow_host = 1\nrate_burst = 50\n", encoding="utf-8")
            prof = vobank_conf.load("arms", "ARMS_", PROFILE_KEYS, PROFILE_WEAKENING, {"CLAUDE_CONFIG_DIR": d})
            lines = consent.weakened_settings(Config.from_env({}, prof))
            self.assertEqual(lines[0], "ARMS_ALLOW_HOST set in the family profile (vobank.conf:2), not in this "
                                       "session's environment.")
            self.assertTrue(any(ln.startswith("ARMS_RATE_LIMIT / ARMS_RATE_BURST raised") and
                                ln.endswith("[from vobank.conf:3]") for ln in lines), lines)

    def test_explicit_env_reads_no_profile(self):
        c = Config.from_env({"CLAUDE_CONFIG_DIR": "/nonexistent"})
        self.assertEqual(c.profile_sources, ())

    def test_doctor_names_weakening_keys_from_the_profile(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "vobank.conf").write_text("[arms]\nallow_host = 1\nmax_side = 900\n", encoding="utf-8")
            old = os.environ.get("CLAUDE_CONFIG_DIR")
            os.environ["CLAUDE_CONFIG_DIR"] = d
            try:
                checks = doctor.run_checks(None, version=(3, 12), sandbox_exe=lambda: None,
                                           docker=lambda: (None, ""))
            finally:
                if old is None:
                    os.environ.pop("CLAUDE_CONFIG_DIR", None)
                else:
                    os.environ["CLAUDE_CONFIG_DIR"] = old
            row = [c for c in checks if c[1] == "Profile"][0]
            self.assertEqual(row[0], "warn")
            self.assertIn("ARMS_ALLOW_HOST", row[3])
            self.assertIn("ARMS_MAX_SIDE (vobank.conf:3)", row[2])

    def test_profile_keys_are_what_config_reads_and_nearly_all_weaken(self):
        import re
        src = (Path(__file__).resolve().parent.parent / "claude_arms" / "config.py").read_text(encoding="utf-8")
        reads = set(re.findall(r'"(ARMS_[A-Z_]+)"', src)) - {"ARMS_WORLD_TOKEN", "ARMS_WORLD_TOKEN_FILE"}
        self.assertEqual(PROFILE_KEYS, reads)
        for k in ("ARMS_ALLOW_HOST", "ARMS_ALLOW_HOST_SHELL", "ARMS_ALLOW_SECRETS", "ARMS_TARGET", "ARMS_YIELD_TO_HUMAN",
                  "ARMS_FAILSAFE_CORNER", "ARMS_FAILSAFE_HOTKEY", "ARMS_WORLD_URL", "ARMS_WORLD_ALLOW_PUBLIC"):
            self.assertIn(k, PROFILE_WEAKENING)
        self.assertFalse(PROFILE_SAFE & PROFILE_WEAKENING)

    def test_loader_is_identical_to_fresh_webs(self):
        here = Path(__file__).resolve().parent.parent / "claude_arms" / "vobank_conf.py"
        other = Path(__file__).resolve().parent.parent.parent / "fresh-web" / "fresh_web" / "vobank_conf.py"
        if not other.is_file():
            self.skipTest("fresh-web is not checked out next to claude-arms")
        self.assertEqual(here.read_bytes(), other.read_bytes())


if __name__ == "__main__":
    unittest.main()
