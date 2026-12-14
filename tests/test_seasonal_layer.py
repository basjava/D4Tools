"""Seasonal map pack loader (PRD F-12)."""
from pathlib import Path
import json
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import seasonal_data


class SeasonalLayerTests(unittest.TestCase):
    def setUp(self):
        seasonal_data.clear_cache()

    def tearDown(self):
        seasonal_data.clear_cache()

    def test_bundled_example_pack_loads(self):
        packs = seasonal_data.load_seasonal_packs(force=True)
        self.assertTrue(any(pack["id"] == "example_season" for pack in packs))
        by_region = seasonal_data.markers_by_region(hour=12)
        self.assertTrue(any(kind == "seasonal" for _x, _y, kind in by_region["fractured_peaks"]))
        self.assertTrue(any(kind == "seasonal" for _x, _y, kind in by_region["nahantu"]))

    def test_hour_filter_and_user_pack_override_dir(self):
        with tempfile.TemporaryDirectory() as folder:
            user_dir = Path(folder)
            payload = {
                "id": "hour_pack",
                "version": "1",
                "markers": [
                    {"region": "kehjistan", "x": 11.0, "y": 22.0, "kind": "seasonal", "hours": [3]},
                    {"region": "kehjistan", "x": 33.0, "y": 44.0, "kind": "seasonal"},
                ],
            }
            (user_dir / "hour_pack.json").write_text(json.dumps(payload), encoding="utf-8")
            with patch.object(seasonal_data, "seasonal_search_dirs", return_value=(user_dir,)):
                seasonal_data.clear_cache()
                at_three = seasonal_data.markers_by_region(hour=3)
                at_four = seasonal_data.markers_by_region(hour=4)
            self.assertEqual(len(at_three["kehjistan"]), 2)
            self.assertEqual(len(at_four["kehjistan"]), 1)
            self.assertEqual(at_four["kehjistan"][0][:2], (33.0, 44.0))

    def test_invalid_markers_are_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            user_dir = Path(folder)
            payload = {
                "id": "bad_pack",
                "markers": [
                    {"region": "nowhere", "x": 1, "y": 2},
                    {"region": "scosglen", "x": "nope", "y": 2},
                    {"region": "scosglen", "x": 100, "y": 200, "kind": "seasonal"},
                ],
            }
            (user_dir / "bad.json").write_text(json.dumps(payload), encoding="utf-8")
            with patch.object(seasonal_data, "seasonal_search_dirs", return_value=(user_dir,)):
                seasonal_data.clear_cache()
                markers = seasonal_data.markers_by_region(hour=1)["scosglen"]
            self.assertEqual(markers, [(100.0, 200.0, "seasonal")])


if __name__ == "__main__":
    unittest.main()
