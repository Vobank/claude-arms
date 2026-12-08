"""Windows Sandbox support: .wsb generation, boot script, launch detection.

Layout inside the sandbox (all paths fixed, created by MappedFolders)::

    C:\\arms\\python     host Python installation         (read-only)
    C:\\arms\\lib        the claude_arms package          (read-only)
    C:\\arms\\boot       boot.py written by the host      (read-only)
    C:\\arms\\exchange   guest.json + guest.log           (read-write)
    C:\\project        the user's project folder, only when asked (READ-ONLY, never writable)
    C:\\work\\project  a copy of it (secret files left out), only with project_mode=snapshot

LogonCommand runs ``pythonw.exe -s C:\\arms\\boot\\boot.py``, which opens the guest
port in the sandbox's own firewall, starts the supervised guest agent and THEN (snapshot
mode) copies C:\\project to C:\\work\\project, reporting progress in the exchange
folder's project-copy.json (a big project never delays the agent's handshake). Nothing
on the host is changed; the sandbox is discarded when it closes.
"""

from __future__ import annotations

import json
import os
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import List, Optional

from . import project as PJ

SANDBOX_ROOT = "C:\\arms"
SB_PYTHON = SANDBOX_ROOT + "\\python"
SB_LIB = SANDBOX_ROOT + "\\lib"
SB_BOOT = SANDBOX_ROOT + "\\boot"
SB_EXCHANGE = SANDBOX_ROOT + "\\exchange"

ENABLE_COMMAND = "Enable-WindowsOptionalFeature -Online -FeatureName Containers-DisposableClientVM -All"

NOT_ENABLED_MESSAGE = (
    "Windows Sandbox is not enabled on this PC, so the parallel world cannot start.\n"
    "One-time setup (the user must do this; it needs administrator rights and a reboot):\n"
    "  1. Open PowerShell as Administrator.\n"
    "  2. Run:  " + ENABLE_COMMAND + "\n"
    "  3. Reboot.\n"
    "Requirements: Windows 10/11 Pro, Enterprise or Education (not Home), and CPU virtualization enabled "
    "in BIOS/UEFI. Alternatively run the guest agent in a Hyper-V VM or another PC and set ARMS_WORLD_URL "
    "and ARMS_WORLD_TOKEN (see 'A VM or another PC instead' in docs/guide.md). Do not try to enable it yourself; tell the user."
)

SANDBOX_PROCESS_PREFIX = "windowssandbox"


class SandboxError(RuntimeError):
    pass


def windows_dir() -> str:
    """The Windows folder as the OS reports it (``GetSystemWindowsDirectoryW``), never ``%SystemRoot%``: that
    variable can come from a repository's settings and would pick which program ``world_start`` runs."""
    if os.name == "nt":
        try:
            import ctypes
            k32 = ctypes.WinDLL("kernel32")
            k32.GetSystemWindowsDirectoryW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint]
            k32.GetSystemWindowsDirectoryW.restype = ctypes.c_uint
            buf = ctypes.create_unicode_buffer(1024)
            n = k32.GetSystemWindowsDirectoryW(buf, len(buf))
            if 0 < n < len(buf):
                return buf.value
        except Exception:
            pass
    return "C:\\Windows"


def sandbox_exe(system_root: Optional[str] = None) -> Optional[str]:
    """Path of WindowsSandbox.exe, or None if the feature is not enabled. The Windows folder comes from the OS
    (:func:`windows_dir`); ``system_root`` is for tests."""
    root = system_root or windows_dir()
    for sub in ("System32", "Sysnative"):  # Sysnative: 32-bit Python on 64-bit Windows
        p = os.path.join(root, sub, "WindowsSandbox.exe")
        if os.path.isfile(p):
            return p
    return None


def host_python_dir() -> str:
    """The base Python installation to map into the sandbox (a venv resolves to its base)."""
    exe = getattr(sys, "_base_executable", "") or sys.executable
    d = os.path.dirname(os.path.abspath(exe))
    if os.path.isfile(os.path.join(d, "python.exe")):
        return d
    return os.path.abspath(sys.base_prefix)


def check_python_dir(path: str) -> None:
    if "\\windowsapps\\" in path.lower().replace("/", "\\") + "\\":
        raise SandboxError("the Microsoft Store build of Python (%s) cannot be shared with Windows Sandbox. "
                           "Install Python from python.org (3.9+) and run claude-arms with it." % path)
    for exe in ("python.exe", "pythonw.exe"):
        if not os.path.isfile(os.path.join(path, exe)):
            raise SandboxError("no %s in %s; cannot share this Python with the sandbox" % (exe, path))


def package_dir() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass
class SandboxLayout:
    python_dir: str
    package_dir: str
    boot_dir: str
    exchange_dir: str
    wsb_path: str
    project_dir: Optional[str] = None  # validated by project.validate_project
    project_mode: str = "snapshot"


def layout(state_dir: str) -> SandboxLayout:
    w = os.path.join(state_dir, "world")
    return SandboxLayout(host_python_dir(), package_dir(), os.path.join(w, "boot"),
                         os.path.join(w, "exchange"), os.path.join(w, "claude-arms.wsb"))


def build_wsb(lay: SandboxLayout, memory_mb: int = 4096, vgpu: bool = False) -> str:
    """The .wsb XML. Only the exchange folder is writable from inside the sandbox."""
    cfg = ET.Element("Configuration")
    ET.SubElement(cfg, "VGpu").text = "Enable" if vgpu else "Disable"
    ET.SubElement(cfg, "Networking").text = "Enable"  # the host reaches the guest agent over the NAT network
    ET.SubElement(cfg, "ClipboardRedirection").text = "Disable"
    ET.SubElement(cfg, "PrinterRedirection").text = "Disable"
    ET.SubElement(cfg, "AudioInput").text = "Disable"
    ET.SubElement(cfg, "VideoInput").text = "Disable"
    ET.SubElement(cfg, "MemoryInMB").text = str(int(memory_mb))
    mapped = ET.SubElement(cfg, "MappedFolders")
    for host, sandbox, ro in (
        (lay.python_dir, SB_PYTHON, True),
        (lay.package_dir, SB_LIB + "\\claude_arms", True),
        (lay.boot_dir, SB_BOOT, True),
        (lay.exchange_dir, SB_EXCHANGE, False),
    ):
        mf = ET.SubElement(mapped, "MappedFolder")
        ET.SubElement(mf, "HostFolder").text = host
        ET.SubElement(mf, "SandboxFolder").text = sandbox
        ET.SubElement(mf, "ReadOnly").text = "true" if ro else "false"
    if lay.project_dir:  # ALWAYS read-only: the guest agent must not be able to write back to the host
        mf = ET.SubElement(mapped, "MappedFolder")
        ET.SubElement(mf, "HostFolder").text = lay.project_dir
        ET.SubElement(mf, "SandboxFolder").text = PJ.SB_PROJECT
        ET.SubElement(mf, "ReadOnly").text = "true"
    logon = ET.SubElement(cfg, "LogonCommand")
    ET.SubElement(logon, "Command").text = '%s\\pythonw.exe -s "%s\\boot.py"' % (SB_PYTHON, SB_BOOT)
    ET.indent(cfg)
    return ET.tostring(cfg, encoding="unicode") + "\n"


BOOT_TEMPLATE = '''# Generated by claude-arms on the host. Runs inside Windows Sandbox at logon.
import json, os, subprocess, sys
CFG = json.loads(%(cfg)r)
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
log = open(os.path.join(CFG["exchange"], "boot.log"), "a", encoding="utf-8")
# Open the agent port in the sandbox's own firewall (local subnet only). This changes
# only the disposable sandbox, never the host.
try:
    subprocess.call(["netsh", "advfirewall", "firewall", "add", "rule", "name=claude-arms guest",
                     "dir=in", "action=allow", "protocol=TCP", "localport=%%d" %% CFG["port"],
                     "remoteip=localsubnet"], stdout=log, stderr=log, creationflags=NOWIN)
except OSError as e:
    log.write("netsh failed: %%s\\n" %% e)
env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
args = [sys.executable, "-s", "-m", "claude_arms.guest", "--supervise", "--bind", CFG["bind"],
        "--port", str(CFG["port"]), "--exchange", CFG["exchange"], "--allow-os-shutdown"]
log.write("starting: %%r\\n" %% (args,))
log.flush()
subprocess.Popen(args, cwd=CFG["lib"], env=env, stdout=log, stderr=log, creationflags=NOWIN)
# project_mode=snapshot: AFTER the agent has started (a big project must not hold up the handshake), copy the
# read-only snapshot into a writable folder of the sandbox, secret names left out again. Progress goes to
# project-copy.json in the exchange folder, which world_start / world_status report.
P = CFG.get("project")
if P:
    sys.dont_write_bytecode = True
    sys.path.insert(0, CFG["lib"])
    try:
        from claude_arms.world.project import guest_copy
        os.makedirs(os.path.dirname(P["dst"]), exist_ok=True)
        n, size = guest_copy(P["src"], P["dst"], os.path.join(CFG["exchange"], P["status"]))
        log.write("project copied to %%s: %%d files, %%d bytes\\n" %% (P["dst"], n, size))
    except Exception as e:
        log.write("project copy failed: %%s\\n" %% str(e)[:500])
        try:  # guest_copy never ran (import or makedirs failed): say so, or the host waits for a copy that never comes
            st = os.path.join(CFG["exchange"], P["status"])
            with open(st + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"state": "failed", "files": 0, "bytes": 0, "error": str(e)[:300]}, f)
            os.replace(st + ".tmp", st)
        except OSError:
            pass
    log.flush()
'''


def build_boot_script(port: int, bind: str = "auto", project_mode: Optional[str] = None) -> str:
    cfg = {"port": int(port), "bind": bind, "exchange": SB_EXCHANGE, "lib": SB_LIB}
    if project_mode == "snapshot":
        cfg["project"] = {"src": PJ.SB_PROJECT, "dst": PJ.SB_WORK, "status": PJ.COPY_STATUS}
    cfg = json.dumps(cfg)
    return BOOT_TEMPLATE % {"cfg": cfg}


def prepare(lay: SandboxLayout, port: int, bind: str, memory_mb: int, vgpu: bool,
            project: Optional[str] = None, project_mode: str = "snapshot") -> None:
    """Write boot.py and the .wsb; clear stale handshake files."""
    lay.project_dir = project
    lay.project_mode = project_mode
    check_python_dir(lay.python_dir)
    for d in (lay.boot_dir, lay.exchange_dir):
        os.makedirs(d, exist_ok=True)
    for name in ("guest.json", "guest.json.tmp", PJ.COPY_STATUS, PJ.COPY_STATUS + ".tmp"):
        try:
            os.remove(os.path.join(lay.exchange_dir, name))
        except FileNotFoundError:
            pass
    with open(os.path.join(lay.boot_dir, "boot.py"), "w", encoding="utf-8") as f:
        f.write(build_boot_script(port, bind, project_mode if project else None))
    with open(lay.wsb_path, "w", encoding="utf-8") as f:
        f.write(build_wsb(lay, memory_mb, vgpu))


# The sandbox's viewer process; it can outlive the sandbox itself (seen live on Windows 11 26100: after a shutdown from
# inside, WindowsSandboxRemoteSession.exe stayed, windowless, for many minutes after the VM and server had exited).
VIEWER_ONLY = ("windowssandboxremotesession",)
VM_PROCESS_PREFIX = "vmmemwindowssandbox"


def live_sandbox_processes(names: List[str]) -> List[str]:
    """The Windows Sandbox processes among ``names`` (all running process names) if they show a running sandbox, else
    []. A viewer process alone - no server/client process and no VM memory process - is a leftover of a sandbox that
    has already shut down; it does not stop a new one."""
    hits = [n for n in names if isinstance(n, str) and n.lower().startswith(SANDBOX_PROCESS_PREFIX)]
    core = [n for n in hits if os.path.splitext(n.lower())[0] not in VIEWER_ONLY]
    vm = [n for n in names if isinstance(n, str) and n.lower().startswith(VM_PROCESS_PREFIX)]
    if not core and not vm:
        return []
    return hits + vm  # the VM memory process alone (a VM still shutting down) is a running sandbox too


def running_sandbox_processes() -> List[str]:
    if sys.platform != "win32":
        return []
    try:
        from ..backends.win32.windows import running_process_names
    except ImportError:
        return []
    return live_sandbox_processes(running_process_names())


def is_link(path: str) -> bool:
    """True if ``path`` is a symlink, junction or other reparse point."""
    import stat
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return bool(stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400)


def open_plain_file(path: str):
    """Open a file the sandbox can write for binary reading, refusing links: a symlink, a junction or any
    other reparse point (or anything that is not a regular file) raises OSError. ``O_NOFOLLOW`` is used where
    the platform has it; the lstat check covers Windows."""
    import stat
    st = os.lstat(path)
    if stat.S_ISLNK(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400 or not stat.S_ISREG(st.st_mode):
        raise OSError("refusing a link or a non-regular file: %s" % path)
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        st2 = os.fstat(fd)
        # st_ino 0 (no file ids) is not skipped: (0, dev) must still equal on both sides, and a file that
        # reports ino 0 on one side only is refused as changed
        if not stat.S_ISREG(st2.st_mode) or (st.st_ino, st.st_dev) != (st2.st_ino, st2.st_dev):
            raise OSError("the file changed while opening: %s" % path)
        return os.fdopen(fd, "rb")
    except BaseException:
        os.close(fd)
        raise


def tail(path: str, max_bytes: int = 1500) -> str:
    """At most the last ``max_bytes`` bytes of a file (never the whole file: the sandbox writes it)."""
    try:
        with open_plain_file(path) as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - max_bytes))
            return f.read(max_bytes).decode("utf-8", "replace")
    except OSError:
        return ""


def file_size(path: str) -> int:
    try:
        import stat
        st = os.lstat(path)
        if not stat.S_ISREG(st.st_mode) or getattr(st, "st_file_attributes", 0) & 0x400:
            return 0
        return st.st_size
    except OSError:
        return 0
