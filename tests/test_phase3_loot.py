import importlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

for _mod in ("cv2", "numpy"):
    if _mod in sys.modules and not hasattr(sys.modules[_mod], "__file__"):
        del sys.modules[_mod]

import cv2
import numpy as np

import bag_grid
import builds
import d2core
import loot_detector
import overlay
import tooltip_inspector
import win_ocr

for _m in (bag_grid, loot_detector, overlay, tooltip_inspector, win_ocr):
    if hasattr(_m, "cv2") and not hasattr(_m.cv2, "resize"):
        importlib.reload(_m)


class Phase3LootTests(unittest.TestCase):
    def test_win_ocr_normalize_and_recognize_synthetic_tooltip(self):
        self.assertEqual(win_ocr.normalize_ocr_text("物 品 强 度 800"), "物品强度 800")
        self.assertEqual(win_ocr.normalize_ocr_text("+ 18 · 5 ％ 暴 击 几 率"), "+18.5%暴击几率")

        img = np.full((120, 380, 4), (18, 18, 18, 255), dtype=np.uint8)
        cv2.putText(img, "Item Power 800", (16, 48), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (240, 240, 240, 255), 2, cv2.LINE_AA)
        cv2.putText(img, "+12.5% Cooldown Reduction", (16, 92), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (230, 230, 230, 255), 2, cv2.LINE_AA)
        engine = win_ocr.WinOcrEngine()
        try:
            lines = engine.recognize_lines(img)
        finally:
            engine.close()
        joined = " ".join(lines).lower()
        self.assertIn("800", joined)
        self.assertIn("reduction", joined)

    def test_find_tooltip_box_parse_and_evaluate(self):
        frame = np.full((720, 1280, 4), (140, 130, 120, 255), dtype=np.uint8)
        # Draw a Diablo-like dark tooltip card at x=620..860, y=180..470 beside cursor (890, 300)
        frame[180:470, 620:860, :3] = (18, 16, 16)
        cv2.rectangle(frame, (620, 180), (860, 470), (140, 110, 80), 2)
        for y in range(210, 430, 26):
            cv2.line(frame, (640, y), (810, y), (220, 215, 205), 2)

        box = tooltip_inspector.find_tooltip_box(frame, 880, 300)
        self.assertIsNotNone(box)
        bx, by, bw, bh = box
        self.assertTrue(200 <= bw <= 260)
        self.assertTrue(250 <= bh <= 310)

        lines = [
            "风暴分裂之手套",
            "先祖传奇手套",
            "物品强度 800",
            "★ +15.0% 攻击速度",
            "+12.0% 暴击几率",
            "+1,450 最大生命值",
            "释放技能时触发风暴分裂者的威能效果",
        ]
        parsed = tooltip_inspector.parse_tooltip(lines)
        self.assertEqual(parsed["item_power"], 800)
        self.assertEqual(parsed["rarity"], "legendary")
        self.assertEqual(parsed["ga_count"], 1)
        self.assertEqual(parsed["slot"], "gloves")
        self.assertIsNotNone(parsed["matched_aspect"])

        build_info = {
            "keys": {"affix_legendary_sorc_124_x2"},
            "names": {"风暴分裂者的威能"},
            "slot_affixes_zh": {"gloves": ("攻击速度", "暴击几率", "生命上限")},
            "slot_affixes_en": {"gloves": ("Attack Speed", "Critical Strike Chance", "Maximum Life")},
            "uniques": {"苍海法衣"},
        }
        verdict = tooltip_inspector.evaluate_tooltip(parsed, build_info, english=False)
        self.assertEqual(verdict["verdict"], "keep")
        self.assertIn("3/3", verdict["badge"])
        self.assertIn("★×1", verdict["badge"])

        junk_parsed = tooltip_inspector.parse_tooltip([
            "普通手套",
            "传奇手套",
            "物品强度 750",
            "+20% 荆棘伤害",
        ])
        junk_verdict = tooltip_inspector.evaluate_tooltip(junk_parsed, build_info, english=False)
        self.assertEqual(junk_verdict["verdict"], "junk")

    def test_d2core_affix_cleaning_and_build_gear_targets(self):
        self.assertEqual(d2core._clean_affix_desc("+[8.0 - 10.0]% 攻击速度"), "攻击速度")
        self.assertEqual(d2core._clean_affix_desc("+[981 - 1,225] 护甲值"), "护甲值")

        profile = {"items": {"0": "0:0", "1": "0:1"}}
        items = {
            "0:0": {
                "id": "Affix_legendary_druid_059_x2",
                "name": "汹涌风暴威能",
                "itemType": "Helm",
                "affixes_zh": ("智力", "生命上限", "冷却时间缩减"),
                "affixes_en": ("Intelligence", "Maximum Life", "Cooldown Reduction"),
            },
            "0:1": {
                "id": "Chest_Unique_Sorc_100_x2",
                "name": "苍海法衣",
                "itemType": "ChestArmor",
                "affixes_zh": ("智力",),
                "affixes_en": ("Intelligence",),
            },
        }
        slot_zh, slot_en, uniques = builds.build_gear_targets(profile, items)
        self.assertIn("helm", slot_zh)
        self.assertIn("冷却时间缩减", slot_zh["helm"])
        self.assertIn("Cooldown Reduction", slot_en["helm"])
        self.assertIn("苍海法衣", uniques)

    def test_bag_grid_caches_and_invalidates_on_pixel_change(self):
        gray = np.full((720, 1280), 25, dtype=np.uint8)
        x0, y0, x1, y1, rows, cols = bag_grid.bag_grid_bounds(1280, 720)
        cw, ch = (x1 - x0) / cols, (y1 - y0) / rows
        cx = round(x0 + 1.5 * cw)
        cy = round(y0 + 0.5 * ch)

        tracker = bag_grid.BagGridTracker()
        tracker.record(gray, (cx, cy), {"verdict": "junk", "color": "#ff8a7a", "short": "0/3"})
        marks = tracker.markers(gray)
        self.assertEqual(len(marks), 1)
        self.assertEqual(marks[0][3][0], "bag_grey")

        # Mutate the slot pixels (e.g., salvaged/moved) -> cached mask is evicted.
        gray[round(y0):round(y0 + ch), round(x0 + cw):round(x0 + 2 * cw)] = 210
        self.assertEqual(tracker.markers(gray), [])

    def test_tooltip_box_over_dark_bag_panel_and_d2core_zh_affixes(self):
        # 1. Tooltip overlapping dark right-side Inventory panel with warm rarity top header
        img = np.full((720, 1280, 4), (80, 88, 95, 255), dtype=np.uint8)
        img[:, 820:1280] = (18, 19, 21, 255)
        tx, ty, tw, th = 680, 160, 290, 420
        img[ty:ty + th, tx:tx + tw] = (16, 15, 17, 255)
        img[ty + 2:ty + 56, tx + 2:tx + tw - 2] = (24, 48, 96, 255)
        cv2.rectangle(img, (tx, ty), (tx + tw, ty + th), (95, 90, 82, 255), 1)
        for dy in (22, 40, 75, 98, 122, 150, 175, 200, 230, 260, 295, 330, 365):
            cv2.putText(img, "Sample Affix Line +85", (tx + 16, ty + dy), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (220, 215, 205, 255), 1)
        box = tooltip_inspector.find_tooltip_box(img, 1000, 480)
        self.assertIsNotNone(box)
        self.assertLessEqual(box[1], 170)
        self.assertGreaterEqual(box[3], 390)

        # 2. Semi-transparent tooltip (bright=60) over bright town floor
        img2 = np.full((720, 1280, 4), (130, 145, 160, 255), dtype=np.uint8)
        tx2, ty2, tw2, th2 = 560, 180, 290, 360
        img2[ty2:ty2 + th2, tx2:tx2 + tw2] = (54, 56, 60, 255)
        img2[ty2 + 2:ty2 + 52, tx2 + 2:tx2 + tw2 - 2] = (35, 65, 115, 255)
        cv2.rectangle(img2, (tx2, ty2), (tx2 + tw2, ty2 + th2), (95, 90, 82, 255), 1)
        for dy in (22, 40, 75, 98, 122, 150, 175, 200, 230):
            cv2.putText(img2, "Sample Affix Line +85", (tx2 + 16, ty2 + dy), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (230, 225, 215, 255), 1)
        self.assertIsNotNone(tooltip_inspector.find_tooltip_box(img2, 870, 450))

        # 3. D2Core Chinese modifiers and Focus ('法器') slot matching
        parsed = tooltip_inspector.parse_tooltip([
            "先祖传奇法器",
            "物品强度 800",
            "+108 智力",
            "+45.0% 伤害",
            "+32.0% 易伤伤害",
        ])
        self.assertEqual(parsed["slot"], "offhand")
        verdict = tooltip_inspector.evaluate_tooltip(
            parsed,
            {"slot_affixes_zh": {"offhand": ("点智力", "x 全伤害增倍", "x 易伤伤害增倍")}},
            english=False,
        )
        self.assertEqual(verdict["verdict"], "keep")
        self.assertIn("3/3", verdict["badge"])

        # 4. Hover-glow shift keeps bag mask cached when mouse leaves slot
        gray_hover = np.full((720, 1280), 35, dtype=np.uint8)
        x0, y0, x1, y1, rows, cols = bag_grid.bag_grid_bounds(1280, 720)
        cw, ch = (x1 - x0) / cols, (y1 - y0) / rows
        cx = round(x0 + 2.5 * cw)
        cy = round(y0 + 1.5 * ch)
        tracker = bag_grid.BagGridTracker()
        tracker.record(gray_hover, (cx, cy), {"verdict": "junk", "color": "#ff8a7a", "short": "0/3"})
        gray_unhovered = np.full((720, 1280), 25, dtype=np.uint8)
        self.assertEqual(len(tracker.markers(gray_unhovered)), 1)

    def test_ground_loot_detector_and_overlay_render_phase3_markers(self):
        frame = np.full((720, 1280, 4), (90, 95, 95, 255), dtype=np.uint8)
        # Mythic purple ground label bar inside playfield
        frame[260:282, 460:610, :3] = (18, 14, 18)
        cv2.putText(frame, "MYTHIC", (472, 278), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (235, 100, 225), 2)
        marks = loot_detector.detect_ground_loot(frame)
        self.assertTrue(any(m[3][0] == "loot" and m[3][4] == "mythic" for m in marks))

        ov = overlay.Overlay()
        try:
            ov.render((0, 0, 1280, 720), [
                (400, 200, 12, ("tooltip_badge", "★×1 · 3/3 · 推荐保留", "#76e86b")),
                (900, 430, 10, ("bag_grey", 32, 36)),
                (940, 430, 10, ("bag_badge", 32, 36, "#76e86b", "3/3")),
                *marks,
            ])
            self.assertTrue(ov.visible)
        finally:
            ov.close()


if __name__ == "__main__":
    unittest.main()
