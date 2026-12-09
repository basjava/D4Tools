"""Import public Maxroll planner profiles and present their build targets."""
import json
import re
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from d2core import fetch_d2core


def fetch_build(url):
    url = url.strip()
    if urlsplit(url).hostname in {"d2core.com", "www.d2core.com"}:
        return fetch_d2core(url)
    return fetch_maxroll(url)


def fetch_maxroll(url):
    parsed = urlsplit(url.strip())
    match = re.fullmatch(r"/d4/planner/([a-z0-9]{8})/?", parsed.path, re.IGNORECASE)
    if (parsed.scheme != "https" or parsed.netloc.lower() not in {"maxroll.gg", "www.maxroll.gg"}
            or match is None):
        raise ValueError("https://maxroll.gg/d4/planner/<id>")
    endpoint = f"https://planners.maxroll.gg/profiles/load/d4/{match[1]}"
    with urlopen(Request(endpoint, headers={"User-Agent": "D4HelltideOverlay/1.0"}), timeout=12) as response:
        raw = response.read(8_000_001)
    if len(raw) > 8_000_000:
        raise ValueError("Maxroll response exceeds 8 MB")
    return parse_profile(raw)


def parse_profile(raw):
    envelope = json.loads(raw)
    data = envelope["data"]
    if isinstance(data, str):
        data = json.loads(data)
    profiles = data["profiles"]
    if not isinstance(profiles, list) or not profiles or not all(isinstance(p, dict) for p in profiles):
        raise ValueError("Empty or invalid Maxroll profiles")
    return envelope.get("name") or envelope.get("id") or "Maxroll", profiles, data.get("items", {})


def steps(profile, field):
    section = profile.get(field) or {}
    return [step for step in section.get("steps", []) if isinstance(step, dict)]


def gear_targets(profile, items):
    for slot, item_id in (profile.get("items") or {}).items():
        item = items.get(str(item_id), {})
        base = item.get("id", "")
        power = item.get("legendaryPower") or {}
        if base and (item.get("tracked") or "unique" in base.lower() or power.get("nid")):
            yield slot, item.get("name") or base, base, power.get("nid")
