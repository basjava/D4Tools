from pathlib import Path
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import hotkeys
import settings


class HotkeyParseTests(unittest.TestCase):
    def test_parse_and_normalize_default_chords(self):
        mods, vk = hotkeys.parse_hotkey("Ctrl+Shift+H")
        self.assertEqual(vk, ord("H"))
        self.assertTrue(mods & hotkeys.MOD_CONTROL)
        self.assertTrue(mods & hotkeys.MOD_SHIFT)
        self.assertTrue(mods & hotkeys.MOD_NOREPEAT)
        self.assertEqual(hotkeys.normalize_hotkey("SHIFT+CTRL+h"), "ctrl+shift+h")
        self.assertEqual(hotkeys.format_hotkey_label("ctrl+shift+m"), "Ctrl+Shift+M")

    def test_rejects_bare_key_and_unknown_tokens(self):
        with self.assertRaises(ValueError):
            hotkeys.parse_hotkey("h")
        with self.assertRaises(ValueError):
            hotkeys.parse_hotkey("ctrl+super+h")
        with self.assertRaises(ValueError):
            hotkeys.parse_hotkey("")


class HotkeySettingsTests(unittest.TestCase):
    def test_settings_roundtrip_hotkey_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            payload = dict(settings.DEFAULTS)
            payload["hotkeys_enabled"] = False
            payload["hotkey_toggle_overlay"] = "ctrl+alt+o"
            settings.save_settings(path, payload)
            loaded = settings.load_settings(path)
            self.assertFalse(loaded["hotkeys_enabled"])
            self.assertEqual(loaded["hotkey_toggle_overlay"], "ctrl+alt+o")
            self.assertEqual(loaded["hotkey_toggle_map"], "ctrl+shift+m")

    def test_settings_save_is_atomic_replace(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text("{}", encoding="utf-8")
            payload = dict(settings.DEFAULTS)
            payload["hotkeys_enabled"] = False
            settings.save_settings(path, payload)
            self.assertTrue(path.is_file())
            self.assertFalse(any(path.parent.glob(".settings.json.*.tmp")))
            loaded = settings.load_settings(path)
            self.assertFalse(loaded["hotkeys_enabled"])


class HotkeyFromTkEventTests(unittest.TestCase):
    def test_builds_chord_from_modifiers_and_key(self):
        event = type("Event", (), {"keysym": "h", "state": 0x4 | 0x1})()  # Ctrl+Shift
        self.assertEqual(hotkeys.hotkey_from_tk_event(event), "ctrl+shift+h")

    def test_modifier_only_returns_none(self):
        event = type("Event", (), {"keysym": "Control_L", "state": 0x4})()
        self.assertIsNone(hotkeys.hotkey_from_tk_event(event))

    def test_bare_letter_requires_modifier(self):
        event = type("Event", (), {"keysym": "m", "state": 0})()
        with self.assertRaises(ValueError):
            hotkeys.hotkey_from_tk_event(event)


class HotkeyConflictTests(unittest.TestCase):
    def test_detects_duplicate_chords(self):
        conflict = hotkeys.first_hotkey_conflict({
            "toggle_overlay": "ctrl+shift+h",
            "toggle_map": "CTRL+SHIFT+H",
            "force_scan": "ctrl+shift+r",
        })
        self.assertIsNotNone(conflict)
        self.assertEqual(set(conflict), {"toggle_overlay", "toggle_map"})

    def test_no_conflict_for_unique_chords(self):
        self.assertIsNone(hotkeys.first_hotkey_conflict(dict(hotkeys.DEFAULT_BINDINGS)))

    def test_defaults_are_unique(self):
        specs = dict(hotkeys.DEFAULT_BINDINGS)
        self.assertEqual(len(specs), len({hotkeys.normalize_hotkey(v) for v in specs.values()}))

    def test_resolve_restores_one_colliding_default(self):
        specs = {
            "toggle_overlay": "ctrl+shift+x",
            "toggle_map": "ctrl+shift+x",
            "force_scan": "ctrl+alt+z",
        }
        self.assertTrue(hotkeys.resolve_hotkey_conflicts(specs))
        self.assertIsNone(hotkeys.first_hotkey_conflict(specs))
        self.assertEqual(specs["force_scan"], "ctrl+alt+z")
        self.assertEqual(
            {specs["toggle_overlay"], specs["toggle_map"]},
            {"ctrl+shift+h", "ctrl+shift+x"},
        )

    def test_resolve_does_not_reset_unrelated_customs(self):
        # Overlay and map collide; force_scan keeps a custom chord that is not involved.
        specs = {
            "toggle_overlay": "ctrl+shift+x",
            "toggle_map": "ctrl+shift+x",
            "force_scan": "ctrl+alt+z",
        }
        custom_scan = specs["force_scan"]
        hotkeys.resolve_hotkey_conflicts(specs)
        self.assertEqual(specs["force_scan"], custom_scan)
        self.assertNotEqual(specs["force_scan"], hotkeys.DEFAULT_BINDINGS["force_scan"])


class HotkeyServiceNonWindowsTests(unittest.TestCase):
    def test_start_is_noop_off_windows(self):
        if sys.platform == "win32":
            self.skipTest("Windows RegisterHotKey path needs a real message pump")
        service = hotkeys.HotkeyService()
        fired = threading.Event()
        service.bind(1, "ctrl+shift+h", fired.set, "toggle_overlay")
        self.assertFalse(service.start())
        self.assertFalse(fired.is_set())
        service.stop()


if __name__ == "__main__":
    unittest.main()
