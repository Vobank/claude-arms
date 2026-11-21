import random
import unittest

from claude_arms.geometry import (GeometryError, Monitor, Rect, View, full_view, monitor_rect, order_monitors,
                                  scaled_size, zoom_view)

# A 4K primary at 150% (physical pixels, the process is DPI aware) and a 1080p monitor
# to its left at negative coordinates, plus one above.
MONS = order_monitors([
    (Rect(-1920, 200, 1920, 1080), False, 96),
    (Rect(0, 0, 3840, 2160), True, 144),
    (Rect(313, -1080, 1920, 1080), False, 96),
])


class GeometryTest(unittest.TestCase):
    def test_monitor_order_primary_first(self):
        self.assertEqual(MONS[0].rect, Rect(0, 0, 3840, 2160))
        self.assertTrue(MONS[0].primary)
        self.assertEqual([m.index for m in MONS], [1, 2, 3])
        self.assertEqual(MONS[1].rect.x, -1920)  # then left-to-right

    def test_scaled_size(self):
        self.assertEqual(scaled_size(3840, 2160, 1280), (1280, 720))
        self.assertEqual(scaled_size(2560, 1440, 1280), (1280, 720))
        self.assertEqual(scaled_size(1080, 1920, 1280), (720, 1280))  # portrait
        self.assertEqual(scaled_size(800, 600, 1280), (800, 600))     # never upscale
        with self.assertRaises(GeometryError):
            scaled_size(0, 10, 1280)

    def test_scaled_display_mapping(self):
        v = full_view(MONS, 1, 1280)
        self.assertEqual((v.width, v.height), (1280, 720))
        self.assertAlmostEqual(v.scale, 1 / 3)
        self.assertEqual(v.to_physical(640, 360), (1921, 1081))  # centre of the 3x3 block
        self.assertEqual(v.to_physical(0, 0), (1, 1))
        self.assertEqual(v.to_physical(1279, 719), (3838, 2158))
        self.assertEqual(v.to_physical(1279.99, 719.99), (3839, 2159))  # clamped inside
        for x, y in ((-1, 0), (0, -0.5), (1280, 0), (0, 720)):
            with self.assertRaises(GeometryError):
                v.to_physical(x, y)

    def test_negative_monitor(self):
        v = full_view(MONS, 2, 1280)
        self.assertEqual(v.src, Rect(-1920, 200, 1920, 1080))
        self.assertEqual((v.width, v.height), (1280, 720))
        self.assertEqual(v.to_physical(640, 360), (-960, 740))
        above = full_view(MONS, 3, 1280)
        px, py = above.to_physical(0, 0)
        self.assertTrue(above.src.contains(px, py) and py < 0)

    def test_all_monitors(self):
        v = full_view(MONS, 0, 1280)
        self.assertEqual(v.src, Rect(-1920, -1080, 5760, 3240))
        self.assertEqual(max(v.width, v.height), 1280)
        with self.assertRaises(GeometryError):
            monitor_rect(MONS, 7)

    def test_roundtrip_within_one_scaled_pixel(self):
        rnd = random.Random(7)
        for idx in (0, 1, 2, 3):
            v = full_view(MONS, idx, 1280)
            for _ in range(300):
                x, y = rnd.uniform(0, v.width - 0.01), rnd.uniform(0, v.height - 0.01)
                px, py = v.to_physical(x, y)
                self.assertTrue(v.src.contains(px, py))
                ix, iy = v.to_image(px, py)
                self.assertLessEqual(abs(ix - x), 1.0)
                self.assertLessEqual(abs(iy - y), 1.0)

    def test_zoom_region(self):
        base = full_view(MONS, 1, 1280)
        z = zoom_view(base, Rect(100, 100, 200, 100), 1280)
        self.assertEqual(z.src, Rect(300, 300, 600, 300))
        self.assertEqual((z.width, z.height), (600, 300))  # native resolution, sharper
        self.assertEqual(z.to_physical(0, 0), (300, 300))
        self.assertEqual(z.to_physical(599, 299), (899, 599))
        # zoom of a zoom keeps working in the latest screenshot's space
        zz = zoom_view(z, Rect(0, 0, 60, 30), 1280)
        self.assertEqual(zz.src, Rect(300, 300, 60, 30))
        # a region that sticks out is clipped; one fully outside is an error
        clipped = zoom_view(base, Rect(1200, 700, 500, 500), 1280)
        self.assertEqual(clipped.src.right, 3840)
        with self.assertRaises(GeometryError):
            zoom_view(base, Rect(2000, 0, 10, 10), 1280)
        with self.assertRaises(GeometryError):
            zoom_view(base, Rect(0, 0, 0, 10), 1280)

    def test_rect_to_image(self):
        v = full_view(MONS, 1, 1280)
        self.assertEqual(v.rect_to_image(Rect(300, 300, 600, 300)), [100, 100, 200, 100])
        self.assertIsNone(v.rect_to_image(Rect(-500, 0, 100, 100)))
        self.assertEqual(v.rect_to_image(Rect(-100, -100, 400, 400)), [0, 0, 100, 100])

    def test_rect_from_list(self):
        self.assertEqual(Rect.from_list([1, 2.4, 3.6, 4]), Rect(1, 2, 4, 4))
        with self.assertRaises(GeometryError):
            Rect.from_list([1, 2, 3])

    def test_monitor_dict_roundtrip(self):
        m = Monitor(2, Rect(-10, 5, 100, 50), False, 120)
        self.assertEqual(Monitor.from_dict(m.to_dict()), m)
        self.assertEqual(m.to_dict()["scale_percent"], 125)


if __name__ == "__main__":
    unittest.main()
