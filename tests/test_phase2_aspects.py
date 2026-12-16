from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import aspects_data
import builds


class AspectAndGearAuditTests(unittest.TestCase):
    def test_lookup_aspect_by_key_nid_and_name(self):
        hit = aspects_data.lookup_aspect(key="Affix_legendary_barb_001")
        self.assertIsNotNone(hit)
        self.assertEqual(hit[1], 578706)
        self.assertEqual(hit[2], "狂暴撕裂之威能")
        self.assertEqual(hit[3], "Aspect of Berserk Ripping")

        by_nid = aspects_data.lookup_aspect(nid=578706)
        self.assertEqual(by_nid, hit)

        by_zh = aspects_data.lookup_aspect(name="狂暴撕裂之威能")
        self.assertEqual(by_zh, hit)

        by_short = aspects_data.lookup_aspect(key="legendary_barb_001")
        self.assertEqual(by_short, hit)

    def test_clean_aspect_search(self):
        self.assertEqual(aspects_data.clean_aspect_search("狂暴撕裂之威能", english=False), "狂暴撕裂")
        self.assertEqual(aspects_data.clean_aspect_search("裂冰威能", english=False), "裂冰")
        self.assertEqual(
            aspects_data.clean_aspect_search("Aspect of Berserk Ripping", english=True),
            "Berserk Ripping",
        )
        self.assertEqual(
            aspects_data.clean_aspect_search("Aspect of the Protector", english=True),
            "Protector",
        )
        self.assertEqual(
            aspects_data.clean_aspect_search("Recharging Aspect", english=True),
            "Recharging",
        )

    def test_gear_audit_detects_duplicate_legendary_aspects(self):
        profile = {
            "items": {
                "Head": "0:Head",
                "Neck": "0:Neck",
                "Ring1": "0:Ring1",
                "Ring2": "0:Ring2",
            }
        }
        items = {
            "0:Head": {"id": "Helm_Unique_Generic_001", "name": "Harlequin Crest", "tracked": True},
            "0:Neck": {"id": "Affix_legendary_barb_001", "name": "狂暴撕裂之威能", "tracked": True},
            "0:Ring1": {"id": "maxroll_ring", "name": "Ring", "legendaryPower": {"nid": 578706, "name": "Aspect of Berserk Ripping"}},
            "0:Ring2": {"id": "Affix_legendary_generic_036", "name": "违抗之威能", "tracked": True},
        }
        entries, duplicates = builds.gear_audit(profile, items)
        self.assertEqual(duplicates, {"affix_legendary_barb_001"})
        by_slot = {e["slot"]: e for e in entries}
        self.assertFalse(by_slot["Head"]["duplicate"])
        self.assertTrue(by_slot["Neck"]["duplicate"])
        self.assertTrue(by_slot["Ring1"]["duplicate"])
        self.assertFalse(by_slot["Ring2"]["duplicate"])

        keys, nids, names = builds.build_aspect_targets(profile, items)
        self.assertIn("affix_legendary_barb_001", keys)
        self.assertIn(578706, nids)
        self.assertIn("狂暴撕裂之威能", names)


if __name__ == "__main__":
    unittest.main()
