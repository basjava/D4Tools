"""Pure-vision Diablo IV dungeon recognition, fog-of-war prediction, and template pack library.

Stores compact 256x256 binary layout masks with a cloud-crowdsourcing-ready
manifest.json schema so Step 2 (community sync/upload) can plug in directly.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable
import zipfile

import cv2
import numpy as np

SCHEMA_VERSION = 1
TEMPLATE_SIZE = 256
DUNGEON_DIR_NAME = "dungeon-maps"

_COARSE_SIZE = 96
_COARSE_PAD = 4
_COARSE_SCALES = (64, 84, 108, 136, 172, 212, 240)
_MIN_PRECISION = 0.72
_MERGE_IOU = 0.72
_MERGE_CONTAINMENT = 0.85
_OCR_INTERVAL = 4.5
_MATCH_INTERVAL = 0.35

AUTO_CAPTURE_MIN_RATIO = 0.04
AUTO_CAPTURE_STABLE_SECONDS = 1.0
AUTO_CAPTURE_COOLDOWN = 15.0
AUTO_CAPTURE_GROWTH_RATIO = 1.10

# Curated slug -> (name_zh, name_en) for common Diablo IV dungeons.
DUNGEON_CATALOG: dict[str, tuple[str, str]] = {
    "aldurwood": ("奥尔德伍德", "Aldurwood"),
    "anicas_claim": ("安妮卡的领地", "Anica's Claim"),
    "belfry_zakara": ("扎卡拉钟楼", "Belfry Zakara"),
    "blind_burrows": ("盲目洞穴", "Blind Burrows"),
    "carrion_fields": ("腐尸旷野", "Carrion Fields"),
    "champions_demise": ("勇士之殒", "Champion's Demise"),
    "charnel_house": ("尸骸密室", "Charnel House"),
    "conclave": ("秘密会议", "Conclave"),
    "corrupted_grotto": ("腐化洞窟", "Corrupted Grotto"),
    "cultist_refuge": ("教徒避难所", "Cultist Refuge"),
    "dead_mans_dredge": ("死者深渊", "Dead Man's Dredge"),
    "domhainne_tunnels": ("多姆海纳地道", "Domhainne Tunnels"),
    "earthen_wound": ("大地之伤", "Earthen Wound"),
    "faceless_shrine": ("无面神殿", "Faceless Shrine"),
    "flooded_depths": ("水淹深渊", "Flooded Depths"),
    "gilded_hall": ("镀金大厅", "Gilded Hall"),
    "guulrahn_canals": ("古尔兰运河", "Guulrahn Canals"),
    "guulrahn_slums": ("古尔兰贫民窟", "Guulrahn Slums"),
    "halls_of_the_damned": ("诅咒大厅", "Halls of the Damned"),
    "hoarfrost_demise": ("白霜之殒", "Hoarfrost Demise"),
    "iron_hold": ("钢铁要塞", "Iron Hold"),
    "kor_dragan_barracks": ("科尔德拉根兵营", "Kor Dragan Barracks"),
    "leviathans_maw": ("利维坦之喉", "Leviathan's Maw"),
    "light_watch": ("圣光瞭望", "Light's Watch"),
    "mariner_refuge": ("水手避难所", "Mariner's Refuge"),
    "maulwood": ("莫尔伍德", "Maulwood"),
    "mercy_reach": ("仁慈之触", "Mercy's Reach"),
    "onyx_hold": ("黑曜石要塞", "Onyx Hold"),
    "pallid_delve": ("苍白地穴", "Pallid Delve"),
    "penitent_cairns": ("忏悔石冢", "Penitent Cairns"),
    "sarats_lair": ("萨拉特巢穴", "Sarat's Lair"),
    "shadowed_plunge": ("阴影深渊", "Shadowed Plunge"),
    "shattered_vow": ("破碎誓言", "Shattered Vow"),
    "sirocco_caverns": ("西罗科洞穴", "Sirocco Caverns"),
    "stockades": ("监狱", "Stockades"),
    "uldurs_cave": ("乌尔都洞穴", "Uldur's Cave"),
    "whispering_vault": ("低语密库", "Whispering Vault"),
    "zenith": ("巅峰圣殿", "Zenith"),
}

_SAFE_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SAFE_VARIANT_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")
_STRIP_PUNCT_RE = re.compile(r"[\s'\".,:;!?()\[\]{}|/\\·•\-_]+")


def _compact_name(text: str) -> str:
    return _STRIP_PUNCT_RE.sub("", str(text or "")).casefold()


def _slugify(text: str) -> str:
    raw = str(text or "").strip()
    if not raw:
        return ""
    ascii_part = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_")
    if ascii_part and len(ascii_part) >= 2:
        return ascii_part[:48]
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:10]
    return f"custom_{digest}"


def _clean_ocr_text(raw: str) -> str:
    cleaned = re.sub(r"[\r\n\t]+", " ", str(raw or "")).strip()
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return cleaned


def match_dungeon_name(raw_text: str) -> tuple[str, str, str] | None:
    """Resolve an OCR zone title to `(slug, name_zh, name_en)`.

    Uses exact then substring/fuzzy matching against `DUNGEON_CATALOG`, and falls
    back to a clean custom slug so unseen or seasonal dungeons still work.
    """
    cleaned = _clean_ocr_text(raw_text)
    if len(cleaned) < 2:
        return None
    target = _compact_name(cleaned)
    if len(target) < 2:
        return None

    # Exact match pass.
    for slug, (zh, en) in DUNGEON_CATALOG.items():
        if target in (_compact_name(zh), _compact_name(en), _compact_name(slug)):
            return slug, zh, en

    # Substring containment pass (handles stray OCR suffixes/prefixes).
    best_match = None
    best_len = 0
    for slug, (zh, en) in DUNGEON_CATALOG.items():
        for candidate in (_compact_name(zh), _compact_name(en)):
            if not candidate:
                continue
            if candidate in target or (len(target) >= 3 and target in candidate):
                score = min(len(candidate), len(target))
                if score > best_len:
                    best_len = score
                    best_match = (slug, zh, en)
    if best_match is not None and best_len >= 2:
        return best_match

    # Simple token overlap / character Jaccard fuzzy fallback.
    t_chars = set(target)
    best_ratio = 0.0
    best_fuzzy = None
    for slug, (zh, en) in DUNGEON_CATALOG.items():
        for candidate in (_compact_name(zh), _compact_name(en)):
            if not candidate:
                continue
            c_chars = set(candidate)
            ratio = len(t_chars & c_chars) / max(1, len(t_chars | c_chars))
            if ratio > best_ratio:
                best_ratio = ratio
                best_fuzzy = (slug, zh, en)
    if best_fuzzy is not None and best_ratio >= 0.65:
        return best_fuzzy

    slug = _slugify(cleaned)
    if not slug:
        return None
    return slug, cleaned, cleaned


def normalize_mask(
    mask: np.ndarray,
    size: int = TEMPLATE_SIZE,
    pad: int = 8,
) -> tuple[np.ndarray, tuple[int, int, int, int], float] | None:
    """Tight-crop a binary mask and aspect-fit centered into `size x size` uint8 (0/255)."""
    if mask is None or mask.ndim != 2 or mask.size == 0:
        return None
    binary = (mask > 0).astype(np.uint8) * 255
    ys, xs = np.nonzero(binary)
    if xs.size == 0:
        return None
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    bw, bh = x1 - x0, y1 - y0
    if bw <= 0 or bh <= 0:
        return None
    usable = max(8, size - 2 * pad)
    scale = usable / max(bw, bh)
    nw = max(1, min(usable, int(round(bw * scale))))
    nh = max(1, min(usable, int(round(bh * scale))))
    crop = binary[y0:y1, x0:x1]
    interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_NEAREST
    resized = cv2.resize(crop, (nw, nh), interpolation=interp)
    _, resized = cv2.threshold(resized, 127, 255, cv2.THRESH_BINARY)
    canvas = np.zeros((size, size), dtype=np.uint8)
    ox = (size - nw) // 2
    oy = (size - nh) // 2
    canvas[oy:oy + nh, ox:ox + nw] = resized
    return canvas, (x0, y0, bw, bh), float(scale)


def compute_phash(mask: np.ndarray) -> str:
    """Compute a 64-bit hex perceptual hash from an 8x8 downsampled mask."""
    if mask is None or mask.ndim != 2 or mask.size == 0:
        return "0" * 16
    small = cv2.resize((mask > 0).astype(np.float32), (8, 8), interpolation=cv2.INTER_AREA)
    mean = float(small.mean())
    bits = (small >= mean).reshape(-1)
    value = 0
    for bit in bits:
        value = (value << 1) | int(bool(bit))
    return f"{value:016x}"


def _dungeon_viewport(width: int, height: int) -> tuple[int, int, int, int]:
    rx0 = int(round(width * 0.08))
    ry0 = int(round(height * 0.12))
    rx1 = int(round(width * 0.92))
    ry1 = int(round(height * 0.88))
    return rx0, ry0, max(0, rx1 - rx0), max(0, ry1 - ry0)


def extract_dungeon_map_mask(
    frame_bgra: np.ndarray,
) -> tuple[np.ndarray, tuple[int, int, int, int]] | None:
    """Detect a Tab Dungeon Map frame and extract its explored walkable binary mask.

    Returns `(binary_mask, (rx0, ry0, rw, rh))` or `None` if frame is not a dungeon map.
    """
    if frame_bgra is None or frame_bgra.ndim != 3 or frame_bgra.shape[2] < 3:
        return None
    h, w = frame_bgra.shape[:2]
    if w < 320 or h < 240:
        return None
    rx0, ry0, rw, rh = _dungeon_viewport(w, h)
    if rw < 100 or rh < 100:
        return None
    bgr = frame_bgra[ry0:ry0 + rh, rx0:rx0 + rw, :3]
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    sat = hsv[:, :, 1]
    val = hsv[:, :, 2]

    fog_mask = val < 42
    fog_ratio = float(fog_mask.mean())
    if fog_ratio < 0.42:
        return None

    non_fog = ~fog_mask
    if not np.any(non_fog):
        return None
    if float(sat[non_fog].mean()) > 95.0:
        return None

    floor = ((val >= 48) & (val <= 205) & (sat <= 115)).astype(np.uint8) * 255
    raw_floor_ratio = float((floor > 0).mean())
    if not (0.010 <= raw_floor_ratio <= 0.60):
        return None

    k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    k_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    cleaned = cv2.morphologyEx(floor, cv2.MORPH_CLOSE, k_close, iterations=1)
    cleaned = cv2.morphologyEx(cleaned, cv2.MORPH_OPEN, k_open, iterations=1)

    num_labels, labels, stats, _ = cv2.connectedComponentsWithStats(cleaned, connectivity=8)
    min_area = max(36, int(rw * rh * 0.00035))
    filtered = np.zeros_like(cleaned)
    for label_id in range(1, num_labels):
        if int(stats[label_id, cv2.CC_STAT_AREA]) >= min_area:
            filtered[labels == label_id] = 255

    final_ratio = float((filtered > 0).mean())
    if not (0.012 <= final_ratio <= 0.55):
        return None
    return filtered, (rx0, ry0, rw, rh)


def is_dungeon_tab_map(frame_bgra: np.ndarray) -> bool:
    """Return True when the frame appears to be an open Tab Dungeon Map."""
    return extract_dungeon_map_mask(frame_bgra) is not None


def _tight_crop_mask(mask: np.ndarray) -> tuple[np.ndarray, int, int] | None:
    ys, xs = np.nonzero(mask)
    if xs.size == 0:
        return None
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    return (mask[y0:y1, x0:x1] > 0).astype(np.uint8) * 255, x0, y0


def _mask_edges(mask: np.ndarray) -> np.ndarray:
    edges = cv2.Canny(mask, 50, 150)
    return cv2.dilate(edges, np.ones((3, 3), dtype=np.uint8), iterations=1)


def _score_alignment_at_scale(
    tpl_bin: np.ndarray,
    tpl_edge: np.ndarray,
    exp_bin: np.ndarray,
    exp_edge: np.ndarray,
    tpl_total: float,
) -> tuple[float, float, int, int] | None:
    th, tw = tpl_bin.shape
    eh, ew = exp_bin.shape
    if eh > th or ew > tw or eh < 4 or ew < 4:
        return None
    exp_area = float(exp_bin.sum())
    if exp_area < 4.0:
        return None
    exp_edge_area = max(1.0, float(exp_edge.sum()))

    overlap = cv2.matchTemplate(tpl_bin, exp_bin, cv2.TM_CCORR)
    edge_ov = cv2.matchTemplate(tpl_edge, exp_edge, cv2.TM_CCORR)
    precision = overlap / exp_area
    edge_ratio = edge_ov / exp_edge_area
    coverage = min(1.0, exp_area / max(1.0, tpl_total))
    score_map = 0.62 * precision + 0.30 * edge_ratio + 0.08 * coverage
    score_map[precision < _MIN_PRECISION] = -1.0
    _, best_score, _, (tx, ty) = cv2.minMaxLoc(score_map)
    if best_score < 0.0:
        return None
    return float(best_score), float(precision[ty, tx]), int(tx), int(ty)


def match_partial_to_template(
    explored_mask: np.ndarray,
    template_mask: np.ndarray,
) -> tuple[float, float, float, float] | None:
    """Align a tight-cropped explored partial mask onto a full 256x256 template mask.

    Returns `(score, scale_to_tpl, tx_in_tpl, ty_in_tpl)` where a point `(ex, ey)`
    in the tight-cropped `explored_mask` maps to `(ex * scale_to_tpl + tx_in_tpl,
    ey * scale_to_tpl + ty_in_tpl)` inside `template_mask`.
    """
    cropped = _tight_crop_mask(explored_mask)
    if cropped is None or template_mask is None or template_mask.ndim != 2:
        return None
    exp_u8, _bx, _by = cropped
    eh, ew = exp_u8.shape
    if max(eh, ew) < 6:
        return None

    tpl_u8 = (template_mask > 0).astype(np.uint8) * 255
    th, tw = tpl_u8.shape
    if max(th, tw) == 0 or not np.any(tpl_u8):
        return None

    # Coarse search on 96x96 padded template.
    coarse_ratio = _COARSE_SIZE / float(tw)
    tpl_small = cv2.resize(tpl_u8, (_COARSE_SIZE, _COARSE_SIZE), interpolation=cv2.INTER_AREA)
    _, tpl_small = cv2.threshold(tpl_small, 96, 255, cv2.THRESH_BINARY)
    tpl_small_pad = cv2.copyMakeBorder(
        tpl_small, _COARSE_PAD, _COARSE_PAD, _COARSE_PAD, _COARSE_PAD,
        cv2.BORDER_CONSTANT, value=0,
    )
    tpl_bin_s = (tpl_small_pad > 0).astype(np.float32)
    tpl_edge_s = (_mask_edges(tpl_small_pad) > 0).astype(np.float32)
    tpl_total_s = float(tpl_bin_s.sum())

    best_coarse = None
    for target_full in _COARSE_SCALES:
        target_s = target_full * coarse_ratio
        s = target_s / float(max(ew, eh))
        sw = max(4, int(round(ew * s)))
        sh = max(4, int(round(eh * s)))
        if sw > tpl_bin_s.shape[1] or sh > tpl_bin_s.shape[0]:
            continue
        interp = cv2.INTER_AREA if s < 1.0 else cv2.INTER_NEAREST
        exp_s = cv2.resize(exp_u8, (sw, sh), interpolation=interp)
        _, exp_s = cv2.threshold(exp_s, 96, 255, cv2.THRESH_BINARY)
        exp_bin_s = (exp_s > 0).astype(np.float32)
        exp_edge_s = (_mask_edges(exp_s) > 0).astype(np.float32)
        hit = _score_alignment_at_scale(tpl_bin_s, tpl_edge_s, exp_bin_s, exp_edge_s, tpl_total_s)
        if hit is None:
            continue
        score, _prec, tx, ty = hit
        if best_coarse is None or score > best_coarse[0]:
            scale_to_tpl = (s / coarse_ratio)
            tx_tpl = (tx - _COARSE_PAD) / coarse_ratio
            ty_tpl = (ty - _COARSE_PAD) / coarse_ratio
            best_coarse = (score, scale_to_tpl, tx_tpl, ty_tpl)

    if best_coarse is None:
        return None

    # Local fine refinement at full template resolution (256x256).
    _, coarse_scale, coarse_tx, coarse_ty = best_coarse
    tpl_bin_f = (tpl_u8 > 0).astype(np.float32)
    tpl_edge_f = (_mask_edges(tpl_u8) > 0).astype(np.float32)
    tpl_total_f = float(tpl_bin_f.sum())
    search_pad = 12
    best_fine = best_coarse

    for mult in (0.90, 0.95, 1.0, 1.05, 1.10):
        scale = coarse_scale * mult
        sw = max(6, int(round(ew * scale)))
        sh = max(6, int(round(eh * scale)))
        if sw > tw + 2 * search_pad or sh > th + 2 * search_pad:
            continue
        interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_NEAREST
        exp_f = cv2.resize(exp_u8, (sw, sh), interpolation=interp)
        _, exp_f = cv2.threshold(exp_f, 96, 255, cv2.THRESH_BINARY)
        exp_bin_f = (exp_f > 0).astype(np.float32)
        exp_edge_f = (_mask_edges(exp_f) > 0).astype(np.float32)

        # Keep local crop tightly around the coarse placement for speed.
        cx = int(round(coarse_tx))
        cy = int(round(coarse_ty))
        x0 = max(0, cx - search_pad)
        y0 = max(0, cy - search_pad)
        x1 = min(tw, cx + sw + search_pad)
        y1 = min(th, cy + sh + search_pad)
        if x1 - x0 < sw or y1 - y0 < sh:
            continue
        sub_bin = tpl_bin_f[y0:y1, x0:x1]
        sub_edge = tpl_edge_f[y0:y1, x0:x1]
        hit = _score_alignment_at_scale(sub_bin, sub_edge, exp_bin_f, exp_edge_f, tpl_total_f)
        if hit is None:
            continue
        score, _prec, ltx, lty = hit
        if score >= best_fine[0]:
            best_fine = (score, float(scale), float(x0 + ltx), float(y0 + lty))

    return best_fine


def predict_unexplored_polygons(
    explored_roi_mask: np.ndarray,
    roi_origin: tuple[int, int],
    template_mask: np.ndarray,
    alignment: tuple[float, float, float, float],
) -> tuple[tuple[float, ...], ...]:
    """Warp a matched template back to ROI coordinates and return unexplored polygons."""
    if explored_roi_mask is None or template_mask is None:
        return ()
    cropped = _tight_crop_mask(explored_roi_mask)
    if cropped is None:
        return ()
    _exp, bx0, by0 = cropped
    _score, scale_to_tpl, tx_in_tpl, ty_in_tpl = alignment
    if scale_to_tpl <= 1e-4:
        return ()
    inv_scale = 1.0 / scale_to_tpl
    rh, rw = explored_roi_mask.shape[:2]
    inv_m = np.array([
        [inv_scale, 0.0, bx0 - tx_in_tpl * inv_scale],
        [0.0, inv_scale, by0 - ty_in_tpl * inv_scale],
    ], dtype=np.float32)
    warped = cv2.warpAffine(
        (template_mask > 0).astype(np.uint8) * 255,
        inv_m,
        (rw, rh),
        flags=cv2.INTER_NEAREST,
        borderValue=0,
    )
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    explored_dilated = cv2.dilate((explored_roi_mask > 0).astype(np.uint8) * 255, k, iterations=1)
    unexplored = cv2.bitwise_and(warped, cv2.bitwise_not(explored_dilated))
    unexplored = cv2.morphologyEx(unexplored, cv2.MORPH_OPEN, np.ones((3, 3), dtype=np.uint8), iterations=1)

    contours, _ = cv2.findContours(unexplored, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    min_area = max(32.0, rw * rh * 0.0004)
    ox, oy = float(roi_origin[0]), float(roi_origin[1])
    polygons: list[tuple[float, ...]] = []
    for cnt in contours:
        if cv2.contourArea(cnt) < min_area:
            continue
        epsilon = max(1.5, 0.006 * cv2.arcLength(cnt, True))
        approx = cv2.approxPolyDP(cnt, epsilon, True)
        if len(approx) < 3:
            continue
        flat: list[float] = []
        for pt in approx[:, 0, :]:
            flat.append(round(float(pt[0]) + ox, 1))
            flat.append(round(float(pt[1]) + oy, 1))
        polygons.append(tuple(flat))
    return tuple(polygons)


def _compute_iou_and_containment(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    ba = a > 0
    bb = b > 0
    inter = float(np.logical_and(ba, bb).sum())
    if inter <= 0:
        return 0.0, 0.0
    area_a = float(ba.sum())
    area_b = float(bb.sum())
    union = area_a + area_b - inter
    iou = inter / max(1.0, union)
    containment = inter / max(1.0, min(area_a, area_b))
    return iou, containment


def _safe_zip_member(name: str) -> PurePosixPath | None:
    if not name or "\\" in name or name.startswith("/") or "\x00" in name:
        return None
    parts = PurePosixPath(name)
    if parts.is_absolute() or any(part in ("..", "") for part in parts.parts):
        return None
    return parts


class DungeonLibrary:
    """Local persistent library of normalized 256x256 dungeon layout variants."""

    def __init__(self, root_dir: Path | str):
        self.root_dir = Path(root_dir)
        self.manifest_path = self.root_dir / "manifest.json"
        self._lock = threading.RLock()
        self._manifest: dict = {
            "schema_version": SCHEMA_VERSION,
            "updated_at": 0,
            "dungeons": {},
        }
        self._mask_cache: dict[tuple[str, str], np.ndarray] = {}
        self.reload()

    def reload(self) -> None:
        with self._lock:
            self._mask_cache.clear()
            if not self.manifest_path.is_file():
                self._manifest = {
                    "schema_version": SCHEMA_VERSION,
                    "updated_at": int(time.time()),
                    "dungeons": {},
                }
                return
            try:
                data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("dungeons"), dict):
                    self._manifest = {
                        "schema_version": int(data.get("schema_version", SCHEMA_VERSION)),
                        "updated_at": int(data.get("updated_at", 0)),
                        "dungeons": data["dungeons"],
                    }
            except (OSError, ValueError):
                logging.warning("Could not load dungeon manifest from %s", self.manifest_path, exc_info=True)

    def _save_manifest_locked(self) -> None:
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self._manifest["schema_version"] = SCHEMA_VERSION
        self._manifest["updated_at"] = int(time.time())
        payload = json.dumps(self._manifest, ensure_ascii=False, indent=2)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=self.root_dir,
            prefix=".manifest.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(payload)
            temp_path = Path(handle.name)
        temp_path.replace(self.manifest_path)

    def _variant_path(self, slug: str, variant_id: str) -> Path:
        return self.root_dir / slug / f"{variant_id}.png"

    def _save_mask_locked(self, slug: str, variant_id: str, mask: np.ndarray) -> None:
        target = self._variant_path(slug, variant_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        ok, buf = cv2.imencode(".png", mask)
        if not ok:
            raise OSError(f"Failed to encode mask PNG for {slug}/{variant_id}")
        with tempfile.NamedTemporaryFile(
            mode="wb",
            dir=target.parent,
            prefix=f".{variant_id}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            handle.write(buf.tobytes())
            temp_path = Path(handle.name)
        temp_path.replace(target)
        self._mask_cache[(slug, variant_id)] = mask.copy()

    def _load_mask_locked(self, slug: str, variant_id: str) -> np.ndarray | None:
        key = (slug, variant_id)
        cached = self._mask_cache.get(key)
        if cached is not None:
            return cached
        path = self._variant_path(slug, variant_id)
        if not path.is_file():
            return None
        raw = np.fromfile(str(path), dtype=np.uint8)
        img = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
        if img is None:
            return None
        if img.shape != (TEMPLATE_SIZE, TEMPLATE_SIZE):
            img = cv2.resize(img, (TEMPLATE_SIZE, TEMPLATE_SIZE), interpolation=cv2.INTER_NEAREST)
        _, binary = cv2.threshold(img, 127, 255, cv2.THRESH_BINARY)
        self._mask_cache[key] = binary
        return binary

    def total_variants(self) -> int:
        with self._lock:
            return sum(
                len(entry.get("variants") or ())
                for entry in self._manifest.get("dungeons", {}).values()
            )

    def get_variants(self, slug: str | None = None) -> list[tuple[str, str, str, np.ndarray]]:
        """Return list of `(slug, variant_id, name_zh, mask)` entries."""
        with self._lock:
            dungeons = self._manifest.get("dungeons", {})
            slugs = [slug] if (slug and slug in dungeons) else list(dungeons.keys())
            results: list[tuple[str, str, str, np.ndarray]] = []
            for s in slugs:
                entry = dungeons.get(s) or {}
                for var in entry.get("variants") or ():
                    vid = str(var.get("id") or "")
                    if not vid:
                        continue
                    mask = self._load_mask_locked(s, vid)
                    if mask is not None:
                        results.append((s, vid, entry.get("name_zh") or s, mask))
            return results

    def dungeon_info(self, slug: str) -> tuple[str, str, int]:
        with self._lock:
            entry = self._manifest.get("dungeons", {}).get(slug) or {}
            zh = str(entry.get("name_zh") or "")
            en = str(entry.get("name_en") or "")
            if not zh or not en:
                cat = DUNGEON_CATALOG.get(slug)
                if cat:
                    zh = zh or cat[0]
                    en = en or cat[1]
            return zh or slug, en or slug, len(entry.get("variants") or ())

    def record_mask(
        self,
        slug: str,
        mask: np.ndarray,
        *,
        name_zh: str = "",
        name_en: str = "",
    ) -> tuple[str, str]:
        """Normalize and add or IoU-merge a dungeon layout mask into the library.

        Returns `("added" | "merged", variant_id)`.
        """
        if not slug or not _SAFE_SLUG_RE.match(slug):
            slug = _slugify(slug) or "unknown_dungeon"
        norm_res = normalize_mask(mask, size=TEMPLATE_SIZE)
        if norm_res is None:
            raise ValueError("Empty dungeon mask")
        norm_mask, _bbox, _scale = norm_res

        with self._lock:
            dungeons = self._manifest.setdefault("dungeons", {})
            cat = DUNGEON_CATALOG.get(slug, (slug, slug))
            entry = dungeons.setdefault(slug, {
                "name_zh": name_zh or cat[0],
                "name_en": name_en or cat[1],
                "variants": [],
            })
            if name_zh and not entry.get("name_zh"):
                entry["name_zh"] = name_zh
            if name_en and not entry.get("name_en"):
                entry["name_en"] = name_en

            variants = entry.setdefault("variants", [])
            best_idx = -1
            best_iou = 0.0
            for idx, var in enumerate(variants):
                vid = str(var.get("id") or "")
                existing = self._load_mask_locked(slug, vid)
                if existing is None:
                    continue
                iou, containment = _compute_iou_and_containment(norm_mask, existing)
                if (iou >= _MERGE_IOU or containment >= _MERGE_CONTAINMENT) and iou >= best_iou:
                    best_iou = iou
                    best_idx = idx

            if best_idx >= 0:
                var = variants[best_idx]
                vid = str(var["id"])
                existing = self._load_mask_locked(slug, vid)
                merged = cv2.bitwise_or(existing, norm_mask) if existing is not None else norm_mask
                self._save_mask_locked(slug, vid, merged)
                var["samples"] = int(var.get("samples", 1)) + 1
                var["coverage"] = round(float((merged > 0).mean()), 4)
                var["phash"] = compute_phash(merged)
                var["updated_at"] = int(time.time())
                self._save_manifest_locked()
                return "merged", vid

            digest = hashlib.sha1(norm_mask.tobytes()).hexdigest()[:8]
            vid = f"v_{digest}"
            suffix = 1
            existing_ids = {str(v.get("id")) for v in variants}
            while vid in existing_ids:
                vid = f"v_{digest}_{suffix}"
                suffix += 1
            self._save_mask_locked(slug, vid, norm_mask)
            variants.append({
                "id": vid,
                "phash": compute_phash(norm_mask),
                "coverage": round(float((norm_mask > 0).mean()), 4),
                "samples": 1,
                "updated_at": int(time.time()),
            })
            self._save_manifest_locked()
            return "added", vid

    def export_pack(self, zip_path: Path | str) -> int:
        """Export manifest.json and all variant PNGs to a portable zip pack."""
        target = Path(zip_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        exported = 0
        with self._lock:
            manifest_bytes = json.dumps(self._manifest, ensure_ascii=False, indent=2).encode("utf-8")
            with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("manifest.json", manifest_bytes)
                for slug, entry in self._manifest.get("dungeons", {}).items():
                    if not _SAFE_SLUG_RE.match(slug):
                        continue
                    for var in entry.get("variants") or ():
                        vid = str(var.get("id") or "")
                        if not _SAFE_VARIANT_RE.match(vid):
                            continue
                        path = self._variant_path(slug, vid)
                        if path.is_file():
                            zf.write(path, arcname=f"{slug}/{vid}.png")
                            exported += 1
        return exported

    def import_pack(self, zip_path: Path | str) -> tuple[int, int]:
        """Safely validate and merge a dungeon template zip pack into the library."""
        source = Path(zip_path)
        added = merged = 0
        with zipfile.ZipFile(source, "r") as zf:
            names = zf.namelist()
            safe_map: dict[str, str] = {}
            for raw_name in names:
                safe = _safe_zip_member(raw_name)
                if safe is None:
                    raise ValueError(f"Unsafe zip member path: {raw_name}")
                safe_map[safe.as_posix()] = raw_name
            if "manifest.json" not in safe_map:
                raise ValueError("Dungeon pack is missing manifest.json")
            manifest_data = json.loads(zf.read(safe_map["manifest.json"]).decode("utf-8"))
            if not isinstance(manifest_data, dict) or not isinstance(manifest_data.get("dungeons"), dict):
                raise ValueError("Invalid dungeon pack manifest")
            for slug, entry in manifest_data["dungeons"].items():
                if not _SAFE_SLUG_RE.match(str(slug)) or not isinstance(entry, dict):
                    continue
                name_zh = str(entry.get("name_zh") or "")
                name_en = str(entry.get("name_en") or "")
                for var in entry.get("variants") or ():
                    if not isinstance(var, dict):
                        continue
                    vid = str(var.get("id") or "")
                    if not _SAFE_VARIANT_RE.match(vid):
                        continue
                    arc = f"{slug}/{vid}.png"
                    if arc not in safe_map:
                        continue
                    raw = np.frombuffer(zf.read(safe_map[arc]), dtype=np.uint8)
                    img = cv2.imdecode(raw, cv2.IMREAD_GRAYSCALE)
                    if img is None or not np.any(img):
                        continue
                    action, _ = self.record_mask(slug, img, name_zh=name_zh, name_en=name_en)
                    if action == "added":
                        added += 1
                    else:
                        merged += 1
        return added, merged


def _default_winrt_ocr(crop_bgr: np.ndarray) -> str | None:
    """Best-effort Windows built-in WinRT OCR helper; returns None if unavailable."""
    if sys.platform != "win32" or crop_bgr is None or crop_bgr.size == 0:
        return None
    temp_path = None
    try:
        gray = cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2GRAY)
        scaled = cv2.resize(gray, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
        ok, buf = cv2.imencode(".png", scaled)
        if not ok:
            return None
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as handle:
            handle.write(buf.tobytes())
            temp_path = Path(handle.name)
        escaped = str(temp_path).replace("'", "''")
        ps_script = (
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
            "$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]; "
            "$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]; "
            "$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]; "
            "$op = [Windows.Storage.StorageFile]::GetFileFromPathAsync('" + escaped + "'); "
            "$f = [System.WindowsRuntimeSystemExtensions]::AsTask($op).GetAwaiter().GetResult(); "
            "$s = [System.WindowsRuntimeSystemExtensions]::AsTask($f.OpenAsync([Windows.Storage.FileAccessMode]::Read)).GetAwaiter().GetResult(); "
            "$d = [System.WindowsRuntimeSystemExtensions]::AsTask([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s)).GetAwaiter().GetResult(); "
            "$b = [System.WindowsRuntimeSystemExtensions]::AsTask($d.GetSoftwareBitmapAsync()).GetAwaiter().GetResult(); "
            "$e = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages(); "
            "if ($e) { $r = [System.WindowsRuntimeSystemExtensions]::AsTask($e.RecognizeAsync($b)).GetAwaiter().GetResult(); Write-Output $r.Text }"
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=3.5,
            encoding="utf-8",
            errors="ignore",
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            return None
        text = _clean_ocr_text(proc.stdout)
        return text or None
    except Exception:
        return None
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink(missing_ok=True)
            except OSError:
                pass


class DungeonNameReader:
    """Rate-limited async reader for the dungeon/zone title above the minimap."""

    def __init__(self, ocr_fn: Callable[[np.ndarray], str | None] | None = None, interval: float = _OCR_INTERVAL):
        self._ocr_fn = ocr_fn if ocr_fn is not None else _default_winrt_ocr
        self._interval = float(interval)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dungeon-ocr")
        self._lock = threading.Lock()
        self._last_submit = float("-inf")
        self._pending = None
        self._current: tuple[str, str, str] | None = None

    @property
    def current(self) -> tuple[str, str, str] | None:
        with self._lock:
            return self._current

    def reset(self) -> None:
        with self._lock:
            self._last_submit = float("-inf")
            self._current = None

    def close(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def title_crop(frame_bgra: np.ndarray) -> np.ndarray | None:
        if frame_bgra is None or frame_bgra.ndim != 3 or frame_bgra.shape[2] < 3:
            return None
        h, w = frame_bgra.shape[:2]
        x0 = max(0, w - round(0.30 * h))
        x1 = max(x0 + 1, w - round(0.015 * h))
        y0 = max(0, round(0.008 * h))
        y1 = max(y0 + 1, round(0.044 * h))
        return frame_bgra[y0:y1, x0:x1, :3].copy()

    def feed(self, frame_bgra: np.ndarray, now: float) -> tuple[str, str, str] | None:
        with self._lock:
            if self._pending is not None and not self._pending.done():
                return self._current
            if (now - self._last_submit) < self._interval:
                return self._current
            crop = self.title_crop(frame_bgra)
            if crop is None:
                return self._current
            self._last_submit = now
            self._pending = self._executor.submit(self._run_ocr, crop)
            return self._current

    def _run_ocr(self, crop: np.ndarray) -> None:
        try:
            text = self._ocr_fn(crop)
            matched = match_dungeon_name(text) if text else None
            if matched is not None:
                with self._lock:
                    self._current = matched
        except Exception:
            logging.debug("Dungeon OCR failed", exc_info=True)


@dataclass
class _MatchResult:
    slug: str
    variant_id: str
    confidence_pct: int
    variant_count: int
    polygons: tuple[tuple[float, ...], ...]


class DungeonTracker:
    """Async orchestrator connecting DungeonLibrary, DungeonNameReader, and Tab map matching."""

    def __init__(
        self,
        library: DungeonLibrary,
        name_reader: DungeonNameReader | None = None,
        *,
        match_interval: float = _MATCH_INTERVAL,
        auto_capture: bool = True,
        auto_capture_stable: float = AUTO_CAPTURE_STABLE_SECONDS,
        auto_capture_cooldown: float = AUTO_CAPTURE_COOLDOWN,
    ):
        self.library = library
        self.name_reader = name_reader if name_reader is not None else DungeonNameReader()
        self.match_interval = float(match_interval)
        self._auto_capture = bool(auto_capture)
        self._auto_capture_stable = float(auto_capture_stable)
        self._auto_capture_cooldown = float(auto_capture_cooldown)
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dungeon-match")
        self._lock = threading.Lock()
        self._pending = None
        self._generation = 0
        self._last_match_at = float("-inf")
        self._latest_mask: np.ndarray | None = None
        self._latest_origin: tuple[int, int] = (0, 0)
        self._latest_result: _MatchResult | None = None
        self._feedback: tuple[str, float] | None = None
        self._stable_since: float | None = None
        self._stable_phash: str | None = None
        self._stable_area: int = 0
        self._last_auto_at = float("-inf")
        self._last_auto_area = 0
        self._last_auto_slug: str | None = None

    def set_auto_capture(self, enabled: bool) -> None:
        with self._lock:
            self._auto_capture = bool(enabled)
            if not self._auto_capture:
                self._stable_since = None
                self._stable_phash = None
                self._stable_area = 0

    def reset(self) -> None:
        with self._lock:
            self._generation += 1
            self._last_match_at = float("-inf")
            self._latest_mask = None
            self._latest_result = None
            self._stable_since = None
            self._stable_phash = None
            self._stable_area = 0
            if self._pending is not None and self._pending.cancel():
                self._pending = None

    def close(self) -> None:
        self.reset()
        self.name_reader.close()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _run_match(
        self,
        generation: int,
        explored_mask: np.ndarray,
        origin: tuple[int, int],
        hint_slug: str | None,
    ) -> None:
        candidates = self.library.get_variants(hint_slug) if hint_slug else []
        if not candidates:
            candidates = self.library.get_variants(None)
        if not candidates:
            with self._lock:
                if generation == self._generation:
                    self._latest_result = None
            return

        best = None
        for slug, vid, _name_zh, tpl_mask in candidates:
            alignment = match_partial_to_template(explored_mask, tpl_mask)
            if alignment is None:
                continue
            score = alignment[0]
            if best is None or score > best[0]:
                best = (score, slug, vid, tpl_mask, alignment)

        if best is None:
            with self._lock:
                if generation == self._generation:
                    self._latest_result = None
            return

        score, slug, vid, tpl_mask, alignment = best
        polygons = predict_unexplored_polygons(explored_mask, origin, tpl_mask, alignment)
        _zh, _en, count = self.library.dungeon_info(slug)
        conf_pct = max(0, min(100, int(round(score * 100))))
        result = _MatchResult(
            slug=slug,
            variant_id=vid,
            confidence_pct=conf_pct,
            variant_count=count,
            polygons=polygons,
        )
        with self._lock:
            if generation == self._generation:
                self._latest_result = result

    def _run_auto_capture(
        self,
        generation: int,
        slug: str,
        name_zh: str,
        name_en: str,
        mask: np.ndarray,
        origin: tuple[int, int],
        english: bool,
        now: float,
    ) -> None:
        try:
            action, _vid = self.library.record_mask(slug, mask, name_zh=name_zh, name_en=name_en)
        except Exception:
            logging.warning("Auto-capture dungeon mask failed for %s", slug, exc_info=True)
            return
        label = name_en if english else name_zh
        msg = (
            f"{'Auto-saved' if action == 'added' else 'Auto-merged'}: {label}"
            if english
            else f"{'已自动收录' if action == 'added' else '已自动补全'}：{label}"
        )
        with self._lock:
            if generation == self._generation:
                self._feedback = (msg, now + 3.0)
        self._run_match(generation, mask, origin, slug)

    def update(
        self,
        frame_bgra: np.ndarray,
        now: float,
        *,
        world_visible: bool = False,
        sidebar_open: bool = False,
        hud_active: bool = False,
        english: bool = False,
    ) -> tuple | None:
        """Process a frame and return a hashable overlay snapshot when on a Dungeon Tab Map."""
        if world_visible or sidebar_open:
            return None
        if hud_active:
            self.name_reader.feed(frame_bgra, now)
            return None

        extracted = extract_dungeon_map_mask(frame_bgra)
        if extracted is None:
            return None
        mask, (rx0, ry0, rw, rh) = extracted
        explored_area = int((mask > 0).sum())
        explored_ratio = explored_area / max(1, rw * rh)
        name_info = self.name_reader.current
        phash = compute_phash(mask) if (name_info is not None and explored_ratio >= AUTO_CAPTURE_MIN_RATIO) else None

        with self._lock:
            self._latest_mask = mask
            self._latest_origin = (rx0, ry0)
            pending_free = self._pending is None or self._pending.done()
            triggered_auto = False

            if self._auto_capture and name_info is not None and explored_ratio >= AUTO_CAPTURE_MIN_RATIO and phash is not None:
                slug, zh, en = name_info
                area_stable = (
                    self._stable_phash == phash
                    and self._stable_area > 0
                    and abs(explored_area - self._stable_area) / self._stable_area <= 0.05
                )
                if area_stable and self._stable_since is not None:
                    stable_elapsed = now - self._stable_since
                else:
                    self._stable_since = now
                    self._stable_phash = phash
                    self._stable_area = explored_area
                    stable_elapsed = 0.0

                if pending_free and stable_elapsed >= self._auto_capture_stable:
                    new_dungeon = slug != self._last_auto_slug
                    cooldown_ok = (now - self._last_auto_at) >= self._auto_capture_cooldown
                    growth_ok = (
                        self._last_auto_area <= 0
                        or explored_area >= self._last_auto_area * AUTO_CAPTURE_GROWTH_RATIO
                    )
                    if new_dungeon or cooldown_ok or growth_ok:
                        self._last_auto_at = now
                        self._last_auto_area = explored_area
                        self._last_auto_slug = slug
                        self._last_match_at = now
                        gen = self._generation
                        self._pending = self._executor.submit(
                            self._run_auto_capture,
                            gen, slug, zh, en, mask.copy(), (rx0, ry0), english, now,
                        )
                        triggered_auto = True
                        pending_free = False
            else:
                self._stable_since = None
                self._stable_phash = None
                self._stable_area = 0

            if not triggered_auto and pending_free and (now - self._last_match_at) >= self.match_interval:
                self._last_match_at = now
                gen = self._generation
                hint_slug = name_info[0] if name_info else None
                self._pending = self._executor.submit(
                    self._run_match, gen, mask.copy(), (rx0, ry0), hint_slug,
                )
            res = self._latest_result
            fb = self._feedback
            if fb is not None and now >= fb[1]:
                self._feedback = None
                fb = None

        name_info = self.name_reader.current
        if res is not None:
            zh, en, count = self.library.dungeon_info(res.slug)
            label = en if english else zh
            vid = res.variant_id
            conf = res.confidence_pct
            polygons = res.polygons
        elif name_info is not None:
            slug, zh, en = name_info
            label = en if english else zh
            _lzh, _len, count = self.library.dungeon_info(slug)
            vid = ""
            conf = 0
            polygons = ()
        else:
            label = "Dungeon" if english else "地下城"
            vid = ""
            conf = 0
            count = self.library.total_variants()
            polygons = ()

        status_msg = fb[0] if fb is not None else ""
        return (label, vid, conf, count, polygons, status_msg)

    def capture_latest(self, *, english: bool = False) -> tuple[str, str] | None:
        """Record the most recently seen Dungeon Tab Map mask into the library."""
        with self._lock:
            if self._latest_mask is None:
                return None
            mask = self._latest_mask.copy()
            origin = self._latest_origin
        name_info = self.name_reader.current
        if name_info is not None:
            slug, zh, en = name_info
        else:
            slug, zh, en = "unknown_dungeon", "未命名地下城", "Unknown Dungeon"
        action, vid = self.library.record_mask(slug, mask, name_zh=zh, name_en=en)
        label = en if english else zh
        msg = f"{'Saved' if action == 'added' else 'Merged'}: {label}" if english else (
            f"{'已收录' if action == 'added' else '已合并补全'}：{label}"
        )
        with self._lock:
            self._feedback = (msg, time.monotonic() + 3.0)
            self._last_match_at = float("-inf")
            gen = self._generation
            self._pending = self._executor.submit(self._run_match, gen, mask, origin, slug)
        return action, f"{label} ({vid})"
