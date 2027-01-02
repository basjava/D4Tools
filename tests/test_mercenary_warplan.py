"""Unit tests for Mercenary & War Plans parsing, caching, OCR, calibration, and overlay rendering."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import build_cache
import build_window
import d2core
import d4builds
import maxroll
import mercenary_highlight
import mercenary_warplan_data as mwd
import overlay
import page_ocr
import planner_import
import settings
import translations
import ui_icons
import warplan_highlight


class MercenaryWarplanDataTests(unittest.TestCase):
    def test_canonical_mercenary_opportunity_and_warplan_keys(self):
        self.assertEqual(mwd.canonical_mercenary_key("MercenaryClass_BountyHunter"), "Mercenary_BountyHunter")
        self.assertEqual(mwd.canonical_mercenary_key("拉赫尔"), "Mercenary_ShieldBearer")
        self.assertEqual(mwd.canonical_mercenary_key("Varyana"), "Mercenary_BerserkerCrone")
        self.assertEqual(mwd.canonical_mercenary_key("奥德金"), "Mercenary_CursedChild")

        key, zh, en, kind, idx = mwd.canonical_opportunity("trigger_injured")
        self.assertEqual(key, "Opportunity_Cast_When_Health_Low")
        self.assertEqual(kind, "builtin")
        self.assertEqual(idx, 1)
        self.assertIn("受伤", zh)
        self.assertIn("Injured", en)

        sk_key, _, _, sk_kind, sk_idx = mwd.canonical_opportunity("Sorc_Blizzard")
        self.assertEqual(sk_key, "Sorc_Blizzard")
        self.assertEqual(sk_kind, "skill")
        self.assertEqual(sk_idx, -1)

        self.assertEqual(mwd.canonical_warplan_key("地狱狂潮"), "Warplans_Helltide")
        self.assertEqual(mwd.canonical_warplan_key("Tyrael's Boons"), "Warplans_Seasonal_General")
        self.assertEqual(mwd.canonical_warplan_key("War Plan Tactics"), "Warplans_General")
        self.assertEqual(mwd.canonical_warplan_key("魔渊"), "Warplans_Pit")

    def test_d2core_parses_mercenary_and_warplan(self):
        merc_zh = {
            "mecenaries": [
                {"key": "Mercenary_BountyHunter", "name": "苏波"},
                {"key": "Mercenary_CursedChild", "name": "奥德金"},
            ],
            "skills": [
                {"key": "Subo_Root", "name": "搜寻者", "active": False, "char": "Mercenary_BountyHunter"},
                {"key": "Subo_Trap", "name": "引线陷阱", "active": True, "char": "Mercenary_BountyHunter"},
                {"key": "Subo_Molotov", "name": "燃烧弹", "active": True, "char": "Mercenary_BountyHunter"},
                {"key": "Subo_Pass1", "name": "茫茫焦土", "active": False, "char": "Mercenary_BountyHunter"},
                {"key": "Ald_Haunt", "name": "追魂", "active": True, "char": "Mercenary_CursedChild"},
                {"key": "Ald_Flame", "name": "烈焰奔涌", "active": True, "char": "Mercenary_CursedChild"},
                {"key": "Ald_Wither", "name": "萎靡领域", "active": True, "char": "Mercenary_CursedChild"},
            ],
            "skillTree": [
                {"mercenary": "Mercenary_BountyHunter", "id": 0, "section": 0, "left": 1000, "large": True, "key": "Subo_Root"},
                {"mercenary": "Mercenary_BountyHunter", "id": 1, "section": 1, "left": 900, "large": True, "key": "Subo_Trap"},
                {"mercenary": "Mercenary_BountyHunter", "id": 2, "section": 1, "left": 1200, "large": True, "key": "Subo_Molotov"},
                {"mercenary": "Mercenary_BountyHunter", "id": 3, "section": 2, "left": 1130, "large": False, "key": "Subo_Pass1"},
                # Aldkin reinforcement skills order: T1=[Haunt, Flame], T3=[Wither] -> Wither should be index 2!
                {"mercenary": "Mercenary_CursedChild", "id": 1, "section": 1, "left": 900, "large": True, "key": "Ald_Haunt"},
                {"mercenary": "Mercenary_CursedChild", "id": 2, "section": 1, "left": 1200, "large": True, "key": "Ald_Flame"},
                {"mercenary": "Mercenary_CursedChild", "id": 7, "section": 3, "left": 810, "large": True, "key": "Ald_Wither"},
            ],
            "opportunity": [
                {"key": "Opportunity_Cast_When_Health_Low", "desc": "在玩家{c_important}受伤{/c}时施放。"},
            ],
        }
        merc_en = {
            "mecenaries": [
                {"key": "Mercenary_BountyHunter", "name": "Subo"},
                {"key": "Mercenary_CursedChild", "name": "Aldkin"},
            ],
            "skills": [
                {"key": "Subo_Molotov", "name": "Molotov"},
                {"key": "Subo_Pass1", "name": "Scorched Earth"},
                {"key": "Ald_Wither", "name": "Field of Languish"},
            ],
            "skillTree": [],
            "opportunity": [],
        }
        wp_zh = [
            {
                "key": "Warplans_Helltide",
                "name": "地狱狂潮",
                "engName": "Helltide",
                "maxPoints": 7,
                "nodes": [
                    {"id": 565, "pos": {"x": 0, "y": -1200}, "type": "root", "ranks": 1, "name": ""},
                    {"id": 549, "pos": {"x": -1600, "y": 1200}, "type": "passive", "ranks": 1, "name": "夜幕惊骇", "engName": "Night Terrors"},
                    {"id": 562, "pos": {"x": 0, "y": -240}, "type": "passive", "ranks": 3, "name": "余烬潮涌", "engName": "Cinder Surge"},
                ],
            },
        ]
        wp_en = [
            {
                "key": "Warplans_Helltide",
                "name": "Helltide",
                "maxPoints": 7,
                "nodes": [
                    {"id": 549, "name": "Night Terrors"},
                    {"id": 562, "name": "Cinder Surge"},
                ],
            },
        ]

        merc = d2core._parse_d2core_mercenary(
            {
                "primary": "Mercenary_BountyHunter",
                "spentMap": {"Subo_Molotov": 1, "Subo_Pass1": 1},
                "reinforcement": "Mercenary_CursedChild",
                "skill": "Ald_Wither",
                "opportunity": "Opportunity_Cast_When_Health_Low",
            },
            {"zh": merc_zh, "en": merc_en},
        )
        self.assertIsNotNone(merc)
        self.assertEqual(merc["primary"], "Mercenary_BountyHunter")
        self.assertEqual(merc["primary_zh"], "苏波")
        self.assertEqual(merc["primary_en"], "Subo")
        self.assertEqual([s["zh"] for s in merc["selected"]], ["燃烧弹", "茫茫焦土"])
        self.assertEqual(merc["selected"][0]["tier"], 1)
        self.assertEqual(merc["selected"][0]["slot"], 1)
        self.assertEqual(merc["reinforcement"], "Mercenary_CursedChild")
        self.assertEqual(merc["reinforcement_skill_zh"], "萎靡领域")
        self.assertEqual(merc["reinforcement_skill_index"], 2)
        self.assertEqual(merc["opportunity_index"], 1)

        wps = d2core._parse_d2core_warplans(
            {"Warplans_Helltide": {"549": 1, "562": 2}},
            {"zh": wp_zh, "en": wp_en},
        )
        self.assertEqual(len(wps), 1)
        ht = wps[0]
        self.assertEqual(ht["key"], "Warplans_Helltide")
        self.assertEqual(ht["spent_points"], 3)
        self.assertEqual(ht["targets"], {"549": 1, "562": 2})
        self.assertEqual(len(ht["nodes"]), 3)

    def test_maxroll_parses_mercenary_and_9_tree_warplans(self):
        fake_game = {
            "min": {
                "items": {},
                "classes": {"0": {"tree": "Sorcerer"}},
                "skillTrees": {
                    "Sorcerer": {"nodes": []},
                    "Mercenary_BountyHunter": {
                        "nodes": [
                            {"id": 100, "pos": {"x": 0, "y": -1264}, "rewardId": None},
                            {"id": 101, "pos": {"x": -1250, "y": -670}, "rewardId": "BH_Trap"},
                            {"id": 102, "pos": {"x": 1250, "y": -670}, "rewardId": "BH_Molotov"},
                            {"id": 103, "pos": {"x": 624, "y": -200}, "rewardId": "BH_PassB1"},
                        ],
                    },
                    "Mercenary_ShieldBearer": {
                        "nodes": [
                            {"id": 201, "pos": {"x": -1250, "y": -670}, "rewardId": "SB_Charge"},
                            {"id": 202, "pos": {"x": 1250, "y": -670}, "rewardId": "SB_Slam"},
                            {"id": 203, "pos": {"x": -1880, "y": 600}, "rewardId": "SB_Provoke"},
                            {"id": 204, "pos": {"x": -624, "y": 735}, "rewardId": "SB_Crater"},
                            {"id": 205, "pos": {"x": 624, "y": 735}, "rewardId": "SB_Bastion"},
                            {"id": 206, "pos": {"x": 1880, "y": 600}, "rewardId": "SB_Throw"},
                        ],
                    },
                    "Warplans_Helltide": {
                        "nodes": [
                            {"id": 565, "pos": {"x": 0, "y": -1200}, "rewardId": None},
                            {"id": 562, "pos": {"x": 0, "y": -240}, "rewardId": "WP_HT_1"},
                        ],
                    },
                },
                "skillTreeRewards": {
                    "BH_Trap": {"type": 0, "power": "BH_Trap_P", "ranks": 1},
                    "BH_Molotov": {"type": 0, "power": "BH_Molotov_P", "ranks": 1},
                    "BH_PassB1": {"type": 2, "power": "BH_PassB1_P", "ranks": 1},
                    "SB_Charge": {"type": 0, "power": "SB_Charge_P", "ranks": 1},
                    "SB_Slam": {"type": 0, "power": "SB_Slam_P", "ranks": 1},
                    "SB_Provoke": {"type": 0, "power": "SB_Provoke_P", "ranks": 1},
                    "SB_Crater": {"type": 0, "power": "SB_Crater_P", "ranks": 1},
                    "SB_Bastion": {"type": 0, "power": "SB_Bastion_P", "ranks": 1},
                    "SB_Throw": {"type": 0, "power": "SB_Throw_P", "ranks": 1},
                    "WP_HT_1": {"type": 2, "power": "WP_HT_1_P", "ranks": 1},
                },
                "mercenaries": {
                    "MercenaryClass_BountyHunter": {"tree": "Mercenary_BountyHunter", "skills": ["BH_Trap_P", "BH_Molotov_P"]},
                    "MercenaryClass_ShieldBearer": {"tree": "Mercenary_ShieldBearer", "skills": ["SB_Charge_P", "SB_Slam_P", "SB_Provoke_P", "SB_Crater_P", "SB_Bastion_P", "SB_Throw_P"]},
                },
                "paragonBoards": {},
            },
            "zh": {
                "items": {},
                "mercenaries": {
                    "MercenaryClass_BountyHunter": {"name": "苏波"},
                    "MercenaryClass_ShieldBearer": {"name": "拉赫尔"},
                },
                "skills": {
                    "BH_Molotov_P": {"name": "燃烧弹"},
                    "BH_PassB1_P": {"name": "茫茫焦土"},
                    "SB_Bastion_P": {"name": "堡垒"},
                    "WP_HT_1_P": {"name": "狂潮强化"},
                },
                "paragonBoards": {},
                "paragonNodes": {},
                "paragonGlyphs": {},
                "affixes": {},
            },
            "en": {
                "items": {},
                "mercenaries": {
                    "MercenaryClass_BountyHunter": {"name": "Subo"},
                    "MercenaryClass_ShieldBearer": {"name": "Raheir"},
                },
                "skills": {
                    "BH_Molotov_P": {"name": "Molotov"},
                    "BH_PassB1_P": {"name": "Scorched Earth"},
                    "SB_Bastion_P": {"name": "Bastion"},
                    "WP_HT_1_P": {"name": "Helltide Surge"},
                },
                "paragonBoards": {},
                "paragonNodes": {},
                "paragonGlyphs": {},
                "affixes": {},
            },
            "affix_id_to_key": {},
            "affix_desc_zh": {},
            "affix_desc_en": {},
            "warplan_zh": [
                {
                    "key": "Warplans_General",
                    "name": "战争计划战术",
                    "engName": "War Plan Tactics",
                    "maxPoints": 10,
                    "nodes": [{"id": 750, "pos": {"x": -1000, "y": 200}, "type": "passive", "ranks": 3, "name": "秘语之树", "engName": "Tree of Whispers"}],
                }
            ],
            "warplan_en": [],
        }
        payload = json.dumps({
            "name": "Maxroll Test",
            "data": {
                "activeProfile": 0,
                "items": {},
                "profiles": [{
                    "name": "Endgame",
                    "class": 0,
                    "items": {},
                    "mercenary": {
                        "id": "MercenaryClass_BountyHunter",
                        "tree": [102, 103],
                        "support": "MercenaryClass_ShieldBearer",
                        "supportSkills": ["SB_Bastion_P", "trigger_injured"],
                    },
                    "warPlans": [
                        [750, 750, 750],  # 0: General
                        [],               # 1: Whispers
                        [],               # 2: NMD
                        [562],            # 3: Helltide
                    ],
                }],
            },
        })
        title, profiles, _ = maxroll.parse_maxroll_profile(payload, game_data=fake_game)
        self.assertEqual(title, "Maxroll Test")
        merc = profiles[0]["mercenary"]
        self.assertEqual(merc["primary"], "Mercenary_BountyHunter")
        self.assertEqual([s["zh"] for s in merc["selected"]], ["燃烧弹", "茫茫焦土"])
        self.assertEqual(merc["reinforcement_skill_index"], 4)
        self.assertEqual(merc["opportunity"], "Opportunity_Cast_When_Health_Low")

        wps = profiles[0]["war_plans"]
        self.assertEqual([t["key"] for t in wps], ["Warplans_General", "Warplans_Helltide"])
        self.assertEqual(wps[0]["targets"], {"750": 3})
        self.assertEqual(wps[1]["targets"], {"562": 1})

    def test_d4builds_and_planner_import_best_effort_parsing(self):
        static_data = {
            "skill_trees": {},
            "maxroll": {"min": {"skillTrees": {}, "skillTreeRewards": {}}, "zh": {"skills": {}}, "en": {"skills": {}}, "warplan_zh": [], "warplan_en": []},
            "item_by_en": {},
            "rune_by_en": {},
            "talisman_by_en": {},
            "board_by_en": {},
            "glyph_by_en": {},
            "affix_zh_by_en": {},
        }
        doc = {
            "name": "D4B Test",
            "class": "Sorcerer",
            "mercenary": {
                "primary": "Raheir",
                "selectedSkills": ["Shield Charge", "Bastion"],
                "reinforcement": "Subo",
                "skill": "Molotov",
                "opportunity": "trigger_injured",
            },
            "warplans": {"Helltide": {"549": 1, "562": 2}},
        }
        _, profs, _ = d4builds.parse_d4builds_profile(doc, static_data=static_data)
        self.assertEqual(profs[0]["mercenary"]["primary"], "Mercenary_ShieldBearer")
        self.assertEqual(profs[0]["mercenary"]["reinforcement"], "Mercenary_BountyHunter")
        self.assertEqual(profs[0]["war_plans"][0]["key"], "Warplans_Helltide")
        self.assertEqual(profs[0]["war_plans"][0]["spent_points"], 3)

        g_merc = planner_import._extract_generic_mercenary({
            "mercenary": {"primary": "Varyana", "skills": ["Cleave"], "support": "Aldkin", "supportSkills": ["Haunt", "trigger_cc"]},
        })
        self.assertEqual(g_merc["primary"], "Mercenary_BerserkerCrone")
        self.assertEqual(g_merc["opportunity"], "Opportunity_Cast_When_Player_Is_Crowd_Controlled")

        g_wps = planner_import._extract_generic_warplans({
            "warPlans": {"The Pit": ["729", "731"]},
        })
        self.assertEqual(len(g_wps), 1)
        self.assertEqual(g_wps[0]["key"], "Warplans_Pit")
        self.assertEqual(g_wps[0]["spent_points"], 2)

    def test_cache_overview_settings_icons_and_ocr(self):
        merc = mwd.normalize_mercenary_profile(
            primary="Mercenary_BountyHunter",
            nodes=(("Subo_Molotov", 162.45, -163.31, True, 1, 1, "燃烧弹", "Molotov"),),
            selected=({"key": "Subo_Molotov", "zh": "燃烧弹", "en": "Molotov", "tier": 1, "slot": 1, "large": True, "x": 162.45, "y": -163.31},),
            reinforcement="Mercenary_ShieldBearer",
            reinforcement_skill="SB_Bastion",
            reinforcement_skill_zh="堡垒",
            reinforcement_skill_en="Bastion",
            reinforcement_skill_index=4,
            opportunity="Opportunity_Cast_When_Health_Low",
        )
        wp = mwd.normalize_warplan_tree(
            key="Warplans_Helltide",
            nodes=(("562", 0.0, -58.5, False, 3, "余烬潮涌", "Cinder Surge"),),
            targets={"562": 2},
        )
        profile = {
            "name": "Endgame",
            "items": {},
            "skillBar": [],
            "mercenary": merc,
            "war_plans": (wp,),
        }
        # Cache roundtrip
        with TemporaryDirectory() as tmp:
            hist = Path(tmp) / "build-history.json"
            url = "https://maxroll.gg/d4/planner/test1234"
            self.assertTrue(build_cache.save_cached_build(hist, url, "Test", [profile], {}))
            _, loaded_profs, _ = build_cache.load_cached_build(hist, url)
            self.assertIsInstance(loaded_profs[0]["mercenary"]["nodes"], tuple)
            self.assertIsInstance(loaded_profs[0]["war_plans"], tuple)
            self.assertEqual(loaded_profs[0]["war_plans"][0]["targets"], {"562": 2})

        # Overview rendering (zh + en)
        zh_text = "".join(t for _, t in build_window.build_overview_segments(profile, {}, english=False, skill_data=None, paragon_data=None))
        self.assertIn("雇佣兵", zh_text)
        self.assertIn("苏波", zh_text)
        self.assertIn("燃烧弹", zh_text)
        self.assertIn("战争计划", zh_text)
        self.assertIn("地狱狂潮", zh_text)
        en_text = "".join(t for _, t in build_window.build_overview_segments(profile, {}, english=True, skill_data=None, paragon_data=None))
        self.assertIn("Mercenary", en_text)
        self.assertIn("Subo", en_text)
        self.assertIn("War Plans", en_text)
        self.assertIn("Helltide", en_text)

        # Settings, translations, icons
        self.assertTrue(settings.DEFAULTS["mercenary_highlight_enabled"])
        self.assertTrue(settings.DEFAULTS["warplan_highlight_enabled"])
        for lang in ("简体中文", "English"):
            for key in ("mercenary_highlight", "warplan_highlight", "mercenary_targets", "warplan_targets"):
                self.assertIn(key, translations.TEXT[lang])
        self.assertIn("mercenary_highlight", ui_icons.ICON_SPECS)
        self.assertIn("warplan_highlight", ui_icons.ICON_SPECS)

        # OCR classification
        self.assertEqual(page_ocr.classify_ocr_texts({"sb_hdr": "雇 佣 兵", "sb_sub": ""}), "sidebar_mercenary_overview")
        self.assertEqual(page_ocr.classify_ocr_texts({"sb_hdr": "雇 佣 兵 苏 波", "sb_sub": "技 能 默 契 度"}), "sidebar_mercenary_skills")
        self.assertEqual(page_ocr.classify_ocr_texts({"sb_hdr": "雇 佣 兵 拉 赫 尔", "sb_sub": "援 兵 默 契 度"}), "sidebar_mercenary_reinforcement")
        self.assertEqual(page_ocr.classify_ocr_texts({"sb_hdr": "活 动", "sb_sub": "可 用 点 数 地 狱 狂 潮"}), "sidebar_warplan")

    def test_highlight_visual_detectors_calibration_override_and_overlay_render(self):
        # 1. Visual detectors on synthetic 1920x1080 frames
        w, h = 1920, 1080
        red = (20, 22, 160)

        def paint_r(buf, rx0, y0, rx1, y1, color=red):
            buf[round(y0 * h):round(y1 * h), w - round(rx0 * h):w - round(rx1 * h), :3] = color

        # Mercenary sidebar (3rd nav icon active)
        m_frame = np.full((h, w, 4), 20, np.uint8)
        paint_r(m_frame, 0.098, 0.010, 0.062, 0.042)
        paint_r(m_frame, 0.615, 0.014, 0.530, 0.038)
        self.assertTrue(mercenary_highlight.detect_mercenary_sidebar_visual(m_frame))
        self.assertFalse(mercenary_highlight.mercenary_subpanel_open_visual(m_frame))
        self.assertEqual(warplan_highlight.detect_warplan_tab_visual(m_frame), "")
        paint_r(m_frame, 0.370, 0.860, 0.275, 0.885)
        self.assertTrue(mercenary_highlight.mercenary_subpanel_open_visual(m_frame))
        self.assertFalse(mercenary_highlight.mercenary_rapport_tab_active_visual(m_frame))
        # Right '默契度' (Rapport) tab active (no left '技能'/'援兵' active tab)
        paint_r(m_frame, 0.328, 0.155, 0.252, 0.196)
        self.assertTrue(mercenary_highlight.mercenary_rapport_tab_active_visual(m_frame))
        # Left '技能'/'援兵' tab active (not Rapport)
        paint_r(m_frame, 0.328, 0.155, 0.252, 0.196, color=(20, 20, 20))
        paint_r(m_frame, 0.396, 0.158, 0.335, 0.197)
        self.assertFalse(mercenary_highlight.mercenary_rapport_tab_active_visual(m_frame))

        # War Plans sidebar (4th nav icon active + each of 9 tabs!)
        for idx, spec in enumerate(mwd.WARPLAN_TREE_SPECS):
            wp_frame = np.full((h, w, 4), 20, np.uint8)
            paint_r(wp_frame, 0.048, 0.010, 0.016, 0.042)
            paint_r(wp_frame, 0.615, 0.014, 0.530, 0.038)
            rx_c = 0.5007 - idx * 0.0443
            paint_r(wp_frame, rx_c + 0.017, 0.080, rx_c - 0.017, 0.116)
            self.assertEqual(warplan_highlight.detect_warplan_tab_visual(wp_frame), spec["key"])
            self.assertFalse(mercenary_highlight.detect_mercenary_sidebar_visual(wp_frame))

        # 2. Calibration JSON override loading
        with TemporaryDirectory() as tmp:
            cal_path = Path(tmp) / "highlight-calibration.json"
            cal_path.write_text(json.dumps({
                "mercenary": {"node_overrides": {"1_1": [0.250, 0.450, 0.030]}},
                "warplan": {"default_tree_transform": {"origin_y_h": 0.500}},
            }), encoding="utf-8")
            mlay = mercenary_highlight.load_mercenary_layout(cal_path)
            cx, cy, rad = mercenary_highlight.project_mercenary_node(1920, 1080, {"tier": 1, "slot": 1, "large": True}, mlay)
            self.assertAlmostEqual(cx, 1920 - 0.250 * 1080, places=1)
            self.assertAlmostEqual(cy, 0.450 * 1080, places=1)
            wlay = warplan_highlight.load_warplan_layout(cal_path)
            self.assertAlmostEqual(wlay["default_tree_transform"]["origin_y_h"], 0.500, places=4)

        # 3. End-to-end marker generation + real Win32 Overlay.render
        merc = mwd.normalize_mercenary_profile(
            primary="Mercenary_BountyHunter",
            selected=(
                {"key": "Subo_Molotov", "zh": "燃烧弹", "en": "Molotov", "tier": 1, "slot": 1, "large": True, "x": 162.45, "y": -163.31},
                {"key": "Subo_Pass1", "zh": "茫茫焦土", "en": "Scorched Earth", "tier": 2, "slot": 2, "large": False, "x": 81.1, "y": -48.7},
            ),
            reinforcement="Mercenary_ShieldBearer",
            reinforcement_skill="SB_Bastion",
            reinforcement_skill_zh="堡垒",
            reinforcement_skill_en="Bastion",
            reinforcement_skill_index=4,
            opportunity="Opportunity_Cast_When_Health_Low",
        )
        wp = mwd.normalize_warplan_tree(
            key="Warplans_Helltide",
            nodes=(
                ("565", 0.0, -292.5, True, 1, "", ""),
                ("562", 0.0, -58.5, False, 3, "余烬潮涌", "Cinder Surge"),
            ),
            targets={"562": 2},
        )
        m_marks = mercenary_highlight.mercenary_markers(1920, 1080, merc, subtab="skills", active_mercenary="Mercenary_BountyHunter")
        r_marks = mercenary_highlight.mercenary_markers(1920, 1080, merc, subtab="reinforcement", active_mercenary="Mercenary_ShieldBearer")
        o_marks = mercenary_highlight.mercenary_markers(1920, 1080, merc, subtab="overview")
        w_marks = warplan_highlight.warplan_markers(1920, 1080, (wp,), active_tree_key="Warplans_Helltide")
        self.assertTrue(any(m[3][0] == "mercenary_node" for m in m_marks))
        self.assertTrue(any(m[3][0] == "mercenary_slot" for m in r_marks))
        self.assertTrue(any(m[3][0] == "mercenary_slot" for m in o_marks))
        ov_slots = [m for m in o_marks if m[3][0] == "mercenary_slot"]
        self.assertEqual(len(ov_slots), 2)
        for _sx, _sy, _sz, (_kind, rw, rh, _mode, lbl) in ov_slots:
            self.assertEqual((rw, rh), (0, 0))
            self.assertTrue(lbl)
        # Hovering cards must NOT hide the fixed-position Overview labels.
        ov_hovered = mercenary_highlight.mercenary_markers(
            1920, 1080, merc, subtab="overview", tooltip_box=(1000, 200, 600, 700),
        )
        self.assertEqual(
            [m[3][4] for m in ov_hovered if m[3][0] == "mercenary_slot"],
            [m[3][4] for m in ov_slots],
        )
        self.assertTrue(any(m[3][0] == "warplan_node" for m in w_marks))
        self.assertTrue(any(m[3][0] == "warplan_activity" for m in w_marks))

        # Tooltip box suppresses overlapping node marker
        first_node = next(m for m in m_marks if m[3][0] == "mercenary_node")
        hidden = mercenary_highlight.mercenary_markers(
            1920, 1080, merc, subtab="skills", active_mercenary="Mercenary_BountyHunter",
            tooltip_box=(first_node[0] - 40, first_node[1] - 40, 80, 80),
        )
        self.assertLess(
            sum(1 for m in hidden if m[3][0] == "mercenary_node"),
            sum(1 for m in m_marks if m[3][0] == "mercenary_node"),
        )

        # Render onto LayeredCanvas across all marker kinds
        ov = overlay.Overlay()
        try:
            for batch in (m_marks, r_marks, o_marks, w_marks):
                ov.render((0, 0, 1920, 1080), batch)
        finally:
            ov.close()

    def test_warplan_style_badge_above_and_bevel_ring_snap(self):
        import cv2
        import paragon_highlight

        # Color matches Paragon pale green.
        self.assertEqual(warplan_highlight.WARPLAN_COLOR, paragon_highlight.PARAGON_COLOR)

        # Rank badge and single-rank label are placed above y - radius (never covering '0/3' below).
        rects = []
        fake_surface = type("S", (), {
            "draw_oval": lambda *a, **kw: None,
            "draw_rect": lambda _self, x0, y0, x1, y1, **kw: rects.append((x0, y0, x1, y1)),
            "draw_text": lambda *a, **kw: None,
            "measure_text": lambda _self, text, size: (len(text) * 8, size + 2),
        })()
        fake_ov = overlay.Overlay.__new__(overlay.Overlay)
        fake_ov.surface = fake_surface
        cy, rad = 400.0, 28.0
        fake_ov._draw_warplan_node(600.0, cy, rad, 3, 3, "地狱狂潮", 1080)
        self.assertEqual(len(rects), 1)
        self.assertLess(rects[0][3], cy - rad)
        rects.clear()
        fake_ov._draw_warplan_node(600.0, cy, rad, 1, 1, "余烬潮涌", 1080)
        self.assertEqual(len(rects), 1)
        self.assertLess(rects[0][3], cy - rad)

        # Synthetic 1080p War Plan bevel rings with bright '0/3' text below each node.
        h, w = 1080, 1920
        gray = np.full((h, w), 32, dtype=np.uint8)
        true_nodes = [
            (1420.0, 320.0), (1600.0, 320.0),
            (1510.0, 440.0), (1690.0, 440.0),
            (1450.0, 620.0), (1640.0, 620.0),
        ]
        r_ring = int(round(h * 0.0225))
        for cx, cy in true_nodes:
            cv2.circle(gray, (int(cx), int(cy)), r_ring, 155, thickness=4)
            # Bright bottom label mimics in-game '0/3' text that biased the old DoG snap.
            cv2.rectangle(gray, (int(cx) - 18, int(cy) + r_ring + 2), (int(cx) + 18, int(cy) + r_ring + 16), 235, -1)
        vp = warplan_highlight.viewport_rect_px(w, h)
        drifted = {
            str(i): (cx + 5.0, cy - 4.0, r_ring, False, 3, "", "")
            for i, (cx, cy) in enumerate(true_nodes)
        }
        dx, dy, ok = warplan_highlight._snap_warplan_nodes(gray, drifted, vp, 10, full_h=h)
        self.assertTrue(ok)
        self.assertAlmostEqual(dx, -5.0, delta=1.5)
        self.assertAlmostEqual(dy, 4.0, delta=1.5)

        # Holding the active sub-panel lock preserves last_active_merc across transient OCR dropouts.
        merc = mwd.normalize_mercenary_profile(
            primary="Mercenary_BountyHunter",
            selected=(
                {"key": "Subo_Molotov", "zh": "燃烧弹", "en": "Molotov", "tier": 1, "slot": 1, "large": True, "x": 162.45, "y": -163.31},
            ),
        )
        mt = mercenary_highlight.MercenaryTracking()
        first = mt.update(1920, 1080, merc, "sidebar_mercenary_skills", ocr_texts={"sb_hdr": "雇佣兵 苏波", "sb_sub": "技能"})
        held = mt.update(1920, 1080, merc, "sidebar_mercenary_skills", ocr_texts={})
        self.assertEqual(mt.last_subtab, "skills")
        self.assertEqual(mt.last_active_merc, "Mercenary_BountyHunter")
        self.assertEqual(sum(1 for m in held if m[3][0] == "mercenary_node"), sum(1 for m in first if m[3][0] == "mercenary_node"))

        # Fixed mercenary & reinforcement panels must ignore per-frame image changes (0px jitter).
        rng = np.random.default_rng(11)
        g_a = rng.integers(0, 255, size=(1080, 1920), dtype=np.uint8)
        g_b = rng.integers(0, 255, size=(1080, 1920), dtype=np.uint8)
        self.assertEqual(
            mercenary_highlight.mercenary_markers(1920, 1080, merc, subtab="skills", active_mercenary="Mercenary_BountyHunter", gray=g_a),
            mercenary_highlight.mercenary_markers(1920, 1080, merc, subtab="skills", active_mercenary="Mercenary_BountyHunter", gray=g_b),
        )
        merc_reinf = mwd.normalize_mercenary_profile(
            primary="Mercenary_BountyHunter",
            reinforcement="Mercenary_ShieldBearer",
            reinforcement_skill="SB_Bastion",
            reinforcement_skill_zh="堡垒",
            reinforcement_skill_en="Bastion",
            reinforcement_skill_index=4,
            opportunity="Opportunity_Cast_When_Health_Low",
        )
        self.assertEqual(
            mercenary_highlight.mercenary_markers(1920, 1080, merc_reinf, subtab="reinforcement", active_mercenary="Mercenary_ShieldBearer", gray=g_a),
            mercenary_highlight.mercenary_markers(1920, 1080, merc_reinf, subtab="reinforcement", active_mercenary="Mercenary_ShieldBearer", gray=g_b),
        )

        # Flat/noisy frame must NOT snap toward a search corner.
        rng = np.random.default_rng(7)
        noise = rng.integers(20, 60, size=(h, w), dtype=np.uint8)
        dx_n, dy_n, ok_n = warplan_highlight._snap_warplan_nodes(noise, drifted, vp, 10, full_h=h)
        self.assertFalse(ok_n)
        self.assertEqual((dx_n, dy_n), (0.0, 0.0))

        # WarPlanTracking must apply sidebar_offset BEFORE snapping (never double-apply)
        # and hold the locked snap offset across noisy/tooltip frames without jitter.
        h_wp, w_wp = 1080, 1920
        sb_off = (-12, -14)
        sample_nodes = (
            ("1", -240.0, -180.0, False, 3, "节点一", "Node 1"),
            ("2", 240.0, -180.0, False, 3, "节点二", "Node 2"),
            ("3", -240.0, 180.0, False, 3, "节点三", "Node 3"),
            ("4", 240.0, 180.0, False, 3, "节点四", "Node 4"),
        )
        wp_tree = mwd.normalize_warplan_tree(
            key="Warplans_General",
            nodes=sample_nodes,
            targets={"1": 3, "2": 3, "3": 3, "4": 3},
        )
        proj_base = warplan_highlight.project_warplan_nodes(w_wp, h_wp, wp_tree)
        gray_wp = np.full((h_wp, w_wp), 30, dtype=np.uint8)
        r_wp = int(round(h_wp * 0.0225))
        # Place actual rings at base + sidebar_offset + residual (3, -2)
        for px, py, *_ in proj_base.values():
            cv2.circle(gray_wp, (round(px + sb_off[0] + 3), round(py + sb_off[1] - 2)), r_wp, 165, thickness=4)
        wt = warplan_highlight.WarPlanTracking()
        m1 = wt.update(w_wp, h_wp, (wp_tree,), visual_key="Warplans_General", gray=gray_wp, sidebar_offset=sb_off)
        nodes1 = [m for m in m1 if m[3][0] == "warplan_node"]
        self.assertEqual(len(nodes1), 4)
        for (fx, fy, *_), (px, py, *_) in zip(nodes1, proj_base.values()):
            self.assertAlmostEqual(fx, px + sb_off[0] + 3.0, delta=1.5)
            self.assertAlmostEqual(fy, py + sb_off[1] - 2.0, delta=1.5)
        # Subsequent noisy frame must stay locked at exact same coordinates (0.0px jitter).
        m2 = wt.update(w_wp, h_wp, (wp_tree,), visual_key="Warplans_General", gray=noise, sidebar_offset=sb_off)
        nodes2 = [m for m in m2 if m[3][0] == "warplan_node"]
        self.assertEqual([(m[0], m[1]) for m in nodes1], [(m[0], m[1]) for m in nodes2])

    def test_warplan_bundled_permanent_names_and_seasonal_fallback(self):
        # Bundled config stores exactly the 8 permanent trees and excludes seasonal Tyrael's Boons.
        bundled = mwd.load_warplan_node_names()
        self.assertEqual(len(bundled), 8)
        self.assertNotIn("Warplans_Seasonal_General", bundled)
        self.assertIn("Warplans_General", bundled)
        for tkey, tree in bundled.items():
            for nid, names in tree["nodes"].items():
                self.assertFalse(names["zh"].isascii(), f"{tkey}:{nid} missing zh: {names}")

        # normalize_warplan_tree upgrades English-only cached names on permanent trees automatically.
        gen = mwd.normalize_warplan_tree(
            key="Warplans_General",
            nodes=(("754", 0.0, 0.0, False, 3, "Talisman Rewards", "Talisman Rewards"),),
            targets={"754": 3},
        )
        self.assertEqual(gen["selected"][0]["zh"], "护身符奖励")
        self.assertEqual(gen["selected"][0]["en"], "Talisman Rewards")

        # Seasonal nodes are NOT stored in bundled config and get Chinese from D2Core version fallback.
        merged = d2core._merge_warplan_zh_fallback(
            [{"key": "Warplans_Seasonal_General", "name": "泰瑞尔的赠礼", "nodes": [{"id": 100, "name": "Scent of Gold"}]}],
            [{"key": "Warplans_Seasonal_General", "name": "泰瑞尔的恩惠", "nodes": [{"id": 100, "name": "黄金之嗅"}]}],
        )
        self.assertEqual(merged[0]["nodes"][0]["name"], "黄金之嗅")


if __name__ == "__main__":
    unittest.main()
