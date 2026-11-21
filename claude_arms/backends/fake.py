"""A deterministic in-memory backend for tests and dry runs. It never touches the desktop.

It simulates a scaled 2560x1440 primary monitor plus a second monitor to the left
(negative coordinates), records every action in ``self.log`` (physical pixels), and
keeps a fake cursor and a fake window list.
"""

from __future__ import annotations

import threading
from typing import Dict, List, Optional, Sequence, Tuple

from .base import Backend, BackendError, Capture
from ..geometry import Monitor, Rect, order_monitors
from .. import keys as K, png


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
              modifiers: Sequence[str] = ()) -> None:
        self._inside(x, y)
        self.cursor = (x, y)
        self._record("click", x=x, y=y, button=button, count=count, modifiers=list(modifiers))

    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left") -> None:
        self._inside(x1, y1)
        self._inside(x2, y2)
        self.cursor = (x2, y2)
        self._record("drag", x1=x1, y1=y1, x2=x2, y2=y2, button=button)

    def scroll(self, x: int, y: int, dx: int, dy: int) -> None:
        self._inside(x, y)
        self.cursor = (x, y)
        self._record("scroll", x=x, y=y, dx=dx, dy=dy)

    def press_keys(self, combos: List[List[str]]) -> None:
        for c in combos:
            for k in c:
                K.canonical(k)
        self._record("keys", combos=combos)

    def type_text(self, text: str) -> None:
        K.text_plan(text)  # same validation as the real backend
        self.typed += text
        self._record("type", text=text)

    def list_windows(self) -> List[Dict]:
        return [dict(w) for w in self.windows]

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
