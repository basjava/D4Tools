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

import bag_grid
import minimap
import skill_highlight
import tooltip_box
import tracker
from hud_readout import character_sidebar_tab, read_hud


class OverlayPerfTests(unittest.TestCase):
    def test_tooltip_reuses_box_while_cursor_is_still(self):
        box_tracker = tooltip_box.TooltipBoxTracker()
        frame = np.full((720, 1280, 4), 40, dtype=np.uint8)
        box = (100, 120, 220, 180)
        frame[120:300, 100:320, :3] = 20
        with patch.object(tooltip_box, "find_tooltip_box", return_value=box) as find_box:
            now = time.monotonic()
            self.assertEqual(box_tracker.update(frame, (150, 160), now), box)
            self.assertEqual(find_box.call_count, 1)
            self.assertEqual(box_tracker.update(frame, (151, 161), now + 0.01), box)
            self.assertEqual(find_box.call_count, 1)
            box_tracker.update(frame, (400, 400), now + 0.02)
            self.assertEqual(find_box.call_count, 2)
        # When no tooltip is found and cursor stays still, do not rescan every frame.
        box_tracker.reset()
        with patch.object(tooltip_box, "find_tooltip_box", return_value=None) as find_none:
            now = time.monotonic()
            self.assertIsNone(box_tracker.update(frame, (200, 200), now))
            self.assertIsNone(box_tracker.update(frame, (200, 200), now + 0.10))
            self.assertIsNone(box_tracker.update(frame, (200, 200), now + 0.25))
            self.assertEqual(find_none.call_count, 1)

    def test_minimap_keeps_no_permanent_atlas_cache_and_backs_off(self):
        terrain = np.random.default_rng(5).integers(20, 220, (200, 300), dtype=np.uint8)
        mm = minimap.MinimapTracker([("region", terrain, np.zeros((0, 2), np.float32))])
        try:
            self.assertEqual(mm.maps["region"][0].dtype, np.uint8)
            self.assertFalse(hasattr(mm, "atlas"))
            patch_img = np.random.default_rng(9).integers(20, 220, (80, 110), dtype=np.uint8)
            with patch.object(mm, "search", return_value=None) as spy:
                mm.locate(patch_img)
                if mm.pending is not None:
                    mm.pending.result(timeout=2)
                mm.locate(patch_img)
                # Static unchanged failed minimap should not re-trigger cold search.
                mm.retry_at = 0.0
                mm.locate(patch_img)
                self.assertEqual(spy.call_count, 1)
        finally:
            mm.close()

    def test_map_tracker_uses_compact_uint8_descriptors(self):
        maps = [("region", np.zeros((64, 64), np.uint8), np.zeros((0, 2), np.float32))]
        with patch.object(cv2, "SIFT_create", return_value=_FakeSift()):
            mt = tracker.MapTracker(maps)
        try:
            self.assertIsNotNone(mt.matcher)
        finally:
            mt.close()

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
