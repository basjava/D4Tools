import importlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

for _mod in ("cv2", "numpy"):
    if _mod in sys.modules and not hasattr(sys.modules[_mod], "__file__"):
        del sys.modules[_mod]

import numpy as np

import vendor_inspector

if hasattr(vendor_inspector, "cv2") and not hasattr(vendor_inspector.cv2, "resize"):
    importlib.reload(vendor_inspector)


class VendorInspectorTests(unittest.TestCase):
    def test_vendor_list_bounds_scale_with_resolution(self):
        x0, y0, x1, y1 = vendor_inspector.vendor_list_bounds(1920, 1080)
        self.assertEqual((x0, y0), (19, 108))
        self.assertLess(x1, 1920)
        self.assertLess(y1, 1080)
        self.assertGreater(x1 - x0, 100)
        self.assertGreater(y1 - y0, 400)

    def test_vendor_panel_open_detects_dark_left_column(self):
        frame = np.full((720, 1280, 4), (120, 140, 160, 255), dtype=np.uint8)
        x0, y0, x1, y1 = vendor_inspector.vendor_list_bounds(1280, 720)
        frame[y0:y1, x0:x1, :3] = (18, 16, 16)
        frame[round(720 * 0.04):round(720 * 0.10), x0:x1, :3] = (22, 20, 20)
        self.assertTrue(vendor_inspector.vendor_panel_open(frame))

        outdoor = np.full((720, 1280, 4), (110, 130, 150, 255), dtype=np.uint8)
        self.assertFalse(vendor_inspector.vendor_panel_open(outdoor))

    def test_vendor_session_records_keep_and_clears_on_close(self):
        session = vendor_inspector.VendorSession(limit=3)
        self.assertFalse(session.observe(False))
        self.assertFalse(session.observe(True))
        self.assertTrue(session.observe(True))

        self.assertTrue(session.record({"verdict": "keep", "badge": "3/3", "short": "KEEP", "color": "#76e86b"}, title="风暴手套"))
        self.assertTrue(session.record({"verdict": "maybe", "badge": "2/3", "short": "MAYBE", "color": "#ffd24d"}, title="护符"))
        self.assertFalse(session.record({"verdict": "junk", "badge": "JUNK"}, title="垃圾"))
        self.assertFalse(session.record({"verdict": "keep", "badge": "3/3"}, title="风暴手套"))
        self.assertEqual(len(session.hits), 2)

        mark = session.marker(1280, 720, english=False)
        self.assertIsNotNone(mark)
        self.assertEqual(mark[3][0], "vendor_hits")
        self.assertEqual(mark[3][1], "商人命中")
        self.assertEqual(len(mark[3][2]), 2)

        session.observe(False)
        self.assertFalse(session.observe(False))
        self.assertEqual(session.hits, [])
        self.assertIsNone(session.marker(1280, 720))


if __name__ == "__main__":
    unittest.main()
