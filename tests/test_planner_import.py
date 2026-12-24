"""Parser tests for Mobalytics and InfinityBuilds. The WebView2 window is not opened."""
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import builds
from planner_import import (
    BrowserImportError,
    SKILL_X_SCALE,
    SKILL_Y_SCALE,
    browser_build_host,
    fetch_browser_build,
    parse_planner_capture,
    response_worth_capturing,
)


def _catalog():
    skills = [
        {
            "id": f"sorcerer::skill-{index}",
            "powerName": f"Skill{index}",
            "x": 1000 + index * 80,
            "y": -2200 - index * 40,
            "isRoot": True,
            "nodeKind": "skill",
        }
        for index in range(8)
    ]
    paragon_nodes = {
        "paragon-board::paragon-sorc-00::10": {
            "id": "paragon-board::paragon-sorc-00::10",
            "nodeType": "normal",
            "position": {"x": 10, "y": 6},
            "label": "Gate",
        },
        "paragon-board::paragon-sorc-00::11": {
            "id": "paragon-board::paragon-sorc-00::11",
            "nodeType": "normal",
            "position": {"x": 11, "y": 6},
            "label": "Neighbor",
        },
        "paragon-board::paragon-sorc-01::20": {
            "id": "paragon-board::paragon-sorc-01::20",
            "nodeType": "legendary",
            "position": {"x": 5, "y": 15},
            "label": "Enchanter",
        },
    }
    return {
        "layouts": {"sorcerer": skills},
        "boards": [
            {
                "id": "paragon-board::paragon-sorc-00",
                "slug": "start",
                "label": "Start",
                "classId": "sorcerer",
                "isEntryBoard": True,
                "nodeIds": [
                    "paragon-board::paragon-sorc-00::10",
                    "paragon-board::paragon-sorc-00::11",
                ],
            },
            {
                "id": "paragon-board::paragon-sorc-01",
                "slug": "enchantment-master",
                "label": "Enchantment Master",
                "classId": "sorcerer",
                "isEntryBoard": False,
                "nodeIds": ["paragon-board::paragon-sorc-01::20"],
            },
        ],
        "paragon_nodes": paragon_nodes,
        "glyphs": {"glyph-exploit": "Exploit"},
        "items": {"item-chest": {"id": "item-chest", "label": "Raiment", "rarity": "legendary"}},
        "aspects": {"aspect-channeling": "Aspect of Channeling"},
        "affixes": {"affix-life": "Maximum Life"},
        "charms": {"charm-1": "Searing Charm"},
    }


def _flight(payload):
    encoded = json.dumps(payload, separators=(",", ":"))
    return "self.__next_f.push(" + json.dumps([1, encoded]) + ")"


class PlannerImportTests(unittest.TestCase):
    def test_infinity_late_flight_record_keeps_class_title_and_skill_ranks(self):
        variant = {
            "name": "BiS", "gear": [],
            "skills": {"skills": {"sorcerer::skill-0": 2},
                       "order": ["sorcerer::skill-0"] * 2},
        }
        record = "ab:" + json.dumps({
            "title": "测试构筑", "classId": "sorcerer", "variants": [variant],
        }, separators=(",", ":")) + "\n"
        script = "self.__next_f.push(" + json.dumps([1, record]) + ")"
        scripts = [_flight({"placeholder": i}) for i in range(10)]
        scripts += [_flight({"variants": {"addVariant": "添加变体"}}), script]
        title, profiles, _ = parse_planner_capture(
            "https://infinitybuilds.gg/zh/builds/test", {"scripts": scripts}, _catalog())
        self.assertEqual(title, "测试构筑")
        self.assertEqual(len(profiles[0]["screenNodes"]), 8)
        ranks = profiles[0]["skillTree"]["steps"][0]["data"]
        self.assertEqual(ranks, {"sorcerer::skill-0": 2})

    def test_infinity_split_flight_record(self):
        record = 'a:{"classId":"rogue","title":"游侠","variants":[{"name":"速刷","gear":[]}]}\n'
        scripts = ["self.__next_f.push(" + json.dumps([1, part]) + ")"
                   for part in (record[:-8], record[-8:])]
        title, profiles, _ = parse_planner_capture(
            "https://infinitybuilds.gg/zh/builds/test", {"scripts": scripts})
        self.assertEqual((title, profiles[0]["name"]), ("游侠", "速刷"))

    def test_host_and_response_filters(self):
        self.assertEqual(
            browser_build_host("https://mobalytics.gg/diablo-4/builds/sorcerer/ball"),
            "mobalytics",
        )
        self.assertEqual(
            browser_build_host("https://www.infinitybuilds.gg/en/builds/barbarian-fL8P6vVSqI"),
            "infinitybuilds",
        )
        self.assertIsNone(browser_build_host("http://mobalytics.gg/diablo-4/builds/sorcerer/ball"))
        self.assertIsNone(browser_build_host("https://example.com/diablo-4/builds/sorcerer/ball"))
        self.assertIsNone(browser_build_host("https://mobalytics.gg/"))
        self.assertFalse(response_worth_capturing("https://cdn.example/a.png", "x" * 20))
        self.assertTrue(response_worth_capturing(
            "https://mobalytics.gg/api/build",
            '{"buildVariants": {"values": [{"id": "a"}]}}',
        ))

    def test_mobalytics_preloaded_state_keeps_gear_skill_and_paragon(self):
        variant = {
            "id": "v1",
            "genericBuilder": {"slots": [
                {
                    "gameSlotSlug": "helm",
                    "gameEntity": {
                        "type": "uniqueItems",
                        "title": "Harlequin Crest",
                        "modifiers": {"gearStats": [{"id": "maximum-life"}]},
                    },
                },
                {
                    "gameSlotSlug": "chest-armor",
                    "gameEntity": {
                        "type": "aspects",
                        "entity": {"title": "Aspect of Disobedience"},
                        "modifiers": {"gearStats": [{"id": "armor"}]},
                    },
                },
                {"gameSlotSlug": "seal", "gameEntity": {"type": "seals", "title": "Horadric Seal"}},
            ]},
            "paragon": {
                "nodes": [
                    {"slug": "sorcerer-starter-board-x10-y6"},
                    {"slug": "sorcerer-enchantment-master-x5-y15"},
                ],
                "boards": [
                    {"board": {"slug": "sorcerer-starter-board"}, "glyph": {"slug": "exploit"}, "rotation": 90},
                    {"board": {"slug": "sorcerer-enchantment-master"}, "glyph": {"slug": "adept"}, "rotation": 1080},
                ],
            },
            "skillTree": {"nodes": [
                {"id": "fire-bolt", "x": 1000, "y": -2000, "rank": 1, "anchor": True},
                {"id": "fireball", "x": 1400, "y": -1600, "rank": 5},
            ]},
            "gridPreview": [
                {"id": "cell-a", "x": 3, "y": 4, "rank": 1},
                {"id": "cell-b", "x": 8, "y": 9, "rank": 1},
            ],
        }
        state = {
            "cache": {
                "userGeneratedDocumentBySlug": {
                    "data": {
                        "data": {"name": "Ball Lightning", "buildVariants": {"values": [variant, {"id": "v2"}]}},
                        "tags": {"data": [{"groupSlug": "class", "name": "Sorcerer"}]},
                    }
                },
                "childrenVariants": [{"id": "v1", "title": "Push"}],
            }
        }
        title, profiles, items = parse_planner_capture(
            "https://mobalytics.gg/diablo-4/builds/sorcerer/ball?variant=v1",
            {"state": state},
            _catalog(),
        )
        self.assertEqual(title, "Ball Lightning")
        profile = next(entry for entry in profiles if entry.get("_default"))
        self.assertEqual(profile["name"], "Push")
        helm = items[profile["items"]["helm"]]
        self.assertIn("unique_", helm["id"])
        self.assertEqual(helm["name"], "Harlequin Crest")
        self.assertIn("Maximum Life", helm["affixes_en"])
        chest = items[profile["items"]["chest-armor"]]
        self.assertEqual(chest["legendaryPower"]["name"], "Aspect of Disobedience")
        self.assertEqual(profile["talismans_data"][0]["zh"], "Horadric Seal")
        ranks = profile["skillTree"]["steps"][0]["data"]
        self.assertEqual(ranks["fire-bolt"], 1)
        self.assertEqual(ranks["fireball"], 5)
        bolt = next(node for node in profile["screenNodes"] if node[0] == "fire-bolt")
        self.assertAlmostEqual(bolt[1], 1000 * SKILL_X_SCALE)
        self.assertAlmostEqual(bolt[2], -2000 * SKILL_Y_SCALE)
        self.assertTrue(bolt[3])
        self.assertFalse(any(node[0] in {"cell-a", "cell-b"} for node in profile["screenNodes"]))
        boards = profile["paragon"]["steps"][0]["data"]
        self.assertEqual(boards[0]["rotation"], 1)
        self.assertEqual(boards[0]["screenBoard"][1], ((10, 14),))
        self.assertEqual(len(boards[0]["nodes"]), 1)
        self.assertGreater(len(boards[0]["screenBoard"][0]), 1)
        self.assertEqual(boards[1]["rotation"], 0)
        self.assertEqual(boards[1]["screenBoard"][1], ((15, 5),))
        self.assertEqual(boards[1]["legendary_en"], ("Enchanter",))
        self.assertEqual(boards[1]["glyphs_en"], ("Adept",))
        plan = "\n".join(builds.format_paragon_plan(boards, english=True))
        self.assertIn("Enchanter", plan)
        self.assertIn("Exploit", plan)
        _zh, _en, uniques = builds.build_gear_targets(profile, items)
        self.assertIn("harlequin crest", uniques)

    def test_infinity_flight_uses_catalog_geometry_and_one_rotated_target(self):
        variant = {
            "id": "v2",
            "name": "Push",
            "gear": [{
                "kind": "custom_legendary",
                "slot": "chest",
                "itemId": "item-12-chest",
                "aspectId": "aspect-9-channeling",
                "affixes": [{"affixId": "affix-life", "value": 80, "tempered": True}],
            }],
            "skills": {f"sorcerer::skill-{index}": 1 for index in range(8)},
            "paragon": {
                "activeNodes": [
                    "paragon-board::paragon-sorc-00::10",
                    "paragon-board::paragon-sorc-01::20",
                ],
                "slots": [
                    {"boardId": "paragon-board::paragon-sorc-00", "rotation": 0},
                    {"boardId": "paragon-board::paragon-sorc-01", "rotation": 1},
                ],
                "glyphs": {"paragon-board::paragon-sorc-00::136": "glyph-exploit"},
            },
            "talisman": {"seal": "seal-1", "charms": ["charm-1"]},
        }
        script = _flight({
            "classId": "sorcerer",
            "title": "Ball Lightning | InfinityBuilds",
            "variants": [{"id": "v1", "name": "Speed", "gear": []}, variant],
        })
        title, profiles, items = parse_planner_capture(
            "https://infinitybuilds.gg/en/builds/sorcerer-abc?variant=v2",
            {"scripts": [script]},
            _catalog(),
        )
        self.assertEqual(title, "Ball Lightning")
        profile = next(entry for entry in profiles if entry.get("_default"))
        self.assertEqual(profile["name"], "Push")
        chest = items[profile["items"]["chest"]]
        self.assertEqual(chest["name"], "Aspect of Channeling")
        self.assertEqual(chest["legendaryPower"]["name"], "Aspect of Channeling")
        self.assertIn("Maximum Life", chest["affixes_en"])
        self.assertEqual(len(profile["screenNodes"]), 8)
        self.assertGreaterEqual(sum(1 for node in profile["screenNodes"] if node[3]), 7)
        self.assertEqual(profile["skillTree"]["steps"][0]["data"]["sorcerer::skill-0"], 1)
        boards = profile["paragon"]["steps"][0]["data"]
        self.assertEqual(boards[0]["glyphs_en"], ("Exploit",))
        self.assertEqual(boards[0]["screenBoard"][1], ((6, 10),))
        self.assertEqual(boards[1]["rotation"], 1)
        self.assertEqual(boards[1]["screenBoard"][1], ((5, 5),))
        self.assertEqual(boards[1]["legendary_en"], ("Enchanter",))
        self.assertEqual(len(boards[1]["nodes"]), 1)
        self.assertEqual(profile["talismans_data"][0]["quality"], "Legendary")
        self.assertEqual(profile["talismans_data"][1]["zh"], "Searing Charm")
        entries, _duplicates = builds.gear_audit(profile, items)
        chest_entry = next(entry for entry in entries if entry["slot"] == "chest")
        self.assertTrue(chest_entry["is_legendary"])
        self.assertEqual(chest_entry["name"], "Aspect of Channeling")

    def test_fetch_routes_browser_hosts_and_refuses_other_platforms(self):
        with patch("planner_import.fetch_browser_build", return_value=("Title", [{"name": "A"}], {})) as mocked:
            self.assertEqual(builds.fetch_build("https://www.mobalytics.gg/diablo-4/profile/x")[0], "Title")
            mocked.assert_called_once()
        with self.assertRaises(BrowserImportError) as cancelled:
            fetch_browser_build("https://infinitybuilds.gg/en/builds/x", capture={})
        self.assertIn("Read build", cancelled.exception.en)
        with self.assertRaises(BrowserImportError):
            fetch_browser_build(
                "https://mobalytics.gg/diablo-4/builds/x",
                capture={"texts": ["just a moment"]},
                catalog={},
            )
        if sys.platform != "win32":
            with self.assertRaises(BrowserImportError) as missing:
                fetch_browser_build("https://mobalytics.gg/diablo-4/builds/sorcerer/ball")
            self.assertIn("WebView2", missing.exception.en)


if __name__ == "__main__":
    unittest.main()
