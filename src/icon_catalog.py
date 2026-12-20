"""Rune icon templates cut from InfinityBuilds' public inventory atlases (F-09 icon recognition)."""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from urllib.request import Request, urlopen

import cv2
import numpy as np

LOGGER = logging.getLogger(__name__)

DATASET_BASE = "https://tools.infinitybuilds.gg/datasets/diablo4/"
ATLAS_BASE = "https://tools.infinitybuilds.gg/assets/d4/atlases/"
USER_AGENT = {"User-Agent": "D4Tools/1.0"}
INDEX_VERSION = 1
MAX_AGE_SECONDS = 14 * 24 * 3600
MAX_JSON_BYTES = 30_000_000
MAX_ATLAS_BYTES = 24_000_000

SLOT_KIND = {"Rune of Ritual": "ritual", "Rune of Invocation": "invocation"}


def cache_root():
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "D4HelltideOverlay"


def template_dir():
    return cache_root() / "icon-templates" / "runes"


def bundled_template_dir():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / "rune-templates"


def watched_runes_path():
    return cache_root() / "watched-runes.json"


@dataclass(frozen=True)
class IconTemplate:
    key: str
    name_en: str
    name_zh: str
    rarity: str
    image: np.ndarray  # BGRA, uint8

    def label(self, english):
        return self.name_en if english else (self.name_zh or self.name_en)


def _uv_signature(icon):
    return (
        icon.get("atlas"),
        round(float(icon.get("u0", 0)), 5), round(float(icon.get("v0", 0)), 5),
        round(float(icon.get("u1", 0)), 5), round(float(icon.get("v1", 0)), 5),
    )


def _records(gear):
    for bucket in ("items", "uniques", "mythics"):
        for record in (gear or {}).get(bucket) or ():
            if isinstance(record, dict):
                yield record


def rune_entries(gear_en, gear_zh):
    """Return rune icon descriptors keyed like ``ritual/Yul``.

    Entries whose atlas rectangle is shared with a different rune are dropped: the
    dataset has a few swapped rectangles and a wrong label would be worse than none.
    """
    zh_labels = {r.get("id"): r.get("label") for r in _records(gear_zh)}
    found = {}
    for record in _records(gear_en):
        if record.get("category") != "rune":
            continue
        kind = SLOT_KIND.get(record.get("slot"))
        icon = record.get("icon")
        label = record.get("label")
        if not kind or not isinstance(icon, dict) or not icon.get("atlas") or not label:
            continue
        key = f"{kind}/{label}"
        found.setdefault(key, {
            "key": key,
            "name_en": label,
            "name_zh": zh_labels.get(record.get("id")) or label,
            "rarity": record.get("rarity") or "",
            "icon": icon,
        })
    owners = defaultdict(set)
    for entry in found.values():
        owners[_uv_signature(entry["icon"])].add(entry["key"])
    return [entry for entry in found.values() if len(owners[_uv_signature(entry["icon"])]) == 1]


def crop_icon(atlas, icon):
    """Cut the icon rectangle from a BGRA atlas using normalized UVs; None when out of range."""
    height, width = atlas.shape[:2]
    x0 = int(round(float(icon["u0"]) * width))
    x1 = int(round(float(icon["u1"]) * width))
    y0 = int(round(float(icon["v0"]) * height))
    y1 = int(round(float(icon["v1"]) * height))
    x0, y0 = max(0, x0), max(0, y0)
    x1, y1 = min(width, x1), min(height, y1)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return None
    crop = atlas[y0:y1, x0:x1]
    if crop.ndim == 2:
        crop = cv2.cvtColor(crop, cv2.COLOR_GRAY2BGRA)
    elif crop.shape[2] == 3:
        crop = cv2.cvtColor(crop, cv2.COLOR_BGR2BGRA)
    return np.ascontiguousarray(crop)


def _fetch(url, limit):
    with urlopen(Request(url, headers=USER_AGENT), timeout=45) as response:
        raw = response.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f"Response too large: {url}")
    return raw


def _fetch_json(url):
    return json.loads(_fetch(url, MAX_JSON_BYTES))


def _fetch_atlas(name):
    raw = _fetch(f"{ATLAS_BASE}{name}.webp", MAX_ATLAS_BYTES)
    atlas = cv2.imdecode(np.frombuffer(raw, np.uint8), cv2.IMREAD_UNCHANGED)
    if atlas is None:
        raise ValueError(f"Atlas did not decode: {name}")
    return atlas


def _safe_name(key):
    return key.replace("/", "_")


def build_templates(folder, fetch_json=_fetch_json, fetch_atlas=_fetch_atlas):
    """Download atlases, crop rune icons and write PNGs plus ``index.json``. Returns entry count."""
    gear_en = (fetch_json(DATASET_BASE + "en/gear-items.json") or {}).get("gear")
    gear_zh = (fetch_json(DATASET_BASE + "zh/gear-items.json") or {}).get("gear")
    entries = rune_entries(gear_en, gear_zh)
    atlases = {}
    written = []
    folder.mkdir(parents=True, exist_ok=True)
    for entry in entries:
        name = entry["icon"]["atlas"]
        if name not in atlases:
            try:
                atlases[name] = fetch_atlas(name)
            except Exception:
                atlases[name] = None
                LOGGER.info("Skipping rune atlas %s (unavailable)", name, exc_info=True)
        atlas = atlases[name]
        if atlas is None:
            continue
        crop = crop_icon(atlas, entry["icon"])
        if crop is None:
            continue
        filename = f"{_safe_name(entry['key'])}.png"
        if not cv2.imwrite(str(folder / filename), crop):
            continue
        written.append({
            "key": entry["key"], "name_en": entry["name_en"], "name_zh": entry["name_zh"],
            "rarity": entry["rarity"], "file": filename,
        })
    if not written:
        raise ValueError("No rune icons could be cut from the catalog")
    payload = {"version": INDEX_VERSION, "built": time.time(), "entries": written}
    temporary = folder / "index.json.tmp"
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(folder / "index.json")
    return len(written)


def _read_index(folder):
    try:
        payload = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("version") != INDEX_VERSION:
        return None
    return payload


def _load_folder(folder):
    payload = _read_index(folder)
    if not payload:
        return []
    templates = []
    for entry in payload.get("entries") or ():
        image = cv2.imread(str(folder / str(entry.get("file", ""))), cv2.IMREAD_UNCHANGED)
        if image is None or image.ndim != 3 or image.shape[2] != 4:
            continue
        templates.append(IconTemplate(
            key=str(entry["key"]), name_en=str(entry.get("name_en") or ""),
            name_zh=str(entry.get("name_zh") or ""), rarity=str(entry.get("rarity") or ""),
            image=image,
        ))
    return templates


def load_templates(folder=None):
    """Load cached rune templates; empty list when nothing has been built yet.

    When loading from the default cache directory, bundled fallback templates fill
    entries missing from the upstream catalog (e.g. duplicate-UV drops like Nagu).
    """
    use_fallback = folder is None
    templates = _load_folder(folder or template_dir())
    if use_fallback:
        seen = {t.key for t in templates}
        for template in _load_folder(bundled_template_dir()):
            if template.key not in seen:
                templates.append(template)
                seen.add(template.key)
    return templates


def ensure_rune_templates(folder=None, force=False, **fetchers):
    """Load templates, refreshing from the catalog when missing or older than two weeks.

    Network failures keep whatever is already cached.
    """
    use_default = folder is None
    folder = folder or template_dir()
    payload = _read_index(folder)
    stale = payload is None or time.time() - float(payload.get("built") or 0) > MAX_AGE_SECONDS
    if force or stale:
        try:
            count = build_templates(folder, **fetchers)
            LOGGER.info("Cached %d rune icon templates", count)
        except Exception:
            LOGGER.info("Rune icon catalog refresh failed", exc_info=True)
    return load_templates(None if use_default else folder)


def load_watched_runes(path=None):
    """Return the ``ritual/Name`` / ``invocation/Name`` keys saved by the rune watch list."""
    try:
        saved = json.loads((path or watched_runes_path()).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return frozenset()
    if not isinstance(saved, list):
        return frozenset()
    return frozenset(key for key in saved if isinstance(key, str))
