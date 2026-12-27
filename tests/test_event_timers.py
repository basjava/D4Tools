import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import event_timers
import settings


class SettingsTests(unittest.TestCase):
    def test_defaults_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            loaded = settings.load_settings(path)
            self.assertTrue(loaded["worms_enabled"])
            self.assertTrue(loaded["timers_enabled"])
            self.assertEqual(loaded["timer_position"], "top_left")
            self.assertTrue(loaded["allow_capture"])
            self.assertTrue(loaded["active_zone_only"])
            self.assertFalse(loaded["world_events_enabled"])
            self.assertFalse(loaded["cellars_enabled"])
            loaded["timers_enabled"] = False
            loaded["timer_position"] = "minimap"
            loaded["allow_capture"] = False
            loaded["world_events_enabled"] = True
            loaded["language"] = "English"
            settings.save_settings(path, loaded)
            reloaded = settings.load_settings(path)
            self.assertFalse(reloaded["timers_enabled"])
            self.assertEqual(reloaded["timer_position"], "minimap")
            self.assertFalse(reloaded["allow_capture"])
            self.assertTrue(reloaded["world_events_enabled"])
            self.assertEqual(reloaded["language"], "English")

    def test_corrupt_settings_falls_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            path.write_text("{broken json", encoding="utf-8")
            loaded = settings.load_settings(path)
            self.assertEqual(loaded, settings.DEFAULTS)


class EventTimersTests(unittest.TestCase):
    def test_format_countdown(self):
        self.assertEqual(event_timers.format_countdown(0), "00:00")
        self.assertEqual(event_timers.format_countdown(65), "01:05")
        self.assertEqual(event_timers.format_countdown(3661), "1:01:01")

    def test_helltide_cycle_fallback(self):
        # 10:20:00 UTC -> active for 35 more minutes (55 minute window, ends 10:55)
        active, left, zone = event_timers.evaluate_helltide({}, 1700043600)
        self.assertTrue(active)
        self.assertEqual(int(left), 35 * 60)
        self.assertEqual(zone, "")
        # 10:57:00 UTC -> cooldown, 3 minutes until the next hour starts
        active, left, _ = event_timers.evaluate_helltide({}, 1700043600 + 37 * 60)
        self.assertFalse(active)
        self.assertEqual(int(left), 3 * 60)
        # Expansion (+30m, 55m window) at 10:04:00 UTC (09:30..10:25 -> 21m left)
        now_1004 = 1700043600 - 16 * 60
        exp_kwargs = dict(
            offset_seconds=event_timers.EXPANSION_HELLTIDE_OFFSET_SECONDS,
            active_seconds=event_timers.EXPANSION_HELLTIDE_ACTIVE_SECONDS,
        )
        exp_active, exp_left, _ = event_timers.evaluate_helltide({}, now_1004, **exp_kwargs)
        self.assertTrue(exp_active)
        self.assertEqual(int(exp_left), 21 * 60)
        # 10:27:00 UTC -> cooldown, 3 minutes until the next window starts at 10:30
        exp_active, exp_left, _ = event_timers.evaluate_helltide({}, now_1004 + 23 * 60, **exp_kwargs)
        self.assertFalse(exp_active)
        self.assertEqual(int(exp_left), 3 * 60)

    def test_evaluate_timed_event_windows(self):
        data = {
            "startTime": "2026-12-11T03:00:00.000Z",
            "nextTime": "2026-12-11T03:30:00.000Z",
            "boss": "Wandering Death",
        }
        start_ts = event_timers.parse_iso_timestamp(data["startTime"])
        # Before start
        state = event_timers.evaluate_timed_event(data, start_ts - 120, 180)
        self.assertEqual(state, (False, 120.0, "Wandering Death"))
        # During active window
        state = event_timers.evaluate_timed_event(data, start_ts + 60, 180)
        self.assertEqual(state, (True, 120.0, "Wandering Death"))
        # After active window -> falls back to nextTime
        state = event_timers.evaluate_timed_event(data, start_ts + 200, 180)
        self.assertEqual(state, (False, 1600.0, ""))

    def test_active_helltide_zones_include_overlapping_expansion(self):
        start = event_timers.parse_iso_timestamp("2026-12-18T05:00:00Z")
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "event-timers.json"
            cache.write_text(json.dumps({
                "helltide": {"startTime": start, "endTime": start + 55 * 60, "zone": "scosglen"},
            }), encoding="utf-8")
            store = event_timers.EventTimerStore(cache_path=cache)

            with patch.object(event_timers.time, "time", return_value=start + 43 * 60):
                self.assertEqual(store.active_helltide_zones(), {"scosglen", "nahantu", "skovos"})

            with patch.object(event_timers.time, "time", return_value=start + 27 * 60):
                self.assertEqual(store.active_helltide_zones(), {"scosglen"})

            with patch.object(event_timers.time, "time", return_value=start + 57 * 60):
                self.assertEqual(store.active_helltide_zones(), {"nahantu", "skovos"})

    def test_snapshot_respects_filters_and_language(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "event-timers.json"
            now = event_timers.time.time()
            cache.write_text(
                json.dumps(
                    {
                        "helltide": {"startTime": now - 600, "endTime": now + 1200, "zone": "hawezar"},
                        "world_boss": {"startTime": now + 180, "nextTime": now + 12600, "boss": "Ashava"},
                        "legion": {"startTime": now + 900, "nextTime": now + 2400},
                    }
                ),
                encoding="utf-8",
            )
            store = event_timers.EventTimerStore(cache_path=cache)
            zh = store.snapshot(english=False, show_helltide=True, show_boss=True, show_legion=False)
            self.assertEqual(len(zh), 2)
            self.assertEqual(zh[0][0], "helltide")
            self.assertTrue(zh[0][1].startswith("狂潮 "))
            self.assertIn(" / 资料片 ", zh[0][1])
            self.assertEqual(zh[0][2], "active")
            self.assertEqual(zh[1][0], "boss")
            self.assertTrue(zh[1][1].startswith("首领 "))
            self.assertEqual(zh[1][2], "urgent")

            en = store.snapshot(english=True, show_helltide=True, show_boss=False, show_legion=True)
            self.assertEqual([item[0] for item in en], ["helltide", "legion"])
            self.assertTrue(en[0][1].startswith("HT "))
            self.assertIn(" / Exp ", en[0][1])
            self.assertTrue(en[1][1].startswith("Legion "))


if __name__ == "__main__":
    unittest.main()
