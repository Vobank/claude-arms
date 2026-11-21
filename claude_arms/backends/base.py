"""The backend interface every target (host desktop, parallel world) implements.

Backends work in **physical pixels** of their own desktop. Mapping between the
model's screenshot coordinates and physical pixels happens once, in the server core
(:mod:`claude_arms.geometry`), so remote guests stay stateless and every backend
gets the same, tested mapping. A future macOS/Linux backend implements this class.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from ..geometry import Monitor, Rect


class BackendError(RuntimeError):
    """An error whose message is safe and useful to show to the model."""


class BackendUnavailable(BackendError):
    """The backend cannot be reached or is not running."""


@dataclass
class Capture:
    png: bytes
    width: int
    height: int
    blank: bool = False  # an all-black frame: locked screen, minimized RDP client, ...


BUTTONS = ("left", "right", "middle")


class Backend(abc.ABC):
    """Screen capture plus input injection on one desktop."""

    name = "abstract"

    @abc.abstractmethod
    def monitors(self) -> List[Monitor]:
        """Monitors in physical pixels; primary first (index 1)."""

    @abc.abstractmethod
    def capture(self, src: Rect, width: int, height: int, cursor: bool = True) -> Capture:
        """Capture ``src`` (physical) scaled to ``width`` x ``height`` as PNG."""

    @abc.abstractmethod
    def cursor_pos(self) -> Tuple[int, int]:
        """Current mouse position (physical)."""

    @abc.abstractmethod
    def move(self, x: int, y: int) -> None:
        """Move the mouse to (x, y)."""

    @abc.abstractmethod
    def click(self, x: int, y: int, button: str = "left", count: int = 1,
              modifiers: Sequence[str] = ()) -> None:
        """Click ``count`` times at (x, y) while holding ``modifiers`` (key names)."""

    @abc.abstractmethod
    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left") -> None:
        """Press at (x1, y1), move to (x2, y2), release."""

    @abc.abstractmethod
    def scroll(self, x: int, y: int, dx: int, dy: int) -> None:
        """Scroll at (x, y): ``dy`` notches (positive = down), ``dx`` (positive = right)."""

    @abc.abstractmethod
    def press_keys(self, combos: List[List[str]]) -> None:
        """Press each combo (canonical key names from :mod:`claude_arms.keys`) in turn."""

    @abc.abstractmethod
    def type_text(self, text: str) -> None:
        """Type Unicode text, independent of the keyboard layout."""

    @abc.abstractmethod
    def list_windows(self) -> List[Dict]:
        """Top-level windows, topmost first: title, process, pid, rect (physical), minimized, foreground."""

    @abc.abstractmethod
    def focus_window(self, title: Optional[str] = None, process: Optional[str] = None) -> Dict:
        """Bring a window to the foreground and verify it actually is; return its info."""

    def close(self) -> None:  # pragma: no cover - optional hook
        """Release resources."""
