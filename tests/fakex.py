"""A tiny fake X server for tests, written independently of claude_arms.backends.x11.proto (its own struct layouts,
from the X11 protocol spec). It serves one client over one end of a socketpair in a thread: connection setup with an
optional MIT-MAGIC-COOKIE-1, a window tree with properties, an EWMH-like window manager (optional), a framebuffer for
GetImage, a keyboard map, and XTEST FakeInput that moves a pointer and "types" into ``typed``.

Nothing here touches a real display, mouse or keyboard.
"""

import socket
import struct
import threading

ROOT = 0x100
VISUAL = 0x21
XTEST_OPCODE = 132
MIN_KC, MAX_KC, PER = 8, 255, 2

PREDEFINED = {"PRIMARY": 1, "ATOM": 4, "CARDINAL": 6, "STRING": 31, "WINDOW": 33, "WM_NAME": 39,
              "WM_CLASS": 67}

# keycode -> (level 0, level 1): a small US-like map; keycodes above 200 stay empty (spares)
US = {9: (0xFF1B, 0), 22: (0xFF08, 0), 23: (0xFF09, 0), 36: (0xFF0D, 0), 37: (0xFFE3, 0), 50: (0xFFE1, 0),
      62: (0xFFE2, 0), 64: (0xFFE9, 0), 65: (0x20, 0), 105: (0xFFE4, 0), 108: (0xFFEA, 0), 133: (0xFFEB, 0),
      119: (0xFFFF, 0), 110: (0xFF50, 0), 115: (0xFF57, 0), 111: (0xFF52, 0), 116: (0xFF54, 0), 113: (0xFF51, 0),
      114: (0xFF53, 0), 20: (0x2D, 0x5F), 21: (0x3D, 0x2B), 34: (0x5B, 0x7B), 35: (0x5D, 0x7D), 47: (0x3B, 0x3A),
      48: (0x27, 0x22), 49: (0x60, 0x7E), 51: (0x5C, 0x7C), 59: (0x2C, 0x3C), 60: (0x2E, 0x3E), 61: (0x2F, 0x3F)}
for _i, _c in enumerate("1234567890"):
    US[10 + _i] = (ord(_c), ord("!@#$%^&*()"[_i]))
for _row, _start in (("qwertyuiop", 24), ("asdfghjkl", 38), ("zxcvbnm", 52)):
    for _i, _c in enumerate(_row):
        US[_start + _i] = (ord(_c), 0)  # letters list only the lower case keysym, like many real maps
for _i in range(12):
    US[67 + _i if _i < 10 else 95 + _i - 10] = (0xFFBE + _i, 0)


def _pad(n):
    return (4 - n % 4) % 4


class Window:
    def __init__(self, wid, parent, x, y, w, h, mapped=True, override=False):
        self.id, self.parent, self.x, self.y, self.w, self.h = wid, parent, x, y, w, h
        self.mapped, self.override = mapped, override
        self.children = []
        self.props = {}  # atom -> (type atom, format, bytes)


class FakeX:
    def __init__(self, width=320, height=200, cookie=None, wm=True, image_lsb=True):
        self.width, self.height = width, height
        self.cookie = cookie
        self.wm = wm
        self.image_lsb = image_lsb
        self.lock = threading.Lock()
        self.atoms = dict(PREDEFINED)
        self.windows = {ROOT: Window(ROOT, 0, 0, 0, width, height)}
        self.fb = bytearray(width * height * 4)  # BGRX
        self.pointer = [0, 0]
        self.focus = 1  # PointerRoot
        self.keymap = {kc: list(US.get(kc, (0, 0))) for kc in range(MIN_KC, MAX_KC + 1)}
        self.inputs = []  # (type, detail, x, y)
        self.typed = ""
        self.down = set()
        self.requests = []  # opcodes seen
        self.mapping_changes = 0
        self.seq = 0
        self.refuse_focus = False
        self.next_id = 0x400000
        if wm:
            self.set_prop(ROOT, "_NET_SUPPORTED", "ATOM", 32,
                          [self.atom("_NET_ACTIVE_WINDOW"), self.atom("_NET_CLIENT_LIST_STACKING"),
                           self.atom("_NET_WM_STATE"), self.atom("_NET_WM_STATE_HIDDEN")])
            self.set_prop(ROOT, "_NET_ACTIVE_WINDOW", "WINDOW", 32, [0])

    # --- state helpers used by tests ---
    def atom(self, name):
        if name not in self.atoms:
            self.atoms[name] = 100 + len(self.atoms)
        return self.atoms[name]

    def set_prop(self, wid, name, type_name, fmt, value):
        if isinstance(value, str):
            value = value.encode("utf-8")
        if isinstance(value, list):
            value = struct.pack("<%dI" % len(value), *value)
        self.windows[wid].props[self.atom(name)] = (self.atom(type_name), fmt, bytes(value))

    def add_window(self, title, pid=0, cls=b"app\0App\0", rect=(10, 10, 100, 50), frame=True, hidden=False):
        """A client window (reparented into a frame window when ``frame``); returns the client's id."""
        x, y, w, h = rect
        parent = ROOT
        if frame:
            fid = self._new(ROOT, x - 2, y - 20, w + 4, h + 22)
            self.windows[fid].mapped = not hidden
            parent, x, y = fid, 2, 20
        cid = self._new(parent, x, y, w, h)
        self.windows[cid].mapped = not hidden
        self.set_prop(cid, "_NET_WM_NAME", "UTF8_STRING", 8, title)
        self.set_prop(cid, "WM_NAME", "STRING", 8, title.encode("latin-1", "replace"))
        self.set_prop(cid, "WM_CLASS", "STRING", 8, cls)
        self.set_prop(cid, "WM_STATE", "WM_STATE", 32, [3 if hidden else 1, 0])
        if pid:
            self.set_prop(cid, "_NET_WM_PID", "CARDINAL", 32, [pid])
        if hidden:
            self.set_prop(cid, "_NET_WM_STATE", "ATOM", 32, [self.atom("_NET_WM_STATE_HIDDEN")])
        if self.wm:
            self._client_list()
        return cid

    def _new(self, parent, x, y, w, h):
        wid = self.next_id
        self.next_id += 0x100
        self.windows[wid] = Window(wid, parent, x, y, w, h)
        self.windows[parent].children.append(wid)
        return wid

    def clients(self):
        out = []

        def walk(wid):
            for k in self.windows[wid].children:
                if self.atom("WM_STATE") in self.windows[k].props:
                    out.append(k)
                walk(k)
        walk(ROOT)
        return out

    def _client_list(self):
        self.set_prop(ROOT, "_NET_CLIENT_LIST_STACKING", "WINDOW", 32, self.clients())

    def activate(self, wid):
        w = self.windows[wid]
        frame = self.windows[w.parent] if w.parent != ROOT else w
        frame.mapped = w.mapped = True
        root = self.windows[ROOT]
        root.children.remove(frame.id)
        root.children.append(frame.id)
        w.props.pop(self.atom("_NET_WM_STATE"), None)
        self.set_prop(wid, "WM_STATE", "WM_STATE", 32, [1, 0])
        self.set_prop(ROOT, "_NET_ACTIVE_WINDOW", "WINDOW", 32, [wid])
        self.focus = wid
        self._client_list()

    def paint(self, x, y, w, h, rgb):
        r, g, b = rgb
        for yy in range(y, y + h):
            for xx in range(x, x + w):
                o = (yy * self.width + xx) * 4
                self.fb[o:o + 4] = bytes((b, g, r, 0))

    def abs_pos(self, wid):
        x = y = 0
        while wid and wid != ROOT:
            win = self.windows[wid]
            x, y = x + win.x, y + win.y
            wid = win.parent
        return x, y

    def viewable(self, wid):
        while wid and wid != ROOT:
            if not self.windows[wid].mapped:
                return False
            wid = self.windows[wid].parent
        return True

    # --- wire ---
    def setup_reply(self):
        vendor = b"Fake X"
        formats = [(1, 1, 32), (24, 32, 32), (32, 32, 32)]
        visuals = struct.pack("<IBBHIII4x", VISUAL, 4, 8, 256, 0xFF0000, 0x00FF00, 0x0000FF)
        depth = struct.pack("<BxH4x", 24, 1) + visuals
        screen = struct.pack("<IIIIIHHHHHHIBBBB", ROOT, 0x20, 0xFFFFFF, 0, 0, self.width, self.height,
                             self.width * 254 // 960, self.height * 254 // 960, 1, 1, VISUAL, 0, 0, 24, 1) + depth
        body = struct.pack("<IIIIHHBBBBBBBB4x", 12101004, 0x400000, 0x1FFFFF, 256, len(vendor), 0xFFFF, 1,
                           len(formats), 0 if self.image_lsb else 1, 0, 32, 32, MIN_KC, MAX_KC)
        body += vendor + b"\0" * _pad(len(vendor))
        for d, bpp, spad in formats:
            body += struct.pack("<BBB5x", d, bpp, spad)
        body += screen
        return struct.pack("<BxHHH", 1, 11, 0, len(body) // 4) + body

    def serve(self, sock):
        """Serve one client connection on ``sock`` in a thread (a reconnect gets a new thread)."""
        t = threading.Thread(target=self._run, args=(sock,), daemon=True)
        t.start()
        return t

    @staticmethod
    def _recv(sock, n):
        buf = b""
        while len(buf) < n:
            c = sock.recv(n - len(buf))
            if not c:
                raise EOFError
            buf += c
        return buf

    def _run(self, sock):
        self.seq = 0
        try:
            head = self._recv(sock, 12)
            assert head[0] == 0x6C, "client must speak little-endian"
            n, d = struct.unpack("<HH", head[6:10])
            name = self._recv(sock, n + _pad(n))[:n]
            data = self._recv(sock, d + _pad(d))[:d]
            if self.cookie is not None and (name != b"MIT-MAGIC-COOKIE-1" or data != self.cookie):
                reason = b"No protocol specified\n"
                sock.sendall(struct.pack("<BBHHH", 0, len(reason), 11, 0, (len(reason) + 3) // 4)
                                  + reason + b"\0" * _pad(len(reason)))
                return
            sock.sendall(self.setup_reply())
            while True:
                hdr = self._recv(sock, 4)
                op, data1, length = struct.unpack("<BBH", hdr)
                rest = self._recv(sock, length * 4 - 4)
                self.seq = (self.seq + 1) & 0xFFFF
                with self.lock:
                    self.requests.append(op)
                    out = self._dispatch(op, data1, rest)
                if out:
                    sock.sendall(out)
        except (EOFError, OSError):
            pass
        finally:
            sock.close()

    def _reply(self, data1, body, extra=b""):
        body = body + b"\0" * (24 - len(body))
        extra = extra + b"\0" * _pad(len(extra))
        return struct.pack("<BBHI", 1, data1, self.seq, len(extra) // 4) + body + extra

    def _error(self, code, bad, major, minor=0):
        return struct.pack("<BBHIHB21x", 0, code, self.seq, bad, minor, major)

    def _win(self, wid, op):
        if wid not in self.windows:
            raise _XErr(self._error(3, wid, op))
        return self.windows[wid]

    def _dispatch(self, op, d1, rest):
        try:
            return self._handle(op, d1, rest)
        except _XErr as e:
            return e.packet

    def _handle(self, op, d1, rest):
        if op == 3:  # GetWindowAttributes
            w = self._win(struct.unpack("<I", rest[:4])[0], op)
            state = 2 if self.viewable(w.id) else (1 if w.mapped else 0)
            body = struct.pack("<IHBBIIBBBBIIIH2x", VISUAL, 1, 0, 0, 0, 0, 0, 0, state, int(w.override), 0x20, 0, 0, 0)
            return struct.pack("<BBHI", 1, 0, self.seq, 3) + body
        if op == 8:  # MapWindow
            self._win(struct.unpack("<I", rest[:4])[0], op).mapped = True
            return b""
        if op == 12:  # ConfigureWindow (stack mode Above only)
            w = self._win(struct.unpack("<I", rest[:4])[0], op)
            p = self.windows[w.parent]
            p.children.remove(w.id)
            p.children.append(w.id)
            return b""
        if op == 14:  # GetGeometry
            w = self._win(struct.unpack("<I", rest[:4])[0], op)
            return self._reply(24, struct.pack("<IhhHHH", ROOT, w.x, w.y, w.w, w.h, 0))
        if op == 15:  # QueryTree
            w = self._win(struct.unpack("<I", rest[:4])[0], op)
            kids = struct.pack("<%dI" % len(w.children), *w.children)
            return self._reply(0, struct.pack("<IIH", ROOT, w.parent, len(w.children)), kids)
        if op == 16:  # InternAtom
            (n,) = struct.unpack("<H", rest[:2])
            name = rest[4:4 + n].decode("latin-1")
            a = self.atoms.get(name, 0) if d1 else self.atom(name)
            return self._reply(0, struct.pack("<I", a))
        if op == 20:  # GetProperty
            wid, prop, type_, off, ln = struct.unpack("<IIIII", rest[:20])
            w = self._win(wid, op)
            if prop not in w.props:
                return self._reply(0, struct.pack("<III", 0, 0, 0))
            ptype, fmt, value = w.props[prop]
            if type_ and type_ != ptype:
                return self._reply(fmt, struct.pack("<III", ptype, len(value), 0))
            chunk = value[off * 4:off * 4 + ln * 4]
            after = max(0, len(value) - off * 4 - len(chunk))
            return self._reply(fmt, struct.pack("<III", ptype, after, len(chunk) // (fmt // 8)), chunk)
        if op == 25:  # SendEvent (a _NET_ACTIVE_WINDOW client message to the root)
            dest, _mask = struct.unpack("<II", rest[:8])
            ev = rest[8:40]
            if ev[0] == 33 and dest == ROOT and self.wm:
                wid, type_ = struct.unpack("<II", ev[4:12])
                if type_ == self.atoms.get("_NET_ACTIVE_WINDOW") and wid in self.windows and not self.refuse_focus:
                    self.activate(wid)
            return b""
        if op == 38:  # QueryPointer
            x, y = self.pointer
            return self._reply(1, struct.pack("<IIhhhhH", ROOT, 0, x, y, x, y, 0))
        if op == 40:  # TranslateCoordinates
            src, dst, x, y = struct.unpack("<IIhh", rest[:12])
            self._win(src, op)
            self._win(dst, op)
            sx, sy = self.abs_pos(src)
            dx, dy = self.abs_pos(dst)
            return self._reply(1, struct.pack("<Ihh", 0, sx + x - dx, sy + y - dy))
        if op == 42:  # SetInputFocus
            wid = struct.unpack("<I", rest[:4])[0]
            self._win(wid, op)
            if not self.viewable(wid):
                raise _XErr(self._error(8, wid, op))
            if not self.refuse_focus:
                self.focus = wid
            return b""
        if op == 43:  # GetInputFocus
            return self._reply(1, struct.pack("<I", self.focus))
        if op == 73:  # GetImage
            wid, x, y, w, h, _planes = struct.unpack("<IhhHHI", rest[:16])
            self._win(wid, op)
            if d1 != 2 or x < 0 or y < 0 or x + w > self.width or y + h > self.height:
                raise _XErr(self._error(8, wid, op))
            rows = []
            for yy in range(y, y + h):
                row = self.fb[(yy * self.width + x) * 4:(yy * self.width + x + w) * 4]
                if not self.image_lsb:  # MSBFirst: each pixel X R G B
                    row = b"".join(bytes(reversed(row[i:i + 4])) for i in range(0, len(row), 4))
                rows.append(bytes(row))
            return self._reply(24, struct.pack("<I", VISUAL), b"".join(rows))
        if op == 98:  # QueryExtension
            (n,) = struct.unpack("<H", rest[:2])
            name = rest[4:4 + n]
            if name == b"XTEST":
                return self._reply(0, struct.pack("<BBBB", 1, XTEST_OPCODE, 0, 0))
            return self._reply(0, struct.pack("<BBBB", 0, 0, 0, 0))
        if op == 100:  # ChangeKeyboardMapping
            first, per = rest[0], rest[1]
            syms = struct.unpack("<%dI" % (d1 * per), rest[4:4 + 4 * d1 * per])
            for i in range(d1):
                self.keymap[first + i] = list(syms[i * per:(i + 1) * per])
            self.mapping_changes += 1
            # MappingNotify (34): an event the client has to skip
            return struct.pack("<BxHBBB25x", 34, self.seq, 1, first, d1)
        if op == 101:  # GetKeyboardMapping
            first, count = rest[0], rest[1]
            syms = []
            for kc in range(first, first + count):
                syms += (self.keymap[kc] + [0] * PER)[:PER]
            return struct.pack("<BBHI24x", 1, PER, self.seq, len(syms)) + struct.pack("<%dI" % len(syms), *syms)
        if op == XTEST_OPCODE:
            if d1 == 0:  # GetVersion
                return self._reply(2, struct.pack("<H", 2))
            if d1 == 2:  # FakeInput
                type_, detail = rest[0], rest[1]
                root = struct.unpack("<I", rest[8:12])[0]
                x, y = struct.unpack("<hh", rest[20:24])
                self.inputs.append((type_, detail, x, y))
                if type_ == 6:
                    if root not in (0, ROOT):
                        raise _XErr(self._error(3, root, op, 2))
                    self.pointer = [x, y]
                elif type_ == 2:
                    self.down.add(detail)
                    self._typed(detail)
                elif type_ == 3:
                    self.down.discard(detail)
                return b""
        raise _XErr(self._error(1, 0, op))

    def _typed(self, kc):
        syms = self.keymap.get(kc, [0, 0])
        shift = any(self.keymap.get(k, [0])[0] in (0xFFE1, 0xFFE2) for k in self.down)
        lo, up = syms[0], syms[1]
        if lo and not up and 0x61 <= lo <= 0x7A:
            up = lo - 0x20
        ks = up if shift and up else lo
        if ks == 0xFF0D:
            self.typed += "\n"
        elif ks == 0xFF09:
            self.typed += "\t"
        elif 0x20 <= ks <= 0x7E or 0xA0 <= ks <= 0xFF:
            self.typed += chr(ks)
        elif 0x01000000 <= ks <= 0x0110FFFF:
            self.typed += chr(ks - 0x01000000)


class _XErr(Exception):
    def __init__(self, packet):
        super().__init__("x error")
        self.packet = packet


def connect_pair(fake, **kw):
    """A claude_arms Connection to ``fake`` over a socketpair (the server runs in a thread)."""
    from claude_arms.backends.x11.conn import Connection
    a, b = socket.socketpair()
    fake.serve(b)
    return Connection(a, **kw)
