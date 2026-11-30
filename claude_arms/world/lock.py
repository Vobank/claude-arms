"""Ownership lock for the one shared world (one Windows Sandbox per PC, state in one folder).

A small JSON file next to the world's other files names the session that owns the world and carries a
heartbeat timestamp. A second session is refused with a clear message while the heartbeat is fresh; once it
is older than ``STALE_S`` (the owner crashed or its PC slept) the lock may be taken over. Nothing here
touches the real desktop or the OS: it only reads and writes that one file.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Callable, Dict, Optional

LOCK_NAME = "owner.json"
STALE_S = 600.0  # an owner whose heartbeat is older than this (10 min) is considered gone
HEARTBEAT_S = 30.0  # how often a live owner refreshes the heartbeat
MAX_BYTES = 4096


class WorldBusy(Exception):
    """The world belongs to another live session."""


def _clock_hhmm(ts: float) -> str:
    try:
        return time.strftime("%H:%M", time.localtime(ts))
    except (OverflowError, OSError, ValueError):
        return "?"


class WorldLock:
    def __init__(self, directory: str, clock: Callable[[], float] = time.time,
                 pid: Optional[int] = None, stale_s: float = STALE_S) -> None:
        self.path = os.path.join(directory, LOCK_NAME)
        self.clock = clock
        self.pid = os.getpid() if pid is None else pid
        self.stale_s = stale_s
        self.session_id = uuid.uuid4().hex[:12]

    def read(self) -> Optional[Dict]:
        """The current lock record, or None (absent, unreadable or malformed counts as absent)."""
        return self._read_file(self.path)

    @staticmethod
    def _read_file(path: str) -> Optional[Dict]:
        try:
            with open(path, "rb") as f:
                raw = f.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                return None
            d = json.loads(raw.decode("utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            return None
        if not isinstance(d, dict):
            return None
        try:
            return {"session": str(d.get("session", ""))[:40], "pid": int(d.get("pid", 0)),
                    "since": float(d.get("since", 0)), "heartbeat": float(d.get("heartbeat", 0))}
        except (TypeError, ValueError):
            return None

    def mine(self, rec: Optional[Dict]) -> bool:
        return bool(rec) and rec["session"] == self.session_id

    def stale(self, rec: Dict) -> bool:
        return self.clock() - rec["heartbeat"] > self.stale_s

    def other_owner(self) -> Optional[Dict]:
        """The record of a live owner that is not this session, else None."""
        rec = self.read()
        if rec is None or self.mine(rec) or self.stale(rec):
            return None
        return rec

    def busy_message(self, rec: Dict) -> str:
        return ("the world is in use by another session (pid %d) since %s; call world_stop there or wait "
                "until it is done (a lock whose owner has been silent for %d min is taken over automatically)"
                % (rec["pid"], _clock_hhmm(rec["since"]), int(self.stale_s // 60)))

    def _payload(self, since: float) -> bytes:
        return json.dumps({"session": self.session_id, "pid": self.pid, "since": since,
                           "heartbeat": self.clock()}).encode("utf-8")

    def _create(self, since: float) -> bool:
        """Create the lock file exclusively; False when it already exists. Then re-read: it must hold our id."""
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except (FileExistsError, PermissionError):  # Windows: PermissionError while the file is being deleted
            return False
        try:
            os.write(fd, self._payload(since))
        finally:
            os.close(fd)
        return self.mine(self.read())

    def _rewrite(self, since: float) -> None:
        tmp = "%s.%s.tmp" % (self.path, self.session_id)
        with open(tmp, "wb") as f:
            f.write(self._payload(since))
        for i in range(10):  # on Windows a reader that has the file open can make the replace fail for a moment
            try:
                os.replace(tmp, self.path)
                return
            except PermissionError:
                if i == 9:
                    raise
                time.sleep(0.01)

    def _unreadable_is_fresh(self) -> bool:
        """An existing file that cannot be parsed is usually a creator that has not written yet."""
        try:
            return os.path.getsize(self.path) == 0 and time.time() - os.path.getmtime(self.path) < self.stale_s
        except OSError:
            return False

    def acquire(self) -> None:
        """Take the lock, or raise WorldBusy when another live session holds it."""
        for _ in range(200):
            if self._create(self.clock()):
                return
            rec = self.read()
            if rec is None:
                if os.path.exists(self.path) and self._unreadable_is_fresh():
                    time.sleep(0.01)  # its creator is mid-write: look again
                continue_ = not os.path.exists(self.path) or self._unreadable_is_fresh()
                if continue_:
                    continue
                rec = {"session": "?", "pid": 0, "since": 0.0, "heartbeat": 0.0}  # old garbage: stale
            if self.mine(rec):
                try:
                    self._rewrite(rec["since"])
                except OSError:
                    pass
                return
            if not self.stale(rec):
                raise WorldBusy(self.busy_message(rec))
            if not self._take_over_stale():
                time.sleep(0.005)  # another taker holds the guard: look again
        rec = self.read()
        raise WorldBusy(self.busy_message(rec) if rec else "the world lock could not be taken; try again")

    @staticmethod
    def _clean_stale_guard(guard: str) -> None:
        """A taker that crashed mid-takeover must not block everyone forever. The guard is moved to a unique name
        first and deleted only if it is still the file judged stale (same mtime), so a fresh guard that a third
        taker created meanwhile is put back instead of deleted."""
        try:
            seen = os.path.getmtime(guard)
            if time.time() - seen <= 10:
                return
            mine = "%s.%s.old" % (guard, uuid.uuid4().hex[:8])
            os.rename(guard, mine)
        except OSError:
            return
        try:
            if os.path.getmtime(mine) == seen:
                os.remove(mine)
                return
            os.rename(mine, guard)  # not the stale one: restore it (fails if yet another guard exists)
        except OSError:
            pass
        try:
            os.remove(mine)
        except OSError:
            pass

    def _take_over_stale(self) -> bool:
        """Remove a stale lock while holding an exclusive guard file, so two takers cannot both clear the slot
        and both create it. True when this call held the guard (the caller then loops back to create)."""
        guard = self.path + ".takeover"
        try:
            fd = os.open(guard, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except (FileExistsError, PermissionError):  # Windows: PermissionError while the file is being deleted
            self._clean_stale_guard(guard)
            return False
        os.close(fd)
        try:
            rec = self.read()
            if rec is None or self.stale(rec):  # re-checked under the guard: a fresh lock is left alone
                try:
                    os.remove(self.path)
                except OSError:
                    pass
        finally:
            try:
                os.remove(guard)
            except OSError:
                pass
        return True

    def beat(self) -> bool:
        """Refresh the heartbeat; False when the file no longer holds our id (taken over or removed)."""
        rec = self.read()
        if not self.mine(rec):
            return False
        try:
            self._rewrite(rec["since"])  # type: ignore[index]
        except OSError:
            pass  # still ours; the next beat retries
        return True

    def release(self) -> None:
        if self.mine(self.read()):
            try:
                os.remove(self.path)
            except OSError:
                pass
