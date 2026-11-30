"""``python -m claude_arms.guest`` - run the guest agent inside the parallel world.

Examples::

    # Inside Windows Sandbox (claude-arms generates this command for you):
    pythonw -s -m claude_arms.guest --supervise --bind auto --exchange C:\\arms\\exchange --allow-os-shutdown

    # Inside a Hyper-V VM / another PC you control (see "A VM or another PC instead" in the README):
    python -m claude_arms.guest --bind 192.168.1.50 --port 47801 --token-file %LOCALAPPDATA%\\claude-arms\\guest-token.txt

    # Inside the Linux world (a container / VM with Xvfb; see docs/linux-world.md):
    DISPLAY=:99 python3 -s -m claude_arms.guest --x11 --bind auto --token-file /run/arms/guest-token.txt

    # Tests: a fake desktop on loopback
    python -m claude_arms.guest --fake --bind 127.0.0.1 --port 0 --exchange <dir>
"""

from __future__ import annotations

import argparse
import logging
import os
import secrets
import signal
import subprocess
import sys
import time

from .. import __version__
from .server import (MAX_ADVERTISE, detect_interface_ip, make_server, public_bind_warning, validate_advertise,
                     write_handshake)

DEFAULT_PORT = 47801


def _setup_logging(log_file: str) -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    if log_file:
        os.makedirs(os.path.dirname(os.path.abspath(log_file)), exist_ok=True)
        try:
            if os.path.getsize(log_file) > 2 * 1024 * 1024:
                os.replace(log_file, log_file + ".1")
        except OSError:
            pass
        h: logging.Handler = logging.FileHandler(log_file, encoding="utf-8")
    elif sys.stderr is not None:
        h = logging.StreamHandler(sys.stderr)
    else:
        h = logging.NullHandler()
    h.setFormatter(fmt)
    root.addHandler(h)


def _say(msg: str) -> None:
    logging.getLogger("claude_arms.guest").info(msg)
    if sys.stderr is not None:
        try:
            sys.stderr.write(msg + "\n")
            sys.stderr.flush()
        except (OSError, ValueError):
            pass


def _read_token_file(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            tok = f.read(4096).strip()
    except (OSError, UnicodeDecodeError):
        return ""
    return tok if 32 <= len(tok) <= 512 and tok.isprintable() and " " not in tok else ""


def _token(args: argparse.Namespace) -> str:
    """ARMS_GUEST_TOKEN, else the token already in --token-file (so restarts keep it), else a new one."""
    env = os.environ.get("ARMS_GUEST_TOKEN", "").strip()
    if env:
        if len(env) < 32:
            raise SystemExit("ARMS_GUEST_TOKEN must be at least 32 characters")
        return env
    if getattr(args, "token_file", ""):
        existing = _read_token_file(args.token_file)
        if existing:
            return existing
    return secrets.token_urlsafe(32)


def write_token_file(path: str, token: str) -> None:
    """Write the token readable by the owner only (POSIX mode 0600; on Windows keep it under %LOCALAPPDATA%,
    whose ACL already limits it to the user)."""
    if _read_token_file(path) == token:
        return
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token)


def supervise(argv, token: str) -> int:
    """Run the agent as a child process and restart it if it crashes (max 10 restarts).

    Every child gets the same token (through ARMS_GUEST_TOKEN), so a restart does not invalidate
    the copy the host holds.
    """
    child_args = [a for a in argv if a != "--supervise"]
    cmd = [sys.executable, "-s", "-m", "claude_arms.guest"] + child_args
    pkg_parent = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = dict(os.environ, ARMS_GUEST_TOKEN=token)
    restarts = 0
    while True:
        started = time.monotonic()
        code = subprocess.call(cmd, cwd=pkg_parent, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if code == 0:
            return 0
        if time.monotonic() - started > 300:
            restarts = 0  # it ran fine for a while; reset the budget
        restarts += 1
        if restarts > 10:
            return code
        time.sleep(min(2 * restarts, 10))


def in_container(exists=os.path.exists, read=None, env=None) -> bool:
    """Best-effort guard against operator mistakes (not a security boundary: markers and env can be set by the
    operator): does this process run inside a container (Docker, Podman, Kubernetes, containerd, LXC)? WSL / WSLg
    does not count."""
    env = os.environ if env is None else env
    if exists("/.dockerenv") or exists("/run/.containerenv"):
        return True
    if env.get("container"):
        # WSL sets container=wslg; WSLg draws on the real Windows desktop, so the variable alone proves nothing there.
        try:
            wsl = "microsoft" in (read("/proc/version") if read else open("/proc/version", errors="replace").read(4096)).lower()
        except OSError:
            wsl = False
        if not wsl:
            return True
    try:
        text = read("/proc/1/cgroup") if read else open("/proc/1/cgroup", "r", errors="replace").read(65536)
    except OSError:
        return False
    return any(k in text for k in ("docker", "kubepods", "containerd", "libpod", "lxc", "crio"))


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    p = argparse.ArgumentParser(prog="python -m claude_arms.guest", description="claude-arms guest agent")
    p.add_argument("--bind", default="auto", help="IP address to listen on, or 'auto' (default route interface)")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="TCP port (0 = any free port)")
    p.add_argument("--exchange", default="", help="folder shared with the host: guest.json + guest.log go here")
    p.add_argument("--token-file", default="",
                   help="bearer token file (VM setups): reused if it already holds a token, else written")
    p.add_argument("--allow-os-shutdown", action="store_true", help="let world_stop shut this OS down (sandbox)")
    p.add_argument("--supervise", action="store_true", help="restart the agent if it crashes")
    p.add_argument("--fake", action="store_true", help="fake desktop (tests): no real input or capture")
    p.add_argument("--x11", action="store_true",
                   help="drive the X display in $DISPLAY (the Linux world: Xvfb inside a container / VM only)")
    p.add_argument("--x11-allow-real-display", action="store_true",
                   help="allow --x11 outside a container (e.g. in a Linux VM with Xvfb). Never point it at your own "
                        "desktop session: the agent would let the model drive it")
    p.add_argument("--advertise", action="append", default=[], metavar="IP:PORT",
                   help="also answer to this exact Host header (repeatable, max %d): the loopback port a container "
                        "runtime publishes, e.g. 127.0.0.1:47801. Only with --x11 or --fake" % MAX_ADVERTISE)
    p.add_argument("--log", default="", help="log file (default: <exchange>/guest.log or stderr)")
    p.add_argument("--version", action="version", version=__version__)
    args = p.parse_args(argv)
    if args.fake and args.allow_os_shutdown:
        # A fake agent runs on a real PC (tests); it must never be able to ask for an OS shutdown.
        if sys.stderr is not None:
            sys.stderr.write("claude-arms guest: --allow-os-shutdown cannot be combined with --fake\n")
        return 2
    if args.fake and args.x11:
        if sys.stderr is not None:
            sys.stderr.write("claude-arms guest: --x11 cannot be combined with --fake\n")
        return 2
    if args.advertise:
        err = None
        if not (args.x11 or args.fake):
            # A Windows guest must never be reachable through a published loopback port.
            err = "--advertise needs --x11 (the Linux world in a container) or --fake"
        elif len(args.advertise) > MAX_ADVERTISE:
            err = "at most %d --advertise values" % MAX_ADVERTISE
        else:
            try:
                args.advertise = [validate_advertise(a) for a in args.advertise]
            except ValueError as e:
                err = str(e)
        if err:
            if sys.stderr is not None:
                sys.stderr.write("claude-arms guest: %s\n" % err)
            return 2
    if args.x11 and not args.x11_allow_real_display and not in_container():
        # The X11 backend drives whatever display $DISPLAY names; on a Linux desktop that is the user's real session.
        if sys.stderr is not None:
            sys.stderr.write("claude-arms guest: --x11 refuses to start outside a container (no /.dockerenv, "
                             "/run/.containerenv or container cgroup found). In a Linux VM that has its own Xvfb add "
                             "--x11-allow-real-display; never use it on your own desktop session\n")
        return 2
    if not args.fake and not args.x11 and sys.platform != "win32":
        # No silent default off Windows: the X11 backend drives whatever display $DISPLAY names, and on a Linux
        # desktop that is the user's real session. It is opted into explicitly, inside the world (the Dockerfile).
        if sys.stderr is not None:
            sys.stderr.write("claude-arms guest: pass --x11 to drive the X display in $DISPLAY (only inside the "
                             "Linux world: a container / VM with Xvfb, see docs/linux-world.md), or --fake\n")
        return 2

    if args.supervise:
        try:
            token = _token(args)
        except SystemExit as e:
            sys.stderr.write("claude-arms guest: %s\n" % e) if sys.stderr is not None else None
            return 2
        return supervise(argv, token)

    _setup_logging(args.log or (os.path.join(args.exchange, "guest.log") if args.exchange else ""))
    log = logging.getLogger("claude_arms.guest")
    try:
        bind = detect_interface_ip() if args.bind == "auto" else args.bind
        warning = public_bind_warning(bind)
        if warning:
            log.warning(warning)
            if sys.stderr is not None:
                sys.stderr.write("\n%s\n\n" % warning)
        if args.fake:
            from ..backends.fake import FakeBackend
            backend = FakeBackend()
        elif args.x11:
            from ..backends.x11 import X11Backend
            backend = X11Backend()
        else:
            from ..backends.win32 import Win32Backend
            backend = Win32Backend()
        token = _token(args)
        server = make_server(backend, token, bind, args.port, args.allow_os_shutdown, tuple(args.advertise))
    except Exception as e:
        log.error("guest agent failed to start: %s", e)
        if sys.stderr is not None:
            sys.stderr.write("claude-arms guest: %s\n" % e)
        return 2

    if args.exchange:
        write_handshake(args.exchange, server.url, token, server.guest.boot_id)
    if args.token_file:
        write_token_file(args.token_file, token)
    _say("claude-arms guest %s listening on %s (backend: %s)" % (__version__, server.url, backend.name))
    if not args.exchange and not args.token_file and sys.stderr is not None:
        sys.stderr.write("token: %s\n" % token)

    def _stop(*_a):
        import threading
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGINT, _stop)
    if hasattr(signal, "SIGBREAK"):
        signal.signal(signal.SIGBREAK, _stop)
    try:
        server.serve_forever(poll_interval=0.2)
    finally:
        server.server_close()
    log.info("guest agent stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
