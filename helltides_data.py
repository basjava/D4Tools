"""Load the public coordinates and map images used by Helltides.com."""
import json
import logging
import os
from pathlib import Path
import re
import time
from urllib.request import Request, urlopen

import cv2
import numpy as np

ORIGIN = "https://helltides.com"
CACHE = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "D4HelltideOverlay"
MANIFEST = CACHE / "maps.json"


def fetch(path):
    request = Request(ORIGIN + path, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(request, timeout=12) as response:
        data = response.read(25_000_001)
    if len(data) > 25_000_000:
        raise ValueError(f"Response too large: {path}")
    return data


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
            points = []
            for worm in region.get("hellworms", []):
                x, y = worm["coords"]["lng"], height - worm["coords"]["lat"]
                if 0 <= x <= width and 0 <= y <= height:
                    points.append([x, y])
                else:
                    logging.warning("Helltides point outside map: %s", worm["id"])
            if points:
                regions.append({"id": region["id"], "path": path, "size": [width, height], "points": points})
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


def materialize(regions, download):
    result = []
    for region in regions:
        filename = CACHE / Path(region["path"]).name
        wanted = tuple(reversed(region["size"]))
        if download:
            try:
                raw = fetch(region["path"])
                updated = cv2.imdecode(np.frombuffer(raw, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
                if updated is None or updated.shape != wanted:
                    raise ValueError(f"Unexpected dimensions for {region['id']}")
                temporary = filename.with_suffix(".tmp")
                temporary.write_bytes(raw)
                temporary.replace(filename)
            except (OSError, ValueError, cv2.error):
                if not filename.exists():
                    raise
                logging.warning("Using cached map for %s", region["id"], exc_info=True)
        image = read_image(filename)
        if image is None or image.shape != wanted:
            raise ValueError(f"Invalid map image: {filename}")
        result.append((region["id"], image, np.asarray(region["points"], dtype=np.float32)))
    return result


def load_maps():
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = MANIFEST.exists()
    if cached and time.time() - MANIFEST.stat().st_mtime < 24 * 3600:
        try:
            return materialize(json.loads(MANIFEST.read_text(encoding="utf-8")), False)
        except (OSError, ValueError, cv2.error):
            logging.warning("Repairing map cache", exc_info=True)
    try:
        regions = refresh()
        result = materialize(regions, True)
        temporary = MANIFEST.with_suffix(".tmp")
        temporary.write_text(json.dumps(regions), encoding="utf-8")
        temporary.replace(MANIFEST)
        return result
    except (OSError, ValueError, cv2.error):
        if not cached:
            raise
        logging.warning("Helltides refresh failed; using last saved coordinates", exc_info=True)
        return materialize(json.loads(MANIFEST.read_text(encoding="utf-8")), False)
