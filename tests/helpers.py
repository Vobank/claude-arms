"""Shared test helpers: raw HTTP, guest subprocesses, an MCP client over stdio."""

import json
import os
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def raw_http(host, port, request_bytes, timeout=10, source=None):
    """Send raw bytes (from local address ``source`` if given), return (status, headers_text, body_bytes)."""
    s = socket.create_connection((host, port), timeout=timeout, source_address=(source, 0) if source else None)
    try:
        s.sendall(request_bytes)
        chunks = []
        while True:
            try:
                b = s.recv(65536)
            except ConnectionResetError:
                break
            if not b:
                break
            chunks.append(b)
    finally:
        s.close()
    data = b"".join(chunks)
    head, _, body = data.partition(b"\r\n\r\n")
    status_line = head.split(b"\r\n", 1)[0].decode("latin-1")
    status = int(status_line.split()[1]) if status_line else 0
    return status, head.decode("latin-1"), body


def http_req(host, port, method, path, token=None, body=None, headers=None, host_header=None, source=None):
    hdrs = {"Host": host_header if host_header is not None else "%s:%d" % (host, port)}
    if token is not None:
        hdrs["Authorization"] = "Bearer " + token
    data = b""
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
        hdrs["Content-Length"] = str(len(data))
    hdrs.update(headers or {})
    lines = ["%s %s HTTP/1.1" % (method, path)]
    for k, v in hdrs.items():
        if v is None:
            continue
        if isinstance(v, list):
            lines += ["%s: %s" % (k, x) for x in v]
        else:
            lines.append("%s: %s" % (k, v))
    req = ("\r\n".join(lines) + "\r\n\r\n").encode("utf-8") + data
    status, head, raw = raw_http(host, port, req, source=source)
    try:
        payload = json.loads(raw.decode("utf-8")) if raw else None
    except ValueError:
        payload = raw
    return status, payload


def env_for_tests(extra=None):
    env = dict(os.environ)
    for k in list(env):
        if k.startswith("ARMS_"):
            del env[k]
    env["PYTHONPATH"] = ROOT
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.update(extra or {})
    return env


def start_fake_guest(exchange, timeout=20):
    """Start ``python -m claude_arms.guest --fake`` on loopback; return (proc, url, token)."""
    os.makedirs(exchange, exist_ok=True)
    hs = os.path.join(exchange, "guest.json")
    try:
        os.remove(hs)
    except FileNotFoundError:
        pass
    proc = subprocess.Popen([sys.executable, "-m", "claude_arms.guest", "--fake", "--bind", "127.0.0.1",
                             "--port", "0", "--exchange", exchange],
                            cwd=ROOT, env=env_for_tests(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.exists(hs):
            try:
                with open(hs, encoding="utf-8") as f:
                    d = json.load(f)
                return proc, d["url"], d["token"]
            except (OSError, ValueError):
                pass
        if proc.poll() is not None:
            raise RuntimeError("guest exited with %s" % proc.returncode)
        time.sleep(0.05)
    proc.kill()
    raise RuntimeError("guest did not start")


def stop(proc):
    if proc and proc.poll() is None:
        proc.kill()
        proc.wait(10)


class MCPClient:
    """Drive ``python -m claude_arms`` over stdio like Claude Code does."""

    def __init__(self, env_extra=None):
        self.proc = subprocess.Popen([sys.executable, "-m", "claude_arms"], cwd=ROOT,
                                     env=env_for_tests(env_extra), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.next_id = 1

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj).encode("utf-8") + b"\n")
        self.proc.stdin.flush()

    def send_raw(self, data):
        self.proc.stdin.write(data)
        self.proc.stdin.flush()

    def recv(self):
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError("server closed stdout; stderr: %s" % self.proc.stderr.read().decode("utf-8", "replace"))
        return json.loads(line.decode("utf-8"))

    def request(self, method, params=None):
        msg = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            msg["params"] = params
        self.next_id += 1
        self.send(msg)
        resp = self.recv()
        assert resp.get("id") == msg["id"], resp
        return resp

    def initialize(self):
        r = self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                        "clientInfo": {"name": "tests", "version": "0"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return r

    def call(self, name, args=None):
        r = self.request("tools/call", {"name": name, "arguments": args or {}})
        if "error" in r:
            raise AssertionError("protocol error: %s" % r["error"])
        return r["result"]

    def close(self):
        try:
            self.proc.stdin.close()
            self.proc.wait(10)
        except Exception:
            self.proc.kill()
        for s in (self.proc.stdout, self.proc.stderr):
            try:
                s.close()
            except Exception:
                pass


def text_of(result):
    return "\n".join(c["text"] for c in result["content"] if c["type"] == "text")


def images_of(result):
    import base64
    return [base64.b64decode(c["data"]) for c in result["content"] if c["type"] == "image"]
