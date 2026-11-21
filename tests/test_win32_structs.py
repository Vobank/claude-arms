"""INPUT structure layout and event building - nothing is sent to the desktop."""

import ctypes
import sys
import unittest

if sys.platform == "win32":
    from claude_arms.backends.win32 import structs as S
    from claude_arms.geometry import Rect


@unittest.skipUnless(sys.platform == "win32", "Windows only")
class StructsTest(unittest.TestCase):
    def test_input_size_matches_win32(self):
        expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(S.INPUT), expected)
        self.assertEqual(ctypes.sizeof(S.MOUSEINPUT), 32 if expected == 40 else 24)

    def test_normalize_abs(self):
        vs = Rect(-1920, 0, 4480, 1440)
        x0, y0 = S.normalize_abs(-1920, 0, vs)
        self.assertEqual((x0 * 4480 // 65536, y0 * 1440 // 65536), (0, 0))
        x1, y1 = S.normalize_abs(2559, 1439, vs)
        self.assertEqual((x1 * 4480 // 65536, y1 * 1440 // 65536), (4479, 1439))
        self.assertTrue(0 <= x0 < x1 <= 65535 and 0 <= y0 < y1 <= 65535)
        nx, ny = S.normalize_abs(0, 720, vs)
        # Windows maps back with n * size / 65536; check that lands on the right pixel
        self.assertEqual(-1920 + nx * 4480 // 65536, 0)
        self.assertEqual(ny * 1440 // 65536, 720)
        for x in range(-1920, 2560, 37):
            n, _ = S.normalize_abs(x, 0, vs)
            self.assertEqual(-1920 + n * 4480 // 65536, x)

    def test_mouse_events(self):
        mv = S.mouse_move_abs(100, 200, Rect(0, 0, 2560, 1440))
        self.assertEqual(mv.type, S.INPUT_MOUSE)
        self.assertEqual(mv.mi.dwFlags, S.MOUSEEVENTF_MOVE | S.MOUSEEVENTF_ABSOLUTE | S.MOUSEEVENTF_VIRTUALDESK)
        self.assertEqual(mv.mi.dwExtraInfo, S.ARMS_EXTRA_INFO)
        self.assertEqual(S.mouse_button("right", True).mi.dwFlags, S.MOUSEEVENTF_RIGHTDOWN)
        self.assertEqual(S.mouse_button("left", False).mi.dwFlags, S.MOUSEEVENTF_LEFTUP)
        with self.assertRaises(ValueError):
            S.mouse_button("x1", True)
        down = S.mouse_wheel(-2)
        self.assertEqual(down.mi.dwFlags, S.MOUSEEVENTF_WHEEL)
        self.assertEqual(ctypes.c_int32(down.mi.mouseData).value, -240)
        self.assertEqual(S.mouse_wheel(1, horizontal=True).mi.dwFlags, S.MOUSEEVENTF_HWHEEL)

    def test_combo_inputs(self):
        ins = S.combo_inputs(["ctrl", "shift", "left"], scan_of=lambda vk: vk & 0x7F)
        self.assertEqual([i.ki.wVk for i in ins], [0x11, 0x10, 0x25, 0x25, 0x10, 0x11])
        ups = [bool(i.ki.dwFlags & S.KEYEVENTF_KEYUP) for i in ins]
        self.assertEqual(ups, [False, False, False, True, True, True])
        self.assertTrue(ins[2].ki.dwFlags & S.KEYEVENTF_EXTENDEDKEY)  # arrow keys are extended
        self.assertFalse(ins[0].ki.dwFlags & S.KEYEVENTF_EXTENDEDKEY)
        self.assertTrue(all(i.type == S.INPUT_KEYBOARD for i in ins))

    def test_unicode_text_inputs(self):
        batches = S.text_inputs("Я\U0001F600\n")
        flat = [i for b in batches for i in b]
        self.assertEqual(len(flat), 8)  # Я (2) + surrogate pair (4) + Enter (2)
        self.assertEqual(flat[0].ki.wScan, ord("Я"))
        self.assertEqual(flat[0].ki.dwFlags, S.KEYEVENTF_UNICODE)
        self.assertEqual(flat[1].ki.dwFlags, S.KEYEVENTF_UNICODE | S.KEYEVENTF_KEYUP)
        self.assertEqual([flat[2].ki.wScan, flat[4].ki.wScan], [0xD83D, 0xDE00])
        self.assertEqual(flat[0].ki.wVk, 0)
        self.assertEqual(flat[6].ki.wVk, 0x0D)
        self.assertFalse(flat[6].ki.dwFlags & S.KEYEVENTF_UNICODE)

    def test_batches_keep_surrogates_together(self):
        text = "a" * 19 + "\U0001F600" + "b" * 30
        for b in S.text_inputs(text):
            scans = [i.ki.wScan for i in b if i.ki.dwFlags & S.KEYEVENTF_UNICODE]
            if 0xD83D in scans:
                self.assertIn(0xDE00, scans)
            self.assertLessEqual(len(b), 44)


if __name__ == "__main__":
    unittest.main()
