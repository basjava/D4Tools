"""In-place War Plans right-sidebar tab detection, node projection, and visual snapping."""
from copy import deepcopy
import json
import logging
import os
from pathlib import Path

import cv2
import numpy as np

from mercenary_warplan_data import (
    WARPLAN_TREE_SPECS,
    canonical_warplan_key,
    format_warplan_lines,
    norm_token,
)
from res_scale import overlay_px
from skill_highlight import _subpixel_peak

WARPLAN_COLOR = "#85d6a5"  # Matches paragon_highlight.PARAGON_COLOR
WARPLAN_ACTIVE_COLOR = "#6ef0c8"

# Calibrated aspect-ratio-invariant right-sidebar layout table for Diablo IV's War Plans / Activities
# panel (Shift+A, 4th top-nav icon). All horizontal coordinates are measured leftward from the right
# edge of the game viewport in units of screen height:
#   px = width - rx_h * height
# Vertical coordinates and sizes are fractions of screen height:
#   py = y_h * height
# Verified against real in-game screenshots of all 9 War Plans tabs (median node error 2–4 px at 4K).
DEFAULT_WARPLAN_LAYOUT = {
    "calibrated": True,
    # Tree canvas bounds inside the right sidebar: (rx_left_h, y0_h, rx_right_h, y1_h).
    "tree_viewport_r": (0.615, 0.220, 0.035, 0.875),
    # Shared Blizzard editor_to_screen -> right-sidebar projection (identical scale across all 9 trees!).
    "default_tree_transform": {
        "origin_from_r_h": 0.3238,
        "origin_y_h": 0.4825,
        "scale_x_h": 0.000669,
        "scale_y_h": 0.000669,
        "node_r_h": 0.0235,
    },
    # Fine per-tree calibrated origin/radius refinements (verified on all 9 screenshots).
    "tree_transforms": {
        "Warplans_General": {"origin_from_r_h": 0.3235, "origin_y_h": 0.4820, "scale_x_h": 0.000668, "scale_y_h": 0.000668, "node_r_h": 0.0235},
        "Warplans_Whispers": {"origin_from_r_h": 0.3235, "origin_y_h": 0.4800, "scale_x_h": 0.000670, "scale_y_h": 0.000670, "node_r_h": 0.0235},
        "Warplans_NightmareDungeons": {"origin_from_r_h": 0.3240, "origin_y_h": 0.4820, "scale_x_h": 0.000668, "scale_y_h": 0.000668, "node_r_h": 0.0235},
        "Warplans_Helltide": {"origin_from_r_h": 0.3240, "origin_y_h": 0.4830, "scale_x_h": 0.000668, "scale_y_h": 0.000668, "node_r_h": 0.0235},
        "Warplans_Undercity": {"origin_from_r_h": 0.3245, "origin_y_h": 0.4820, "scale_x_h": 0.000668, "scale_y_h": 0.000668, "node_r_h": 0.0235},
        "Warplans_BossLair": {"origin_from_r_h": 0.3235, "origin_y_h": 0.4830, "scale_x_h": 0.000670, "scale_y_h": 0.000670, "node_r_h": 0.0235},
        "Warplans_InfernalHordes": {"origin_from_r_h": 0.3240, "origin_y_h": 0.4840, "scale_x_h": 0.000670, "scale_y_h": 0.000670, "node_r_h": 0.0235},
        "Warplans_Pit": {"origin_from_r_h": 0.3235, "origin_y_h": 0.4850, "scale_x_h": 0.000668, "scale_y_h": 0.000668, "node_r_h": 0.0235},
        "Warplans_Seasonal_General": {"origin_from_r_h": 0.3240, "origin_y_h": 0.4805, "scale_x_h": 0.000670, "scale_y_h": 0.000670, "node_r_h": 0.0205},
    },
    # Horizontal 9-icon sub-tab bar at the top of the Activities right sidebar:
    # center rx_h = 0.5007 - idx * 0.0443, y_h = 0.0982, w_h = 0.0375, h_h = 0.0425.
    "tab_slots": {
        spec["key"]: (round(0.5007 - idx * 0.0443, 4), 0.0982, 0.0375, 0.0425)
        for idx, spec in enumerate(WARPLAN_TREE_SPECS)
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


def load_warplan_layout(calibration_path=None):
    """Return merged War Plans layout table (default + optional JSON calibration override)."""
    path = Path(calibration_path) if calibration_path is not None else default_calibration_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return deepcopy(DEFAULT_WARPLAN_LAYOUT)
    if (
        _calibration_cache["path"] == path
        and _calibration_cache["mtime"] == mtime
        and _calibration_cache["layout"] is not None
    ):
        return _calibration_cache["layout"]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        section = raw.get("warplan") if isinstance(raw, dict) else None
        merged = _deep_merge(DEFAULT_WARPLAN_LAYOUT, section) if isinstance(section, dict) else deepcopy(DEFAULT_WARPLAN_LAYOUT)
    except (OSError, ValueError, TypeError):
        logging.debug("Could not load warplan layout calibration from %s", path, exc_info=True)
        merged = deepcopy(DEFAULT_WARPLAN_LAYOUT)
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


def detect_warplan_tab_visual(frame, layout=None):
    """Instant visual detector (<0.1ms): return active canonical War Plan tree key or ''."""
    if frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 120 or frame.shape[1] < 160:
        return ""
    # Confirm 4th top-nav icon (Activities / 活动 Shift+A) is active red and 1st..3rd are not.
    act_nav = _red_fraction_box(frame, 0.050, 0.008, 0.014, 0.045)
    if act_nav < 0.18:
        return ""
    if max(
        _red_fraction_box(frame, 0.215, 0.008, 0.170, 0.045),
        _red_fraction_box(frame, 0.155, 0.008, 0.112, 0.045),
        _red_fraction_box(frame, 0.100, 0.008, 0.060, 0.045),
    ) >= 0.14:
        return ""
    # Confirm red header banner ("活动") on top-left of sidebar.
    if _red_fraction_box(frame, 0.625, 0.010, 0.520, 0.042) < 0.16:
        return ""

    cfg = layout or DEFAULT_WARPLAN_LAYOUT
    tab_slots = cfg.get("tab_slots") or DEFAULT_WARPLAN_LAYOUT["tab_slots"]
    scores = []
    for spec in WARPLAN_TREE_SPECS:
        slot = tab_slots.get(spec["key"])
        if not slot:
            continue
        rx_h, y_h, w_h, h_h = slot
        val = _red_fraction_box(frame, rx_h + w_h * 0.48, y_h - h_h * 0.48, rx_h - w_h * 0.48, y_h + h_h * 0.48)
        scores.append((val, spec["key"]))
    if not scores:
        return ""
    scores.sort(reverse=True)
    best_val, best_key = scores[0]
    second_val = scores[1][0] if len(scores) > 1 else 0.0
    if best_val >= 0.35 and second_val < 0.22:
        return best_key
    return ""


def viewport_rect_px(width, height, layout=None):
    cfg = layout or DEFAULT_WARPLAN_LAYOUT
    rx_left_h, y0_h, rx_right_h, y1_h = cfg.get("tree_viewport_r") or DEFAULT_WARPLAN_LAYOUT["tree_viewport_r"]
    left = max(0, min(width - 1, round(width - float(rx_left_h) * height)))
    right = max(left + 1, min(width, round(width - float(rx_right_h) * height)))
    top = max(0, min(height - 1, round(float(y0_h) * height)))
    bottom = max(top + 1, min(height, round(float(y1_h) * height)))
    return left, top, right, bottom


def _right_rect_px(width, height, rect_rh):
    rx_h, y_h, w_h, h_h = rect_rh
    cx = width - float(rx_h) * height
    cy = float(y_h) * height
    rw = max(12.0, float(w_h) * height)
    rh = max(12.0, float(h_h) * height)
    return cx - rw * 0.5, cy - rh * 0.5, rw, rh


def detect_active_warplan_tree(ocr_page, ocr_texts=None, visual_key=""):
    """Return canonical tree key using visual tab lock first, falling back to OCR title match."""
    if visual_key:
        return canonical_warplan_key(visual_key) or visual_key
    if ocr_page not in ("sidebar_warplan", "warplan"):
        return ""
    texts = ocr_texts or {}
    for roi_group in (("sb_sub", "fs_title", "fs_top"), ("sb_hdr", "fs_left"), tuple(texts.keys())):
        snippet = norm_token(" ".join(str(texts.get(k) or "") for k in roi_group))
        if not snippet:
            continue
        candidates = []
        for spec in WARPLAN_TREE_SPECS:
            for alias in (spec["zh"], spec["en"], *spec["aliases"]):
                na = norm_token(alias)
                if na and len(na) >= 2 and na in snippet:
                    candidates.append((len(na), spec["key"]))
        if candidates:
            candidates.sort(reverse=True)
            return candidates[0][1]
    return ""


def project_warplan_nodes(width, height, tree, layout=None):
    """Project all nodes of a War Plan tree into ``{node_id: (cx, cy, radius, is_root, max_rank, zh, en)}``."""
    cfg = layout or DEFAULT_WARPLAN_LAYOUT
    nodes = tree.get("nodes") or ()
    if not nodes:
        return {}
    tree_key = str(tree.get("key") or "")
    default_tf = cfg.get("default_tree_transform") or DEFAULT_WARPLAN_LAYOUT["default_tree_transform"]
    per_tree = (cfg.get("tree_transforms") or {}).get(tree_key) or {}
    tf = {**default_tf, **per_tree}

    ox_r = float(tf["origin_from_r_h"])
    oy = float(tf["origin_y_h"])
    sx = float(tf["scale_x_h"])
    sy = float(tf["scale_y_h"])
    rad = max(8.0, float(tf["node_r_h"]) * height)

    out = {}
    for nid, nx, ny, is_root, mrank, n_zh, n_en in nodes:
        px = width - (ox_r - float(nx) * sx) * height
        py = (oy + float(ny) * sy) * height
        out[str(nid)] = (px, py, rad, bool(is_root), int(mrank), n_zh, n_en)
    return out


_rim_kernel_cache = {}


def _warplan_rim_kernels(full_h):
    """Cached oriented radial bevel kernels matching War Plan circular metallic rims."""
    r_in = full_h * 0.0209
    r_out = full_h * 0.0241
    sigma = max(0.85, full_h * 0.0012)
    k_half = int(np.ceil(r_out + 2.5 * sigma))
    key = (k_half, round(r_in, 2), round(r_out, 2), round(sigma, 2))
    cached = _rim_kernel_cache.get(key)
    if cached is not None:
        return cached
    k_sz = 2 * k_half + 1
    yy, xx = np.mgrid[0:k_sz, 0:k_sz] - k_half
    rr = np.hypot(xx, yy)
    inv_r = np.where(rr > 1e-3, 1.0 / np.maximum(rr, 1e-3), 0.0)
    ux, uy = xx * inv_r, yy * inv_r
    # Metallic circular bevel: dark interior -> bright rim (+dI/dr at r_in) -> dark outer (-dI/dr at r_out).
    dr = (
        np.exp(-0.5 * ((rr - r_in) / sigma) ** 2)
        - np.exp(-0.5 * ((rr - r_out) / sigma) ** 2)
    )
    # Exclude bottom arc (50..130 deg) so the game's bright '0/3' rank text never pulls the lock vertically.
    ang = np.arctan2(yy, xx)
    dr *= ~((ang > np.radians(50)) & (ang < np.radians(130)))
    kx = (dr * ux).astype(np.float32)
    ky = (dr * uy).astype(np.float32)
    knorm = float(np.sqrt((kx * kx + ky * ky).sum())) + 1e-6
    kx /= knorm
    ky /= knorm
    if len(_rim_kernel_cache) > 16:
        _rim_kernel_cache.clear()
    _rim_kernel_cache[key] = (kx, ky, k_half)
    return kx, ky, k_half


def _snap_warplan_nodes(gray, projected_map, viewport, search_r, full_h=None):
    """Consensus multi-node oriented bevel-ring snap over visible War Plan nodes.

    Uses the circular metallic rim radial gradient instead of a bright-blob DoG filter,
    preventing bright inner glyphs, connector lines, or '0/3' rank labels from dragging
    highlights toward search-box corners.
    """
    if gray is None or not projected_map or search_r < 2:
        return 0.0, 0.0, False
    left, top, right, bottom = viewport
    crop = gray[top:bottom, left:right]
    ch, cw = crop.shape[:2]
    if min(ch, cw) < 32:
        return 0.0, 0.0, False

    base_h = float(full_h if full_h is not None else gray.shape[0])
    ds = 2 if base_h > 1200 else 1
    if ds > 1:
        work = cv2.resize(crop, (max(1, cw // ds), max(1, ch // ds)), interpolation=cv2.INTER_AREA)
    else:
        work = crop
    wh, ww = work.shape[:2]
    sr = max(2, int(round(search_r / ds)))
    kx, ky, k_half = _warplan_rim_kernels(base_h / ds)

    sm = cv2.GaussianBlur(work.astype(np.float32), (3, 3), 0.7)
    gx = cv2.Sobel(sm, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(sm, cv2.CV_32F, 0, 1, ksize=3)

    grid_n = 2 * sr + 1
    acc = np.zeros((grid_n, grid_n), dtype=np.float32)
    res_xs = []
    res_ys = []
    used = 0
    pad = k_half + sr
    for px, py, _rad, is_root, _mr, _zh, _en in projected_map.values():
        if is_root:
            continue
        lx, ly = (px - left) / ds, (py - top) / ds
        cx_i, cy_i = int(round(lx)), int(round(ly))
        x0, x1 = cx_i - pad, cx_i + pad + 1
        y0, y1 = cy_i - pad, cy_i + pad + 1
        if x0 < 0 or y0 < 0 or x1 > ww or y1 > wh:
            continue
        score = (
            cv2.matchTemplate(gx[y0:y1, x0:x1], kx, cv2.TM_CCORR)
            + cv2.matchTemplate(gy[y0:y1, x0:x1], ky, cv2.TM_CCORR)
        )
        s_std = float(np.std(score))
        if s_std < 1e-3:
            continue
        # Per-node z-normalization ensures dim unallocated nodes vote equally with bright ones.
        acc += (score - float(np.mean(score))) / s_std
        res_xs.append(cx_i - lx)
        res_ys.append(cy_i - ly)
        used += 1

    if used < 3:
        return 0.0, 0.0, False
    mean_acc = acc / used
    _, peak, _, (mx, my) = cv2.minMaxLoc(mean_acc)
    # Reject weak matches and boundary-clipped peaks so highlights never jump to +/-search_r.
    if peak < 1.8 or mx <= 0 or mx >= grid_n - 1 or my <= 0 or my >= grid_n - 1:
        return 0.0, 0.0, False
    dx_s, dy_s = _subpixel_peak(mean_acc, mx, my)
    dx = ((mx + dx_s) - sr + float(np.mean(res_xs))) * ds
    dy = ((my + dy_s) - sr + float(np.mean(res_ys))) * ds
    return float(dx), float(dy), True


def _overlaps_box(x0, y0, x1, y1, box):
    if not box:
        return False
    bx, by, bw, bh = box
    return not (x1 < bx - 6 or x0 > bx + bw + 6 or y1 < by - 6 or y0 > by + bh + 6)


def warplan_markers(
    width,
    height,
    war_plans,
    active_tree_key="",
    gray=None,
    layout=None,
    english=False,
    tooltip_box=None,
    sidebar_offset=(0, 0),
    snap_override=None,
):
    """Build in-place right-sidebar overlay markers for War Plans sub-tabs & active skill tree."""
    if not war_plans:
        return []
    cfg = layout or load_warplan_layout()
    sdx, sdy = (int(sidebar_offset[0]), int(sidebar_offset[1])) if sidebar_offset else (0, 0)
    markers = []
    card_font = overlay_px(height, 10.5, floor=10)
    tab_font = overlay_px(height, 8.5, floor=8)
    card_x = max(120, round(width - float(cfg.get("card_anchor_from_r_h", 0.648)) * height) + sdx)
    card_y = round(float(cfg.get("card_top_h", 0.115)) * height) + sdy
    tab_slots = cfg.get("tab_slots") or {}
    vl, vt, vr, vb = viewport_rect_px(width, height, cfg)
    viewport = (
        max(0, min(width - 1, vl + sdx)),
        max(0, min(height - 1, vt + sdy)),
        max(1, min(width, vr + sdx)),
        max(1, min(height, vb + sdy)),
    )
    search_r = max(3, round(float(cfg.get("snap_radius_h", 0.008)) * height))

    trees_by_key = {
        str(tree.get("key") or ""): tree
        for tree in war_plans
        if isinstance(tree, dict) and tree.get("key")
    }
    canon_active = canonical_warplan_key(active_tree_key) or str(active_tree_key or "")

    # 1. Highlight configured War Plan sub-tab icon tiles in the top 9-icon bar.
    for tkey, tree in trees_by_key.items():
        slot = tab_slots.get(tkey)
        if not slot:
            continue
        rx, ry, rw, rh = _right_rect_px(width, height, slot)
        rx += sdx
        ry += sdy
        if _overlaps_box(rx, ry, rx + rw, ry + rh, tooltip_box):
            continue
        spent = int(tree.get("spent_points") or 0)
        is_active = bool(canon_active and tkey == canon_active)
        markers.append((rx, ry, tab_font, ("warplan_activity", rw, rh, is_active, str(spent) if spent > 0 else "")))

    # 2. Highlight in-place target nodes of the currently selected War Plan tree.
    active_tree = trees_by_key.get(canon_active) if canon_active else None
    if active_tree is not None and active_tree.get("nodes") and active_tree.get("targets"):
        projected = project_warplan_nodes(width, height, active_tree, cfg)
        if sdx or sdy:
            projected = {
                nid: (px + sdx, py + sdy, rad, is_root, max_rank, n_zh, n_en)
                for nid, (px, py, rad, is_root, max_rank, n_zh, n_en) in projected.items()
            }
        if snap_override is not None:
            snap_dx, snap_dy = float(snap_override[0]), float(snap_override[1])
        else:
            snap_dx, snap_dy, _snapped = _snap_warplan_nodes(gray, projected, viewport, search_r, full_h=height)
        left, top, right, bottom = viewport
        targets = active_tree.get("targets") or {}
        for nid, rank in targets.items():
            info = projected.get(str(nid))
            if info is None or int(rank) <= 0:
                continue
            px, py, rad, is_root, max_rank, n_zh, n_en = info
            if is_root:
                continue
            fx = px + snap_dx
            fy = py + snap_dy
            if not (left - rad < fx < right + rad and top - rad < fy < bottom + rad):
                continue
            if _overlaps_box(fx - rad, fy - rad, fx + rad, fy + rad, tooltip_box):
                continue
            label = n_en if english else n_zh
            markers.append((fx, fy, rad, ("warplan_node", int(rank), int(max_rank), label)))

    # 3. Compact summary card to the left of the right sidebar (never occludes tree nodes).
    if active_tree is not None:
        title = (active_tree.get("name_en") if english else active_tree.get("name_zh")) or active_tree.get("key") or ""
        spent = int(active_tree.get("spent_points") or 0)
        max_pts = int(active_tree.get("max_points") or 0)
        header = f"{title} ({spent}/{max_pts})" if max_pts > 0 else title
        node_lines = []
        for item in (active_tree.get("selected") or ()):
            if not isinstance(item, dict):
                continue
            lbl = (item.get("en") if english else item.get("zh")) or item.get("id") or ""
            rk = int(item.get("rank") or 1)
            mr = int(item.get("max_rank") or 1)
            if mr > 1 or rk > 1:
                node_lines.append(f"{lbl} ×{rk}" if not english else f"{lbl} x{rk}")
            else:
                node_lines.append(lbl)
        if node_lines:
            markers.append((card_x, card_y, card_font, ("warplan_card", header, tuple(node_lines))))
    else:
        overview_lines = format_warplan_lines(war_plans, english=english)
        if overview_lines:
            header = "War Plans" if english else "战争计划目标"
            markers.append((card_x, card_y, card_font, ("warplan_card", header, overview_lines)))

    return markers


class WarPlanTracking:
    """Stateful War Plans right-sidebar coordinator (instant visual tab lock + OCR backup)."""

    def __init__(self, calibration_path=None):
        self._calibration_path = calibration_path
        self.reset()

    def reset(self):
        self.active_tree = ""
        self.moving = False
        self._snap_key = None
        self._snap_offset = (0.0, 0.0)
        self._snap_locked = False

    def update(
        self,
        width,
        height,
        war_plans,
        ocr_page=None,
        ocr_texts=None,
        gray=None,
        english=False,
        tooltip_box=None,
        visual_key="",
        sidebar_offset=(0, 0),
    ):
        layout = load_warplan_layout(self._calibration_path)
        active = detect_active_warplan_tree(ocr_page, ocr_texts, visual_key=visual_key)
        if not active and ocr_page not in ("sidebar_warplan", "warplan"):
            return []
        self.active_tree = active
        sdx, sdy = (int(sidebar_offset[0]), int(sidebar_offset[1])) if sidebar_offset else (0, 0)
        snap_key = (int(width), int(height), active, sdx, sdy)
        if snap_key != self._snap_key:
            self._snap_key = snap_key
            self._snap_offset = (0.0, 0.0)
            self._snap_locked = False

        # Lock node snap once per (viewport, tree, sidebar_offset) so hovering tooltips or animated
        # node lines never cause 15Hz snap jitter on maximized high-DPI displays.
        if not self._snap_locked and gray is not None and active:
            trees_by_key = {
                str(tree.get("key") or ""): tree
                for tree in (war_plans or ())
                if isinstance(tree, dict) and tree.get("key")
            }
            canon_active = canonical_warplan_key(active) or str(active)
            active_tree = trees_by_key.get(canon_active)
            if active_tree is not None and active_tree.get("nodes"):
                projected = project_warplan_nodes(width, height, active_tree, layout)
                if sdx or sdy:
                    projected = {
                        nid: (px + sdx, py + sdy, rad, is_root, max_rank, n_zh, n_en)
                        for nid, (px, py, rad, is_root, max_rank, n_zh, n_en) in projected.items()
                    }
                vl, vt, vr, vb = viewport_rect_px(width, height, layout)
                vp = (
                    max(0, min(width - 1, vl + sdx)),
                    max(0, min(height - 1, vt + sdy)),
                    max(1, min(width, vr + sdx)),
                    max(1, min(height, vb + sdy)),
                )
                sr = max(3, round(float(layout.get("snap_radius_h", 0.008)) * height))
                dx_s, dy_s, ok = _snap_warplan_nodes(gray, projected, vp, sr, full_h=height)
                if ok:
                    self._snap_offset = (dx_s, dy_s)
                    if tooltip_box is None:
                        self._snap_locked = True

        return warplan_markers(
            width,
            height,
            war_plans,
            active_tree_key=active,
            gray=None,
            layout=layout,
            english=english,
            tooltip_box=tooltip_box,
            sidebar_offset=(sdx, sdy),
            snap_override=self._snap_offset,
        )
