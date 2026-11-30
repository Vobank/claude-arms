"""World ownership lock, idle auto-stop and the doctor report (fakes only: no sandbox, no desktop)."""

import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from claude_arms import doctor
from claude_arms.backends.base import BackendError
from claude_arms.config import Config
from claude_arms.world import manager as M
from claude_arms.world import sandbox as SB
from claude_arms.world.lock import STALE_S, WorldBusy, WorldLock


class FakeBackend:
    url = "http://10.0.0.2:1"

    def __init__(self, on_stop=lambda: None):
        self.shutdowns = []
        self.on_stop = on_stop

    def shutdown(self, os_shutdown=False):
        self.shutdowns.append(os_shutdown)
        self.on_stop()


class LockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.now = 1_000_000.0

    def lock(self, pid):
        return WorldLock(self.tmp, clock=lambda: self.now, pid=pid)

    def test_second_session_refused_then_stale_takeover(self):
        a, b = self.lock(1), self.lock(2)
        a.acquire()
        with self.assertRaises(WorldBusy) as cm:
            b.acquire()
        self.assertIn("in use by another session", str(cm.exception))
        self.assertIn("world_stop", str(cm.exception))
        self.now += 60
        a.beat()
        self.now += STALE_S - 1
        with self.assertRaises(WorldBusy):
            b.acquire()
        self.now += 2  # owner silent for more than 10 min
        b.acquire()
        self.assertFalse(a.beat())  # the old owner learns it lost the lock
        a.release()  # must not remove b's lock
        self.assertTrue(b.mine(b.read()))

    def test_release_and_garbage_file(self):
        a, b = self.lock(1), self.lock(2)
        a.acquire()
        a.release()
        b.acquire()
        with open(b.path, "w") as f:
            f.write("{not json")
        self.assertIsNone(a.read())
        a.acquire()


class ConcurrentLockTest(unittest.TestCase):
    def test_only_one_of_many_threads_wins(self):
        import threading
        for stale in (False, True, False, True, True):
            with tempfile.TemporaryDirectory() as tmp:
                if stale:
                    WorldLock(tmp, clock=lambda: 0.0, pid=99).acquire()  # long-dead owner
                wins, busy = [], []
                locks = [WorldLock(tmp, pid=i) for i in range(12)]
                gate = threading.Barrier(len(locks))

                def go(lk):
                    gate.wait()
                    try:
                        lk.acquire()
                        wins.append(lk)
                    except WorldBusy:
                        busy.append(lk)
                ts = [threading.Thread(target=go, args=(lk,)) for lk in locks]
                [t.start() for t in ts]
                [t.join() for t in ts]
                holders = [lk for lk in locks if lk.mine(lk.read())]
                self.assertEqual(len(holders), 1, (stale, len(wins)))
                self.assertEqual(wins, holders)
                self.assertEqual(len(busy), len(locks) - 1)
                self.assertFalse([n for n in os.listdir(tmp) if n != "owner.json"])

    def test_stale_guard_cleanup_keeps_a_fresh_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            lk = WorldLock(tmp)
            guard = lk.path + ".takeover"
            open(guard, "w").close()
            old = time.time() - 60
            os.utime(guard, (old, old))
            lk._clean_stale_guard(guard)
            self.assertFalse(os.path.exists(guard))
            open(guard, "w").close()  # a fresh guard of another taker
            lk._clean_stale_guard(guard)
            self.assertTrue(os.path.exists(guard))
            self.assertEqual(os.listdir(tmp), ["owner.json.takeover"])

    def test_beat_does_not_overwrite_a_taker(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = WorldLock(tmp, pid=1), WorldLock(tmp, pid=2)
            a.acquire()
            os.remove(a.path)
            b.acquire()
            self.assertFalse(a.beat())
            self.assertTrue(b.mine(b.read()))


class ManagerLockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.now = 5000.0
        self.wall = 1_000_000.0
        self.running = False
        self.launches = 0

    def mgr(self, idle=30, pid=1):
        cfg = Config.from_env({"ARMS_STATE_DIR": self.tmp, "ARMS_WORLD_IDLE_STOP_MIN": str(idle)})
        wm = M.WorldManager(cfg, launcher=self.launch, sandbox_exe=lambda: "x",
                            sandbox_procs=lambda: ["WindowsSandboxRemoteSession.exe"] if self.running else [],
                            stop_os=False, clock=lambda: self.now,
                            lock=WorldLock(os.path.join(self.tmp, "world"), clock=lambda: self.wall, pid=pid))
        wm.fake_backend = FakeBackend(lambda: setattr(self, 'running', False))

        def probe():
            if self.running:
                wm._backend = wm.fake_backend
                return {"version": "t", "monitors": []}
            return None
        wm._probe = probe
        self.addCleanup(wm._quit.set)
        return wm

    def launch(self, path):
        self.launches += 1
        self.running = True

    def start(self, wm):
        with mock.patch.object(SB, "prepare"):
            return wm.start(timeout=1, poll=0.01)

    def test_second_session_gets_clear_message(self):
        a, b = self.mgr(pid=1), self.mgr(pid=2)
        self.assertEqual(self.start(a)["state"], "running")
        for call in (lambda: self.start(b), b.backend, b.stop):
            with self.assertRaises(BackendError) as cm:
                call()
            self.assertIn("in use by another session", str(cm.exception))
        self.assertEqual(self.launches, 1)
        self.wall += STALE_S + 1  # owner's heartbeat is stale: b may take over (and reuse the running world)
        self.assertEqual(self.start(b)["note"], "already running")
        self.assertEqual(self.launches, 1)

    def test_stop_releases_and_close_releases(self):
        a, b = self.mgr(pid=1), self.mgr(pid=2)
        self.start(a)
        a.stop()
        self.assertEqual(a.fake_backend.shutdowns, [False])  # guarded agent-only stop in tests
        self.assertIsNone(a._lock.read())
        self.start(b)
        b.close()
        self.assertIsNone(b._lock.read())

    def test_idle_auto_stop_only_for_world_it_started(self):
        wm = self.mgr(idle=30)
        self.start(wm)
        self.now += 29 * 60
        self.assertEqual(wm.tick(), "beat")
        wm.touch()  # an arms tool call resets the idle clock
        self.now += 29 * 60
        self.assertEqual(wm.tick(), "beat")
        self.now += 2 * 60
        self.assertEqual(wm.tick(), "stopped")
        self.assertEqual(wm.fake_backend.shutdowns, [False])
        self.assertIsNone(wm._lock.read())

        self.running = True  # a world this session did not start is never auto-stopped
        other = self.mgr(idle=1, pid=3)
        self.assertEqual(other.start(timeout=1)["note"], "already running")
        self.now += 3600
        self.assertEqual(other.tick(), "beat")
        self.assertEqual(other.fake_backend.shutdowns, [])

    def test_no_idle_stop_during_a_long_action(self):
        wm = self.mgr(idle=30)
        self.start(wm)
        wm.begin_call()  # e.g. a long recipe or wait still running
        self.now += 2 * 3600
        self.assertEqual(wm.tick(), "beat")
        self.assertEqual(wm.fake_backend.shutdowns, [])
        wm.end_call()  # the call ended: the idle clock restarts from here
        self.assertEqual(wm.tick(), "beat")
        self.now += 31 * 60
        self.assertEqual(wm.tick(), "stopped")

    def test_call_starting_just_before_the_stop_is_not_stopped(self):
        wm = self.mgr(idle=30)
        self.start(wm)
        self.now += 31 * 60
        orig = wm._inflight_mu

        class Racy:  # a call begins right as tick takes the in-flight mutex
            def __enter__(s):
                orig.acquire()
                wm._inflight += 1

            def __exit__(s, *a):
                orig.release()
        wm._inflight_mu = Racy()
        self.assertEqual(wm.tick(), "beat")
        self.assertEqual(wm.fake_backend.shutdowns, [])

    def test_session_call_wraps_in_flight(self):
        from claude_arms.tools import Session
        seen = []
        wm = self.mgr()
        s = Session(Config.from_env({"ARMS_STATE_DIR": self.tmp}), world=wm)
        s.t_doctor = lambda args: seen.append(wm._inflight) or []
        s.call("doctor", {})
        self.assertEqual((seen, wm._inflight), ([1], 0))
        s.close()

    def test_idle_zero_means_never(self):
        wm = self.mgr(idle=0)
        self.start(wm)
        self.now += 10 * 3600
        self.assertEqual(wm.tick(), "beat")
        self.assertEqual(wm.fake_backend.shutdowns, [])

    def test_env_default(self):
        self.assertEqual(Config.from_env({"ARMS_STATE_DIR": self.tmp}).world_idle_stop_min, 30)
        self.assertEqual(Config.from_env({"ARMS_STATE_DIR": self.tmp,
                                          "ARMS_WORLD_IDLE_STOP_MIN": "0"}).world_idle_stop_min, 0)


class DoctorTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def run_doc(self, **kw):
        args = dict(env={"ARMS_STATE_DIR": self.tmp}, platform="win32", version=(3, 12),
                    sandbox_exe=lambda: r"C:\Windows\System32\WindowsSandbox.exe",
                    docker=lambda: (None, ""))
        args.update(kw)
        return doctor.run_checks(**args)

    def test_all_good_and_exact_fixes(self):
        res = self.run_doc()
        self.assertFalse([c for c in res if c[0] == "fail"])
        res = self.run_doc(sandbox_exe=lambda: None, version=(3, 8))
        fails = {c[1]: c for c in res if c[0] == "fail"}
        self.assertIn("Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM",
                      fails["Windows Sandbox"][3])
        self.assertIn("Python", fails)
        text = doctor.render(res)
        self.assertIn("[FAIL] Windows Sandbox", text)
        self.assertIn("fix:", text)

    def test_owner_reported_and_read_only(self):
        lock = WorldLock(os.path.join(self.tmp, "world"), pid=4242)
        lock.acquire()
        before = sorted(os.listdir(os.path.join(self.tmp, "world")))
        res = {c[1]: c for c in self.run_doc()}
        self.assertIn("pid 4242", res["World owner"][2])
        self.assertEqual(sorted(os.listdir(os.path.join(self.tmp, "world"))), before)
        res = {c[1]: c for c in self.run_doc(clock=lambda: time.time() + STALE_S + 5)}
        self.assertIn("stale", res["World owner"][2])

    def test_docker_states(self):
        self.assertEqual({c[1]: c[0] for c in self.run_doc(docker=lambda: ("d", "29.1"))}["Docker (Linux world)"], "ok")
        self.assertEqual({c[1]: c[0] for c in self.run_doc(docker=lambda: ("d", ""))}["Docker (Linux world)"], "warn")


if __name__ == "__main__":
    unittest.main()
