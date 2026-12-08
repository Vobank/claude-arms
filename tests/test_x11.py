"""The X11 backend (Linux world): protocol encoding/decoding against byte fixtures written from the X11 / XTEST
specs, the connection and the backend against a fake X server over a socketpair (tests/fakex.py), parity with the
Backend interface and the fake backend, and the guest HTTP API on top of it. No real X server, mouse or keyboard."""

import contextlib
import inspect
import logging
import secrets
import socket
import struct
import threading
import time
import unittest
from unittest import mock

from claude_arms import keys as K
from claude_arms.backends.base import Backend, BackendError, InputAborted
from claude_arms.backends.fake import FakeBackend
from claude_arms.backends.x11 import X11Backend, backend as XB, image, keysyms as KS, proto as P
from claude_arms.backends.x11 import conn as conn_mod
from claude_arms.backends.x11.conn import Connection, read_cookie
from claude_arms.geometry import Rect
from tests import fakex
from tests.fakex import FakeX, ROOT
from tests.pngreader import decode


def h(s):
    return bytes.fromhex("".join(s.split()))


# --- fixtures, written by hand from the protocol documents ------------------------------------------------------

SETUP_REQUEST_COOKIE = h("""
    6c 00 0b00 0000 1200 1000 0000
    4d49542d4d414749432d434f4f4b49452d31 0000
    000102030405060708090a0b0c0d0e0f""")

SETUP_REPLY_HEAD = h("01 00 0b00 0000 1e00")
SETUP_REPLY_BODY = h("""
    001bb700 00002000 ffff1f00 00010000  0500 ffff  01 01 00 00 20 20 08 ff  00000000
    582e4f7267 000000
    18 20 20 0000000000
    07050000 20000000 ffffff00 00000000 00000000  0005 d002 5201 be00 0100 0100  21000000 00 00 18 01
    18 00 0100 00000000
    21000000 04 08 0001 0000ff00 00ff0000 ff000000 00000000""")

FAKE_INPUT_MOTION = h("84020900 06000000 00000000 00010000 0000000000000000 0a001400 00000000000000 00")
FAKE_INPUT_KEY = h("84020900 02260000 00000000 00000000 0000000000000000 00000000 00000000000000 00")
GET_IMAGE = h("49020500 00010000 0100 0200 0300 0400 ffffffff")
INTERN_ATOM = h("10010500 0c000000 5f4e45545f574d5f4e414d45")
GET_PROPERTY = h("14000600 00014000 7b000000 00000000 00000000 00400000")
CHANGE_KEYMAP = h("64010400 c8020000 ac200001 ac200001")
SEND_EVENT = h("""19000b00 00010000 00001800
    21200000 00014000 7c000000 02000000 00000000 00000000 00000000 00000000""")
RAISE = h("0c000400 00014000 4000 0000 00000000")
SET_FOCUS = h("2a020300 00014000 00000000")
XTEST_VERSION = h("84000200 02000200")
QUERY_EXTENSION = h("62000400 05000000 5854455354 000000")
GET_KEYMAP = h("65000200 08f80000")

ERROR_BAD_WINDOW = h("00 03 0700 00014000 0000 14") + bytes(21)
REPLY_WM_NAME = h("01 08 0500 02000000 10010000 00000000 06000000") + bytes(12) + h("68c3a96c6c6f 0000")
REPLY_GEOMETRY = h("01 18 0900 00000000 07050000 0a00 f6ff 6400 3200 0100") + bytes(10)
REPLY_TREE = h("01 00 0a00 02000000 07050000 00000000 0200") + bytes(14) + h("00014000 00024000")
REPLY_EXTENSION = h("01 00 0300 00000000 01 84 00 00") + bytes(20)

XAUTH = h("""0100 0003 626f78 0001 30 0012 4d49542d4d414749432d434f4f4b49452d31 0010 00112233445566778899aabbccddeeff
             ffff 0000 0001 37 0012 4d49542d4d414749432d434f4f4b49452d31 0004 77696c64
             0000 0004 0a000005 0001 31 0012 4d49542d4d414749432d434f4f4b49452d31 0003 746370""")


class ProtocolEncodingTest(unittest.TestCase):
    def test_setup_request(self):
        self.assertEqual(P.setup_request(b"MIT-MAGIC-COOKIE-1", bytes(range(16))), SETUP_REQUEST_COOKIE)
        self.assertEqual(P.setup_request(), h("6c000b00000000000000 0000"))

    def test_requests(self):
        self.assertEqual(P.xtest_fake_input(0x84, P.MOTION_NOTIFY, 0, 0x100, 10, 20), FAKE_INPUT_MOTION)
        self.assertEqual(P.xtest_fake_input(0x84, P.KEY_PRESS, 38), FAKE_INPUT_KEY)
        self.assertEqual(P.get_image(0x100, 1, 2, 3, 4), GET_IMAGE)
        self.assertEqual(P.intern_atom("_NET_WM_NAME", only_if_exists=True), INTERN_ATOM)
        self.assertEqual(P.get_property(0x400100, 0x7B, 0, 0, 0x4000), GET_PROPERTY)
        self.assertEqual(P.change_keyboard_mapping(200, 2, [0x10020AC, 0x10020AC]), CHANGE_KEYMAP)
        ev = P.client_message(0x400100, 0x7C, [2, 0, 0])
        self.assertEqual(P.send_event(0x100, ev, P.SUBSTRUCTURE_REDIRECT | P.SUBSTRUCTURE_NOTIFY), SEND_EVENT)
        self.assertEqual(P.raise_window(0x400100), RAISE)
        self.assertEqual(P.set_input_focus(0x400100), SET_FOCUS)
        self.assertEqual(P.xtest_get_version(0x84), XTEST_VERSION)
        self.assertEqual(P.query_extension("XTEST"), QUERY_EXTENSION)
        self.assertEqual(P.get_keyboard_mapping(8, 248), GET_KEYMAP)

    def test_request_lengths_are_in_words(self):
        for req in (P.get_geometry(1), P.query_tree(1), P.translate_coordinates(1, 2, 3, 4), P.query_pointer(1),
                    P.get_input_focus(), P.map_window(1), P.get_window_attributes(1), P.intern_atom("abcde")):
            self.assertEqual(len(req) % 4, 0)
            self.assertEqual(struct.unpack("<H", req[2:4])[0] * 4, len(req))

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            P.change_keyboard_mapping(8, 2, [1, 2, 3])
        with self.assertRaises(ValueError):
            P.send_event(1, b"short", 0)


class ProtocolDecodingTest(unittest.TestCase):
    def test_setup_reply(self):
        status, extra = P.setup_reply_header(SETUP_REPLY_HEAD)
        self.assertEqual((status, extra), (1, len(SETUP_REPLY_BODY)))
        s = P.parse_setup(SETUP_REPLY_HEAD, SETUP_REPLY_BODY)
        self.assertEqual((s.major, s.minor, s.release, s.vendor), (11, 0, 12000000, "X.Org"))
        self.assertEqual((s.resource_id_base, s.resource_id_mask, s.max_request_length), (0x200000, 0x1FFFFF, 0xFFFF))
        self.assertEqual((s.min_keycode, s.max_keycode, s.image_byte_order), (8, 255, 0))
        self.assertEqual(s.formats, {24: (32, 32)})
        scr = s.screens[0]
        self.assertEqual((scr.root, scr.width, scr.height, scr.width_mm, scr.height_mm), (0x507, 1280, 720, 338, 190))
        self.assertEqual((scr.root_visual, scr.root_depth), (0x21, 24))
        v = scr.visuals[0x21]
        self.assertEqual((v.klass, v.red_mask, v.green_mask, v.blue_mask), (4, 0xFF0000, 0xFF00, 0xFF))

    def test_setup_truncated_and_refused(self):
        with self.assertRaises(P.XProtocolError):
            P.parse_setup(SETUP_REPLY_HEAD, SETUP_REPLY_BODY[:50])
        refused = h("00 16 0b00 0000 0600")
        reason = b"No protocol specified\n" + b"\0\0"
        with self.assertRaisesRegex(P.XProtocolError, "No protocol specified"):
            P.parse_setup(refused, reason)

    def test_fake_server_setup_matches_parser(self):
        fx = FakeX(width=640, height=480)
        blob = fx.setup_reply()
        s = P.parse_setup(blob[:8], blob[8:])
        self.assertEqual((s.screens[0].width, s.screens[0].height, s.screens[0].root), (640, 480, ROOT))
        self.assertEqual(s.formats[24], (32, 32))

    def test_error_and_replies(self):
        e = P.parse_error(ERROR_BAD_WINDOW)
        self.assertEqual((e.code, e.seq, e.bad, e.major, e.minor), (3, 7, 0x400100, 20, 0))
        self.assertIn("BadWindow", str(e))
        prop = P.parse_get_property(REPLY_WM_NAME)
        self.assertEqual((prop.type, prop.format, prop.text()), (0x110, 8, "héllo"))
        self.assertIsNone(P.parse_get_property(h("01 00 0100 00000000 00000000 00000000 00000000") + bytes(12)))
        g = P.parse_get_geometry(REPLY_GEOMETRY)
        self.assertEqual((g.depth, g.root, g.x, g.y, g.width, g.height, g.border), (24, 0x507, 10, -10, 100, 50, 1))
        self.assertEqual(P.parse_query_tree(REPLY_TREE), (0x507, 0, [0x400100, 0x400200]))
        self.assertEqual(P.parse_query_extension(REPLY_EXTENSION), (True, 0x84, 0, 0))
        with self.assertRaises(P.XProtocolError):
            P.parse_query_tree(REPLY_TREE[:-4])

    def test_property_text_and_cardinals(self):
        p = P.Property(P.ATOM_STRING, 8, 0, b"caf\xe9\0")
        self.assertEqual(p.text(), "café")
        self.assertEqual(P.Property(P.ATOM_CARDINAL, 32, 0, struct.pack("<2I", 5, 6)).cardinals(), [5, 6])
        self.assertEqual(P.Property(P.ATOM_STRING, 8, 0, b"ab").cardinals(), [])

    def test_keyboard_mapping(self):
        r = struct.pack("<BBHI24x", 1, 2, 1, 4) + struct.pack("<4I", 0x61, 0x41, 0, 0)
        self.assertEqual(P.parse_keyboard_mapping(r, 2), [[0x61, 0x41], [0, 0]])
        with self.assertRaises(P.XProtocolError):
            P.parse_keyboard_mapping(r[:-4], 2)


class DisplayAndAuthTest(unittest.TestCase):
    def test_parse_display(self):
        cases = {":0": ("", 0, 0, ""), ":99.0": ("", 99, 0, ""), "unix:1": ("", 1, 0, ""),
                 "localhost:10.2": ("localhost", 10, 2, ""), "10.0.0.5:1": ("10.0.0.5", 1, 0, ""),
                 "tcp/box:3": ("box", 3, 0, ""), "[::1]:4": ("::1", 4, 0, ""),
                 "/tmp/.X11-unix/X5:5": ("", 5, 0, "/tmp/.X11-unix/X5")}
        for s, want in cases.items():
            d = P.parse_display(s)
            self.assertEqual((d.host, d.number, d.screen, d.path), want, s)
        self.assertTrue(P.parse_display(":0").unix)
        self.assertFalse(P.parse_display("box:0").unix)
        for bad in (None, "", "box", ":x", ":0.y"):
            with self.assertRaises(P.XProtocolError, msg=bad):
                P.parse_display(bad)

    def test_xauthority(self):
        entries = P.parse_xauthority(XAUTH)
        self.assertEqual(len(entries), 3)
        self.assertEqual(P.encode_xauthority(entries), XAUTH)
        cookie = bytes.fromhex("00112233445566778899aabbccddeeff")
        self.assertEqual(P.find_cookie(entries, P.parse_display(":0"), "box"), (P.MIT_MAGIC_COOKIE, cookie))
        # another host name: only the FamilyWild entry, and only for display 7
        self.assertEqual(P.find_cookie(entries, P.parse_display(":0"), "other"), (b"", b""))
        self.assertEqual(P.find_cookie(entries, P.parse_display(":7"), "other"), (P.MIT_MAGIC_COOKIE, b"wild"))
        # TCP: the entry whose address is the server's
        self.assertEqual(P.find_cookie(entries, P.parse_display("10.0.0.5:1"), "box", socket.inet_aton("10.0.0.5")),
                         (P.MIT_MAGIC_COOKIE, b"tcp"))
        self.assertEqual(P.find_cookie(entries, P.parse_display("10.0.0.6:1"), "box", socket.inet_aton("10.0.0.6")),
                         (b"", b""))
        with self.assertRaises(P.XProtocolError):
            P.parse_xauthority(XAUTH[:-3])

    def test_xauthority_path(self):
        self.assertEqual(P.xauthority_path({"XAUTHORITY": "/run/x/cookie"}), "/run/x/cookie")
        self.assertTrue(P.xauthority_path({"HOME": "/home/u"}).endswith(".Xauthority"))

    def test_read_cookie_from_file(self):
        import os
        import tempfile
        d = tempfile.mkdtemp()
        path = os.path.join(d, "xauth")
        with open(path, "wb") as f:
            f.write(XAUTH)
        with mock.patch("claude_arms.backends.x11.conn._hostname", return_value="box"):
            self.assertEqual(read_cookie(P.parse_display(":0"), None, {"XAUTHORITY": path})[1],
                             bytes.fromhex("00112233445566778899aabbccddeeff"))
        self.assertEqual(read_cookie(P.parse_display(":0"), None, {"XAUTHORITY": path + ".missing"}), (b"", b""))


class PixelTest(unittest.TestCase):
    def test_lsb_32_fast_path(self):
        data = bytes([1, 2, 3, 0, 4, 5, 6, 0])
        self.assertEqual(P.zpixmap_to_bgra(data, 2, 1, 32, 32, False, None), data)

    def test_msb_32(self):
        data = bytes([0, 3, 2, 1])  # X R G B
        self.assertEqual(P.zpixmap_to_bgra(data, 1, 1, 32, 32, True, None)[:3], bytes([1, 2, 3]))

    def test_rgb565_and_padding(self):
        vis = P.Visual(1, 4, 6, 0xF800, 0x07E0, 0x001F)
        px = (31 << 11) | (0 << 5) | 31  # magenta
        row = struct.pack("<H", px) + b"\0\0"  # 1 pixel, row padded to 32 bits
        out = P.zpixmap_to_bgra(row * 2, 1, 2, 16, 32, False, vis)
        self.assertEqual(out, bytes([255, 0, 255, 0]) * 2)

    def test_packed_24(self):
        row = bytes([10, 20, 30, 40, 50, 60]) + b"\0\0"  # 2 pixels of 24 bits, padded to 8 bytes
        out = P.zpixmap_to_bgra(row, 2, 1, 24, 32, False, None)
        self.assertEqual(out, bytes([10, 20, 30, 0, 40, 50, 60, 0]))

    def test_short_and_unsupported(self):
        with self.assertRaises(P.XProtocolError):
            P.zpixmap_to_bgra(b"\0" * 7, 2, 1, 32, 32, False, None)
        with self.assertRaises(P.XProtocolError):
            P.zpixmap_to_bgra(b"\0" * 8, 8, 1, 8, 32, False, None)


class ImageTest(unittest.TestCase):
    def test_resize_keeps_flat_areas(self):
        red, blue = b"\xff\x00\x00", b"\x00\x00\xff"
        src = (red * 2 + blue * 2) * 2
        self.assertEqual(image.resize_rgb(src, 4, 2, 2, 1), red + blue)
        self.assertEqual(image.resize_rgb(src, 4, 2, 4, 2), src)

    def test_resize_averages(self):
        checker = b"\x00\x00\x00\xff\xff\xff\xff\xff\xff\x00\x00\x00"
        self.assertEqual(image.resize_rgb(checker, 2, 2, 1, 1), b"\x7f\x7f\x7f")

    def test_resize_upscale_and_errors(self):
        self.assertEqual(image.resize_rgb(b"\x01\x02\x03", 1, 1, 2, 2), b"\x01\x02\x03" * 4)
        with self.assertRaises(ValueError):
            image.resize_rgb(b"\0" * 5, 1, 1, 1, 1)
        with self.assertRaises(ValueError):
            image.resize_rgb(b"", 0, 1, 1, 1)

    def test_cursor_clipped(self):
        buf = bytearray(5 * 5 * 3)
        image.draw_cursor(buf, 5, 5, 3, 3)
        self.assertEqual(buf[(3 * 5 + 3) * 3:(3 * 5 + 3) * 3 + 3], b"\0\0\0")
        image.draw_cursor(buf, 5, 5, -50, -50)  # off image: nothing, no error


class KeysymTest(unittest.TestCase):
    def test_every_key_name_has_a_keysym(self):
        self.assertEqual(KS.MISSING, [])
        for name in list(K.VK) + list(K.ALIASES):
            self.assertIsInstance(KS.key_keysym(name), int)
        with self.assertRaises(K.KeySpecError):
            KS.key_keysym("nosuchkey")

    def test_chars(self):
        self.assertEqual(KS.char_keysym("a"), 0x61)
        self.assertEqual(KS.char_keysym("é"), 0xE9)
        self.assertEqual(KS.char_keysym("€"), 0x10020AC)
        self.assertEqual(KS.char_keysym("\n"), 0xFF0D)
        self.assertEqual(KS.char_keysym("\t"), 0xFF09)
        self.assertEqual(KS.keysym_case_pair(0x61), (0x61, 0x41))
        self.assertEqual(KS.keysym_case_pair(0x31), (0x31, 0x31))
        self.assertEqual(KS.keysym_case_pair(0x1000431), (0x1000431, 0x1000411))  # Cyrillic be


# --- connection and backend against the fake server ----------------------------------------------------------------

def make(fake=None, procs=None, **kw):
    fake = fake or FakeX(**kw)
    names = procs or {4242: "gedit", 4343: "xterm"}
    be = X11Backend(connect=lambda: fakex.connect_pair(fake), process_name=lambda pid: names.get(pid, ""),
                    sleep=lambda s: None)
    return fake, be


class ConnectionTest(unittest.TestCase):
    def test_cookie_accepted_and_refused(self):
        fx = FakeX(cookie=b"k" * 16)
        c = fakex.connect_pair(fx, auth_name=P.MIT_MAGIC_COOKIE, auth_data=b"k" * 16)
        self.assertEqual(c.screen.root, ROOT)
        c.close()
        with self.assertRaisesRegex(P.XProtocolError, "No protocol specified"):
            fakex.connect_pair(FakeX(cookie=b"k" * 16), auth_name=P.MIT_MAGIC_COOKIE, auth_data=b"x" * 16)

    def test_errors_events_and_sync(self):
        fx = FakeX()
        c = fakex.connect_pair(fx)
        with self.assertRaises(P.XError) as cm:
            c.request(P.get_geometry(0xDEAD))
        self.assertEqual(cm.exception.code, 3)
        # a void request that fails is reported by the next sync
        c.send(P.set_input_focus(0xBEEF))
        with self.assertRaises(P.XError):
            c.sync()
        c.sync()  # and only once
        # MappingNotify events are skipped
        c.send(P.change_keyboard_mapping(250, 2, [0x41, 0x41]))
        self.assertEqual(P.parse_get_input_focus(c.request(P.get_input_focus())), 1)
        self.assertEqual(c.atom("WM_NAME"), 39)
        self.assertEqual(c.atom("_NO_SUCH_ATOM", only_if_exists=True), 0)
        self.assertEqual(c.extension("XTEST")[:2], (True, fakex.XTEST_OPCODE))
        c.close()
        with self.assertRaises(P.XProtocolError):
            c.request(P.get_input_focus())

    def test_server_gone(self):
        a, b = socket.socketpair()
        b.close()
        with self.assertRaises(P.XProtocolError):
            Connection(a)


class X11BackendTest(unittest.TestCase):
    def setUp(self):
        self.fx, self.be = make(width=320, height=200)
        self.gedit = self.fx.add_window("notes.txt - gedit", pid=4242, cls=b"gedit\0Gedit\0", rect=(20, 30, 200, 100))
        self.term = self.fx.add_window("Terminal", pid=4343, cls=b"xterm\0XTerm\0", rect=(100, 60, 150, 90))
        self.fx.activate(self.term)

    def tearDown(self):
        self.be.close()

    def test_monitors(self):
        mons = self.be.monitors()
        self.assertEqual(len(mons), 1)
        self.assertEqual((mons[0].index, mons[0].primary, mons[0].rect.to_list()), (1, True, [0, 0, 320, 200]))

    def test_capture_scaled(self):
        self.fx.paint(0, 0, 160, 200, (255, 0, 0))
        self.fx.paint(160, 0, 160, 200, (0, 0, 255))
        cap = self.be.capture(Rect(0, 0, 320, 200), 160, 100, cursor=False)
        w, hh, rows = decode(cap.png)
        self.assertEqual((w, hh, cap.width, cap.height, cap.blank), (160, 100, 160, 100, False))
        self.assertEqual(rows[50][10 * 3:10 * 3 + 3], b"\xff\x00\x00")
        self.assertEqual(rows[50][79 * 3:79 * 3 + 3], b"\xff\x00\x00")
        self.assertEqual(rows[50][80 * 3:80 * 3 + 3], b"\x00\x00\xff")

    def test_capture_in_bands_and_off_screen_black(self):
        self.fx.paint(0, 0, 320, 200, (10, 20, 30))
        with mock.patch.object(XB, "BAND_BYTES", 20 * 4 * 3):  # 3 rows of the 20 visible pixels per GetImage
            cap = self.be.capture(Rect(300, 190, 40, 20), 40, 20, cursor=False)
        self.assertGreater(self.fx.requests.count(73), 1)
        _, _, rows = decode(cap.png)
        self.assertEqual(rows[0][0:3], bytes((10, 20, 30)))
        self.assertEqual(rows[0][25 * 3:25 * 3 + 3], b"\0\0\0")   # right of the screen
        self.assertEqual(rows[15][0:3], b"\0\0\0")                 # below the screen

    def test_capture_blank_cursor_and_limits(self):
        cap = self.be.capture(Rect(0, 0, 320, 200), 320, 200, cursor=False)
        self.assertTrue(cap.blank)
        self.be.move(50, 60)
        _, _, rows = decode(self.be.capture(Rect(0, 0, 320, 200), 320, 200, cursor=True).png)
        self.assertEqual(rows[60][50 * 3:50 * 3 + 3], b"\0\0\0")  # its tip
        self.assertEqual(rows[62][51 * 3:51 * 3 + 3], b"\xff\xff\xff")  # inside the arrow
        with self.assertRaises(BackendError):
            self.be.capture(Rect(0, 0, 0, 10), 1, 1)
        with self.assertRaises(BackendError):
            self.be.capture(Rect(0, 0, 10, 10), 10000, 10000)

    def test_msb_first_server(self):
        fx, be = make(width=8, height=4, image_lsb=False)
        fx.paint(0, 0, 8, 4, (1, 2, 3))
        _, _, rows = decode(be.capture(Rect(0, 0, 8, 4), 8, 4, cursor=False).png)
        self.assertEqual(rows[0][:3], b"\x01\x02\x03")
        be.close()

    def test_move_and_cursor(self):
        self.be.move(123, 45)
        self.assertEqual(self.be.cursor_pos(), (123, 45))
        self.assertEqual(self.fx.inputs[-1], (P.MOTION_NOTIFY, 0, 123, 45))
        with self.assertRaises(BackendError):
            self.be.move(320, 0)
        with self.assertRaises(BackendError):
            self.be.move(-1, 5)

    def test_click_with_modifiers(self):
        self.be.click(10, 20, "right", 1, ["ctrl", "shift"])
        ev = [(t, d) for t, d, _, _ in self.fx.inputs]
        self.assertEqual(ev, [(6, 0), (2, 37), (2, 50), (4, 3), (5, 3), (3, 50), (3, 37)])
        self.assertEqual(self.fx.pointer, [10, 20])
        self.assertEqual(self.fx.down, set())

    def test_double_click_and_abort_releases_modifiers(self):
        self.be.click(10, 20, "left", 2)
        self.assertEqual([d for t, d, _, _ in self.fx.inputs if t == 4], [1, 1])
        self.fx.inputs.clear()
        with self.assertRaises(InputAborted) as cm:
            self.be.click(10, 20, "left", 3, ["alt"], between=lambda: "human moved the mouse")
        self.assertEqual((cm.exception.done, cm.exception.total), (1, 3))
        self.assertEqual([d for t, d, _, _ in self.fx.inputs if t == 4], [1])
        self.assertEqual(self.fx.down, set())
        with self.assertRaises(K.KeySpecError):
            self.be.click(10, 20, "left", 1, ["hyper"])
        with self.assertRaises(BackendError):
            self.be.click(10, 20, "fourth")

    def test_drag(self):
        self.be.drag(10, 10, 110, 60, "left")
        ev = self.fx.inputs
        self.assertEqual(ev[0], (6, 0, 10, 10))
        self.assertEqual(ev[1][:2], (4, 1))
        self.assertEqual(ev[-2], (6, 0, 110, 60))
        self.assertEqual(ev[-1][:2], (5, 1))
        self.fx.inputs.clear()
        with self.assertRaises(InputAborted):
            self.be.drag(10, 10, 110, 60, abort=lambda: "stop")
        self.assertEqual(self.fx.inputs, [])

    def test_scroll(self):
        self.be.scroll(50, 50, -1, 2)
        self.assertEqual([d for t, d, _, _ in self.fx.inputs if t == 4], [5, 5, 6])
        self.fx.inputs.clear()
        calls = []
        with self.assertRaises(InputAborted) as cm:
            self.be.scroll(50, 50, 0, -3, abort=lambda: "stop" if calls.append(1) or len(calls) > 1 else None)
        self.assertEqual(cm.exception.done, 1)
        self.assertEqual([d for t, d, _, _ in self.fx.inputs if t == 4], [4])

    def test_press_keys(self):
        self.be.press_keys([["ctrl", "s"], ["plus"], ["f12"], ["enter"]])
        downs = [d for t, d, _, _ in self.fx.inputs if t == 2]
        self.assertEqual(downs, [37, 39, 21, 96, 36])
        self.assertEqual(self.fx.down, set())
        with self.assertRaises(K.KeySpecError):
            self.be.press_keys([["ctrl"], ["nosuchkey"]])
        self.assertEqual(len([1 for t, *_ in self.fx.inputs if t == 2]), 5)  # nothing sent for the bad call

    def test_press_key_missing_from_map_uses_a_spare_and_restores_it(self):
        self.be.press_keys([["volumeup"]])
        kc = [d for t, d, _, _ in self.fx.inputs if t == 2][0]
        self.assertGreaterEqual(kc, 248)
        self.assertEqual(self.fx.keymap[kc], [0, 0])  # restored
        self.assertEqual(self.fx.mapping_changes, 2)

    def test_press_keys_abort(self):
        with self.assertRaises(InputAborted) as cm:
            self.be.press_keys([["a"], ["b"]], abort=lambda: "stop")
        self.assertEqual(cm.exception.done, 0)

    def test_type_text(self):
        self.be.type_text("Hello, World! 1+1=2\r\nnext\tline")
        self.assertEqual(self.fx.typed, "Hello, World! 1+1=2\nnext\tline")
        self.assertEqual(self.fx.down, set())

    def test_type_unicode_through_spares(self):
        self.be.type_text("café ✓ €€ Привет \U0001F600")
        self.assertEqual(self.fx.typed, "café ✓ €€ Привет \U0001F600")
        self.assertTrue(all(self.fx.keymap[kc] == [0, 0] for kc in range(201, 256)))

    def test_type_text_abort_and_validation(self):
        seen = []

        def abort():
            seen.append(1)
            return "human typed" if len(seen) == 2 else None
        text = "a" * 30
        with self.assertRaises(InputAborted) as cm:
            self.be.type_text(text, abort=abort)
        self.assertEqual(cm.exception.done, K.TEXT_CHUNK)
        self.assertEqual(self.fx.typed, "a" * K.TEXT_CHUNK)
        with self.assertRaises(K.KeySpecError):
            self.be.type_text("bell\x07")

    def test_list_windows_with_wm(self):
        wins = self.be.list_windows()
        self.assertEqual([w["title"] for w in wins], ["Terminal", "notes.txt - gedit"])
        t, g = wins
        self.assertEqual((t["process"], t["pid"], t["class"], t["foreground"]), ("xterm", 4343, "XTerm", True))
        self.assertEqual(t["rect"], [100, 60, 150, 90])
        self.assertEqual((g["foreground"], g["minimized"], g["handle"]), (False, False, self.gedit))
        self.assertEqual((t["active"], g["active"]), (True, False))  # RemoteBackend.foreground_info keys on it

    def test_minimized_window(self):
        hid = self.fx.add_window("Hidden", pid=1, rect=(5, 5, 50, 50), hidden=True)
        w = next(w for w in self.be.list_windows() if w["handle"] == hid)
        self.assertTrue(w["minimized"])
        info = self.be.focus_window(title="hidden")
        self.assertEqual((info["handle"], info["method"], info["minimized"], info["foreground"]),
                         (hid, "ewmh", False, True))

    def test_focus_window_ewmh(self):
        info = self.be.focus_window(process="gedit.exe")
        self.assertEqual((info["handle"], info["method"]), (self.gedit, "ewmh"))
        self.assertEqual(self.be.list_windows()[0]["handle"], self.gedit)
        self.assertEqual(self.be.foreground_info(), {"process": "gedit", "class": "Gedit",
                                                     "title": "notes.txt - gedit", "pid": 4242})
        self.assertEqual(self.be.foreground_class(), "Gedit")
        with self.assertRaises(BackendError):
            self.be.focus_window(title="no such window")

    def test_focus_prefers_exact_title(self):
        other = self.fx.add_window("Terminal 2", pid=1, rect=(0, 0, 10, 10))
        self.fx.activate(other)
        self.assertEqual(self.be.focus_window(title="terminal")["handle"], self.term)

    def test_focus_refused(self):
        self.fx.refuse_focus = True
        with mock.patch.object(XB, "FOCUS_WAIT", 0.05):
            with self.assertRaisesRegex(BackendError, "foreground"):
                self.be.focus_window(title="gedit")

    def test_window_info_at(self):
        self.assertEqual(self.be.window_info_at(150, 100)["title"], "Terminal")
        self.assertEqual(self.be.window_info_at(30, 40)["title"], "notes.txt - gedit")
        self.assertIsNone(self.be.window_info_at(310, 190))

    def test_no_window_manager(self):
        fx, be = make(width=200, height=100, wm=False)
        a = fx.add_window("plain A", rect=(0, 0, 50, 50), frame=False)
        b = fx.add_window("framed B", rect=(60, 30, 50, 50), frame=True)
        wins = be.list_windows()
        self.assertEqual([w["handle"] for w in wins], [b, a])  # topmost (last child of the root) first
        self.assertEqual(wins[0]["rect"], [60, 30, 50, 50])
        info = be.focus_window(title="plain A")
        self.assertEqual((info["method"], info["foreground"]), ("setinputfocus", True))
        self.assertEqual(fx.focus, a)
        be.close()

    def test_window_vanishing_while_listed(self):
        real = self.be._info

        def flaky(w, active):
            if w == self.gedit:
                raise P.XError(3, 0, w, 0, 14)
            return real(w, active)
        with mock.patch.object(self.be, "_info", flaky):
            self.assertEqual([w["title"] for w in self.be.list_windows()], ["Terminal"])

    def test_reconnect_after_connection_loss(self):
        self.be._conn.close()
        self.assertEqual(self.be.cursor_pos(), (0, 0))  # reopened
        self.be._conn.sock.close()
        with self.assertRaisesRegex(BackendError, "X11"):
            self.be.cursor_pos()
        self.assertEqual(self.be.cursor_pos(), (0, 0))

    def test_no_xtest(self):
        orig = FakeX._handle

        def no_ext(self_, op, d1, rest):
            if op == 98:
                return self_._reply(0, struct.pack("<BBBB", 0, 0, 0, 0))
            return orig(self_, op, d1, rest)
        with mock.patch.object(FakeX, "_handle", no_ext):
            with self.assertRaisesRegex(BackendError, "XTEST"):
                make(FakeX())

    def test_unreachable_display(self):
        with self.assertRaisesRegex(BackendError, "X11"):
            X11Backend(display="definitely-not-a-display")


# --- a hostile or broken X server ---------------------------------------------------------------------------------

def hostile_connection(script):
    """A Connection to a server that does the connection setup and then runs ``script(sock)`` in a thread."""
    a, b = socket.socketpair()

    def run():
        try:
            FakeX._recv(b, 12)  # setup request without authorization
            b.sendall(FakeX().setup_reply())
            script(b)
        except OSError:
            pass
        finally:
            b.close()
    threading.Thread(target=run, daemon=True).start()
    return Connection(a)


def event(seq=0):
    return struct.pack("<BxH28x", 34, seq)


class HostileServerTest(unittest.TestCase):
    def test_reply_larger_than_max_reply_is_refused_without_reading_it(self):
        def script(sock):
            FakeX._recv(sock, 4)
            sock.sendall(struct.pack("<BBHI24x", 1, 0, 1, P.MAX_REPLY // 4 + 1))
            time.sleep(2)
        c = hostile_connection(script)
        with self.assertRaisesRegex(P.XProtocolError, "too large"):
            c.request(P.get_input_focus())
        self.assertTrue(c.closed)

    def test_big_reply_is_read_whole(self):
        n = 3 * (1 << 20)

        def script(sock):
            FakeX._recv(sock, 4)
            sock.sendall(struct.pack("<BBHI24x", 1, 0, 1, n // 4) + b"\x07" * n)
        c = hostile_connection(script)
        r = c.request(P.get_input_focus(), max_reply=4 << 20)  # a request that expects a big reply raises its own cap
        self.assertEqual((len(r), r[32], r[-1]), (32 + n, 7, 7))

    def test_inverted_or_out_of_range_keycodes(self):
        for lo, hi in ((50, 10), (7, 255), (0, 20)):
            with mock.patch.object(fakex, "MIN_KC", lo), mock.patch.object(fakex, "MAX_KC", hi):
                with self.assertRaisesRegex(P.XProtocolError, "keycode range"):
                    fakex.connect_pair(FakeX())
                with self.assertRaisesRegex(BackendError, "X11"):
                    make(FakeX())

    def test_parse_setup_validates_keycodes(self):
        head, body = SETUP_REPLY_HEAD, bytearray(SETUP_REPLY_BODY)
        P.parse_setup(head, bytes(body))
        body[26], body[27] = 50, 10  # min_keycode, max_keycode
        with self.assertRaisesRegex(P.XProtocolError, "keycode range"):
            P.parse_setup(head, bytes(body))

    def test_malformed_data_that_a_parser_misses_is_a_backend_error(self):
        fx, be = make(FakeX())
        self.addCleanup(be.close)
        with mock.patch.object(P, "parse_query_pointer", side_effect=struct.error("short")):
            with self.assertRaisesRegex(BackendError, "malformed"):
                be.cursor_pos()
        with mock.patch.object(P, "parse_query_pointer", side_effect=IndexError("x")):
            with self.assertRaisesRegex(BackendError, "malformed"):
                be.cursor_pos()
        self.assertEqual(be.cursor_pos(), (0, 0))  # reconnected
        with mock.patch.object(XB.X11Backend, "_load_keymap", side_effect=struct.error("bad")):
            with self.assertRaisesRegex(BackendError, "malformed"):
                X11Backend(connect=lambda: fakex.connect_pair(fx), sleep=lambda s: None)

    def test_event_flood_hits_the_skip_cap(self):
        def script(sock):
            FakeX._recv(sock, 4)
            while True:
                sock.sendall(event() * 100)
        c = hostile_connection(script)
        with mock.patch.object(conn_mod, "MAX_SKIPPED", 50):
            with self.assertRaisesRegex(P.XProtocolError, "too many"):
                c.request(P.get_input_focus())
        self.assertTrue(c.closed)

    def test_event_flood_hits_the_deadline(self):
        def script(sock):
            FakeX._recv(sock, 4)
            while True:
                sock.sendall(event())
                time.sleep(0.02)
        c = hostile_connection(script)
        c.deadline = 0.3  # the deadline is per connection (set from REQUEST_DEADLINE when it is made)
        with mock.patch.object(conn_mod, "MAX_SKIPPED", 10 ** 9):
            t = time.monotonic()
            with self.assertRaisesRegex(P.XProtocolError, "too long"):
                c.request(P.get_input_focus())
        self.assertLess(time.monotonic() - t, 3)
        self.assertTrue(c.closed)

    def test_slow_drip_hits_the_deadline_although_every_recv_succeeds(self):
        def script(sock):
            FakeX._recv(sock, 4)
            for byte in struct.pack("<BBHI24x", 1, 0, 1, 0) * 2:
                sock.sendall(bytes([byte]))
                time.sleep(0.1)
        c = hostile_connection(script)
        c.deadline = 0.5
        t = time.monotonic()
        with self.assertRaisesRegex(P.XProtocolError, "too long"):
            c.request(P.get_input_focus())
        self.assertLess(time.monotonic() - t, 3)

    def test_oversized_and_non_utf8_titles(self):
        fx, be = make(FakeX())
        self.addCleanup(be.close)
        big = fx.add_window("x" * (1 << 20), pid=4242)
        bad = fx.add_window("placeholder", pid=4343)
        fx.set_prop(bad, "_NET_WM_NAME", "UTF8_STRING", 8, b"caf\xe9 \xff\xfe\xc3(")
        fx.set_prop(bad, "WM_NAME", "STRING", 8, b"\xff\xfe")
        titles = {w["handle"]: w["title"] for w in be.list_windows()}
        self.assertLessEqual(len(titles[big]), 64 * 1024)  # only what was asked for is taken
        self.assertIn("caf", titles[bad])
        self.assertIn("�", titles[bad])

    def test_property_reply_that_claims_more_than_it_carries(self):
        r = h("01 08 0000 02000000 1f000000 00000000 ff000000") + bytes(12) + b"abc"
        with self.assertRaisesRegex(P.XProtocolError, "truncated"):
            P.parse_get_property(r)


@contextlib.contextmanager
def _both(a, b):
    with a, b:
        yield


class SpareRestoreTest(unittest.TestCase):
    def setUp(self):
        self.fx, self.be = make(FakeX())
        self.addCleanup(self.be.close)

    def assert_clean(self):
        self.assertTrue(all(self.fx.keymap[kc] == [0, 0] for kc in range(201, 256)))
        self.assertEqual(self.fx.down, set())
        self.assertEqual(self.be._remapped, {})

    def fail_first_sync_after_a_bind(self):
        """Connection.sync raises (a server error) on the first call after a spare has been bound."""
        real_bind, real_sync = XB.X11Backend._bind_spare, Connection.sync
        bound = [False]

        def bind(self_, ks):
            kc = real_bind(self_, ks)
            bound[0] = True
            return kc

        def sync(c):
            if bound[0]:
                bound[0] = False
                raise P.XError(1, 0, 0, 0, 0)
            return real_sync(c)
        return _both(mock.patch.object(XB.X11Backend, "_bind_spare", bind),
                                                          mock.patch.object(Connection, "sync", sync))

    def test_type_text_restores_when_sync_raises(self):
        with self.fail_first_sync_after_a_bind():
            with self.assertRaises(BackendError):
                self.be.type_text("é")
        self.assert_clean()

    def test_press_keys_restores_when_sync_raises(self):
        with self.fail_first_sync_after_a_bind():
            with self.assertRaises(BackendError):
                self.be.press_keys([["volumeup"]])
        self.assert_clean()

    def test_click_restores_when_sync_raises(self):
        with self.fail_first_sync_after_a_bind():
            with self.assertRaises(BackendError):
                self.be.click(5, 5, modifiers=["volumeup"])
        self.assert_clean()

    def test_click_restores_when_a_later_modifier_bind_fails(self):
        real = XB.X11Backend._bind_spare
        calls = []

        def bind(self_, ks):
            calls.append(ks)
            if len(calls) == 2:
                raise BackendError("X11: no free keycode")
            return real(self_, ks)
        with mock.patch.object(XB.X11Backend, "_bind_spare", bind):
            with self.assertRaisesRegex(BackendError, "no free keycode"):
                self.be.click(5, 5, modifiers=["volumeup", "volumedown"])
        self.assert_clean()
        self.assertEqual([t for t, *_ in self.fx.inputs if t in (4, 5)], [])  # no button event

    def test_a_failing_restore_does_not_mask_the_original_error(self):
        with mock.patch.object(XB.X11Backend, "_restore_spares", side_effect=P.XProtocolError("restore broke")):
            with self.assertRaises(InputAborted), self.assertLogs(XB.log, "WARNING"):
                self.be.type_text("é" * 40, abort=lambda: "human typed" if self.fx.mapping_changes else None)

    def test_spares_survive_a_reconnect_and_are_restored_on_the_new_connection(self):
        self.be.press_keys([["volumeup"]])  # binds and restores: nothing left over
        self.assert_clean()
        kc = 250
        self.be._remapped[kc] = 0x1000041  # as if a restore had failed because the connection was lost
        self.fx.keymap[kc] = [0x1000041, 0x1000041]
        self.be._conn.close()
        self.be.cursor_pos()  # reconnects
        self.assertEqual(self.fx.keymap[kc], [0, 0])
        self.assert_clean()

    def test_more_unmapped_keys_than_spares_are_refused_not_recycled(self):
        names = ["volumeup", "volumedown", "pause", "insert", "printscreen", "scrolllock", "numlock", "menu", "f13",
                 "f14"]
        distinct = {KS.key_keysym(n) for n in names}
        self.assertGreater(len(distinct - set(self.be._sym)), 8)
        with self.assertRaisesRegex(BackendError, "free keycodes"):
            self.be.press_keys([names])
        self.assertEqual([t for t, *_ in self.fx.inputs if t == 2], [])
        self.assertEqual(self.fx.mapping_changes, 0)

    def test_recycling_never_takes_a_held_keycode(self):
        be = self.be
        be._load_keymap()
        spare = list(be._spare)
        for i, kc in enumerate(spare):
            be._remapped[kc] = 0x1000100 + i
        be._pinned = {spare[0], spare[1]}
        self.assertEqual(be._bind_spare(0x1000999), spare[2])
        be._pinned = set(spare)
        with self.assertRaisesRegex(BackendError, "not enough free keycodes"):
            be._bind_spare(0x1000998)
        be._pinned = set()
        be._restore_spares()


# --- parity with the Backend interface and the fake backend ---------------------------------------------------------

class ParityTest(unittest.TestCase):
    def test_implements_every_abstract_method_with_the_same_signature(self):
        abstract = {n for n, v in vars(Backend).items() if getattr(v, "__isabstractmethod__", False)}
        self.assertFalse(X11Backend.__abstractmethods__)
        for name in sorted(abstract | {"foreground_class", "foreground_info", "window_info_at", "close"}):
            want = inspect.signature(getattr(Backend, name))
            got = inspect.signature(getattr(X11Backend, name))
            fake = inspect.signature(getattr(FakeBackend, name))
            self.assertEqual(list(got.parameters), list(want.parameters), name)
            self.assertEqual([p.default for p in got.parameters.values()],
                             [p.default for p in want.parameters.values()], name)
            self.assertEqual(list(got.parameters), list(fake.parameters), name)

    def test_ui_elements_not_supported(self):
        _, be = make()
        with self.assertRaises(BackendError):
            be.ui_elements({})
        with self.assertRaises(BackendError):
            be.element_at_point_matches([1], 0, 0, element_id="x")
        be.close()

    def backends(self):
        fx = FakeX(width=640, height=360)
        fx.add_window("Untitled - Notepad", pid=4242, rect=(20, 20, 300, 200))
        _, x11 = make(fx, procs={4242: "notepad.exe"})
        return [("fake", FakeBackend()), ("x11", x11)]

    def test_same_behaviour(self):
        for label, be in self.backends():
            with self.subTest(backend=label):
                mons = be.monitors()
                self.assertEqual(mons[0].index, 1)
                self.assertTrue(mons[0].primary)
                r = mons[0].rect
                cap = be.capture(r, r.w // 4, r.h // 4)
                w, hh, _ = decode(cap.png)
                self.assertEqual((w, hh), (r.w // 4, r.h // 4))
                self.assertIsInstance(cap.blank, bool)
                cx, cy = r.x + r.w // 2, r.y + r.h // 2
                be.move(cx, cy)
                self.assertEqual(be.cursor_pos(), (cx, cy))
                with self.assertRaises(BackendError):
                    be.move(r.right + 5000, 0)
                with self.assertRaises(BackendError):
                    be.click(r.right + 5000, 0)
                be.click(cx, cy, "left", 2, ["ctrl"])
                be.drag(cx, cy, cx + 5, cy + 5)
                be.scroll(cx, cy, 0, 2)
                be.press_keys([["ctrl", "a"], ["delete"]])
                be.type_text("hello")
                with self.assertRaises(K.KeySpecError):
                    be.type_text("\x01")
                with self.assertRaises(K.KeySpecError):
                    be.press_keys([["nosuchkey"]])
                calls = []
                with self.assertRaises(InputAborted) as cm:
                    be.type_text("x" * 45, abort=lambda: "stop" if calls.append(1) or len(calls) == 2 else None)
                self.assertEqual((cm.exception.done, cm.exception.total, cm.exception.unit),
                                 (K.TEXT_CHUNK, 45, "characters"))
                wins = be.list_windows()
                self.assertTrue(wins)
                for win in wins:
                    for key, typ in (("title", str), ("process", str), ("pid", int), ("rect", list),
                                     ("minimized", bool), ("foreground", bool), ("handle", int)):
                        self.assertIsInstance(win[key], typ, (label, key))
                    self.assertEqual(len(win["rect"]), 4)
                got = be.focus_window(title="notepad")
                self.assertEqual(got["title"], "Untitled - Notepad")
                self.assertEqual(be.focus_window(process="notepad")["title"], "Untitled - Notepad")
                with self.assertRaises(BackendError):
                    be.focus_window(title="no such window anywhere")
                be.close()


# --- the guest agent on top of the X11 backend ----------------------------------------------------------------------

class GuestOverX11Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from claude_arms.guest import server as G
        logging.getLogger("claude_arms.guest").setLevel(logging.CRITICAL)
        cls.G = G
        cls.fx, cls.be = make(width=320, height=200)
        cls.fx.add_window("xterm", pid=4343, rect=(10, 10, 100, 100))
        cls.token = secrets.token_urlsafe(32)
        cls.server = G.make_server(cls.be, cls.token, "127.0.0.1", 0)
        cls.thread = G.serve_in_thread(cls.server)
        cls.host, cls.port = cls.server.server_address[:2]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.be.close()

    def req(self, method, path, body=None):
        from tests.helpers import http_req
        return http_req(self.host, self.port, method, path, token=self.token, body=body)

    def test_info_capture_type_windows(self):
        st, info = self.req("GET", "/v1/info")
        self.assertEqual((st, info["backend"], info["monitors"][0]["rect"]), (200, "x11", [0, 0, 320, 200]))
        st, cap = self.req("POST", "/v1/capture", {"src": [0, 0, 320, 200], "width": 160, "height": 100})
        self.assertEqual(st, 200)
        import base64
        self.assertEqual(decode(base64.b64decode(cap["png"]))[:2], (160, 100))
        st, _ = self.req("POST", "/v1/type", {"text": "ok"})
        self.assertEqual(st, 200)
        self.assertTrue(self.fx.typed.endswith("ok"))
        st, wins = self.req("GET", "/v1/windows")
        self.assertEqual((st, wins["windows"][0]["process"]), (200, "xterm"))
        st, err = self.req("POST", "/v1/click", {"x": 5000, "y": 1})
        self.assertEqual(st, 409)
        st, err = self.req("POST", "/v1/elements", {"query": {}})
        self.assertIn(st, (400, 409))

    def test_os_shutdown_never_off_windows_sandbox(self):
        g = self.G.Guest(self.be, self.token, allow_os_shutdown=True)
        with mock.patch.object(self.G.subprocess, "Popen") as popen, mock.patch.object(self.G.time, "sleep"):
            g.shutdown_soon(True)
        popen.assert_not_called()


class GuestMainTest(unittest.TestCase):
    def test_x11_flag_rules(self):
        from claude_arms.guest import __main__ as GM
        with mock.patch("sys.stderr"):
            self.assertEqual(GM.main(["--fake", "--x11", "--bind", "127.0.0.1"]), 2)
            with mock.patch.object(GM.sys, "platform", "linux"):
                self.assertEqual(GM.main(["--bind", "127.0.0.1"]), 2)  # no silent default off Windows

    def test_x11_flag_selects_the_backend(self):
        from claude_arms.guest import __main__ as GM
        with mock.patch("claude_arms.backends.x11.X11Backend", side_effect=BackendError("X11: no display")) as cls, \
                mock.patch.object(GM, "in_container", return_value=True), \
                mock.patch("sys.stderr"), mock.patch.object(GM, "_setup_logging"):
            self.assertEqual(GM.main(["--x11", "--bind", "127.0.0.1", "--port", "0"]), 2)
        cls.assert_called_once_with()


def _hostile_pair(handler):
    """A Connection-side socket whose peer runs ``handler(sock)`` in a thread (a hostile X server)."""
    import threading
    a, b = socket.socketpair()

    def run():
        try:
            handler(b)
        except OSError:
            pass
        finally:
            b.close()
    threading.Thread(target=run, daemon=True).start()
    return a


def _setup_with(min_kc, max_kc):
    body = bytearray(FakeX().setup_reply())
    body[8 + 26] = min_kc
    body[8 + 27] = max_kc
    return bytes(body)


def _good_setup(sock):
    sock.recv(1 << 12)
    sock.sendall(FakeX().setup_reply())


class HostileServerKeycodeTest(unittest.TestCase):
    def test_bad_keycode_ranges_are_refused(self):
        for lo, hi in ((0, 255), (7, 255), (8, 7), (200, 100), (8, 0)):
            a = _hostile_pair(lambda s, lo=lo, hi=hi: (s.recv(1 << 12), s.sendall(_setup_with(lo, hi))))
            with self.assertRaises(P.XProtocolError, msg=(lo, hi)):
                Connection(a)
        a = _hostile_pair(lambda s: (s.recv(1 << 12), s.sendall(_setup_with(8, 255))))
        Connection(a).close()  # the full legal range is fine

    def test_backend_start_fails_cleanly_on_bad_keycodes(self):
        def connect():
            return Connection(_hostile_pair(lambda s: (s.recv(1 << 12), s.sendall(_setup_with(0, 255)))))
        with self.assertRaises(BackendError):
            X11Backend(connect=connect)

    def test_truncated_setup_reply(self):
        data = FakeX().setup_reply()
        a = _hostile_pair(lambda s: (s.recv(1 << 12), s.sendall(data[:len(data) // 2])))
        with self.assertRaises(P.XProtocolError):
            Connection(a)

    def _conn(self, then):
        def handler(s):
            _good_setup(s)
            s.recv(1 << 12)  # the first request
            then(s)
        return Connection(_hostile_pair(handler))

    def test_oversized_reply_length_is_refused_before_reading(self):
        head = struct.pack("<BBHI", 1, 0, 1, 0x3FFFFFFF) + b"\x00" * 24
        c = self._conn(lambda s: s.sendall(head))
        with self.assertRaises(P.XProtocolError):
            c.request(P.get_input_focus(), P.SMALL_REPLY)
        self.assertTrue(c.closed)

    def test_per_request_reply_caps(self):
        # a 4 KiB reply is fine by default but over the small fixed cap of GetInputFocus-like requests
        head = struct.pack("<BBHI", 1, 0, 1, 1024) + b"\x00" * 24 + b"\x00" * 4096
        c = self._conn(lambda s: s.sendall(head))
        with self.assertRaises(P.XProtocolError):
            c.request(P.get_input_focus(), P.SMALL_REPLY)
        self.assertEqual(P.image_reply_cap(10, 10), 10 * 44 + 64)
        self.assertLess(P.image_reply_cap(1280, 20), 1 << 20)

    def test_truncated_reply(self):
        head = struct.pack("<BBHI", 1, 0, 1, 4) + b"\x00" * 24 + b"\x00" * 4
        c = self._conn(lambda s: s.sendall(head))  # promises 16 bytes, closes after 4
        with self.assertRaises(P.XProtocolError):
            c.request(P.get_input_focus())
        self.assertTrue(c.closed)

    def test_event_flood_without_the_reply_hits_the_deadline(self):
        import time

        def flood(s):
            ev = struct.pack("<B31x", 34)  # MappingNotify-like event, never the awaited reply
            end = time.monotonic() + 5
            while time.monotonic() < end:
                s.sendall(ev * 64)
        c = self._conn(flood)
        c.deadline = 0.3
        t = time.monotonic()
        with self.assertRaises(P.XProtocolError):
            c.request(P.get_input_focus(), P.SMALL_REPLY)
        self.assertLess(time.monotonic() - t, 3)
        self.assertTrue(c.closed)  # dropped: the backend reconnects on its next call and releases g.lock

    def test_backend_reconnects_after_a_dropped_connection(self):
        fake = FakeX()
        conns = []

        def connect():
            c = connect_pair_local(fake)
            conns.append(c)
            return c
        b = X11Backend(connect=connect)
        conns[0].close()
        b.pointer_position() if hasattr(b, "pointer_position") else b.capture(Rect(0, 0, 10, 10), 10, 10)
        self.assertEqual(len(conns), 2)


def connect_pair_local(fake):
    return fakex.connect_pair(fake)


class ContainerGuardTest(unittest.TestCase):
    def test_in_container_hints(self):
        from claude_arms.guest.__main__ import in_container
        def no(p):
            return False
        self.assertTrue(in_container(exists=lambda p: p == "/.dockerenv", env={}))
        self.assertTrue(in_container(exists=lambda p: p == "/run/.containerenv", env={}))
        self.assertTrue(in_container(exists=no, env={"container": "podman"}))
        self.assertTrue(in_container(exists=no, read=lambda p: "0::/docker/abc\n", env={}))
        self.assertTrue(in_container(exists=no, read=lambda p: "0::/kubepods/x\n", env={}))
        self.assertFalse(in_container(exists=no, read=lambda p: "0::/user.slice/session-2.scope\n", env={}))

        def wsl(p):
            return "Linux version 5.15 microsoft-standard-WSL2" if p == "/proc/version" else "0::/"
        self.assertFalse(in_container(exists=no, read=wsl, env={"container": "wslg"}))
        self.assertTrue(in_container(exists=lambda p: p == "/.dockerenv", read=wsl, env={"container": "wslg"}))

        def boom(p):
            raise OSError
        self.assertFalse(in_container(exists=no, read=boom, env={}))

    def test_x11_refused_outside_a_container_unless_overridden(self):
        from claude_arms.guest import __main__ as GM
        err = mock.MagicMock()
        with mock.patch.object(GM, "in_container", return_value=False), mock.patch("sys.stderr", err):
            self.assertEqual(GM.main(["--x11", "--bind", "127.0.0.1"]), 2)
        self.assertIn("outside a container", "".join(c.args[0] for c in err.write.call_args_list))
        with mock.patch.object(GM, "in_container", return_value=False),                 mock.patch("claude_arms.backends.x11.X11Backend", side_effect=BackendError("X11: no display")),                 mock.patch("sys.stderr"), mock.patch.object(GM, "_setup_logging"):
            # the override passes the guard (and then fails later, on the missing display)
            self.assertEqual(GM.main(["--x11", "--x11-allow-real-display", "--bind", "127.0.0.1", "--port", "0"]), 2)


if __name__ == "__main__":
    unittest.main()
