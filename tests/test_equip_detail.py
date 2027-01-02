from pathlib import Path
import sys
import tempfile
import unittest

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import build_cache
import builds
import overlay


class EquipDetailCardTests(unittest.TestCase):
    def test_sidebar_panel_data_extracts_base_temper_ga_and_mw(self):
        profile = {"name": "Test", "items": {"0": "0:0", "1": "0:1"}}
        items = {
            "0:0": {
                "id": "Affix_legendary_druid_059_x2",
                "name": "汹涌风暴威能",
                "itemType": "Helm",
                "rarity": "legendary",
                "quality": 25,
                "sockets_zh": "巨型黄宝石×2",
                "sockets_en": "Grand Topaz x2",
                "affix_details_zh": (
                    ("点智力", "base", False, 0, (1, 6)),
                    ("冷却时间缩减", "base", True, 2, (4,)),
                    ("生命上限", "temper", False, 1, ()),
                ),
                "affix_details_en": (
                    ("Intelligence", "base", False, 0, (1, 6)),
                    ("Cooldown Reduction", "base", True, 2, (4,)),
                    ("Maximum Life", "temper", False, 1, ()),
                ),
            },
            # Legacy item without affix_details still degrades cleanly to base affixes.
            "0:1": {
                "id": "Chest_Unique_Sorc_100",
                "name": "苍海法衣",
                "itemType": "ChestArmor",
                "rarity": "unique",
                "affixes_zh": ("至暴风雪", "护甲值"),
                "affixes_en": ("to Blizzard", "Armor"),
            },
        }
        panel_zh = builds.build_sidebar_panel_data(profile, items, english=False)
        self.assertIn("slot_details", panel_zh)
        helm = panel_zh["slot_details"]["helm"]
        self.assertEqual(helm["slot_label"], "头盔")
        self.assertEqual(helm["quality"], 25)
        self.assertEqual(helm["base"], (("点智力", False, 0, (1, 6)), ("冷却时间缩减", True, 2, (4,))))
        self.assertEqual(helm["temper"], (("生命上限", False, 1, ()),))
        self.assertEqual(helm["sockets"], "巨型黄宝石×2")

        chest = panel_zh["slot_details"]["chest"]
        self.assertEqual(chest["base"], (("至暴风雪", False, 0, ()), ("护甲值", False, 0, ())))
        self.assertEqual(chest["temper"], ())

        # Verify build_cache v2 persists and restores affix_details tuples cleanly.
        with tempfile.TemporaryDirectory() as tmp:
            hist = Path(tmp) / "build-history.json"
            self.assertTrue(build_cache.save_cached_build(hist, "https://example.test/bd", "Test", [profile], items))
            loaded = build_cache.load_cached_build(hist, "https://example.test/bd")
            self.assertIsNotNone(loaded)
            _name, _profs, restored_items = loaded
            self.assertEqual(restored_items["0:0"]["affix_details_zh"], items["0:0"]["affix_details_zh"])

    def test_detect_selected_equip_slot_focus_border_and_cursor(self):
        width, height = 1920, 1080
        frame = np.full((height, width, 4), (24, 22, 22, 255), dtype=np.uint8)
        self.assertIsNone(overlay.detect_selected_equip_slot(frame, width, height, cursor=(100, 100)))

        # Cursor hover directly on Amulet slot (active mouse movement)
        amu_cx = round(width - height * 0.056)
        amu_cy = round(height * 0.205)
        self.assertEqual(
            overlay.detect_selected_equip_slot(frame, width, height, cursor=(amu_cx, amu_cy), cursor_active=True),
            "amulet",
        )
        # Stale parked mouse cursor during controller navigation must NOT falsely trigger
        # when the slot under the cursor has no selection highlight.
        self.assertIsNone(
            overlay.detect_selected_equip_slot(frame, width, height, cursor=(amu_cx, amu_cy), cursor_active=False),
        )

        # Bright 4-sided controller focus border on all 10 slots (with ±3px offset tolerance
        # and mouse cursor parked on a different slot!)
        for slot_key, rx0, y0f, rx1, y1f in overlay._EQUIP_SLOT_BOXES:
            test_frame = np.full((height, width, 4), (24, 22, 22, 255), dtype=np.uint8)
            sx0 = round(width - height * rx0) + 3
            sx1 = round(width - height * rx1) + 3
            sy0 = round(height * y0f) - 2
            sy1 = round(height * y1f) - 2
            # Warm-ivory controller focus border BGR = (196, 204, 227)
            cv2.rectangle(test_frame, (sx0, sy0), (sx1, sy1), (196, 204, 227, 255), 3)
            self.assertEqual(
                overlay.detect_selected_equip_slot(
                    test_frame, width, height, cursor=(amu_cx, amu_cy), cursor_active=False
                ),
                slot_key,
            )

        # Stacked Ancestral items with bright white top shimmer beams & corner flares
        # must NOT falsely trigger selection (regression for 4K flickering card).
        anc_frame = np.full((height, width, 4), (24, 22, 22, 255), dtype=np.uint8)
        for slot_key, rx0, y0f, rx1, y1f in overlay._EQUIP_SLOT_BOXES[:5]:
            sx0 = round(width - height * rx0)
            sx1 = round(width - height * rx1)
            sy0 = round(height * y0f)
            sy1 = round(height * y1f)
            # Bright white top banner + upper corner flares (typical Ancestral shimmer)
            cv2.rectangle(anc_frame, (sx0, sy0), (sx1, sy0 + 6), (230, 230, 235, 255), -1)
            cv2.rectangle(anc_frame, (sx0, sy0), (sx0 + 4, sy0 + round((sy1 - sy0) * 0.18)), (220, 220, 225, 255), -1)
            cv2.rectangle(anc_frame, (sx1 - 4, sy0), (sx1, sy0 + round((sy1 - sy0) * 0.18)), (220, 220, 225, 255), -1)
        self.assertIsNone(
            overlay.detect_selected_equip_slot(anc_frame, width, height, cursor=(100, 100), cursor_active=False)
        )

    def test_draw_equip_detail_card_renders_without_error(self):
        ov = overlay.Overlay()
        try:
            ov.surface.ensure_surface(1280, 720)
            ov.surface.clear()
            detail = {
                "slot_key": "gloves",
                "slot_label": "手套",
                "name": "风暴分裂者的威能",
                "rarity": "legendary",
                "sockets": "巨型黄宝石×2",
                "quality": 25,
                "base": (("攻击速度", False, 0, (1,)), ("持续性伤害增倍", True, 2, (1, 6))),
                "temper": (("持续性伤害", True, 1, ()),),
                "transfigured": "风暴之力",
            }
            ov._draw_equip_detail_card(1280, 720, 9, detail, english=False)
            self.assertIsNotNone(ov.surface._dirty)
            ov.surface.clear()
            ov._draw_equip_detail_card(1280, 720, 9, detail, english=True)
            self.assertIsNotNone(ov.surface._dirty)
        finally:
            ov.close()


if __name__ == "__main__":
    unittest.main()
