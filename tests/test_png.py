import random
import struct
import unittest
import zlib

from claude_arms import png
from tests.pngreader import chunks, decode


class PNGTest(unittest.TestCase):
    def roundtrip(self, w, h, rgb):
        data = png.encode_rgb(rgb, w, h)
        dw, dh, rows = decode(data)
        self.assertEqual((dw, dh), (w, h))
        self.assertEqual(b"".join(rows), bytes(rgb))
        return data

    def test_random_pixels_roundtrip(self):
        rnd = random.Random(1234)
        for w, h in ((1, 1), (2, 3), (17, 9), (64, 33)):
            rgb = bytes(rnd.randrange(256) for _ in range(w * h * 3))
            self.roundtrip(w, h, rgb)

    def test_up_filter_wraps_bytes_correctly(self):
        # Rows whose byte differences cross 0/255 and the 0x80 boundary exercise the SWAR borrow fix.
        w, h = 6, 4
        rows = [bytes([0, 255, 128, 127, 1, 254] * 3), bytes([255, 0, 127, 128, 254, 1] * 3),
                bytes([128] * 18), bytes([0] * 18)]
        self.roundtrip(w, h, b"".join(rows))

    def test_structure_and_crc(self):
        data = png.solid_png(5, 4, (10, 20, 30))
        cs = chunks(data)  # verifies every CRC
        self.assertEqual([k for k, _ in cs], [b"IHDR", b"IDAT", b"IEND"])
        w, h, depth, ctype, comp, filt, inter = struct.unpack(">IIBBBBB", cs[0][1])
        self.assertEqual((w, h, depth, ctype, comp, filt, inter), (5, 4, 8, 2, 0, 0, 0))
        raw = zlib.decompress(cs[1][1])
        self.assertEqual(len(raw), 4 * (1 + 5 * 3))
        self.assertEqual(raw[0], 0)  # first row: filter None
        self.assertTrue(all(raw[i * 16] == 2 for i in range(1, 4)))  # others: Up

    def test_bgra_conversion(self):
        bgra = bytes([1, 2, 3, 255, 4, 5, 6, 0])
        self.assertEqual(bytes(png.bgra_to_rgb(bgra, 2, 1)), bytes([3, 2, 1, 6, 5, 4]))
        _, _, rows = decode(png.encode_bgra(bgra, 2, 1))
        self.assertEqual(rows[0], bytes([3, 2, 1, 6, 5, 4]))

    def test_bad_sizes(self):
        with self.assertRaises(ValueError):
            png.encode_rgb(b"\x00" * 5, 2, 1)
        with self.assertRaises(ValueError):
            png.encode_rgb(b"", 0, 0)
        with self.assertRaises(ValueError):
            png.bgra_to_rgb(b"\x00" * 3, 1, 1)


if __name__ == "__main__":
    unittest.main()
