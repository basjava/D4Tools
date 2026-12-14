"""Load pluggable seasonal map marker packs (PRD F-12).

Packs are plain JSON files. Bundle examples live under ``assets/seasonal/``; users can
drop extra packs into ``%LOCALAPPDATA%\\D4HelltideOverlay\\seasonal\\`` without changing
renderer code. Each marker projects through the existing MapTracker kind pipeline.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import sys
import time

LOGGER = logging.getLogger(__name__)

CACHE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "D4HelltideOverlay"
USER_SEASONAL = CACHE / "seasonal"
KNOWN_REGIONS = {
    "fractured_peaks", "hawezar", "scosglen", "dry_steppes", "kehjistan", "nahantu",
}
DEFAULT_KIND = "seasonal"

_pack_cache = None
_pack_mtime = None


def asset_seasonal_dir():
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / "seasonal"


def seasonal_search_dirs():
    """Return pack directories in load order (bundled first, then user overrides)."""
    return (asset_seasonal_dir(), USER_SEASONAL)


def load_seasonal_packs(force=False, now=None):
    """Parse and cache every valid seasonal JSON pack."""
    global _pack_cache, _pack_mtime
    now = time.time() if now is None else now
    latest = _latest_pack_mtime()
    if not force and _pack_cache is not None and _pack_mtime == latest:
        return _pack_cache
    packs = []
    for folder in seasonal_search_dirs():
        if not folder.is_dir():
            continue
        for path in sorted(folder.glob("*.json")):
            try:
                pack = _load_pack(path)
            except (OSError, ValueError, TypeError) as exc:
                LOGGER.warning("Skipping seasonal pack %s: %s", path, exc)
                continue
            if pack is not None:
                packs.append(pack)
    _pack_cache = packs
    _pack_mtime = latest
    return packs


def markers_by_region(now=None, hour=None):
    """Return ``{region: [(x, y, kind), ...]}`` for the current hour filter."""
    if hour is None:
        hour = time.gmtime(now if now is not None else time.time()).tm_hour
    grouped = {region: [] for region in KNOWN_REGIONS}
    for pack in load_seasonal_packs(now=now):
        for marker in pack["markers"]:
            hours = marker.get("hours")
            if hours is not None and int(hour) not in hours:
                continue
            region = marker["region"]
            grouped.setdefault(region, []).append(
                (marker["x"], marker["y"], marker.get("kind") or DEFAULT_KIND)
            )
    return grouped


def clear_cache():
    global _pack_cache, _pack_mtime
    _pack_cache = None
    _pack_mtime = None


def _latest_pack_mtime():
    latest = 0.0
    for folder in seasonal_search_dirs():
        if not folder.is_dir():
            continue
        for path in folder.glob("*.json"):
            try:
                latest = max(latest, path.stat().st_mtime)
            except OSError:
                continue
    return latest


def _load_pack(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("pack root must be an object")
    pack_id = str(data.get("id") or path.stem).strip()
    version = str(data.get("version") or "1").strip()
    raw_markers = data.get("markers")
    if not isinstance(raw_markers, list):
        raise ValueError("markers must be a list")
    markers = []
    for entry in raw_markers:
        parsed = _parse_marker(entry)
        if parsed is not None:
            markers.append(parsed)
    if not markers:
        return None
    return {
        "id": pack_id,
        "version": version,
        "label_zh": str(data.get("label_zh") or pack_id),
        "label_en": str(data.get("label_en") or pack_id),
        "path": str(path),
        "markers": markers,
    }


def _parse_marker(entry):
    if not isinstance(entry, dict):
        return None
    region = str(entry.get("region") or "").strip().lower()
    if region not in KNOWN_REGIONS:
        return None
    try:
        x = float(entry["x"])
        y = float(entry["y"])
    except (KeyError, TypeError, ValueError):
        return None
    kind = str(entry.get("kind") or DEFAULT_KIND).strip().lower() or DEFAULT_KIND
    if not kind.replace("_", "").isalnum():
        kind = DEFAULT_KIND
    hours = entry.get("hours")
    if hours is not None:
        if not isinstance(hours, (list, tuple)):
            return None
        try:
            hours = tuple(sorted({int(value) % 24 for value in hours}))
        except (TypeError, ValueError):
            return None
    return {
        "region": region,
        "x": x,
        "y": y,
        "kind": kind,
        "hours": hours,
        "label_zh": str(entry.get("label_zh") or ""),
        "label_en": str(entry.get("label_en") or ""),
    }
