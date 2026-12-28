"""Canonical data models, localization tables, and normalizers for Mercenaries & War Plans."""
from functools import lru_cache
import json
from pathlib import Path
import re
import sys
import unicodedata

# Blizzard editor -> normalized screen-space scale (shared by Skill Tree, Mercenaries, and War Plans).
EDITOR_X_SCALE = 0.1299629623
EDITOR_Y_SCALE = 0.2437424455

# Canonical 4 mercenaries in fixed roster order.
MERCENARY_SPECS = (
    {
        "key": "Mercenary_ShieldBearer",
        "maxroll_id": "MercenaryClass_ShieldBearer",
        "zh": "拉赫尔",
        "en": "Raheir",
        "role_zh": "负盾者",
        "role_en": "The Shield Bearer",
        "aliases": ("shieldbearer", "raheir", "拉赫尔", "拉海尔", "负盾者", "負盾者"),
    },
    {
        "key": "Mercenary_BerserkerCrone",
        "maxroll_id": "MercenaryClass_BerserkerCrone",
        "zh": "瓦尔亚纳",
        "en": "Varyana",
        "role_zh": "狂暴悍妇",
        "role_en": "The Berserker Crone",
        "aliases": ("berserkercrone", "varyana", "瓦尔亚纳", "瓦里安娜", "瓦爾亞納", "狂暴悍妇", "狂暴悍婦"),
    },
    {
        "key": "Mercenary_CursedChild",
        "maxroll_id": "MercenaryClass_CursedChild",
        "zh": "奥德金",
        "en": "Aldkin",
        "role_zh": "神弃之子",
        "role_en": "The Forsaken Child",
        "aliases": ("cursedchild", "aldkin", "奥德金", "奥尔德金", "奧德金", "神弃之子", "神棄之子"),
    },
    {
        "key": "Mercenary_BountyHunter",
        "maxroll_id": "MercenaryClass_BountyHunter",
        "zh": "苏波",
        "en": "Subo",
        "role_zh": "赏金猎人",
        "role_en": "The Bounty Hunter",
        "aliases": ("bountyhunter", "subo", "苏波", "蘇波", "赏金猎人", "賞金獵人"),
    },
)

MERCENARY_BY_KEY = {spec["key"]: spec for spec in MERCENARY_SPECS}
MERCENARY_INDEX = {spec["key"]: idx for idx, spec in enumerate(MERCENARY_SPECS)}

# Canonical 3 built-in Reinforcement Trigger Opportunities.
OPPORTUNITY_SPECS = (
    {
        "key": "Opportunity_Cast_When_Available",
        "zh": "施放任何技能时",
        "en": "Cast any skill in combat",
        "aliases": (
            "opportunitycastwhenavailable", "triggeranyskill", "triggercast", "triggeravailable",
            "anyskill", "castwhenavailable", "anyplayerskill", "施放任何技能",
        ),
    },
    {
        "key": "Opportunity_Cast_When_Health_Low",
        "zh": "玩家受伤时",
        "en": "When player becomes Injured",
        "aliases": (
            "opportunitycastwhenhealthlow", "triggerinjured", "triggerhealthlow", "injured",
            "healthlow", "lowhealth", "受伤", "受傷",
        ),
    },
    {
        "key": "Opportunity_Cast_When_Player_Is_Crowd_Controlled",
        "zh": "受到控制效果时",
        "en": "When hit by Crowd Control",
        "aliases": (
            "opportunitycastwhenplayeriscrowdcontrolled", "triggercc", "triggercrowdcontrolled",
            "crowdcontrolled", "controlimpairing", "crowdcontrol", "受控", "控制类限制效果",
        ),
    },
)

OPPORTUNITY_BY_KEY = {spec["key"]: spec for spec in OPPORTUNITY_SPECS}
OPPORTUNITY_INDEX = {spec["key"]: idx for idx, spec in enumerate(OPPORTUNITY_SPECS)}

# Canonical 9 War Plan trees in exact Maxroll/D2Core order (index 0..8).
WARPLAN_TREE_SPECS = (
    {
        "key": "Warplans_General",
        "zh": "战争计划战术",
        "en": "War Plan Tactics",
        "max_points": 10,
        "kind": "tactics",
        "aliases": ("warplansgeneral", "warplantactics", "tactics", "general", "战争计划战术", "戰爭計畫戰術"),
    },
    {
        "key": "Warplans_Whispers",
        "zh": "秘语之树",
        "en": "Tree of Whispers",
        "max_points": 7,
        "kind": "activity",
        "aliases": ("warplanswhispers", "treeofwhispers", "whispers", "whispersofthedead", "秘语之树", "秘語之樹", "低语之树"),
    },
    {
        "key": "Warplans_NightmareDungeons",
        "zh": "梦魇地下城",
        "en": "Nightmare Dungeons",
        "max_points": 7,
        "kind": "activity",
        "aliases": ("warplansnightmaredungeons", "nightmaredungeons", "nightmaredungeon", "nmd", "梦魇地下城", "夢魘地下城"),
    },
    {
        "key": "Warplans_Helltide",
        "zh": "地狱狂潮",
        "en": "Helltide",
        "max_points": 7,
        "kind": "activity",
        "aliases": ("warplanshelltide", "helltide", "helltides", "地狱狂潮", "地獄狂潮"),
    },
    {
        "key": "Warplans_Undercity",
        "zh": "幽暗之城",
        "en": "The Undercity",
        "max_points": 7,
        "kind": "activity",
        "aliases": ("warplansundercity", "theundercity", "undercity", "kurastundercity", "幽暗之城", "幽暗城"),
    },
    {
        "key": "Warplans_BossLair",
        "zh": "巢穴首领",
        "en": "Lair Bosses",
        "max_points": 7,
        "kind": "activity",
        "aliases": ("warplansbosslair", "lairbosses", "bosslair", "bosses", "巢穴首领", "巢穴首領", "巢穴头目"),
    },
    {
        "key": "Warplans_InfernalHordes",
        "zh": "炼狱魔潮",
        "en": "Infernal Hordes",
        "max_points": 7,
        "kind": "activity",
        "aliases": ("warplansinfernalhordes", "infernalhordes", "hordes", "炼狱魔潮", "煉獄魔潮"),
    },
    {
        "key": "Warplans_Pit",
        "zh": "魔渊",
        "en": "The Pit",
        "max_points": 7,
        "kind": "activity",
        "aliases": ("warplanspit", "thepit", "pit", "魔渊", "魔淵", "深坑"),
    },
    {
        "key": "Warplans_Seasonal_General",
        "zh": "泰瑞尔的恩惠",
        "en": "Tyrael's Boons",
        "max_points": 132,
        "kind": "seasonal",
        "aliases": ("warplansseasonalgeneral", "tyraelsboons", "tyraelboons", "seasonalgeneral", "泰瑞尔的恩惠", "泰瑞爾的恩惠"),
    },
)

WARPLAN_TREE_BY_KEY = {spec["key"]: spec for spec in WARPLAN_TREE_SPECS}
WARPLAN_TREE_INDEX = {spec["key"]: idx for idx, spec in enumerate(WARPLAN_TREE_SPECS)}

# Canonical 19-node Mercenary skill-tree Blizzard editor coordinates (identical across all 4 mercenaries).
# Indexed by (tier, slot): tier 0 has 1 innate root; tier 1 has 2 core skills; tier 2 has 4 passives;
# tier 3 has 4 iconic skills; tier 4 has 8 passives.
MERCENARY_CANONICAL_POS = {
    (0, 0): (0.0, -1264.0),
    (1, 0): (-1250.0, -670.0),
    (1, 1): (1250.0, -670.0),
    (2, 0): (-1880.0, -200.0),
    (2, 1): (-624.0, -200.0),
    (2, 2): (624.0, -200.0),
    (2, 3): (1880.0, -200.0),
    (3, 0): (-1880.0, 600.0),
    (3, 1): (-624.0, 735.0),
    (3, 2): (624.0, 735.0),
    (3, 3): (1880.0, 600.0),
    (4, 0): (-2500.0, 1060.0),
    (4, 1): (-1880.0, 1330.0),
    (4, 2): (-1250.0, 1470.0),
    (4, 3): (-624.0, 1555.0),
    (4, 4): (624.0, 1555.0),
    (4, 5): (1250.0, 1470.0),
    (4, 6): (1880.0, 1330.0),
    (4, 7): (2500.0, 1060.0),
}

_STRIP_TAGS_RE = re.compile(r"\{/?[^}]+\}")


def norm_token(text):
    """Normalize an identifier/label to lowercase ASCII + CJK alphanumeric for resilient matching."""
    raw = unicodedata.normalize("NFKD", str(text or ""))
    raw = "".join(ch for ch in raw if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", raw.lower())


def clean_game_text(text):
    """Remove Blizzard `{c_...}` / `{u}` markup tags from localized descriptions."""
    cleaned = _STRIP_TAGS_RE.sub("", str(text or ""))
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def canonical_mercenary_key(raw):
    """Resolve a mercenary key, Maxroll class ID, or Chinese/English name to canonical key."""
    text = str(raw or "").strip()
    if not text:
        return ""
    if text in MERCENARY_BY_KEY:
        return text
    token = norm_token(text)
    if not token:
        return ""
    for spec in MERCENARY_SPECS:
        if token in (
            norm_token(spec["key"]),
            norm_token(spec["maxroll_id"]),
            *(norm_token(a) for a in spec["aliases"]),
        ):
            return spec["key"]
    for spec in MERCENARY_SPECS:
        for alias in spec["aliases"]:
            na = norm_token(alias)
            if na and (na in token or token in na and len(token) >= 2):
                return spec["key"]
    return ""


def mercenary_names(key):
    """Return (zh, en) display names for a canonical or raw mercenary key."""
    canon = canonical_mercenary_key(key)
    spec = MERCENARY_BY_KEY.get(canon)
    if spec:
        return spec["zh"], spec["en"]
    raw = str(key or "").strip()
    return raw, raw


def canonical_opportunity(raw):
    """Return (canon_key, zh, en, kind, index) for a reinforcement opportunity or player skill."""
    text = str(raw or "").strip()
    if not text:
        return "", "", "", "", -1
    if text in OPPORTUNITY_BY_KEY:
        spec = OPPORTUNITY_BY_KEY[text]
        return spec["key"], spec["zh"], spec["en"], "builtin", OPPORTUNITY_INDEX[spec["key"]]
    token = norm_token(text)
    for idx, spec in enumerate(OPPORTUNITY_SPECS):
        for alias in spec["aliases"]:
            na = norm_token(alias)
            if token == na or (len(na) >= 4 and na in token):
                return spec["key"], spec["zh"], spec["en"], "builtin", idx
    return text, text, text, "skill", -1


def canonical_warplan_key(raw):
    """Resolve a War Plan tree key or Chinese/English name to canonical key."""
    text = str(raw or "").strip()
    if not text:
        return ""
    if text in WARPLAN_TREE_BY_KEY:
        return text
    token = norm_token(text)
    if not token:
        return ""
    for spec in WARPLAN_TREE_SPECS:
        if token in (norm_token(spec["key"]), *(norm_token(a) for a in spec["aliases"])):
            return spec["key"]
    for spec in WARPLAN_TREE_SPECS:
        for alias in spec["aliases"]:
            na = norm_token(alias)
            if na and len(na) >= 2 and na in token:
                return spec["key"]
    return ""


def warplan_tree_names(key):
    """Return (zh, en, default_max_points) for a War Plan tree key."""
    canon = canonical_warplan_key(key)
    spec = WARPLAN_TREE_BY_KEY.get(canon)
    if spec:
        return spec["zh"], spec["en"], spec["max_points"]
    raw = str(key or "").strip()
    return raw, raw, 7


def infer_mercenary_tier_slot_from_pos(raw_x, raw_y):
    """Map Blizzard raw editor (x, y) of a mercenary skill node to its nearest canonical (tier, slot)."""
    x, y = float(raw_x), float(raw_y)
    best_ts = (0, 0)
    best_dist = float("inf")
    for ts, (cx, cy) in MERCENARY_CANONICAL_POS.items():
        d = (x - cx) ** 2 + (y - cy) ** 2
        if d < best_dist:
            best_dist = d
            best_ts = ts
    return best_ts


def editor_to_screen(raw_x, raw_y):
    """Convert Blizzard editor coordinates to normalized screen coordinates."""
    return float(raw_x) * EDITOR_X_SCALE, float(raw_y) * EDITOR_Y_SCALE


def normalize_mercenary_profile(
    *,
    primary="",
    primary_zh="",
    primary_en="",
    nodes=(),
    selected=(),
    reinforcement="",
    reinforcement_zh="",
    reinforcement_en="",
    reinforcement_skill="",
    reinforcement_skill_zh="",
    reinforcement_skill_en="",
    reinforcement_skill_index=-1,
    opportunity="",
    opportunity_zh="",
    opportunity_en="",
    opportunity_kind="",
    opportunity_index=-1,
):
    """Build a normalized, JSON-serializable mercenary payload, or None if empty."""
    p_key = canonical_mercenary_key(primary) or str(primary or "").strip()
    r_key = canonical_mercenary_key(reinforcement) or str(reinforcement or "").strip()
    if not p_key and not r_key and not selected and not reinforcement_skill:
        return None

    p_def_zh, p_def_en = mercenary_names(p_key)
    r_def_zh, r_def_en = mercenary_names(r_key)

    opp_key, opp_def_zh, opp_def_en, opp_def_kind, opp_def_idx = canonical_opportunity(opportunity)
    norm_nodes = []
    for entry in nodes or ():
        if isinstance(entry, (list, tuple)) and len(entry) >= 8:
            norm_nodes.append((
                str(entry[0]),
                float(entry[1]),
                float(entry[2]),
                bool(entry[3]),
                int(entry[4]),
                int(entry[5]),
                str(entry[6] or ""),
                str(entry[7] or ""),
            ))
    norm_selected = []
    for item in selected or ():
        if not isinstance(item, dict):
            continue
        norm_selected.append({
            "key": str(item.get("key") or ""),
            "zh": str(item.get("zh") or item.get("en") or item.get("key") or ""),
            "en": str(item.get("en") or item.get("zh") or item.get("key") or ""),
            "tier": int(item.get("tier") or 0),
            "slot": int(item.get("slot") or 0),
            "large": bool(item.get("large", False)),
            "x": float(item.get("x") or 0.0),
            "y": float(item.get("y") or 0.0),
        })
    norm_selected.sort(key=lambda s: (s["tier"], s["slot"], s["key"]))

    return {
        "primary": p_key,
        "primary_zh": str(primary_zh or p_def_zh),
        "primary_en": str(primary_en or p_def_en),
        "nodes": tuple(norm_nodes),
        "selected": tuple(norm_selected),
        "reinforcement": r_key,
        "reinforcement_zh": str(reinforcement_zh or r_def_zh),
        "reinforcement_en": str(reinforcement_en or r_def_en),
        "reinforcement_skill": str(reinforcement_skill or ""),
        "reinforcement_skill_zh": str(reinforcement_skill_zh or reinforcement_skill_en or reinforcement_skill or ""),
        "reinforcement_skill_en": str(reinforcement_skill_en or reinforcement_skill_zh or reinforcement_skill or ""),
        "reinforcement_skill_index": int(reinforcement_skill_index) if reinforcement_skill_index is not None else -1,
        "opportunity": opp_key,
        "opportunity_zh": str(opportunity_zh or opp_def_zh),
        "opportunity_en": str(opportunity_en or opp_def_en),
        "opportunity_kind": str(opportunity_kind or opp_def_kind),
        "opportunity_index": int(opportunity_index) if opportunity_index is not None and opportunity_index >= 0 else opp_def_idx,
    }


def _has_non_ascii(text):
    return any(ord(ch) > 127 for ch in str(text or ""))


@lru_cache(maxsize=1)
def load_warplan_node_names():
    """Load bundled permanent War Plan node names (8 non-seasonal trees) from assets/warplan-nodes.json."""
    candidates = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "assets" / "warplan-nodes.json")
    candidates.append(Path(__file__).resolve().parent.parent / "assets" / "warplan-nodes.json")
    for path in candidates:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return raw
        except (OSError, ValueError, TypeError):
            continue
    return {}


def resolve_warplan_node_names(tree_key, node_id, raw_zh="", raw_en=""):
    """Resolve localized (zh, en) names for a War Plan node, filling missing zh from bundled permanent table."""
    zh = str(raw_zh or "").strip()
    en = str(raw_en or "").strip()
    nid = str(node_id or "").strip()
    tree_cfg = load_warplan_node_names().get(str(tree_key or ""))
    bundled = (tree_cfg.get("nodes") or {}).get(nid) if isinstance(tree_cfg, dict) else None
    if isinstance(bundled, dict):
        if not zh or (not _has_non_ascii(zh) and _has_non_ascii(bundled.get("zh"))):
            zh = str(bundled.get("zh") or zh).strip()
        if not en:
            en = str(bundled.get("en") or "").strip()
    if not zh:
        zh = en or nid
    if not en:
        en = zh or nid
    return zh, en


def normalize_warplan_tree(
    *,
    key,
    name_zh="",
    name_en="",
    max_points=None,
    nodes=(),
    targets=None,
    selected=(),
):
    """Build one normalized War Plan tree entry."""
    canon_key = canonical_warplan_key(key) or str(key or "").strip()
    def_zh, def_en, def_max = warplan_tree_names(canon_key)
    bundled_tree = load_warplan_node_names().get(canon_key)
    if isinstance(bundled_tree, dict):
        if not name_zh or not _has_non_ascii(name_zh):
            name_zh = str(bundled_tree.get("name_zh") or name_zh or def_zh)
        if not name_en:
            name_en = str(bundled_tree.get("name_en") or name_en or def_en)
    norm_nodes = []
    node_meta = {}
    for entry in nodes or ():
        if isinstance(entry, (list, tuple)) and len(entry) >= 7:
            nid = str(entry[0])
            n_zh, n_en = resolve_warplan_node_names(canon_key, nid, entry[5], entry[6])
            tup = (
                nid,
                float(entry[1]),
                float(entry[2]),
                bool(entry[3]),
                int(entry[4] or 1),
                n_zh,
                n_en,
            )
            norm_nodes.append(tup)
            node_meta[nid] = tup

    norm_targets = {}
    for k, v in (targets or {}).items():
        try:
            rank = int(v)
        except (TypeError, ValueError):
            continue
        if rank > 0:
            norm_targets[str(k)] = rank

    norm_selected = []
    if selected:
        for item in selected:
            if not isinstance(item, dict):
                continue
            rank = int(item.get("rank") or 0)
            if rank <= 0:
                continue
            nid = str(item.get("id") or "")
            raw_zh = str(item.get("zh") or "")
            raw_en = str(item.get("en") or "")
            zh, en = resolve_warplan_node_names(canon_key, nid, raw_zh, raw_en)
            norm_selected.append({
                "id": nid,
                "zh": zh,
                "en": en,
                "rank": rank,
                "max_rank": int(item.get("max_rank") or max(1, rank)),
            })
    elif norm_targets:
        for nid, rank in norm_targets.items():
            meta = node_meta.get(nid)
            zh, en = resolve_warplan_node_names(
                canon_key,
                nid,
                meta[5] if meta else "",
                meta[6] if meta else "",
            )
            mrank = meta[4] if meta else max(1, rank)
            norm_selected.append({
                "id": nid,
                "zh": zh,
                "en": en,
                "rank": rank,
                "max_rank": mrank,
            })

    spent = sum(norm_targets.values()) if norm_targets else sum(item["rank"] for item in norm_selected)
    return {
        "key": canon_key,
        "name_zh": str(name_zh or def_zh),
        "name_en": str(name_en or def_en),
        "max_points": int(max_points) if max_points is not None else def_max,
        "spent_points": int(spent),
        "nodes": tuple(norm_nodes),
        "targets": norm_targets,
        "selected": tuple(norm_selected),
    }


def sort_warplan_trees(trees):
    """Return normalized War Plan trees sorted in canonical order (filtering empty trees)."""
    valid = [t for t in (trees or ()) if isinstance(t, dict) and (t.get("targets") or t.get("selected"))]
    valid.sort(key=lambda t: (WARPLAN_TREE_INDEX.get(t.get("key", ""), 99), str(t.get("key", ""))))
    return tuple(valid)


def restore_mercenary_cache(raw):
    """Restore cached JSON mercenary dict back into tuple-backed normalized form."""
    if not isinstance(raw, dict):
        return None
    return normalize_mercenary_profile(
        primary=raw.get("primary", ""),
        primary_zh=raw.get("primary_zh", ""),
        primary_en=raw.get("primary_en", ""),
        nodes=raw.get("nodes") or (),
        selected=raw.get("selected") or (),
        reinforcement=raw.get("reinforcement", ""),
        reinforcement_zh=raw.get("reinforcement_zh", ""),
        reinforcement_en=raw.get("reinforcement_en", ""),
        reinforcement_skill=raw.get("reinforcement_skill", ""),
        reinforcement_skill_zh=raw.get("reinforcement_skill_zh", ""),
        reinforcement_skill_en=raw.get("reinforcement_skill_en", ""),
        reinforcement_skill_index=raw.get("reinforcement_skill_index", -1),
        opportunity=raw.get("opportunity", ""),
        opportunity_zh=raw.get("opportunity_zh", ""),
        opportunity_en=raw.get("opportunity_en", ""),
        opportunity_kind=raw.get("opportunity_kind", ""),
        opportunity_index=raw.get("opportunity_index", -1),
    )


def restore_war_plans_cache(raw):
    """Restore cached JSON war_plans list back into tuple-backed normalized form."""
    if not isinstance(raw, (list, tuple)):
        return ()
    out = []
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        out.append(normalize_warplan_tree(
            key=entry.get("key", ""),
            name_zh=entry.get("name_zh", ""),
            name_en=entry.get("name_en", ""),
            max_points=entry.get("max_points"),
            nodes=entry.get("nodes") or (),
            targets=entry.get("targets") or {},
            selected=entry.get("selected") or (),
        ))
    return sort_warplan_trees(out)


def format_mercenary_lines(mercenary, english=False):
    """Return human-readable summary lines for Mercenary primary + skills + reinforcement."""
    if not isinstance(mercenary, dict):
        return ()
    lines = []
    p_name = (mercenary.get("primary_en") if english else mercenary.get("primary_zh")) or mercenary.get("primary") or ""
    if p_name:
        selected = mercenary.get("selected") or ()
        skill_names = [
            (entry.get("en") if english else entry.get("zh")) or entry.get("key") or ""
            for entry in selected
            if isinstance(entry, dict) and (entry.get("en") or entry.get("zh") or entry.get("key"))
        ]
        prefix = "Primary: " if english else "主雇佣兵："
        if skill_names:
            sep = " -> "
            lines.append(f"{prefix}{p_name} ({sep.join(skill_names)})")
        else:
            lines.append(f"{prefix}{p_name}")

    r_name = (mercenary.get("reinforcement_en") if english else mercenary.get("reinforcement_zh")) or mercenary.get("reinforcement") or ""
    r_skill = (mercenary.get("reinforcement_skill_en") if english else mercenary.get("reinforcement_skill_zh")) or ""
    opp = (mercenary.get("opportunity_en") if english else mercenary.get("opportunity_zh")) or ""
    if r_name or r_skill or opp:
        prefix = "Reinforcement: " if english else "援兵："
        parts = [p for p in (r_name, r_skill) if p]
        head = " · ".join(parts) if parts else ("-" if english else "未指定")
        if opp:
            trig = "Trigger: " if english else "触发："
            lines.append(f"{prefix}{head} ({trig}{opp})")
        else:
            lines.append(f"{prefix}{head}")
    return tuple(lines)


def format_warplan_lines(war_plans, english=False, active_key=None):
    """Return human-readable summary lines for War Plans (all trees or one active tree)."""
    if not isinstance(war_plans, (list, tuple)):
        return ()
    lines = []
    for tree in war_plans:
        if not isinstance(tree, dict):
            continue
        if active_key and tree.get("key") != active_key:
            continue
        title = (tree.get("name_en") if english else tree.get("name_zh")) or tree.get("key") or ""
        spent = int(tree.get("spent_points") or 0)
        max_pts = int(tree.get("max_points") or 0)
        header = f"{title} ({spent}/{max_pts})" if max_pts > 0 else title
        selected = tree.get("selected") or ()
        if not selected:
            continue
        node_parts = []
        for item in selected:
            if not isinstance(item, dict):
                continue
            label = (item.get("en") if english else item.get("zh")) or item.get("id") or ""
            rank = int(item.get("rank") or 1)
            max_rank = int(item.get("max_rank") or 1)
            if max_rank > 1 or rank > 1:
                node_parts.append(f"{label}×{rank}" if not english else f"{label} x{rank}")
            else:
                node_parts.append(label)
        sep = ", " if english else "、"
        lines.append(f"{header}: {sep.join(node_parts)}" if english else f"{header}：{sep.join(node_parts)}")
    return tuple(lines)
