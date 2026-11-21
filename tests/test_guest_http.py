"""The guest agent's HTTP API: auth, DNS-rebinding/CSRF defences, limits, validation."""

import base64
import logging
import secrets
import unittest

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


if __name__ == "__main__":
    unittest.main()
