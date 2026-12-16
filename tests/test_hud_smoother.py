from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from hud_readout import HudSmoother


def marker(kind, value):
    return (10, 20, 12, (kind, value))


class HudSmootherTests(unittest.TestCase):
    def test_median_rejects_single_frame_spike(self):
        smoother = HudSmoother()
        out = []
        for index, value in enumerate((80, 80, 12, 80, 80)):
            out = smoother.update([marker("life", value)], index * 0.1)
        self.assertEqual(out[0][3], ("life", 80))

    def test_holds_missing_marker_briefly_then_drops(self):
        smoother = HudSmoother(hold_seconds=0.5)
        smoother.update([marker("life", 70), marker("resource", 40)], 0.0)
        held = smoother.update([marker("life", 70)], 0.2)
        self.assertEqual({m[3][0] for m in held}, {"life", "resource"})
        dropped = smoother.update([marker("life", 70)], 1.0)
        self.assertEqual({m[3][0] for m in dropped}, {"life"})

    def test_empty_read_resets_history(self):
        smoother = HudSmoother()
        smoother.update([marker("life", 90)], 0.0)
        self.assertEqual(smoother.update([], 0.1), [])
        out = smoother.update([marker("life", 30)], 0.2)
        self.assertEqual(out[0][3], ("life", 30))


if __name__ == "__main__":
    unittest.main()
