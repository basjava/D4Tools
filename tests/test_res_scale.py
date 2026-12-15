"""Resolution helpers for 1K / 2K / 4K overlay and control-window layout."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from res_scale import overlay_px


class ResScaleTests(unittest.TestCase):
    def test_overlay_px_tracks_720_1080_1440_2160(self):
        base = 10
        self.assertEqual(overlay_px(720, base, floor=8), 10)
        self.assertEqual(overlay_px(1080, base, floor=8), 15)
        self.assertEqual(overlay_px(1440, base, floor=8), 20)
        # 4K keeps growing past the old hard caps (~32) used around 1440p.
        self.assertEqual(overlay_px(2160, base, floor=8), 30)
        self.assertGreater(overlay_px(2160, 11.5, floor=11), 32)

    def test_overlay_px_respects_floor_and_ceil(self):
        self.assertEqual(overlay_px(400, 10, floor=8, ceil=12), 8)
        self.assertEqual(overlay_px(4000, 10, floor=8, ceil=12), 12)


if __name__ == "__main__":
    unittest.main()
