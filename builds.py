"""Import public Maxroll planner profiles and present their build targets."""
import json
import re
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from aspects_data import clean_aspect_search, lookup_aspect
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
    with urlopen(Request(endpoint, headers={"User-Agent": "D4Tools/1.0"}), timeout=12) as response:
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


def gear_audit(profile, items):
    """Return structured slot entries and duplicate Legendary Aspect identifiers."""
    entries = []
    aspect_counts = {}
    for slot, item_id in (profile.get("items") or {}).items():
        item = items.get(str(item_id), {})
        if not isinstance(item, dict):
            continue
        base = item.get("id", "") or ""
        power = item.get("legendaryPower") or {}
        power_nid = power.get("nid")
        power_name = power.get("name") or ""
        item_name = item.get("name") or base
        is_unique = "unique" in base.lower()
        is_legendary = (
            not is_unique
            and (base.lower().startswith("affix_legendary") or bool(power_nid) or bool(power_name))
        )
        matched = None
        if is_legendary:
            matched = lookup_aspect(key=base, nid=power_nid, name=power_name or item_name)
        aspect_key = ""
        aspect_nid = int(power_nid) if power_nid else 0
        zh_name = item_name
        en_name = power_name or item_name
        if matched:
            aspect_key, m_nid, m_zh, m_en, _ = matched
            aspect_nid = aspect_nid or m_nid
            zh_name = m_zh or zh_name
            en_name = m_en or en_name
        elif is_legendary:
            aspect_key = base or (f"nid:{aspect_nid}" if aspect_nid else (power_name or item_name).lower())
        canonical = aspect_key.lower() if is_legendary and aspect_key else ""
        if canonical:
            aspect_counts[canonical] = aspect_counts.get(canonical, 0) + 1
        entries.append({
            "slot": str(slot),
            "name": str(item_name),
            "base": base,
            "is_unique": is_unique,
            "is_legendary": is_legendary,
            "aspect_key": aspect_key,
            "aspect_nid": aspect_nid,
            "zh_name": zh_name,
            "en_name": en_name,
            "search_zh": clean_aspect_search(zh_name, english=False) if is_legendary else "",
            "search_en": clean_aspect_search(en_name, english=True) if is_legendary else "",
            "_canonical": canonical,
        })
    duplicates = {k for k, count in aspect_counts.items() if count > 1}
    for entry in entries:
        canon = entry.pop("_canonical")
        entry["duplicate"] = bool(canon and canon in duplicates)
    return entries, duplicates


def format_paragon_plan(board_data, english=False):
    """Return formatted (unlock order + rotation) lines for Paragon boards beyond the starter board."""
    if not isinstance(board_data, list):
        return ()
    entries = [(idx, b) for idx, b in enumerate(board_data) if isinstance(b, dict)]
    entries.sort(key=lambda item: (
        not isinstance(item[1].get("index"), int),
        item[1].get("index") if isinstance(item[1].get("index"), int) else item[0],
    ))
    lines = []
    for pos, (_idx, board) in enumerate(entries):
        order = board.get("index") if isinstance(board.get("index"), int) else pos
        if order <= 0:
            continue
        rot = int(board.get("rotation") or 0) % 4
        name = (
            (board.get("name_en") if english else board.get("name_zh"))
            or board.get("name")
            or str(board.get("id") or "")
        )
        if english:
            lines.append(f"Order {order}: {name} · Rotate {rot}x")
        else:
            lines.append(f"解锁顺序{order}：{name} · 旋转{rot}次")
    return tuple(lines)


_SLOT_CANON = {
    "0": "helm", "head": "helm", "helm": "helm",
    "1": "chest", "torso": "chest", "chest": "chest", "chestarmor": "chest",
    "2": "gloves", "hands": "gloves", "gloves": "gloves",
    "3": "legs", "legs": "legs", "pants": "legs",
    "4": "boots", "feet": "boots", "boots": "boots",
    "5": "weapon", "mainhand": "weapon", "weapon": "weapon", "2hweapon": "weapon",
    "6": "offhand", "offhand": "offhand",
    "7": "ring", "ring1": "ring", "ring2": "ring", "ring": "ring",
    "8": "amulet", "neck": "amulet", "amulet": "amulet",
    "9": "weapon", "10": "weapon", "11": "offhand",
}


def canonical_slot(raw_slot):
    """Map D2Core/Maxroll slot names or numeric keys to canonical gear categories."""
    text = str(raw_slot or "").strip().lower()
    if text in _SLOT_CANON:
        return _SLOT_CANON[text]
    for prefix, target in (
        ("helm", "helm"), ("chest", "chest"), ("glove", "gloves"),
        ("pant", "legs"), ("leg", "legs"), ("boot", "boots"),
        ("amulet", "amulet"), ("neck", "amulet"), ("ring", "ring"),
        ("offhand", "offhand"), ("focus", "offhand"), ("shield", "offhand"),
        ("totem", "offhand"),
    ):
        if prefix in text:
            return target
    if any(w in text for w in ("weapon", "staff", "wand", "sword", "axe", "mace", "bow", "scythe", "polearm", "glaive")):
        return "weapon"
    return text or "other"


def build_gear_targets(profile, items):
    """Return (slot_affixes_zh, slot_affixes_en, uniques_lower) for hover tooltip scoring."""
    slot_zh, slot_en, uniques = {}, {}, set()
    for slot, item_id in (profile.get("items") or {}).items():
        item = items.get(str(item_id), {})
        if not isinstance(item, dict):
            continue
        base = (item.get("id") or "").lower()
        name = (item.get("name") or "").strip()
        if "unique" in base and name:
            uniques.add(name.lower())
        canon = canonical_slot(item.get("itemType") or slot)
        zh_list = slot_zh.setdefault(canon, [])
        for aff in item.get("affixes_zh") or ():
            if aff and aff not in zh_list:
                zh_list.append(aff)
        en_list = slot_en.setdefault(canon, [])
        for aff in item.get("affixes_en") or ():
            if aff and aff not in en_list:
                en_list.append(aff)
    return (
        {k: tuple(v) for k, v in slot_zh.items()},
        {k: tuple(v) for k, v in slot_en.items()},
        uniques,
    )


def build_aspect_targets(profile, items):
    """Return (aspect_keys, aspect_nids, names_lower) required by a build profile."""
    keys, nids, names = set(), set(), set()
    entries, _ = gear_audit(profile, items)
    for entry in entries:
        if not entry["is_legendary"]:
            continue
        if entry["aspect_key"]:
            keys.add(entry["aspect_key"].lower())
        if entry["aspect_nid"]:
            nids.add(int(entry["aspect_nid"]))
        for name in (entry["zh_name"], entry["en_name"], entry["name"]):
            if name:
                names.add(name.strip().lower())
    return keys, nids, names
