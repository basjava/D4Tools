"""Download and cache D2Core planner icons for war plans and mercenaries."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from urllib.request import Request, urlopen

import cv2
import numpy as np

LOGGER = logging.getLogger(__name__)

ICON_ROOT = "https://cloudstorage.d2core.com/data_img/d4"
WARPLAN_ICON_FOLDER = "warplan"
MERCENARY_ICON_FOLDER = "mercenary"
ICON_TIMEOUT_SEC = 12
ICON_MAX_BYTES = 1_000_000
DIM_ALPHA = 0.42
USER_AGENT = {"User-Agent": "Mozilla/5.0"}
_BYTES_CACHE = {}
_PNG_CACHE = {}


def cache_root():
    return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "D4HelltideOverlay"


def planner_icon_dir(folder):
    return cache_root() / "icon-templates" / folder


def planner_icon_url(folder, icon_id):
    return f"{ICON_ROOT}/{folder}/{int(icon_id)}.webp"


def _icon_path(folder, icon_id):
    return planner_icon_dir(folder) / f"{int(icon_id)}.webp"


def load_planner_icon_bytes(folder, icon_id):
    """Return cached WebP bytes for one planner icon, downloading when needed."""
    if icon_id in (None, "", 0, "0"):
        return None
    try:
        icon_key = int(icon_id)
    except (TypeError, ValueError):
        return None
    cache_key = (folder, icon_key)
    cached = _BYTES_CACHE.get(cache_key)
    if cached is not None:
        return cached
    path = _icon_path(folder, icon_key)
    if path.is_file() and path.stat().st_size > 0:
        data = path.read_bytes()
        _BYTES_CACHE[cache_key] = data
        return data
    try:
        request = Request(planner_icon_url(folder, icon_key), headers=USER_AGENT)
        with urlopen(request, timeout=ICON_TIMEOUT_SEC) as response:
            data = response.read(ICON_MAX_BYTES + 1)
        if not data or len(data) > ICON_MAX_BYTES:
            raise ValueError("planner icon response is empty or too large")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        _BYTES_CACHE[cache_key] = data
        LOGGER.debug("[Build][Icon] 图标已缓存 folder=%s id=%s", folder, icon_key)
        return data
    except (OSError, ValueError, TypeError):
        LOGGER.debug("Could not load %s icon %s", folder, icon_key, exc_info=True)
        return None


def _decode_icon(data):
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_UNCHANGED)
    if image is None:
        return None
    if image.ndim == 2:
        image = cv2.cvtColor(image, cv2.COLOR_GRAY2BGRA)
    elif image.shape[2] == 3:
        image = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
    return image


def _dim_icon(image):
    gray = cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
    dimmed = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGRA)
    dimmed[:, :, 3] = (image[:, :, 3].astype(np.float32) * DIM_ALPHA).astype(np.uint8)
    return dimmed


def planner_icon_png(folder, icon_id, size, *, dim=False):
    """Return a square PNG for Tk, or ``None`` when the icon cannot be loaded."""
    try:
        icon_key = int(icon_id)
        side = max(int(size), 1)
    except (TypeError, ValueError):
        return None
    cache_key = (folder, icon_key, side, bool(dim))
    cached = _PNG_CACHE.get(cache_key)
    if cached is not None:
        return cached
    data = load_planner_icon_bytes(folder, icon_id)
    if not data:
        return None
    image = _decode_icon(data)
    if image is None:
        return None
    resized = cv2.resize(image, (side, side), interpolation=cv2.INTER_AREA)
    if dim:
        resized = _dim_icon(resized)
    ok, encoded = cv2.imencode(".png", resized)
    if not ok:
        return None
    png = encoded.tobytes()
    _PNG_CACHE[cache_key] = png
    return png


def warplan_icon_dir():
    return planner_icon_dir(WARPLAN_ICON_FOLDER)


def warplan_icon_url(icon_id):
    return planner_icon_url(WARPLAN_ICON_FOLDER, icon_id)


def load_warplan_icon_bytes(icon_id):
    """Return cached WebP bytes for one war-plan icon, downloading when needed."""
    return load_planner_icon_bytes(WARPLAN_ICON_FOLDER, icon_id)


def warplan_icon_png(icon_id, size, *, dim=False):
    """Return a square PNG for a war-plan icon, or ``None`` when unavailable."""
    return planner_icon_png(WARPLAN_ICON_FOLDER, icon_id, size, dim=dim)


def mercenary_icon_png(icon_id, size, *, dim=False):
    """Return a square PNG for a mercenary skill icon, or ``None`` when unavailable."""
    return planner_icon_png(MERCENARY_ICON_FOLDER, icon_id, size, dim=dim)
