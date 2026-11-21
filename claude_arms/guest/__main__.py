"""``python -m claude_arms.guest`` - run the guest agent inside the parallel world.

Examples::

    # Inside Windows Sandbox (claude-arms generates this command for you):
    pythonw -s -m claude_arms.guest --supervise --bind auto --exchange C:\\arms\\exchange --allow-os-shutdown

    # Inside a Hyper-V VM / another PC you control (see "A VM or another PC instead" in the README):
    python -m claude_arms.guest --bind 192.168.1.50 --port 47801 --token-file C:\\arms\\token.txt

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
from .server import detect_interface_ip, make_server, write_handshake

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


def _token(args: argparse.Namespace) -> str:
    env = os.environ.get("ARMS_GUEST_TOKEN", "").strip()
    if env:
        if len(env) < 32:
            raise SystemExit("ARMS_GUEST_TOKEN must be at least 32 characters")
        return env
    return secrets.token_urlsafe(32)


def supervise(argv) -> int:
    """Run the agent as a child process and restart it if it crashes (max 10 restarts)."""
    child_args = [a for a in argv if a != "--supervise"]
    cmd = [sys.executable, "-s", "-m", "claude_arms.guest"] + child_args
    pkg_parent = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    restarts = 0
    while True:
        started = time.monotonic()
        code = subprocess.call(cmd, cwd=pkg_parent, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if code == 0:
            return 0
        if time.monotonic() - started > 300:
            restarts = 0  # it ran fine for a while; reset the budget
        restarts += 1
        if restarts > 10:
            return code
        time.sleep(min(2 * restarts, 10))


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    p = argparse.ArgumentParser(prog="python -m claude_arms.guest", description="claude-arms guest agent")
    p.add_argument("--bind", default="auto", help="IP address to listen on, or 'auto' (default route interface)")
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="TCP port (0 = any free port)")
    p.add_argument("--exchange", default="", help="folder shared with the host: guest.json + guest.log go here")
    p.add_argument("--token-file", default="", help="write the bearer token to this file (VM setups)")
    p.add_argument("--allow-os-shutdown", action="store_true", help="let world_stop shut this OS down (sandbox)")
    p.add_argument("--supervise", action="store_true", help="restart the agent if it crashes")
    p.add_argument("--fake", action="store_true", help="fake desktop (tests): no real input or capture")
    p.add_argument("--log", default="", help="log file (default: <exchange>/guest.log or stderr)")
    p.add_argument("--version", action="version", version=__version__)
    args = p.parse_args(argv)

    if args.supervise:
        return supervise(argv)

    _setup_logging(args.log or (os.path.join(args.exchange, "guest.log") if args.exchange else ""))
    log = logging.getLogger("claude_arms.guest")
    try:
        bind = detect_interface_ip() if args.bind == "auto" else args.bind
        if args.fake:
            from ..backends.fake import FakeBackend
            backend = FakeBackend()
        else:
            from ..backends.win32 import Win32Backend
            backend = Win32Backend()
        token = _token(args)
        server = make_server(backend, token, bind, args.port, args.allow_os_shutdown)
    except Exception as e:
        log.error("guest agent failed to start: %s", e)
        if sys.stderr is not None:
            sys.stderr.write("claude-arms guest: %s\n" % e)
        return 2

    if args.exchange:
        write_handshake(args.exchange, server.url, token, server.guest.boot_id)
    if args.token_file:
        with open(args.token_file, "w", encoding="utf-8") as f:
            f.write(token)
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
