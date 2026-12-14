"""Latency-oriented overlay helpers. Avoids Tk so the suite can run headless."""
from pathlib import Path
import sys
import time
import types
import unittest
from unittest.mock import MagicMock, patch

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

# win_ocr binds WinRT DLLs at import time; stub it on non-Windows CI hosts.
sys.modules.setdefault("win_ocr", types.SimpleNamespace(WinOcrEngine=MagicMock))

import bag_grid
import loot_detector
import minimap
import skill_highlight
import tooltip_inspector
import tracker
from hud_readout import character_sidebar_tab, read_hud


class OverlayPerfTests(unittest.TestCase):
    def test_ground_loot_half_res_still_finds_mythic_bar(self):
        frame = np.full((720, 1280, 4), (90, 95, 95, 255), dtype=np.uint8)
        # Dark label card with Mythic magenta trim (BGR) so the dark-fraction check still passes.
        frame[260:282, 460:610, :3] = (18, 14, 18)
        frame[260:264, 460:610, :3] = (210, 40, 220)
        frame[278:282, 460:610, :3] = (210, 40, 220)
        frame[260:282, 460:464, :3] = (210, 40, 220)
        frame[260:282, 606:610, :3] = (210, 40, 220)
        marks = loot_detector.detect_ground_loot(frame)
        self.assertTrue(any(payload[0] == "loot" and payload[4] == "mythic" for *_xy, payload in marks))

    def test_tooltip_reuses_box_while_cursor_is_still(self):
        inspector = tooltip_inspector.TooltipInspector(ocr_engine=object())
        frame = np.full((720, 1280, 4), 40, dtype=np.uint8)
        box = (100, 120, 220, 180)
        frame[120:300, 100:320, :3] = 20
        with patch.object(tooltip_inspector, "find_tooltip_box", return_value=box) as find_box:
            now = time.monotonic()
            self.assertIsNone(inspector.update(frame, (150, 160), now, None))
            self.assertEqual(find_box.call_count, 1)
            self.assertIsNone(inspector.update(frame, (151, 161), now + 0.01, None))
            self.assertEqual(find_box.call_count, 1)
            inspector.update(frame, (400, 400), now + 0.02, None)
            self.assertEqual(find_box.call_count, 2)

    def test_map_tracker_search_runs_off_the_hot_path(self):
        maps = [("region", np.zeros((64, 64), np.uint8), np.zeros((0, 2), np.float32))]
        with patch.object(cv2, "SIFT_create", return_value=_FakeSift()):
            with patch.object(cv2, "FlannBasedMatcher", return_value=_FakeMatcher()):
                mt = tracker.MapTracker(maps)
        try:
            image = np.zeros((120, 160), np.uint8)
            calls = []

            def find(image, now):
                calls.append(time.monotonic())
                return {}

            with patch.object(mt, "find", side_effect=find):
                started = time.monotonic()
                mt.update(image)
                hot_path = time.monotonic() - started
                self.assertIsNotNone(mt.pending)
                self.assertLess(hot_path, 0.05)
                mt.pending.result(timeout=2)
                self.assertEqual(len(calls), 1)
                mt.last_search = float("-inf")
                mt.update(image)
                if mt.pending is not None:
                    mt.pending.result(timeout=2)
                self.assertGreaterEqual(len(calls), 1)
        finally:
            mt.close()

    def test_skill_register_samples_offsets_without_crashing(self):
        scale = 0.4
        nodes = [(f"n{index}", float(200 + index * 80), float(180 + (index % 4) * 140), True)
                 for index in range(16)]
        peaks = np.asarray(
            [[(200 + index * 80) * scale, (180 + (index % 4) * 140) * scale] for index in range(12)],
            dtype=np.float32,
        )
        with patch.object(skill_highlight, "skill_centers", return_value=peaks):
            match = skill_highlight.register(
                np.zeros((400, 600), np.uint8), nodes, previous=scale, sidebar=False,
            )
        self.assertIsNotNone(match)
        self.assertAlmostEqual(match[1], scale, places=2)

    def test_minimap_search_widths_are_coarse(self):
        self.assertLessEqual(len(minimap.SEARCH_WIDTHS), 12)
        self.assertIn(41, minimap.SEARCH_WIDTHS)

    def test_hud_helpers_reuse_sidebar_probe(self):
        frame = np.zeros((720, 1280, 3), np.uint8)
        self.assertEqual(read_hud(frame, sidebar_open=True), [])
        self.assertIsNone(character_sidebar_tab(frame, sidebar_open=False))

    def test_stash_grid_caches_and_invalidates(self):
        gray = np.full((720, 1280), 30, dtype=np.uint8)
        x0, y0, x1, y1, rows, cols = bag_grid.stash_grid_bounds(1280, 720)
        cw, ch = (x1 - x0) / cols, (y1 - y0) / rows
        cx = round(x0 + 1.5 * cw)
        cy = round(y0 + 2.5 * ch)
        tracker = bag_grid.BagGridTracker()
        tracker.record(gray, (cx, cy), {"verdict": "junk", "color": "#ff8a7a", "short": "0/3"})
        self.assertEqual(len(tracker.markers(gray)), 1)
        key = next(iter(tracker._cells))
        self.assertEqual(key[0], "stash")
        changed = gray.copy()
        rx0, ry0, rx1, ry1 = (
            round(x0 + key[2] * cw),
            round(y0 + key[1] * ch),
            round(x0 + (key[2] + 1) * cw),
            round(y0 + (key[1] + 1) * ch),
        )
        changed[ry0:ry1, rx0:rx1] = 200
        self.assertEqual(tracker.markers(changed), [])
        self.assertNotIn(key, tracker._cells)


class _FakeSift:
    def detectAndCompute(self, image, mask):
        return (), None


class _FakeMatcher:
    def add(self, *_args, **_kwargs):
        return None

    def train(self):
        return None

    def knnMatch(self, *_args, **_kwargs):
        return []


if __name__ == "__main__":
    unittest.main()
