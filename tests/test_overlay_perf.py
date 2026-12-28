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
import paragon_highlight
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

    def test_map_tracker_builds_flann_index(self):
        rng = np.random.default_rng(17)
        terrain = np.zeros((256, 256), np.uint8)
        for _ in range(300):
            x, y = rng.integers((0, 0), (256, 256))
            cv2.circle(terrain, (int(x), int(y)), int(rng.integers(2, 10)), int(rng.integers(50, 245)), -1)
        maps = [("region", terrain, np.zeros((0, 2), np.float32))]
        self.assertEqual(tracker.SIFT_FEATURES, 1400)
        mt = tracker.MapTracker(maps)
        try:
            self.assertFalse(hasattr(mt, "matcher"))
            self.assertEqual(len(mt.regions), 1)
            self.assertIsInstance(mt.regions[0][2], cv2.FlannBasedMatcher)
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

    def test_paragon_tracking_zero_drift_under_fast_pan_zoom_and_offscreen_reveal(self):
        cells = []
        for r in range(17):
            for c in range(17):
                if (abs(r - 8) + abs(c - 8) <= 8
                        and not (3 <= r <= 5 and 2 <= c <= 4)
                        and not (10 <= r <= 13 and 11 <= c <= 14)):
                    cells.append((r, c))
                elif r == 0 and 5 <= c <= 11:
                    cells.append((r, c))
                elif c == 0 and 6 <= r <= 10:
                    cells.append((r, c))
        cells = sorted(set(cells))
        targets = [(0, 8), (4, 8), (8, 1), (8, 15), (15, 8)]
        rng = np.random.default_rng(31)
        canvas = np.full((960, 1400), 22, dtype=np.uint8)
        base_step = 12.0
        bx0, by0 = 510.0, 350.0
        # Draw dim connecting grid lines and varied-tone circular nodes like the in-game Paragon board.
        cell_set = set(cells)
        for r, c in cells:
            cx, cy = round(bx0 + c * base_step), round(by0 + r * base_step)
            if (r, c + 1) in cell_set:
                cv2.line(canvas, (cx, cy), (round(bx0 + (c + 1) * base_step), cy), 58, 1)
            if (r + 1, c) in cell_set:
                cv2.line(canvas, (cx, cy), (cx, round(by0 + (r + 1) * base_step)), 58, 1)
        for r, c in cells:
            cx, cy = round(bx0 + c * base_step), round(by0 + r * base_step)
            tone = int(rng.integers(155, 235))
            cv2.circle(canvas, (cx, cy), 5, tone, -1)

        def crop_view(vx, vy, zoom=1.0):
            # View (640x360) of canvas with world point (x, y) mapped to ((x - vx)*zoom, (y - vy)*zoom).
            mat = np.float32([[zoom, 0.0, -vx * zoom], [0.0, zoom, -vy * zoom]])
            return cv2.warpAffine(canvas, mat, (640, 360), borderValue=22)

        pt = paragon_highlight.ParagonTracking()
        try:
            # Start with the board partially shifted so target (8, 15) starts off-screen or near edge.
            vx, vy = 220.0, 260.0
            f0 = crop_view(vx, vy, 1.0)
            pt.update(f0, [(cells, targets)], 1.0, False)
            self.assertIsNotNone(pt.pending)
            pt.pending[0].result(timeout=3)
            # Freeze background search to verify live tracking + lattice snap alone maintain zero drift.
            pt.next_search = 9999.0
            shown0 = pt.update(f0, [(cells, targets)], 1.02, False)
            self.assertGreaterEqual(len(shown0), 3)

            # 35 frames of fast panning (+-75px/frame in 360p = +-450px/frame in 4K) + offscreen reveal.
            path = [(220.0, 260.0), (295.0, 230.0), (365.0, 275.0), (290.0, 325.0), (215.0, 280.0)]
            for _ in range(30):
                vx = float(np.clip(vx + int(rng.integers(-72, 73)), 140, 390))
                vy = float(np.clip(vy + int(rng.integers(-55, 56)), 210, 345))
                path.append((vx, vy))

            left, top, right, bottom = paragon_highlight.board_bounds((360, 640), False)
            max_err = 0.0
            now = 1.05
            for px, py in path:
                now += 0.016
                frame = crop_view(px, py, 1.0)
                shown = pt.update(frame, [(cells, targets)], now, False)
                expected = []
                rad = base_step * 0.41
                for tr, tc in targets:
                    ex = bx0 + tc * base_step - px
                    ey = by0 + tr * base_step - py
                    if left + rad < ex < right - rad and top + rad < ey < bottom - rad:
                        expected.append((ex, ey))
                self.assertEqual(len(shown), len(expected), f"Missing/extra target at pan=({px},{py})")
                for sx, sy, _sr in shown:
                    err = min(float(np.hypot(sx - ex, sy - ey)) for ex, ey in expected)
                    max_err = max(max_err, err)
            self.assertLess(max_err, 1.2, f"Paragon fast-pan drifted by {max_err:.2f}px")

            # Live zoom sweep from 1.0 -> 1.38 -> 0.85 without background locate_boards.
            vx, vy = 260.0, 270.0
            zoom_err = 0.0
            for z in (1.0, 1.08, 1.16, 1.25, 1.34, 1.22, 1.10, 0.98, 0.88):
                now += 0.016
                # Keep board center roughly in viewport center while zooming.
                cx_w, cy_w = bx0 + 8 * base_step, by0 + 8 * base_step
                vx_z = cx_w - 375.0 / z
                vy_z = cy_w - 180.0 / z
                frame = crop_view(vx_z, vy_z, z)
                shown = pt.update(frame, [(cells, targets)], now, False)
                self.assertGreaterEqual(len(shown), 4, f"Lost lock at zoom={z}")
                step_z = base_step * z
                for sx, sy, _sr in shown:
                    err = min(
                        float(np.hypot(sx - (bx0 + tc * base_step - vx_z) * z,
                                       sy - (by0 + tr * base_step - vy_z) * z))
                        for tr, tc in targets
                    )
                    zoom_err = max(zoom_err, err)
            self.assertLess(zoom_err, 1.6, f"Paragon zoom drifted by {zoom_err:.2f}px")
        finally:
            pt.close()

    def test_world_map_zero_drift_under_fast_pan_zoom_and_keyframe_shake(self):
        rng = np.random.default_rng(101)
        terrain = np.full((1200, 1600), 30, dtype=np.uint8)
        for _ in range(3200):
            x, y = int(rng.integers(10, 1590)), int(rng.integers(10, 1190))
            cv2.circle(terrain, (x, y), int(rng.integers(3, 18)), int(rng.integers(55, 240)), -1)
        for _ in range(180):
            p1 = (int(rng.integers(0, 1600)), int(rng.integers(0, 1200)))
            p2 = (int(rng.integers(0, 1600)), int(rng.integers(0, 1200)))
            cv2.line(terrain, p1, p2, int(rng.integers(80, 220)), 2)

        marker_world = np.float32([[800.0, 600.0]])
        mt = tracker.MapTracker([("region", terrain, marker_world, ("worm",))])
        try:
            def view(cx, cy, scale=1.0):
                mat = np.float32([[scale, 0.0, 576.0 - cx * scale], [0.0, scale, 324.0 - cy * scale]])
                return cv2.warpAffine(terrain, mat, (1152, 648))

            f0 = view(800.0, 600.0, 1.0)
            locks0 = mt.find(f0, 10.0)
            self.assertIn("region", locks0)
            mt.locks = locks0
            mt.previous = f0
            mt.prev_thumb = tracker._map_thumb(f0)
            mt.last_search = 999999.0  # Keep SIFT off to test pure live zero-drift tracking.

            # 45 frames of wild fast shaking (+-150px/frame) with keyframe anchoring.
            cx, cy = 800.0, 600.0
            max_err = 0.0
            t = 10.02
            for i in range(45):
                t += 0.016
                cx = float(np.clip(cx + int(rng.integers(-150, 151)), 620, 980))
                cy = float(np.clip(cy + int(rng.integers(-110, 111)), 480, 720))
                frame = view(cx, cy, 1.0)
                with patch("tracker.time.monotonic", return_value=t):
                    pts = mt.update(frame)
                self.assertEqual(len(pts), 1, f"Lost world map lock at step {i}")
                exp_x, exp_y = 576.0 + (800.0 - cx), 324.0 + (600.0 - cy)
                err = float(np.hypot(pts[0][0] - exp_x, pts[0][1] - exp_y))
                max_err = max(max_err, err)
            self.assertLess(max_err, 1.2, f"World map shake drifted by {max_err:.2f}px")

            # Single-frame 210px fast drag + 1.15x zoom bridge via _advance.
            f_fast = view(590.0, 540.0, 1.15)
            bridged = mt._advance(locks0, f0, f_fast, 10.1)
            self.assertIn("region", bridged)
            mt.locks = bridged
            x, y, *_ = mt.project()[0]
            exp_x = 576.0 + (800.0 - 590.0) * 1.15
            exp_y = 324.0 + (600.0 - 540.0) * 1.15
            self.assertLess(float(np.hypot(x - exp_x, y - exp_y)), 1.5)
        finally:
            mt.close()

    def test_minimap_velocity_prediction_fast_mount_and_single_width_lock(self):
        rng = np.random.default_rng(202)
        terrain = np.full((900, 1200), 35, dtype=np.uint8)
        for _ in range(2800):
            x, y = int(rng.integers(5, 1195)), int(rng.integers(5, 895))
            cv2.circle(terrain, (x, y), int(rng.integers(3, 15)), int(rng.integers(55, 240)), -1)
        mm = minimap.MinimapTracker([("region", terrain, np.float32([[600.0, 450.0]]), ("worm",))])
        try:
            def mini_crop(ax, ay, width_atlas=48):
                # Render a realistic HUD minimap crop whose terrain_patch corresponds to (ax, ay, width_atlas).
                scale_inv = 1.0 / minimap.ATLAS_SCALE
                h_atlas = round(width_atlas * 0.72)
                x0 = int(round(ax * scale_inv))
                y0 = int(round(ay * scale_inv))
                w_src = int(round(width_atlas * scale_inv))
                h_src = int(round(h_atlas * scale_inv))
                raw = terrain[y0:y0 + h_src, x0:x0 + w_src]
                inner = cv2.resize(raw, (180, 130), interpolation=cv2.INTER_AREA)
                pad_x = round(180 * minimap.TERRAIN_INSET / (1.0 - 2 * minimap.TERRAIN_INSET))
                pad_y = round(130 * minimap.TERRAIN_INSET / (1.0 - 2 * minimap.TERRAIN_INSET))
                return cv2.copyMakeBorder(inner, pad_y, pad_y, pad_x, pad_x, cv2.BORDER_REPLICATE)

            t = 10.0
            first_crop = mini_crop(120.0, 120.0, 48)
            patch0, _, _ = minimap.terrain_patch(first_crop)
            found = mm.search(patch0)
            self.assertIsNotNone(found)
            mm.match = found
            mm.last_full_refine = t
            mm._last_locate_at = t
            mm._last_match_fp = minimap._patch_fingerprint(patch0)

            # 20 frames of fast horse galloping (~14 atlas px/frame diagonally).
            ax, ay = 120.0, 120.0
            max_err = 0.0
            compare_calls = 0
            orig_compare = mm.compare

            def counting_compare(*args, **kwargs):
                nonlocal compare_calls
                compare_calls += 1
                return orig_compare(*args, **kwargs)

            with patch.object(mm, "compare", side_effect=counting_compare):
                for step in range(1, 21):
                    t += 0.025
                    ax += 11.5
                    ay += 7.5
                    crop = mini_crop(ax, ay, 48)
                    with patch("minimap.time.monotonic", return_value=t):
                        m = mm.locate(crop)
                    self.assertIsNotNone(m, f"Dropped minimap lock during fast gallop at step {step}")
                    self.assertTrue(mm.moving)
                    err = float(np.hypot(m.x - ax, m.y - ay))
                    max_err = max(max_err, err)
            self.assertLess(max_err, 1.2, f"Minimap fast gallop drifted by {max_err:.2f} atlas px")
            # Fast 1-width lock should average ~1 compare/frame across the 20 moving frames (< 1.2s).
            self.assertLessEqual(compare_calls, 24)

            # Stopping sets moving=False via tight STATIC_LOCKED_DIFF.
            t += 0.025
            with patch("minimap.time.monotonic", return_value=t):
                m_still = mm.locate(mini_crop(ax, ay, 48))
            self.assertIsNotNone(m_still)
            self.assertFalse(mm.moving)

            # Sudden mount/dismount zoom change (48 -> 55) recovers cleanly in 1 frame.
            t += 0.025
            with patch("minimap.time.monotonic", return_value=t):
                m_zoom = mm.locate(mini_crop(ax, ay, 55))
            self.assertIsNotNone(m_zoom)
            self.assertLess(float(np.hypot(m_zoom.x - ax, m_zoom.y - ay)), 1.5)
        finally:
            mm.close()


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
