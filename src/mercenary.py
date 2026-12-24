"""Parse D2Core mercenary loadouts and lay out hired-merc skill trees."""
from __future__ import annotations

from warplan import clean_warplan_desc, layout_warplan_nodes

PRIMARY_TAB = 0
REINFORCEMENT_TAB = 1
MERCENARY_TAB_COUNT = 2
AFTER_BOTTOM = "Bottom"
DESC_LINE_SEP = "\n"
ALWAYS_ON_RANK = 1
SKILL_MAX_RANK = 1
CORE_APPENDIX_MARKERS = (
    "选择一个雇佣兵核心技能会转变",
    "奥德金的雇佣兵核心技能会转变",
    "Selecting a Mercenary Core Skill alters",
    "Mercenary Core Skill alters his",
)


def normalize_mercenary(raw):
    """Return a usable mercenary loadout, or ``{}`` when the variant has none."""
    if not isinstance(raw, dict):
        return {}
    spent = {}
    spent_raw = raw.get("spentMap") if isinstance(raw.get("spentMap"), dict) else {}
    for skill_key, rank in spent_raw.items():
        try:
            value = int(rank)
        except (TypeError, ValueError):
            continue
        if value > 0:
            spent[str(skill_key)] = value
    loadout = {
        "primary": str(raw.get("primary") or ""),
        "reinforcement": str(raw.get("reinforcement") or ""),
        "skill": str(raw.get("skill") or ""),
        "opportunity": str(raw.get("opportunity") or ""),
        "spentMap": spent,
    }
    if not (loadout["primary"] or loadout["reinforcement"] or spent):
        return {}
    return loadout


def resolve_mercenary_source(profiles, index):
    """Return the variant whose mercenary should be shown, plus inherited name.

    If the current variant has no usable mercenary, keep the nearest earlier
    variant that does. ``inherited_from`` is that earlier variant's name, else
    ``None``.
    """
    if not profiles or index < 0 or index >= len(profiles):
        return None, None
    current = profiles[index]
    if current.get("mercenary"):
        return current, None
    for prev in range(index - 1, -1, -1):
        candidate = profiles[prev]
        if candidate.get("mercenary"):
            return candidate, candidate.get("name") or str(prev + 1)
    return current, None


def _index_by_key(entries):
    indexed = {}
    for entry in entries or ():
        if isinstance(entry, dict) and entry.get("key"):
            indexed[str(entry["key"])] = entry
    return indexed


def _join_desc(desc):
    if isinstance(desc, (list, tuple)):
        return DESC_LINE_SEP.join(str(line).strip() for line in desc if str(line).strip())
    return str(desc or "")


def skill_display_desc(skill, english=False):
    """Return cleaned skill description text for the current language."""
    if not isinstance(skill, dict):
        return ""
    source = skill.get("desc_en") if english else skill.get("desc_zh")
    return clean_warplan_desc(_join_desc(source), english=english)


def mercenary_core_desc(desc):
    """Drop the weapon and basic-attack appendix from a core skill description."""
    text = str(desc or "")
    cut = None
    for marker in CORE_APPENDIX_MARKERS:
        index = text.find(marker)
        if index >= 0 and (cut is None or index < cut):
            cut = index
    if cut is None:
        return text.strip()
    return text[:cut].strip()


def _prepare_skills(zh_skills, en_skills):
    english = _index_by_key(en_skills)
    skills = {}
    for skill in zh_skills or ():
        if not isinstance(skill, dict) or not skill.get("key"):
            continue
        key = str(skill["key"])
        en_skill = english.get(key) or {}
        skills[key] = {
            "key": key,
            "char": str(skill.get("char") or ""),
            "name_zh": skill.get("name") or skill.get("engName") or key,
            "name_en": en_skill.get("name") or skill.get("engName") or skill.get("name") or key,
            "desc_zh": _join_desc(skill.get("desc")),
            "desc_en": _join_desc(en_skill.get("desc") or skill.get("desc")),
            "active": bool(skill.get("active")),
            "ranks": skill.get("ranks") or 1,
            "icon": skill.get("icon") or en_skill.get("icon"),
        }
    return skills


def _prepare_mercenaries(zh_mercs, en_mercs):
    english = _index_by_key(en_mercs)
    mercs = []
    for merc in zh_mercs or ():
        if not isinstance(merc, dict) or not merc.get("key"):
            continue
        key = str(merc["key"])
        en_merc = english.get(key) or {}
        mercs.append({
            "key": key,
            "name_zh": merc.get("name") or key,
            "name_en": en_merc.get("name") or merc.get("name") or key,
            "type_zh": merc.get("typeName") or "",
            "type_en": en_merc.get("typeName") or merc.get("typeName") or "",
        })
    return tuple(mercs)


def _prepare_opportunities(zh_ops, en_ops):
    english = _index_by_key(en_ops)
    opportunities = {}
    for item in zh_ops or ():
        if not isinstance(item, dict) or not item.get("key"):
            continue
        key = str(item["key"])
        en_item = english.get(key) or {}
        opportunities[key] = {
            "key": key,
            "desc_zh": _join_desc(item.get("desc")),
            "desc_en": _join_desc(en_item.get("desc") or item.get("desc")),
        }
    return opportunities


def _tree_connections(nodes):
    """Connect perk to cores, parents to children, and mutually exclusive choices."""
    by_id = {node["id"]: node for node in nodes}
    links = []
    seen = set()

    def add(start, end):
        if start not in by_id or end not in by_id or start == end:
            return
        pair = (start, end) if start < end else (end, start)
        if pair in seen:
            return
        seen.add(pair)
        links.append(pair)

    for node in nodes:
        for pre in node.get("pre_req") or ():
            try:
                add(int(pre), node["id"])
            except (TypeError, ValueError):
                continue
        if node.get("after") == AFTER_BOTTOM and not node.get("pre_req"):
            next_section = node["section"] + 1
            for other in nodes:
                if other["section"] == next_section and not other.get("pre_req"):
                    add(node["id"], other["id"])
        for choice in node.get("choice") or ():
            try:
                add(node["id"], int(choice))
            except (TypeError, ValueError):
                continue
    return tuple(links)


def _prepare_trees(zh_nodes, skills):
    grouped = {}
    for raw in zh_nodes or ():
        if not isinstance(raw, dict) or raw.get("key") is None or raw.get("id") is None:
            continue
        merc_key = str(raw.get("mercenary") or "")
        skill_key = str(raw["key"])
        skill = skills.get(skill_key) or {}
        try:
            node_id = int(raw["id"])
        except (TypeError, ValueError):
            continue
        grouped.setdefault(merc_key, []).append({
            "id": node_id,
            "key": skill_key,
            "section": int(raw.get("section") or 0),
            "pre_req": tuple(raw.get("pre_req") or ()),
            "choice": tuple(raw.get("choice") or ()),
            "after": raw.get("after"),
            "large": bool(raw.get("large")),
            "always_on": bool(raw.get("no_interact")),
            "name_zh": skill.get("name_zh") or skill_key,
            "name_en": skill.get("name_en") or skill_key,
            "desc_zh": skill.get("desc_zh") or "",
            "desc_en": skill.get("desc_en") or "",
            "icon": skill.get("icon"),
            "x": float(raw.get("left") or 0),
            "y": float(raw.get("top") or 0),
        })
    trees = {}
    for merc_key, nodes in grouped.items():
        nodes.sort(key=lambda item: item["id"])
        trees[merc_key] = {
            "key": merc_key,
            "nodes": tuple(nodes),
            "connections": _tree_connections(nodes),
        }
    return trees


def prepare_mercenary_catalog(zh_data, en_data=None):
    """Normalize D2Core mercenary_zhCN / mercenary_enUS payloads into a catalog."""
    zh_data = zh_data if isinstance(zh_data, dict) else {}
    en_data = en_data if isinstance(en_data, dict) else {}
    skills = _prepare_skills(zh_data.get("skills"), en_data.get("skills"))
    return {
        "mercenaries": _prepare_mercenaries(zh_data.get("mecenaries"), en_data.get("mecenaries")),
        "skills": skills,
        "trees": _prepare_trees(zh_data.get("skillTree"), skills),
        "opportunities": _prepare_opportunities(zh_data.get("opportunity"), en_data.get("opportunity")),
    }


def catalog_mercenary(catalog, merc_key):
    """Look up one hired mercenary in the prepared catalog."""
    for merc in (catalog or {}).get("mercenaries") or ():
        if merc.get("key") == merc_key:
            return merc
    return None


def allocated_mercenary_skills(loadout, catalog, tab_index):
    """Return ``{skill_key: rank}`` highlighted on the primary or reinforcement tree."""
    loadout = loadout or {}
    catalog = catalog or {}
    trees = catalog.get("trees") or {}
    merc_key = loadout.get("reinforcement") if tab_index == REINFORCEMENT_TAB else loadout.get("primary")
    tree = trees.get(merc_key) or {}
    allocated = {}
    if tab_index == REINFORCEMENT_TAB:
        skill_key = loadout.get("skill") or ""
        if skill_key:
            allocated[skill_key] = ALWAYS_ON_RANK
    else:
        allocated.update(loadout.get("spentMap") or {})
    for node in tree.get("nodes") or ():
        if node.get("always_on"):
            allocated[node["key"]] = max(int(allocated.get(node["key"]) or 0), ALWAYS_ON_RANK)
    return allocated


def layout_mercenary_nodes(nodes, width, height):
    """Scale mercenary skill-tree positions into the current canvas box."""
    return layout_warplan_nodes(nodes, width, height)
