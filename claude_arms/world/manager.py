"""Lifecycle of the parallel world: start/stop/status and the backend that talks to it.

Two kinds of world:

* ``sandbox`` (default): claude-arms starts Windows Sandbox with a generated .wsb;
  the guest agent inside writes its URL + token to the shared exchange folder.
* ``remote``: ``ARMS_WORLD_URL`` + ``ARMS_WORLD_TOKEN`` point at a guest agent the
  user runs themselves (Hyper-V VM, another PC on the LAN they control).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import os
import socket
import subprocess
import time
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple

from ..backends.base import BackendError, BackendUnavailable
from ..backends.remote import RemoteBackend, parse_url
from ..config import Config, token_problem
from ..geometry import Monitor
from ..sanitize import UNTRUSTED, clean, clean_tail
from . import sandbox as SB

log = logging.getLogger("claude_arms")

HANDSHAKE_MAX = 16 * 1024
LOG_TAIL_CHARS = 400
LOG_WARN_BYTES = 5 * 1024 * 1024  # a sandbox log bigger than this is reported (only its tail is ever read)
MAX_MONITORS = 16

# The Hyper-V NAT behind Windows Sandbox hands out RFC 1918 IPv4 addresses (normally 172.16.0.0/12).
# Its exact subnet is chosen at runtime and the standard library cannot read interface prefixes, so it is
# not pinned; instead every address of the host itself is refused (see host_addresses).
SANDBOX_NETWORKS = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
_HOST_ADDR_TTL = 30.0
_host_addr_cache: Tuple[float, FrozenSet] = (-1e9, frozenset())


class WorldNotRunning(BackendUnavailable):
    pass


def plausible_sandbox_ip(ip: "ipaddress._BaseAddress") -> bool:
    """A private IPv4 address of the kind the Hyper-V NAT assigns; never loopback or link-local.

    guest.json is written from inside the sandbox, so a compromised guest must not be able to point
    the host at itself (127.x, ::1), at link-local services (169.254.169.254 & co.) or the internet.
    """
    return ip.version == 4 and any(ip in n for n in SANDBOX_NETWORKS) and not (
        ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved)


# Private networks a remote world (ARMS_WORLD_URL) may use without ARMS_WORLD_ALLOW_PUBLIC: RFC 1918 IPv4 and
# IPv6 unique-local addresses (fc00::/7).
PRIVATE_NETWORKS = SANDBOX_NETWORKS + (ipaddress.ip_network("fc00::/7"),)


def _own_ip(a: str) -> Optional["ipaddress._BaseAddress"]:
    try:
        ip = ipaddress.ip_address(a.split("%", 1)[0])  # drop an IPv6 zone id (fe80::1%12)
    except ValueError:
        return None
    return None if ip.is_unspecified else ip


def host_addresses() -> FrozenSet:
    """This PC's own IPv4 and IPv6 addresses: everything its host name resolves to (on Windows that includes the
    vEthernet / Hyper-V adapters and the IPv6 addresses of every adapter) plus the default-route address of
    each family. Cached for a few seconds."""
    global _host_addr_cache
    now = time.monotonic()
    if now - _host_addr_cache[0] < _HOST_ADDR_TTL:
        return _host_addr_cache[1]
    found = set()
    try:
        name = socket.gethostname()
    except OSError:
        name = ""
    if name:
        for family in (socket.AF_INET, socket.AF_INET6):
            try:
                found.update(info[4][0] for info in socket.getaddrinfo(name, None, family))
            except (OSError, UnicodeError):
                pass
        try:
            found.update(socket.gethostbyname_ex(name)[2])
        except (OSError, UnicodeError):
            pass
    # TEST-NET-1 / the IPv6 documentation prefix: connecting a UDP socket selects the default route and sends
    # nothing.
    for family, probe in ((socket.AF_INET, ("192.0.2.1", 9)), (socket.AF_INET6, ("2001:db8::1", 9))):
        try:
            s = socket.socket(family, socket.SOCK_DGRAM)
        except OSError:
            continue
        try:
            s.connect(probe)
            found.add(s.getsockname()[0])
        except OSError:
            pass
        finally:
            s.close()
    addrs = {ip for ip in (_own_ip(a) for a in found) if ip is not None}
    _host_addr_cache = (now, frozenset(addrs))
    return _host_addr_cache[1]


def world_url_problem(url: str, allow_loopback: bool = False, allow_public: bool = False) -> Optional[str]:
    """Why ``ARMS_WORLD_URL`` must not be used, or None if it is acceptable.

    The world is a different machine (VM, other PC). A URL that points at this PC itself - loopback, an
    unspecified address or one of the host's own IPv4/IPv6 addresses - would make "the world" the real desktop
    (or a local service that only pretends to be an agent), bypassing the host-consent dialog. Link-local
    addresses (169.254.x.x - cloud metadata services live there - and fe80::/10) are always refused. The token
    is sent to this address, so it must be on a private network (RFC 1918 IPv4 or IPv6 fc00::/7) unless the
    user also set ``ARMS_WORLD_ALLOW_PUBLIC=1`` (``allow_public``). The guest agent checks that the Host header
    is exactly its bound ``ip:port``, so only IP literals can work anyway; host names are refused (they could
    also resolve to this PC later). ``allow_loopback`` is for the tests only.
    """
    try:
        host, _port = parse_url(url)
    except BackendError as e:
        return str(e)
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return ("ARMS_WORLD_URL must use the VM's IP address, not a host name (%r): the guest agent only answers "
                "to its own ip:port, and a name could resolve to this PC." % clean(host, 80))
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    if allow_loopback and ip.is_loopback:
        return None
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip in host_addresses():
        return ("ARMS_WORLD_URL points at this PC itself (%s). The parallel world must be a different machine "
                "(a VM or another PC); controlling this PC's own desktop is host control, which needs "
                "ARMS_ALLOW_HOST=1, ARMS_TARGET=host and the user's click in the consent dialog." % ip)
    if ip.is_link_local:
        return ("ARMS_WORLD_URL is a link-local address (%s), which is refused (cloud metadata services and other "
                "local-link services live there). Give the VM a private address (10.x, 172.16-31.x, 192.168.x "
                "or IPv6 fc00::/7), e.g. through the Hyper-V Default Switch." % ip)
    if ip.is_reserved:
        return "ARMS_WORLD_URL is a reserved address (%s)." % ip
    if not any(ip in n for n in PRIVATE_NETWORKS) and not allow_public:
        return ("ARMS_WORLD_URL is not a private-network address (%s). The world token is sent to it, so only "
                "10.x, 172.16-31.x, 192.168.x and IPv6 fc00::/7 are accepted. If the guest agent really is "
                "reachable only through such an address and you understand that the token then travels over "
                "networks you do not control, set ARMS_WORLD_ALLOW_PUBLIC=1 yourself (dangerous)." % ip)
    return None


def untrusted_tail(path: str, limit: int = LOG_TAIL_CHARS) -> str:
    """The end of a log written inside the sandbox: only a bounded tail is read, control/bidi characters
    are removed and the length is capped."""
    if SB.is_link(path):
        return "(log not shown: it is a link)"
    return clean_tail(SB.tail(path, limit * 4), limit)


def read_handshake(exchange_dir: str, allow_loopback: bool = False,
                   port: Optional[int] = None) -> Optional[Tuple[str, str]]:
    """(url, token) from guest.json, validated; None if absent or malformed.

    ``port``: the port claude-arms told the sandbox's agent to use (``ARMS_GUEST_PORT``); a handshake naming any
    other port is refused, so a compromised guest cannot steer the host to another service on its subnet.
    ``allow_loopback`` exists for the tests (a fake guest on 127.0.0.1 with a random port); production never
    sets it.
    """
    path = os.path.join(exchange_dir, "guest.json")
    try:
        with SB.open_plain_file(path) as f:
            raw = f.read(HANDSHAKE_MAX + 1)
    except OSError:
        return None
    if len(raw) > HANDSHAKE_MAX:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        url, token = str(data["url"]), str(data["token"])
        host, hs_port = parse_url(url)
        ip = ipaddress.ip_address(host)
    except (ValueError, KeyError, TypeError, BackendError, RecursionError):
        return None  # RecursionError: deeply nested JSON inside the 16 KiB cap
    if port is not None and hs_port != port:
        return None
    if token_problem(token):
        return None  # wrong length or not Bearer-token characters (would also break the HTTP header)
    if allow_loopback and ip.version == 4 and ip.is_loopback:
        return url, token
    if not plausible_sandbox_ip(ip) or ip in host_addresses():
        return None  # a compromised guest must not point the host at the host's own services
    return url, token


class WorldManager:
    def __init__(self, config: Config,
                 launcher: Optional[Callable[[str], object]] = None,
                 sandbox_exe: Optional[Callable[[], Optional[str]]] = None,
                 sandbox_procs: Optional[Callable[[], List[str]]] = None, allow_loopback: bool = False,
                 stop_os: bool = True) -> None:
        self.cfg = config
        self.layout = SB.layout(config.state_dir)
        self.mode = "remote" if config.world_url else "sandbox"
        self._launcher = launcher or self._launch_windows_sandbox
        self._sandbox_exe = sandbox_exe or SB.sandbox_exe
        self._sandbox_procs = sandbox_procs or SB.running_sandbox_processes
        self._backend: Optional[RemoteBackend] = None
        self._starting_since: Optional[float] = None
        self._proc = None
        self._allow_loopback = allow_loopback  # tests only: the fake guest listens on 127.0.0.1
        self._agent_error: Optional[str] = None  # the last agent answer that was an error (see _probe)
        if self.mode == "remote":
            problem = world_url_problem(config.world_url, allow_loopback, config.world_allow_public)
            if problem:
                log.warning("%s", problem)
        # world_stop asks the sandbox's agent to power its OS off (that closes Windows Sandbox). Tests run the
        # "sandbox" agent on the real PC and pass False, so they only ever ask for an agent-only stop.
        self._stop_os = stop_os

    # --- helpers ---
    def _handshake_port(self) -> Optional[int]:
        # The tests' fake guest listens on loopback with a random port; the real sandbox agent uses guest_port.
        return None if self._allow_loopback else self.cfg.guest_port

    def _resolver(self) -> Optional[Tuple[str, str]]:
        if self.mode == "remote":
            return None
        return read_handshake(self.layout.exchange_dir, self._allow_loopback, self._handshake_port())

    def _connect(self) -> Optional[RemoteBackend]:
        if self.mode == "remote":
            problem = world_url_problem(self.cfg.world_url, self._allow_loopback, self.cfg.world_allow_public)
            if problem:
                raise BackendError(problem)
            if self.cfg.world_token_error:
                raise BackendError(self.cfg.world_token_error)
            if not self.cfg.world_token:
                raise BackendError("ARMS_WORLD_URL is set but ARMS_WORLD_TOKEN / ARMS_WORLD_TOKEN_FILE is not")
            return RemoteBackend(self.cfg.world_url, self.cfg.world_token)
        if self._starting_since is None and not self._sandbox_procs():
            return None  # no sandbox at all: do not wait on a dead address from an old guest.json
        hs = read_handshake(self.layout.exchange_dir, self._allow_loopback, self._handshake_port())
        if hs is None:
            return None
        return RemoteBackend(hs[0], hs[1], resolver=self._resolver)

    def _probe(self) -> Optional[Dict]:
        """Info from a reachable agent (sets self._backend), else None.

        Configuration problems (a refused ARMS_WORLD_URL, a bad token) raise BackendError. An agent that
        answers with an error or garbage does not: it is remembered in ``self._agent_error`` and reported as a
        state by :meth:`status`, so world_status always describes the world instead of failing.
        """
        be = self._backend or self._connect()
        self._agent_error = None
        if be is None:
            return None
        try:
            info = be.info()
        except BackendUnavailable:
            if be is self._backend:
                self._backend = None
            return None
        except BackendError as e:
            if be is self._backend:
                self._backend = None
            self._agent_error = str(e)
            return None
        self._backend = be
        self._starting_since = None
        return info

    def _launch_windows_sandbox(self, wsb_path: str) -> object:
        exe = self._sandbox_exe()
        if not exe:
            raise BackendError(SB.NOT_ENABLED_MESSAGE)
        return subprocess.Popen([exe, wsb_path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, close_fds=True)

    def _summary(self, state: str, info: Optional[Dict] = None, note: str = "") -> Dict:
        out: Dict = {"state": state, "kind": self.mode}
        if self._backend is not None:
            out["url"] = self._backend.url
        if info:  # reported by the guest agent, which may be compromised: bounded and re-validated
            out["agent_version"] = clean(info.get("version") or "", 40)
            mons = info.get("monitors")
            checked = []
            for m in (mons if isinstance(mons, list) else [])[:MAX_MONITORS]:
                try:
                    checked.append(Monitor.from_dict(m).to_dict())
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
            out["monitors"] = checked
        if note:
            out["note"] = note
        return out

    # --- public API ---
    def backend(self) -> RemoteBackend:
        if self._backend is not None:
            return self._backend
        info = self._probe()
        if info is None:
            if self._agent_error:
                raise BackendError("the parallel world's agent answered with an error: %s" % self._agent_error)
            if self.mode == "remote":
                raise WorldNotRunning("the world agent at %s is not reachable. Check that the VM/PC is on and "
                                      "the guest agent is running (README: 'A VM or another PC instead')." % self.cfg.world_url)
            raise WorldNotRunning("the parallel world is not running. Call world_start first (it takes "
                                  "~30-90 s the first time).")
        return self._backend  # type: ignore[return-value]

    def drop(self) -> None:
        """Forget the connection (after it failed); the next call re-discovers the agent."""
        self._backend = None

    def status(self) -> Dict:
        info = self._probe()
        if info is not None:
            return self._summary("running", info)
        if self._agent_error:
            return self._summary("agent-error", note="the agent answered but not correctly: %s" % self._agent_error)
        if self.mode == "remote":
            return self._summary("unreachable", note="agent at %s not reachable" % self.cfg.world_url)
        procs = self._sandbox_procs()
        if self._starting_since is not None:
            waited = int(time.monotonic() - self._starting_since)
            return self._summary("starting", note="started %d s ago; the guest agent has not reported yet. %s"
                                 % (waited, self._diagnostics()))
        if procs:
            return self._summary("sandbox-without-agent",
                                 note="a Windows Sandbox is running but claude-arms' agent is not reachable in it. "
                                      + self._diagnostics())
        available = self._sandbox_exe() is not None
        return self._summary("stopped", note="" if available else SB.NOT_ENABLED_MESSAGE)

    def _diagnostics(self) -> str:
        bits = []
        for name in ("boot.log", "guest.log"):
            path = os.path.join(self.layout.exchange_dir, name)
            size = SB.file_size(path)
            if size > LOG_WARN_BYTES:
                bits.append("%s is %.1f MB (over the %d MB cap): something inside the sandbox may be flooding it; "
                            "only its end is read" % (name, size / 1048576.0, LOG_WARN_BYTES // 1048576))
            t = untrusted_tail(path)
            if t:
                bits.append("%s tail [%s]: <<%s>>" % (name, UNTRUSTED, t))
        return " | ".join(bits)

    def start(self, timeout: Optional[float] = None, poll: float = 0.5) -> Dict:
        timeout = self.cfg.world_start_timeout if timeout is None else timeout
        info = self._probe()
        if info is not None:
            return self._summary("running", info, "already running")
        if self.mode == "remote":
            if self._agent_error:
                raise BackendError("the world agent at %s answered with an error: %s"
                                   % (self.cfg.world_url, self._agent_error))
            raise WorldNotRunning("the world agent at %s is not reachable; start the guest agent in the VM "
                                  "(README: 'A VM or another PC instead')" % self.cfg.world_url)
        if self._starting_since is None:
            if self._launcher == self._launch_windows_sandbox and not self._sandbox_exe():
                raise BackendError(SB.NOT_ENABLED_MESSAGE)
            if self._sandbox_procs():
                raise BackendError("a Windows Sandbox is already running (only one can run at a time) but "
                                   "claude-arms' agent is not reachable in it. Ask the user to close that "
                                   "sandbox window, then call world_start again.")
            try:
                SB.prepare(self.layout, self.cfg.guest_port, self.cfg.guest_bind, self.cfg.sandbox_memory_mb,
                           self.cfg.sandbox_vgpu)
            except SB.SandboxError as e:
                raise BackendError(str(e))
            self._proc = self._launcher(self.layout.wsb_path)
            self._starting_since = time.monotonic()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            info = self._probe()
            if info is not None:
                return self._summary("running", info, "parallel world ready")
            time.sleep(poll)
        return self._summary("starting", note="still starting after %d s; call world_status in a moment. %s"
                             % (int(timeout), self._diagnostics()))

    def stop(self) -> Dict:
        be = self._backend
        if self.mode == "remote":
            self._backend = None
            return self._summary("disconnected", note="disconnected; the VM/PC keeps running (stop it yourself "
                                                      "if you want)")
        if be is None and self._probe() is not None:
            be = self._backend
        self._starting_since = None
        if be is not None:
            try:
                be.shutdown(os_shutdown=self._stop_os)
            except BackendError:
                pass
            self._backend = None
            try:
                os.remove(os.path.join(self.layout.exchange_dir, "guest.json"))
            except OSError:
                pass
            for _ in range(60):
                if not self._sandbox_procs():
                    break
                time.sleep(0.5)
            if self._sandbox_procs():
                return self._summary("stopping", note="shutdown requested; the sandbox window should close shortly")
            return self._summary("stopped", note="sandbox closed; everything inside it was discarded")
        if self._sandbox_procs():
            return self._summary("unknown", note="a Windows Sandbox is running but its agent is unreachable; "
                                                 "ask the user to close the sandbox window")
        return self._summary("stopped")
