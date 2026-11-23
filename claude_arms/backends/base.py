"""The backend interface every target (host desktop, parallel world) implements.

Backends work in **physical pixels** of their own desktop. Mapping between the
model's screenshot coordinates and physical pixels happens once, in the server core
(:mod:`claude_arms.geometry`), so remote guests stay stateless and every backend
gets the same, tested mapping. A future macOS/Linux backend implements this class.
"""

from __future__ import annotations

import abc
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..geometry import Monitor, Rect


class BackendError(RuntimeError):
    """An error whose message is safe and useful to show to the model."""


class Refused(BackendError):
    """The backend (the world agent) refused the request on safety grounds; audited as "refused", not "error"."""


class BackendUnavailable(BackendError):
    """The backend cannot be reached or is not running."""


# Called between input batches; returns None to go on or the reason to stop.
AbortCheck = Callable[[], Optional[str]]


class InputAborted(BackendError):
    """An input loop stopped part-way because its abort check fired (fail-safe or human activity)."""

    def __init__(self, reason: str, done: int, total: int, unit: str) -> None:
        super().__init__("STOPPED after %d of %d %s: %s. The rest was NOT performed."
                         % (done, total, unit, reason))
        self.reason, self.done, self.total, self.unit = reason, done, total, unit


def check_abort(abort: Optional[AbortCheck], done: int, total: int, unit: str) -> None:
    if abort is not None:
        reason = abort()
        if reason:
            raise InputAborted(reason, done, total, unit)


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
              modifiers: Sequence[str] = (), between: Optional[AbortCheck] = None) -> None:
        """Click ``count`` times at (x, y) while holding ``modifiers`` (key names). ``between`` is called after each
        click but the last, shortly after it (well inside the double-click time); a reason stops the rest
        (:class:`InputAborted`) - the host checks what the first click of a double-click selected."""

    @abc.abstractmethod
    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left",
             abort: Optional[AbortCheck] = None) -> None:
        """Press at (x1, y1), move to (x2, y2), release (always released, also when aborted)."""

    @abc.abstractmethod
    def scroll(self, x: int, y: int, dx: int, dy: int, abort: Optional[AbortCheck] = None) -> None:
        """Scroll at (x, y): ``dy`` notches (positive = down), ``dx`` (positive = right)."""

    @abc.abstractmethod
    def press_keys(self, combos: List[List[str]], abort: Optional[AbortCheck] = None) -> None:
        """Press each combo (canonical key names from :mod:`claude_arms.keys`) in turn."""

    @abc.abstractmethod
    def type_text(self, text: str, abort: Optional[AbortCheck] = None) -> None:
        """Type Unicode text, independent of the keyboard layout.

        Input-producing loops call ``abort`` between batches and raise :class:`InputAborted`
        (with how much was done) as soon as it returns a reason.
        """

    @abc.abstractmethod
    def list_windows(self) -> List[Dict]:
        """Top-level windows, topmost first: title, process, pid, rect (physical), minimized, foreground."""

    @abc.abstractmethod
    def focus_window(self, title: Optional[str] = None, process: Optional[str] = None) -> Dict:
        """Bring a window to the foreground and verify it actually is; return its info."""

    def foreground_class(self) -> Optional[str]:
        """Window class of the foreground window, or None if unknown."""
        return None

    def foreground_info(self) -> Optional[Dict]:
        """The foreground window right now, for the host shell rule (:func:`claude_arms.safety.shell_window`):
        ``process`` (image name, read fresh - never cached by pid), ``class``, ``title``; ``children`` (child window
        classes) for dialogs and ``focus`` (classes from the focused control up) where the backend looks. None if
        there is no foreground window or it cannot be read (the host then refuses keyboard input)."""
        return None

    def window_info_at(self, x: int, y: int) -> Optional[Dict]:
        """Like :meth:`foreground_info` for the top-level window under (x, y) (physical); None if unknown."""
        return None

    def ui_elements(self, query: Dict, window_check: Optional[Callable[[Dict], None]] = None) -> Dict:
        """The UI elements (Windows UI Automation) of one top-level window: ``query`` is a validated
        :func:`claude_arms.uia.normalize_query` (window ``handle`` / ``title`` / ``process`` - none: the foreground
        window -, filters, caps, ``timeout``). ``window_check(info)`` is called with the window's info (as
        :meth:`foreground_info`, plus ``handle`` and ``pid``) before any element is read; it raises to refuse.
        Returns ``{"window": {handle, title, process, class, pid, rect}, "elements": [element records, physical
        pixels], "truncated": [...], "visited": n}``. Read-only: nothing is clicked, typed or invoked."""
        raise BackendError("UI element queries are not supported by this backend; use screenshots")

    def element_at_point_matches(self, runtime_id: List[int], x: int, y: int, exact: bool = False,
                                 element_id: Optional[str] = None) -> bool:
        """Whether the UI element found at the physical screen point (x, y) IS the element with ``runtime_id`` (as
        :func:`claude_arms.uia.runtime_id_from_id` gives it) or - unless ``exact`` - a descendant of it reached only through passive Text / Image elements (a label inside a button is fine, a
        button or link inside it is not) - i.e. whether a click there
        reaches that element and not a sibling control, a web modal or a cookie banner drawn over it. Read-only.
        ``element_id`` (the id the walk gave): the element met must also still have that identity (type, automation
        id, name, class - the keyed hash inside the id), because a positional RuntimeId can move to another item.
        Raises :class:`BackendError` when it cannot be decided (the caller then refuses the click)."""
        raise BackendError("UI element point checks are not supported by this backend; nothing was clicked")

    def close(self) -> None:  # pragma: no cover - optional hook
        """Release resources."""
