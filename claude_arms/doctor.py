"""``python -m claude_arms doctor`` and the ``doctor`` MCP tool: a read-only health check.

It never enables a feature, never starts or stops anything and never touches the desktop. Each check returns
(status, name, detail, fix) with status "ok", "warn" or "fail"; the report prints a green/red list.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from typing import Callable, List, Mapping, Optional, Tuple

from .config import PROFILE_WEAKENING, Config, read_token_file
from .world import sandbox as SB
from .world.lock import WorldLock

Check = Tuple[str, str, str, str]

ENABLE_SANDBOX = ("open PowerShell as Administrator, run: Enable-WindowsOptionalFeature -Online "
                  "-FeatureName Containers-DisposableClientVM -All   then reboot (needs Windows Pro/Enterprise/"
                  "Education and CPU virtualization on in BIOS/UEFI)")


def _docker_probe() -> Tuple[Optional[str], str]:
    """(docker path, server answer): read-only ``docker version``; the answer is '' when the daemon is down."""
    exe = shutil.which("docker")
    if not exe:
        return None, ""
    try:
        r = subprocess.run([exe, "version", "--format", "{{.Server.Version}}"], stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=10)
        return exe, (r.stdout or "").strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return exe, ""


def run_checks(env: Optional[Mapping[str, str]] = None, platform: Optional[str] = None,
               version: Optional[Tuple[int, int]] = None,
               sandbox_exe: Optional[Callable[[], Optional[str]]] = None,
               docker: Optional[Callable[[], Tuple[Optional[str], str]]] = None,
               clock: Callable[[], float] = time.time, cfg: Optional[Config] = None) -> List[Check]:
    """The checks. *cfg*: the configuration a running server uses (the doctor tool), so the report shows what this
    session runs with even if vobank.conf changed since; None: read it now (env None: the real environment over the
    family profile, vobank.conf)."""
    cfg = cfg or Config.from_env(env)
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    version = tuple(sys.version_info[:2]) if version is None else version  # type: ignore[assignment]
    out: List[Check] = []

    if version >= (3, 9):
        out.append(("ok", "Python", "%d.%d" % version, ""))
    else:
        out.append(("fail", "Python", "%d.%d is too old" % version, "install Python 3.9 or newer from python.org"))

    src = dict(cfg.profile_sources)
    if src:
        weak = sorted(k for k in src if k in PROFILE_WEAKENING)
        out.append(("warn" if weak else "ok", "Profile", "%s sets %s" % (cfg.profile_path, ", ".join(
            "%s (%s)" % (k, v) for k, v in src.items()))[:300],
                    ("WEAKENED from the profile: %s - check that you want them" % ", ".join(weak)) if weak else ""))
    else:
        out.append(("ok", "Profile", "nothing set from %s (optional; environment variables win)"
                    % (cfg.profile_path or "vobank.conf"), ""))
    on_win = platform.startswith("win")
    if on_win:
        exe = (sandbox_exe or SB.sandbox_exe)()
        if exe:
            out.append(("ok", "Windows Sandbox", "enabled (%s)" % exe, ""))
        else:
            out.append(("fail", "Windows Sandbox", "not enabled (WindowsSandbox.exe is missing)", ENABLE_SANDBOX))
        py = sys.executable or ""
        if "WindowsApps" in py:
            out.append(("warn", "Python install", "Microsoft Store Python (%s)" % py,
                        "the sandbox maps your Python folder; install the regular python.org build instead"))
    else:
        out.append(("warn", "Windows Sandbox", "not Windows: only the Linux world (Docker) or a VM applies",
                    "see docs/linux-world.md"))

    if cfg.world_project and cfg.world_url:
        out.append(("warn", "World project", "ARMS_WORLD_PROJECT is not used: ARMS_WORLD_URL points at a "
                    "remote/container world", "mount the project when starting the container (docs/linux-world.md)"))
    elif cfg.world_project:
        from .world import project as PJ
        try:
            mode = PJ.check_mode(cfg.world_project_mode)
            state = os.path.dirname(SB.layout(cfg.state_dir).exchange_dir)  # the same refusal list as world_start
            checked = PJ.validate_project(cfg.world_project, env, mode=mode, forbidden=[state, cfg.state_dir])
            if mode == "live":
                out.append(("warn", "World project", PJ.describe(checked, mode, warn=False), PJ.LIVE_WARNING))
            else:
                out.append(("ok", "World project", PJ.describe(checked, mode), ""))
        except PJ.ProjectError as e:
            out.append(("fail", "World project", "ARMS_WORLD_PROJECT refused: %s" % e,
                        "point ARMS_WORLD_PROJECT at the project folder (not a drive root or profile); "
                        "ARMS_WORLD_PROJECT_MODE is snapshot or live"))
    else:
        out.append(("ok", "World project", "none (world_start project=<folder> or ARMS_WORLD_PROJECT shows one)", ""))

    dpath, dver = (docker or _docker_probe)()
    if dpath is None:
        out.append(("warn" if on_win else "fail", "Docker (Linux world)", "docker not found",
                    "optional on Windows (needed only for the Linux world): install Docker Desktop"))
    elif not dver:
        out.append(("warn", "Docker (Linux world)", "docker found but its engine does not answer",
                    "start Docker Desktop and wait until it says 'running'"))
    else:
        out.append(("ok", "Docker (Linux world)", "engine %s" % dver, ""))

    if cfg.world_token_error:
        out.append(("fail", "World token", cfg.world_token_error,
                    "fix or unset ARMS_WORLD_TOKEN / ARMS_WORLD_TOKEN_FILE"))
    elif env.get("ARMS_WORLD_TOKEN_FILE", "").strip():
        _, problem = read_token_file(env["ARMS_WORLD_TOKEN_FILE"].strip())
        out.append(("fail", "World token", problem, "point ARMS_WORLD_TOKEN_FILE at a file with one token line")
                   if problem else ("ok", "World token", "token file readable", ""))
    elif cfg.world_url:
        out.append(("warn", "World token", "ARMS_WORLD_URL is set without a token",
                    "set ARMS_WORLD_TOKEN_FILE to the guest agent's token file"))
    else:
        out.append(("ok", "World token", "not needed for the Windows Sandbox world", ""))

    state = cfg.state_dir
    probe = state
    while probe and not os.path.exists(probe) and os.path.dirname(probe) != probe:
        probe = os.path.dirname(probe)  # read-only: a folder that does not exist yet needs a writable parent
    writable = bool(probe) and os.access(probe, os.W_OK)
    out.append(("ok", "State folder", state, "") if writable else
               ("fail", "State folder", "%s is not writable" % state, "set ARMS_STATE_DIR to a folder you own"))
    for w in cfg.warnings[:5]:
        out.append(("warn", "Config", w[:200], "check the ARMS_* variables"))

    lock = WorldLock(os.path.join(state, "world"), clock=clock)
    rec = lock.read()
    if rec is None:
        out.append(("ok", "World owner", "no session owns the world", ""))
    else:
        age = int(max(0, clock() - rec["heartbeat"]))
        since = time.strftime("%H:%M", time.localtime(rec["since"])) if rec["since"] else "?"
        if lock.stale(rec):
            out.append(("warn", "World owner", "stale lock from pid %d (silent for %d min, since %s)"
                        % (rec["pid"], age // 60, since), "the next session takes it over automatically"))
        else:
            out.append(("ok", "World owner", "session pid %d since %s (heartbeat %d s ago)"
                        % (rec["pid"], since, age), "call world_stop in that session to free it"))
    if on_win:
        try:
            procs = SB.running_sandbox_processes()
        except Exception:
            procs = []
        out.append(("ok", "World running", "a Windows Sandbox is running", "") if procs else
                   ("ok", "World running", "no sandbox is running", ""))
    return out


def render(checks: List[Check], color: bool = False) -> str:
    g, r, y, z = ("\033[32m", "\033[31m", "\033[33m", "\033[0m") if color else ("", "", "", "")
    mark = {"ok": (g, "[ OK ]"), "warn": (y, "[WARN]"), "fail": (r, "[FAIL]")}
    lines = []
    for status, name, detail, fix in checks:
        c, tag = mark[status]
        lines.append("%s%s%s %s: %s" % (c, tag, z, name, detail))
        if fix and status != "ok" or (fix and name == "World owner"):
            lines.append("         fix: %s" % fix)
    bad = sum(1 for c in checks if c[0] == "fail")
    lines.append("%d problem(s) to fix." % bad if bad else "All required checks passed.")
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    checks = run_checks()
    sys.stdout.write(render(checks, color=sys.stdout.isatty()) + "\n")
    return 1 if any(c[0] == "fail" for c in checks) else 0
