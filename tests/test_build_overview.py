from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import build_cache
import build_guide
import build_window
import paragon_highlight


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

    def test_extract_d2core_maxroll_d4builds_guides_and_intro_segments(self):
        # D2Core: merges build-level buildGuide + variant guideSections + video link.
        d2_build = {
            "buildGuide": {
                "sections": [
                    {"id": "overview", "scope": "build", "title": "构筑总览", "content": "<p>开荒1-70&nbsp;顺滑</p>"},
                    {"id": "variantOverview", "scope": "variant", "title": "变体说明", "content": ""},
                    {"id": "faq", "scope": "build", "title": "常见问题", "content": "<ul><li>暴击95%</li></ul>"},
                ]
            },
            "video": "https://www.bilibili.com/video/BV1test/",
        }
        d2_variant = {
            "guideSections": [
                {"id": "variantOverview", "content": "<p>后期冲层配置</p>"},
                {"id": "mercenary", "content": "<p>主用苏波</p>"},
            ]
        }
        d2_sections = build_guide.extract_d2core_guide(d2_build, d2_variant)
        d2_dict = dict(d2_sections)
        self.assertEqual(d2_dict["构筑总览"], "开荒1-70 顺滑")
        self.assertEqual(d2_dict["变体说明"], "后期冲层配置")
        self.assertIn("• 暴击95%", d2_dict["常见问题"])
        self.assertEqual(d2_dict["mercenary"], "主用苏波")
        self.assertEqual(d2_dict["video"], "https://www.bilibili.com/video/BV1test/")

        # Maxroll: extracts Lexical rich-text globalNotes + widgetNotes.
        mr_data = {
            "globalNotes": {
                "intro": {
                    "root": {
                        "type": "root",
                        "children": [
                            {"type": "paragraph", "children": [{"type": "text", "text": "Fast S16 Ball Lightning."}]},
                        ],
                    }
                }
            }
        }
        mr_profile = {
            "widgetNotes": {
                "skills": {
                    "root": {
                        "type": "root",
                        "children": [
                            {"type": "paragraph", "children": [
                                {"type": "embed", "text": "Blizzard"},
                                {"type": "text", "text": " for chill."},
                            ]},
                        ],
                    }
                }
            }
        }
        mr_sections = build_guide.extract_maxroll_guide(mr_data, mr_profile)
        self.assertEqual(dict(mr_sections)["intro"], "Fast S16 Ball Lightning.")
        self.assertEqual(dict(mr_sections)["skills"], "Blizzard for chill.")

        # D4Builds: cleans **Heading**, ~Item~, #[url][label]# markup.
        d4b_doc = {
            "notes": "**Intro**\nUse ~Ball Lightning~ with #[https://d4builds.gg/guide][Leveling Guide]#.",
        }
        d4b_sections = build_guide.extract_d4builds_guide(d4b_doc)
        self.assertEqual(d4b_sections[0][0], "Intro")
        self.assertIn("「Ball Lightning」", d4b_sections[0][1])
        self.assertIn("Leveling Guide (https://d4builds.gg/guide)", d4b_sections[0][1])

        # build_intro_segments localizes canonical keys and handles empty profiles.
        segs_zh = build_window.build_intro_segments({"guide": d2_sections}, english=False)
        text_zh = "".join(t for _, t in segs_zh)
        self.assertIn("构筑总览", text_zh)
        self.assertIn("雇佣兵", text_zh)
        self.assertIn("视频攻略", text_zh)
        self.assertIn("• 暴击95%", text_zh)

        segs_en = build_window.build_intro_segments({"guide": mr_sections}, english=True)
        text_en = "".join(t for _, t in segs_en)
        self.assertIn("Intro", text_en)
        self.assertIn("Skills", text_en)

        empty_segs = build_window.build_intro_segments({}, english=False)
        self.assertEqual(empty_segs[0][0], "empty")

    def test_build_cache_roundtrip_preserves_hashable_paragon_and_guide(self):
        url = "https://www.d2core.com/d4/planner?bd=cachetest"
        cells = ((0, 0), (0, 1), (1, 0))
        targets = ((0, 1),)
        profiles = [{
            "name": "Endgame",
            "items": {"helm": "0:helm"},
            "skillBar": ["fireball"],
            "skillTree": {"steps": [{"name": "S1", "data": {"n1": 5}}]},
            "paragon": {"steps": [{"name": "P1", "data": [{
                "id": "Paragon_0",
                "index": 0,
                "rotation": 1,
                "name_zh": "起始",
                "name_en": "Start",
                "legendary_zh": ("节点A",),
                "legendary_en": ("Node A",),
                "glyphs_zh": ("雕文A",),
                "glyphs_en": ("Glyph A",),
                "nodes": {"0_1_X": 1},
                "screenBoard": (cells, targets),
            }]}]},
            "talismans": ["Seal"],
            "talismans_data": ({"slot": 0, "key": "Seal", "zh": "封印", "en": "Seal", "quality": "Legendary"},),
            "screenNodes": (("n1", 10.5, -20.25, True),),
            "guide": (("构筑总览", "简介正文"),),
        }]
        items = {
            "0:helm": {
                "id": "unique_helm",
                "name": "军帽",
                "tracked": True,
                "affixes_zh": ("全属性",),
                "affixes_en": ("All Stats",),
            }
        }
        with TemporaryDirectory() as tmp:
            history = Path(tmp) / "build-history.json"
            self.assertTrue(build_cache.save_cached_build(history, url, "测试构筑", profiles, items))
            loaded = build_cache.load_cached_build(history, url)
            self.assertIsNotNone(loaded)
            name, l_profiles, l_items = loaded
            self.assertEqual(name, "测试构筑")
            self.assertEqual(l_profiles[0]["screenNodes"], (("n1", 10.5, -20.25, True),))
            self.assertEqual(l_profiles[0]["guide"], (("构筑总览", "简介正文"),))
            self.assertEqual(l_items["0:helm"]["affixes_zh"], ("全属性",))
            sb = l_profiles[0]["paragon"]["steps"][0]["data"][0]["screenBoard"]
            self.assertEqual(sb, (cells, targets))
            # Verify screenBoard cells remain hashable tuples for @lru_cache _board_template.
            self.assertIsNotNone(paragon_highlight._board_template(sb[0], 10.0))
            self.assertTrue(build_cache.delete_cached_build(history, url))
            self.assertIsNone(build_cache.load_cached_build(history, url))

    def test_build_panel_cache_switch_refresh_delete_and_full_url_popdown(self):
        import json
        import threading
        import tkinter as tk
        from tkinter import ttk

        url_a = "https://www.d2core.com/d4/planner?bd=urlA"
        url_b = "https://www.d2core.com/d4/planner?bd=urlB_very_long_identifier_for_dropdown"
        prof_a_cached = [{"name": "VarA", "items": {}, "skillBar": [], "guide": (("构筑总览", "旧缓存A"),)}]
        prof_b_cached = [{"name": "VarB", "items": {}, "skillBar": [], "guide": (("构筑总览", "旧缓存B"),)}]
        prof_b_fresh = [{"name": "VarB", "items": {}, "skillBar": [], "guide": (("构筑总览", "最新下载B"),)}]

        with TemporaryDirectory() as tmp:
            history_path = Path(tmp) / "build-history.json"
            history_path.write_text(
                json.dumps({url_a: "构筑A备注", url_b: "构筑B超长完整备注名称"}, ensure_ascii=False),
                encoding="utf-8",
            )
            build_cache.save_cached_build(history_path, url_a, "构筑A备注", prof_a_cached, {})
            build_cache.save_cached_build(history_path, url_b, "构筑B超长完整备注名称", prof_b_cached, {})

            fetched = []
            release_b = threading.Event()

            def fake_fetch(url):
                fetched.append(url)
                if url == url_b:
                    release_b.wait(timeout=3.0)
                    return "构筑B超长完整备注名称-新版", prof_b_fresh, {}
                return "构筑A备注", prof_a_cached, {}

            root = tk.Tk()
            try:
                root.attributes("-alpha", 0.0)
                with patch.object(build_window, "fetch_build", side_effect=fake_fetch):
                    frame = build_window.create_build_panel(
                        root, tk.StringVar(root, "简体中文"), lambda _b: None, history_path,
                    )
                    frame.pack(fill="both", expand=True)
                    link = frame.grid_slaves(row=0, column=1)[0]
                    delete_btn = frame.grid_slaves(row=0, column=3)[0]
                    tabs = next(w for w in frame.winfo_children() if isinstance(w, ttk.Notebook))
                    intro_tab = root.nametowidget(tabs.tabs()[0])
                    intro_text = next(w for w in intro_tab.winfo_children() if isinstance(w, tk.Text))

                    # Trigger popdown postcommand to verify full-URL binding & widening hook.
                    postcmd = link.cget("postcommand")
                    if postcmd:
                        root.tk.eval(postcmd)
                    root.update()

                    # Switch to url_b: immediately displays cached text while refresh is still in flight.
                    b_display = next(v for v in link.cget("values") if v.startswith(url_b))
                    link.set(b_display)
                    link.event_generate("<<ComboboxSelected>>")
                    root.update()
                    self.assertIn("旧缓存B", intro_text.get("1.0", "end"))

                    release_b.set()
                    deadline = time.monotonic() + 3.0
                    while time.monotonic() < deadline:
                        root.update()
                        if "最新下载B" in intro_text.get("1.0", "end"):
                            break
                        time.sleep(0.02)
                    self.assertIn("最新下载B", intro_text.get("1.0", "end"))
                    self.assertIn(url_b, fetched)
                    reloaded_b = build_cache.load_cached_build(history_path, url_b)
                    self.assertEqual(reloaded_b[0], "构筑B超长完整备注名称-新版")
                    self.assertEqual(reloaded_b[1][0]["guide"][0][1], "最新下载B")

                    # Delete url_b: removes from history, dropdown, and local cache.
                    delete_btn.invoke()
                    root.update()
                    self.assertIsNone(build_cache.load_cached_build(history_path, url_b))
                    self.assertNotIn(url_b, json.loads(history_path.read_text(encoding="utf-8")))
                    self.assertEqual(link.get(), "")
            finally:
                root.destroy()


if __name__ == "__main__":
    unittest.main()
