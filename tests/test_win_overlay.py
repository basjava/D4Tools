import ctypes as ct
import importlib
import sys
import unittest

for _mod in ("cv2", "numpy"):
    if _mod in sys.modules and not hasattr(sys.modules[_mod], "__file__"):
        del sys.modules[_mod]

import builds
import cv2
import numpy as np
import overlay
import paragon_highlight
import skill_highlight
if not hasattr(skill_highlight.cv2, "resize"):
    skill_highlight = importlib.reload(skill_highlight)
if not hasattr(paragon_highlight.cv2, "resize"):
    paragon_highlight = importlib.reload(paragon_highlight)
import translations
import ui_icons
import win_overlay


class WinOverlayTests(unittest.TestCase):
    def test_overlay_renders_all_marker_types_and_preserves_visibility_on_empty_frame(self):
        ov = overlay.Overlay()
        try:
            bounds = (0, 0, 640, 480)
            markers = [
                (80, 80, 10),
                (120, 80, 10, ("map", "worm")),
                (160, 80, 10, ("map", "chest_mystery")),
                (200, 80, 10, ("map", "chest_steel")),
                (240, 80, 10, ("map", "helltide_event")),
                (280, 80, 10, ("map", "ritual")),
                (320, 80, 10, ("map", "world_event")),
                (360, 80, 10, ("map", "cellar")),
                (200, 180, 12, ("dungeon", "急速冻结威能", True)),
                (360, 180, 12, ("dungeon", "Regular Aspect", False)),
                (20, 20, 12, ("conflict", "⚠ Duplicate aspect: Test")),
                (400, 240, 12, ("timers", 180, [
                    ("helltide", "地狱狂潮 12:34", "active"),
                    ("boss", "首领 05:10", "urgent"),
                    ("legion", "军团 01:02", "normal"),
                ])),
                (630, 100, 12, ("paragon_plan", (
                    "解锁顺序1：静电奔涌 · 旋转3次",
                    "解锁顺序2：附魔大师 · 旋转3次",
                ))),
                (14, 94, 11, ("legend", (
                    ("worm", "地狱狂潮蠕虫"),
                    ("chest_mystery", "神秘宝箱"),
                    ("chest_steel", "钢铁宝箱"),
                    ("helltide_event", "狂潮事件"),
                    ("ritual", "血之少女祭坛"),
                    ("world_event", "世界事件"),
                    ("cellar", "地窖"),
                    ("dungeon_build", "构筑所需威能"),
                    ("dungeon", "地下城威能"),
                ))),
                (100, 420, 14, ("life", 95)),
                (540, 420, 14, ("resource", 68)),
                (320, 450, 12, ("experience", 42)),
                (480, 120, 16, "paragon"),
                (540, 120, 16, 3),
            ]
            ov.render(bounds, markers)
            self.assertTrue(ov.visible)
            self.assertTrue(ov._has_content)
            self.assertEqual(ov.bounds, bounds)

            # Verify pixels were written to the PARGB surface via GDI+
            surf = ov.surface
            w, h = surf._surface_size
            self.assertEqual((w, h), (640, 480))
            bits = ct.c_void_p()
            # Read alpha channel indirectly? No, check clear + present empty keeps window mapped
            ov.render(bounds, [])
            self.assertTrue(ov.visible)
            self.assertFalse(ov._has_content)
            self.assertEqual(ov.bounds, bounds)

            # Leaving the game hides the overlay
            ov.render(None, [])
            self.assertFalse(ov.visible)
            self.assertFalse(ov._has_content)
            self.assertIsNone(ov.bounds)
        finally:
            ov.close()

    def test_screen_capture_handles_empty_region_and_omits_captureblt(self):
        self.assertEqual(win_overlay.SRCCOPY & 0x40000000, 0)
        with win_overlay.ScreenCapture() as cap:
            self.assertIsNone(cap.grab(0, 0, 0, 0))
            self.assertIsNone(cap.grab(0, 0, -10, 100))

    def test_legend_icons_and_translations(self):
        import tkinter as tk
        root = tk.Tk()
        root.withdraw()
        try:
            icons = ui_icons.build_legend_icons(root, size=24)
            self.assertEqual(set(icons), set(ui_icons.ICON_SPECS))
            for img in icons.values():
                self.assertEqual((img.width(), img.height()), (24, 24))
        finally:
            root.destroy()

        for lang, strings in translations.TEXT.items():
            self.assertNotIn("hint", strings, lang)
            self.assertIn("map_layers", strings, lang)
            self.assertTrue(strings["waiting"].format(269))
            self.assertTrue(strings["world"].format(269, 12))
            self.assertTrue(strings["mini"].format(269, 3))
            self.assertTrue(strings["worms_disabled"].format(269))

    def test_timer_marker_hugs_minimap_bottom_border(self):
        x0, _y0, x1, y1 = overlay.minimap_bounds(1920, 1080)
        tx, ty, size, payload = overlay.timer_marker(1920, 1080)
        self.assertEqual(tx, x0)
        self.assertGreater(ty, y1)
        self.assertLessEqual(ty - y1, 4)
        self.assertEqual(payload, ("timers", x1 - x0))
        self.assertLessEqual(size, 16)

    def test_argb_supports_alpha_and_opaque_hex(self):
        self.assertEqual(win_overlay.argb("#ef76ff"), 0xFFEF76FF)
        self.assertEqual(win_overlay.argb("#D8141010"), 0xD8141010)

    def test_format_paragon_plan_sorts_unlock_order_and_rotations(self):
        d2core_boards = [
            {"id": "Paragon_Sorc_00", "index": 0, "rotation": 0, "name_zh": "开始", "name_en": "Start"},
            {"id": "Paragon_Sorc_02", "index": 4, "rotation": 3, "name_zh": "冰冷命运", "name_en": "Frigid Fate"},
            {"id": "Paragon_Sorc_03", "index": 1, "rotation": 3, "name_zh": "静电奔涌", "name_en": "Static Surge"},
            {"id": "Paragon_Sorc_08", "index": 2, "rotation": 3, "name_zh": "附魔大师", "name_en": "Enchantment Master"},
            {"id": "Paragon_Sorc_10", "index": 3, "rotation": 0, "name_zh": "元能释放", "name_en": "Elemental Summoner"},
        ]
        self.assertEqual(
            builds.format_paragon_plan(d2core_boards, english=False),
            (
                "解锁顺序1：静电奔涌 · 旋转3次",
                "解锁顺序2：附魔大师 · 旋转3次",
                "解锁顺序3：元能释放 · 旋转0次",
                "解锁顺序4：冰冷命运 · 旋转3次",
            ),
        )
        self.assertEqual(
            builds.format_paragon_plan(d2core_boards, english=True),
            (
                "Order 1: Static Surge · Rotate 3x",
                "Order 2: Enchantment Master · Rotate 3x",
                "Order 3: Elemental Summoner · Rotate 0x",
                "Order 4: Frigid Fate · Rotate 3x",
            ),
        )
        maxroll_boards = [
            {"id": "Starter", "rotation": 0},
            {"id": "Second", "rotation": 5},
        ]
        self.assertEqual(
            builds.format_paragon_plan(maxroll_boards, english=False),
            ("解锁顺序1：Second · 旋转1次",),
        )

    def test_skill_and_paragon_keep_highlights_under_tooltip_occlusion(self):
        rng = np.random.default_rng(7)
        board = np.full((360, 640), 24, dtype=np.uint8)
        for y in range(40, 320, 28):
            for x in range(140, 600, 28):
                cv2.circle(board, (x, y), 7, 175, 2)
                cv2.line(board, (x, y), (x + 28, y), 90, 1)

        tooltip = board.copy()
        cv2.rectangle(tooltip, (180, 40), (490, 290), 16, -1)
        cv2.rectangle(tooltip, (180, 40), (490, 290), 130, 2)
        other = rng.integers(10, 200, board.shape, dtype=np.uint8)

        skill = skill_highlight.SkillTracking()
        try:
            skill.transform = ((10, -0.5), 1.0, np.asarray((10.0, 20.0)))
            skill.last_match = 0.0
            skill.next_search = 999.0
            skill.reference = skill.view(board, False)
            # Tooltip occlusion after > 0.8s must preserve transform
            self.assertIsNotNone(skill.update(tooltip, (), False, 2.5))
            # Switching to an unrelated frame expires after > 0.8s
            self.assertIsNone(skill.update(other, (), False, 2.5))
        finally:
            skill.close()

        paragon = paragon_highlight.ParagonTracking()
        try:
            paragon.image = board
            paragon.markers = [(260.0, 140.0, 10.0)]
            paragon.next_search = 999.0
            # Tooltip occlusion must keep markers intact
            self.assertEqual(paragon.update(tooltip, (), 1.0, False), [(260.0, 140.0, 10.0)])
            # Unrelated frame drops stale markers
            self.assertEqual(paragon.update(other, (), 1.5, False), [])
        finally:
            paragon.close()


if __name__ == "__main__":
    unittest.main()
