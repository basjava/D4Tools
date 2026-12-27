"""In-place Mercenary right-sidebar highlight positioning, visual detection, and local snapping."""
from copy import deepcopy
import json
import logging
import os
from pathlib import Path

import cv2
import numpy as np

from mercenary_warplan_data import (
    MERCENARY_CANONICAL_POS,
    MERCENARY_SPECS,
    canonical_mercenary_key,
    editor_to_screen,
    format_mercenary_lines,
    norm_token,
)
from res_scale import overlay_px

MERCENARY_COLOR = "#6ef0c8"
MERCENARY_SWITCH_COLOR = "#ffb84d"
MERCENARY_REINF_COLOR = "#78d8ff"

_SNAP_KERNEL_H = np.ones((3, 1), np.uint8)
_SNAP_KERNEL_V = np.ones((1, 3), np.uint8)

# Calibrated aspect-ratio-invariant right-sidebar layout table for Diablo IV's Mercenaries panel
# (Shift+M, 3rd top-nav icon). All horizontal positions are measured leftward from the right edge
# of the game viewport in units of screen height:
#   px = width - rx_h * height
# Vertical positions and dimensions are fractions of screen height:
#   py = y_h * height,  w = w_h * height,  h = h_h * height
# Verified against real in-game screenshots across all 4 mercenaries (Overview, Skills, Reinforcement).
DEFAULT_MERCENARY_LAYOUT = {
    "calibrated": True,
    "tree_bounds_r": (0.610, 0.260, 0.045, 0.835),
    "tree_transform": {
        "origin_from_r_h": 0.3235,
        "origin_y_h": 0.5228,
        "scale_x_h": 0.000669,
        "scale_y_h": 0.000669,
        "large_r_h": 0.0268,
        "small_r_h": 0.0242,
        "root_r_h": 0.0315,
    },
    # Exact measured centers (rx_h, y_h, r_h) for all 19 Mercenary skill-tree nodes
    # (identical geometry across Raheir, Varyana, Aldkin, and Subo).
    "node_anchors": {
        "0_0": (0.3235, 0.3174, 0.0315),
        "1_0": (0.4329, 0.4135, 0.0268),
        "1_1": (0.2157, 0.4135, 0.0268),
        "2_0": (0.4868, 0.4893, 0.0242),
        "2_1": (0.3779, 0.4898, 0.0242),
        "2_2": (0.2691, 0.4903, 0.0242),
        "2_3": (0.1600, 0.4888, 0.0242),
        "3_0": (0.4868, 0.6200, 0.0268),
        "3_1": (0.3779, 0.6392, 0.0268),
        "3_2": (0.2691, 0.6392, 0.0268),
        "3_3": (0.1600, 0.6200, 0.0268),
        "4_0": (0.5410, 0.6941, 0.0242),
        "4_1": (0.4868, 0.7398, 0.0242),
        "4_2": (0.4321, 0.7631, 0.0242),
        "4_3": (0.3779, 0.7751, 0.0242),
        "4_4": (0.2691, 0.7760, 0.0242),
        "4_5": (0.2144, 0.7626, 0.0242),
        "4_6": (0.1603, 0.7403, 0.0242),
        "4_7": (0.1056, 0.6948, 0.0242),
    },
    # Optional per-node calibration overrides (same format as node_anchors).
    "node_overrides": {},
    # Mercenary Overview page: 2 stacked cards (Hired Mercenary top, Reinforcement bottom).
    "overview_cards": {
        "primary": (0.3235, 0.382, 0.515, 0.215),
        "reinforcement": (0.3235, 0.725, 0.515, 0.215),
    },
    # Reinforcement sub-panel: top skill square, bottom trigger opportunity square,
    # and bottom 6-icon skill selector tray ([Tier1_0, Tier1_1, Tier3_0..3]).
    "reinforcement": {
        "skill_slot": (0.3235, 0.400, 0.072, 0.072),
        "opportunity_slot": (0.3235, 0.518, 0.072, 0.072),
        "skill_tray_slots": (
            (0.5448, 0.7040, 0.064, 0.064),
            (0.4604, 0.7040, 0.064, 0.064),
            (0.3769, 0.7040, 0.064, 0.064),
            (0.2935, 0.7040, 0.064, 0.064),
            (0.2128, 0.7040, 0.064, 0.064),
            (0.1261, 0.7040, 0.064, 0.064),
        ),
    },
    "card_anchor_from_r_h": 0.648,
    "card_top_h": 0.115,
    "snap_radius_h": 0.008,
}

_calibration_cache = {"path": None, "mtime": None, "layout": None}


def default_calibration_path():
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "D4HelltideOverlay"
    return base / "highlight-calibration.json"


def _deep_merge(base, override):
    out = deepcopy(base)
    if not isinstance(override, dict):
        return out
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = deepcopy(val)
    return out


def load_mercenary_layout(calibration_path=None):
    """Return merged Mercenary layout table (default + optional JSON calibration override)."""
    path = Path(calibration_path) if calibration_path is not None else default_calibration_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return deepcopy(DEFAULT_MERCENARY_LAYOUT)
    if (
        _calibration_cache["path"] == path
        and _calibration_cache["mtime"] == mtime
        and _calibration_cache["layout"] is not None
    ):
        return _calibration_cache["layout"]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        section = raw.get("mercenary") if isinstance(raw, dict) else None
        merged = _deep_merge(DEFAULT_MERCENARY_LAYOUT, section) if isinstance(section, dict) else deepcopy(DEFAULT_MERCENARY_LAYOUT)
    except (OSError, ValueError, TypeError):
        logging.debug("Could not load mercenary layout calibration from %s", path, exc_info=True)
        merged = deepcopy(DEFAULT_MERCENARY_LAYOUT)
    _calibration_cache.update(path=path, mtime=mtime, layout=merged)
    return merged


def _red_fraction_box(frame, rx0_h, y0_h, rx1_h, y1_h):
    h, w = frame.shape[:2]
    px0 = max(0, min(w, round(w - rx0_h * h)))
    px1 = max(px0 + 1, min(w, round(w - rx1_h * h)))
    py0 = max(0, min(h, round(y0_h * h)))
    py1 = max(py0 + 1, min(h, round(y1_h * h)))
    patch = frame[py0:py1, px0:px1]
    if not patch.size:
        return 0.0
    if patch.shape[0] * patch.shape[1] > 2400:
        patch = patch[::2, ::2]
    b, g, r = (patch[:, :, i].astype(np.int16) for i in range(3))
    return float(np.mean((r > 55) & (r > g * 1.65) & (r > b * 1.65)))


def detect_mercenary_sidebar_visual(frame):
    """Fast visual check (~0.1ms): True when the right-sidebar 3rd nav icon (Mercenaries) is active red."""
    if frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 120 or frame.shape[1] < 160:
        return False
    merc_nav = _red_fraction_box(frame, 0.100, 0.008, 0.060, 0.045)
    if merc_nav < 0.20:
        return False
    # Exclude Character (1st), Abilities (2nd), and Activities/War Plans (4th) nav icons.
    char_nav = _red_fraction_box(frame, 0.215, 0.008, 0.170, 0.045)
    abil_nav = _red_fraction_box(frame, 0.155, 0.008, 0.112, 0.045)
    act_nav = _red_fraction_box(frame, 0.050, 0.008, 0.014, 0.045)
    if max(char_nav, abil_nav, act_nav) >= 0.14:
        return False
    # Confirm Mercenary crimson header banner on top-left of sidebar (around from_R 0.62..0.52).
    hdr_red = _red_fraction_box(frame, 0.625, 0.010, 0.520, 0.042)
    return hdr_red >= 0.18


def mercenary_subpanel_open_visual(frame):
    """True when an inner Mercenary sub-panel (Skills or Reinforcement) is open over Overview."""
    if frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 120 or frame.shape[1] < 160:
        return False
    # Inner sub-panels show a centered crimson '关闭' / 'Close' button at y/H = 0.857..0.890
    # and an active crimson '技能' / '援兵' tab at y/H = 0.156..0.199.
    close_btn = _red_fraction_box(frame, 0.375, 0.858, 0.270, 0.888)
    sub_tab = _red_fraction_box(frame, 0.398, 0.158, 0.338, 0.196)
    return close_btn >= 0.35 or sub_tab >= 0.35


def _right_rect_px(width, height, rect_rh):
    rx_h, y_h, w_h, h_h = rect_rh
    cx = width - float(rx_h) * height
    cy = float(y_h) * height
    rw = max(12.0, float(w_h) * height)
    rh = max(12.0, float(h_h) * height)
    return cx - rw * 0.5, cy - rh * 0.5, rw, rh


def project_mercenary_node(width, height, node_entry, layout=None):
    """Project a mercenary node dict/tuple to right-sidebar screen ``(cx, cy, radius)``."""
    cfg = layout or DEFAULT_MERCENARY_LAYOUT
    if isinstance(node_entry, dict):
        tier = int(node_entry.get("tier") or 0)
        slot = int(node_entry.get("slot") or 0)
        is_large = bool(node_entry.get("large", tier in (0, 1, 3)))
        sx = float(node_entry.get("x") or 0.0)
        sy = float(node_entry.get("y") or 0.0)
    else:
        sx = float(node_entry[1])
        sy = float(node_entry[2])
        is_large = bool(node_entry[3])
        tier = int(node_entry[4])
        slot = int(node_entry[5])

    key = f"{tier}_{slot}"
    for table_name in ("node_overrides", "node_anchors"):
        table = cfg.get(table_name) or {}
        if key in table and len(table[key]) >= 3:
            rx_h, y_h, r_h = table[key][:3]
            return (
                width - float(rx_h) * height,
                float(y_h) * height,
                max(8.0, float(r_h) * height),
            )

    if sx == 0.0 and sy == 0.0 and (tier, slot) in MERCENARY_CANONICAL_POS:
        sx, sy = editor_to_screen(*MERCENARY_CANONICAL_POS[(tier, slot)])

    tf = cfg.get("tree_transform") or DEFAULT_MERCENARY_LAYOUT["tree_transform"]
    cx = width - (float(tf["origin_from_r_h"]) - sx * float(tf["scale_x_h"])) * height
    cy = (float(tf["origin_y_h"]) + sy * float(tf["scale_y_h"])) * height
    r_key = "root_r_h" if tier == 0 else ("large_r_h" if is_large else "small_r_h")
    radius = max(8.0, float(tf.get(r_key, 0.025)) * height)
    return cx, cy, radius


def detect_mercenary_context(ocr_page, ocr_texts=None):
    """Return ``(subtab, active_mercenary_key)`` when a Mercenary panel is active, else ``(None, '')``."""
    valid_pages = (
        "sidebar_mercenary_overview",
        "sidebar_mercenary_skills",
        "sidebar_mercenary_reinforcement",
        "mercenary",
        "mercenary_skills",
        "mercenary_reinforcement",
    )
    if ocr_page not in valid_pages:
        return None, ""
    texts = ocr_texts or {}
    sub_text = norm_token(str(texts.get("sb_sub") or "") + " " + str(texts.get("sb_bag") or ""))
    hdr_text = norm_token(" ".join(
        str(texts.get(k) or "") for k in ("sb_hdr", "sb_sub", "fs_title", "fs_top", "fs_left")
    ))

    if ocr_page in ("sidebar_mercenary_reinforcement", "mercenary_reinforcement") or any(
        kw in sub_text for kw in ("援兵", "援军", "後援", "reinforcement", "选择一项技能", "选择时机", "selectopportunity")
    ):
        subtab = "reinforcement"
    elif ocr_page == "sidebar_mercenary_overview":
        subtab = "overview"
    else:
        subtab = "skills"

    active_merc = ""
    # On Overview both hired & reinforcement names appear, so only identify active_merc on sub-panels.
    if subtab != "overview":
        for spec in MERCENARY_SPECS:
            for alias in (spec["zh"], spec["en"], spec["role_zh"], spec["role_en"], *spec["aliases"]):
                na = norm_token(alias)
                if na and len(na) >= 2 and na in hdr_text:
                    active_merc = spec["key"]
                    break
            if active_merc:
                break
    return subtab, active_merc


def _snap_single_node(gray, cx, cy, radius, is_large, search_r):
    """Snap one projected mercenary node center to local icon borders or contrast peak."""
    if gray is None or search_r < 2:
        return cx, cy, False
    h, w = gray.shape[:2]
    half = max(6, min(40, round(radius)))
    pad = half + search_r + 3
    ix, iy = round(cx), round(cy)
    x0, x1 = max(0, ix - pad), min(w, ix + pad + 1)
    y0, y1 = max(0, iy - pad), min(h, iy + pad + 1)
    if x1 - x0 < 2 * half + 5 or y1 - y0 < 2 * half + 5:
        return cx, cy, False
    patch = gray[y0:y1, x0:x1]
    ph, pw = patch.shape
    if is_large:
        gx = np.abs(cv2.Sobel(patch, cv2.CV_32F, 1, 0))
        gy = np.abs(cv2.Sobel(patch, cv2.CV_32F, 0, 1))
        length = max(3, 2 * half - 4)
        horiz = cv2.dilate(cv2.blur(gy, (length, 1)), _SNAP_KERNEL_H)
        vert = cv2.dilate(cv2.blur(gx, (1, length)), _SNAP_KERNEL_V)
        iy0, iy1, ix0, ix1 = half, ph - half, half, pw - half
        score = np.minimum.reduce([
            horiz[iy0 - half:iy1 - half, ix0:ix1],
            horiz[iy0 + half:iy1 + half, ix0:ix1],
            vert[iy0:iy1, ix0 - half:ix1 - half],
            vert[iy0:iy1, ix0 + half:ix1 + half],
        ])
        _, val, _, (mx, my) = cv2.minMaxLoc(score)
        if val < 42.0:
            return cx, cy, False
        peak_x = float(x0 + ix0 + mx)
        peak_y = float(y0 + iy0 + my)
    else:
        patch_f = patch.astype(np.float32)
        bg = cv2.GaussianBlur(patch_f, (0, 0), max(2.5, half * 0.9))
        fg = cv2.GaussianBlur(np.maximum(0.0, patch_f - bg), (0, 0), max(1.2, half * 0.4))
        iy0, iy1, ix0, ix1 = half, ph - half, half, pw - half
        sub = fg[iy0:iy1, ix0:ix1]
        if sub.size == 0:
            return cx, cy, False
        _, val, _, (mx, my) = cv2.minMaxLoc(sub)
        med = float(np.median(sub))
        if val < max(12.0, med + 6.0):
            return cx, cy, False
        peak_x = float(x0 + ix0 + mx)
        peak_y = float(y0 + iy0 + my)

    if abs(peak_x - cx) <= search_r and abs(peak_y - cy) <= search_r:
        return peak_x, peak_y, True
    return cx, cy, False


def _overlaps_box(x0, y0, x1, y1, box):
    if not box:
        return False
    bx, by, bw, bh = box
    return not (x1 < bx - 6 or x0 > bx + bw + 6 or y1 < by - 6 or y0 > by + bh + 6)


def mercenary_markers(
    width,
    height,
    mercenary,
    subtab="skills",
    active_mercenary="",
    gray=None,
    layout=None,
    english=False,
    tooltip_box=None,
):
    """Build in-place right-sidebar overlay markers for Mercenary Overview, Skills, or Reinforcement."""
    if not isinstance(mercenary, dict):
        return []
    cfg = layout or load_mercenary_layout()
    markers = []
    primary_key = canonical_mercenary_key(mercenary.get("primary")) or str(mercenary.get("primary") or "")
    primary_name = (mercenary.get("primary_en") if english else mercenary.get("primary_zh")) or primary_key
    reinf_key = canonical_mercenary_key(mercenary.get("reinforcement")) or str(mercenary.get("reinforcement") or "")
    reinf_name = (mercenary.get("reinforcement_en") if english else mercenary.get("reinforcement_zh")) or reinf_key
    card_font = overlay_px(height, 10.5, floor=10)
    card_x = max(120, round(width - float(cfg.get("card_anchor_from_r_h", 0.648)) * height))
    card_y = round(float(cfg.get("card_top_h", 0.115)) * height)
    search_r = max(3, round(float(cfg.get("snap_radius_h", 0.008)) * height))

    if subtab == "overview":
        ov_cards = cfg.get("overview_cards") or {}
        if primary_name and "primary" in ov_cards:
            rx, ry, rw, rh = _right_rect_px(width, height, ov_cards["primary"])
            if not _overlaps_box(rx, ry, rx + rw, ry + rh, tooltip_box):
                lbl = f"Primary: {primary_name}" if english else f"推荐主雇佣兵：{primary_name}"
                markers.append((rx, ry, card_font, ("mercenary_slot", rw, rh, "active", lbl)))
        if reinf_name and "reinforcement" in ov_cards:
            rx, ry, rw, rh = _right_rect_px(width, height, ov_cards["reinforcement"])
            if not _overlaps_box(rx, ry, rx + rw, ry + rh, tooltip_box):
                skill_lbl = (mercenary.get("reinforcement_skill_en") if english else mercenary.get("reinforcement_skill_zh")) or ""
                detail = f"{reinf_name} · {skill_lbl}" if skill_lbl else reinf_name
                lbl = f"Reinforcement: {detail}" if english else f"推荐援兵：{detail}"
                markers.append((rx, ry, card_font, ("mercenary_slot", rw, rh, "reinforce", lbl)))
        lines = format_mercenary_lines(mercenary, english=english)
        if lines:
            title = "Mercenary Build" if english else "构筑雇佣兵目标"
            markers.append((card_x, card_y, card_font, ("mercenary_card", title, lines)))
        return markers

    if subtab == "reinforcement":
        rcfg = cfg.get("reinforcement") or {}
        mismatch = bool(active_mercenary and reinf_key and active_mercenary != reinf_key)
        skill_label = (mercenary.get("reinforcement_skill_en") if english else mercenary.get("reinforcement_skill_zh")) or ""
        opp_label = (mercenary.get("opportunity_en") if english else mercenary.get("opportunity_zh")) or ""
        if not mismatch:
            if "skill_slot" in rcfg:
                rx, ry, rw, rh = _right_rect_px(width, height, rcfg["skill_slot"])
                if not _overlaps_box(rx, ry, rx + rw, ry + rh, tooltip_box):
                    markers.append((rx, ry, card_font, ("mercenary_slot", rw, rh, "reinforce", skill_label)))
            if "opportunity_slot" in rcfg and opp_label:
                rx, ry, rw, rh = _right_rect_px(width, height, rcfg["opportunity_slot"])
                if not _overlaps_box(rx, ry, rx + rw, ry + rh, tooltip_box):
                    trig_lbl = f"Trigger: {opp_label}" if english else f"时机：{opp_label}"
                    markers.append((rx, ry, card_font, ("mercenary_slot", rw, rh, "opportunity", trig_lbl)))
            tray_slots = rcfg.get("skill_tray_slots") or ()
            s_idx = int(mercenary.get("reinforcement_skill_index") if mercenary.get("reinforcement_skill_index") is not None else -1)
            if 0 <= s_idx < len(tray_slots):
                rx, ry, rw, rh = _right_rect_px(width, height, tray_slots[s_idx])
                cx, cy, rad = rx + rw * 0.5, ry + rh * 0.5, rw * 0.5
                sx, sy, ok = _snap_single_node(gray, cx, cy, rad, True, search_r)
                if ok:
                    rx, ry = sx - rw * 0.5, sy - rh * 0.5
                if not _overlaps_box(rx, ry, rx + rw, ry + rh, tooltip_box):
                    markers.append((rx, ry, card_font, ("mercenary_slot", rw, rh, "skill", skill_label)))

        lines = list(format_mercenary_lines(mercenary, english=english))
        if mismatch and reinf_name:
            prompt = f"Switch reinforcement to: {reinf_name}" if english else f"当前查看非目标援兵，请切换到：{reinf_name}"
            lines.insert(0, prompt)
        if lines:
            title = "Reinforcement" if english else "援兵目标"
            markers.append((card_x, card_y, card_font, ("mercenary_card", title, tuple(lines))))
        return markers

    # Primary mercenary skill tree view (fixed 19-node right-sidebar tree).
    mismatch = bool(active_mercenary and primary_key and active_mercenary != primary_key)
    if not mismatch:
        selected = mercenary.get("selected") or ()
        projected = []
        for entry in selected:
            if not isinstance(entry, dict):
                continue
            tier = int(entry.get("tier") or 0)
            if tier <= 0 and float(entry.get("x") or 0.0) == 0.0 and float(entry.get("y") or 0.0) == 0.0:
                continue
            cx, cy, rad = project_mercenary_node(width, height, entry, cfg)
            is_large = bool(entry.get("large", tier in (0, 1, 3)))
            label = (entry.get("en") if english else entry.get("zh")) or entry.get("key") or ""
            projected.append((cx, cy, rad, tier, is_large, label))

        snapped_deltas = []
        snapped_pts = []
        for cx, cy, rad, tier, is_large, label in projected:
            sx, sy, ok = _snap_single_node(gray, cx, cy, rad, is_large, search_r)
            if ok:
                snapped_deltas.append((sx - cx, sy - cy))
            snapped_pts.append((sx, sy, ok, cx, cy, rad, tier, is_large, label))

        med_dx = med_dy = 0.0
        if len(snapped_deltas) >= 2:
            arr = np.asarray(snapped_deltas, dtype=np.float32)
            med_dx, med_dy = float(np.median(arr[:, 0])), float(np.median(arr[:, 1]))

        for sx, sy, ok, cx, cy, rad, tier, is_large, label in snapped_pts:
            fx = sx if ok else (cx + med_dx)
            fy = sy if ok else (cy + med_dy)
            if not (rad < fx < width - rad and rad < fy < height - rad):
                continue
            if _overlaps_box(fx - rad, fy - rad, fx + rad, fy + rad, tooltip_box):
                continue
            markers.append((fx, fy, rad, ("mercenary_node", tier, is_large, label)))

    lines = list(format_mercenary_lines(mercenary, english=english))
    if mismatch and primary_name:
        prompt = f"Switch mercenary to: {primary_name}" if english else f"当前查看非目标主雇佣兵，请切换到：{primary_name}"
        lines.insert(0, prompt)
    if lines:
        title = "Mercenary" if english else "雇佣兵目标"
        markers.append((card_x, card_y, card_font, ("mercenary_card", title, tuple(lines))))
    return markers


class MercenaryTracking:
    """Stateful Mercenary highlight coordinator supporting Overview, Skill Tree, and Reinforcement."""

    def __init__(self, calibration_path=None):
        self._calibration_path = calibration_path
        self.reset()

    def reset(self):
        self.last_subtab = None
        self.last_active_merc = ""

    def update(self, width, height, mercenary, ocr_page, ocr_texts=None, gray=None, english=False, tooltip_box=None):
        subtab, active_merc = detect_mercenary_context(ocr_page, ocr_texts)
        if subtab is None:
            return []
        if subtab != self.last_subtab:
            self.last_active_merc = ""
        self.last_subtab = subtab
        if active_merc:
            self.last_active_merc = active_merc
        layout = load_mercenary_layout(self._calibration_path)
        return mercenary_markers(
            width,
            height,
            mercenary,
            subtab=subtab,
            active_mercenary=active_merc or self.last_active_merc,
            gray=gray,
            layout=layout,
            english=english,
            tooltip_box=tooltip_box,
        )
