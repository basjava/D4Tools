"""Detect high-value Mythic/Unique ground loot labels during gameplay (F-08)."""
import cv2
import numpy as np


def detect_ground_loot(pixels):
    """Return overlay highlight tuples for Mythic (purple) or Unique (gold) ground labels."""
    if pixels is None or pixels.size == 0:
        return []
    h, w = pixels.shape[:2]
    scale = h / 720.0
    x0, x1 = round(0.10 * w), round(0.88 * w)
    y0, y1 = round(0.08 * h), round(0.76 * h)
    roi = pixels[y0:y1, x0:x1, :3]
    if roi.size == 0:
        return []

    b, g, r = (roi[:, :, idx].astype(np.int16) for idx in range(3))
    # Mythic Unique magenta-purple label text/trim.
    mythic_mask = ((r > 145) & (b > 165) & (g < 120) & (r - g > 45) & (b - g > 55)).astype(np.uint8)
    # Unique / Ancestral warm gold-tan label trim (narrow horizontal bar with dark interior).
    unique_mask = ((r > 155) & (g > 110) & (g < 185) & (b < 95) & (r - b > 70)).astype(np.uint8)

    k_w = max(9, round(18 * scale) | 1)
    k_h = max(3, round(4 * scale) | 1)
    kernel = np.ones((k_h, k_w), np.uint8)

    min_w, max_w = round(55 * scale), round(290 * scale)
    min_h, max_h = round(12 * scale), round(34 * scale)
    font_size = max(9, min(20, round(9.5 * scale)))

    markers = []
    for kind, mask, color in (
        ("mythic", mythic_mask, "#ef76ff"),
        ("unique", unique_mask, "#ffd24d"),
    ):
        closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        num, _labels, stats, _ = cv2.connectedComponentsWithStats(closed, connectivity=8)
        for idx in range(1, num):
            bx, by, bw, bh, area = (int(stats[idx, k]) for k in range(5))
            if not (min_w <= bw <= max_w and min_h <= bh <= max_h):
                continue
            if bw / max(1, bh) < 2.2 or area < bw * bh * 0.18:
                continue
            gx, gy = x0 + bx, y0 + by
            # Confirm it sits on a dark Diablo IV ground label backdrop rather than bright VFX.
            patch = roi[by:by + bh, bx:bx + bw]
            dark_fraction = float((patch.max(axis=2) < 55).mean())
            if dark_fraction < 0.35:
                continue
            markers.append((gx - 2, gy - 2, font_size, ("loot", bw + 4, bh + 4, color, kind)))
            if len(markers) >= 6:
                return markers
    return markers
