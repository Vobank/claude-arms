"""The guest agent's HTTP API: auth, DNS-rebinding/CSRF defences, limits, validation."""

import argparse
import base64
import logging
import os
import secrets
import socket
import tempfile
import time
import unittest
from unittest import mock

from claude_arms.backends.fake import FakeBackend
from claude_arms.guest import server as G
from tests.helpers import http_req
from tests.pngreader import decode


class GuestHTTPTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        logging.getLogger("claude_arms.guest").setLevel(logging.CRITICAL)
        cls._delay = G.AUTH_FAIL_DELAY
        G.AUTH_FAIL_DELAY = 0.0
        cls.token = secrets.token_urlsafe(32)
        cls.backend = FakeBackend()
        cls.server = G.make_server(cls.backend, cls.token, "127.0.0.1", 0)
        cls.thread = G.serve_in_thread(cls.server)
        cls.host, cls.port = cls.server.server_address[:2]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        G.AUTH_FAIL_DELAY = cls._delay

    def req(self, method, path, token="__default__", **kw):
        if token == "__default__":
            token = self.token
        return http_req(self.host, self.port, method, path, token=token, **kw)

    def test_deeply_nested_json_is_a_clean_400(self):
        body = ("[" * 300000 + "]" * 300000).encode()
        st, _ = self.req("POST", "/v1/move", body=body)
        self.assertEqual(st, 400)

    # --- auth ---
    def test_info_with_token(self):
        st, body = self.req("GET", "/v1/info")
        self.assertEqual(st, 200)
        self.assertEqual(body["agent"], "claude-arms-guest")
        self.assertEqual(body["monitors"][0]["rect"], [0, 0, 2560, 1440])

    def test_missing_and_wrong_tokens(self):
        for tok in (None, "", "x", self.token[:-1], self.token + "a", self.token.upper(), " " + self.token[1:]):
            st, body = self.req("GET", "/v1/info", token=tok)
            self.assertEqual(st, 401, tok)
            self.assertNotIn("monitors", body or {})

    def test_wrong_scheme_and_duplicate_authorization(self):
        st, _ = self.req("GET", "/v1/info", token=None, headers={"Authorization": "Basic " + self.token})
        self.assertEqual(st, 401)
        st, _ = self.req("GET", "/v1/info", token=None, headers={"Authorization": "bearer " + self.token})
        self.assertEqual(st, 401)
        st, _ = self.req("GET", "/v1/info", token=None,
                         headers={"Authorization": ["Bearer wrong", "Bearer " + self.token]})
        self.assertEqual(st, 401)

    def test_auth_checked_before_body_is_used(self):
        st, _ = self.req("POST", "/v1/click", token="nope", body={"x": 1, "y": 1})
        self.assertEqual(st, 401)
        self.assertFalse(any(e["op"] == "click" and e["x"] == 1 for e in self.backend.log))

    # --- DNS rebinding / browsers ---
    def test_host_header_must_match(self):
        for h in ("evil.example:%d" % self.port, "localhost:%d" % self.port, "127.0.0.1",
                  "127.0.0.1:1", "", "127.0.0.1:%d.evil.example" % self.port):
            st, body = self.req("GET", "/v1/info", host_header=h)
            self.assertEqual(st, 403, h)
            self.assertIn("Host", body["error"])

    def test_duplicate_host_rejected(self):
        st, _ = self.req("GET", "/v1/info", host_header=["127.0.0.1:%d" % self.port] * 2)
        self.assertEqual(st, 403)

    def test_browser_headers_rejected_even_with_token(self):
        for h in ({"Origin": "http://127.0.0.1:%d" % self.port}, {"Origin": "null"},
                  {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Mode": "no-cors"}, {"Referer": "http://x/"}):
            st, _ = self.req("GET", "/v1/info", headers=h)
            self.assertEqual(st, 403, h)

    # --- request hygiene ---
    def test_content_type_required(self):
        st, _ = self.req("POST", "/v1/move", body={"x": 5, "y": 5}, headers={"Content-Type": "text/plain"})
        self.assertEqual(st, 415)
        st, _ = self.req("POST", "/v1/move", body={"x": 5, "y": 5},
                         headers={"Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(st, 415)

    def test_length_limits(self):
        st, _ = self.req("POST", "/v1/move", headers={"Content-Type": "application/json"})
        self.assertEqual(st, 411)
        st, _ = self.req("POST", "/v1/move", headers={"Content-Type": "application/json",
                                                       "Content-Length": str(G.MAX_BODY + 1)})
        self.assertEqual(st, 413)
        st, _ = self.req("POST", "/v1/move", headers={"Content-Type": "application/json",
                                                       "Content-Length": "-5"})
        self.assertEqual(st, 400)
        st, _ = self.req("POST", "/v1/move", headers={"Content-Type": "application/json",
                                                       "Transfer-Encoding": "chunked", "Content-Length": "2"})
        self.assertEqual(st, 400)

    def test_non_finite_numbers_are_400(self):
        for raw in (b'{"x": NaN, "y": 1}', b'{"x": 1e400, "y": 1}', b'{"x": -Infinity, "y": 1}'):
            st, body = self.req("POST", "/v1/move", body=raw)
            self.assertEqual(st, 400, raw)
        st, _ = self.req("POST", "/v1/capture", body=b'{"src": [0, 0, 1e999, 10], "width": 10, "height": 10}')
        self.assertEqual(st, 400)

    def test_bad_json(self):
        st, _ = self.req("POST", "/v1/move", body=b"{not json")
        self.assertEqual(st, 400)
        st, _ = self.req("POST", "/v1/move", body=b"[1, 2]")
        self.assertEqual(st, 400)
        st, _ = self.req("POST", "/v1/move", body=b"\xff\xfe")
        self.assertEqual(st, 400)

    def test_routes(self):
        self.assertEqual(self.req("GET", "/v1/nope")[0], 404)
        self.assertEqual(self.req("GET", "/v1/click")[0], 405)
        self.assertEqual(self.req("PUT", "/v1/click", body={})[0], 501)
        self.assertEqual(self.req("GET", "/v1/info?x=1")[0], 200)

    def test_argument_validation(self):
        cases = [("/v1/click", {"x": "1", "y": 2}), ("/v1/click", {"x": True, "y": 2}),
                 ("/v1/click", {"x": 1, "y": 2, "button": "x1"}), ("/v1/click", {"x": 1, "y": 2, "count": 9}),
                 ("/v1/click", {"x": 10 ** 9, "y": 2}), ("/v1/keys", {"combos": [["ctrl", "nokey"]]}),
                 ("/v1/keys", {"combos": "ctrl+s"}), ("/v1/keys", {"combos": []}),
                 ("/v1/type", {"text": 5}), ("/v1/type", {"text": "a\x00b"}),
                 ("/v1/capture", {"src": [0, 0, 0, 10], "width": 10, "height": 10}),
                 ("/v1/capture", {"src": [0, 0, 10, 10], "width": 100000, "height": 10}),
                 ("/v1/focus", {}), ("/v1/scroll", {"x": 1, "y": 1, "dy": 1000})]
        for path, body in cases:
            st, resp = self.req("POST", path, body=body)
            self.assertEqual(st, 400, (path, body, resp))

    # --- functionality ---
    def test_capture_png(self):
        st, body = self.req("POST", "/v1/capture", body={"src": [0, 0, 2560, 1440], "width": 64, "height": 36})
        self.assertEqual(st, 200)
        w, h, rows = decode(base64.b64decode(body["png"]))
        self.assertEqual((w, h), (64, 36))

    def test_actions_reach_backend(self):
        self.assertEqual(self.req("POST", "/v1/click", body={"x": 10, "y": 20, "button": "right", "count": 2,
                                                              "modifiers": ["Control"]})[0], 200)
        self.assertEqual(self.backend.log[-1], {"op": "click", "x": 10, "y": 20, "button": "right", "count": 2,
                                                "modifiers": ["ctrl"]})
        self.assertEqual(self.req("POST", "/v1/type", body={"text": "Привет 👋"})[0], 200)
        self.assertTrue(self.backend.typed.endswith("Привет 👋"))
        st, body = self.req("POST", "/v1/focus", body={"process": "calculatorapp.exe"})
        self.assertEqual(st, 200)
        self.assertEqual(body["window"]["title"], "Calculator")
        st, body = self.req("POST", "/v1/click", body={"x": -5000, "y": 0})
        self.assertEqual(st, 409)  # backend error: not on any monitor

    def test_shutdown_os_needs_flag(self):
        st, body = self.req("POST", "/v1/shutdown", body={"os": True})
        self.assertEqual(st, 400)


class GuestLimitsTest(unittest.TestCase):
    """Slow or piled-up connections cannot tie the agent up."""

    def setUp(self):
        logging.getLogger("claude_arms.guest").setLevel(logging.CRITICAL)
        patches = [mock.patch.object(G, "MAX_CONNECTIONS", 2), mock.patch.object(G, "READ_DEADLINE", 0.5),
                   mock.patch.object(G, "AUTH_FAIL_DELAY", 0.0)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.token = secrets.token_urlsafe(32)
        self.server = G.make_server(FakeBackend(), self.token, "127.0.0.1", 0)
        G.serve_in_thread(self.server)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.host, self.port = self.server.server_address[:2]

    def info(self):
        try:
            return http_req(self.host, self.port, "GET", "/v1/info", token=self.token)[0]
        except OSError:  # dropped connection: Windows reports an abort/reset instead of EOF
            return 0

    def test_slow_request_is_cut_off(self):
        s = socket.create_connection((self.host, self.port), timeout=5)
        try:
            s.sendall(b"GET /v1/info HTTP/1.1\r\nHost: x")  # never finishes the headers
            t0 = time.time()
            self.assertEqual(s.recv(100), b"")  # closed by the deadline, not by the 30 s idle timeout
            self.assertLess(time.time() - t0, 4)
        finally:
            s.close()

    def test_connection_limit(self):
        idle = [socket.create_connection((self.host, self.port), timeout=5) for _ in range(2)]
        try:
            time.sleep(0.1)
            self.assertEqual(self.info(), 0)  # over the limit: dropped without an answer
        finally:
            for s in idle:
                s.close()
        deadline = time.time() + 5
        while self.info() != 200:
            self.assertLess(time.time(), deadline)
            time.sleep(0.05)

    def test_auth_failures_back_off_per_address(self):
        g = G.Guest(FakeBackend(), "t" * 32)
        with mock.patch.object(G, "AUTH_FAIL_DELAY", 0.25):
            delays = [g.auth_failed("10.0.0.9") for _ in range(40)]
            self.assertEqual(g.auth_failed("10.0.0.10"), 0.0)  # another address is not slowed down
        free = G.AUTH_FREE_FAILURES
        self.assertEqual(delays[:free], [0.0] * free)  # a host retrying once after a token change is fine
        self.assertEqual(delays[free], 0.25)
        self.assertGreater(delays[-1], delays[free])
        self.assertLessEqual(max(delays), G.AUTH_FAIL_MAX_DELAY)
        self.assertEqual(g.auth_failures, 41)
        self.assertGreater(g.auth_backoff("10.0.0.9"), 0)
        self.assertEqual(g.auth_backoff("10.0.0.10"), 0)


class GuestBackoffTest(unittest.TestCase):
    """Failed authentications are answered at once (no sleeping while holding a connection slot), and
    unauthenticated connections are capped per client address."""

    def setUp(self):
        logging.getLogger("claude_arms.guest").setLevel(logging.CRITICAL)
        patches = [mock.patch.object(G, "MAX_CONNECTIONS", 4), mock.patch.object(G, "MAX_UNAUTH_PER_IP", 2),
                   mock.patch.object(G, "READ_DEADLINE", 2.0), mock.patch.object(G, "AUTH_FAIL_DELAY", 5.0),
                   mock.patch.object(G, "AUTH_FREE_FAILURES", 1)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.token = secrets.token_urlsafe(32)
        self.server = G.make_server(FakeBackend(), self.token, "127.0.0.1", 0)
        G.serve_in_thread(self.server)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.host, self.port = self.server.server_address[:2]

    def req(self, token, source=None):
        try:
            return http_req(self.host, self.port, "GET", "/v1/info", token=token, source=source)[0]
        except OSError:  # dropped connection
            return 0

    def other_source_works(self):
        try:
            s = socket.create_connection((self.host, self.port), timeout=5, source_address=("127.0.0.2", 0))
        except OSError:
            return False
        s.close()
        return True

    def test_failures_are_answered_at_once_then_429(self):
        t0 = time.time()
        statuses = [self.req("wrong") for _ in range(6)]
        self.assertLess(time.time() - t0, 3)  # nobody slept 5 s holding a slot
        self.assertEqual(statuses[:2], [401, 401])  # one free failure, then the failure that starts the back-off
        self.assertEqual(statuses[2:], [429] * 4)
        self.assertEqual(self.req(self.token), 429)  # during the back-off guesses are not even checked
        if self.other_source_works():
            self.assertEqual(self.req(self.token, source="127.0.0.2"), 200)  # other addresses are unaffected

    def test_unauthenticated_connections_are_capped_per_address(self):
        idle = [socket.create_connection((self.host, self.port), timeout=5) for _ in range(2)]
        try:
            time.sleep(0.1)
            self.assertEqual(self.req(self.token), 0)  # a third unauthenticated connection from 127.0.0.1
            if self.other_source_works():
                self.assertEqual(self.req(self.token, source="127.0.0.2"), 200)  # free slots remain for others
        finally:
            for s in idle:
                s.close()
        deadline = time.time() + 5
        while self.req(self.token) != 200:
            self.assertLess(time.time(), deadline)
            time.sleep(0.05)


class GuestErrorLoggingTest(unittest.TestCase):
    def test_dropped_connections_are_logged_quietly(self):
        server = G.make_server(FakeBackend(), secrets.token_urlsafe(32), "127.0.0.1", 0)
        self.addCleanup(server.server_close)
        guest_log = logging.getLogger("claude_arms.guest")
        self.addCleanup(guest_log.setLevel, guest_log.level)
        guest_log.setLevel(logging.INFO)  # other tests here silence it
        with mock.patch("sys.stderr") as err, self.assertLogs("claude_arms", "INFO") as logs:
            try:
                raise BrokenPipeError(10058, "socket shut down")
            except BrokenPipeError:
                server.handle_error(None, ("127.0.0.1", 5))
            try:
                raise ValueError("a real bug")
            except ValueError:
                server.handle_error(None, ("127.0.0.1", 5))
        err.write.assert_not_called()  # no traceback noise on stderr
        out = "\n".join(logs.output)
        self.assertIn("ended early (BrokenPipeError)", out)
        self.assertIn("ValueError: a real bug", out)  # other errors keep their traceback, in the log


class GuestTokenTest(unittest.TestCase):
    def test_existing_token_file_is_reused(self):
        from claude_arms.guest import __main__ as M
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"ARMS_GUEST_TOKEN": ""}):
            p = os.path.join(d, "token.txt")
            first = M._token(argparse.Namespace(token_file=p))
            M.write_token_file(p, first)
            self.assertEqual(M._token(argparse.Namespace(token_file=p)), first)
            with open(p, "w") as f:
                f.write("short")
            self.assertNotEqual(M._token(argparse.Namespace(token_file=p)), "short")

    def test_supervisor_keeps_one_token_across_restarts(self):
        from claude_arms.guest import __main__ as M
        envs = []

        def fake_call(cmd, **kw):
            envs.append(kw["env"]["ARMS_GUEST_TOKEN"])
            return 1 if len(envs) < 3 else 0  # crash twice, then exit cleanly
        with mock.patch.object(M.subprocess, "call", side_effect=fake_call), mock.patch.object(M.time, "sleep"):
            self.assertEqual(M.supervise(["--supervise", "--fake"], "k" * 43), 0)
        self.assertEqual(envs, ["k" * 43] * 3)

    def test_public_bind_warning(self):
        self.assertIsNone(G.public_bind_warning("172.20.1.5"))
        self.assertIsNone(G.public_bind_warning("192.168.1.50"))
        self.assertIn("WARNING", G.public_bind_warning("8.8.8.8"))


class GuestConfigTest(unittest.TestCase):
    def test_wildcard_bind_refused(self):
        for addr in ("0.0.0.0", "::", "224.0.0.1", "not-an-ip"):
            with self.assertRaises(ValueError):
                G.validate_bind(addr)
        self.assertEqual(G.validate_bind("172.20.1.5"), "172.20.1.5")

    def test_short_token_refused(self):
        with self.assertRaises(ValueError):
            G.Guest(FakeBackend(), "short")

    def test_handshake_file(self):
        import json
        import os
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = G.write_handshake(d, "http://127.0.0.1:5", "t" * 40, "b")
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            self.assertEqual(data["url"], "http://127.0.0.1:5")
            self.assertFalse(os.path.exists(p + ".tmp"))


class RemoteForegroundTest(unittest.TestCase):
    """The world's foreground window comes from the guest's window list (seen live: without it no typing step of a
    recipe could be recorded in the world - the foreground was always unknown)."""
    def fg(self, wins=None, exc=None):
        from unittest import mock
        from claude_arms.backends.base import BackendError
        from claude_arms.backends.remote import RemoteBackend
        be = RemoteBackend("http://127.0.0.1:9", "t" * 32)
        side = BackendError("down") if exc else None
        with mock.patch.object(RemoteBackend, "list_windows", return_value=wins, side_effect=side):
            return be.foreground_info()

    def test_the_one_foreground_window(self):
        wins = [{"title": "Home - File Explorer", "process": "explorer.exe", "foreground": False},
                {"title": "Administrator: cmd", "process": "cmd.exe", "foreground": True}]
        self.assertEqual(self.fg(wins), {"process": "cmd.exe", "title": "Administrator: cmd", "class": ""})

    def test_unknown_is_none(self):
        one = {"title": "x", "process": "cmd.exe", "foreground": True}
        for wins in ([], [dict(one, foreground=False)], [one, dict(one)], [dict(one, foreground=1)],
                     [dict(one, process="")], [dict(one, process=None)], [dict(one, title=5)]):
            self.assertIsNone(self.fg(wins), wins)
        self.assertIsNone(self.fg(exc=True))

    def test_a_dialog_and_its_owner(self):
        """Both are marked foreground (the owner via its root); the exact one is marked active."""
        owner = {"title": "notes - Notepad", "process": "notepad.exe", "foreground": True, "active": False}
        dialog = {"title": "Save As", "process": "notepad.exe", "foreground": True, "active": True}
        self.assertEqual(self.fg([owner, dialog])["title"], "Save As")
        # the real foreground window is not listed (untitled dialog): never the owner
        self.assertIsNone(self.fg([owner, dict(dialog, title="x", active=False)]))
        self.assertIsNone(self.fg([dict(owner, active=True), dialog]))  # two active entries
        self.assertIsNone(self.fg([dict(owner, active=False, foreground=True)]))
        # a mixed list (one entry without the field): the guest reports `active`, so only `active` counts
        old = {"title": "cmd", "process": "cmd.exe", "foreground": True}
        self.assertEqual(self.fg([old, dialog])["title"], "Save As")
        self.assertIsNone(self.fg([old, dict(dialog, active=False)]))


class AdvertiseTest(unittest.TestCase):
    TOKEN = "a" * 43

    def test_validation(self):
        self.assertEqual(G.validate_advertise(" 127.0.0.1:47801 "), "127.0.0.1:47801")
        self.assertEqual(G.validate_advertise("[::1]:80"), "[::1]:80")
        self.assertEqual(G.validate_advertise("192.168.1.5:9"), "192.168.1.5:9")
        for bad in ("localhost:47801", "example.com:1", "127.0.0.1", "127.0.0.1:0", "127.0.0.1:65536",
                    "127.0.0.1:x", "8.8.8.8:47801", "0.0.0.0:47801", "224.0.0.1:1", "", ":47801",
                    "127.0.0.1:47801/x", "127.0.0.1:٤٧٨٠١", "127.0.0.1:²"):
            with self.assertRaises(ValueError, msg=bad):
                G.validate_advertise(bad)

    def test_host_header_only_for_advertised_values(self):
        server = G.make_server(FakeBackend(), self.TOKEN, "127.0.0.1", 0, advertise=("127.0.0.1:47801",))
        G.serve_in_thread(server)
        try:
            host, port = server.server_address[:2]

            def get(hh):
                return http_req(host, port, "GET", "/v1/info", token=self.TOKEN, host_header=hh)[0]
            self.assertEqual(get("127.0.0.1:47801"), 200)
            self.assertEqual(get("127.0.0.1:%d" % port), 200)  # its own address keeps working
            for hh in ("127.0.0.1:47802", "127.0.0.1", "localhost:47801", "evil.example:47801", "127.0.0.2:47801"):
                self.assertEqual(get(hh), 403, hh)
        finally:
            server.shutdown()
            server.server_close()

    def test_without_advertise_nothing_changes(self):
        server = G.make_server(FakeBackend(), self.TOKEN, "127.0.0.1", 0)
        try:
            self.assertEqual(len(server.guest.allowed_hosts), 1)
        finally:
            server.server_close()

    def test_too_many_and_bad_values_refused(self):
        many = tuple("127.0.0.1:%d" % (9000 + i) for i in range(5))
        with self.assertRaises(ValueError):
            G.make_server(FakeBackend(), self.TOKEN, "127.0.0.1", 0, advertise=many)
        with self.assertRaises(ValueError):
            G.make_server(FakeBackend(), self.TOKEN, "127.0.0.1", 0, advertise=("example.com:1",))

    def run_main(self, *argv):
        import io
        from claude_arms.guest import __main__ as M
        err = io.StringIO()
        with mock.patch.object(M.sys, "stderr", err):
            return M.main(list(argv)), err.getvalue()

    def test_main_refuses_advertise_without_x11_or_fake(self):
        code, err = self.run_main("--advertise", "127.0.0.1:47801")
        self.assertEqual(code, 2)
        self.assertIn("--advertise needs --x11", err)
        code, err = self.run_main("--supervise", "--advertise", "127.0.0.1:47801")
        self.assertEqual(code, 2)

    def test_main_validates_advertise(self):
        code, err = self.run_main("--fake", "--advertise", "localhost:47801")
        self.assertEqual(code, 2)
        self.assertIn("IP address", err)
        many = []
        for i in range(5):
            many += ["--advertise", "127.0.0.1:%d" % (9000 + i)]
        code, err = self.run_main("--fake", *many)
        self.assertEqual(code, 2)
        self.assertIn("at most 4", err)

    def test_supervise_forwards_advertise(self):
        from claude_arms.guest import __main__ as M
        cmds = []
        with mock.patch.object(M.subprocess, "call", side_effect=lambda cmd, **kw: cmds.append(cmd) or 0), \
                mock.patch.dict(os.environ, {"ARMS_GUEST_TOKEN": "k" * 43}):
            code = M.main(["--supervise", "--fake", "--advertise", "127.0.0.1:47801"])
        self.assertEqual(code, 0)
        self.assertIn("--advertise", cmds[0])
        self.assertEqual(cmds[0][cmds[0].index("--advertise") + 1], "127.0.0.1:47801")
        self.assertNotIn("--supervise", cmds[0])


if __name__ == "__main__":
    unittest.main()
