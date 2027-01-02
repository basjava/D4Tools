"""Read public build data using the D2Core web client's anonymous configuration."""
import base64
from functools import lru_cache
import hmac
import json
import logging
import re
import time
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from build_guide import extract_d2core_guide
from mercenary_warplan_data import (
    MERCENARY_CANONICAL_POS,
    canonical_mercenary_key,
    canonical_opportunity,
    canonical_warplan_key,
    clean_game_text,
    editor_to_screen,
    normalize_mercenary_profile,
    normalize_warplan_tree,
    sort_warplan_trees,
)
from paragon_highlight import prepare_board

SITE = "https://www.d2core.com"


def read(url, body=None, headers=None):
    request = Request(url, data=body, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
    try:
        response = urlopen(request, timeout=12)
    except HTTPError as error:
        # The SPA entry HTML is served with HTTP 404 on direct planner links.
        if error.code != 404 or not url.startswith(SITE + "/d4/planner?"):
            raise
        response = error
    with response:
        result = response.read(8_000_001)
    if len(result) > 8_000_000:
        raise ValueError("D2Core response exceeds 8 MB")
    return result


@lru_cache(maxsize=1)
def public_client(planner):
    html = read(planner).decode()
    entry = re.search(r'<script\b[^>]*type="module"[^>]*src="(/assets/[\w.-]+\.js)"', html)
    if not entry:
        raise ValueError("D2Core client entry not found")
    script = read(SITE + entry[1]).decode()
    config = re.search(
        r'env:"([\w-]+)",appSign:"([\w-]+)",appSecret:\{appAccessKeyId:(\d+),appAccessKey:"([^"]+)"',
        script,
    )
    if not config:
        raise ValueError("D2Core anonymous client configuration not found")
    # Identify the data URL template by its structure. Bundling can rename the
    # function and its variables whenever D2Core publishes its frontend.
    versions = re.search(
        r'/\$\{\w+\s*\|\|\s*\(\w+\s*\?\s*"(\d{5,})"\s*:\s*"(\d{5,})"\)\}'
        r'/\$\{\w+\}\?env=',
        script,
    )
    if not versions:
        logging.warning("D2Core skill tree data versions could not be found")
    return config.groups(), versions.groups() if versions else (None, None)


def _clean_affix_desc(desc):
    text = re.sub(r"[+\-]?\s*\[[^\]]*\]\s*%?", "", str(desc or ""))
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text


def _load_d2core_json(version, filename):
    if not version:
        return None
    try:
        return json.loads(read(f"https://cloudstorage.d2core.com/data/d4/{version}/{filename}?env=prod"))
    except (OSError, ValueError, TypeError):
        logging.debug("Could not load D2Core data file %s (%s)", filename, version, exc_info=True)
        return None


def _affix_prisms(entry):
    """Map a D2Core affix entry to its Horadric Cube Tuning Prism IDs (1..6)."""
    if not isinstance(entry, dict):
        return ()
    cat = entry.get("category")
    tags = entry.get("tags") if isinstance(entry.get("tags"), list) else ()
    prisms = []
    if cat == 0:
        prisms.append(1)  # 侵略调谐棱柱 (Aggressive / Offensive)
    if cat == 1:
        prisms.append(2)  # 保护调谐棱柱 (Protector's / Defensive)
    if cat == 3:
        prisms.append(3)  # 资源调谐棱柱 (Resourceful / Resource)
    if "HoradricCube_Utility_Mobility" in tags:
        prisms.append(4)  # 实用调谐棱柱 (Pragmatic / Utility & Mobility)
    if "Affix_Resistance" in tags:
        prisms.append(5)  # 多彩调谐棱柱 (Chromatic / Resistance)
    if "HoradricCube_CoreStat_SkillRank" in tags:
        prisms.append(6)  # 娴熟调谐棱柱 (Adept's / Skill & Core Stat)
    return tuple(prisms)


def _load_affix_meta(version, lang):
    raw = _load_d2core_json(version, f"affix_{lang}.json")
    if not isinstance(raw, dict):
        return {}, {}
    names, prisms = {}, {}
    for entry in raw.get("affix") or []:
        if not isinstance(entry, dict) or not entry.get("key"):
            continue
        k = entry["key"]
        if entry.get("desc"):
            names[k] = _clean_affix_desc(entry.get("desc"))
        p = _affix_prisms(entry)
        if p:
            prisms[k] = p
    return names, prisms


def _load_affix_names(version, lang):
    return _load_affix_meta(version, lang)[0]


def _load_socket_names(version, lang):
    names = {}
    for filename in (f"gem_{lang}.json", f"rune_{lang}.json"):
        raw = _load_d2core_json(version, filename)
        entries = raw.values() if isinstance(raw, dict) else (raw if isinstance(raw, list) else ())
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            key = entry.get("key")
            label = entry.get("name") or (entry.get("engName") if lang == "enUS" else None)
            if key and label:
                names[key] = str(label).strip()
    return names


def _load_talisman_names(version, lang):
    raw = _load_d2core_json(version, f"talisman_{lang}.json")
    if not isinstance(raw, dict):
        return {}
    names = {}
    for section in ("seal", "charm"):
        for entry in raw.get(section) or ():
            if not isinstance(entry, dict):
                continue
            key = entry.get("key")
            label = entry.get("name") or (entry.get("engName") if lang == "enUS" else None)
            if key and label:
                names[key] = str(label).strip()
    return names


@lru_cache(maxsize=4)
def _load_mercenary_static(version):
    if not version:
        return {}
    zh = _load_d2core_json(version, "mercenary_zhCN.json")
    en = _load_d2core_json(version, "mercenary_enUS.json")
    if not isinstance(zh, dict) and not isinstance(en, dict):
        return {}
    return {"zh": zh if isinstance(zh, dict) else {}, "en": en if isinstance(en, dict) else {}}


def _merge_warplan_zh_fallback(primary_zh, fallback_zh):
    """Fill missing or ASCII-only Chinese tree/node names from a secondary D2Core data version."""
    if not isinstance(primary_zh, list) or not isinstance(fallback_zh, list):
        return primary_zh if isinstance(primary_zh, list) else (fallback_zh if isinstance(fallback_zh, list) else [])
    fb_groups = {
        str(g.get("key") or ""): g
        for g in fallback_zh
        if isinstance(g, dict) and g.get("key")
    }
    merged = []
    for g in primary_zh:
        if not isinstance(g, dict):
            merged.append(g)
            continue
        key = str(g.get("key") or "")
        fb_g = fb_groups.get(key)
        if not fb_g:
            merged.append(g)
            continue
        g_copy = dict(g)
        g_name = str(g_copy.get("name") or "")
        fb_name = str(fb_g.get("name") or "")
        if fb_name and (not g_name or (g_name.isascii() and not fb_name.isascii())):
            g_copy["name"] = fb_name
        fb_nodes = {
            str(n.get("id")): n
            for n in (fb_g.get("nodes") or ())
            if isinstance(n, dict) and n.get("id") is not None
        }
        new_nodes = []
        for n in (g_copy.get("nodes") or ()):
            if not isinstance(n, dict) or n.get("id") is None:
                new_nodes.append(n)
                continue
            n_copy = dict(n)
            fb_n = fb_nodes.get(str(n_copy["id"]))
            if fb_n:
                cur_n = str(n_copy.get("name") or "")
                fb_nn = str(fb_n.get("name") or "")
                if fb_nn and (not cur_n or (cur_n.isascii() and not fb_nn.isascii())):
                    n_copy["name"] = fb_nn
            new_nodes.append(n_copy)
        g_copy["nodes"] = new_nodes
        merged.append(g_copy)
    return merged


@lru_cache(maxsize=4)
def _load_warplan_static(version, fallback_version=None):
    if not version:
        return {}
    zh = _load_d2core_json(version, "warplan_zhCN.json")
    en = _load_d2core_json(version, "warplan_enUS.json")
    if fallback_version and fallback_version != version:
        needs_zh_fill = isinstance(zh, list) and any(
            str(n.get("name") or "").isascii()
            for g in zh if isinstance(g, dict)
            for n in (g.get("nodes") or ()) if isinstance(n, dict) and n.get("name")
            and str(n.get("type") or "").lower() != "root" and not n.get("root")
        )
        if needs_zh_fill or not isinstance(zh, list):
            fb_zh = _load_d2core_json(fallback_version, "warplan_zhCN.json")
            zh = _merge_warplan_zh_fallback(zh, fb_zh)
        if not isinstance(en, list):
            en = _load_d2core_json(fallback_version, "warplan_enUS.json")
    if not isinstance(zh, list) and not isinstance(en, list):
        return {}
    return {"zh": zh if isinstance(zh, list) else [], "en": en if isinstance(en, list) else []}


def _parse_d2core_mercenary(raw_merc, merc_static, player_skills_zh=None, player_skills_en=None):
    if not isinstance(raw_merc, dict) or not raw_merc:
        return None
    primary_raw = raw_merc.get("primary") or ""
    reinforce_raw = raw_merc.get("reinforcement") or ""
    spent_map = raw_merc.get("spentMap") if isinstance(raw_merc.get("spentMap"), dict) else {}
    reinf_skill_key = str(raw_merc.get("skill") or "").strip()
    opp_raw = str(raw_merc.get("opportunity") or "").strip()
    if not any((primary_raw, reinforce_raw, spent_map, reinf_skill_key, opp_raw)):
        return None

    zh_data = (merc_static or {}).get("zh") or {}
    en_data = (merc_static or {}).get("en") or {}

    merc_zh_map = {
        str(m.get("key") or ""): str(m.get("name") or "")
        for m in (zh_data.get("mecenaries") or zh_data.get("mercenaries") or ())
        if isinstance(m, dict) and m.get("key")
    }
    merc_en_map = {
        str(m.get("key") or ""): str(m.get("name") or "")
        for m in (en_data.get("mecenaries") or en_data.get("mercenaries") or ())
        if isinstance(m, dict) and m.get("key")
    }
    skill_zh_map = {
        str(s.get("key") or ""): str(s.get("name") or "")
        for s in (zh_data.get("skills") or ())
        if isinstance(s, dict) and s.get("key")
    }
    skill_en_map = {
        str(s.get("key") or ""): str(s.get("name") or "")
        for s in (en_data.get("skills") or ())
        if isinstance(s, dict) and s.get("key")
    }
    opp_zh_map = {
        str(o.get("key") or ""): clean_game_text(o.get("desc") or o.get("name") or "")
        for o in (zh_data.get("opportunity") or ())
        if isinstance(o, dict) and o.get("key")
    }
    opp_en_map = {
        str(o.get("key") or ""): clean_game_text(o.get("desc") or o.get("name") or "")
        for o in (en_data.get("opportunity") or ())
        if isinstance(o, dict) and o.get("key")
    }

    primary_key = canonical_mercenary_key(primary_raw) or str(primary_raw).strip()
    reinforce_key = canonical_mercenary_key(reinforce_raw) or str(reinforce_raw).strip()

    tree_entries = [
        n for n in (zh_data.get("skillTree") or en_data.get("skillTree") or ())
        if isinstance(n, dict) and canonical_mercenary_key(n.get("mercenary")) == primary_key
    ]
    by_section = {}
    for entry in tree_entries:
        sec = int(entry.get("section") or 0)
        by_section.setdefault(sec, []).append(entry)

    nodes = []
    node_lookup = {}
    for sec in sorted(by_section):
        row = sorted(by_section[sec], key=lambda item: (float(item.get("left") or 0.0), int(item.get("id") or 0)))
        for slot_idx, entry in enumerate(row):
            nkey = str(entry.get("key") or "")
            if not nkey:
                continue
            raw_x, raw_y = MERCENARY_CANONICAL_POS.get((sec, slot_idx), (0.0, 0.0))
            sx, sy = editor_to_screen(raw_x, raw_y)
            is_large = bool(entry.get("large", sec in (0, 1, 3)))
            n_zh = skill_zh_map.get(nkey) or nkey
            n_en = skill_en_map.get(nkey) or n_zh
            nodes.append((nkey, sx, sy, is_large, sec, slot_idx, n_zh, n_en))
            node_lookup[nkey] = (sec, slot_idx, is_large, sx, sy, n_zh, n_en)

    selected = []
    for skey, sval in spent_map.items():
        try:
            if int(sval) <= 0:
                continue
        except (TypeError, ValueError):
            if not sval:
                continue
        skey_str = str(skey)
        meta = node_lookup.get(skey_str)
        if meta is not None:
            sec, slot_idx, is_large, sx, sy, n_zh, n_en = meta
            if sec == 0:
                continue
            selected.append({
                "key": skey_str, "zh": n_zh, "en": n_en,
                "tier": sec, "slot": slot_idx, "large": is_large, "x": sx, "y": sy,
            })
        else:
            n_zh = skill_zh_map.get(skey_str) or skey_str
            n_en = skill_en_map.get(skey_str) or n_zh
            selected.append({
                "key": skey_str, "zh": n_zh, "en": n_en,
                "tier": 0, "slot": 0, "large": False, "x": 0.0, "y": 0.0,
            })

    # Reinforcement skill index follows the exact in-game 6-slot tray order:
    # [Tier-1 Core Left, Tier-1 Core Right, Tier-3 Iconic 1..4].
    reinf_tree = [
        n for n in (zh_data.get("skillTree") or en_data.get("skillTree") or ())
        if isinstance(n, dict) and canonical_mercenary_key(n.get("mercenary")) == reinforce_key
    ]
    t1_keys = [
        str(n.get("key") or "")
        for n in sorted((n for n in reinf_tree if int(n.get("section") or 0) == 1), key=lambda item: float(item.get("left") or 0.0))
        if n.get("key")
    ]
    t3_keys = [
        str(n.get("key") or "")
        for n in sorted((n for n in reinf_tree if int(n.get("section") or 0) == 3), key=lambda item: float(item.get("left") or 0.0))
        if n.get("key")
    ]
    reinf_active_keys = t1_keys + t3_keys
    if not reinf_active_keys:
        reinf_active_keys = [
            str(s.get("key") or "")
            for s in (zh_data.get("skills") or en_data.get("skills") or ())
            if isinstance(s, dict) and s.get("active") and canonical_mercenary_key(s.get("char")) == reinforce_key
        ]
    reinf_skill_idx = next(
        (i for i, k in enumerate(reinf_active_keys) if k.lower() == reinf_skill_key.lower()),
        -1,
    ) if reinf_skill_key else -1
    reinf_skill_zh = skill_zh_map.get(reinf_skill_key) or reinf_skill_key
    reinf_skill_en = skill_en_map.get(reinf_skill_key) or reinf_skill_zh

    opp_key, opp_def_zh, opp_def_en, opp_kind, opp_idx = canonical_opportunity(opp_raw)
    if opp_kind == "builtin":
        opp_zh = opp_def_zh or opp_zh_map.get(opp_key) or opp_key
        opp_en = opp_def_en or opp_en_map.get(opp_key) or opp_zh
    else:
        opp_zh = (player_skills_zh or {}).get(opp_raw) or opp_zh_map.get(opp_raw) or opp_def_zh
        opp_en = (player_skills_en or {}).get(opp_raw) or opp_en_map.get(opp_raw) or opp_def_en or opp_zh

    return normalize_mercenary_profile(
        primary=primary_key,
        primary_zh=merc_zh_map.get(primary_key, ""),
        primary_en=merc_en_map.get(primary_key, ""),
        nodes=nodes,
        selected=selected,
        reinforcement=reinforce_key,
        reinforcement_zh=merc_zh_map.get(reinforce_key, ""),
        reinforcement_en=merc_en_map.get(reinforce_key, ""),
        reinforcement_skill=reinf_skill_key,
        reinforcement_skill_zh=reinf_skill_zh,
        reinforcement_skill_en=reinf_skill_en,
        reinforcement_skill_index=reinf_skill_idx,
        opportunity=opp_key,
        opportunity_zh=opp_zh,
        opportunity_en=opp_en,
        opportunity_kind=opp_kind,
        opportunity_index=opp_idx,
    )


def _parse_d2core_warplans(raw_warplan, wp_static):
    if not isinstance(raw_warplan, dict) or not raw_warplan:
        return ()
    zh_groups = {
        str(g.get("key") or ""): g
        for g in ((wp_static or {}).get("zh") or ())
        if isinstance(g, dict) and g.get("key")
    }
    en_groups = {
        str(g.get("key") or ""): g
        for g in ((wp_static or {}).get("en") or ())
        if isinstance(g, dict) and g.get("key")
    }
    trees = []
    for raw_key, raw_spent in raw_warplan.items():
        if not isinstance(raw_spent, dict) or not raw_spent:
            continue
        canon_key = canonical_warplan_key(raw_key) or str(raw_key)
        zh_g = zh_groups.get(canon_key) or zh_groups.get(raw_key) or {}
        en_g = en_groups.get(canon_key) or en_groups.get(raw_key) or {}
        en_nodes_by_id = {
            str(n.get("id")): n for n in (en_g.get("nodes") or ()) if isinstance(n, dict) and n.get("id") is not None
        }
        nodes = []
        for n in (zh_g.get("nodes") or en_g.get("nodes") or ()):
            if not isinstance(n, dict) or n.get("id") is None:
                continue
            nid = str(n["id"])
            pos = n.get("pos") if isinstance(n.get("pos"), dict) else {}
            sx, sy = editor_to_screen(pos.get("x", 0.0), pos.get("y", 0.0))
            is_root = str(n.get("type") or "").lower() == "root" or bool(n.get("root"))
            max_rank = int(n.get("ranks") or 1)
            n_zh = str(n.get("name") or "")
            en_n = en_nodes_by_id.get(nid) or {}
            n_en = str(en_n.get("name") or n.get("engName") or n_zh)
            nodes.append((nid, sx, sy, is_root, max_rank, n_zh, n_en))
        targets = {}
        for nk, nv in raw_spent.items():
            try:
                rank = int(nv)
            except (TypeError, ValueError):
                continue
            if rank > 0:
                targets[str(nk)] = rank
        if not targets:
            continue
        trees.append(normalize_warplan_tree(
            key=canon_key,
            name_zh=str(zh_g.get("name") or ""),
            name_en=str(en_g.get("name") or zh_g.get("engName") or ""),
            max_points=zh_g.get("maxPoints") or en_g.get("maxPoints"),
            nodes=nodes,
            targets=targets,
        ))
    return sort_warplan_trees(trees)


def _format_sockets(sockets, socket_names, english=False):
    """Format item sockets into compact 1-line text (e.g. '巨型黄宝石×2' or '莫尼 + 夸')."""
    if not isinstance(sockets, (list, tuple)):
        return ""
    runes, gems = [], []
    for entry in sockets:
        if not isinstance(entry, dict):
            continue
        key = entry.get("key")
        if not key:
            continue
        label = socket_names.get(key) or key
        if str(entry.get("type") or "").lower() == "rune" or "rune" in str(key).lower():
            runes.append(label)
        else:
            gems.append(label)
    parts = []
    if runes:
        parts.append(" + ".join(runes))
    if gems:
        counts = {}
        for gem in gems:
            counts[gem] = counts.get(gem, 0) + 1
        mul = " x" if english else "×"
        parts.append((", " if english else "、").join(
            f"{gem}{mul}{n}" if n > 1 else gem for gem, n in counts.items()
        ))
    return " / ".join(parts)


def fetch_d2core(url):
    parsed = urlsplit(url)
    ids = parse_qs(parsed.query).get("bd", [])
    if (parsed.scheme != "https" or parsed.netloc.lower() not in {"d2core.com", "www.d2core.com"}
            or parsed.path.rstrip("/") != "/d4/planner" or len(ids) != 1
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", ids[0])):
        raise ValueError("Invalid D2Core planner URL")
    (env, app, key_id, key), versions = public_client(f"{SITE}/d4/planner?bd={ids[0]}")

    def encode(value):
        return base64.urlsafe_b64encode(value).rstrip(b"=")

    timestamp = int(time.time() * 1000)
    claims = {"data": {}, "timestamp": timestamp, "appAccessKeyId": int(key_id), "appSign": app}
    token = encode(b'{"alg":"HS256","typ":"JWT"}') + b"." + encode(json.dumps(claims).encode())
    signed = (token + b"." + encode(hmac.digest(key.encode(), token, "sha256"))).decode()
    body = json.dumps({
        "action": "functions.invokeFunction",
        "dataVersion": "2020-01-10",
        "env": env,
        "function_name": "function-planner-queryplan",
        "request_data": json.dumps({"bd": ids[0], "enableVariant": True}),
    }).encode()
    response = json.loads(read(f"https://tcb-api.tencentcloudapi.com/web?env={env}", body, {
        "Content-Type": "application/json;charset=UTF-8",
        "Origin": SITE,
        "X-TCB-App-Source": f"timestamp={timestamp};appAccessKeyId={key_id};appSign={app};sign={signed}",
    }))
    build = json.loads(response["data"]["response_data"])["data"]
    if not build.get("is_public") or not build.get("variants"):
        raise ValueError("D2Core build is not publicly available")
    version = versions[0 if build.get("d4DataChannel") == "ptr" else 1]
    nodes = ()
    if version:
        try:
            tree = json.loads(read(
                f"https://cloudstorage.d2core.com/data/d4/{version}/skilltree_zhCN.json?env=prod"
            ))
            positions = []
            for node in tree[build["char"]]["nodes"]:
                reward = node.get("reward") or {}
                if reward.get("id") is None:
                    continue
                key = str(reward["id"])
                if reward.get("mod") is not None:
                    key += f"_{reward['mod']}"
                anchor = reward.get("type") == 0 and reward.get("ranks", 0) > 1
                positions.append((key, node["pos"]["x"] * .1299629623,
                                  node["pos"]["y"] * .2437424455, anchor))
            nodes = tuple(positions)
        except (OSError, KeyError, ValueError, TypeError):
            logging.warning("Could not load D2Core skill tree data for %s", version, exc_info=True)
    profiles, items = [], {}
    board_layouts, board_layouts_en = {}, {}
    node_meta_zh, node_meta_en = {}, {}
    glyphs_zh, glyphs_en = {}, {}
    if version:
        try:
            paragon = json.loads(read(
                f"https://cloudstorage.d2core.com/data/d4/{version}/paragon_zhCN.json?env=prod"
            ))
            paragon_char = paragon[build["char"]]
            board_layouts = paragon_char["board"]
            node_meta_zh = paragon_char.get("node") or {}
            glyphs_zh = {
                k: v.get("name") or k
                for k, v in (paragon_char.get("glyph") or {}).items()
                if isinstance(v, dict)
            }
        except (OSError, KeyError, ValueError, TypeError):
            logging.warning("Could not load D2Core Paragon layout data", exc_info=True)
        try:
            paragon_en = json.loads(read(
                f"https://cloudstorage.d2core.com/data/d4/{version}/paragon_enUS.json?env=prod"
            ))
            paragon_char_en = paragon_en[build["char"]]
            board_layouts_en = paragon_char_en["board"]
            node_meta_en = paragon_char_en.get("node") or {}
            glyphs_en = {
                k: v.get("name") or k
                for k, v in (paragon_char_en.get("glyph") or {}).items()
                if isinstance(v, dict)
            }
        except (OSError, KeyError, ValueError, TypeError):
            logging.debug("Could not load D2Core English Paragon board names", exc_info=True)
    affixes_zh, affixes_prisms_zh = _load_affix_meta(version, "zhCN")
    affixes_en, affixes_prisms_en = _load_affix_meta(version, "enUS")
    sockets_zh_map = _load_socket_names(version, "zhCN")
    sockets_en_map = _load_socket_names(version, "enUS")
    talisman_zh_map = _load_talisman_names(version, "zhCN")
    talisman_en_map = _load_talisman_names(version, "enUS")
    merc_static = _load_mercenary_static(version)
    fallback_version = None
    if versions and len(versions) > 1:
        fallback_version = versions[1] if version == versions[0] else versions[0]
    wp_static = _load_warplan_static(version, fallback_version=fallback_version)
    player_skills_zh = {}
    player_skills_en = {}
    if version:
        for lang, target_map in (("zhCN", player_skills_zh), ("enUS", player_skills_en)):
            raw_sk = _load_d2core_json(version, f"skill_{lang}.json")
            entries = raw_sk.values() if isinstance(raw_sk, dict) else (raw_sk if isinstance(raw_sk, list) else ())
            for entry in entries:
                if isinstance(entry, dict) and entry.get("key") and entry.get("name"):
                    target_map[str(entry["key"])] = str(entry["name"]).strip()
    for index, variant in enumerate(build["variants"]):
        gear = {}
        for slot, item in (variant.get("gear") or {}).items():
            if not isinstance(item, dict):
                continue
            # D2Core may emit numeric keys for some legendary/unique slots.
            key = str(item.get("key") or "")
            key_l = key.lower()
            item_type_raw = str(item.get("type") or "").lower()
            is_mythic = bool(item.get("mythic")) or "mythic" in item_type_raw or "mythic" in key_l
            is_tracked = (
                "unique" in key_l
                or "unique" in item_type_raw
                or is_mythic
                or "legendary" in item_type_raw
                or key_l.startswith("affix_legendary")
            )
            mods = item.get("mods") or []
            mod_zh, mod_en = [], []
            details_zh, details_en = [], []
            for m in mods:
                if not isinstance(m, dict):
                    continue
                m_key = str(m.get("name") or "")
                tz = affixes_zh.get(m_key, "")
                te = affixes_en.get(m_key, "")
                kind = "temper" if (m_key.startswith("Tempered_") or bool(m.get("tempered"))) else "base"
                is_ga = bool(m.get("greater")) or m_key.endswith("_Greater")
                try:
                    mw_hits = max(0, int(m.get("critLevel") or 0))
                except (TypeError, ValueError):
                    mw_hits = 0
                prisms = () if kind == "temper" else (affixes_prisms_zh.get(m_key) or affixes_prisms_en.get(m_key) or ())
                if tz:
                    mod_zh.append(tz)
                    details_zh.append((tz, kind, is_ga, mw_hits, prisms))
                if te:
                    mod_en.append(te)
                    details_en.append((te, kind, is_ga, mw_hits, prisms))
            try:
                quality = max(0, int(item.get("quality") or 0))
            except (TypeError, ValueError):
                quality = 0
            transfigured_zh = str(item.get("transfiguredAspectName") or "").strip()
            raw_sockets = item.get("sockets") or []
            sock_zh = _format_sockets(raw_sockets, sockets_zh_map, english=False)
            sock_en = _format_sockets(raw_sockets, sockets_en_map, english=True)
            rarity = (
                "mythic" if is_mythic else
                "unique" if ("unique" in item_type_raw or "unique" in key_l) else
                item_type_raw
            )
            if is_tracked or item.get("name") or mod_zh or mod_en or sock_zh or sock_en:
                item_id = f"{index}:{slot}"
                gear[slot] = item_id
                items[item_id] = {
                    "id": key,
                    "name": item.get("name"),
                    "tracked": is_tracked,
                    "itemType": item.get("itemType") or "",
                    "rarity": rarity,
                    "affixes_zh": tuple(mod_zh),
                    "affixes_en": tuple(mod_en),
                    "affix_details_zh": tuple(details_zh),
                    "affix_details_en": tuple(details_en),
                    "quality": quality,
                    "transfigured_zh": transfigured_zh,
                    "sockets_zh": sock_zh,
                    "sockets_en": sock_en,
                }
        def _extract_board_specials(board):
            legend_zh, legend_en = [], []
            for entry in board.get("data") or ():
                parts = str(entry).split("_", 2)
                nid = parts[2] if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit() else str(entry)
                info = node_meta_zh.get(nid)
                is_legend = (
                    isinstance(info, dict) and info.get("rarity") == 4
                ) or "legendary" in nid.lower()
                if not is_legend:
                    continue
                zh_name = (info.get("name") if isinstance(info, dict) else None) or nid
                en_info = node_meta_en.get(nid)
                en_name = (en_info.get("name") if isinstance(en_info, dict) else None) or zh_name
                if zh_name not in legend_zh:
                    legend_zh.append(zh_name)
                if en_name not in legend_en:
                    legend_en.append(en_name)
            g_zh, g_en = [], []
            raw_glyphs = board.get("glyph") or {}
            if isinstance(raw_glyphs, dict):
                for _sock, gid in sorted(raw_glyphs.items()):
                    if not gid:
                        continue
                    zh_g = glyphs_zh.get(gid) or gid
                    en_g = glyphs_en.get(gid) or zh_g
                    if zh_g not in g_zh:
                        g_zh.append(zh_g)
                    if en_g not in g_en:
                        g_en.append(en_g)
            return tuple(legend_zh), tuple(legend_en), tuple(g_zh), tuple(g_en)

        boards = []
        for board_id, board in (variant.get("paragon") or {}).items():
            if board.get("deleted"):
                continue
            l_zh, l_en, g_zh, g_en = _extract_board_specials(board)
            boards.append({
                "id": board_id,
                "nodes": board.get("data") or [],
                "rotation": board.get("rotate"),
                "index": board.get("index"),
                "name_zh": (board_layouts.get(board_id) or {}).get("name") or board_id,
                "name_en": (board_layouts_en.get(board_id) or {}).get("name") or board_id,
                "legendary_zh": l_zh,
                "legendary_en": l_en,
                "glyphs_zh": g_zh,
                "glyphs_en": g_en,
            })
        boards.sort(key=lambda entry: (entry["index"] is None, entry["index"] or 0))
        for board in boards:
            layout = board_layouts.get(board["id"])
            if layout:
                board["screenBoard"] = prepare_board(board, layout["data"])
        raw_charms = list((variant.get("charms") or [])[:7])
        talismans_data = []
        for idx, charm in enumerate(raw_charms):
            if not isinstance(charm, dict) or not charm.get("key"):
                talismans_data.append({"slot": idx, "key": "", "zh": "", "en": "", "quality": ""})
                continue
            ckey = str(charm.get("key") or "")
            quality = "Mythic" if charm.get("mythic") else str(charm.get("itemQuality") or "")
            talismans_data.append({
                "slot": idx,
                "key": ckey,
                "zh": talisman_zh_map.get(ckey) or ckey,
                "en": talisman_en_map.get(ckey) or talisman_zh_map.get(ckey) or ckey,
                "quality": quality,
            })
        mercenary_data = _parse_d2core_mercenary(
            variant.get("mercenary"), merc_static, player_skills_zh, player_skills_en,
        )
        war_plans_data = _parse_d2core_warplans(variant.get("warplan"), wp_static)
        profiles.append({
            "name": variant.get("name"),
            "items": gear,
            "skillBar": [entry.get("key") for entry in variant.get("equipSkills") or [] if entry],
            "skillTree": {"steps": [{"data": variant.get("skill") or {}}]},
            "paragon": {"steps": [{"data": boards}]} if boards else {},
            "specialization": variant.get("expertise"),
            "talismans": [item.get("key") for item in variant.get("charms") or [] if item],
            "talismans_data": tuple(talismans_data),
            "mercenary": mercenary_data,
            "war_plans": war_plans_data,
            "screenNodes": nodes,
            "guide": extract_d2core_guide(build, variant),
        })
    return build.get("title") or ids[0], profiles, items
