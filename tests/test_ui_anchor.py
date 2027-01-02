from pathlib import Path
import sys
import unittest

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import bag_grid
import hud_readout
import minimap
import ui_anchor


def _make_hud_frame(width, height, *, hud_left_px):
    """Synthesize a BGRA Diablo IV gameplay frame with HUD placed at *hud_left_px*."""
    frame = np.full((height, width, 4), (35, 35, 35, 255), dtype=np.uint8)
    scale = height / 720.0
    hud_w = round(586 * scale)
    hud_h = round(124 * scale)
    top = height - hud_h

    # Dark action bar chrome
    bar_x0 = hud_left_px + round(170 * scale)
    bar_x1 = min(width, hud_left_px + round(430 * scale))
    frame[top + round(34 * scale):height, bar_x0:bar_x1, :3] = (18, 16, 16)

    # Gold experience bar (~50% filled)
    exp_x0 = hud_left_px + round(177 * scale)
    exp_x1 = hud_left_px + round(300 * scale)
    frame[top + round(40 * scale):top + round(45 * scale), exp_x0:exp_x1, :3] = (20, 145, 220)

    # Crimson health orb (BGR: low B/G, high R) centered at hud_left + 57.5*scale, top + 66*scale
    life_cx = hud_left_px + round(57.5 * scale)
    life_cy = top + round(66 * scale)
    orb_r = max(14, round(38 * scale))
    cv2.circle(frame, (life_cx, life_cy), orb_r, (18, 18, 215, 255), -1)

    # Blue resource orb centered at hud_left + 525*scale, top + 66*scale
    res_cx = hud_left_px + round(525 * scale)
    res_cy = top + round(66 * scale)
    cv2.circle(frame, (res_cx, res_cy), orb_r, (215, 110, 25, 255), -1)
    return frame


class MaaUiAnchorTests(unittest.TestCase):
    def test_maafw_engine_initializes_and_falls_back_cleanly(self):
        self.assertTrue(ui_anchor.MAA_AVAILABLE)
        engine = ui_anchor.UiAnchorEngine()
        try:
            self.assertTrue(engine.available)
            self.assertEqual(engine.backend_name, "maafw")
            self.assertIn("MaaFramework", engine.diagnostics_summary(english=False))
            self.assertIsInstance(ui_anchor.find_diablo_windows(), list)
        finally:
            engine.close()

        fallback = ui_anchor.UiAnchorEngine(enable_maa=False)
        try:
            self.assertFalse(fallback.available)
            self.assertEqual(fallback.backend_name, "prior")
            layout = fallback.update(np.zeros((720, 1280, 4), dtype=np.uint8), (0, 0, 1280, 720), now=1.0)
            self.assertEqual(layout.anchored_by, "prior")
            self.assertEqual(minimap.minimap_bounds(1280, 720, layout=layout), minimap.minimap_bounds(1280, 720))
        finally:
            fallback.close()

    def test_maafw_anchors_left_aligned_hud_and_read_hud_uses_it(self):
        # 21:9 ultrawide frame with Left-Aligned HUD (far from the centered default!)
        width, height = 1680, 720
        left_aligned_x = 40
        frame = _make_hud_frame(width, height, hud_left_px=left_aligned_x)

        # Without layout anchoring, centered read_hud misses the left-aligned HUD completely.
        self.assertEqual(hud_readout.read_hud(frame, sidebar_open=False), [])

        engine = ui_anchor.UiAnchorEngine(refresh_seconds=0.05)
        try:
            layout = engine.update(frame, (0, 0, width, height), now=10.0, force=True)
            self.assertEqual(layout.anchored_by, "maafw")
            self.assertIn("hud", layout.active_anchors)
            self.assertAlmostEqual(layout.hud_bar.x0, left_aligned_x, delta=6)

            markers = hud_readout.read_hud(frame, sidebar_open=False, layout=layout)
            kinds = {m[3][0]: m for m in markers}
            self.assertIn("life", kinds)
            self.assertIn("resource", kinds)
            self.assertIn("experience", kinds)
            self.assertAlmostEqual(kinds["life"][0], left_aligned_x + 57, delta=8)
            self.assertGreaterEqual(kinds["life"][3][1], 80)
        finally:
            engine.close()

    def test_maafw_anchors_sidebar_close_and_bag_tab_shift(self):
        width, height = 1280, 720
        frame = np.full((height, width, 4), (24, 22, 22, 255), dtype=np.uint8)
        shift_x, shift_y = -18, 12

        # Paint crimson close (X) button shifted by (shift_x, shift_y)
        exp_cx = round(width - 0.023 * height) + shift_x
        exp_cy = round(0.072 * height) + shift_y
        cv2.rectangle(frame, (exp_cx - 10, exp_cy - 10), (exp_cx + 10, exp_cy + 10), (20, 20, 210, 255), -1)

        # Paint crimson active bag category tab shifted vertically
        tab_x = round(width - 0.24 * height) + shift_x
        tab_y = round(0.630 * height) + shift_y
        cv2.rectangle(frame, (tab_x - 14, tab_y - 10), (tab_x + 14, tab_y + 10), (20, 22, 215, 255), -1)

        engine = ui_anchor.UiAnchorEngine(refresh_seconds=0.05)
        try:
            layout = engine.update(frame, (0, 0, width, height), now=20.0, force=True)
            self.assertIn("sidebar", layout.active_anchors)
            self.assertIn("bag", layout.active_anchors)
            self.assertAlmostEqual(layout.sidebar_offset[0], shift_x, delta=3)
            self.assertAlmostEqual(layout.sidebar_offset[1], shift_y, delta=3)

            bx0, by0, bx1, by1, rows, cols = bag_grid.bag_grid_bounds(width, height, layout=layout)
            default_bx0, default_by0, *_ = bag_grid.bag_grid_bounds(width, height)
            self.assertEqual((rows, cols), (3, 11))
            self.assertAlmostEqual(bx0 - default_bx0, shift_x, delta=3)
            self.assertGreater(by0, default_by0)
        finally:
            engine.close()

    def test_maafw_template_anchor_for_minimap_and_viewport_reset(self):
        width, height = 1280, 720
        frame = np.full((height, width, 4), (20, 20, 20, 255), dtype=np.uint8)
        tpl = np.zeros((36, 36, 3), dtype=np.uint8)
        tpl[4:32, 4:32] = (50, 180, 230)
        tpl[10:26, 10:26] = (180, 60, 40)
        mm_x, mm_y = width - 200, 40
        frame[mm_y:mm_y + 36, mm_x:mm_x + 36, :3] = tpl

        engine = ui_anchor.UiAnchorEngine(refresh_seconds=0.05)
        try:
            self.assertTrue(engine.register_template("minimap_anchor.png", tpl))
            layout = engine.update(frame, (0, 0, width, height), now=30.0, force=True)
            self.assertIn("minimap", layout.active_anchors)
            self.assertEqual(minimap.minimap_bounds(width, height, layout=layout), (mm_x, mm_y, mm_x + 36, mm_y + 36))

            # Changing viewport size resets cached anchors cleanly.
            small = np.zeros((480, 854, 4), dtype=np.uint8)
            layout2 = engine.update(small, (0, 0, 854, 480), now=30.1)
            self.assertEqual(layout2.viewport, (0, 0, 854, 480))
            self.assertEqual(layout2.active_anchors, ())
        finally:
            engine.close()

    def test_bundled_multiscale_templates_anchor_hud_sidebar_bag_stash_and_minimap(self):
        # Verify bundled real-game templates rescale cleanly to an arbitrary non-16:9 viewport (e.g. 1600x800).
        width, height = 1600, 800
        scale = height / 720.0
        assets_dir = Path(__file__).resolve().parent.parent / "assets" / "ui-anchors"
        self.assertTrue((assets_dir / "meta.json").is_file())
        engine = ui_anchor.UiAnchorEngine(refresh_seconds=0.05)
        try:
            for required in (
                "hud_gargoyle.png", "sidebar_close.png", "sort_btn.png",
                "minimap_corner.png", "fullscreen_close.png", "ability_expand.png",
                "gold_coin.png", "stash_filter.png", "sidebar_finial.png",
            ):
                self.assertIn(required, engine._templates)

            def _paste_scaled(canvas, tpl_name, dst_x, dst_y):
                master, ref_h = engine._master_templates[tpl_name]
                ratio = height / float(ref_h)
                scaled = cv2.resize(master, (max(4, round(master.shape[1] * ratio)), max(4, round(master.shape[0] * ratio))))
                th, tw = scaled.shape[:2]
                canvas[dst_y:dst_y + th, dst_x:dst_x + tw, :3] = scaled
                return tw, th

            # 1) Gameplay frame with left-aligned HUD + minimap corner emblem
            world = np.full((height, width, 4), (30, 28, 28, 255), dtype=np.uint8)
            left_hud_x = 90
            _paste_scaled(world, "hud_gargoyle.png", round(left_hud_x + 106.2 * scale), round(height - 0.107 * height))
            _paste_scaled(world, "minimap_corner.png", width - round(0.040 * height), round(0.032 * height))
            lay_world = engine.update(world, (0, 0, width, height), now=40.0, force=True)
            self.assertIn("hud", lay_world.active_anchors)
            self.assertIn("minimap", lay_world.active_anchors)
            self.assertAlmostEqual(lay_world.hud_bar.x0, left_hud_x, delta=3)

            # 2) Stash + Sidebar frame with shifted right sidebar and stash sort button
            stash_frame = np.full((height, width, 4), (20, 20, 20, 255), dtype=np.uint8)
            shift_x = -6
            _paste_scaled(stash_frame, "sidebar_close.png", round(width - 0.031 * height) + shift_x, round(0.055 * height))
            _paste_scaled(stash_frame, "sort_btn.png", round(width - 0.633 * height) + shift_x, round(0.628 * height))
            _paste_scaled(stash_frame, "sort_btn.png", round(0.065 * height), round(0.206 * height))
            engine.reset()
            lay_stash = engine.update(stash_frame, (0, 0, width, height), now=41.0, force=True)
            self.assertIn("sidebar", lay_stash.active_anchors)
            self.assertIn("bag", lay_stash.active_anchors)
            self.assertIn("stash", lay_stash.active_anchors)
            self.assertNotIn("minimap", lay_stash.active_anchors)
            sx0, sy0, sx1, sy1, rows, cols = bag_grid.stash_grid_bounds(width, height, layout=lay_stash)
            self.assertEqual((rows, cols), (5, 10))
            self.assertGreater(sx1 - sx0, round(0.50 * height))
            self.assertGreater(sy1 - sy0, round(0.40 * height))

            # 3) Fullscreen Skill Tree / Paragon mode must lock abilities_fs and NOT false-lock sidebar
            fs_frame = np.full((height, width, 4), (16, 16, 16, 255), dtype=np.uint8)
            _paste_scaled(fs_frame, "fullscreen_close.png", width - round(0.048 * height), round(0.021 * height))
            engine.reset()
            lay_fs = engine.update(fs_frame, (0, 0, width, height), now=42.0, force=True)
            self.assertEqual(lay_fs.ability_mode, "fullscreen")
            self.assertIn("abilities_fs", lay_fs.active_anchors)
            self.assertNotIn("sidebar", lay_fs.active_anchors)
            self.assertIsNotNone(lay_fs.ability_canvas)

            # 4) Sidebar Skill Tree / Paragon mode locks sidebar + abilities_sb (works on Controller with NO (X) button!)
            sb_ab = np.full((height, width, 4), (18, 18, 18, 255), dtype=np.uint8)
            _paste_scaled(sb_ab, "ability_expand.png", width - round(0.683 * height), round(0.467 * height))
            engine.reset()
            lay_sb = engine.update(sb_ab, (0, 0, width, height), now=43.0, force=True)
            self.assertEqual(lay_sb.ability_mode, "sidebar")
            self.assertIn("sidebar", lay_sb.active_anchors)
            self.assertIn("abilities_sb", lay_sb.active_anchors)
            self.assertIsNotNone(lay_sb.ability_canvas)

            # 5) Controller Stash + Bag (NO (X), NO (up/down) sort button) anchors stash, sidebar, and bag via universal templates
            ctrl_stash = np.full((height, width, 4), (20, 20, 20, 255), dtype=np.uint8)
            _paste_scaled(ctrl_stash, "stash_filter.png", round(0.067 * height), round(0.811 * height))
            _paste_scaled(ctrl_stash, "gold_coin.png", width - round(0.618 * height), round(0.910 * height))
            engine.reset()
            lay_cs = engine.update(ctrl_stash, (0, 0, width, height), now=44.0, force=True)
            self.assertIn("stash", lay_cs.active_anchors)
            self.assertIn("sidebar", lay_cs.active_anchors)
            self.assertIn("bag", lay_cs.active_anchors)

            # 6) Non-blocking async mode returns immediately on main loop and pauses probing when pause_probe=True.
            engine.reset()
            lay_paused = engine.update(world, (0, 0, width, height), now=50.0, pause_probe=True)
            self.assertIsNone(engine._pending)
            self.assertEqual(lay_paused.active_anchors, ())
            engine.update(world, (0, 0, width, height), now=50.1, pause_probe=False)
            if engine._pending is not None:
                engine._pending.result(timeout=3.0)
            lay_async = engine.update(world, (0, 0, width, height), now=50.2, pause_probe=True)
            self.assertIn("hud", lay_async.active_anchors)
        finally:
            engine.close()

    def test_sidebar_and_fullscreen_close_invalidate_immediately(self):
        width, height = 1280, 720
        prior = ui_anchor.prior_layout((0, 0, width, height))
        gameplay = _make_hud_frame(width, height, hud_left_px=prior.hud_bar.x0)

        engine = ui_anchor.UiAnchorEngine(refresh_seconds=0.30)
        try:
            def _paste_scaled(canvas, tpl_name, dst_x, dst_y):
                master, ref_h = engine._master_templates[tpl_name]
                ratio = height / float(ref_h)
                scaled = cv2.resize(master, (max(4, round(master.shape[1] * ratio)), max(4, round(master.shape[0] * ratio))))
                th, tw = scaled.shape[:2]
                canvas[dst_y:dst_y + th, dst_x:dst_x + tw, :3] = scaled
                return dst_x, dst_y, dst_x + tw, dst_y + th

            # 1) KBM Equipment sidebar open -> closed 50ms later (well before refresh=0.30s and hold=1.60s)
            sidebar = gameplay.copy()
            sidebar[:, round(width - 0.63 * height):, :3] = (20, 18, 18)
            x0, y0, x1, y1 = _paste_scaled(
                sidebar, "sidebar_close.png",
                round(width - 0.031 * height), round(0.055 * height),
            )
            _paste_scaled(sidebar, "sort_btn.png", round(width - 0.633 * height), round(0.628 * height))

            lay_open = engine.update(sidebar, (0, 0, width, height), now=10.0, force=True)
            self.assertIn("sidebar", lay_open.active_anchors)
            self.assertIn("bag", lay_open.active_anchors)

            # Slight hover glow on [X] must NOT drop sidebar prematurely
            hovered = sidebar.copy()
            hovered[y0:y1, x0:x1, :3] = np.clip(hovered[y0:y1, x0:x1, :3].astype(np.int16) + 18, 0, 255).astype(np.uint8)
            lay_hover = engine.update(hovered, (0, 0, width, height), now=10.02, pause_probe=True)
            self.assertIn("sidebar", lay_hover.active_anchors)

            # Closing equipment screen must drop sidebar immediately on the very next frame
            lay_closed = engine.update(gameplay, (0, 0, width, height), now=10.05, pause_probe=True)
            self.assertNotIn("sidebar", lay_closed.active_anchors)
            self.assertNotIn("bag", lay_closed.active_anchors)
            hud_marks = hud_readout.read_hud(gameplay, sidebar_open=False, layout=lay_closed)
            self.assertTrue(any(m[3][0] == "life" for m in hud_marks))

            # 2) Stale in-flight async probe started before close must NOT resurrect sidebar after close
            engine.reset()
            engine.update(sidebar, (0, 0, width, height), now=20.0, force=True)
            # Launch an async probe on the sidebar frame, let it finish, then harvest on a gameplay frame.
            engine._last_probe_at = float("-inf")
            engine.update(sidebar, (0, 0, width, height), now=20.1, pause_probe=False)
            if engine._pending is not None:
                engine._pending.result(timeout=3.0)
            lay_after_stale = engine.update(gameplay, (0, 0, width, height), now=20.15, pause_probe=True)
            self.assertNotIn("sidebar", lay_after_stale.active_anchors)

            # 3) Forced probe on gameplay frame also clears sidebar cleanly
            engine.reset()
            engine.update(sidebar, (0, 0, width, height), now=30.0, force=True)
            lay_force_closed = engine.update(gameplay, (0, 0, width, height), now=30.1, force=True)
            self.assertNotIn("sidebar", lay_force_closed.active_anchors)

            # 4) Fullscreen Skill/Paragon close invalidates immediately on next frame
            fs = np.full((height, width, 4), (16, 16, 16, 255), dtype=np.uint8)
            _paste_scaled(fs, "fullscreen_close.png", width - round(0.048 * height), round(0.021 * height))
            engine.reset()
            lay_fs = engine.update(fs, (0, 0, width, height), now=40.0, force=True)
            self.assertEqual(lay_fs.ability_mode, "fullscreen")
            lay_fs_closed = engine.update(gameplay, (0, 0, width, height), now=40.05, pause_probe=True)
            self.assertEqual(lay_fs_closed.ability_mode, "")
            self.assertNotIn("abilities_fs", lay_fs_closed.active_anchors)

            # 5) Large HUD jump snaps immediately instead of lagging via EMA
            self.assertEqual(ui_anchor._smooth_int(400, 650), 650)
            self.assertEqual(ui_anchor._smooth_int(400, 402), 400)
        finally:
            engine.close()


if __name__ == "__main__":
    unittest.main()
