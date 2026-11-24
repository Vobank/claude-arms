"""A deterministic in-memory backend for tests and dry runs. It never touches the desktop.

It simulates a scaled 2560x1440 primary monitor plus a second monitor to the left
(negative coordinates), records every action in ``self.log`` (physical pixels), and
keeps a fake cursor and a fake window list.
"""

from __future__ import annotations

import itertools
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple

from .base import AbortCheck, Backend, BackendError, Capture, check_abort
from ..geometry import Monitor, Rect, order_monitors
from .. import keys as K, png, uia
from ..safety import SafetyError


_RUNTIME_IDS = itertools.count(1000)  # every fake element gets a runtime id when it is first read, and keeps it


PASSIVE_TYPES = (50020, 50006)  # Text, Image: the only elements a point may hit on the way down into the target


class FakeBackend(Backend):
    name = "fake"

    def __init__(self, monitors: Optional[Sequence[Tuple[Rect, bool, int]]] = None) -> None:
        self._monitors = order_monitors(monitors or [
            (Rect(0, 0, 2560, 1440), True, 144),
            (Rect(-1920, 0, 1920, 1080), False, 96),
        ])
        self.cursor = (100, 100)
        self.log: List[Dict] = []
        self.typed = ""
        self.windows = [
            {"handle": 101, "title": "Untitled - Notepad", "process": "notepad.exe", "pid": 4242,
             "rect": [200, 150, 1200, 800], "minimized": False, "maximized": False, "foreground": True},
            {"handle": 102, "title": "Calculator", "process": "CalculatorApp.exe", "pid": 4343,
             "rect": [1500, 300, 400, 600], "minimized": True, "maximized": False, "foreground": False},
        ]
        self.fg_class: Optional[str] = "Notepad"
        # What foreground_info() / window_info_at() report (tests replace it; None = cannot be identified).
        self.fg_info: Optional[Dict] = {"process": "notepad.exe", "class": "Notepad", "title": "Untitled - Notepad"}
        self.point_info = None  # callable (x, y) -> info for window_info_at; default: the foreground window
        self.after_chunk = None  # tests: called after each typed chunk / key combo / wheel notch
        self.last_sent = None  # the key combo / text chunk sent last (for after_chunk)
        # UI elements (ui_elements): handle -> {"handle", "info" (as foreground_info, with pid), "rect", "tree": raw
        # elements with "children"}; tests replace it. ``ui_block``: an Event the walk waits on (a hung app).
        self.ui: Dict[int, Dict] = {101: {"handle": 101, "rect": [200, 150, 1200, 800],
                                          "info": {"process": "notepad.exe", "class": "Notepad",
                                                   "title": "Untitled - Notepad", "pid": 4242},
                                          "tree": [{"name": "File", "control_type": 50011, "rect": [210, 190, 40, 24]},
                                                   {"name": "Text editor", "control_type": 50004,
                                                    "automation_id": "15", "rect": [210, 230, 1180, 700],
                                                    "focused": True}]}}
        self.ui_foreground: Optional[int] = 101
        self.ui_block: Optional[threading.Event] = None
        self.ui_hook = None  # tests: called (no arguments) whenever the walk lists a node's children
        self.ui_procs: Dict[int, str] = {}  # pid -> program name, for the content process of a UWP frame
        # window handle -> {"class", "title", "process", "pid", "parent" (the frame's handle)}: the real windows of a
        # UWP frame's CoreWindow elements (their "native_hwnd"); tests fill it.
        self.ui_hwnds: Dict[int, Dict] = {}
        self.ui_runner = uia.Bounded()
        self.ui_point_error: Optional[str] = None  # element_at_point_matches fails with this message
        self._lock = threading.Lock()

    def _record(self, op: str, **kw) -> None:
        with self._lock:
            self.log.append(dict(op=op, **kw))

    def monitors(self) -> List[Monitor]:
        return list(self._monitors)

    def capture(self, src: Rect, width: int, height: int, cursor: bool = True) -> Capture:
        if width <= 0 or height <= 0:
            raise BackendError("empty capture area")
        self._record("capture", src=src.to_list(), width=width, height=height)
        return Capture(png.solid_png(width, height, (40, 90, 160)), width, height, False)

    def cursor_pos(self) -> Tuple[int, int]:
        return self.cursor

    def _inside(self, x: int, y: int) -> None:
        if not any(m.rect.contains(x, y) for m in self._monitors):
            raise BackendError("(%d, %d) is not on any monitor" % (x, y))

    def move(self, x: int, y: int) -> None:
        self._inside(x, y)
        self.cursor = (x, y)
        self._record("move", x=x, y=y)

    def click(self, x: int, y: int, button: str = "left", count: int = 1,
              modifiers: Sequence[str] = (), between: Optional[AbortCheck] = None) -> None:
        self._inside(x, y)
        self.cursor = (x, y)
        done = 0
        try:
            for i in range(count):
                if i:
                    check_abort(between, i, count, "clicks")
                done += 1
                self._step()  # tests: what the click changed (a list item selected -> the name box shows it)
        finally:
            if done:
                self._record("click", x=x, y=y, button=button, count=done, modifiers=list(modifiers))

    def _step(self) -> None:
        if self.after_chunk is not None:
            self.after_chunk()

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left",
             abort: Optional[AbortCheck] = None) -> None:
        self._inside(x1, y1)
        self._inside(x2, y2)
        check_abort(abort, 0, 1, "drags")
        self.cursor = (x2, y2)
        self._record("drag", x1=x1, y1=y1, x2=x2, y2=y2, button=button)

    def scroll(self, x: int, y: int, dx: int, dy: int, abort: Optional[AbortCheck] = None) -> None:
        self._inside(x, y)
        self.cursor = (x, y)
        total = abs(dx) + abs(dy)
        for i in range(total):
            check_abort(abort, i, total, "wheel notches")
            self._step()
        self._record("scroll", x=x, y=y, dx=dx, dy=dy)

    def press_keys(self, combos: List[List[str]], abort: Optional[AbortCheck] = None) -> None:
        for c in combos:
            for k in c:
                K.canonical(k)
        done: List[List[str]] = []
        try:
            for i, c in enumerate(combos):
                check_abort(abort, i, len(combos), "key combos")
                done.append(c)
                self.last_sent = c
                self._step()
        finally:
            if done:
                self._record("keys", combos=done)

    def type_text(self, text: str, abort: Optional[AbortCheck] = None) -> None:
        K.text_plan(text)  # same validation as the real backend
        typed = ""
        try:
            for piece in K.text_chunks(text):
                check_abort(abort, len(typed), len(text), "characters")
                typed += piece
                self.typed += piece
                self.last_sent = piece
                self._step()
        finally:
            if typed:
                self._record("type", text=typed)

    def foreground_class(self) -> Optional[str]:
        return self.fg_class

    def foreground_info(self) -> Optional[Dict]:
        return dict(self.fg_info) if self.fg_info is not None else None

    def window_info_at(self, x: int, y: int) -> Optional[Dict]:
        if self.point_info is not None:
            return self.point_info(x, y)
        return self.foreground_info()

    def list_windows(self) -> List[Dict]:
        return [dict(w) for w in self.windows]

    # --- UI elements: the same walker, caps and hard timeout as the Win32 backend, over ``self.ui`` ---
    def ui_elements(self, query: Dict, window_check=None) -> Dict:
        handle = query.get("handle")
        title = (query.get("title") or "").lower()
        proc = (query.get("process") or "").lower().replace(".exe", "")
        if handle is not None:
            win = self.ui.get(handle)
        elif title or proc:
            win = next((w for w in self.ui.values()
                        if (not title or title in str(w["info"].get("title", "")).lower())
                        and (not proc or str(w["info"].get("process", "")).lower().replace(".exe", "") == proc)),
                       None)
        else:
            win = self.ui.get(self.ui_foreground) if self.ui_foreground is not None else None
        if win is None:
            raise BackendError("no such window" if handle is not None or title or proc else "no foreground window")
        info = dict(win["info"], handle=win["handle"], rect=list(win.get("rect") or [0, 0, 0, 0]))
        if query.get("on_screen_only") and any(win.get(k) for k in ("minimized", "cloaked", "off_monitor", "transparent")):
            raise SafetyError("refused on the user's real desktop: the window is minimized or hidden - its "
                              "elements are not listed while the user cannot see it.")
        if window_check is not None:
            window_check(dict(info))
        self._record("ui_elements", handle=win["handle"])
        frame = win["handle"]

        def hwnd_info(h: int) -> Optional[Dict]:
            w = self.ui_hwnds.get(h)
            return dict(w, child_of_frame=w.get("parent") == frame) if w is not None else None
        proc_of = lambda pid: self.ui_procs.get(pid, "")  # noqa: E731
        foreign = uia.make_foreign(info.get("pid"), info.get("process"), uia.hosted_app_check(
            proc_of, bool(query.get("on_screen_only")), None, hwnd_info))

        def children(node: Dict):
            if self.ui_block is not None:
                self.ui_block.wait()  # tests: an app that does not answer
            if self.ui_hook is not None:
                self.ui_hook()
            kids = node.get("children") or []
            for i, k in enumerate(kids):
                if k.get("positional"):  # a legacy Win32 control: the runtime id is the position (reused after a delete)
                    k["runtime_id"] = [42, 0xfffffffc, i]
            return kids

        def read(n: Dict) -> Dict:
            rid = n.setdefault("runtime_id", [42, next(_RUNTIME_IDS)])
            return dict(n, pid=n.get("pid", info.get("pid")), runtime_id=rid)

        def run():
            deadline = time.monotonic() + query["timeout"] * uia.COOPERATIVE_SHARE
            return uia.walk({"children": win.get("tree") or []}, children, read, query, deadline,
                            foreign=foreign, root_hwnd=win["handle"],
                            inherit_from=info.get("pid") if win.get("uia_no_pids") else 0)
        res = self.ui_runner.run(run, query["timeout"])
        # After the read, like the real backend: still the same window, still allowed, still on screen.
        if self.ui.get(win["handle"]) is not win:
            raise BackendError("the window changed while its elements were read (it closed or was replaced); "
                               "nothing was returned. Take a screenshot and try again.")
        if window_check is not None:
            window_check(dict(win["info"], handle=win["handle"], rect=list(win.get("rect") or [0, 0, 0, 0])))
            for pid, h in foreign.adopted:  # the hosted app's window: still a child of the frame, still allowed
                hosted = uia.hosted_window(hwnd_info, proc_of, pid, h)
                if hosted is None:
                    raise BackendError("the window changed while its elements were read (it closed or was replaced); "
                                       "nothing was returned. Take a screenshot and try again.")
                window_check(hosted)
        if query.get("on_screen_only") and any(win.get(k) for k in ("minimized", "cloaked", "off_monitor", "transparent")):
            raise SafetyError("refused on the user's real desktop: the window is minimized or hidden - its "
                              "elements are not listed while the user cannot see it.")
        res["window"] = {k: info.get(k) for k in ("handle", "title", "process", "class", "pid", "rect")}
        return res

    def element_at_point_matches(self, runtime_id, x: int, y: int, exact: bool = False,
                                 element_id: Optional[str] = None) -> bool:
        """The element at (x, y) is the topmost one whose rectangle holds the point (later siblings are drawn over
        earlier ones, children over their parent) in the windows whose tree holds ``runtime_id``; true if it is that
        element or below it. ``ui_point_error``: tests make the check fail (COM failure)."""
        self._record("element_at_point", x=x, y=y)
        if self.ui_point_error is not None:
            raise BackendError(self.ui_point_error)
        want = tuple(v & 0xFFFFFFFF for v in runtime_id)
        found: List[bool] = []
        changed: List[bool] = []

        def reindex(nodes):  # positional (legacy Win32) runtime ids follow the CURRENT position, like the real thing
            for i, k in enumerate(nodes):
                if k.get("positional"):
                    k["runtime_id"] = [42, 0xfffffffc, i]
                reindex(k.get("children") or [])

        def rid(n: Dict):
            r = n.get("runtime_id")
            return tuple(v & 0xFFFFFFFF for v in r) if r else None

        def hit(nodes, under: bool):
            top = None  # (is_under_target) of the topmost hit among these siblings
            for n in nodes:
                mine = rid(n) == want or (under and not exact and n.get("control_type") in PASSIVE_TYPES)
                if rid(n) == want:
                    found.append(True)
                    if element_id is not None and uia.element_record(dict(n, runtime_id=n["runtime_id"]), 0)["id"] != element_id:
                        changed.append(True)  # same RuntimeId, other type / automation id / name / class
                r = n.get("rect")
                inside = (isinstance(r, (list, tuple)) and len(r) == 4
                          and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3])
                below = hit(n.get("children") or [], mine)
                if below is not None:
                    top = below
                elif inside:
                    top = mine
            return top
        for w in self.ui.values():
            found.clear()
            changed.clear()
            reindex(w.get("tree") or [])
            res = hit(w.get("tree") or [], False)
            if found:
                return bool(res) and not changed
        return False

    def focus_window(self, title: Optional[str] = None, process: Optional[str] = None) -> Dict:
        t = (title or "").lower()
        p = (process or "").lower().replace(".exe", "")
        for w in self.windows:
            if (not t or t in w["title"].lower()) and (not p or w["process"].lower().replace(".exe", "") == p):
                for o in self.windows:
                    o["foreground"] = o is w
                w["minimized"] = False
                self._record("focus", handle=w["handle"])
                return dict(w, method="fake")
        raise BackendError("no window matches")
