"""Load the public coordinates and map images used by Helltides.com."""
import json
import logging
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
import time
from urllib.request import Request, urlopen

import cv2
import numpy as np

from world_data import CELLARS, WORLD_EVENTS

ORIGIN = "https://helltides.com"
CACHE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "D4HelltideOverlay"
MANIFEST = CACHE / "maps.json"
CACHE_TTL = 24 * 3600
MAP_RETRY_SECONDS = 300


def bundled_map_dir():
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return root / "assets" / "offline-maps"


def fetch(path):
    request = Request(ORIGIN + path, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=12) as response:
        data = response.read(25_000_001)
    if len(data) > 25_000_000:
        raise ValueError(f"Response too large: {path}")
    return data


def _extract_coords(entries, width, height, region_id, label):
    points = []
    for entry in entries or ():
        coords = entry.get("coords") if isinstance(entry, dict) else None
        if not isinstance(coords, dict):
            continue
        x, y = coords["lng"], height - coords["lat"]
        if 0 <= x <= width and 0 <= y <= height:
            points.append([x, y])
        else:
            logging.warning("Helltides %s point outside map: %s (%s)", label, entry.get("id"), region_id)
    return points


def parse_bundle(script):
    for match in re.finditer(r'JSON\.parse\(`(\[\{"id":"[^"`]+".*?\])`\)', script):
        if '"hellworms":' not in match[1]:
            continue
        records = json.loads(match[1])
        regions = []
        for region in records:
            path = region["url"]
            if not re.fullmatch(r"/images/map/[\w-]+\.(?:png|webp|jpg)", path):
                raise ValueError(f"Unexpected map URL: {path}")
            width, height = region["width"], region["height"]
            chests = [c for c in region.get("chests", ()) if isinstance(c, dict)]
            markers = {
                "worm": _extract_coords(region.get("hellworms"), width, height, region["id"], "hellworm"),
                "chest_mystery": _extract_coords(
                    [c for c in chests if c.get("type") == "mystery"],
                    width, height, region["id"], "mystery chest",
                ),
                "chest_steel": _extract_coords(
                    [c for c in chests if c.get("type") == "living_steel"],
                    width, height, region["id"], "living steel chest",
                ),
                "helltide_event": _extract_coords(region.get("events"), width, height, region["id"], "event"),
                "ritual": _extract_coords(region.get("accursedRituals"), width, height, region["id"], "ritual"),
            }
            if any(markers.values()):
                regions.append({
                    "id": region["id"],
                    "path": path,
                    "size": [width, height],
                    "points": markers["worm"],
                    "markers": markers,
                })
        if regions:
            return regions
    return []


def refresh():
    html = fetch("/").decode()
    paths = list(dict.fromkeys(re.findall(r"/_nuxt/[\w-]+\.js", html)))
    # Check script entry points before module preloads.
    entries = re.findall(r'<script[^>]+src="(/_nuxt/[\w-]+\.js)"', html)
    for path in dict.fromkeys(entries + paths):
        regions = parse_bundle(fetch(path).decode())
        if regions:
            return regions
    raise ValueError("Helltides.com no longer exposes the expected map data")


def read_image(path):
    return cv2.imdecode(np.frombuffer(path.read_bytes(), dtype=np.uint8), cv2.IMREAD_GRAYSCALE)


def materialize(regions, download, directory=None):
    directory = CACHE if directory is None else directory
    result = []
    for region in regions:
        filename = directory / Path(region["path"]).name
        wanted = tuple(reversed(region["size"]))
        if download:
            raw = fetch(region["path"])
            updated = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            if updated is None or updated.shape != wanted:
                raise ValueError(f"Unexpected dimensions for {region['id']}")
            filename.write_bytes(raw)
        image = read_image(filename)
        if image is None or image.shape != wanted:
            raise ValueError(f"Invalid map image: {filename}")
        marker_map = region.get("markers") or {"worm": region.get("points", [])}
        coords = []
        kinds = []
        for kind, group in marker_map.items():
            for pt in group:
                coords.append(pt)
                kinds.append(kind)
        for pt in WORLD_EVENTS.get(region["id"], ()):
            coords.append(pt)
            kinds.append("world_event")
        for pt in CELLARS.get(region["id"], ()):
            coords.append(pt)
            kinds.append("cellar")
        array = np.asarray(coords, dtype=np.float32) if coords else np.empty((0, 2), dtype=np.float32)
        result.append((region["id"], image, array, tuple(kinds)))
    return result


def read_map_snapshot(manifest):
    regions = json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(regions, list) or not regions:
        raise ValueError("Empty or invalid map manifest")
    return materialize(regions, False, manifest.parent)


def local_map_snapshot():
    """Choose a complete, decodable snapshot without waiting for the network."""
    sources = (
        ("cache", MANIFEST),
        ("local offline pack", CACHE / "offline-maps" / "maps.json"),
        ("bundled offline pack", bundled_map_dir() / "maps.json"),
    )
    for source, manifest in sources:
        try:
            maps = read_map_snapshot(manifest)
            fresh = source == "cache" and time.time() - manifest.stat().st_mtime < CACHE_TTL
        except FileNotFoundError:
            if manifest.is_file():
                logging.warning("Map snapshot %s is missing an image", source, exc_info=True)
            continue
        except Exception:
            logging.warning("Map snapshot %s is unusable", source, exc_info=True)
            continue
        logging.info("Maps loaded from %s (%d regions)", source, len(maps))
        return maps, fresh
    return [], False


def refresh_map_snapshot():
    CACHE.mkdir(parents=True, exist_ok=True)
    regions = refresh()
    # Validate the entire download before replacing any working cache files.
    with TemporaryDirectory(prefix="maps-", dir=CACHE) as temporary:
        staging = Path(temporary)
        maps = materialize(regions, True, staging)
        for image in staging.iterdir():
            image.replace(CACHE / image.name)
        manifest = staging / MANIFEST.name
        manifest.write_text(json.dumps(regions), encoding="utf-8")
        manifest.replace(MANIFEST)
    return maps


def stream_map_updates(publish, stopping, retry_seconds=MAP_RETRY_SECONDS):
    """Run in a background thread. Lack of maps is not an overlay startup error."""
    maps, fresh = local_map_snapshot()
    if maps and not stopping.is_set():
        publish(maps)
    while not fresh and not stopping.is_set():
        try:
            updated = refresh_map_snapshot()
        except Exception:
            logging.warning(
                "Map refresh failed; %s",
                "keeping the offline snapshot" if maps else "map markers unavailable, other overlays continue",
                exc_info=True,
            )
            if stopping.wait(retry_seconds):
                return
        else:
            logging.info("Maps refreshed online (%d regions)", len(updated))
            if not stopping.is_set():
                publish(updated)
            return


def load_maps():
    """Synchronous loader for the screenshot probe commands."""
    maps, fresh = local_map_snapshot()
    if fresh:
        return maps
    try:
        return refresh_map_snapshot()
    except Exception:
        if not maps:
            raise
        logging.warning("Map refresh failed; keeping the offline snapshot", exc_info=True)
        return maps
