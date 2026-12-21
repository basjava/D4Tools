"""Unit tests for dungeon recognition, fog prediction, and template pack library."""
from pathlib import Path
import sys
import tempfile
import time
import unittest
import zipfile

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import dungeon_map
import hotkeys
import settings
import ui_icons


def _make_l_corridor(size=256):
    mask = np.zeros((size, size), dtype=np.uint8)
    # Long vertical arm on the left + bottom horizontal arm + end room.
    cv2.rectangle(mask, (40, 28), (74, 220), 255, -1)
    cv2.rectangle(mask, (40, 186), (220, 220), 255, -1)
    cv2.rectangle(mask, (186, 150), (232, 232), 255, -1)
    return mask


def _make_cross_layout(size=256):
    mask = np.zeros((size, size), dtype=np.uint8)
    cv2.rectangle(mask, (110, 24), (146, 232), 255, -1)
    cv2.rectangle(mask, (24, 110), (232, 146), 255, -1)
    cv2.rectangle(mask, (96, 96), (160, 160), 255, -1)
    return mask


def _make_loop_layout(size=256):
    mask = np.zeros((size, size), dtype=np.uint8)
    cv2.rectangle(mask, (42, 42), (214, 214), 255, -1)
    cv2.rectangle(mask, (82, 82), (174, 174), 0, -1)
    # Top alcove
    cv2.rectangle(mask, (108, 18), (148, 52), 255, -1)
    return mask


def _render_dungeon_tab_frame(mask_256, width=1280, height=720, scale=1.6):
    """Embed a 256x256 dungeon mask into a synthetic dark-fog Tab map frame."""
    frame = np.full((height, width, 4), (18, 16, 14, 255), dtype=np.uint8)
    mw = int(round(mask_256.shape[1] * scale))
    mh = int(round(mask_256.shape[0] * scale))
    scaled = cv2.resize(mask_256, (mw, mh), interpolation=cv2.INTER_NEAREST)
    ox = (width - mw) // 2
    oy = (height - mh) // 2
    sub = frame[oy:oy + mh, ox:ox + mw]
    # Low-saturation neutral parchment-gray walkable dungeon floor.
    sub[scaled > 0] = (118, 122, 126, 255)
    return frame


class DungeonNameAndHashTests(unittest.TestCase):
    def test_match_dungeon_name_catalog_fuzzy_and_custom(self):
        self.assertEqual(dungeon_map.match_dungeon_name("盲目洞穴")[0], "blind_burrows")
        self.assertEqual(dungeon_map.match_dungeon_name("Blind Burrows")[0], "blind_burrows")
        self.assertEqual(dungeon_map.match_dungeon_name("  盲目洞穴 - 梦魇  ")[0], "blind_burrows")
        self.assertEqual(dungeon_map.match_dungeon_name("Blind Burrow")[0], "blind_burrows")
        custom = dungeon_map.match_dungeon_name("Brand New Seasonal Vault")
        self.assertIsNotNone(custom)
        self.assertEqual(custom[0], "brand_new_seasonal_vault")
        self.assertIsNone(dungeon_map.match_dungeon_name(""))

    def test_normalize_mask_and_phash_consistency(self):
        m = _make_l_corridor()
        res = dungeon_map.normalize_mask(m, size=256)
        self.assertIsNotNone(res)
        norm, bbox, scale = res
        self.assertEqual(norm.shape, (256, 256))
        self.assertGreater(scale, 0.0)
        self.assertEqual(bbox[2], 193)
        h1 = dungeon_map.compute_phash(norm)
        h2 = dungeon_map.compute_phash(norm)
        self.assertEqual(len(h1), 16)
        self.assertEqual(h1, h2)


class DungeonMaskExtractionTests(unittest.TestCase):
    def test_detects_dark_fog_tab_map_and_rejects_colorful_gameplay(self):
        full = _make_l_corridor()
        tab_frame = _render_dungeon_tab_frame(full)
        self.assertTrue(dungeon_map.is_dungeon_tab_map(tab_frame))
        extracted = dungeon_map.extract_dungeon_map_mask(tab_frame)
        self.assertIsNotNone(extracted)
        mask, rect = extracted
        self.assertEqual(mask.shape, (rect[3], rect[2]))
        self.assertGreater(int((mask > 0).sum()), 2000)

        # Bright colorful gameplay frame should be rejected.
        gameplay = np.full((720, 1280, 4), (40, 140, 210, 255), dtype=np.uint8)
        self.assertFalse(dungeon_map.is_dungeon_tab_map(gameplay))
        self.assertIsNone(dungeon_map.extract_dungeon_map_mask(gameplay))


class DungeonPredictionTests(unittest.TestCase):
    def test_partial_match_distinguishes_layouts_and_predicts_unexplored(self):
        layouts = {
            "l_corridor": _make_l_corridor(),
            "cross": _make_cross_layout(),
            "loop": _make_loop_layout(),
        }
        # Reveal roughly the top-left ~40% of the L-corridor (vertical arm down to y=135).
        partial = np.zeros_like(layouts["l_corridor"])
        cv2.rectangle(partial, (40, 28), (74, 135), 255, -1)
        # Wait: add the corner bend so L-shape is distinguishable from a straight bar in cross.
        partial_roi = np.zeros((320, 320), dtype=np.uint8)
        target_l = layouts["l_corridor"]
        cv2.rectangle(partial, (40, 186), (110, 220), 255, -1)
        # Place into a larger ROI offset cleanly.
        partial_roi[32:288, 32:288] = cv2.bitwise_and(target_l, partial)

        scores = {}
        alignments = {}
        for name, tpl in layouts.items():
            align = dungeon_map.match_partial_to_template(partial_roi, tpl)
            if align is not None:
                scores[name] = align[0]
                alignments[name] = align

        self.assertIn("l_corridor", scores)
        best_name = max(scores, key=scores.get)
        self.assertEqual(best_name, "l_corridor", f"scores={scores}")
        self.assertGreater(scores["l_corridor"], 0.78)

        polys = dungeon_map.predict_unexplored_polygons(
            partial_roi, (100, 80), target_l, alignments["l_corridor"],
        )
        self.assertGreater(len(polys), 0)
        # Predicted polygons should not substantially overlap the explored area.
        pred_mask = np.zeros_like(partial_roi)
        for flat in polys:
            pts = np.asarray(flat, dtype=np.int32).reshape(-1, 2) - np.array([100, 80])
            cv2.fillPoly(pred_mask, [pts], 255)
        explored_area = float((partial_roi > 0).sum())
        overlap = float(np.logical_and(pred_mask > 0, partial_roi > 0).sum())
        self.assertLess(overlap / max(1.0, explored_area), 0.05)


class DungeonLibraryAndPackTests(unittest.TestCase):
    def test_record_merge_reload_and_zip_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib_dir = Path(tmp) / "lib"
            lib = dungeon_map.DungeonLibrary(lib_dir)
            m_full = _make_l_corridor()
            m_part1 = m_full.copy()
            m_part1[195:, :] = 0
            # Add partial first, then full -> IoU/containment merges into same variant!
            action1, vid1 = lib.record_mask("blind_burrows", m_part1)
            self.assertEqual(action1, "added")
            action2, vid2 = lib.record_mask("blind_burrows", m_full)
            self.assertEqual(action2, "merged")
            self.assertEqual(vid1, vid2)
            # Distinct layout -> new variant.
            action3, vid3 = lib.record_mask("blind_burrows", _make_cross_layout())
            self.assertEqual(action3, "added")
            self.assertNotEqual(vid3, vid1)
            self.assertEqual(lib.total_variants(), 2)

            # Reload from disk.
            lib2 = dungeon_map.DungeonLibrary(lib_dir)
            self.assertEqual(lib2.total_variants(), 2)

            # Export and import into fresh library.
            pack_path = Path(tmp) / "pack.zip"
            exported = lib2.export_pack(pack_path)
            self.assertEqual(exported, 2)

            lib3 = dungeon_map.DungeonLibrary(Path(tmp) / "lib3")
            added, merged = lib3.import_pack(pack_path)
            self.assertEqual((added, merged), (2, 0))
            self.assertEqual(lib3.total_variants(), 2)

            # Unsafe zip path must be rejected.
            bad_zip = Path(tmp) / "bad.zip"
            with zipfile.ZipFile(bad_zip, "w") as zf:
                zf.writestr("../evil.png", b"nope")
            with self.assertRaises(ValueError):
                lib3.import_pack(bad_zip)


class DungeonTrackerTests(unittest.TestCase):
    def test_tracker_snapshot_hashable_and_capture_latest(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = dungeon_map.DungeonLibrary(Path(tmp) / "lib")
            reader = dungeon_map.DungeonNameReader(ocr_fn=lambda _c: "Blind Burrows", interval=0.0)
            tracker = dungeon_map.DungeonTracker(lib, reader, match_interval=0.0)
            try:
                frame = _render_dungeon_tab_frame(_make_l_corridor())
                # Feed gameplay tick first to trigger name OCR.
                self.assertIsNone(tracker.update(frame, 1.0, hud_active=True, english=True))
                deadline = time.monotonic() + 2.0
                while reader.current is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertIsNotNone(reader.current)

                # Now open Tab dungeon map.
                snap = tracker.update(frame, 2.0, hud_active=False, english=True)
                self.assertIsNotNone(snap)
                hash(snap)
                self.assertEqual(snap[0], "Blind Burrows")

                # Manual capture records it into the library.
                cap = tracker.capture_latest(english=True)
                self.assertIsNotNone(cap)
                self.assertEqual(cap[0], "added")
                self.assertEqual(lib.total_variants(), 1)

                # Allow background match to complete and verify snapshot stays hashable.
                time.sleep(0.15)
                snap2 = tracker.update(frame, 3.0, hud_active=False, english=True)
                self.assertIsNotNone(snap2)
                hash(snap2)
                self.assertGreater(snap2[2], 70)
            finally:
                tracker.close()

    def test_auto_capture_stability_cooldown_growth_and_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = dungeon_map.DungeonLibrary(Path(tmp) / "lib")
            reader = dungeon_map.DungeonNameReader(ocr_fn=lambda _c: "Blind Burrows", interval=0.0)
            tracker = dungeon_map.DungeonTracker(
                lib, reader, match_interval=0.0,
                auto_capture=True, auto_capture_stable=1.0, auto_capture_cooldown=15.0,
            )
            try:
                base_mask = _make_l_corridor()
                part_mask = base_mask.copy()
                part_mask[190:, :] = 0
                frame_part = _render_dungeon_tab_frame(part_mask, scale=1.9)
                frame_full = _render_dungeon_tab_frame(base_mask, scale=1.9)

                # Unknown name -> must NOT auto-capture even after stability window.
                tracker.update(frame_part, 0.0, hud_active=False, english=False)
                tracker.update(frame_part, 1.5, hud_active=False, english=False)
                time.sleep(0.1)
                self.assertEqual(lib.total_variants(), 0)

                # Disabled auto-capture -> must NOT auto-capture.
                tracker.update(frame_part, 1.6, hud_active=True, english=False)
                deadline = time.monotonic() + 2.0
                while reader.current is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertIsNotNone(reader.current)
                tracker.set_auto_capture(False)
                tracker.update(frame_part, 2.0, hud_active=False, english=False)
                tracker.update(frame_part, 3.5, hud_active=False, english=False)
                time.sleep(0.1)
                self.assertEqual(lib.total_variants(), 0)

                # Tiny explored area (< 4%) -> must NOT auto-capture.
                tracker.set_auto_capture(True)
                tiny_mask = np.zeros((256, 256), dtype=np.uint8)
                cv2.rectangle(tiny_mask, (100, 100), (140, 140), 255, -1)
                frame_tiny = _render_dungeon_tab_frame(tiny_mask, scale=1.0)
                tracker.update(frame_tiny, 4.0, hud_active=False, english=False)
                tracker.update(frame_tiny, 5.5, hud_active=False, english=False)
                time.sleep(0.1)
                self.assertEqual(lib.total_variants(), 0)

                # Known name + >= 4% area + stable >= 1.0s -> auto-captures and shows toast.
                tracker.update(frame_part, 10.0, hud_active=False, english=False)
                tracker.update(frame_part, 10.5, hud_active=False, english=False)
                time.sleep(0.1)
                self.assertEqual(lib.total_variants(), 0)
                tracker.update(frame_part, 11.1, hud_active=False, english=False)
                deadline = time.monotonic() + 2.0
                while lib.total_variants() == 0 and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertEqual(lib.total_variants(), 1)
                snap = tracker.update(frame_part, 11.5, hud_active=False, english=False)
                self.assertIn("已自动收录", snap[5])
                self.assertEqual(lib.get_variants("blind_burrows")[0][0], "blind_burrows")
                samples_after_first = lib._manifest["dungeons"]["blind_burrows"]["variants"][0]["samples"]
                self.assertEqual(samples_after_first, 1)

                # Same mask inside cooldown -> must NOT re-record.
                tracker.update(frame_part, 13.0, hud_active=False, english=False)
                tracker.update(frame_part, 14.5, hud_active=False, english=False)
                time.sleep(0.1)
                self.assertEqual(lib._manifest["dungeons"]["blind_burrows"]["variants"][0]["samples"], 1)

                # >= 10% explored area growth inside cooldown -> merges and increments samples!
                tracker.update(frame_full, 15.0, hud_active=False, english=False)
                if tracker._pending is not None:
                    tracker._pending.result(timeout=2.0)
                tracker.update(frame_full, 16.2, hud_active=False, english=False)
                if tracker._pending is not None:
                    tracker._pending.result(timeout=2.0)
                self.assertEqual(lib.total_variants(), 1)
                self.assertEqual(lib._manifest["dungeons"]["blind_burrows"]["variants"][0]["samples"], 2)
                snap2 = tracker.update(frame_full, 16.5, hud_active=False, english=False)
                self.assertIn("已自动补全", snap2[5])
            finally:
                tracker.close()


class DungeonConfigTests(unittest.TestCase):
    def test_settings_hotkeys_and_icon(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            payload = dict(settings.DEFAULTS)
            payload["dungeon_map_enabled"] = True
            payload["dungeon_auto_capture"] = False
            payload["hotkey_capture_dungeon"] = "ctrl+alt+d"
            settings.save_settings(path, payload)
            loaded = settings.load_settings(path)
            self.assertTrue(loaded["dungeon_map_enabled"])
            self.assertFalse(loaded["dungeon_auto_capture"])
            self.assertEqual(loaded["hotkey_capture_dungeon"], "ctrl+alt+d")

        specs = dict(hotkeys.DEFAULT_BINDINGS)
        self.assertEqual(len(specs), len({hotkeys.normalize_hotkey(v) for v in specs.values()}))
        self.assertIn("dungeon_map", ui_icons.ICON_SPECS)


if __name__ == "__main__":
    unittest.main()
