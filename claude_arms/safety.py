"""Safety layer: rate limiting, fail-safe, human-activity yield, secret heuristics, audit log.

See SECURITY.md for the threat model. Everything here is independent of Win32 so it
can be unit-tested with fake probes.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import threading
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from . import keys as K


class SafetyError(RuntimeError):
    """An action was refused for safety reasons; the message tells the model what to do."""


# --- rate limiting --------------------------------------------------------------------

class RateLimiter:
    """Token bucket: ``burst`` actions at once, refilled at ``per_minute``.

    A short wait (<= ``max_wait`` s) is absorbed by sleeping; a runaway loop gets refused.
    """

    def __init__(self, per_minute: int, burst: int, max_wait: float = 2.0,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep) -> None:
        self.rate = per_minute / 60.0
        self.burst = float(max(1, burst))
        self.tokens = self.burst
        self.max_wait = max_wait
        self.clock, self.sleep = clock, sleep
        self.last = clock()
        self.lock = threading.Lock()

    def acquire(self) -> None:
        with self.lock:
            now = self.clock()
            self.tokens = min(self.burst, self.tokens + (now - self.last) * self.rate)
            self.last = now
            if self.tokens >= 1:
                self.tokens -= 1
                return
            wait = (1 - self.tokens) / self.rate
            if wait > self.max_wait:
                raise SafetyError("rate limit: too many actions (limit %d/min). Slow down: take a screenshot, "
                                  "think, then act. If you are stuck in a loop, stop and report."
                                  % round(self.rate * 60))
            self.sleep(wait)
            self.tokens = 0.0
            self.last = self.clock()


# --- secrets heuristics ---------------------------------------------------------------

_SECRET_PATTERNS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("private key", re.compile(r"-----BEGIN (?:[A-Z]+ )*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{40,})\b")),
    ("API key (sk-...)", re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_\-]{20,}")),
    ("Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("Stripe key", re.compile(r"\b[rs]k_(?:live|test)_[0-9A-Za-z]{16,}")),
    ("JWT", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("credential assignment", re.compile(
        r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)\s*[:=]\s*\S{6,}")),
]
_TOKENISH = re.compile(r"[A-Za-z0-9+/=_\-]{32,}")


def _entropy(s: str) -> float:
    counts: Dict[str, int] = {}
    for ch in s:
        counts[ch] = counts.get(ch, 0) + 1
    n = float(len(s))
    return -sum(c / n * math.log2(c / n) for c in counts.values())


def looks_secret(text: str) -> Optional[str]:
    """Return a reason if ``text`` probably contains a credential, else None.

    Heuristic only: it catches well-known token formats and long random-looking
    strings. It cannot recognise an ordinary password; see SECURITY.md.
    """
    for name, pat in _SECRET_PATTERNS:
        if pat.search(text):
            return name
    for m in _TOKENISH.finditer(text):
        s = m.group(0)
        classes = sum(bool(re.search(p, s)) for p in ("[a-z]", "[A-Z]", "[0-9]"))
        if classes >= 3 and _entropy(s) > 4.3:
            return "long random-looking token"
    return None


def redact_text(text: str) -> Dict:
    """What the audit log keeps of typed text."""
    reason = looks_secret(text)
    out: Dict = {"chars": len(text), "sha256_12": hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]}
    if reason:
        out["redacted"] = reason
    else:
        out["preview"] = text[:48] + ("..." if len(text) > 48 else "")
    return out


# --- host guard: fail-safe + yield to the human ----------------------------------------

class HostProbe:
    """What the guard needs from the real desktop (implemented by Win32Backend)."""

    def cursor_pos(self) -> Tuple[int, int]:  # pragma: no cover - interface
        raise NotImplementedError

    def last_input_tick(self) -> int:  # pragma: no cover
        raise NotImplementedError

    def key_down(self, vk: int) -> bool:  # pragma: no cover
        raise NotImplementedError


CORNER = 3  # px: (0..2, 0..2) of the primary monitor


def in_failsafe_corner(x: int, y: int) -> bool:
    return 0 <= x < CORNER and 0 <= y < CORNER


class HostGuard:
    """Refuses host actions after the fail-safe trips, and yields when a human is active.

    * Fail-safe: mouse in the top-left corner of the primary monitor, or the hotkey
      held down. A background thread polls every 50 ms, so a quick flick counts. Once
      tripped it stays tripped for the life of the server process: only the human
      can re-arm it (restart the MCP server, e.g. ``/mcp`` -> reconnect).
    * Yield: if any keyboard/mouse input that did not come from claude-arms happened
      since our last action or screenshot (``GetLastInputInfo`` moved), the next action
      is refused once so the model re-checks the screen.
    """

    def __init__(self, probe: HostProbe, corner: bool = True, hotkey: str = "ctrl+alt+f12",
                 yield_to_human: bool = True, poll: float = 0.05) -> None:
        self.probe = probe
        self.corner = corner
        self.hotkey_vks = [K.VK[n][0] for n in K.parse_combo(hotkey)] if hotkey else []
        self.hotkey = hotkey
        self.yield_to_human = yield_to_human
        self.poll = poll
        self.tripped: Optional[str] = None
        self.baseline: Optional[int] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="arms-failsafe", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(self.poll):
            try:
                self.check_failsafe()
            except Exception:
                pass

    def trip(self, reason: str) -> None:
        with self._lock:
            if self.tripped is None:
                self.tripped = reason

    def check_failsafe(self) -> None:
        if self.tripped:
            return
        if self.corner:
            x, y = self.probe.cursor_pos()
            if in_failsafe_corner(x, y):
                self.trip("mouse moved to the top-left corner")
                return
        if self.hotkey_vks and all(self.probe.key_down(vk) for vk in self.hotkey_vks):
            self.trip("fail-safe hotkey %s pressed" % self.hotkey)

    def before_action(self) -> None:
        self.check_failsafe()
        if self.tripped:
            raise SafetyError(
                "FAIL-SAFE TRIPPED (%s): the human stopped host control. All host actions are refused "
                "until the human re-arms it by restarting the claude-arms MCP server. Do not try to work "
                "around this; stop and tell the user." % self.tripped)
        if self.yield_to_human and self.baseline is not None:
            now = self.probe.last_input_tick()
            if now != self.baseline:
                self.baseline = now
                raise SafetyError(
                    "a human is using this PC: mouse/keyboard input that did not come from claude-arms happened "
                    "since your last step. Action NOT performed. Take a screenshot to see the current state; if "
                    "the user is working, stop and ask them (or use the parallel world instead).")

    def settle(self) -> None:
        """Record the input baseline after our own action or a screenshot."""
        self.baseline = self.probe.last_input_tick()


def check_target_point(x: int, y: int) -> None:
    if in_failsafe_corner(x, y):
        raise SafetyError("the top-left %dx%d pixels of the primary monitor are the fail-safe corner and "
                          "cannot be targeted on the host" % (CORNER, CORNER))


# --- audit log -------------------------------------------------------------------------

class AuditLog:
    """Append-only JSON-lines log of every action (no screenshots unless enabled)."""

    MAX_BYTES = 10 * 1024 * 1024

    def __init__(self, path: str, screenshots_dir: Optional[str] = None) -> None:
        self.path = path
        self.screenshots_dir = screenshots_dir
        self._lock = threading.Lock()
        self.session = hashlib.sha256(os.urandom(16)).hexdigest()[:8]
        self.broken: Optional[str] = None

    def write(self, entry: Dict) -> None:
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S") + ".%03d" % (int(time.time() * 1000) % 1000),
               "session": self.session}
        rec.update(entry)
        line = json.dumps(rec, ensure_ascii=False, default=str) + "\n"
        with self._lock:
            try:
                os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
                try:
                    if os.path.getsize(self.path) > self.MAX_BYTES:
                        os.replace(self.path, self.path + ".1")
                except OSError:
                    pass
                with open(self.path, "a", encoding="utf-8") as f:
                    f.write(line)
                self.broken = None
            except OSError as e:
                self.broken = str(e)

    def save_screenshot(self, png: bytes) -> Optional[str]:
        if not self.screenshots_dir:
            return None
        try:
            os.makedirs(self.screenshots_dir, exist_ok=True)
            name = "%s-%s-%d.png" % (time.strftime("%Y%m%d-%H%M%S"), self.session, int(time.time() * 1000) % 1000)
            p = os.path.join(self.screenshots_dir, name)
            with open(p, "wb") as f:
                f.write(png)
            return p
        except OSError:
            return None


def summarize_args(tool: str, args: Dict) -> Dict:
    """Arguments as they go to the audit log (typed text is redacted/previewed)."""
    out = {}
    for k, v in args.items():
        if tool == "type_text" and k == "text" and isinstance(v, str):
            out["text"] = redact_text(v)
        elif isinstance(v, str) and len(v) > 200:
            out[k] = v[:200] + "..."
        else:
            out[k] = v
    return out


def secret_guard(text: str, allow: bool) -> None:
    if allow:
        return
    reason = looks_secret(text)
    if reason:
        raise SafetyError(
            "refused to type text that looks like a secret (%s). Never paste credentials into GUIs on your own; "
            "ask the user to type it themselves. (The user can disable this check with ARMS_ALLOW_SECRETS=1.)"
            % reason)


def check_hotkey(hotkey: str) -> Sequence[str]:
    return K.parse_combo(hotkey)
