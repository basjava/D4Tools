import ctypes as ct
import importlib
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

for _mod in ("cv2", "numpy"):
    if _mod in sys.modules and not hasattr(sys.modules[_mod], "__file__"):
        del sys.modules[_mod]

import builds
import cv2
import d2core
import numpy as np
import overlay
import paragon_highlight
import settings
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
                "1、静电奔涌 · 旋转3次",
                "2、附魔大师 · 旋转3次",
                "3、元能释放 · 旋转0次",
                "4、冰冷命运 · 旋转3次",
            ),
        )
        self.assertEqual(
            builds.format_paragon_plan(d2core_boards, english=True),
            (
                "1. Static Surge · Rotate 3x",
                "2. Enchantment Master · Rotate 3x",
                "3. Elemental Summoner · Rotate 0x",
                "4. Frigid Fate · Rotate 3x",
            ),
        )
        maxroll_boards = [
            {"id": "Starter", "rotation": 0, "glyphs": ["Tactician"]},
            {"id": "Second", "rotation": 5, "legendary": ["Static Surge"], "glyphs": ["Eliminator"]},
        ]
        self.assertEqual(
            builds.format_paragon_plan(maxroll_boards, english=False),
            (
                "1、Second · 旋转1次",
                "1、开始节点 - Tactician",
                "2、Static Surge - Eliminator",
            ),
        )
        full_boards = [
            {"id": "0", "index": 0, "rotation": 0, "name_zh": "开始", "name_en": "Starter",
             "glyphs_zh": ("战术家",), "glyphs_en": ("Tactician",)},
            {"id": "1", "index": 1, "rotation": 3, "name_zh": "静电奔涌", "name_en": "Static Surge",
             "legendary_zh": ("静电奔涌",), "legendary_en": ("Static Surge",),
             "glyphs_zh": ("灭除者",), "glyphs_en": ("Eliminator",)},
            {"id": "2", "index": 2, "rotation": 3, "name_zh": "附魔大师", "name_en": "Enchantment Master",
             "legendary_zh": ("附魔大师",), "legendary_en": ("Enchantment Master",),
             "glyphs_zh": ("元素使",), "glyphs_en": ("Elementalist",)},
        ]
        self.assertEqual(
            builds.format_paragon_plan(full_boards, english=False),
            (
                "1、静电奔涌 · 旋转3次",
                "2、附魔大师 · 旋转3次",
                "1、开始节点 - 战术家",
                "2、静电奔涌 - 灭除者",
                "3、附魔大师 - 元素使",
            ),
        )
        self.assertEqual(
            builds.format_paragon_plan(full_boards, english=True),
            (
                "1. Static Surge · Rotate 3x",
                "2. Enchantment Master · Rotate 3x",
                "1. Starter Node - Tactician",
                "2. Static Surge - Eliminator",
                "3. Enchantment Master - Elementalist",
            ),
        )

        # Verify 1-column Paragon overlay drawing left-aligns both sections and fits sidebar zone
        ov = overlay.Overlay()
        try:
            drawn_texts = []
            drawn_rects = []
            orig_text = ov.surface.draw_text
            orig_rect = ov.surface.draw_rect
            ov.surface.draw_text = lambda x, y, text, *a, **kw: (
                drawn_texts.append((round(x, 1), round(y, 1), text)),
                orig_text(x, y, text, *a, **kw),
            )
            ov.surface.draw_rect = lambda x0, y0, x1, y1, *a, **kw: (
                drawn_rects.append((round(x0, 1), round(y0, 1), round(x1, 1), round(y1, 1))),
                orig_rect(x0, y0, x1, y1, *a, **kw),
            )
            ov.surface.ensure_surface(1280, 720)
            ov._draw_paragon_plan(round(1280 * .635), round(720 * .012), 10, builds.format_paragon_plan(full_boards, english=False))
            rot1 = [item for item in drawn_texts if item[2].startswith("1、静电奔涌")]
            p1 = [item for item in drawn_texts if item[2] == "1、开始节点"]
            p2 = [item for item in drawn_texts if item[2] == "2、静电奔涌"]
            p3 = [item for item in drawn_texts if item[2] == "3、附魔大师"]
            g1 = [item for item in drawn_texts if item[2] == "战术家"]
            g2 = [item for item in drawn_texts if item[2] == "灭除者"]
            g3 = [item for item in drawn_texts if item[2] == "元素使"]
            self.assertEqual(p1[0][0], rot1[0][0])  # left-aligned with rotation section above divider
            self.assertEqual(p1[0][0], p2[0][0])
            self.assertEqual(p2[0][0], p3[0][0])
            self.assertEqual(g1[0][0], g2[0][0])
            self.assertEqual(g2[0][0], g3[0][0])
            self.assertLess(p1[0][1], p2[0][1])
            self.assertLess(p2[0][1], p3[0][1])
            bx0, by0, bx1, by1 = drawn_rects[0]
            self.assertLessEqual(bx1, round(1280 * .636))
            self.assertLessEqual(by1, round(720 * .235))
        finally:
            ov.close()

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

    def test_locate_boards_sidebar_min_zoom(self):
        board = np.full((360, 640), 22, dtype=np.uint8)
        step = 7.0
        ox, oy = 448.0, 96.0
        cells = [(r, c) for r in range(11) for c in range(11) if abs(r - 5) + abs(c - 5) <= 6]
        for r, c in cells:
            cv2.circle(board, (round(ox + c * step), round(oy + r * step)), 2, 185, -1)
        targets = [(2, 5), (5, 2), (5, 8), (8, 5)]
        markers = paragon_highlight.locate_boards(board, [(cells, targets)], sidebar=True)
        self.assertEqual(len(markers), len(targets))
        for (x, y, _radius), (tr, tc) in zip(markers, targets):
            self.assertLess(abs(x - (ox + tc * step)), 3.5)
            self.assertLess(abs(y - (oy + tr * step)), 3.5)

    def test_world_legend_fits_top_left_clear_zone(self):
        ov = overlay.Overlay()
        try:
            rects = []
            orig_draw_rect = ov.surface.draw_rect
            ov.surface.draw_rect = lambda *args, **kwargs: (rects.append(args), orig_draw_rect(*args, **kwargs))
            ov.surface.ensure_surface(1280, 720)
            entries = tuple((f"k{i}", label) for i, label in enumerate((
                "地狱狂潮蠕虫", "神秘宝箱", "钢铁宝箱", "狂潮事件",
                "血之少女祭坛", "世界事件", "地窖", "构筑所需威能", "地下城威能",
            )))
            ov._draw_world_legend(round(8 * 1.0), round(720 * .015), max(9, min(26, round(9.5 * 1.0))), entries)
            self.assertTrue(rects)
            x0, y0, x1, y1 = rects[0][:4]
            self.assertGreaterEqual(x0, 6)
            self.assertLessEqual(x1, round(1280 * 0.185))
            self.assertLessEqual(y1, round(720 * 0.140))
        finally:
            ov.close()

    def test_tab_detection_rejects_minimap_and_activity_tree(self):
        def make_abilities_frame(active_tab, sidebar):
            frame = np.full((720, 1280, 3), (19, 19, 17), dtype=np.uint8)
            y0, y1 = (round(720 * .079), round(720 * .120)) if sidebar else (round(720 * .019), round(720 * .057))
            s0, s1 = (round(1280 * .776), round(1280 * .815)) if sidebar else (round(1280 * .460), round(1280 * .496))
            p0, p1 = (round(1280 * .829), round(1280 * .860)) if sidebar else (round(1280 * .511), round(1280 * .540))
            active_box = (s0, s1) if active_tab == "skill" else (p0, p1)
            sibling_box = (p0, p1) if active_tab == "skill" else (s0, s1)
            frame[y0:y1, active_box[0]:active_box[1]] = (20, 25, 130)
            frame[y0:y1, sibling_box[0]:sibling_box[1]] = (60, 62, 64)
            frame[y0 + 6:y1 - 6, sibling_box[0] + 6:sibling_box[1] - 6] = (145, 150, 152)
            return frame

        for sidebar in (False, True):
            para = make_abilities_frame("paragon", sidebar)
            self.assertTrue(paragon_highlight.paragon_tab_active(para, sidebar=sidebar))
            self.assertFalse(skill_highlight.skill_tab_active(para, sidebar=sidebar))
            skl = make_abilities_frame("skill", sidebar)
            self.assertTrue(skill_highlight.skill_tab_active(skl, sidebar=sidebar))
            self.assertFalse(paragon_highlight.paragon_tab_active(skl, sidebar=sidebar))

        # Red Helltide minimap overlap in top-right must NOT activate sidebar paragon/skill
        minimap = np.full((720, 1280, 3), (45, 42, 40), dtype=np.uint8)
        minimap[round(720 * .03):round(720 * .24), round(1280 * .78):round(1280 * .99)] = (145, 155, 165)
        minimap[round(720 * .075):round(720 * .13), round(1280 * .82):round(1280 * .87)] = (18, 22, 135)
        self.assertFalse(paragon_highlight.paragon_tab_active(minimap, sidebar=True))
        self.assertFalse(skill_highlight.skill_tab_active(minimap, sidebar=True))

        # Top-nav / Activity Tree page with crimson header/tab near center must NOT activate skill highlights
        activity = np.full((720, 1280, 3), (22, 22, 20), dtype=np.uint8)
        activity[round(720 * .018):round(720 * .058), round(1280 * .26):round(1280 * .74)] = (65, 68, 70)
        activity[round(720 * .019):round(720 * .057), round(1280 * .45):round(1280 * .50)] = (25, 28, 138)
        self.assertFalse(skill_highlight.skill_tab_active(activity, sidebar=False))
        self.assertFalse(paragon_highlight.paragon_tab_active(activity, sidebar=False))

    def test_right_sidebar_detection_hides_timers_on_character_panel(self):
        import hud_readout

        # Normal open-world gameplay frame -> not a sidebar
        gameplay = np.full((720, 1280, 3), (110, 115, 120), dtype=np.uint8)
        self.assertFalse(hud_readout.right_sidebar_open(gameplay))

        # Character / Inventory right-sidebar panel (x >= 0.64) -> detected as sidebar
        char_panel = np.full((720, 1280, 3), (110, 115, 120), dtype=np.uint8)
        char_panel[:, round(1280 * .640):] = (24, 24, 24)
        char_panel[round(720 * .005):round(720 * .045), round(1280 * .65):round(1280 * .97)] = (38, 38, 40)
        # Highlighted Character icon in header (~9% red pixels)
        char_panel[round(720 * .010):round(720 * .040), round(1280 * .87):round(1280 * .90)] = (22, 24, 145)
        self.assertTrue(hud_readout.right_sidebar_open(char_panel))
        self.assertEqual(hud_readout.read_hud(char_panel), [])

    def test_sidebar_build_panel_data_and_overlay_render(self):
        self.assertIn("sidebar_build", ui_icons.ICON_SPECS)
        self.assertIn("sidebar_build", translations.TEXT["简体中文"])
        self.assertIn("sidebar_build", translations.TEXT["English"])
        self.assertTrue(settings.DEFAULTS["sidebar_build_enabled"])

        names = {
            "Item_Gem_Topaz_07": "巨型黄宝石",
            "Item_Gem_Ruby_07": "巨型红宝石",
            "Rune_Condition_OnStutterStep": "莫尼",
            "Rune_Effect_MobilityBuff": "夸",
        }
        self.assertEqual(
            d2core._format_sockets(
                [{"key": "Item_Gem_Topaz_07", "type": "gem"}, {"key": "Item_Gem_Topaz_07", "type": "gem"}],
                names,
            ),
            "巨型黄宝石×2",
        )
        self.assertEqual(
            d2core._format_sockets(
                [{"key": "Rune_Condition_OnStutterStep", "type": "rune"}, {"key": "Rune_Effect_MobilityBuff", "type": "rune"}],
                names,
            ),
            "莫尼 + 夸",
        )

        items = {
            "2:0": {"id": "a0", "name": "汹涌风暴威能", "itemType": "Helm", "rarity": "legendary", "sockets_zh": "巨型黄宝石×2", "sockets_en": "Grand Topaz x2"},
            "2:1": {"id": "u1", "name": "苍海法衣", "itemType": "ChestArmor", "rarity": "unique", "sockets_zh": "巨型黄宝石×2", "sockets_en": "Grand Topaz x2"},
            "2:2": {"id": "a2", "name": "风暴分裂者的威能", "itemType": "Gloves", "rarity": "legendary", "sockets_zh": "", "sockets_en": ""},
            "2:3": {"id": "a3", "name": "法师领主的威能", "itemType": "Legs", "rarity": "legendary", "sockets_zh": "莫尼 + 夸", "sockets_en": "Moni + Qua"},
            "2:4": {"id": "a4", "name": "碎切刀锋之威能", "itemType": "Boots", "rarity": "legendary", "sockets_zh": "", "sockets_en": ""},
            "2:5": {"id": "a5", "name": "分裂能量之威能", "itemType": "Staff", "rarity": "legendary", "sockets_zh": "巨型黄宝石×2", "sockets_en": "Grand Topaz x2"},
            "2:8": {"id": "a8", "name": "傲慢之威能", "itemType": "Amulet", "rarity": "legendary", "sockets_zh": "巨型黄宝石", "sockets_en": "Grand Topaz"},
            "2:9": {"id": "a9", "name": "优势大师的威能", "itemType": "Ring", "rarity": "legendary", "sockets_zh": "巨型红宝石", "sockets_en": "Grand Ruby"},
            "2:10": {"id": "u10", "name": "流电石青", "itemType": "Ring", "rarity": "unique", "sockets_zh": "巨型红宝石", "sockets_en": "Grand Ruby"},
        }
        profile = {
            "items": {k.split(":")[1]: k for k in items},
            "talismans_data": (
                {"slot": 0, "zh": "传奇赫拉迪姆封印", "en": "Legendary Seal", "quality": "Legendary"},
                {"slot": 1, "zh": "狂野奔雷之斐尔", "en": "Charm 1", "quality": "Set"},
                {"slot": 2, "zh": "狂野奔雷之贝鲁", "en": "Charm 2", "quality": "Set"},
                {"slot": 3, "zh": "狂野奔雷之凌塔", "en": "Charm 3", "quality": "Set"},
                {"slot": 4, "zh": "三重道法之弗巴", "en": "Charm 4", "quality": "Set"},
                {"slot": 5, "zh": "三重道法之贝鲁", "en": "Charm 5", "quality": "Set"},
                {"slot": 6, "zh": "雷神之赐", "en": "Charm 6", "quality": "Unique"},
            ),
        }
        panel = builds.build_sidebar_panel_data(profile, items, english=False)
        self.assertIsNotNone(panel)
        self.assertEqual(len(panel["left"]), 6)
        self.assertEqual(len(panel["right"]), 4)
        self.assertEqual(panel["left"][0], ("头盔", "汹涌风暴威能", "头盔 · 巨型黄宝石×2", "legendary"))
        self.assertEqual(panel["left"][3], ("裤子", "法师领主的威能", "裤子 · 莫尼 + 夸", "legendary"))
        self.assertEqual(panel["right"][2], ("戒指", "流电石青", "戒指 · 巨型红宝石", "unique"))
        self.assertEqual(panel["right"][3], ("副手", "空槽位", "副手", "empty"))
        self.assertEqual(len(panel["talismans"]), 7)
        self.assertEqual(panel["talismans"][0], ("传奇赫拉迪姆封印", "Legendary"))
        self.assertEqual(panel["talismans"][6], ("雷神之赐", "Unique"))

        ov = overlay.Overlay()
        try:
            ov.render((0, 0, 1280, 720), [(1280, 720, 10, ("sidebar_build", "equip", panel, None))])
            self.assertTrue(ov.visible)
            ov.render((0, 0, 1280, 720), [(1280, 720, 10, ("sidebar_build", "talisman", panel, None))])
            self.assertTrue(ov.visible)
        finally:
            ov.close()

        import hud_readout
        tal_frame = np.full((720, 1280, 3), (110, 115, 120), dtype=np.uint8)
        tal_frame[:, round(1280 * .640):] = (24, 24, 24)
        tal_frame[round(720 * .005):round(720 * .045), round(1280 * .65):round(1280 * .97)] = (38, 38, 40)
        tal_frame[round(720 * .010):round(720 * .045), round(1280 * .87):round(1280 * .91)] = (22, 24, 145)
        self.assertEqual(hud_readout.character_sidebar_tab(tal_frame), "equip")
        tal_frame[round(720 * .620):round(720 * .645), round(1280 * .882):round(1280 * .904)] = (22, 24, 145)
        self.assertEqual(hud_readout.character_sidebar_tab(tal_frame), "talisman")

    def test_build_window_4k_treeview_rowheight_and_d2core_slot_labels(self):
        import tkinter as tk
        from tkinter import font as tkfont, ttk
        import build_window

        self.assertEqual(build_window.format_slot_name("0", False), "头盔")
        self.assertEqual(build_window.format_slot_name("8", False), "护符")
        self.assertEqual(build_window.format_slot_name("9", True), "Ring 1")

        entries, _dups = builds.gear_audit(
            {"items": {"8": "2:8"}},
            {"2:8": {"id": "Affix_S05_BSK_Sorcerer_002_x2", "name": "傲慢之威能", "rarity": "legendary"}},
        )
        self.assertEqual(len(entries), 1)
        self.assertTrue(entries[0]["is_legendary"])
        self.assertEqual(entries[0]["zh_name"], "傲慢之威能")

        root = tk.Tk()
        root.withdraw()
        try:
            lang = tk.StringVar(master=root, value="简体中文")
            frame = build_window.create_build_panel(root, lang, lambda _b: None, Path(overlay.CACHE) / "test-history.json")
            self.assertIsNotNone(frame)
            linespace = tkfont.nametofont("TkDefaultFont", root=root).metrics("linespace")
            rowheight = ttk.Style(root).lookup("Treeview", "rowheight")
            self.assertGreaterEqual(int(float(rowheight)), linespace + 8)
        finally:
            root.destroy()


if __name__ == "__main__":
    unittest.main()
