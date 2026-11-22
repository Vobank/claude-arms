import sys
import unittest

from claude_arms import keys as K


class KeysTest(unittest.TestCase):
    def test_parse_combo(self):
        self.assertEqual(K.parse_combo("ctrl+s"), ["ctrl", "s"])
        self.assertEqual(K.parse_combo("Ctrl+Shift+Esc"), ["ctrl", "shift", "esc"])
        self.assertEqual(K.parse_combo("control+return"), ["ctrl", "enter"])
        self.assertEqual(K.parse_combo("cmd+space"), ["win", "space"])
        self.assertEqual(K.parse_combo("ctrl++"), ["ctrl", "plus"])
        self.assertEqual(K.parse_combo("+"), ["plus"])
        self.assertEqual(K.parse_combo("alt+F4"), ["alt", "f4"])
        self.assertEqual(K.parse_combo("f24"), ["f24"])
        self.assertEqual(K.parse_combo("ctrl+/"), ["ctrl", "slash"])

    def test_parse_sequence(self):
        self.assertEqual(K.parse_keys("ctrl+a delete"), [["ctrl", "a"], ["delete"]])
        self.assertEqual(K.parse_keys("  tab   tab enter "), [["tab"], ["tab"], ["enter"]])

    def test_errors(self):
        for bad in ("", "   ", "ctrl+", "ctrl++shift", "hyper+x", "ctrl+ctrl", "f25", "ы"):
            with self.assertRaises(K.KeySpecError, msg=bad):
                K.parse_keys(bad)
        with self.assertRaises(K.KeySpecError):
            K.parse_keys(" ".join(["a"] * (K.MAX_COMBOS + 1)))
        with self.assertRaises(K.KeySpecError):
            K.parse_keys(None)  # type: ignore[arg-type]

    def test_combo_events_order(self):
        self.assertEqual(K.combo_events(["ctrl", "shift", "s"]),
                         [("ctrl", True), ("shift", True), ("s", True),
                          ("s", False), ("shift", False), ("ctrl", False)])

    def test_text_plan_unicode_and_newlines(self):
        plan = K.text_plan("Привет\r\nok\t\U0001F600\n")
        enter, tab = K.VK["enter"][0], K.VK["tab"][0]
        self.assertEqual(plan[:6], [("unicode", ord(c)) for c in "Привет"])
        self.assertEqual(plan[6], ("vk", enter))  # \r\n -> one Enter
        self.assertEqual(plan[7:9], [("unicode", ord("o")), ("unicode", ord("k"))])
        self.assertEqual(plan[9], ("vk", tab))
        self.assertEqual(plan[10:12], [("unicode", 0xD83D), ("unicode", 0xDE00)])  # surrogate pair
        self.assertEqual(plan[12], ("vk", enter))
        self.assertEqual(len(plan), 13)

    def test_text_plan_rejects_controls_and_huge(self):
        with self.assertRaises(K.KeySpecError):
            K.text_plan("a\x07b")
        with self.assertRaises(K.KeySpecError):
            K.text_plan("x" * (K.MAX_TEXT + 1))

    def test_vk_table_sane(self):
        self.assertEqual(K.VK["a"], (0x41, False))
        self.assertEqual(K.VK["0"], (0x30, False))
        self.assertEqual(K.VK["f1"], (0x70, False))
        self.assertEqual(K.VK["f24"], (0x87, False))
        self.assertTrue(K.VK["left"][1] and K.VK["delete"][1])  # extended keys
        for name, (vk, _) in K.VK.items():
            self.assertTrue(0 < vk < 256, name)



class TextChunksTest(unittest.TestCase):
    def test_round_trip_and_crlf_kept_together(self):
        from claude_arms import keys as KK
        for text in ("", "a", "x" * 45, "a" * 19 + "\r\n" + "b" * 30, "Привет 👋 " * 9):
            chunks = KK.text_chunks(text)
            self.assertEqual("".join(chunks), text)
            self.assertTrue(all(c and not c.startswith("\n") or not c for c in chunks))
            self.assertTrue(all(len(c) <= KK.TEXT_CHUNK + 1 for c in chunks))

    def test_enter_and_tab_start_a_new_piece(self):
        """The host re-reads the window (a file name box autocompleted to x.bat) before each Enter / tab."""
        from claude_arms import keys as KK
        self.assertEqual(KK.text_chunks("x\n"), ["x", "\n"])
        self.assertEqual(KK.text_chunks("ab\r\ncd\tef\n\ng"), ["ab", "\r\ncd", "\tef", "\n", "\ng"])
        self.assertEqual(KK.text_chunks("\nabc"), ["\nabc"])
        self.assertEqual(KK.text_chunks("a" * 19 + "\r\n"), ["a" * 19, "\r\n"])


if __name__ == "__main__":
    unittest.main()
