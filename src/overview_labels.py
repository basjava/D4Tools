"""Map planner skill / expertise ids to localized overview names."""
from __future__ import annotations

LABEL_SEP = " · "


def _index_by_id(entries):
    indexed = {}
    for entry in entries or ():
        if isinstance(entry, dict) and entry.get("id") is not None:
            indexed[entry["id"]] = entry
    return indexed


def _index_by_key(entries):
    indexed = {}
    for entry in entries or ():
        if isinstance(entry, dict) and entry.get("key"):
            indexed[str(entry["key"])] = entry
    return indexed


def _pair(zh_name, en_name, fallback):
    zh = str(zh_name or en_name or fallback or "").strip()
    en = str(en_name or zh_name or fallback or "").strip()
    return {"zh": zh, "en": en}


def prepare_overview_labels(skills_zh, skills_en=None, expertise_zh=None, expertise_en=None):
    """Build skill-bar, skill-node, and expertise name maps for the overview panel.

    ``skills`` maps skill keys, numeric ids, and ``id_mod`` node keys.
    ``expertise`` maps specialization keys.
    """
    english_skills = _index_by_id(skills_en)
    skills = {}
    for skill in skills_zh or ():
        if not isinstance(skill, dict) or skill.get("id") is None:
            continue
        skill_id = str(skill["id"])
        en_skill = english_skills.get(skill["id"]) or {}
        names = _pair(
            skill.get("name") or skill.get("engName"),
            en_skill.get("name") or skill.get("engName") or en_skill.get("engName"),
            skill_id,
        )
        skills[skill_id] = names
        if skill.get("key"):
            skills[str(skill["key"])] = names
        en_mods = _index_by_id(en_skill.get("mods"))
        for mod in skill.get("mods") or ():
            if not isinstance(mod, dict) or mod.get("id") is None:
                continue
            en_mod = en_mods.get(mod["id"]) or {}
            mod_names = _pair(
                mod.get("name") or mod.get("engName"),
                en_mod.get("name") or mod.get("engName") or en_mod.get("engName"),
                str(mod["id"]),
            )
            skills[f"{skill_id}_{mod['id']}"] = {
                "zh": f"{names['zh']}{LABEL_SEP}{mod_names['zh']}",
                "en": f"{names['en']}{LABEL_SEP}{mod_names['en']}",
            }
    english_expertise = _index_by_key(expertise_en)
    expertise = {}
    for item in expertise_zh or ():
        if not isinstance(item, dict) or not item.get("key"):
            continue
        key = str(item["key"])
        en_item = english_expertise.get(key) or {}
        expertise[key] = _pair(item.get("name"), en_item.get("name"), key)
    return {"skills": skills, "expertise": expertise}


def localized_overview_label(raw, catalog, english=False):
    """Return the catalog name for ``raw``, or ``None`` when it is unknown."""
    if raw is None:
        return None
    hit = (catalog or {}).get(str(raw))
    if not isinstance(hit, dict):
        return None
    label = hit.get("en") if english else hit.get("zh")
    return str(label).strip() or None
