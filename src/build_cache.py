"""Persistent per-URL local cache for imported Diablo IV builds."""
import hashlib
import json
import logging
from pathlib import Path
import tempfile

from mercenary_warplan_data import restore_mercenary_cache, restore_war_plans_cache

CACHE_SCHEMA_VERSION = 3


def cache_dir_for(history_path):
    return Path(history_path).with_name("build-cache")


def cache_file_for(history_path, url):
    digest = hashlib.sha256(str(url or "").strip().encode("utf-8")).hexdigest()[:20]
    return cache_dir_for(history_path) / f"{digest}.json"


def _restore_items(raw_items):
    items = {}
    if not isinstance(raw_items, dict):
        return items
    for key, entry in raw_items.items():
        if not isinstance(entry, dict):
            continue
        item = dict(entry)
        for field in ("affixes_zh", "affixes_en"):
            if isinstance(item.get(field), list):
                item[field] = tuple(item[field])
        for field in ("affix_details_zh", "affix_details_en"):
            raw_det = item.get(field)
            if isinstance(raw_det, list):
                item[field] = tuple(
                    (
                        str(d[0]),
                        str(d[1]),
                        bool(d[2]),
                        int(d[3]),
                        tuple(int(p) for p in d[4]) if len(d) >= 5 and isinstance(d[4], (list, tuple)) else (),
                    )
                    for d in raw_det
                    if isinstance(d, (list, tuple)) and len(d) >= 4
                )
        items[str(key)] = item
    return items


def _restore_profiles(raw_profiles):
    profiles = []
    if not isinstance(raw_profiles, list):
        return profiles
    for entry in raw_profiles:
        if not isinstance(entry, dict):
            continue
        prof = dict(entry)
        raw_nodes = prof.get("screenNodes")
        if isinstance(raw_nodes, list):
            prof["screenNodes"] = tuple(
                (str(n[0]), float(n[1]), float(n[2]), bool(n[3]))
                for n in raw_nodes
                if isinstance(n, (list, tuple)) and len(n) >= 4
            )
        if isinstance(prof.get("talismans_data"), list):
            prof["talismans_data"] = tuple(prof["talismans_data"])
        if prof.get("mercenary") is not None:
            prof["mercenary"] = restore_mercenary_cache(prof.get("mercenary"))
        if prof.get("war_plans") is not None:
            prof["war_plans"] = restore_war_plans_cache(prof.get("war_plans"))
        if isinstance(prof.get("guide"), list):
            prof["guide"] = tuple(
                (str(sec[0]), str(sec[1]))
                for sec in prof["guide"]
                if isinstance(sec, (list, tuple)) and len(sec) >= 2
            )
        paragon = prof.get("paragon")
        if isinstance(paragon, dict) and isinstance(paragon.get("steps"), list):
            restored_steps = []
            for step in paragon["steps"]:
                if not isinstance(step, dict):
                    continue
                new_step = dict(step)
                data = new_step.get("data")
                if isinstance(data, list):
                    restored_boards = []
                    for board in data:
                        if not isinstance(board, dict):
                            restored_boards.append(board)
                            continue
                        new_board = dict(board)
                        for list_field in ("legendary_zh", "legendary_en", "glyphs_zh", "glyphs_en"):
                            if isinstance(new_board.get(list_field), list):
                                new_board[list_field] = tuple(new_board[list_field])
                        sb = new_board.get("screenBoard")
                        if isinstance(sb, (list, tuple)) and len(sb) == 2:
                            cells = tuple(
                                (int(c[0]), int(c[1]))
                                for c in (sb[0] or ())
                                if isinstance(c, (list, tuple)) and len(c) >= 2
                            )
                            targets = tuple(
                                (int(t[0]), int(t[1]))
                                for t in (sb[1] or ())
                                if isinstance(t, (list, tuple)) and len(t) >= 2
                            )
                            new_board["screenBoard"] = (cells, targets)
                        restored_boards.append(new_board)
                    new_step["data"] = restored_boards
                restored_steps.append(new_step)
            prof["paragon"] = {**paragon, "steps": restored_steps}
        profiles.append(prof)
    return profiles


def save_cached_build(history_path, url, name, profiles, items):
    """Persist an imported build atomically under build-cache/<hash>.json."""
    url = str(url or "").strip()
    if not url or not profiles:
        return False
    target = cache_file_for(history_path, url)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(
            {
                "version": CACHE_SCHEMA_VERSION,
                "url": url,
                "name": str(name or url),
                "profiles": profiles,
                "items": items if isinstance(items, dict) else {},
            },
            ensure_ascii=False,
        )
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(payload)
            tmp_path = Path(handle.name)
        tmp_path.replace(target)
        return True
    except (OSError, TypeError, ValueError):
        logging.warning("Could not save cached build for %s", url, exc_info=True)
        return False


def load_cached_build(history_path, url):
    """Load cached (name, profiles, items) for `url`, or return None if unavailable."""
    url = str(url or "").strip()
    if not url:
        return None
    target = cache_file_for(history_path, url)
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        logging.warning("Could not read cached build for %s", url, exc_info=True)
        return None
    if (
        not isinstance(data, dict)
        or data.get("version") != CACHE_SCHEMA_VERSION
        or data.get("url") != url
        or not isinstance(data.get("profiles"), list)
        or not data["profiles"]
    ):
        return None
    profiles = _restore_profiles(data["profiles"])
    items = _restore_items(data.get("items"))
    if not profiles:
        return None
    return str(data.get("name") or url), profiles, items


def delete_cached_build(history_path, url):
    """Remove local cache file for `url` if present."""
    url = str(url or "").strip()
    if not url:
        return False
    target = cache_file_for(history_path, url)
    try:
        target.unlink(missing_ok=True)
        return True
    except OSError:
        logging.warning("Could not delete cached build for %s", url, exc_info=True)
        return False
