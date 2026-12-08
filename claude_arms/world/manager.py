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
import threading
import time
from typing import Callable, Dict, FrozenSet, List, Optional, Tuple

from ..backends.base import BackendError, BackendUnavailable
from ..backends.remote import RemoteBackend, parse_url
from ..config import Config, token_problem
from ..geometry import Monitor
from ..sanitize import UNTRUSTED, clean, clean_tail
from . import project as PJ
from . import sandbox as SB
from .lock import HEARTBEAT_S, WorldBusy, WorldLock

log = logging.getLogger("claude_arms")

HANDSHAKE_MAX = 16 * 1024
LOG_TAIL_CHARS = 400
COPY_STATUS_MAX = 4096  # project-copy.json (written inside the sandbox) is read up to this size
COPY_STALL_S = 60.0  # a project copy with no visible progress for this long is reported as stalled
LOG_WARN_BYTES = 5 * 1024 * 1024  # a sandbox log bigger than this is reported (only its tail is ever read)
MAX_MONITORS = 16
REVERIFY_S = 10.0  # container mode: re-identify a cached agent connection at least this often (see backend())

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


LOOPBACK_V4 = ipaddress.ip_network("127.0.0.0/8")


def url_is_loopback(url: str) -> bool:
    """True if ``url`` is an IP literal in a loopback range (any family)."""
    try:
        ip = ipaddress.ip_address(parse_url(url)[0])
    except (BackendError, ValueError):
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    return (mapped or ip).is_loopback


def container_identity_problem(url: str, info: Dict, allow_loopback: bool = False) -> Optional[str]:
    """Container mode: a loopback ``ARMS_WORLD_URL`` is only a world if the agent behind it is the Linux world's
    X11 backend. An agent reporting any other backend (``win32``: this PC's own desktop, which would bypass the
    host-consent dialog) is refused. ``fake`` is accepted only on the tests-only ``allow_loopback`` path."""
    if not url_is_loopback(url):
        return None
    backend = info.get("backend") if isinstance(info, dict) else None
    allowed = ("x11", "fake") if allow_loopback else ("x11",)
    if isinstance(backend, str) and backend in allowed:
        return None
    return ("ARMS_WORLD_URL is a loopback address in container mode but the agent behind it reports backend %r "
            "- only 'x11' (the Linux world in a container) is accepted. A 'win32' agent here would be this PC's "
            "own desktop. Check that the published port (-p 127.0.0.1:47801:47801) belongs to the container "
            "and that no other agent is running on this PC." % clean(str(backend), 40))


def world_url_problem(url: str, allow_loopback: bool = False, allow_public: bool = False,
                      allow_container: bool = False) -> Optional[str]:
    """Why ``ARMS_WORLD_URL`` must not be used, or None if it is acceptable.

    The world is a different machine (VM, other PC). A URL that points at this PC itself - loopback, an
    unspecified address or one of the host's own IPv4/IPv6 addresses - would make "the world" the real desktop
    (or a local service that only pretends to be an agent), bypassing the host-consent dialog. Link-local
    addresses (169.254.x.x - cloud metadata services live there - and fe80::/10) are always refused. The token
    is sent to this address, so it must be on a private network (RFC 1918 IPv4 or IPv6 fc00::/7) unless the
    user also set ``ARMS_WORLD_ALLOW_PUBLIC=1`` (``allow_public``). The guest agent checks that the Host header
    is exactly its bound ``ip:port``, so only IP literals can work anyway; host names are refused (they could
    also resolve to this PC later). ``allow_loopback`` is for the tests only.

    ``allow_container`` (``ARMS_WORLD_CONTAINER=1``) additionally accepts an IPv4 loopback address (127.0.0.0/8
    written as an IPv4 literal), the published port of a Docker Desktop container. Nothing else is relaxed, and
    :class:`WorldManager` then requires the agent behind it to report the X11 backend (``container_identity_problem``).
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
    if allow_container and isinstance(ip, ipaddress.IPv4Address) and ip in LOOPBACK_V4:
        return None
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
                 stop_os: bool = True, lock: Optional[WorldLock] = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.cfg = config
        self.layout = SB.layout(config.state_dir)
        self.mode = "remote" if config.world_url else "sandbox"
        self._launcher = launcher or self._launch_windows_sandbox
        self._sandbox_exe = sandbox_exe or SB.sandbox_exe
        self._sandbox_procs = sandbox_procs or SB.running_sandbox_processes
        self._backend: Optional[RemoteBackend] = None
        self._project: Optional[str] = None  # the folder shown to the sandbox this session started, and its mode
        self._project_mode = "snapshot"
        self._snapshot_dir = os.path.join(os.path.dirname(self.layout.exchange_dir), "snapshot")
        self._starting_since: Optional[float] = None
        self._copy_seen: Tuple = (None, 0.0)  # (last copy status seen, when it last changed): stall detection
        self._proc = None
        self._allow_loopback = allow_loopback  # tests only: the fake guest listens on 127.0.0.1
        self._agent_error: Optional[str] = None  # the last agent answer that was an error (see _probe)
        self._verified_at = 0.0  # monotonic time of the last identity-checked probe (container mode)
        if self.mode == "remote":
            problem = world_url_problem(config.world_url, allow_loopback, config.world_allow_public,
                                    config.world_container)
            if problem:
                log.warning("%s", problem)
        # world_stop asks the sandbox's agent to power its OS off (that closes Windows Sandbox). Tests run the
        # "sandbox" agent on the real PC and pass False, so they only ever ask for an agent-only stop.
        self._stop_os = stop_os
        # One sandbox per PC, state in one folder: an ownership lock (owner + heartbeat) keeps a second session
        # from silently sharing it, and an idle timer stops the sandbox this session started (sandbox mode only).
        self._clock = clock
        self._lock = lock or WorldLock(os.path.dirname(self.layout.exchange_dir))
        self._mu = threading.RLock()
        self._started_by_me = False
        self._last_call = clock()
        self._inflight = 0  # tool calls running now: the idle auto-stop never fires while > 0
        self._inflight_mu = threading.Lock()
        self._stopping = False  # the idle auto-stop is underway
        self._thread: Optional[threading.Thread] = None
        self._quit = threading.Event()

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
            problem = world_url_problem(self.cfg.world_url, self._allow_loopback, self.cfg.world_allow_public,
                                    self.cfg.world_container)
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
        if self.mode == "remote":  # the one place every path (backend, status, start) goes through
            problem = container_identity_problem(self.cfg.world_url, info, self._allow_loopback)
            if problem:
                if be is self._backend:
                    self._backend = None
                self._agent_error = problem
                return None
        self._backend = be
        self._verified_at = time.monotonic()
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
            pm = info.get("project_mount")
            if isinstance(pm, bool) and self.mode == "remote":
                out["project_mount"] = ("/project exists in the world (the container was started with -v ...:/project:ro)"
                                        if pm else "/project does not exist in the world (start the container with "
                                        "-v <project>:/project:ro to show it a project)")
        if not self._project and self.mode == "sandbox" and self.cfg.world_project:
            out["project"] = ("default (ARMS_WORLD_PROJECT, not started): %s, mode %s; world_start without project= "
                              "uses it" % (clean(self.cfg.world_project, 300),
                                           clean(self.cfg.world_project_mode or "snapshot", 20)))
        if self._project and self.mode == "sandbox":
            out["project"] = PJ.describe(self._project, self._project_mode, warn=False)  # the warning has its own key
            if self._project_mode == "snapshot" and getattr(self, "_snapshot_note", ""):
                out["snapshot"] = self._snapshot_note
            cp = self._copy_status() if state == "running" else None  # pending before the agent is up is normal
            if cp is not None:
                if cp["state"] == "done":
                    out["project_copy"] = "done: %d files, %s at %s" % (cp["files"], PJ.human_bytes(cp["bytes"]),
                                                                        PJ.SB_WORK)
                elif cp["state"] == "failed":
                    out["project_copy"] = "FAILED after %d files [%s]: <<%s>>" % (cp["files"], UNTRUSTED, cp["error"])
                elif cp["state"] == "copying":
                    out["project_copy"] = "copying to %s: %d files, %s so far" % (PJ.SB_WORK, cp["files"],
                                                                                  PJ.human_bytes(cp["bytes"]))
                elif cp["state"] == "stalled":
                    out["project_copy"] = ("no progress for %d s (%d files so far): the copy into %s may have failed; "
                                           "see boot.log in world_status' diagnostics" % (COPY_STALL_S, cp["files"],
                                                                                         PJ.SB_WORK))
                else:
                    out["project_copy"] = "not started yet (the boot script copies it after the agent starts)"
            if self._project_mode == "live":
                out["warning"] = PJ.LIVE_WARNING
        if note:
            out["note"] = note
        return out

    # --- ownership lock, heartbeat and idle auto-stop (sandbox mode only) ---
    def begin_call(self) -> None:
        with self._inflight_mu:
            self._inflight += 1
            stopping = self._stopping
        if stopping:
            with self._mu:  # an idle stop is underway: wait for it; the call then meets a cleanly stopped world
                pass
        self.touch()

    def end_call(self) -> None:
        with self._inflight_mu:
            self._inflight = max(0, self._inflight - 1)
        self.touch()

    def touch(self) -> None:
        """An arms tool call happened: the world is not idle."""
        self._last_call = self._clock()

    def _check_owner(self) -> None:
        if self.mode != "sandbox":
            return
        other = self._lock.other_owner()
        if other is not None:
            raise BackendError(self._lock.busy_message(other))

    def _claim(self) -> None:
        if self.mode != "sandbox":
            return
        try:
            self._lock.acquire()
        except WorldBusy as e:
            raise BackendError(str(e))
        self._ensure_thread()

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._quit.clear()
        t = threading.Thread(target=self._watch, name="arms-world-watch", daemon=True)
        self._thread = t
        t.start()

    def _watch(self) -> None:
        while not self._quit.wait(HEARTBEAT_S):
            try:
                self.tick()
            except Exception:  # the watcher must never die loudly
                log.debug("world watcher error", exc_info=True)

    def tick(self) -> str:
        """One heartbeat / idle check (the watcher thread calls it; tests call it directly). Returns what it
        did: 'idle' (nothing owned), 'lost' (lock taken over), 'beat' or 'stopped'."""
        if self.mode != "sandbox" or not self._lock.mine(self._lock.read()):
            return "idle"
        if not self._lock.beat():
            return "lost"
        limit = self.cfg.world_idle_stop_min
        if (limit > 0 and self._started_by_me and self._clock() - self._last_call > limit * 60
                and self._mu.acquire(blocking=False)):
            try:
                with self._inflight_mu:  # same mutex as begin_call: a call that starts now is never stopped
                    if self._inflight > 0:
                        return "beat"
                    self._stopping = True
                log.info("world idle for %d min: stopping the sandbox this session started", limit)
                self.stop()
            except BackendError:
                pass
            finally:
                self._stopping = False
                self._mu.release()
            return "stopped"
        return "beat"

    def close(self) -> None:
        """Session exit: stop the watcher and release the lock (the sandbox itself is left as it is)."""
        self._quit.set()
        self._lock.release()

    # --- public API ---
    def backend(self) -> RemoteBackend:
        self._check_owner()
        if self._backend is not None:
            # Container mode: the published port is a loopback port any local process can take over once the
            # container stops. A swap between two calls raises no connection error, so the cached connection is
            # re-identified (backend must still be x11) at least every REVERIFY_S seconds, not only on reconnect.
            if not (self.mode == "remote" and self.cfg.world_container
                    and time.monotonic() - self._verified_at > REVERIFY_S):
                return self._backend
        info = self._probe()
        if info is None:
            if self._agent_error:
                raise BackendError("the parallel world's agent answered with an error: %s" % self._agent_error)
            if self.mode == "remote":
                raise WorldNotRunning("the world agent at %s is not reachable. Check that the VM/PC is on and "
                                      "the guest agent is running (docs/guide.md: 'A VM or another PC instead')." % self.cfg.world_url)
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

    def _drop_snapshot(self) -> bool:
        return PJ.rmtree_force(self._snapshot_dir)

    def _copy_status(self) -> Optional[Dict]:
        """Snapshot mode: the boot script's copy progress (project-copy.json, written INSIDE the sandbox, so bounded
        and re-validated) as {"state": "pending" | "copying" | "done" | "failed" | "stalled", "files", "bytes",
        "error"}; None when this world has no snapshot to copy. "stalled": pending or copying with no change for
        COPY_STALL_S seconds since it was first looked at (the boot script died, or its status file never came)."""
        out = self._read_copy_status()
        if out is None:
            return None
        key = (out["state"], out["files"], out["bytes"])
        now = time.monotonic()
        if key != self._copy_seen[0]:
            self._copy_seen = (key, now)
        elif out["state"] in ("pending", "copying") and now - self._copy_seen[1] > COPY_STALL_S:
            out["state"] = "stalled"
        return out

    def _read_copy_status(self) -> Optional[Dict]:
        if self.mode != "sandbox" or not self._project or self._project_mode != "snapshot":
            return None
        out: Dict = {"state": "pending", "files": 0, "bytes": 0, "error": ""}
        try:
            with SB.open_plain_file(os.path.join(self.layout.exchange_dir, PJ.COPY_STATUS)) as f:
                raw = f.read(COPY_STATUS_MAX + 1)
        except OSError:
            return out
        try:
            data = json.loads(raw.decode("utf-8")) if len(raw) <= COPY_STATUS_MAX else None
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict) or data.get("state") not in ("copying", "done", "failed"):
            return out
        out["state"] = data["state"]
        for k in ("files", "bytes"):
            v = data.get(k)
            out[k] = v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 1 << 50 else 0
        out["error"] = clean(str(data.get("error") or ""), 200)
        return out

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

    def start(self, timeout: Optional[float] = None, poll: float = 0.5, project: Optional[str] = None,
              project_mode: Optional[str] = None, project_git: bool = False,
              project_include_deps: bool = False) -> Dict:
        with self._mu:
            return self._start(timeout, poll, project, project_mode, project_git, project_include_deps)

    def _start(self, timeout: Optional[float], poll: float, project: Optional[str] = None,
               project_mode: Optional[str] = None, project_git: bool = False,
               project_include_deps: bool = False) -> Dict:
        explicit = bool(project)
        if self.mode == "remote":
            # ARMS_WORLD_PROJECT(_MODE) are not used by a remote/container world, so they are not validated either
            if explicit:
                raise BackendError("project cannot be added to a remote/container world: a mount is fixed when it "
                                   "starts (Linux container: docker run -v <project>:/project:ro, see "
                                   "docs/linux-world.md)")
            project, mode = None, self._project_mode
        else:
            project = project or self.cfg.world_project or None
            try:
                mode = PJ.check_mode(project_mode or self.cfg.world_project_mode)
                if project:
                    project = PJ.validate_project(project, forbidden=[os.path.dirname(self.layout.exchange_dir),
                                                                      self.cfg.state_dir], mode=mode)
            except PJ.ProjectError as e:
                raise BackendError("project refused: %s" % e)
        timeout = self.cfg.world_start_timeout if timeout is None else timeout
        self.touch()
        self._check_owner()
        info = self._probe()
        if info is not None:
            self._claim()
            note = "already running"
            if explicit and self.mode == "sandbox" and (project != self._project or mode != self._project_mode):
                note += "; the project was NOT changed (a mapping is fixed when the sandbox starts): call world_stop, then world_start"
            return self._summary("running", info, note)
        if self.mode == "remote":
            if self._agent_error:
                raise BackendError("the world agent at %s answered with an error: %s"
                                   % (self.cfg.world_url, self._agent_error))
            raise WorldNotRunning("the world agent at %s is not reachable; start the guest agent in the VM "
                                  "(docs/guide.md: 'A VM or another PC instead')" % self.cfg.world_url)
        if self._starting_since is None:
            if self._launcher == self._launch_windows_sandbox and not self._sandbox_exe():
                raise BackendError(SB.NOT_ENABLED_MESSAGE)
            if self._sandbox_procs():
                raise BackendError("a Windows Sandbox is already running (only one can run at a time) but "
                                   "claude-arms' agent is not reachable in it. Ask the user to close that "
                                   "sandbox window, then call world_start again.")
            self._claim()
            mapped = None
            try:
                self._drop_snapshot()  # a leftover of an earlier world
                if project and self.mode == "sandbox":
                    mapped = project
                    if mode == "snapshot":
                        mapped = self._snapshot_dir
                        self._snapshot_note = PJ.make_snapshot(project, mapped, project_git,
                                                               project_include_deps).note()
                SB.prepare(self.layout, self.cfg.guest_port, self.cfg.guest_bind, self.cfg.sandbox_memory_mb,
                           self.cfg.sandbox_vgpu, mapped, mode)
                self._project, self._project_mode = (project or None), mode
            except (SB.SandboxError, PJ.ProjectError) as e:
                raise BackendError(str(e))
            except OSError as e:
                raise BackendError("could not prepare the project snapshot (%s); close programs using the "
                                   "project or %s and try again" % (e, self._snapshot_dir))
            self._proc = self._launcher(self.layout.wsb_path)
            self._started_by_me = True
            self._starting_since = time.monotonic()
            self._copy_seen = (None, 0.0)
        # The boot script starts the agent first and copies a snapshot into the world afterwards: once the agent
        # answers, wait (within the same timeout) for that copy too, so builds do not start on a half-copied tree.
        deadline = time.monotonic() + timeout
        ready = None
        while time.monotonic() < deadline:
            info = self._probe()
            if info is not None:
                ready = info
                cp = self._copy_status()
                if cp is None or cp["state"] in ("done", "failed", "stalled"):
                    return self._summary("running", info, "parallel world ready")
            time.sleep(poll)
        if ready is not None:
            return self._summary("running", ready, "parallel world ready, but the project is still being copied to "
                                 "%s; world_status shows when it is done" % PJ.SB_WORK)
        return self._summary("starting", note="still starting after %d s; call world_status in a moment. %s"
                             % (int(timeout), self._diagnostics()))

    def stop(self) -> Dict:
        with self._mu:
            self._check_owner()
            out = self._stop()
            if out.get("state") not in ("stopped", "disconnected"):
                # stopping / unknown: the sandbox may still have the snapshot mapped; keep it and the lock until a
                # later world_stop (or the idle watcher) sees it closed
                out["note"] = (out.get("note", "") + "; the world lock%s kept until the sandbox has closed: call "
                               "world_stop again" % (" and the project snapshot are" if self._project and
                                                     self._project_mode == "snapshot" else " is")).lstrip("; ")
                return out
            self._started_by_me = False
            self._project = None
            if not self._drop_snapshot():
                out["warning"] = ("the project snapshot %s could not be deleted completely (a file in use?); it is "
                                  "deleted before the next world_start, or delete it yourself" % self._snapshot_dir)
            self._lock.release()
            return out

    def _stop(self) -> Dict:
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
