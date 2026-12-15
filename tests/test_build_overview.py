from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import build_window


class BuildOverviewFormatTests(unittest.TestCase):
    def test_humanize_build_label(self):
        self.assertEqual(build_window.humanize_build_label("fire-bolt"), "Fire Bolt")
        self.assertEqual(build_window.humanize_build_label("Skill_Fireball"), "Fireball")
        self.assertEqual(build_window.humanize_build_label("火焰弹"), "火焰弹")
        self.assertEqual(build_window.humanize_build_label(""), "")

    def test_overview_segments_are_sectioned_and_readable(self):
        profile = {
            "skillBar": ["fire-bolt", "Skill_Teleport"],
            "specialization": ["Enchantment"],
            "talismans": ["Horadric Seal"],
            "items": {"helm": "1", "chest": "2"},
        }
        items = {
            "1": {"id": "unique_helm_harlequin", "name": "Harlequin Crest", "tracked": True},
            "2": {
                "id": "Legendary_Chest",
                "name": "Aspect of Disobedience",
                "legendaryPower": {"nid": 42},
                "tracked": True,
            },
        }
        skill_data = {"fire-bolt": 1, "fireball": 5, "unused": 0}
        paragon_data = [{
            "index": 1,
            "name_zh": "附魔师",
            "name_en": "Enchanter",
            "rotation": 2,
            "legendary_zh": ("附魔师",),
            "legendary_en": ("Enchanter",),
            "glyphs_zh": ("娴熟",),
            "glyphs_en": ("Adept",),
            "nodes": {"n1": 1, "n2": 1},
        }]
        segments = build_window.build_overview_segments(
            profile,
            items,
            english=False,
            skill_data=skill_data,
            paragon_data=paragon_data,
        )
        text = "".join(chunk for _tag, chunk in segments)
        self.assertIn("技能栏", text)
        self.assertIn("1. Fire Bolt", text)
        self.assertIn("2. Teleport", text)
        self.assertIn("专精", text)
        self.assertIn("护身符", text)
        self.assertIn("技能节点 / 点数", text)
        self.assertIn("Fireball", text)
        self.assertIn("× 5", text)
        self.assertIn("巅峰盘计划", text)
        self.assertNotIn("n1", text)
        self.assertIn("关注的威能与暗金", text)
        self.assertIn("头盔", text)
        self.assertTrue(any(tag == "section" for tag, _ in segments))
        self.assertTrue(any(tag == "item" for tag, _ in segments))


if __name__ == "__main__":
    unittest.main()
