"""The guest agent: a small authenticated HTTP API that executes screenshots and input
on the desktop it runs on (inside Windows Sandbox, a VM, or for tests a fake backend).

Security model (see SECURITY.md):

* binds to one specific interface address, never a wildcard address;
* every request needs ``Authorization: Bearer <token>`` (256-bit random token,
  constant-time comparison, throttled failures);
* the ``Host`` header must be exactly the bound ``ip:port`` (defeats DNS rebinding);
* requests carrying ``Origin`` / ``Sec-Fetch-*`` headers are rejected (browsers only);
* POST bodies must be ``application/json`` with a ``Content-Length`` of at most 1 MiB;
* one request per connection, 30 s socket timeout, the whole request (headers + body) must
  arrive within ``READ_DEADLINE`` s, at most ``MAX_CONNECTIONS`` connections at once and at
  most ``MAX_UNAUTH_PER_IP`` not-yet-authenticated ones per client address;
* one desktop action at a time; failed authentications back off exponentially per client
  address: they are answered at once (401), and while an address is backing off its requests
  get 429 without the token even being checked - nobody sleeps while holding a connection slot.
"""

from __future__ import annotations

import base64
import hmac
import ipaddress
import json
import logging
import math
import ntpath
import os
import socket
import socketserver
import subprocess
import sys
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import __version__, keys as K, uia
from ..backends.base import BUTTONS, Backend, BackendError
from ..geometry import GeometryError, Rect
from ..safety import SafetyError, check_ui_window

log = logging.getLogger("claude_arms.guest")

MAX_BODY = 1024 * 1024
COORD_LIMIT = 1_000_000
MAX_CAPTURE_SIDE = 16384
AUTH_FREE_FAILURES = 3      # failures per address (within the window) before the back-off starts
AUTH_FAIL_DELAY = 0.25      # s, first back-off
AUTH_FAIL_MAX_DELAY = 5.0   # s, cap of the back-off
AUTH_FAIL_WINDOW = 60.0     # s over which failures count towards the back-off
MAX_CONNECTIONS = 8
MAX_UNAUTH_PER_IP = 3       # connections per client address that have not authenticated yet
READ_DEADLINE = 20.0        # s to send the complete request


class BadRequest(ValueError):
    pass


class NotFound(Exception):
    pass


# --- argument validation (never trust the caller) ------------------------------------

SANDBOX_ACCOUNT = "wdagutilityaccount"


def _process_account() -> str:
    """The account this process really runs as (from its token, not from spoofable environment variables)."""
    if sys.platform != "win32":
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        buf = ctypes.create_unicode_buffer(257)
        size = wintypes.DWORD(len(buf))
        if ctypes.windll.advapi32.GetUserNameW(buf, ctypes.byref(size)):
            return buf.value
    except (OSError, AttributeError, ValueError):
        pass
    return ""


def running_in_windows_sandbox() -> bool:
    """Windows Sandbox always logs in as WDAGUtilityAccount; a real desktop never does.

    Both the environment and the process token must say so: an inherited or hand-set USERNAME alone is not
    enough to let the guest power a machine off.
    """
    return (os.environ.get("USERNAME", "").lower() == SANDBOX_ACCOUNT
            and _process_account().lower() == SANDBOX_ACCOUNT)


def _int(d: Dict, key: str, default: Any = None, lo: int = -COORD_LIMIT, hi: int = COORD_LIMIT) -> int:
    v = d.get(key, default)
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise BadRequest("%s must be a number" % key)
    if isinstance(v, float) and not math.isfinite(v):
        raise BadRequest("%s must be a finite number" % key)
    v = int(v)
    if not lo <= v <= hi:
        raise BadRequest("%s out of range" % key)
    return v


def _str(d: Dict, key: str, required: bool = True, max_len: int = 1000) -> Optional[str]:
    v = d.get(key)
    if v is None and not required:
        return None
    if not isinstance(v, str):
        raise BadRequest("%s must be a string" % key)
    if len(v) > max_len:
        raise BadRequest("%s too long" % key)
    return v


def _button(d: Dict) -> str:
    b = d.get("button", "left")
    if b not in BUTTONS:
        raise BadRequest("button must be one of %s" % ", ".join(BUTTONS))
    return b


def _names(seq: Any, what: str):
    if not isinstance(seq, list) or not all(isinstance(s, str) for s in seq):
        raise BadRequest("%s must be a list of key names" % what)
    return [K.canonical(s) for s in seq]


# --- routes ---------------------------------------------------------------------------

def r_info(g: "Guest", body: Dict) -> Dict:
    x, y = g.backend.cursor_pos()
    return {"agent": "claude-arms-guest", "version": __version__, "backend": g.backend.name,
            "boot_id": g.boot_id, "monitors": [m.to_dict() for m in g.backend.monitors()],
            "cursor": [x, y], "dpi_awareness": getattr(g.backend, "dpi_mode", None),
            "project_mount": (os.path.isdir("/project") if sys.platform != "win32" else None)}


def r_capture(g: "Guest", body: Dict) -> Dict:
    src = body.get("src")
    if not isinstance(src, list) or len(src) != 4:
        raise BadRequest("src must be [x, y, w, h]")
    rect = Rect(*[_int({"v": v}, "v") for v in src])
    w = _int(body, "width", lo=1, hi=MAX_CAPTURE_SIDE)
    h = _int(body, "height", lo=1, hi=MAX_CAPTURE_SIDE)
    if rect.w <= 0 or rect.h <= 0:
        raise BadRequest("empty capture rectangle")
    cap = g.backend.capture(rect, w, h, bool(body.get("cursor", True)))
    return {"png": base64.b64encode(cap.png).decode("ascii"), "width": cap.width, "height": cap.height,
            "blank": cap.blank}


def r_move(g: "Guest", body: Dict) -> Dict:
    g.backend.move(_int(body, "x"), _int(body, "y"))
    return {"ok": True}


def r_click(g: "Guest", body: Dict) -> Dict:
    mods = _names(body.get("modifiers", []), "modifiers")
    g.backend.click(_int(body, "x"), _int(body, "y"), _button(body), _int(body, "count", 1, 1, 3), mods)
    return {"ok": True}


def r_drag(g: "Guest", body: Dict) -> Dict:
    g.backend.drag(_int(body, "x1"), _int(body, "y1"), _int(body, "x2"), _int(body, "y2"), _button(body))
    return {"ok": True}


def r_scroll(g: "Guest", body: Dict) -> Dict:
    g.backend.scroll(_int(body, "x"), _int(body, "y"), _int(body, "dx", 0, -100, 100), _int(body, "dy", 0, -100, 100))
    return {"ok": True}


def r_keys(g: "Guest", body: Dict) -> Dict:
    combos = body.get("combos")
    if not isinstance(combos, list) or not combos or len(combos) > K.MAX_COMBOS:
        raise BadRequest("combos must be a non-empty list of key-name lists")
    g.backend.press_keys([_names(c, "combo") for c in combos])
    return {"ok": True}


def r_type(g: "Guest", body: Dict) -> Dict:
    text = _str(body, "text", max_len=K.MAX_TEXT)
    g.backend.type_text(text)
    return {"ok": True, "chars": len(text)}


def r_windows(g: "Guest", body: Dict) -> Dict:
    return {"windows": g.backend.list_windows()}


def r_focus(g: "Guest", body: Dict) -> Dict:
    title = _str(body, "title", required=False)
    process = _str(body, "process", required=False, max_len=260)
    if not title and not process:
        raise BadRequest("title or process required")
    return {"window": g.backend.focus_window(title, process)}


def r_elements(g: "Guest", body: Dict) -> Dict:
    """The UI elements of a window of this desktop (read-only). Windows' security prompts and the agent's own
    windows are refused here already (the shell rule is a host rule: the world may use its shells)."""
    try:
        query = uia.normalize_query(body.get("query"))
    except ValueError as e:
        raise BadRequest(str(e))
    own = os.getpid()
    return g.backend.ui_elements(query, window_check=lambda info: check_ui_window(info, False, own))


def r_element_at_point(g: "Guest", body: Dict) -> Dict:
    """Whether the element at a screen point of this desktop is the given element (by RuntimeId) or below it through passive (Text / Image) elements only. Read-only."""
    rid = body.get("runtime_id")
    ok_int = lambda v: isinstance(v, int) and not isinstance(v, bool)  # noqa: E731
    if not (isinstance(rid, list) and 0 < len(rid) <= 16 and all(ok_int(v) for v in rid)):
        raise BadRequest("runtime_id must be a list of 1..16 integers")
    x, y = body.get("x"), body.get("y")
    if not (ok_int(x) and ok_int(y) and abs(x) < 1 << 24 and abs(y) < 1 << 24):
        raise BadRequest("x and y must be integers")
    exact = body.get("exact", False)
    if not isinstance(exact, bool):
        raise BadRequest("exact must be a boolean")
    eid = body.get("element_id")
    if not (uia.valid_id(eid) and uia.runtime_id_from_id(eid) == rid):
        raise BadRequest("element_id must be an element id whose runtime id is runtime_id")
    # "exact", the checked runtime id, "passive" (descendants count only through Text / Image elements) and the id
    # whose identity hash was compared (this guest's own key: ids are per process) are echoed: an old guest runs a
    # weaker check and echoes less
    return {"match": bool(g.backend.element_at_point_matches(rid, x, y, exact=exact, element_id=eid)), "exact": exact,
            "runtime_id": list(rid), "passive": True, "element_id": eid}


def r_shutdown(g: "Guest", body: Dict) -> Dict:
    want_os = bool(body.get("os"))
    if want_os and not g.allow_os_shutdown:
        raise BadRequest("this guest was not started with --allow-os-shutdown; only the agent will stop")
    threading.Thread(target=g.shutdown_soon, args=(want_os,), daemon=True).start()
    return {"ok": True, "os": want_os}


def r_fake_log(g: "Guest", body: Dict) -> Dict:
    log_ = getattr(g.backend, "log", None)
    if g.backend.name != "fake" or log_ is None:
        raise NotFound()
    return {"log": list(log_), "typed": getattr(g.backend, "typed", "")}


ROUTES: Dict[Tuple[str, str], Callable[["Guest", Dict], Dict]] = {
    ("GET", "/v1/info"): r_info,
    ("POST", "/v1/capture"): r_capture,
    ("POST", "/v1/move"): r_move,
    ("POST", "/v1/click"): r_click,
    ("POST", "/v1/drag"): r_drag,
    ("POST", "/v1/scroll"): r_scroll,
    ("POST", "/v1/keys"): r_keys,
    ("POST", "/v1/type"): r_type,
    ("GET", "/v1/windows"): r_windows,
    ("POST", "/v1/focus"): r_focus,
    ("POST", "/v1/elements"): r_elements,
    ("POST", "/v1/element_at_point"): r_element_at_point,
    ("POST", "/v1/shutdown"): r_shutdown,
    ("GET", "/v1/_fake/log"): r_fake_log,
}


class Guest:
    """State shared by all request handlers."""

    def __init__(self, backend: Backend, token: str, allow_os_shutdown: bool = False) -> None:
        if not token or len(token) < 32:
            raise ValueError("token must be at least 32 characters")
        self.backend = backend
        self._token = token.encode("utf-8")
        self.allow_os_shutdown = allow_os_shutdown
        self.lock = threading.Lock()
        self.boot_id = uuid.uuid4().hex
        self.allowed_hosts = set()  # filled in by the server once bound
        self.auth_failures = 0
        self._failures: Dict[str, List[float]] = {}  # client address -> recent failure times
        self._blocked_until: Dict[str, float] = {}   # client address -> monotonic time its back-off ends
        self._fail_lock = threading.Lock()
        self.server: Optional["GuestHTTPServer"] = None
        self.exit_code = 0

    def check_auth(self, header: Optional[str]) -> bool:
        if not header or not header.startswith("Bearer "):
            return False
        supplied = header[len("Bearer "):].strip().encode("utf-8", "replace")
        return hmac.compare_digest(supplied, self._token)

    def auth_backoff(self, ip: str) -> float:
        """Seconds until ``ip`` may try to authenticate again (0 = now)."""
        with self._fail_lock:
            return max(0.0, self._blocked_until.get(ip, 0.0) - time.monotonic())

    def auth_failed(self, ip: str = "?") -> float:
        """Count a failed authentication from ``ip``; return its back-off in seconds (0 = none yet).

        Nothing sleeps: the request is answered at once, and requests from ``ip`` during the back-off
        get 429 without their token being checked, so guessing does not go faster by waiting less.
        """
        with self._fail_lock:
            self.auth_failures += 1
            now = time.monotonic()
            recent = [t for t in self._failures.get(ip, []) if now - t < AUTH_FAIL_WINDOW][-100:]
            recent.append(now)
            self._failures[ip] = recent
            n = len(recent)
            delay = 0.0
            if n > AUTH_FREE_FAILURES:
                doublings = min((n - AUTH_FREE_FAILURES - 1) // 5, 10)
                delay = min(AUTH_FAIL_MAX_DELAY, AUTH_FAIL_DELAY * (2 ** doublings))
            if delay > 0:
                self._blocked_until[ip] = now + delay
            if len(self._failures) > 1024:  # many addresses: forget the ones that have gone quiet
                for addr in [a for a, ts in self._failures.items() if now - ts[-1] >= AUTH_FAIL_WINDOW]:
                    self._failures.pop(addr, None)
                    self._blocked_until.pop(addr, None)
            return delay

    def shutdown_soon(self, os_shutdown: bool) -> None:
        time.sleep(0.3)  # let the response reach the host first
        if os_shutdown and getattr(self.backend, "name", "") == "fake":
            log.error("refusing to shut down the OS: the fake backend (tests) never touches the real machine")
        elif os_shutdown and not running_in_windows_sandbox():
            # Safety: the tests start this agent on the real host with --allow-os-shutdown, and the host
            # was being powered off by them. Only ever shut down the OS inside Windows Sandbox.
            log.error("refusing to shut down the OS: not running inside Windows Sandbox")
        elif os_shutdown:
            log.info("shutting down the guest OS on request")
            # Full path: never pick up a shutdown.exe from the working directory or PATH.
            exe = ntpath.join(os.environ.get("SystemRoot") or "C:\\Windows", "System32", "shutdown.exe")
            try:
                subprocess.Popen([exe, "/s", "/t", "0"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            except OSError as e:
                log.error("shutdown failed: %s", e)
        else:
            log.info("stopping the agent on request")
        if self.server is not None:
            self.server.shutdown()


class Handler(BaseHTTPRequestHandler):
    server_version = "claude-arms-guest"
    sys_version = ""
    timeout = 30
    protocol_version = "HTTP/1.0"

    def version_string(self) -> str:
        return "claude-arms-guest"

    def setup(self) -> None:
        super().setup()
        # The 30 s socket timeout applies per read; this caps the whole request (slowloris).
        self._deadline = threading.Timer(READ_DEADLINE, self._cut_off)
        self._deadline.daemon = True
        self._deadline.start()

    def _cut_off(self) -> None:
        log.warning("request from %s took longer than %.0f s to arrive; closing", self.client_address[0],
                    READ_DEADLINE)
        try:
            self.connection.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass

    def finish(self) -> None:
        self._deadline.cancel()
        try:
            super().finish()
        except OSError:
            pass

    def log_message(self, fmt: str, *args: Any) -> None:
        log.info("%s %s", self.client_address[0], fmt % args)

    def do_GET(self) -> None:
        self._handle("GET")

    def do_POST(self) -> None:
        self._handle("POST")

    def _send(self, status: int, payload: Dict, extra: Optional[Dict[str, str]] = None) -> None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def _handle(self, method: str) -> None:
        g: Guest = self.server.guest  # type: ignore[attr-defined]
        self.close_connection = True
        hosts = self.headers.get_all("Host") or []
        if len(hosts) != 1 or hosts[0].strip().lower() not in g.allowed_hosts:
            return self._send(403, {"error": "bad Host header"})
        if any(self.headers.get(h) is not None for h in ("Origin", "Sec-Fetch-Site", "Sec-Fetch-Mode", "Referer")):
            return self._send(403, {"error": "browser / cross-origin requests are not allowed"})
        ip = self.client_address[0]
        wait = g.auth_backoff(ip)
        if wait > 0:
            return self._send(429, {"error": "too many failed authentications from this address; retry later"},
                              {"Retry-After": str(max(1, int(math.ceil(wait))))})
        if len(self.headers.get_all("Authorization") or []) > 1 or not g.check_auth(self.headers.get("Authorization")):
            delay = g.auth_failed(ip)
            if g.auth_failures == 1 or g.auth_failures % 20 == 0:
                log.warning("rejected request with bad or missing token from %s (%d failures so far)",
                            ip, g.auth_failures)
            extra = {"WWW-Authenticate": "Bearer"}
            if delay > 0:
                extra["Retry-After"] = str(max(1, int(math.ceil(delay))))
            return self._send(401, {"error": "missing or invalid bearer token"}, extra)
        self.server.authenticated(self.request)  # type: ignore[attr-defined]
        path = self.path.split("?", 1)[0]
        route = ROUTES.get((method, path))
        if route is None:
            known = any(p == path for (_, p) in ROUTES)
            return self._send(405 if known else 404, {"error": "method not allowed" if known else "not found"})
        body: Dict = {}
        if method == "POST":
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return self._send(415, {"error": "Content-Type must be application/json"})
            if self.headers.get("Transfer-Encoding") is not None:
                return self._send(400, {"error": "chunked bodies are not supported"})
            length_s = self.headers.get("Content-Length")
            if length_s is None:
                return self._send(411, {"error": "Content-Length required"})
            try:
                length = int(length_s)
            except ValueError:
                return self._send(400, {"error": "bad Content-Length"})
            if length < 0:
                return self._send(400, {"error": "bad Content-Length"})
            if length > MAX_BODY:
                return self._send(413, {"error": "request body too large (max %d bytes)" % MAX_BODY})
            raw = self.rfile.read(length)
            try:
                body = json.loads(raw.decode("utf-8")) if raw else {}
            except (UnicodeDecodeError, ValueError, RecursionError):
                return self._send(400, {"error": "body is not valid JSON"})
            if not isinstance(body, dict):
                return self._send(400, {"error": "body must be a JSON object"})
        self._deadline.cancel()  # the request is complete; actions themselves may take longer
        try:
            with g.lock:
                result = route(g, body)
        except NotFound:
            return self._send(404, {"error": "not found"})
        except (BadRequest, K.KeySpecError, GeometryError) as e:
            return self._send(400, {"error": str(e)})
        except SafetyError as e:  # a refusal on safety grounds (422), not a failure (409)
            return self._send(422, {"error": str(e)})
        except BackendError as e:
            return self._send(409, {"error": str(e)})
        except Exception:
            log.error("internal error in %s %s:\n%s", method, path, traceback.format_exc())
            return self._send(500, {"error": "internal error in the guest agent (see guest.log)"})
        self._send(200, result)


class GuestHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows SO_REUSEADDR would let another process steal the port
    request_queue_size = 16

    def __init__(self, addr: Tuple[str, int], guest: Guest, advertise: Tuple[str, ...] = ()) -> None:
        self.guest = guest
        guest.server = self
        self._slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
        self._unauth: Dict[str, int] = {}  # client address -> connections not authenticated yet
        self._unauth_req: Dict[Any, str] = {}  # request socket -> its address, until it authenticates
        self._unauth_lock = threading.Lock()
        host = addr[0]
        self.address_family = socket.AF_INET6 if ":" in host else socket.AF_INET
        super().__init__(addr, Handler)
        ip, port = self.server_address[0], self.server_address[1]
        hp = "[%s]" % ip if ":" in ip else ip
        guest.allowed_hosts = {("%s:%d" % (hp, port)).lower()}
        if port == 80:
            guest.allowed_hosts.add(hp.lower())
        guest.allowed_hosts.update(advertise)  # exact, already validated ip:port values (--advertise)

    def handle_error(self, request, client_address) -> None:
        """A client that went away (or was cut off by the request deadline) is routine, not a traceback on
        stderr; anything else goes to the log with its traceback."""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, socket.timeout, TimeoutError)):
            log.info("connection from %s ended early (%s)", client_address[0], type(exc).__name__)
            return
        log.error("error handling a request from %s:\n%s", client_address[0], traceback.format_exc())

    def process_request(self, request, client_address) -> None:
        ip = client_address[0]
        with self._unauth_lock:
            over = self._unauth.get(ip, 0) >= MAX_UNAUTH_PER_IP
            if not over:
                self._unauth[ip] = self._unauth.get(ip, 0) + 1
                self._unauth_req[request] = ip
        if over:
            log.warning("more than %d unauthenticated connections from %s; dropping one", MAX_UNAUTH_PER_IP, ip)
            self.shutdown_request(request)
            return
        if not self._slots.acquire(blocking=False):
            self.authenticated(request)
            log.warning("more than %d connections at once; dropping one from %s", MAX_CONNECTIONS, ip)
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.authenticated(request)
            self._slots.release()
            raise

    def authenticated(self, request) -> None:
        """The connection authenticated (or ended): it no longer counts against its address's cap."""
        with self._unauth_lock:
            ip = self._unauth_req.pop(request, None)
            if ip is not None:
                n = self._unauth.get(ip, 1) - 1
                if n > 0:
                    self._unauth[ip] = n
                else:
                    self._unauth.pop(ip, None)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.authenticated(request)
            self._slots.release()

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # Not HTTPServer.server_bind: it calls getfqdn(), which can stall for seconds on Windows.
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = host
        self.server_port = port

    @property
    def url(self) -> str:
        ip, port = self.server_address[0], self.server_address[1]
        return "http://%s:%d" % ("[%s]" % ip if ":" in ip else ip, port)


def validate_bind(addr: str) -> str:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        raise ValueError("--bind must be an IP address (or 'auto'), got %r" % addr)
    if ip.is_unspecified:
        raise ValueError("refusing to bind to %s (all interfaces). Bind to the one interface the host "
                         "uses to reach this machine, e.g. --bind auto or --bind 172.20.1.5" % addr)
    if ip.is_multicast:
        raise ValueError("cannot bind to a multicast address")
    return str(ip)


def public_bind_warning(addr: str) -> Optional[str]:
    """A loud warning if the agent is about to listen on an address that is not private."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return None
    if ip.is_private or ip.is_loopback:
        return None
    return ("WARNING: %s is NOT a private address. Anyone who can reach it on the network can try to drive this "
            "desktop (the token is the only protection). Bind to the private address the host uses to reach this "
            "machine instead (--bind <ip>), or put the VM on a private/host-only network." % addr)


def detect_interface_ip() -> str:
    """The address of the interface that holds the default route (no packets are sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # TEST-NET-1; UDP connect only selects a route
        ip = s.getsockname()[0]
    except OSError as e:
        raise RuntimeError("cannot determine this machine's network address (%s). Is networking enabled? "
                           "Pass --bind <ip>." % e)
    finally:
        s.close()
    if ip.startswith("0.") or ip == "127.0.0.1":
        raise RuntimeError("no usable network interface found; pass --bind <ip>")
    return ip


def write_handshake(exchange: str, url: str, token: str, boot_id: str) -> str:
    os.makedirs(exchange, exist_ok=True)
    path = os.path.join(exchange, "guest.json")
    tmp = path + ".tmp"
    data = {"url": url, "token": token, "pid": os.getpid(), "version": __version__, "boot_id": boot_id,
            "started": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)
    return path


MAX_ADVERTISE = 4


def validate_advertise(value: str) -> str:
    """``--advertise HOST:PORT``: one more exact ``Host`` header value the agent answers to (the loopback port a
    container runtime publishes, ``127.0.0.1:47801``). An IP literal and a port only - never a name (a name
    could be rebound) - and a loopback or private address: a public one would widen the DNS-rebinding defence
    for nothing. Returns the lower-cased ``ip:port`` (``[ip]:port`` for IPv6)."""
    text = (value or "").strip().lower()
    host, sep, port_s = text.rpartition(":")
    if not sep or not (port_s.isascii() and port_s.isdigit()) or not 1 <= int(port_s) <= 65535 or len(port_s) > 5:
        raise ValueError("--advertise must be IP:PORT, e.g. 127.0.0.1:47801 (got %r)" % value)
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        raise ValueError("--advertise must use an IP address, not a host name (got %r)" % value)
    if ip.is_unspecified or ip.is_multicast or not (ip.is_loopback or ip.is_private):
        raise ValueError("--advertise %s is not a loopback or private address; it names the address the host "
                         "uses to reach this agent through a published port, which is never a public one" % value)
    hp = "[%s]" % ip if ip.version == 6 else str(ip)
    return "%s:%d" % (hp, int(port_s))


def make_server(backend: Backend, token: str, bind: str, port: int,
                allow_os_shutdown: bool = False, advertise: Tuple[str, ...] = ()) -> GuestHTTPServer:
    if len(advertise) > MAX_ADVERTISE:
        raise ValueError("at most %d --advertise values" % MAX_ADVERTISE)
    checked = tuple(validate_advertise(a) for a in advertise)
    guest = Guest(backend, token, allow_os_shutdown)
    return GuestHTTPServer((validate_bind(bind), port), guest, checked)


def serve_in_thread(server: GuestHTTPServer) -> threading.Thread:
    t = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
    t.start()
    return t


def _stderr_ok() -> bool:
    return sys.stderr is not None
