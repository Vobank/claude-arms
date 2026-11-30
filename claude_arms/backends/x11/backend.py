"""The X11 backend: an X display (Xvfb inside a container or VM) driven through the core protocol and XTEST.

Meant for the guest agent inside the Linux world only (``python -m claude_arms.guest --x11``); the host never uses
it. Screenshots are GetImage (ZPixmap) on the root window, scaled here and encoded with :mod:`claude_arms.png`;
input is XTEST FakeInput; windows come from the EWMH properties a window manager keeps on the root window
(``_NET_CLIENT_LIST_STACKING``, ``_NET_ACTIVE_WINDOW``), or from the window tree when there is no window manager.
"""

from __future__ import annotations

import contextlib
import functools
import logging
import os
import struct
import time
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from ..base import AbortCheck, Backend, BackendError, Capture, check_abort
from ...geometry import Monitor, Rect, order_monitors
from ... import keys as K, png
from . import image, keysyms as KS, proto as P
from .conn import Connection

BUTTON = {"left": 1, "middle": 2, "right": 3}
WHEEL_UP, WHEEL_DOWN, WHEEL_LEFT, WHEEL_RIGHT = 4, 5, 6, 7
MAX_PIXELS = 40_000_000
BAND_BYTES = 4 * 1024 * 1024  # GetImage is fetched in bands of about this size
WM_STATE_ICONIC = 3
MAP_VIEWABLE = 2

KEY_GAP = 0.008     # s between key events
CLICK_GAP = 0.04    # s between the clicks of a double click (well inside any double-click time)
REMAP_SETTLE = 0.03  # s for clients to pick up a keyboard-map change before / after it is used
FOCUS_WAIT = 2.0    # s to see a focus request take effect


def proc_name(pid: int) -> str:
    """The program name of ``pid`` from /proc (inside the world; empty if unknown)."""
    try:
        with open("/proc/%d/comm" % pid, "rb") as f:
            return f.read(256).decode("utf-8", "replace").strip()
    except (OSError, ValueError):
        return ""


log = logging.getLogger(__name__)

# what a parser raises on data from a hostile or broken server that it did not check
MALFORMED = (struct.error, IndexError, ValueError, KeyError, OverflowError, ZeroDivisionError)


def _x(fn):
    """X protocol failures (including malformed data that slipped past a parser) become :class:`BackendError` (a
    message for the model); the connection is reopened on the next call if it was lost or the data was malformed."""
    @functools.wraps(fn)
    def wrapper(self, *a, **kw):
        try:
            return fn(self, *a, **kw)
        except P.XProtocolError as e:
            raise BackendError("X11: %s" % e)
        except (BackendError, K.KeySpecError):
            raise
        except MALFORMED as e:
            self._drop_connection()
            raise BackendError("X11: malformed data from the X server (%s: %s)" % (type(e).__name__, e))
    return wrapper


class X11Backend(Backend):
    name = "x11"
    dpi_mode = None

    def __init__(self, display: Optional[str] = None, connect: Optional[Callable[[], Connection]] = None,
                 process_name: Callable[[int], str] = proc_name, sleep: Callable[[float], None] = time.sleep) -> None:
        self._open = connect or (lambda: Connection.open(display))
        self._process_name = process_name
        self._sleep = sleep
        self._conn: Optional[Connection] = None
        self._keymap_per = 0
        self._remapped: Dict[int, int] = {}  # spare keycode -> keysym bound to it on the server right now
        self._pinned: set = set()  # keycodes held down right now: never recycled
        try:
            self._c()  # fail at start-up, not on the first request
        except P.XProtocolError as e:
            raise BackendError("X11: %s" % e)
        except MALFORMED as e:
            self._drop_connection()
            raise BackendError("X11: malformed data from the X server (%s: %s)" % (type(e).__name__, e))

    # --- connection, XTEST, keyboard map ---
    def _c(self) -> Connection:
        if self._conn is None or self._conn.closed:
            c = self._open()
            present, opcode, _, _ = c.extension("XTEST")
            if not present:
                c.close()
                raise P.XProtocolError("the X server has no XTEST extension (start Xvfb with +extension XTEST)")
            c.request(P.xtest_get_version(opcode), P.SMALL_REPLY)
            self._xtest = opcode
            self._conn = c
            self._load_keymap()  # first restores spares left bound by the previous connection
        return self._conn

    def _drop_connection(self) -> None:
        if self._conn is not None:
            self._conn.close()
            self._conn = None

    def close(self) -> None:
        self._drop_connection()

    def _load_keymap(self) -> None:
        c = self._conn
        assert c is not None
        if self._remapped:  # spares still bound from before a lost connection or a failed restore
            try:
                self._restore_spares()
            except P.XError:
                pass
        lo, hi = c.setup.min_keycode, c.setup.max_keycode
        count = hi - lo + 1
        rows = P.parse_keyboard_mapping(c.request(P.get_keyboard_mapping(lo, count)), count)
        self._keymap_per = len(rows[0]) if rows else 2
        self._sym: Dict[int, Tuple[int, int]] = {}  # keysym -> (keycode, level 0/1), first group only
        self._spare: List[int] = []
        for i, syms in enumerate(rows):
            kc = lo + i
            if not any(syms):
                self._spare.append(kc)
                continue
            first = syms[0] if syms else 0
            second = syms[1] if len(syms) > 1 else 0
            if first and not second:
                first, second = KS.keysym_case_pair(first)
            for level, ks in ((0, first), (1, second)):
                if ks and (ks not in self._sym or self._sym[ks][1] > level):
                    self._sym[ks] = (kc, level)
        self._spare = self._spare[-8:]  # the highest unused keycodes

    def _fake(self, type_: int, detail: int, x: int = 0, y: int = 0, root: int = 0) -> None:
        self._c().send(P.xtest_fake_input(self._xtest, type_, detail, root, x, y))

    def _key(self, kc: int, down: bool) -> None:
        self._fake(P.KEY_PRESS if down else P.KEY_RELEASE, kc)

    def _bind_spare(self, ks: int) -> int:
        """A spare keycode that produces ``ks`` at both levels (bound now if needed)."""
        for kc, bound in self._remapped.items():
            if bound == ks:
                return kc
        if not self._spare:
            raise BackendError("X11: no free keycode to type this character (keysym 0x%x)" % ks)
        free = [kc for kc in self._spare if kc not in self._remapped]
        if free:
            kc = free[0]
        else:  # all in use: recycle the oldest one not held down, once the last key had time to be read
            old = [k for k in self._remapped if k not in self._pinned]
            if not old:
                raise BackendError("X11: not enough free keycodes for the unmapped keys of this combination")
            kc = old[0]
            del self._remapped[kc]
            self._sleep(REMAP_SETTLE)
        per = max(2, self._keymap_per)
        c = self._c()
        c.send(P.change_keyboard_mapping(kc, per, [ks, ks] + [0] * (per - 2)))
        c.sync()
        self._remapped[kc] = ks
        self._sleep(REMAP_SETTLE)
        return kc

    def _restore_spares(self) -> None:
        """Unbind every bound spare. If the connection is gone the record stays, and the next connection (same
        display) restores them."""
        c = self._conn
        if not self._remapped or c is None or c.closed:
            return
        self._sleep(REMAP_SETTLE)
        per = max(2, self._keymap_per)
        try:
            for kc in list(self._remapped):
                c.send(P.change_keyboard_mapping(kc, per, [0] * per))
            c.sync()
        except P.XError:
            self._remapped.clear()  # the server answered (with an error): nothing more to try
            raise
        self._remapped.clear()

    @contextlib.contextmanager
    def _spares_restored(self):
        """Spares bound inside the block are unbound afterwards, whatever happens in it; a failure of the restore
        itself never replaces the error that ended the block."""
        try:
            yield
        except BaseException:
            try:
                self._restore_spares()
            except Exception as e:  # noqa: BLE001
                log.warning("could not restore the keyboard map (%s)", e)
            raise
        else:
            self._restore_spares()

    def _pin(self, kc: int) -> int:
        self._pinned.add(kc)
        return kc

    def _keycode(self, ks: int) -> Tuple[int, int]:
        """(keycode, level) for a keysym; a spare keycode is bound if the map does not have it."""
        hit = self._sym.get(ks)
        if hit is not None:
            return hit
        return self._bind_spare(ks), 0

    # --- screen ---
    @_x
    def monitors(self) -> List[Monitor]:
        s = self._c().screen
        return order_monitors([(Rect(0, 0, s.width, s.height), True, 96)])

    def _screen_rect(self) -> Rect:
        s = self._c().screen
        return Rect(0, 0, s.width, s.height)

    @_x
    def capture(self, src: Rect, width: int, height: int, cursor: bool = True) -> Capture:
        if width <= 0 or height <= 0 or src.w <= 0 or src.h <= 0:
            raise BackendError("empty capture area")
        if width * height > MAX_PIXELS or src.w * src.h > MAX_PIXELS:
            raise BackendError("capture too large")
        c = self._c()
        buf = bytearray(src.w * src.h * 4)  # outside the screen stays black, like the Win32 backend
        vis = src.intersect(self._screen_rect())
        if vis is not None:
            rows = max(1, BAND_BYTES // (vis.w * 4))
            y = vis.y
            while y < vis.bottom:
                h = min(rows, vis.bottom - y)
                depth, visual, data = P.parse_get_image(
                    c.request(P.get_image(c.screen.root, vis.x, y, vis.w, h),
                              P.image_reply_cap(vis.w, h)))
                bpp, spad = c.setup.formats.get(depth, (32, 32))
                bgra = P.zpixmap_to_bgra(data, vis.w, h, bpp, spad, c.setup.image_byte_order == 1,
                                         c.screen.visuals.get(visual))
                for r in range(h):
                    o = ((y - src.y + r) * src.w + (vis.x - src.x)) * 4
                    buf[o:o + vis.w * 4] = bgra[r * vis.w * 4:(r + 1) * vis.w * 4]
                y += h
        rgb = png.bgra_to_rgb(bytes(buf), src.w, src.h)
        if (width, height) != (src.w, src.h):
            rgb = bytearray(image.resize_rgb(bytes(rgb), src.w, src.h, width, height))
        blank = rgb.count(0) == len(rgb)
        if cursor:
            px, py = self._pointer()
            if src.contains(px, py):
                image.draw_cursor(rgb, width, height, int((px - src.x) * width / src.w),
                                  int((py - src.y) * height / src.h))
        return Capture(png.encode_rgb(bytes(rgb), width, height), width, height, blank)

    def _pointer(self) -> Tuple[int, int]:
        c = self._c()
        return P.parse_query_pointer(c.request(P.query_pointer(c.screen.root), P.SMALL_REPLY))

    @_x
    def cursor_pos(self) -> Tuple[int, int]:
        return self._pointer()

    # --- input ---
    def _inside(self, x: int, y: int) -> None:
        if not self._screen_rect().contains(x, y):
            raise BackendError("(%d, %d) is not on any monitor" % (x, y))

    def _motion(self, x: int, y: int) -> None:
        self._fake(P.MOTION_NOTIFY, 0, x, y, self._c().screen.root)

    @_x
    def move(self, x: int, y: int) -> None:
        self._inside(x, y)
        self._motion(x, y)
        self._c().sync()

    def _button(self, button: str) -> int:
        if button not in BUTTON:
            raise BackendError("button must be one of left, right, middle")
        return BUTTON[button]

    @_x
    def click(self, x: int, y: int, button: str = "left", count: int = 1,
              modifiers: Sequence[str] = (), between: Optional[AbortCheck] = None) -> None:
        self._inside(x, y)
        b = self._button(button)
        c = self._c()
        self._load_keymap()
        syms = [KS.key_keysym(m) for m in modifiers]  # unknown names fail before any input
        held: List[int] = []
        with self._spares_restored():
            try:
                mods = [self._pin(self._keycode(ks)[0]) for ks in syms]
                self._motion(x, y)
                for kc in mods:
                    self._key(kc, True)
                    held.append(kc)
                for i in range(count):
                    if i:
                        c.sync()
                        check_abort(between, i, count, "clicks")
                        self._sleep(CLICK_GAP)
                    self._fake(P.BUTTON_PRESS, b)
                    self._fake(P.BUTTON_RELEASE, b)
            finally:
                self._pinned.clear()
                for kc in reversed(held):
                    self._key(kc, False)
                if not c.closed:
                    c.sync()

    @_x
    def drag(self, x1: int, y1: int, x2: int, y2: int, button: str = "left",
             abort: Optional[AbortCheck] = None) -> None:
        self._inside(x1, y1)
        self._inside(x2, y2)
        b = self._button(button)
        check_abort(abort, 0, 1, "drags")
        c = self._c()
        self._motion(x1, y1)
        self._fake(P.BUTTON_PRESS, b)
        try:
            steps = 12
            for i in range(1, steps + 1):
                self._motion(x1 + (x2 - x1) * i // steps, y1 + (y2 - y1) * i // steps)
                c.sync()
                self._sleep(KEY_GAP)
        finally:
            if not c.closed:
                self._fake(P.BUTTON_RELEASE, b)
                c.sync()

    @_x
    def scroll(self, x: int, y: int, dx: int, dy: int, abort: Optional[AbortCheck] = None) -> None:
        self._inside(x, y)
        c = self._c()
        self._motion(x, y)
        notches = [WHEEL_DOWN if dy > 0 else WHEEL_UP] * abs(dy) + [WHEEL_RIGHT if dx > 0 else WHEEL_LEFT] * abs(dx)
        try:
            for i, btn in enumerate(notches):
                c.sync()
                check_abort(abort, i, len(notches), "wheel notches")
                self._fake(P.BUTTON_PRESS, btn)
                self._fake(P.BUTTON_RELEASE, btn)
                self._sleep(KEY_GAP)
        finally:
            if not c.closed:
                c.sync()

    @_x
    def press_keys(self, combos: List[List[str]], abort: Optional[AbortCheck] = None) -> None:
        syms = [[KS.key_keysym(k) for k in combo] for combo in combos]  # validate every name first
        c = self._c()
        self._load_keymap()
        for combo in syms:
            if len({ks for ks in combo if ks not in self._sym}) > len(self._spare):
                raise BackendError("X11: this key combination has more keys missing from the keyboard map than "
                                   "there are free keycodes (%d)" % len(self._spare))
        with self._spares_restored():
            for i, combo in enumerate(syms):
                c.sync()
                check_abort(abort, i, len(syms), "key combos")
                held: List[int] = []
                try:
                    codes = [self._pin(self._keycode(ks)[0]) for ks in combo]
                    for kc in codes:
                        self._key(kc, True)
                        held.append(kc)
                        self._sleep(KEY_GAP)
                finally:
                    self._pinned.clear()
                    for kc in reversed(held):
                        self._key(kc, False)
                    c.sync()

    def _type_char(self, ks: int) -> None:
        kc, level = self._keycode(ks)
        shift = self._sym.get(KS.SHIFT_L, (0, 0))[0] if level == 1 else 0
        if level == 1 and not shift:
            kc = self._bind_spare(ks)
        if level == 1 and shift:
            self._key(shift, True)
        self._key(kc, True)
        self._key(kc, False)
        if level == 1 and shift:
            self._key(shift, False)
        self._sleep(KEY_GAP)

    @_x
    def type_text(self, text: str, abort: Optional[AbortCheck] = None) -> None:
        K.text_plan(text)  # the same validation (length, control characters) as every backend
        c = self._c()
        self._load_keymap()
        done = 0
        with self._spares_restored():
            try:
                for piece in K.text_chunks(text):
                    c.sync()
                    check_abort(abort, done, len(text), "characters")
                    i = 0
                    while i < len(piece):
                        ch = piece[i]
                        if ch == "\r" and piece[i + 1:i + 2] == "\n":
                            i += 1
                        self._type_char(KS.char_keysym(ch))
                        i += 1
                    done += len(piece)
            finally:
                if not c.closed:
                    c.sync()

    # --- windows ---
    def _prop(self, w: int, name: str, type_: int = P.ANY_PROPERTY_TYPE) -> Optional[P.Property]:
        return self._c().get_property(w, name, type_)

    def _active(self) -> int:
        p = self._prop(self._c().screen.root, "_NET_ACTIVE_WINDOW", P.ATOM_WINDOW)
        ids = p.cardinals() if p is not None else []
        if ids and ids[0]:
            return ids[0]
        return P.parse_get_input_focus(self._c().request(P.get_input_focus(), P.SMALL_REPLY))

    def _clients(self) -> List[int]:
        """Top-level client windows, topmost first."""
        c = self._c()
        root = c.screen.root
        for name in ("_NET_CLIENT_LIST_STACKING", "_NET_CLIENT_LIST"):
            p = self._prop(root, name, P.ATOM_WINDOW)
            if p is not None and p.cardinals():
                ids = p.cardinals()
                return list(reversed(ids)) if name.endswith("STACKING") else ids
        _, _, kids = P.parse_query_tree(c.request(P.query_tree(root)))
        out: List[int] = []
        for w in reversed(kids):  # bottom-to-top -> topmost first
            try:
                attrs = P.parse_window_attributes(c.request(P.get_window_attributes(w), P.SMALL_REPLY))
                if attrs["override_redirect"] or attrs["class"] == 2:  # menus, tooltips; InputOnly
                    continue
                client = w if self._prop(w, "WM_STATE") is not None else None
                if client is None:
                    _, _, sub = P.parse_query_tree(c.request(P.query_tree(w)))
                    client = next((s for s in reversed(sub) if self._prop(s, "WM_STATE") is not None), None)
                if client is None and attrs["map_state"] == MAP_VIEWABLE and self._title(w):
                    client = w  # no window manager at all: a named, visible top-level window
                if client is not None:
                    out.append(client)
            except P.XError:
                continue  # it went away meanwhile
        return out

    def _title(self, w: int) -> str:
        p = self._prop(w, "_NET_WM_NAME")
        if p is None or not p.value:
            p = self._prop(w, "WM_NAME")
        return p.text() if p is not None else ""

    def _info(self, w: int, active: int) -> Dict:
        c = self._c()
        root = c.screen.root
        title = self._title(w)
        pidp = self._prop(w, "_NET_WM_PID", P.ATOM_CARDINAL)
        pids = pidp.cardinals() if pidp is not None else []
        pid = pids[0] if pids else 0
        cls = self._prop(w, "WM_CLASS", P.ATOM_STRING)
        parts = cls.value.split(b"\0") if cls is not None else []
        klass = parts[1].decode("latin-1", "replace") if len(parts) > 1 else ""
        geo = P.parse_get_geometry(c.request(P.get_geometry(w), P.SMALL_REPLY))
        _, x, y = P.parse_translate_coordinates(c.request(P.translate_coordinates(w, root, 0, 0), P.SMALL_REPLY))
        states = set()
        st = self._prop(w, "_NET_WM_STATE", P.ATOM_ATOM)
        if st is not None:
            states = set(st.cardinals())
        atom = lambda n: c.atom(n, only_if_exists=True)  # noqa: E731
        wm_state = self._prop(w, "WM_STATE")
        iconic = bool(wm_state is not None and wm_state.cardinals()[:1] == [WM_STATE_ICONIC])
        attrs = P.parse_window_attributes(c.request(P.get_window_attributes(w), P.SMALL_REPLY))
        hidden = atom("_NET_WM_STATE_HIDDEN")
        minimized = iconic or (hidden != 0 and hidden in states) or attrs["map_state"] != MAP_VIEWABLE
        mv, mh = atom("_NET_WM_STATE_MAXIMIZED_VERT"), atom("_NET_WM_STATE_MAXIMIZED_HORZ")
        maximized = bool(mv and mh and mv in states and mh in states)
        return {"handle": w, "title": title, "process": self._process_name(pid) if pid else "", "pid": pid,
                "class": klass, "rect": [x, y, geo.width, geo.height], "minimized": minimized,
                "maximized": maximized, "foreground": w == active,
                "active": bool(active) and w == active}  # exactly _NET_ACTIVE_WINDOW, as the Windows guest reports it

    def _windows(self) -> List[Dict]:
        active = self._active()
        out = []
        for w in self._clients():
            try:
                out.append(self._info(w, active))
            except P.XError:
                continue  # closed while being listed
        return out

    @_x
    def list_windows(self) -> List[Dict]:
        return self._windows()

    @_x
    def focus_window(self, title: Optional[str] = None, process: Optional[str] = None) -> Dict:
        t = (title or "").lower()
        p = (process or "").lower().replace(".exe", "")
        wins = [w for w in self._windows()
                if (not t or t in w["title"].lower()) and (not p or w["process"].lower().replace(".exe", "") == p)]
        if not wins:
            raise BackendError("no window matches")
        exact = [w for w in wins if t and w["title"].lower() == t]
        target = (exact or wins)[0]
        w = target["handle"]
        c = self._c()
        root = c.screen.root
        supported = self._prop(root, "_NET_SUPPORTED", P.ATOM_ATOM)
        net_active = c.atom("_NET_ACTIVE_WINDOW", only_if_exists=True)
        try:
            if supported is not None and net_active and net_active in supported.cardinals():
                # source indication 2 (a pager / the user's tool), CurrentTime, no currently active window
                c.send(P.send_event(root, P.client_message(w, net_active, [2, P.CURRENT_TIME, 0]),
                                    P.SUBSTRUCTURE_REDIRECT | P.SUBSTRUCTURE_NOTIFY))
                method = "ewmh"
            else:
                c.send(P.map_window(w))
                c.send(P.raise_window(w))
                c.sync()
                c.send(P.set_input_focus(w))
                method = "setinputfocus"
            c.sync()
        except P.XError as e:
            raise BackendError("X11: could not activate the window (%s)" % e)
        deadline = time.monotonic() + FOCUS_WAIT
        while True:
            active = self._active()
            if active == w:
                info = self._info(w, active)
                return dict(info, method=method)
            if time.monotonic() >= deadline:
                raise BackendError("the window did not come to the foreground (the window manager refused)")
            self._sleep(0.05)

    @_x
    def foreground_info(self) -> Optional[Dict]:
        active = self._active()
        if not active or active == self._c().screen.root:
            return None
        try:
            info = self._info(active, active)
        except P.XError:
            return None
        return {k: info[k] for k in ("process", "class", "title", "pid")}

    def foreground_class(self) -> Optional[str]:
        info = self.foreground_info()
        return info.get("class") if info else None

    @_x
    def window_info_at(self, x: int, y: int) -> Optional[Dict]:
        for w in self._windows():
            r = w["rect"]
            if not w["minimized"] and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3]:
                return {k: w[k] for k in ("process", "class", "title", "pid")}
        return None


def is_supported() -> bool:
    """Whether an X display is configured (it may still be unreachable)."""
    return bool(os.environ.get("DISPLAY"))


__all__ = ["X11Backend", "is_supported", "proc_name"]
