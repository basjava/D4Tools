import json
from pathlib import Path
import sys
import types
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


def _install_cv_stubs():
    for name in ("cv2", "numpy", "mss"):
        if name not in sys.modules:
            sys.modules[name] = types.ModuleType(name)


_install_cv_stubs()
import helltides_data  # noqa: E402
import world_data  # noqa: E402


class HelltideBundleTests(unittest.TestCase):
    def test_parse_bundle_extracts_all_marker_types(self):
        payload = [
            {
                "id": "fractured_peaks",
                "url": "/images/map/fractured_peaks.png",
                "width": 1000,
                "height": 800,
                "hellworms": [
                    {"id": "w1", "coords": {"lat": 100, "lng": 200}},
                    {"id": "w_oob", "coords": {"lat": 900, "lng": 200}},
                ],
                "chests": [
                    {"id": "c1", "type": "mystery", "coords": {"lat": 250, "lng": 300}},
                    {"id": "c2", "type": "living_steel", "coords": {"lat": 350, "lng": 400}},
                ],
                "events": [{"id": "e1", "coords": {"lat": 500, "lng": 600}}],
                "accursedRituals": [{"id": "r1", "coords": {"lat": 700, "lng": 750}}],
            }
        ]
        script = f'const x = JSON.parse(`{json.dumps(payload, separators=(",", ":"))}`);'
        regions = helltides_data.parse_bundle(script)
        self.assertEqual(len(regions), 1)
        markers = regions[0]["markers"]
        self.assertEqual(markers["worm"], [[200, 700]])
        self.assertEqual(markers["chest_mystery"], [[300, 550]])
        self.assertEqual(markers["chest_steel"], [[400, 450]])
        self.assertEqual(markers["helltide_event"], [[600, 300]])
        self.assertEqual(markers["ritual"], [[750, 100]])

    def test_world_data_regions_and_counts(self):
        self.assertEqual(set(world_data.WORLD_EVENTS), set(world_data.REGION_SCALE))
        self.assertEqual(set(world_data.CELLARS), set(world_data.REGION_SCALE))
        self.assertGreater(sum(len(v) for v in world_data.WORLD_EVENTS.values()), 100)
        self.assertGreater(sum(len(v) for v in world_data.CELLARS.values()), 100)
        for pts in (*world_data.WORLD_EVENTS.values(), *world_data.CELLARS.values()):
            for x, y in pts:
                self.assertGreater(x, 0)
                self.assertGreater(y, 0)


if __name__ == "__main__":
    unittest.main()
