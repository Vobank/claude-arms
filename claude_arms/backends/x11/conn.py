"""A synchronous X11 client connection over a unix or TCP socket (standard library only).

One request at a time: requests that have a reply wait for it; requests without one are checked for errors with a
round trip (:meth:`Connection.sync`). Events are read and dropped (this client selects none, but the server still
sends some, e.g. MappingNotify after a keyboard remap).
"""

from __future__ import annotations

import os
import socket
import threading
import time
from typing import Callable, Dict, Optional

from . import proto as P

CONNECT_TIMEOUT = 5.0
IO_TIMEOUT = 15.0       # s without a single byte from the server
REQUEST_DEADLINE = 30.0  # s for the whole answer to one request (a full-screen GetImage band on a slow link fits)
MAX_SKIPPED = 10000     # unrelated packets (events, stale replies, other errors) skipped while waiting for one answer


def _recv_into(sock: socket.socket, view: memoryview, deadline: Optional[float] = None,
               io_timeout: float = IO_TIMEOUT) -> None:
    """Fill ``view`` completely; ``deadline`` is a time.monotonic() value."""
    n = len(view)
    got = 0
    while got < n:
        if deadline is not None:
            left = deadline - time.monotonic()
            if left <= 0:
                raise P.XProtocolError("the X server took too long to answer")
            sock.settimeout(min(io_timeout, left))
        try:
            k = sock.recv_into(view[got:got + min(n - got, 1 << 20)])
        except socket.timeout:
            raise P.XProtocolError("the X server took too long to answer")
        if not k:
            raise P.XProtocolError("the X server closed the connection")
        got += k


def _recv_exact(sock: socket.socket, n: int, deadline: Optional[float] = None,
                io_timeout: float = IO_TIMEOUT) -> bytearray:
    buf = bytearray(n)
    _recv_into(sock, memoryview(buf), deadline, io_timeout)
    return buf


def _hostname() -> str:
    try:
        return socket.gethostname()
    except OSError:
        return ""


def open_socket(display: P.Display, timeout: float = CONNECT_TIMEOUT) -> socket.socket:
    """The socket for ``display``: its unix socket (filesystem path, then the Linux abstract name), else TCP
    6000 + n."""
    if display.unix:
        if not hasattr(socket, "AF_UNIX"):
            raise P.XProtocolError("unix sockets are not available here; use DISPLAY=host:n for TCP")
        path = display.path or "/tmp/.X11-unix/X%d" % display.number
        candidates = [path]
        if not display.path and os.name == "posix":
            candidates.append("\0" + path)  # Linux abstract namespace (what Xlib tries first)
        last: Optional[OSError] = None
        for p in candidates:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(timeout)
            try:
                s.connect(p)
                return s
            except OSError as e:
                last = e
                s.close()
        raise P.XProtocolError("cannot connect to the X server at %s (%s)" % (path, last))
    try:
        return socket.create_connection((display.host, 6000 + display.number), timeout=timeout)
    except OSError as e:
        raise P.XProtocolError("cannot connect to the X server at %s:%d (%s)"
                               % (display.host, 6000 + display.number, e))


def read_cookie(display: P.Display, sock: socket.socket, env: Optional[Dict[str, str]] = None):
    """(name, data) from the Xauthority file for this connection, or (b"", b"") (then the server must allow it)."""
    try:
        with open(P.xauthority_path(env), "rb") as f:
            entries = P.parse_xauthority(f.read(1 << 20))
    except (OSError, P.XProtocolError):
        return b"", b""
    peer = None
    if not display.unix:
        try:
            ip = sock.getpeername()[0]
            fam = socket.AF_INET6 if ":" in ip else socket.AF_INET
            peer = socket.inet_pton(fam, ip)
        except (OSError, ValueError):
            peer = None
    return P.find_cookie(entries, display, _hostname(), peer)


class Connection:
    """One X connection. ``sock`` is connected and has not sent anything yet."""

    def __init__(self, sock: socket.socket, auth_name: bytes = b"", auth_data: bytes = b"",
                 timeout: float = IO_TIMEOUT) -> None:
        self.sock = sock
        self.timeout = timeout
        self.sock.settimeout(timeout)
        self.deadline = REQUEST_DEADLINE
        self.lock = threading.RLock()
        self.seq = 0
        self.closed = False
        self.on_event: Optional[Callable[[bytes], None]] = None
        self._errors: Dict[int, P.XError] = {}
        try:
            sock.sendall(P.setup_request(auth_name, auth_data))
            deadline = time.monotonic() + REQUEST_DEADLINE
            head = bytes(_recv_exact(sock, 8, deadline, timeout))
            status, extra = P.setup_reply_header(head)
            body = bytes(_recv_exact(sock, extra, deadline, timeout)) if extra else b""
        except P.XProtocolError:
            self.close()
            raise
        except (OSError, socket.timeout) as e:
            self.close()
            raise P.XProtocolError("X connection setup failed (%s)" % e)
        if status != 1:
            self.close()
            raise P.XProtocolError("the X server refused the connection: %s"
                                   % P.setup_failure_reason(head, body))
        try:
            self.setup = P.parse_setup(head, body)
        except Exception:
            self.close()
            raise
        self.screen = self.setup.screens[0]
        self._atoms: Dict[str, int] = {}
        self._extensions: Dict[str, tuple] = {}

    @classmethod
    def open(cls, display_name: Optional[str] = None, env: Optional[Dict[str, str]] = None) -> "Connection":
        env = os.environ if env is None else env
        disp = P.parse_display(display_name if display_name is not None else env.get("DISPLAY"))
        sock = open_socket(disp)
        name, data = read_cookie(disp, sock, env)
        conn = cls(sock, name, data)
        if disp.screen >= len(conn.setup.screens):
            conn.close()
            raise P.XProtocolError("screen %d does not exist on this display" % disp.screen)
        conn.screen = conn.setup.screens[disp.screen]
        return conn

    def close(self) -> None:
        self.closed = True
        try:
            self.sock.close()
        except OSError:
            pass

    # --- I/O ---
    def send(self, data: bytes) -> int:
        """Send one request; return its sequence number."""
        with self.lock:
            if self.closed:
                raise P.XProtocolError("the X connection is closed")
            try:
                self.sock.sendall(data)
            except OSError as e:
                self.close()
                raise P.XProtocolError("lost the X connection (%s)" % e)
            self.seq = (self.seq + 1) & 0xFFFF
            return self.seq

    def _read_packet(self, max_reply: int = P.MAX_REPLY, deadline: Optional[float] = None) -> bytes:
        try:
            head = _recv_exact(self.sock, 32, deadline, self.timeout)
            if head[0] == 1 or (head[0] & 0x7F) == P.GENERIC_EVENT:
                n = P.reply_length(head)
                if n > (max_reply if head[0] == 1 else P.MAX_REPLY):
                    raise P.XProtocolError("X reply too large (%d bytes)" % n)
                buf = bytearray(32 + n)  # the whole packet in one buffer, filled in place (no copies)
                buf[:32] = head
                if n:
                    _recv_into(self.sock, memoryview(buf)[32:], deadline, self.timeout)
                return buf
            return head
        except (OSError, socket.timeout, P.XProtocolError) as e:
            self.close()
            if isinstance(e, P.XProtocolError):
                raise
            raise P.XProtocolError("lost the X connection (%s)" % e)

    def _wait(self, seq: int, want_reply: bool, max_reply: int = P.MAX_REPLY) -> Optional[bytes]:
        """Read until the reply (or error) of request ``seq``; errors of earlier requests are raised too. The whole
        wait is bounded by REQUEST_DEADLINE and by MAX_SKIPPED unrelated packets (the server is untrusted)."""
        deadline = time.monotonic() + self.deadline
        skipped = 0
        while True:
            if seq in self._errors:
                raise self._errors.pop(seq)
            if skipped > MAX_SKIPPED:
                self.close()
                raise P.XProtocolError("the X server sent too many unrelated packets")
            skipped += 1
            pkt = self._read_packet(max_reply, deadline)
            kind = pkt[0]
            if kind == 0:
                err = P.parse_error(pkt)
                if err.seq == seq:
                    raise err
                self._errors[err.seq] = err
                if len(self._errors) > 64:
                    self._errors.clear()
                continue
            if kind == 1:
                if P.packet_seq(pkt) == seq:
                    return pkt if want_reply else None
                continue  # a stale reply (cannot happen while requests are synchronous)
            if self.on_event is not None:
                self.on_event(pkt)

    def request(self, data: bytes, max_reply: int = P.MAX_REPLY) -> bytes:
        """Send a request that has a reply and return the reply (at most ``max_reply`` bytes after the header)."""
        with self.lock:
            seq = self.send(data)
            reply = self._wait(seq, True, max_reply)
            assert reply is not None
            return reply

    def sync(self) -> None:
        """Round trip: flushes every request sent so far and raises the first X error among them."""
        with self.lock:
            seq = self.send(P.get_input_focus())
            self._wait(seq, True, 0)
            if self._errors:
                err = self._errors[min(self._errors)]
                self._errors.clear()
                raise err

    # --- helpers ---
    def atom(self, name: str, only_if_exists: bool = False) -> int:
        a = self._atoms.get(name)
        if a is None:
            a = P.parse_intern_atom(self.request(P.intern_atom(name, only_if_exists), P.SMALL_REPLY))
            if a:
                self._atoms[name] = a
        return a

    def extension(self, name: str):
        """(present, major opcode, first event, first error), cached."""
        e = self._extensions.get(name)
        if e is None:
            e = P.parse_query_extension(self.request(P.query_extension(name), P.SMALL_REPLY))
            self._extensions[name] = e
        return e

    def get_property(self, window: int, name: str, type_: int = P.ANY_PROPERTY_TYPE,
                     max_bytes: int = 64 * 1024) -> Optional[P.Property]:
        prop = self.atom(name, only_if_exists=True)
        if not prop:
            return None
        return P.parse_get_property(self.request(P.get_property(window, prop, type_, 0, max_bytes // 4)))
