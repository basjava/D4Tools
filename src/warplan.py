"""Parse D2Core war-plan allocations and lay out planner trees."""
from __future__ import annotations

import re

# D2Core still publishes tactics maxPoints=10; the live planner patches it to 12.
GENERAL_TREE_KEY = "Warplans_General"
GENERAL_STALE_MAX_POINTS = 10
GENERAL_LIVE_MAX_POINTS = 12
TREE_ORDER = (
    "Warplans_General",
    "Warplans_Whispers",
    "Warplans_NightmareDungeons",
    "Warplans_Helltide",
    "Warplans_Undercity",
    "Warplans_BossLair",
    "Warplans_InfernalHordes",
    "Warplans_Pit",
    "Warplans_Seasonal_General",
)
TREE_SHORT_ZH = {
    "Warplans_General": "策略",
    "Warplans_Whispers": "秘语",
    "Warplans_NightmareDungeons": "梦魇",
    "Warplans_Helltide": "狂潮",
    "Warplans_Undercity": "幽暗",
    "Warplans_BossLair": "巢穴",
    "Warplans_InfernalHordes": "魔潮",
    "Warplans_Pit": "魔渊",
    "Warplans_Seasonal_General": "泰瑞尔",
}
TREE_SHORT_EN = {
    "Warplans_General": "Tactics",
    "Warplans_Whispers": "Whispers",
    "Warplans_NightmareDungeons": "NMD",
    "Warplans_Helltide": "Helltide",
    "Warplans_Undercity": "Undercity",
    "Warplans_BossLair": "Lairs",
    "Warplans_InfernalHordes": "Hordes",
    "Warplans_Pit": "Pit",
    "Warplans_Seasonal_General": "Tyrael",
}
CANVAS_BG = "#161616"
CANVAS_PAD = 18
NODE_RADIUS = 11
JOINT_RADIUS = 5
LINE_IDLE = "#4a4a4a"
LINE_ACTIVE = "#c9a227"
NODE_IDLE = "#3a3a3a"
NODE_ACTIVE = "#e3c36a"
NODE_ACTIVE_TEXT = "#1a1a1a"
NODE_IDLE_TEXT = "#d0d0d0"
SELECT_OUTLINE = "#fff4c2"
SWITCH_IDLE_BG = "#2a2a2a"
SWITCH_ACTIVE_BG = "#3d3420"
SWITCH_FG = "#f2f2f2"
SWITCH_ACTIVE_FG = "#f0d78c"
DETAIL_WRAP = 420
MARKUP_RE = re.compile(r"\{/?[^}]+\}")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def select_d2core_variant_index(url, variant_count):
    """Return the 0-based variant index from a 1-based D2Core ``var`` query."""
    from urllib.parse import parse_qs, urlsplit

    if variant_count <= 0:
        return 0
    raw = (parse_qs(urlsplit(str(url or "")).query).get("var") or [""])[0]
    if not str(raw).isdigit():
        return 0
    chosen = int(raw)
    if 1 <= chosen <= variant_count:
        return chosen - 1
    return 0


def resolve_warplan_source(profiles, index):
    """Return the variant whose war plan should be shown, plus inherited name.

    If the current variant has no war plan, keep the nearest earlier variant
    that does. ``inherited_from`` is that earlier variant's name, else ``None``.
    """
    if not profiles or index < 0 or index >= len(profiles):
        return None, None
    current = profiles[index]
    if current.get("warplan"):
        return current, None
    for prev in range(index - 1, -1, -1):
        candidate = profiles[prev]
        if candidate.get("warplan"):
            return candidate, candidate.get("name") or str(prev + 1)
    return current, None


def normalize_warplan(raw):
    """Return ``{tree_key: {node_id: rank}}`` from a D2Core variant payload."""
    if not isinstance(raw, dict):
        return {}
    trees = {}
    for tree_key, nodes in raw.items():
        if not isinstance(nodes, dict):
            continue
        ranks = {}
        for node_id, rank in nodes.items():
            try:
                value = int(rank)
            except (TypeError, ValueError):
                continue
            if value > 0:
                ranks[str(node_id)] = value
        if ranks:
            trees[str(tree_key)] = ranks
    return trees


def tree_max_points(tree):
    """Return the planner point cap, including the live tactics-tree patch."""
    key = str((tree or {}).get("key") or "")
    try:
        cap = int((tree or {}).get("maxPoints") or 0)
    except (TypeError, ValueError):
        cap = 0
    if key == GENERAL_TREE_KEY and cap == GENERAL_STALE_MAX_POINTS:
        return GENERAL_LIVE_MAX_POINTS
    return cap


def tree_spent_points(allocated):
    """Sum allocated ranks on one war-plan tree."""
    if not isinstance(allocated, dict):
        return 0
    total = 0
    for rank in allocated.values():
        try:
            total += max(0, int(rank))
        except (TypeError, ValueError):
            continue
    return total


def _has_cjk(text):
    return bool(CJK_RE.search(str(text or "")))


def clean_warplan_desc(desc, english=False, rank=None, desc_by_rank=None):
    """Strip planner markup and keep the Chinese or English sentence."""
    source = desc
    if isinstance(desc_by_rank, (list, tuple)) and rank:
        index = int(rank) - 1
        if 0 <= index < len(desc_by_rank) and desc_by_rank[index]:
            source = desc_by_rank[index]
    text = str(source or "").replace("\u2028", "\n").replace("\u2029", "\n")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if lines:
        if english:
            chosen = [line for line in lines if not CJK_RE.search(line)] or lines
        else:
            chosen = [line for line in lines if CJK_RE.search(line)] or lines
        text = "\n".join(chosen)
    return MARKUP_RE.sub("", text).strip()


def _index_zh_warplan_nodes(trees):
    by_pos = {}
    by_eng = {}
    for tree in trees or ():
        if not isinstance(tree, dict) or not tree.get("key"):
            continue
        tree_key = str(tree["key"])
        for node in tree.get("nodes") or ():
            if not isinstance(node, dict) or node.get("id") is None:
                continue
            by_pos[(tree_key, str(node["id"]))] = node
            eng = str(node.get("engName") or node.get("name") or "")
            if eng and _has_cjk(node.get("name")):
                by_eng.setdefault(eng, node)
    return by_pos, by_eng


def _fallback_zh_node(node, tree_key, by_pos, by_eng):
    eng = str(node.get("engName") or node.get("name") or "")
    pos = by_pos.get((tree_key, str(node.get("id")))) or {}
    pos_eng = str(pos.get("engName") or pos.get("name") or "")
    if pos and (not eng or pos_eng == eng):
        return pos
    return by_eng.get(eng) or {}


def _localized_zh_name(node, fallback):
    name = node.get("name") or node.get("engName") or ""
    if _has_cjk(name):
        return name
    fallback_name = fallback.get("name") or ""
    if _has_cjk(fallback_name):
        return fallback_name
    return name


def _localized_zh_desc(node, fallback, field="desc"):
    text = node.get(field) or ""
    if field == "descByRank":
        current = tuple(text or ())
        if any(_has_cjk(item) for item in current):
            return current
        filled = tuple(fallback.get("descByRank") or ())
        return filled or current
    if _has_cjk(text):
        return text
    fallback_text = fallback.get("desc") or ""
    return fallback_text if _has_cjk(fallback_text) else text


def prepare_warplan_catalog(zh_trees, en_trees=None, zh_fallback=None):
    """Normalize D2Core warplan_zhCN / warplan_enUS lists into drawable trees."""
    english = {
        str(tree.get("key")): tree
        for tree in (en_trees or ())
        if isinstance(tree, dict) and tree.get("key")
    }
    fallback_pos, fallback_eng = _index_zh_warplan_nodes(zh_fallback)
    by_key = {}
    for tree in zh_trees or ():
        if not isinstance(tree, dict) or not tree.get("key"):
            continue
        key = str(tree["key"])
        en_tree = english.get(key) or {}
        en_nodes = {
            str(node.get("id")): node
            for node in (en_tree.get("nodes") or ())
            if isinstance(node, dict) and node.get("id") is not None
        }
        nodes = []
        for node in tree.get("nodes") or ():
            if not isinstance(node, dict) or node.get("id") is None:
                continue
            pos = node.get("pos") if isinstance(node.get("pos"), dict) else {}
            en_node = en_nodes.get(str(node["id"])) or {}
            fallback = _fallback_zh_node(node, key, fallback_pos, fallback_eng)
            nodes.append({
                "id": str(node["id"]),
                "type": str(node.get("type") or "passive"),
                "name_zh": _localized_zh_name(node, fallback),
                "name_en": en_node.get("name") or node.get("engName") or node.get("name") or "",
                "desc_zh": _localized_zh_desc(node, fallback),
                "desc_en": en_node.get("desc") or node.get("desc") or "",
                "desc_by_rank_zh": _localized_zh_desc(node, fallback, "descByRank"),
                "desc_by_rank_en": tuple(en_node.get("descByRank") or node.get("descByRank") or ()),
                "ranks": node.get("ranks") or 1,
                "icon": node.get("icon") or en_node.get("icon"),
                "x": float(pos.get("x") or 0),
                "y": float(pos.get("y") or 0),
            })
        connections = []
        for link in tree.get("connections") or ():
            if not isinstance(link, dict):
                continue
            try:
                connections.append((int(link["node1"]), int(link["node2"])))
            except (KeyError, TypeError, ValueError):
                continue
        by_key[key] = {
            "key": key,
            "name_zh": tree.get("name") or key,
            "name_en": en_tree.get("name") or tree.get("engName") or tree.get("name") or key,
            "maxPoints": tree_max_points(tree),
            "icon": tree.get("icon") or en_tree.get("icon"),
            "rootIcon": tree.get("rootIcon") or en_tree.get("rootIcon"),
            "nodes": tuple(nodes),
            "connections": tuple(connections),
        }
    ordered = [by_key[key] for key in TREE_ORDER if key in by_key]
    ordered.extend(tree for key, tree in by_key.items() if key not in TREE_ORDER)
    return tuple(ordered)


def layout_warplan_nodes(nodes, width, height, pad=CANVAS_PAD):
    """Scale catalog node positions into the current canvas box."""
    if not nodes or width <= 0 or height <= 0:
        return {}
    xs = [node["x"] for node in nodes]
    ys = [node["y"] for node in nodes]
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    span_x = max(max_x - min_x, 1.0)
    span_y = max(max_y - min_y, 1.0)
    inner_w = max(width - pad * 2, 1)
    inner_h = max(height - pad * 2, 1)
    scale = min(inner_w / span_x, inner_h / span_y)
    used_w = span_x * scale
    used_h = span_y * scale
    origin_x = (width - used_w) / 2
    origin_y = (height - used_h) / 2
    placed = {}
    for index, node in enumerate(nodes):
        placed[index] = (
            origin_x + (node["x"] - min_x) * scale,
            origin_y + (node["y"] - min_y) * scale,
        )
    return placed
