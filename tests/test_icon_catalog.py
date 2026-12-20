from pathlib import Path
import json
import sys
import tempfile
import time
import unittest
from unittest import mock

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import bag_grid
import icon_catalog


def _record(rid, label, slot, atlas="Atlas_A", u0=0.0, v0=0.0, u1=0.5, v1=0.5, rarity="legendary", category="rune"):
    return {
        "id": rid, "label": label, "slot": slot, "category": category, "rarity": rarity,
        "icon": {"atlas": atlas, "u0": u0, "v0": v0, "u1": u1, "v1": v1, "atlasWidth": 200, "atlasHeight": 200},
    }


def _gear(*records):
    return {"gear": {"items": list(records), "uniques": [], "mythics": []}}


def _glyph(seed, size=95):
    rng = np.random.RandomState(seed)
    noise = rng.randint(0, 255, (size, size), dtype=np.uint8)
    noise = cv2.GaussianBlur(noise, (0, 0), 3)
    noise = cv2.normalize(noise, None, 40, 255, cv2.NORM_MINMAX)
    bgr = cv2.merge([noise, (noise * 0.7).astype(np.uint8), (noise * 0.4).astype(np.uint8)])
    alpha = np.zeros((size, size), np.uint8)
    cv2.circle(alpha, (size // 2, size // 2), size // 2 - 3, 255, -1)
    return np.dstack([bgr, alpha])


def _template(key, seed):
    kind, name = key.split("/")
    return icon_catalog.IconTemplate(key, name, f"{name}-zh", "legendary", _glyph(seed))


def _frame(width=1920, height=1080, seed=1):
    rng = np.random.RandomState(seed)
    base = np.full((height, width), 28, np.uint8)
    return (base + rng.randint(0, 5, base.shape, dtype=np.uint8)).astype(np.uint8)


def _paste(frame, template, rect, scale=0.9):
    x0, y0, x1, y1 = rect
    side = round(min(x1 - x0, y1 - y0) * scale)
    icon = cv2.resize(template.image, (side, side), interpolation=cv2.INTER_AREA)
    alpha = icon[:, :, 3:4].astype(np.float32) / 255.0
    gray = cv2.cvtColor(icon[:, :, :3], cv2.COLOR_BGR2GRAY).astype(np.float32)[:, :, None]
    ox = x0 + (x1 - x0 - side) // 2
    oy = y0 + (y1 - y0 - side) // 2
    region = frame[oy:oy + side, ox:ox + side, None].astype(np.float32)
    frame[oy:oy + side, ox:ox + side] = (gray * alpha + region * (1 - alpha))[:, :, 0].astype(np.uint8)


def _cell_rect(grid, row, col, width=1920, height=1080):
    for key, rect in bag_grid._grid_cells(width, height):
        if key == (grid, row, col):
            return rect
    raise AssertionError("cell not found")


class RuneEntryTests(unittest.TestCase):
    def test_entries_use_slot_kind_and_chinese_labels(self):
        en = _gear(
            _record("r1", "Yul", "Rune of Ritual"),
            _record("r2", "Ber", "Rune of Invocation", u0=0.5, v0=0.5, u1=1.0, v1=1.0),
            _record("x", "Sword", "Sword", category="equipment"),
        )
        zh = _gear(_record("r1", "尤尔", "Rune of Ritual"), _record("r2", "贝", "Rune of Invocation"))
        entries = {e["key"]: e for e in icon_catalog.rune_entries(en["gear"], zh["gear"])}
        self.assertEqual(set(entries), {"ritual/Yul", "invocation/Ber"})
        self.assertEqual(entries["ritual/Yul"]["name_zh"], "尤尔")
        self.assertEqual(entries["invocation/Ber"]["name_zh"], "贝")

    def test_same_label_in_ritual_and_invocation_stay_separate(self):
        en = _gear(
            _record("a", "Tal", "Rune of Ritual"),
            _record("b", "Tal", "Rune of Invocation", u0=0.5, v0=0.5, u1=1.0, v1=1.0),
        )
        keys = {e["key"] for e in icon_catalog.rune_entries(en["gear"], {})}
        self.assertEqual(keys, {"ritual/Tal", "invocation/Tal"})

    def test_ambiguous_atlas_rectangles_are_dropped(self):
        en = _gear(
            _record("a", "Ur", "Rune of Ritual"),
            _record("b", "Nagu", "Rune of Ritual"),
            _record("c", "Yul", "Rune of Ritual", u0=0.5, v0=0.5, u1=1.0, v1=1.0),
        )
        keys = {e["key"] for e in icon_catalog.rune_entries(en["gear"], {})}
        self.assertEqual(keys, {"ritual/Yul"})

    def test_duplicate_records_of_one_rune_are_kept_once(self):
        record = _record("a", "Amn", "Rune of Ritual")
        keys = [e["key"] for e in icon_catalog.rune_entries(_gear(record, dict(record))["gear"], {})]
        self.assertEqual(keys, ["ritual/Amn"])

    def test_crop_icon_uses_normalized_uv(self):
        atlas = np.zeros((200, 100, 4), np.uint8)
        atlas[100:150, 50:100] = (10, 20, 30, 255)
        crop = icon_catalog.crop_icon(atlas, {"u0": 0.5, "v0": 0.5, "u1": 1.0, "v1": 0.75})
        self.assertEqual(crop.shape, (50, 50, 4))
        self.assertTrue((crop[:, :, 0] == 10).all())
        self.assertIsNone(icon_catalog.crop_icon(atlas, {"u0": 0.0, "v0": 0.0, "u1": 0.01, "v1": 0.01}))


class TemplateCacheTests(unittest.TestCase):
    def setUp(self):
        self.en = _gear(
            _record("a", "Yul", "Rune of Ritual", atlas="Good"),
            _record("b", "Ber", "Rune of Invocation", atlas="Missing", u0=0.5, v0=0.5, u1=1.0, v1=1.0),
        )
        self.zh = _gear(_record("a", "尤尔", "Rune of Ritual"), _record("b", "贝", "Rune of Invocation"))

    def _fetch_json(self, url):
        return self.en if "/en/" in url else self.zh

    def _fetch_atlas(self, name):
        if name == "Missing":
            raise OSError("404")
        return np.full((200, 200, 4), 255, np.uint8)

    def test_build_skips_missing_atlas_and_round_trips(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "runes"
            count = icon_catalog.build_templates(folder, self._fetch_json, self._fetch_atlas)
            self.assertEqual(count, 1)
            templates = icon_catalog.load_templates(folder)
            self.assertEqual([t.key for t in templates], ["ritual/Yul"])
            self.assertEqual(templates[0].label(english=False), "尤尔")
            self.assertEqual(templates[0].label(english=True), "Yul")
            self.assertEqual(templates[0].image.shape[2], 4)

    def test_build_fails_when_nothing_can_be_cut(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ValueError):
                icon_catalog.build_templates(
                    Path(tmp), self._fetch_json, mock.Mock(side_effect=OSError("down")),
                )

    def test_fresh_cache_does_not_hit_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            icon_catalog.build_templates(folder, self._fetch_json, self._fetch_atlas)
            offline = mock.Mock(side_effect=OSError("offline"))
            templates = icon_catalog.ensure_rune_templates(folder, fetch_json=offline, fetch_atlas=offline)
            self.assertEqual(len(templates), 1)
            offline.assert_not_called()

    def test_stale_cache_survives_failed_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            icon_catalog.build_templates(folder, self._fetch_json, self._fetch_atlas)
            index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
            index["built"] = time.time() - icon_catalog.MAX_AGE_SECONDS - 10
            (folder / "index.json").write_text(json.dumps(index), encoding="utf-8")
            offline = mock.Mock(side_effect=OSError("offline"))
            templates = icon_catalog.ensure_rune_templates(folder, fetch_json=offline, fetch_atlas=offline)
            self.assertEqual(len(templates), 1)
            offline.assert_called()

    def test_load_templates_empty_without_index(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(icon_catalog.load_templates(Path(tmp)), [])

    def test_watched_runes_reader(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "watched-runes.json"
            self.assertEqual(icon_catalog.load_watched_runes(path), frozenset())
            path.write_text(json.dumps(["ritual/Yul", 3, "invocation/Ber"]), encoding="utf-8")
            self.assertEqual(icon_catalog.load_watched_runes(path), {"ritual/Yul", "invocation/Ber"})
            path.write_text("{broken", encoding="utf-8")
            self.assertEqual(icon_catalog.load_watched_runes(path), frozenset())


class RuneIconScannerTests(unittest.TestCase):
    def setUp(self):
        self.yul = _template("ritual/Yul", 11)
        self.ber = _template("invocation/Ber", 29)
        self.scanner = bag_grid.RuneIconScanner([self.yul, self.ber])

    def test_recognises_bottom_right_cell_of_current_inventory_layout(self):
        frame = _frame(width=1280, height=720)
        # Bottom-right socketable cell measured in the 3840x2160 game capture,
        # scaled to the 1280x720 test frame.
        rect = (1213, 589, 1250, 643)
        _paste(frame, self.yul, rect)
        marks = self.scanner.markers(frame, english=True)
        self.assertEqual([mark[3][2] for mark in marks], ["Yul"])
        self.assertTrue(rect[0] <= marks[0][0] < rect[2])
        self.assertTrue(rect[1] <= marks[0][1] < rect[3])

    def test_recognises_rune_in_bag_and_stash_cells(self):
        frame = _frame()
        _paste(frame, self.yul, _cell_rect("bag", 1, 4))
        _paste(frame, self.ber, _cell_rect("stash", 2, 3))
        marks = self.scanner.markers(frame, english=True)
        labels = sorted(m[3][2] for m in marks if m[3][0] == "icon_label")
        self.assertEqual(labels, ["Ber", "Yul"])
        colors = {m[3][2]: m[3][1] for m in marks if m[3][0] == "icon_label"}
        self.assertEqual(colors["Yul"], bag_grid.RITUAL_COLOR)
        self.assertEqual(colors["Ber"], bag_grid.INVOCATION_COLOR)

    def test_uses_chinese_label_by_default(self):
        frame = _frame()
        _paste(frame, self.yul, _cell_rect("bag", 0, 0))
        marks = self.scanner.markers(frame, english=False)
        self.assertEqual([m[3][2] for m in marks if m[3][0] == "icon_label"], ["Yul-zh"])

    def test_watched_rune_gets_highlight(self):
        frame = _frame()
        _paste(frame, self.yul, _cell_rect("bag", 0, 2))
        _paste(frame, self.ber, _cell_rect("bag", 0, 3))
        marks = self.scanner.markers(frame, watched=frozenset({"ritual/Yul"}))
        watch = [m for m in marks if m[3][0] == "icon_watch"]
        self.assertEqual(len(watch), 1)
        rect = _cell_rect("bag", 0, 2)
        self.assertEqual((watch[0][0], watch[0][1]), (rect[0] + 2, rect[1] + 2))

    def test_empty_cells_and_unknown_art_are_ignored(self):
        frame = _frame()
        _paste(frame, _template("ritual/Other", 777), _cell_rect("bag", 2, 5))
        self.assertEqual(self.scanner.markers(frame), [])

    def test_unchanged_cells_are_not_rescanned(self):
        frame = _frame()
        _paste(frame, self.yul, _cell_rect("bag", 1, 1))
        with mock.patch.object(self.scanner, "classify", wraps=self.scanner.classify) as spy:
            self.scanner.markers(frame)
            first = spy.call_count
            self.scanner.markers(frame)
        self.assertEqual(first, 1)
        self.assertEqual(spy.call_count, first)

    def test_changed_cell_drops_label_until_rechecked(self):
        frame = _frame()
        rect = _cell_rect("bag", 1, 1)
        _paste(frame, self.yul, rect)
        self.assertEqual(len(self.scanner.markers(frame)), 1)
        frame[rect[1]:rect[3], rect[0]:rect[2]] = 28
        self.assertEqual(self.scanner.markers(frame), [])

    def test_tooltip_box_skips_occluded_cells(self):
        frame = _frame()
        rect = _cell_rect("bag", 1, 1)
        _paste(frame, self.yul, rect)
        box = (rect[0] - 5, rect[1] - 5, 80, 80)
        self.assertEqual(self.scanner.markers(frame, tooltip_box=box), [])
        self.assertEqual(len(self.scanner.markers(frame)), 1)

    def test_batch_budget_limits_new_classifications(self):
        frame = _frame()
        for col in range(6):
            _paste(frame, self.yul, _cell_rect("bag", 0, col))
        first = self.scanner.markers(frame, budget=2)
        self.assertEqual(len(first), 2)
        for _ in range(4):
            result = self.scanner.markers(frame, budget=2)
        self.assertEqual(len(result), 6)

    def test_bright_scene_is_not_treated_as_a_panel(self):
        frame = _frame()
        _paste(frame, self.yul, _cell_rect("bag", 1, 1))
        frame[:] = np.maximum(frame, 200)
        self.assertEqual(self.scanner.markers(frame), [])

    def test_no_templates_means_no_markers(self):
        self.assertEqual(bag_grid.RuneIconScanner().markers(_frame()), [])

    def test_shared_stone_silhouette_separates_by_inner_glyph(self):
        base = np.zeros((64, 64, 4), dtype=np.uint8)
        rng = np.random.default_rng(42)
        stone = np.zeros((64, 64), dtype=np.uint8)
        cv2.circle(stone, (32, 32), 26, 1, -1)
        base[:, :, 0:3][stone > 0] = rng.integers(75, 165, size=(int(stone.sum()), 3), dtype=np.uint8)
        base[:, :, 3][stone > 0] = 255
        img_a = base.copy()
        img_b = base.copy()
        # Small center glyphs that differ cleanly while the shared outer stone dominates full-icon NCC.
        cv2.line(img_a, (24, 24), (40, 40), (90, 220, 250, 255), 3)
        cv2.line(img_b, (24, 40), (40, 24), (90, 220, 250, 255), 3)
        tmpl_a = icon_catalog.IconTemplate("ritual/Moni", "Moni", "莫尼", "magic", img_a)
        tmpl_b = icon_catalog.IconTemplate("ritual/Noc", "Noc", "诺克", "rare", img_b)
        scanner = bag_grid.RuneIconScanner([tmpl_a, tmpl_b])
        frame = _frame()
        _paste(frame, tmpl_a, _cell_rect("bag", 0, 1))
        marks = scanner.markers(frame, english=False)
        self.assertEqual([m[3][2] for m in marks if m[3][0] == "icon_label"], ["莫尼"])

    def test_bundled_fallback_loads_nagu_when_missing_from_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / "index.json").write_text(
                json.dumps({"version": icon_catalog.INDEX_VERSION, "built": time.time(), "entries": []}),
                encoding="utf-8",
            )
            with mock.patch.object(icon_catalog, "template_dir", return_value=cache):
                loaded = icon_catalog.ensure_rune_templates()
        by_key = {t.key: t for t in loaded}
        self.assertIn("ritual/Nagu", by_key)
        self.assertEqual(by_key["ritual/Nagu"].label(False), "纳古")
        self.assertEqual(by_key["ritual/Nagu"].label(True), "Nagu")


if __name__ == "__main__":
    unittest.main()
