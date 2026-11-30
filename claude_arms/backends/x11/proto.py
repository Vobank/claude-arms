"""X11 core protocol encoding and decoding (pure functions, standard library only).

Only what the Linux world needs: the connection setup, a handful of core requests (window tree, properties,
geometry, pointer, keyboard mapping, focus, GetImage) and the XTEST extension's FakeInput. The client always
speaks little-endian (byte order ``'l'``), so every reply from the server is little-endian too.

Reference: "X Window System Protocol, Version 11" (X.Org) and "XTEST Extension Protocol". Field offsets are noted
next to each encoder; the tests compare them with byte fixtures written from the spec.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple


class XProtocolError(Exception):
    """Malformed data from the X server, or a request the server refused."""


class XError(XProtocolError):
    """An X error packet (BadWindow, BadMatch, ...) for one request."""

    NAMES = {1: "BadRequest", 2: "BadValue", 3: "BadWindow", 4: "BadPixmap", 5: "BadAtom", 6: "BadCursor",
             7: "BadFont", 8: "BadMatch", 9: "BadDrawable", 10: "BadAccess", 11: "BadAlloc", 12: "BadColor",
             13: "BadGC", 14: "BadIDChoice", 15: "BadName", 16: "BadLength", 17: "BadImplementation"}

    def __init__(self, code: int, seq: int, bad: int, minor: int, major: int) -> None:
        self.code, self.seq, self.bad, self.minor, self.major = code, seq, bad, minor, major
        super().__init__("X error %s (code %d) for request %d.%d, value 0x%x"
                         % (self.NAMES.get(code, "?"), code, major, minor, bad))


# --- opcodes and constants ---------------------------------------------------------

GET_WINDOW_ATTRIBUTES = 3
MAP_WINDOW = 8
CONFIGURE_WINDOW = 12
GET_GEOMETRY = 14
QUERY_TREE = 15
INTERN_ATOM = 16
GET_PROPERTY = 20
SEND_EVENT = 25
QUERY_POINTER = 38
TRANSLATE_COORDINATES = 40
SET_INPUT_FOCUS = 42
GET_INPUT_FOCUS = 43
GET_IMAGE = 73
QUERY_EXTENSION = 98
CHANGE_KEYBOARD_MAPPING = 100
GET_KEYBOARD_MAPPING = 101

XTEST_GET_VERSION = 0
XTEST_FAKE_INPUT = 2

KEY_PRESS, KEY_RELEASE, BUTTON_PRESS, BUTTON_RELEASE, MOTION_NOTIFY = 2, 3, 4, 5, 6
CLIENT_MESSAGE = 33
GENERIC_EVENT = 35

Z_PIXMAP = 2
ANY_PROPERTY_TYPE = 0
CURRENT_TIME = 0
REVERT_TO_PARENT = 2
STACK_MODE = 0x40
ABOVE = 0
SUBSTRUCTURE_NOTIFY = 1 << 19
SUBSTRUCTURE_REDIRECT = 1 << 20

ATOM_ATOM, ATOM_CARDINAL, ATOM_STRING, ATOM_WINDOW = 4, 6, 31, 33
ATOM_WM_NAME, ATOM_WM_CLASS = 39, 67

MAX_REPLY = 1 << 20  # default cap on a reply (QueryTree, GetProperty, ...); GetImage computes its own, see image_reply_cap

SMALL_REPLY = 16  # bytes after the 32-byte header for requests whose reply has a fixed size


def image_reply_cap(w: int, h: int) -> int:
    """The most a GetImage reply for a ``w`` x ``h`` ZPixmap can hold (32 bpp, one padding word per row)."""
    return h * (w * 4 + 4) + 64


def pad(n: int) -> int:
    """Bytes of padding after ``n`` bytes to reach a multiple of 4."""
    return (4 - n % 4) % 4


def _padded(b: bytes) -> bytes:
    return b + b"\0" * pad(len(b))


# --- DISPLAY and Xauthority --------------------------------------------------------

@dataclass(frozen=True)
class Display:
    host: str        # "" = local (unix socket)
    number: int
    screen: int = 0
    path: str = ""   # explicit unix socket path (DISPLAY=/path/to/socket:0)

    @property
    def unix(self) -> bool:
        return not self.host or self.host == "unix"


def parse_display(value: Optional[str]) -> Display:
    """``:0``, ``:1.0``, ``unix:0``, ``localhost:10.0``, ``10.0.0.5:1``, ``tcp/host:0``, ``/tmp/.X11-unix/X5:5``,
    ``[::1]:0``."""
    d = (value or "").strip()
    if not d or ":" not in d:
        raise XProtocolError("DISPLAY is not set or malformed (%r); expected e.g. ':99'" % value)
    host, _, rest = d.rpartition(":")
    num, _, scr = rest.partition(".")
    if not num.isdigit() or (scr and not scr.isdigit()):
        raise XProtocolError("malformed DISPLAY %r" % value)
    path = ""
    if host.startswith("/"):
        path, host = host, ""
    elif host.startswith("tcp/"):
        host = host[4:]
    elif host.startswith("unix/"):
        host = ""
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    if host == "unix":
        host = ""
    return Display(host, int(num), int(scr or 0), path)


@dataclass(frozen=True)
class XauthEntry:
    family: int
    address: bytes
    number: bytes
    name: bytes
    data: bytes


FAMILY_INTERNET, FAMILY_INTERNET6, FAMILY_LOCAL, FAMILY_WILD = 0, 6, 256, 65535


def parse_xauthority(blob: bytes) -> List[XauthEntry]:
    """Entries of an Xauthority file: family (u16 BE), then four (u16 BE length, bytes) fields."""
    out: List[XauthEntry] = []
    pos = 0
    n = len(blob)
    while pos < n:
        if pos + 2 > n:
            raise XProtocolError("truncated Xauthority entry")
        (family,) = struct.unpack(">H", blob[pos:pos + 2])
        pos += 2
        fields = []
        for _ in range(4):
            if pos + 2 > n:
                raise XProtocolError("truncated Xauthority entry")
            (ln,) = struct.unpack(">H", blob[pos:pos + 2])
            pos += 2
            if pos + ln > n:
                raise XProtocolError("truncated Xauthority entry")
            fields.append(blob[pos:pos + ln])
            pos += ln
        out.append(XauthEntry(family, *fields))
    return out


def encode_xauthority(entries: Sequence[XauthEntry]) -> bytes:
    """The inverse of :func:`parse_xauthority` (tests, and writing a cookie file for the container)."""
    out = b""
    for e in entries:
        out += struct.pack(">H", e.family)
        for f in (e.address, e.number, e.name, e.data):
            out += struct.pack(">H", len(f)) + f
    return out


MIT_MAGIC_COOKIE = b"MIT-MAGIC-COOKIE-1"


def find_cookie(entries: Sequence[XauthEntry], display: Display, hostname: str,
                peer: Optional[bytes] = None) -> Tuple[bytes, bytes]:
    """The (auth name, auth data) for ``display``; (b"", b"") if no MIT-MAGIC-COOKIE-1 entry matches.

    A unix-socket (or localhost) connection matches FamilyLocal entries for this host name; a TCP connection matches
    FamilyInternet/Internet6 entries whose address is ``peer`` (the packed server address). FamilyWild matches
    anything. The display number must match, or be empty in the entry.
    """
    num = str(display.number).encode("ascii")
    local = display.unix or display.host in ("localhost", "127.0.0.1", "::1")
    host_b = hostname.encode("utf-8", "replace")
    for e in entries:
        if e.name != MIT_MAGIC_COOKIE or (e.number and e.number != num):
            continue
        if e.family == FAMILY_WILD:
            return e.name, e.data
        if e.family == FAMILY_LOCAL and local and e.address == host_b:
            return e.name, e.data
        if e.family in (FAMILY_INTERNET, FAMILY_INTERNET6) and peer is not None and e.address == peer:
            return e.name, e.data
    return b"", b""


def xauthority_path(env: Optional[Dict[str, str]] = None) -> str:
    env = os.environ if env is None else env
    p = env.get("XAUTHORITY")
    if p:
        return p
    home = env.get("HOME") or os.path.expanduser("~")
    return os.path.join(home, ".Xauthority")


# --- connection setup ---------------------------------------------------------------

def setup_request(auth_name: bytes = b"", auth_data: bytes = b"") -> bytes:
    """'l', pad, major 11, minor 0, len(name), len(data), 2 pad, name (padded), data (padded)."""
    return (struct.pack("<BxHHHHxx", 0x6C, 11, 0, len(auth_name), len(auth_data))
            + _padded(auth_name) + _padded(auth_data))


@dataclass
class Visual:
    id: int
    klass: int
    bits_per_rgb: int
    red_mask: int
    green_mask: int
    blue_mask: int


@dataclass
class Screen:
    root: int
    default_colormap: int
    white_pixel: int
    black_pixel: int
    width: int
    height: int
    width_mm: int
    height_mm: int
    root_visual: int
    root_depth: int
    visuals: Dict[int, Visual] = field(default_factory=dict)  # every visual of every depth, by id


@dataclass
class Setup:
    major: int
    minor: int
    release: int
    resource_id_base: int
    resource_id_mask: int
    max_request_length: int
    image_byte_order: int  # 0 LSBFirst, 1 MSBFirst
    min_keycode: int
    max_keycode: int
    vendor: str
    formats: Dict[int, Tuple[int, int]]  # depth -> (bits per pixel, scanline pad)
    screens: List[Screen]


def setup_reply_header(head: bytes) -> Tuple[int, int]:
    """(status, bytes still to read) from the first 8 bytes of the server's answer."""
    if len(head) != 8:
        raise XProtocolError("truncated connection setup reply")
    status = head[0]
    (extra,) = struct.unpack("<H", head[6:8])
    return status, extra * 4


def setup_failure_reason(head: bytes, body: bytes) -> str:
    status = head[0]
    n = head[1] if status == 0 else len(body)
    return body[:n].decode("latin-1", "replace").strip("\0 \n") or ("status %d" % status)


def parse_setup(head: bytes, body: bytes) -> Setup:
    """Decode a successful connection setup reply (``head`` = first 8 bytes, ``body`` = the rest)."""
    if head[0] != 1:
        raise XProtocolError("X server refused the connection: %s" % setup_failure_reason(head, body))
    major, minor = struct.unpack("<HH", head[2:6])
    try:
        (release, rid_base, rid_mask, _motion, vlen, max_req, nscreens, nformats, img_order, _bbo, _unit, _pad,
         min_kc, max_kc) = struct.unpack("<IIIIHHBBBBBBBB4x", body[:32])
        pos = 32
        vendor = body[pos:pos + vlen].decode("latin-1", "replace")
        pos += vlen + pad(vlen)
        formats: Dict[int, Tuple[int, int]] = {}
        for _ in range(nformats):
            depth, bpp, spad = struct.unpack("<BBB5x", body[pos:pos + 8])
            formats[depth] = (bpp, spad)
            pos += 8
        screens: List[Screen] = []
        for _ in range(nscreens):
            (root, cmap, white, black, _masks, w, h, wmm, hmm, _mini, _maxi, rvis, _bs, _su, rdepth,
             ndepths) = struct.unpack("<IIIIIHHHHHHIBBBB", body[pos:pos + 40])
            pos += 40
            scr = Screen(root, cmap, white, black, w, h, wmm, hmm, rvis, rdepth)
            for _ in range(ndepths):
                _depth, nvis = struct.unpack("<BxH4x", body[pos:pos + 8])
                pos += 8
                for _ in range(nvis):
                    vid, klass, bits, _entries, rm, gm, bm = struct.unpack("<IBBHIII4x", body[pos:pos + 24])
                    scr.visuals[vid] = Visual(vid, klass, bits, rm, gm, bm)
                    pos += 24
            screens.append(scr)
    except struct.error:
        raise XProtocolError("truncated connection setup reply")
    if not screens:
        raise XProtocolError("the X server reported no screens")
    if not (8 <= min_kc <= max_kc <= 255):
        raise XProtocolError("the X server reported an invalid keycode range (%d-%d)" % (min_kc, max_kc))
    return Setup(major, minor, release, rid_base, rid_mask, max_req, img_order, min_kc, max_kc, vendor, formats,
                 screens)


# --- requests -------------------------------------------------------------------------

def _req(opcode: int, data: int, payload: bytes) -> bytes:
    body = _padded(payload)
    return struct.pack("<BBH", opcode, data, 1 + len(body) // 4) + body


def intern_atom(name: str, only_if_exists: bool = False) -> bytes:
    n = name.encode("latin-1")
    return _req(INTERN_ATOM, int(only_if_exists), struct.pack("<H2x", len(n)) + n)


def get_property(window: int, prop: int, type_: int = ANY_PROPERTY_TYPE, offset: int = 0,
                 length: int = 1 << 20, delete: bool = False) -> bytes:
    return _req(GET_PROPERTY, int(delete), struct.pack("<IIIII", window, prop, type_, offset, length))


def get_geometry(drawable: int) -> bytes:
    return _req(GET_GEOMETRY, 0, struct.pack("<I", drawable))


def query_tree(window: int) -> bytes:
    return _req(QUERY_TREE, 0, struct.pack("<I", window))


def get_window_attributes(window: int) -> bytes:
    return _req(GET_WINDOW_ATTRIBUTES, 0, struct.pack("<I", window))


def translate_coordinates(src: int, dst: int, x: int, y: int) -> bytes:
    return _req(TRANSLATE_COORDINATES, 0, struct.pack("<IIhh", src, dst, x, y))


def query_pointer(window: int) -> bytes:
    return _req(QUERY_POINTER, 0, struct.pack("<I", window))


def get_input_focus() -> bytes:
    return _req(GET_INPUT_FOCUS, 0, b"")


def set_input_focus(window: int, revert_to: int = REVERT_TO_PARENT, time: int = CURRENT_TIME) -> bytes:
    return _req(SET_INPUT_FOCUS, revert_to, struct.pack("<II", window, time))


def map_window(window: int) -> bytes:
    return _req(MAP_WINDOW, 0, struct.pack("<I", window))


def raise_window(window: int) -> bytes:
    """ConfigureWindow with only stack-mode = Above."""
    return _req(CONFIGURE_WINDOW, 0, struct.pack("<IH2xI", window, STACK_MODE, ABOVE))


def get_image(drawable: int, x: int, y: int, w: int, h: int, plane_mask: int = 0xFFFFFFFF,
              fmt: int = Z_PIXMAP) -> bytes:
    return _req(GET_IMAGE, fmt, struct.pack("<IhhHHI", drawable, x, y, w, h, plane_mask))


def query_extension(name: str) -> bytes:
    n = name.encode("latin-1")
    return _req(QUERY_EXTENSION, 0, struct.pack("<H2x", len(n)) + n)


def get_keyboard_mapping(first: int, count: int) -> bytes:
    return _req(GET_KEYBOARD_MAPPING, 0, struct.pack("<BB2x", first, count))


def change_keyboard_mapping(first: int, per_keycode: int, keysyms: Sequence[int]) -> bytes:
    if per_keycode <= 0 or len(keysyms) % per_keycode:
        raise ValueError("keysyms must be a whole number of keycodes")
    count = len(keysyms) // per_keycode
    return _req(CHANGE_KEYBOARD_MAPPING, count,
                struct.pack("<BB2x", first, per_keycode) + struct.pack("<%dI" % len(keysyms), *keysyms))


def client_message(window: int, type_atom: int, data32: Sequence[int]) -> bytes:
    """A 32-byte ClientMessage event, format 32 (five CARD32 data words)."""
    words = list(data32) + [0] * (5 - len(data32))
    return struct.pack("<BBHII5I", CLIENT_MESSAGE, 32, 0, window, type_atom, *words[:5])


def send_event(destination: int, event: bytes, mask: int, propagate: bool = False) -> bytes:
    if len(event) != 32:
        raise ValueError("an event is 32 bytes")
    return _req(SEND_EVENT, int(propagate), struct.pack("<II", destination, mask) + event)


def xtest_get_version(major_opcode: int, client_major: int = 2, client_minor: int = 2) -> bytes:
    return _req(major_opcode, XTEST_GET_VERSION, struct.pack("<BxH", client_major, client_minor))


def xtest_fake_input(major_opcode: int, type_: int, detail: int, root: int = 0, x: int = 0, y: int = 0,
                     delay_ms: int = 0) -> bytes:
    """XTestFakeInput: type, detail, 2 pad, time (delay in ms), root, 8 pad, rootX, rootY, 7 pad, deviceid 0."""
    return _req(major_opcode, XTEST_FAKE_INPUT,
                struct.pack("<BB2xII8xhh7xB", type_, detail, delay_ms, root, x, y, 0))


# --- replies ----------------------------------------------------------------------------

def reply_length(head: bytes) -> int:
    """Bytes that follow the 32-byte header of a reply (or a GenericEvent)."""
    (n,) = struct.unpack("<I", head[4:8])
    return n * 4


def parse_error(packet: bytes) -> XError:
    code = packet[1]
    seq, bad, minor, major = struct.unpack("<HIHB", packet[2:11])
    return XError(code, seq, bad, minor, major)


def packet_seq(packet: bytes) -> int:
    return struct.unpack("<H", packet[2:4])[0]


def parse_intern_atom(r: bytes) -> int:
    return struct.unpack("<I", r[8:12])[0]


@dataclass
class Property:
    type: int
    format: int
    bytes_after: int
    value: bytes

    def cardinals(self) -> List[int]:
        if self.format != 32:
            return []
        n = len(self.value) // 4
        return list(struct.unpack("<%dI" % n, self.value[:n * 4]))

    def text(self) -> str:
        enc = "latin-1" if self.type == ATOM_STRING else "utf-8"
        return self.value.decode(enc, "replace").rstrip("\0")


def parse_get_property(r: bytes) -> Optional[Property]:
    """None if the property does not exist (type None)."""
    fmt = r[1]
    type_, after, n = struct.unpack("<III", r[8:20])
    if type_ == 0:
        return None
    size = n * (fmt // 8) if fmt in (8, 16, 32) else 0
    value = r[32:32 + size]
    if len(value) != size:
        raise XProtocolError("truncated GetProperty reply")
    return Property(type_, fmt, after, value)


@dataclass
class Geometry:
    depth: int
    root: int
    x: int
    y: int
    width: int
    height: int
    border: int


def parse_get_geometry(r: bytes) -> Geometry:
    root, x, y, w, h, b = struct.unpack("<IhhHHH", r[8:22])
    return Geometry(r[1], root, x, y, w, h, b)


def parse_query_tree(r: bytes) -> Tuple[int, int, List[int]]:
    """(root, parent, children bottom-to-top)."""
    root, parent, n = struct.unpack("<IIH", r[8:18])
    kids = r[32:32 + 4 * n]
    if len(kids) != 4 * n:
        raise XProtocolError("truncated QueryTree reply")
    return root, parent, list(struct.unpack("<%dI" % n, kids))


def parse_window_attributes(r: bytes) -> Dict[str, int]:
    """map_state: 0 Unmapped, 1 Unviewable, 2 Viewable."""
    return {"class": struct.unpack("<H", r[12:14])[0], "map_state": r[26], "override_redirect": r[27]}


def parse_translate_coordinates(r: bytes) -> Tuple[int, int, int]:
    """(child, x, y)."""
    child, x, y = struct.unpack("<Ihh", r[8:16])
    return child, x, y


def parse_query_pointer(r: bytes) -> Tuple[int, int]:
    x, y = struct.unpack("<hh", r[16:20])
    return x, y


def parse_get_input_focus(r: bytes) -> int:
    return struct.unpack("<I", r[8:12])[0]


def parse_get_image(r: bytes) -> Tuple[int, int, bytes]:
    """(depth, visual, data)."""
    (visual,) = struct.unpack("<I", r[8:12])
    return r[1], visual, r[32:]


def parse_query_extension(r: bytes) -> Tuple[bool, int, int, int]:
    """(present, major opcode, first event, first error)."""
    return bool(r[8]), r[9], r[10], r[11]


def parse_keyboard_mapping(r: bytes, count: int) -> List[List[int]]:
    per = r[1]
    n = per * count
    body = r[32:32 + 4 * n]
    if len(body) != 4 * n:
        raise XProtocolError("truncated GetKeyboardMapping reply")
    syms = struct.unpack("<%dI" % n, body)
    return [list(syms[i * per:(i + 1) * per]) for i in range(count)]


# --- pixels ---------------------------------------------------------------------------------

def _shift(mask: int) -> Tuple[int, int]:
    """(right shift, max value) of a channel mask."""
    if not mask:
        return 0, 1
    s = (mask & -mask).bit_length() - 1
    return s, mask >> s


def zpixmap_to_bgra(data: bytes, width: int, height: int, bpp: int, scanline_pad: int, msb_first: bool,
                    visual: Optional[Visual]) -> bytes:
    """Packed BGRX (4 bytes per pixel, top-down) from a ZPixmap GetImage reply."""
    stride_bits = width * bpp
    spad = scanline_pad or 32
    stride = ((stride_bits + spad - 1) // spad) * spad // 8
    if len(data) < stride * height:
        raise XProtocolError("GetImage returned %d bytes, expected %d" % (len(data), stride * height))
    rm, gm, bm = ((visual.red_mask, visual.green_mask, visual.blue_mask) if visual is not None
                  else (0xFF0000, 0x00FF00, 0x0000FF))
    if bpp == 32 and not msb_first and (rm, gm, bm) == (0xFF0000, 0x00FF00, 0x0000FF):
        if stride == width * 4:  # the common case (Xvfb -screen 0 WxHx24): rows are BGRX already
            return bytes(data[:stride * height])
        return b"".join(data[y * stride:y * stride + width * 4] for y in range(height))
    if bpp not in (16, 24, 32):
        raise XProtocolError("unsupported pixel format: %d bits per pixel" % bpp)
    order = "big" if msb_first else "little"
    step = bpp // 8
    (rs, rmax), (gs, gmax), (bs, bmax) = _shift(rm), _shift(gm), _shift(bm)
    out = bytearray(width * height * 4)
    o = 0
    for y in range(height):
        row = data[y * stride:y * stride + width * step]
        for x in range(0, width * step, step):
            p = int.from_bytes(row[x:x + step], order)
            out[o] = ((p & bm) >> bs) * 255 // bmax
            out[o + 1] = ((p & gm) >> gs) * 255 // gmax
            out[o + 2] = ((p & rm) >> rs) * 255 // rmax
            o += 4
    return bytes(out)
