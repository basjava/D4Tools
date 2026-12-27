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

    def test_skill_register_matches_sparse_lower_tree_and_rejects_noise(self):
        # Necromancer-like layout with dense top clusters and only 4 Ultimate anchors at the bottom.
        scale = 0.387
        tx, ty = 640.0, -350.0
        top_anchors = [
            (f"top{i}", float(-300 + (i % 4) * 180), float(-1600 + (i // 4) * 220), True)
            for i in range(16)
        ]
        bottom_anchors = [
            ("u1", -247.5, 1450.2, True),
            ("u2", 223.7, 1450.7, True),
            ("u3", -204.4, 1643.9, True),
            ("u4", 180.6, 1644.0, True),
        ]
        # Companion passive/upgrade nodes around the bottom Ultimate skills.
        bottom_passives = [
            (f"p{i}_{k}", ax + dx, ay + dy, False)
            for i, (_nid, ax, ay, _a) in enumerate(bottom_anchors)
            for k, (dx, dy) in enumerate(((-90, -55), (90, -55), (0, 95)))
        ]
        nodes = top_anchors + bottom_anchors + bottom_passives

        frame = np.full((720, 1280), 22, dtype=np.uint8)
        half = round(scale * 34)
        for _nid, nx, ny, anc in bottom_anchors + bottom_passives:
            px, py = round(nx * scale + tx), round(ny * scale + ty)
            if anc:
                cv2.rectangle(frame, (px - half, py - half), (px + half, py + half), 190, 2)
                cv2.rectangle(frame, (px - half + 3, py - half + 3), (px + half - 3, py + half - 3), 85, -1)
            else:
                cv2.circle(frame, (px, py), max(4, round(scale * 16)), 155, 2)

        match = skill_highlight.register(frame, nodes, previous=None, sidebar=False)
        self.assertIsNotNone(match)
        self.assertGreaterEqual(match[0][0], 4)
        self.assertAlmostEqual(match[1], scale, delta=0.015)
        self.assertLess(float(np.linalg.norm(match[2] - np.array([tx, ty]))), 3.0)

        rng = np.random.default_rng(123)
        noise = rng.integers(0, 255, (720, 1280), dtype=np.uint8)
        self.assertIsNone(skill_highlight.register(noise, nodes, previous=None, sidebar=False))

    def test_skill_tracking_continuous_scroll_from_top_to_bottom(self):
        scale = 0.387
        tx0, ty0 = 640.0, 950.0
        nodes = [
            ("b1", -108.0, -1670.0, True), ("b2", 84.0, -1670.0, True),
            ("b3", -183.0, -1478.0, True), ("b4", 159.0, -1478.0, True),
            ("c1", -483.0, -1158.0, True), ("c2", -76.0, -1051.0, True),
            ("c3", -503.0, -943.0, True), ("c4", -76.0, -901.0, True),
            ("m1", 351.0, -687.0, True), ("m2", 500.0, -431.0, True),
            ("m3", 351.0, -174.0, True), ("m4", -354.0, -153.0, True),
            ("k1", -353.0, 318.0, True), ("k2", -204.0, 702.0, True), ("k3", 180.0, 703.0, True),
            ("u1", -247.5, 1450.2, True), ("u2", 223.7, 1450.7, True),
            ("u3", -204.4, 1643.9, True), ("u4", 180.6, 1644.0, True),
        ]
        # Add companion passive nodes so background gradient checks pass everywhere.
        passives = [
            (f"p_{nid}_{k}", nx + dx, ny + dy, False)
            for nid, nx, ny, _ in nodes
            for k, (dx, dy) in enumerate(((-80, -45), (80, 45)))
        ]
        all_nodes = nodes + passives

        canvas = np.full((2200, 1280), 24, dtype=np.uint8)
        half = round(scale * 34)
        for _nid, nx, ny, anc in all_nodes:
            px, py = round(nx * scale + tx0), round(ny * scale + ty0)
            if anc:
                cv2.rectangle(canvas, (px - half, py - half), (px + half, py + half), 190, 2)
                cv2.rectangle(canvas, (px - half + 3, py - half + 3), (px + half - 3, py + half - 3), 85, -1)
            else:
                cv2.circle(canvas, (px, py), max(4, round(scale * 16)), 155, 2)

        st = skill_highlight.SkillTracking()
        try:
            now = 1.0
            st.update(canvas[0:720], all_nodes, False, now)
            if st.pending:
                st.pending[0].result(timeout=2)
            first = st.update(canvas[0:720], all_nodes, False, now + 0.03)
            self.assertIsNotNone(first)
            for sy in range(40, 1320, 40):
                now += 0.025
                tracked = st.update(canvas[sy:sy + 720], all_nodes, False, now)
                self.assertIsNotNone(tracked, f"Lost skill highlight at scroll={sy}")
            # Pause at bottom: drain any in-flight scroll job, then snap on the bottom view.
            if st.pending:
                st.pending[0].result(timeout=2)
            now += 0.30
            st.update(canvas[1300:2020], all_nodes, False, now)
            if st.pending:
                st.pending[0].result(timeout=2)
            snapped = st.update(canvas[1300:2020], all_nodes, False, now + 0.03)
            self.assertIsNotNone(snapped)
            self.assertLess(float(np.linalg.norm(snapped[2] - np.array([tx0, ty0 - 1300]))), 4.0)
        finally:
            st.close()

    def test_skill_tracking_zero_drift_under_fast_shake_and_teleport(self):
        scale = 0.387
        tx0, ty0 = 640.0, 950.0
        nodes = [
            ("b1", -108.0, -1670.0, True), ("b2", 84.0, -1670.0, True),
            ("b3", -183.0, -1478.0, True), ("b4", 159.0, -1478.0, True),
            ("c1", -483.0, -1158.0, True), ("c2", -76.0, -1051.0, True),
            ("c3", -503.0, -943.0, True), ("c4", -76.0, -901.0, True),
            ("m1", 351.0, -687.0, True), ("m2", 500.0, -431.0, True),
            ("m3", 351.0, -174.0, True), ("m4", -354.0, -153.0, True),
            ("k1", -353.0, 318.0, True), ("k2", -204.0, 702.0, True), ("k3", 180.0, 703.0, True),
            ("u1", -247.5, 1450.2, True), ("u2", 223.7, 1450.7, True),
            ("u3", -204.4, 1643.9, True), ("u4", 180.6, 1644.0, True),
        ]
        passives = [
            (f"p_{nid}_{k}", nx + dx, ny + dy, False)
            for nid, nx, ny, _ in nodes
            for k, (dx, dy) in enumerate(((-80, -45), (80, 45)))
        ]
        all_nodes = nodes + passives

        rng = np.random.default_rng(7)
        canvas = np.full((2200, 1280), 24, dtype=np.uint8)
        canvas = cv2.add(canvas, cv2.GaussianBlur(rng.integers(0, 14, canvas.shape, dtype=np.uint8), (5, 5), 0))
        half = round(scale * 34)
        for _nid, nx, ny, anc in all_nodes:
            px, py = round(nx * scale + tx0), round(ny * scale + ty0)
            if anc:
                cv2.rectangle(canvas, (px - half, py - half), (px + half, py + half), 190, 2)
                cv2.rectangle(canvas, (px - half + 3, py - half + 3), (px + half - 3, py + half - 3), 85, -1)
            else:
                cv2.circle(canvas, (px, py), max(4, round(scale * 16)), 155, 2)

        st = skill_highlight.SkillTracking()
        try:
            now = 1.0
            st.update(canvas[0:720], all_nodes, False, now)
            if st.pending:
                st.pending[0].result(timeout=2)
            self.assertIsNotNone(st.update(canvas[0:720], all_nodes, False, now + 0.02))

            # 60 frames of wild +-160px/frame fast drags followed by 450px single-frame jumps.
            positions = []
            cur = 0
            for _ in range(60):
                cur = max(0, min(1300, cur + int(rng.integers(-160, 161))))
                positions.append(cur)
            positions.extend([0, 450, 900, 1300, 950, 450, 0])

            max_err = 0.0
            for sy in positions:
                now += 0.016
                tracked = st.update(canvas[sy:sy + 720], all_nodes, False, now)
                self.assertIsNotNone(tracked, f"Lost lock at scroll={sy}")
                err = float(np.linalg.norm(tracked[2] - np.array([tx0, ty0 - sy])))
                max_err = max(max_err, err)
            self.assertLess(max_err, 2.5, f"Fast drag drifted by {max_err:.2f}px")

            # Even a 450px teleport straight into a 3-anchor sparse gap must NEVER display a drifted box.
            now += 0.016
            self.assertIsNotNone(st.update(canvas[1300:2020], all_nodes, False, now))
            now += 0.016
            sparse = st.update(canvas[850:1570], all_nodes, False, now)
            if sparse is not None:
                self.assertLess(float(np.linalg.norm(sparse[2] - np.array([tx0, ty0 - 850]))), 2.5)
        finally:
            st.close()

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
