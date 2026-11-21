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
import os
import subprocess
import time
from typing import Callable, Dict, List, Optional, Tuple

from ..backends.base import BackendError, BackendUnavailable
from ..backends.remote import RemoteBackend, parse_url
from ..config import Config
from . import sandbox as SB

HANDSHAKE_MAX = 16 * 1024


class WorldNotRunning(BackendUnavailable):
    pass


def read_handshake(exchange_dir: str) -> Optional[Tuple[str, str]]:
    """(url, token) from guest.json, validated; None if absent or malformed."""
    path = os.path.join(exchange_dir, "guest.json")
    try:
        with open(path, "rb") as f:
            raw = f.read(HANDSHAKE_MAX + 1)
    except OSError:
        return None
    if len(raw) > HANDSHAKE_MAX:
        return None
    try:
        data = json.loads(raw.decode("utf-8"))
        url, token = str(data["url"]), str(data["token"])
        host, _port = parse_url(url)
        ip = ipaddress.ip_address(host)
    except (ValueError, KeyError, TypeError, BackendError):
        return None
    # The exchange folder is writable from inside the sandbox; only accept private addresses
    # so a compromised guest cannot redirect the host to an internet endpoint.
    if not (ip.is_private or ip.is_loopback) or ip.is_unspecified or not 32 <= len(token) <= 512:
        return None
    return url, token


class WorldManager:
    def __init__(self, config: Config,
                 launcher: Optional[Callable[[str], object]] = None,
                 sandbox_exe: Optional[Callable[[], Optional[str]]] = None,
                 sandbox_procs: Optional[Callable[[], List[str]]] = None) -> None:
        self.cfg = config
        self.layout = SB.layout(config.state_dir)
        self.mode = "remote" if config.world_url else "sandbox"
        self._launcher = launcher or self._launch_windows_sandbox
        self._sandbox_exe = sandbox_exe or SB.sandbox_exe
        self._sandbox_procs = sandbox_procs or SB.running_sandbox_processes
        self._backend: Optional[RemoteBackend] = None
        self._starting_since: Optional[float] = None
        self._proc = None

    # --- helpers ---
    def _resolver(self) -> Optional[Tuple[str, str]]:
        if self.mode == "remote":
            return None
        return read_handshake(self.layout.exchange_dir)

    def _connect(self) -> Optional[RemoteBackend]:
        if self.mode == "remote":
            if not self.cfg.world_token:
                raise BackendError("ARMS_WORLD_URL is set but ARMS_WORLD_TOKEN / ARMS_WORLD_TOKEN_FILE is not")
            return RemoteBackend(self.cfg.world_url, self.cfg.world_token)
        if self._starting_since is None and not self._sandbox_procs():
            return None  # no sandbox at all: do not wait on a dead address from an old guest.json
        hs = read_handshake(self.layout.exchange_dir)
        if hs is None:
            return None
        return RemoteBackend(hs[0], hs[1], resolver=self._resolver)

    def _probe(self) -> Optional[Dict]:
        """Info from a reachable agent (sets self._backend), else None."""
        try:
            be = self._backend or self._connect()
        except BackendError:
            raise
        if be is None:
            return None
        try:
            info = be.info()
        except BackendUnavailable:
            if be is self._backend:
                self._backend = None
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
        if info:
            out["agent_version"] = info.get("version")
            out["monitors"] = info.get("monitors")
        if note:
            out["note"] = note
        return out

    # --- public API ---
    def backend(self) -> RemoteBackend:
        if self._backend is not None:
            return self._backend
        info = self._probe()
        if info is None:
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
            t = SB.tail(os.path.join(self.layout.exchange_dir, name), 600).strip()
            if t:
                bits.append("%s (tail): %s" % (name, t))
        return " | ".join(bits)

    def start(self, timeout: Optional[float] = None, poll: float = 0.5) -> Dict:
        timeout = self.cfg.world_start_timeout if timeout is None else timeout
        info = self._probe()
        if info is not None:
            return self._summary("running", info, "already running")
        if self.mode == "remote":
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
                be.shutdown(os_shutdown=True)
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
