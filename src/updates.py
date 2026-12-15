"""Check GitHub Releases for a newer D4Tools version."""
from __future__ import annotations

import json
import logging
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

RELEASES_API = "https://api.github.com/repos/basjava/D4Tools/releases/latest"
RELEASES_PAGE = "https://github.com/basjava/D4Tools/releases/latest"


def parse_version(text):
    """Return ``(major, minor, patch)`` from tags like ``v0.7.1`` / ``0.7.1-preview.1``."""
    raw = str(text or "").strip().lstrip("vV")
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", raw)
    if not match:
        return None
    return tuple(int(part) for part in match.groups())


def is_newer(latest, current):
    """True when ``latest`` is a higher ``major.minor.patch`` than ``current``."""
    left = parse_version(latest)
    right = parse_version(current)
    if left is None or right is None:
        return False
    return left > right


def check_latest_release(current_version, timeout=8):
    """Return a status dict for the latest GitHub release.

    Keys: ``status`` in {``update``, ``current``, ``error``}, plus optional
    ``latest``, ``url``, ``message``.
    """
    request = Request(
        RELEASES_API,
        headers={
            "User-Agent": f"D4Tools/{current_version}",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            payload = json.load(response)
    except (HTTPError, URLError, TimeoutError, ValueError, OSError) as exc:
        logging.info("Update check failed: %s", exc)
        return {"status": "error", "message": str(exc), "url": RELEASES_PAGE}

    if not isinstance(payload, dict):
        return {"status": "error", "message": "invalid release payload", "url": RELEASES_PAGE}

    tag = str(payload.get("tag_name") or "").strip()
    url = str(payload.get("html_url") or RELEASES_PAGE).strip() or RELEASES_PAGE
    if not tag:
        return {"status": "error", "message": "missing tag_name", "url": url}
    if is_newer(tag, current_version):
        return {"status": "update", "latest": tag.lstrip("vV"), "url": url}
    return {"status": "current", "latest": tag.lstrip("vV"), "url": url}
