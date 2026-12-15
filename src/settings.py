"""Load and save persistent user preferences for D4Tools."""
import json
import logging

DEFAULTS = {
    "worms_enabled": True,
    "chest_mystery_enabled": True,
    "chest_steel_enabled": True,
    "helltide_events_enabled": True,
    "rituals_enabled": True,
    "active_zone_only": False,
    "world_events_enabled": False,
    "cellars_enabled": False,
    "seasonal_layer_enabled": False,
    "dungeon_aspects_enabled": True,
    "only_build_aspects": False,
    "hide_unlocked_aspects": True,
    "build_hud_enabled": False,
    "hud_enabled": True,
    "timers_enabled": True,
    "timer_helltide": True,
    "timer_boss": True,
    "timer_legion": True,
    "hover_inspect_enabled": True,
    "vendor_inspect_enabled": True,
    "bag_grid_enabled": True,
    "loot_alert_enabled": True,
    "sidebar_build_enabled": True,
    "hotkeys_enabled": True,
    "hotkey_toggle_overlay": "ctrl+shift+h",
    "hotkey_toggle_map": "ctrl+shift+m",
    "hotkey_force_scan": "ctrl+shift+r",
    "section_features_expanded": True,
    "section_layers_expanded": True,
    "section_hotkeys_expanded": True,
}


def load_settings(path):
    """Read settings JSON from disk, falling back to defaults."""
    settings = dict(DEFAULTS)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return settings
    except (OSError, ValueError):
        logging.warning("Could not read settings from %s", path, exc_info=True)
        return settings
    if isinstance(data, dict):
        for key, default in DEFAULTS.items():
            if isinstance(data.get(key), type(default)):
                settings[key] = data[key]
        if isinstance(data.get("language"), str):
            settings["language"] = data["language"]
        for key in ("hotkey_toggle_overlay", "hotkey_toggle_map", "hotkey_force_scan"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                settings[key] = value.strip().lower()
    return settings


def save_settings(path, settings):
    """Persist settings JSON to disk."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        logging.warning("Could not save settings to %s", path, exc_info=True)
