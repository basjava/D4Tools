"""Hover item tooltip detection, native OCR parsing, and build affix scoring (F-06)."""
from concurrent.futures import ThreadPoolExecutor
import re

import cv2
import numpy as np

from aspects_data import ASPECTS, clean_aspect_search
from win_ocr import WinOcrEngine

_SLOT_KEYWORDS = (
    ("helm", ("头盔", "兜帽", "helm")),
    ("chest", ("胸甲", "法衣", "外衣", "板甲", "皮甲", "chest", "armor")),
    ("gloves", ("手套", "护手", "gloves")),
    ("legs", ("裤子", "护腿", "长裤", "pants", "legs")),
    ("boots", ("靴子", "战靴", "长靴", "鞋", "boots")),
    ("amulet", ("护符", "项链", "amulet")),
    ("ring", ("戒指", "指环", "ring")),
    ("offhand", ("法器", "聚能器", "副手", "盾牌", "图腾", "魔典", "focus", "offhand", "shield", "totem")),
    ("weapon", ("法杖", "长杖", "短杖", "魔杖", "单手剑", "双手剑", "匕首", "钉锤", "战锤", "剑", "斧", "锤", "弓", "弩", "镰刀", "长柄", "战刃",
                "staff", "wand", "sword", "axe", "mace", "bow", "crossbow", "scythe", "polearm", "glaive")),
)

_SYNONYM_GROUPS = (
    ("生命上限", "最大生命", "最大生命值", "maximum life", "max life"),
    ("冷却时间缩减", "冷却缩减", "cooldown reduction"),
    ("暴击几率", "爆击几率", "critical strike chance", "crit chance"),
    ("暴击伤害", "爆击伤害", "critical strike damage", "crit damage"),
    ("攻击速度", "攻速", "attack speed"),
    ("移动速度", "移速", "movement speed"),
    ("易伤伤害", "易伤伤害增倍", "vulnerable damage"),
    ("压制伤害", "压制伤害增倍", "overpower damage"),
    ("持续伤害", "持续性伤害", "持续性伤害增倍", "damage over time"),
    ("伤害", "全伤害", "全伤害增倍", "all damage"),
    ("主要资源上限", "最大法力", "最大怒气", "最大能量", "最大魂力", "maximum resource"),
    ("每秒回复", "法力回复", "每秒法力恢复", "资源回复", "resource per second", "mana per second", "mana regeneration"),
    ("护甲", "护甲值", "armor"),
    ("全抗性", "所有元素抗性", "resistance to all elements"),
    ("幸运一击", "lucky hit"),
)

_ASPECT_INDEX = tuple(
    (
        key,
        zh_name,
        en_name,
        clean_aspect_search(zh_name, english=False).lower(),
        clean_aspect_search(en_name, english=True).lower(),
    )
    for key, (_nid, zh_name, en_name, _cat) in ASPECTS.items()
)


def _strip_affix_numbers(line):
    text = re.sub(r"[+\-]?\s*\d+(?:[.,]\d+)?\s*%?", "", line)
    text = re.sub(r"\[[^\]]*\]", "", text)
    text = re.sub(r"^[\s•·\-*★✦✶❖]+", "", text)
    return re.sub(r"\s{2,}", " ", text).strip()


def _normalize_match_text(text):
    lowered = text.lower().strip()
    lowered = re.sub(r"[\s·•:：,，.。()（）\[\]\-+%]+", "", lowered)
    return lowered


def _clean_target_modifier(norm_text):
    return re.sub(r"^(?:点|x|×)+|(?:增倍|提高)$", "", norm_text)


def _affix_matches(parsed_affix, target_affix):
    p_norm = _normalize_match_text(parsed_affix)
    t_norm = _clean_target_modifier(_normalize_match_text(target_affix))
    if not p_norm or not t_norm or len(t_norm) < 2:
        return False
    if t_norm in p_norm or p_norm in t_norm:
        return True
    for group in _SYNONYM_GROUPS:
        g_norm = [_normalize_match_text(item) for item in group]
        if any(g in p_norm for g in g_norm) and any(g in t_norm for g in g_norm):
            return True
    return False


def find_tooltip_box(pixels, cursor_x, cursor_y):
    """Locate a Diablo IV tooltip card adjacent to (cursor_x, cursor_y), even over dark UI."""
    h, w = pixels.shape[:2]
    if not (0 <= cursor_x < w and 0 <= cursor_y < h):
        return None
    scale = h / 720.0
    min_w, max_w = round(165 * scale), round(440 * scale)
    min_h, max_h = round(90 * scale), round(650 * scale)
    pad_x = round(480 * scale)
    pad_y = round(540 * scale)

    x0 = max(0, cursor_x - pad_x)
    x1 = min(w, cursor_x + pad_x)
    y0 = max(0, cursor_y - pad_y)
    y1 = min(h, cursor_y + pad_y)
    roi = pixels[y0:y1, x0:x1, :3]
    if roi.size == 0:
        return None

    bright = roi.max(axis=2)
    # Use thin frame gradients to separate the tooltip card from dark bag/stash panels behind it.
    edge = cv2.absdiff(bright, cv2.erode(bright, np.ones((3, 3), np.uint8)))
    border_px = (edge >= 15).astype(np.uint8)
    v_bar = cv2.morphologyEx(border_px, cv2.MORPH_OPEN, np.ones((max(22, round(40 * scale)), 1), np.uint8))
    h_bar = cv2.morphologyEx(border_px, cv2.MORPH_OPEN, np.ones((1, max(32, round(55 * scale))), np.uint8))
    barrier = cv2.dilate((v_bar | h_bar), np.ones((3, 3), np.uint8))

    best = None
    best_dist = float("inf")
    for thresh in (62, 86):
        dark_mask = (bright < thresh).astype(np.uint8)
        dark_mask[barrier > 0] = 0
        k_w = max(5, round(9 * scale) | 1)
        k_h = max(5, round(7 * scale) | 1)
        closed = cv2.morphologyEx(dark_mask, cv2.MORPH_CLOSE, np.ones((k_h, k_w), np.uint8))
        closed[barrier > 0] = 0
        num, _labels, stats, _ = cv2.connectedComponentsWithStats(closed, connectivity=4)
        for idx in range(1, num):
            bx, by, bw, bh, area = (int(stats[idx, k]) for k in range(5))
            if not (min_w <= bw <= max_w and min_h <= bh <= max_h):
                continue
            if area < bw * bh * 0.52:
                continue
            gx, gy = x0 + bx, y0 + by
            if not (gy - round(95 * scale) <= cursor_y <= gy + bh + round(65 * scale)):
                continue
            horiz_gap = 0 if gx <= cursor_x <= gx + bw else min(abs(cursor_x - gx), abs(cursor_x - (gx + bw)))
            if horiz_gap > round(120 * scale):
                continue
            sub_bright = bright[by:by + bh, bx:bx + bw]
            text_ratio = float((sub_bright > 120).mean())
            dark_ratio = float((sub_bright < thresh + 12).mean())
            if not (0.010 <= text_ratio <= 0.45 and dark_ratio >= 0.40):
                continue
            if horiz_gap < best_dist:
                best_dist = horiz_gap
                best = (bx, by, bw, bh)
        if best is not None:
            break

    if best is None:
        return None
    bx, by, bw, bh = best
    max_head = round(88 * scale)
    min_head = round(24 * scale)
    search_top = max(0, by - max_head)
    if by - search_top >= min_head:
        inner_l = bx + min(10, bw // 8)
        inner_r = bx + bw - min(10, bw // 8)
        if inner_r > inner_l + 20:
            row_edges = h_bar[search_top:by - min_head + 1, inner_l:inner_r].mean(axis=1)
            hits = np.where(row_edges >= 0.40)[0]
            if len(hits):
                new_by = search_top + int(hits[0])
                bh += by - new_by
                by = new_by
    return x0 + bx, y0 + by, bw, bh


def parse_tooltip(lines):
    """Parse OCR lines from a Diablo IV item tooltip into structured attributes."""
    cleaned = [line.strip() for line in lines if line and line.strip()]
    joined = "\n".join(cleaned)
    lowered = joined.lower()

    item_power = None
    m_ip = re.search(r"(?:物品强度|item\s*power)\s*[:：]?\s*(\d{3,4})|(\d{3,4})\s*(?:物品强度|item\s*power)", joined, re.I)
    if m_ip:
        item_power = int(m_ip.group(1) or m_ip.group(2))

    rarity = "unknown"
    if "神话" in joined or "mythic" in lowered:
        rarity = "mythic"
    elif "独特" in joined or "暗金" in joined or "unique" in lowered:
        rarity = "unique"
    elif "传奇" in joined or "legendary" in lowered:
        rarity = "legendary"
    elif "稀有" in joined or "rare" in lowered:
        rarity = "rare"
    elif "符文" in joined or "rune" in lowered:
        rarity = "rune"

    ga_count = 0
    for line in cleaned:
        stars = sum(line.count(ch) for ch in ("★", "✦", "✶", "❖"))
        if stars:
            ga_count += stars
        elif line.startswith("*") or "太古" in line or "greater affix" in line.lower():
            ga_count += 1
    ga_count = min(4, ga_count)

    slot = None
    for canon, keywords in _SLOT_KEYWORDS:
        if any(kw in lowered for kw in keywords):
            slot = canon
            break

    affixes = []
    for line in cleaned:
        if any(skip in line.lower() for skip in ("物品强度", "item power", "需要等级", "requires level", "护甲", "每秒伤害", "每次攻击")):
            if "护甲" in line and not line.lstrip().startswith(("+", "★", "✦", "*")):
                continue
            if "护甲" not in line:
                continue
        stripped = _strip_affix_numbers(line)
        if len(stripped) >= 2:
            affixes.append(stripped)

    norm_all = _normalize_match_text(joined)
    matched_aspect = None
    for key, zh_name, en_name, zh_short, en_short in _ASPECT_INDEX:
        candidates = (
            _normalize_match_text(zh_name),
            _normalize_match_text(zh_short),
            _normalize_match_text(en_name),
            _normalize_match_text(en_short),
        )
        if any(len(c) >= 2 and c in norm_all for c in candidates):
            matched_aspect = (key, zh_name, en_name)
            break

    return {
        "lines": tuple(cleaned),
        "title": " ".join(cleaned[:2]),
        "item_power": item_power,
        "rarity": rarity,
        "ga_count": ga_count,
        "slot": slot,
        "affixes": tuple(affixes),
        "matched_aspect": matched_aspect,
    }


def evaluate_tooltip(parsed, build_info, custom_rules=None, english=False):
    """Score a parsed tooltip against build targets / custom rules and return a badge dict."""
    if not parsed or not parsed["lines"]:
        return None

    ga = parsed["ga_count"]
    ga_tag = f"★×{ga}" if ga else ""

    if parsed["rarity"] == "mythic":
        label = f"Mythic {ga_tag}".strip() if english else f"神话暗金 {ga_tag}".strip()
        return {"verdict": "keep", "color": "#ef76ff", "badge": label, "short": "神话"}

    aspect_hit = False
    unique_hit = False
    if build_info:
        norm_title = _normalize_match_text(parsed["title"])
        for u_name in build_info.get("uniques") or ():
            u_norm = _normalize_match_text(u_name)
            if len(u_norm) >= 2 and u_norm in norm_title:
                unique_hit = True
                break
        if parsed["matched_aspect"]:
            a_key, a_zh, a_en = parsed["matched_aspect"]
            if (
                a_key.lower() in (build_info.get("keys") or set())
                or a_zh.lower() in (build_info.get("names") or set())
                or a_en.lower() in (build_info.get("names") or set())
            ):
                aspect_hit = True

    if unique_hit:
        label = f"✓ Build Unique {ga_tag}".strip() if english else f"✓ 构筑暗金 {ga_tag}".strip()
        return {"verdict": "keep", "color": "#ffd24d", "badge": label, "short": "暗金✓"}

    targets = ()
    if build_info:
        slot_map = build_info.get("slot_affixes_en" if english else "slot_affixes_zh") or {}
        if not slot_map:
            slot_map = build_info.get("slot_affixes_zh") or build_info.get("slot_affixes_en") or {}
        if parsed["slot"] and parsed["slot"] in slot_map:
            targets = slot_map[parsed["slot"]]
        elif slot_map:
            merged = []
            for items in slot_map.values():
                for item in items:
                    if item not in merged:
                        merged.append(item)
            targets = tuple(merged)

    if custom_rules:
        targets = tuple(dict.fromkeys((*targets, *custom_rules)))

    matched = 0
    for target in targets:
        if any(_affix_matches(aff, target) for aff in parsed["affixes"]):
            matched += 1

    total = min(3, len(targets)) if targets else 0
    if total:
        shown_hits = min(matched, total)
        ratio = shown_hits / total
        score_txt = f"{shown_hits}/{total}"
        if ratio >= 0.66 or (aspect_hit and shown_hits >= 1) or ga >= 2:
            verdict, color = "keep", "#76e86b"
        elif shown_hits >= 1 or aspect_hit or ga >= 1:
            verdict, color = "maybe", "#ffd24d"
        else:
            verdict, color = "junk", "#ff8a7a"
        parts = [p for p in (ga_tag, score_txt) if p]
        if aspect_hit:
            parts.append("Build Aspect" if english else "构筑威能")
        elif verdict == "junk":
            parts.append("Salvage" if english else "可分解")
        elif verdict == "keep":
            parts.append("Keep" if english else "推荐保留")
        return {
            "verdict": verdict,
            "color": color,
            "badge": " · ".join(parts),
            "short": score_txt if not aspect_hit else f"{score_txt}★",
        }

    if aspect_hit:
        label = f"★ Build Aspect {ga_tag}".strip() if english else f"★ 构筑威能 {ga_tag}".strip()
        return {"verdict": "keep", "color": "#76e86b", "badge": label, "short": "威能✓"}
    if ga >= 1:
        label = f"Greater Affix ×{ga}" if english else f"太古词缀 ★×{ga}"
        return {"verdict": "maybe", "color": "#ffd24d", "badge": label, "short": f"★×{ga}"}
    if parsed["item_power"] is not None:
        return {
            "verdict": "maybe",
            "color": "#d8cfc4",
            "badge": f"IP {parsed['item_power']}" if english else f"装等 {parsed['item_power']}",
            "short": str(parsed["item_power"]),
        }
    if parsed["rarity"] != "unknown" or len(parsed["affixes"]) >= 2:
        rarity_names = (
            {"unique": "Unique", "legendary": "Legendary", "rare": "Rare", "rune": "Rune"}
            if english
            else {"unique": "独特暗金", "legendary": "传奇", "rare": "稀有", "rune": "符文"}
        )
        r_lbl = rarity_names.get(parsed["rarity"], "Item" if english else "装备")
        n_aff = len(parsed["affixes"])
        suffix = f" · {n_aff} aff" if english else f" · {n_aff}条词缀"
        return {
            "verdict": "maybe",
            "color": "#d8cfc4",
            "badge": f"{r_lbl}{suffix if n_aff else ''}",
            "short": r_lbl[:2],
        }
    return None


class TooltipInspector:
    """Asynchronous, hash-cached hover tooltip evaluator."""

    def __init__(self, ocr_engine=None):
        self._ocr = ocr_engine or WinOcrEngine()
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tooltip-ocr")
        self._pending = None
        self._last_hash = None
        self._last_result = None
        self._last_box = None
        self._last_cursor = None
        self._still_since = 0.0
        self._next_box_scan = 0.0

    def close(self):
        self._executor.shutdown(wait=False, cancel_futures=True)
        self._ocr.close()

    def reset(self):
        self._last_hash = None
        self._last_result = None
        self._last_box = None
        self._next_box_scan = 0.0

    def force_rescan(self):
        """Invalidate cache so the next update() re-OCR's the current tooltip."""
        self._last_hash = None
        self._last_result = None
        self._next_box_scan = 0.0
        self._still_since = 0.0

    @staticmethod
    def _box_hash(crop):
        small = cv2.resize(cv2.cvtColor(crop, cv2.COLOR_BGRA2GRAY), (12, 12), interpolation=cv2.INTER_AREA)
        return bytes((small // 8).astype(np.uint8).ravel())

    def _box_still_valid(self, pixels, box):
        gx, gy, bw, bh = box
        h, w = pixels.shape[:2]
        if gx < 0 or gy < 0 or gx + bw > w or gy + bh > h or bw < 8 or bh < 8:
            return False
        crop = pixels[gy:gy + bh, gx:gx + bw, :3]
        # Sticky cards stay dark; a bright flash usually means the tooltip closed.
        return float(crop.max(axis=2).mean()) < 92

    def _run_ocr(self, crop, box_hash, build_info, custom_rules, english):
        lines = self._ocr.recognize_lines(crop)
        parsed = parse_tooltip(lines)
        return box_hash, evaluate_tooltip(parsed, build_info, custom_rules, english)

    def update(self, pixels, cursor_xy, now, build_info, custom_rules=None, english=False):
        """Return (box, evaluation, cursor_xy) for a hovered tooltip, or None."""
        if cursor_xy is None:
            self.reset()
            return None
        cx, cy = cursor_xy
        moved = (
            self._last_cursor is None
            or abs(cx - self._last_cursor[0]) > 4
            or abs(cy - self._last_cursor[1]) > 4
        )
        if moved:
            self._last_cursor = (cx, cy)
            self._still_since = now
            self._next_box_scan = now

        if self._pending is not None and self._pending.done():
            res_hash, verdict = self._pending.result()
            self._pending = None
            self._last_hash = res_hash
            self._last_result = verdict

        box = self._last_box
        need_scan = moved or now >= self._next_box_scan or box is None
        if need_scan:
            box = find_tooltip_box(pixels, cx, cy)
            self._next_box_scan = now + (0.045 if box is None else 0.08)
        elif box is not None and not self._box_still_valid(pixels, box):
            box = find_tooltip_box(pixels, cx, cy)
            self._next_box_scan = now + (0.045 if box is None else 0.08)

        if box is None:
            self._last_box = None
            self._last_hash = None
            self._last_result = None
            return None

        gx, gy, bw, bh = box
        crop = pixels[gy:gy + bh, gx:gx + bw]
        box_hash = (self._box_hash(crop), bool(build_info), bool(english))
        self._last_box = box

        if box_hash == self._last_hash:
            if self._last_result is not None:
                return box, self._last_result, (cx, cy)
            return None

        if self._pending is None and now - self._still_since >= 0.08:
            self._pending = self._executor.submit(
                self._run_ocr, crop.copy(), box_hash, build_info, custom_rules, english
            )
        return None
