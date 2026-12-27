"""Locate the hover item tooltip card so overlay labels can stay out of its way."""
import cv2
import numpy as np


def find_tooltip_box(pixels, cursor_x, cursor_y):
    """Locate a Diablo IV tooltip card adjacent to (cursor_x, cursor_y), even over dark UI."""
    h, w = pixels.shape[:2]
    if not (0 <= cursor_x < w and 0 <= cursor_y < h):
        return None
    # Downscale high-res ROIs to 720p scale (~6-9x fewer pixels at 2K/4K) before morphology.
    ds = min(1.0, 720.0 / float(h))
    orig_scale = h / 720.0
    pad_x = round(480 * orig_scale)
    pad_y = round(540 * orig_scale)

    x0 = max(0, cursor_x - pad_x)
    x1 = min(w, cursor_x + pad_x)
    y0 = max(0, cursor_y - pad_y)
    y1 = min(h, cursor_y + pad_y)
    roi = pixels[y0:y1, x0:x1, :3]
    if roi.size == 0:
        return None

    if ds < 0.99:
        rw = max(16, round(roi.shape[1] * ds))
        rh = max(16, round(roi.shape[0] * ds))
        roi_work = cv2.resize(roi, (rw, rh), interpolation=cv2.INTER_AREA)
        sx = roi_work.shape[1] / roi.shape[1]
        sy = roi_work.shape[0] / roi.shape[0]
        scale = (h * sy) / 720.0
        local_cx = round((cursor_x - x0) * sx)
        local_cy = round((cursor_y - y0) * sy)
    else:
        roi_work = roi
        sx = sy = 1.0
        scale = orig_scale
        local_cx = cursor_x - x0
        local_cy = cursor_y - y0

    min_w, max_w = round(165 * scale), round(440 * scale)
    min_h, max_h = round(90 * scale), round(650 * scale)
    bright = roi_work.max(axis=2)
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
            if not (by - round(95 * scale) <= local_cy <= by + bh + round(65 * scale)):
                continue
            horiz_gap = 0 if bx <= local_cx <= bx + bw else min(abs(local_cx - bx), abs(local_cx - (bx + bw)))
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
    return x0 + round(bx / sx), y0 + round(by / sy), round(bw / sx), round(bh / sy)


class TooltipBoxTracker:
    """Cursor-driven tooltip box locator with short-lived caching."""

    def __init__(self):
        self._last_box = None
        self._last_cursor = None
        self._next_scan = 0.0

    def reset(self):
        self._last_box = None
        self._last_cursor = None
        self._next_scan = 0.0

    @staticmethod
    def _still_valid(pixels, box):
        gx, gy, bw, bh = box
        h, w = pixels.shape[:2]
        if gx < 0 or gy < 0 or gx + bw > w or gy + bh > h or bw < 8 or bh < 8:
            return False
        crop = pixels[gy:gy + bh, gx:gx + bw, :3]
        return float(crop.max(axis=2).mean()) < 92

    def update(self, pixels, cursor_xy, now):
        """Return the tooltip box (x, y, w, h) near the cursor, or None."""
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
            self._next_scan = now
        box = self._last_box
        if moved or (box is not None and not self._still_valid(pixels, box)) or now >= self._next_scan:
            box = find_tooltip_box(pixels, cx, cy)
            self._next_scan = now + (0.60 if box is None else 0.25)
        self._last_box = box
        return box
