"""Session-cached Bag & Stash grid grey-out and score badges (F-09)."""
import numpy as np
import cv2


def bag_grid_bounds(width, height):
    """Return (x0, y0, x1, y1, rows, cols) for the right-side 3x11 equipment bag."""
    x0 = width - round(0.567 * height)
    x1 = width - round(0.017 * height)
    y0 = round(0.588 * height)
    y1 = round(0.752 * height)
    return x0, y0, x1, y1, 3, 11


def stash_grid_bounds(width, height):
    """Return (x0, y0, x1, y1, rows, cols) for the left-side 5x10 stash panel."""
    x0 = round(0.032 * height)
    x1 = round(0.512 * height)
    y0 = round(0.245 * height)
    y1 = round(0.555 * height)
    return x0, y0, x1, y1, 5, 10


def _cell_fingerprint(gray, x0, y0, x1, y1):
    patch = gray[y0:y1, x0:x1]
    if patch.size == 0:
        return None
    # Inset slightly to avoid edge-hover glow affecting the fingerprint.
    h, w = patch.shape
    dx, dy = max(1, w // 7), max(1, h // 7)
    inner = patch[dy:max(dy + 1, h - dy), dx:max(dx + 1, w - dx)]
    return cv2.resize(inner, (8, 8), interpolation=cv2.INTER_AREA).astype(np.int16)


class BagGridTracker:
    """Remember evaluated hover verdicts per grid slot until that slot's pixels change."""

    def __init__(self):
        self._cells = {}

    def reset(self):
        self._cells.clear()

    @staticmethod
    def _locate_cell(width, height, cx, cy):
        for name, bounds_fn in (("bag", bag_grid_bounds), ("stash", stash_grid_bounds)):
            x0, y0, x1, y1, rows, cols = bounds_fn(width, height)
            if x0 <= cx < x1 and y0 <= cy < y1:
                cw = (x1 - x0) / cols
                ch = (y1 - y0) / rows
                col = min(cols - 1, max(0, int((cx - x0) / cw)))
                row = min(rows - 1, max(0, int((cy - y0) / ch)))
                return (name, row, col), (
                    round(x0 + col * cw),
                    round(y0 + row * ch),
                    round(x0 + (col + 1) * cw),
                    round(y0 + (row + 1) * ch),
                )
        return None, None

    def record(self, gray, cursor_xy, evaluation):
        """Record a TooltipInspector verdict for the grid cell under cursor_xy."""
        if cursor_xy is None or evaluation is None or gray is None:
            return
        h, w = gray.shape[:2]
        key, rect = self._locate_cell(w, h, cursor_xy[0], cursor_xy[1])
        if key is None:
            return
        fp = _cell_fingerprint(gray, *rect)
        if fp is None:
            return
        self._cells[key] = (fp, evaluation["verdict"], evaluation["color"], evaluation.get("short", ""))

    def markers(self, gray, tooltip_box=None):
        """Return overlay markers for cached cells whose pixel fingerprints remain unchanged."""
        if not self._cells or gray is None:
            return []
        h, w = gray.shape[:2]
        scale = h / 720.0
        font_size = max(8, min(20, round(8.5 * scale)))
        out = []
        stale = []
        for (grid_name, row, col), (saved_fp, verdict, color, short) in self._cells.items():
            bounds_fn = bag_grid_bounds if grid_name == "bag" else stash_grid_bounds
            x0, y0, x1, y1, rows, cols = bounds_fn(w, h)
            if x0 < 0 or x1 > w or y0 < 0 or y1 > h:
                stale.append((grid_name, row, col))
                continue
            cw = (x1 - x0) / cols
            ch = (y1 - y0) / rows
            rx0 = round(x0 + col * cw)
            ry0 = round(y0 + row * ch)
            rx1 = round(x0 + (col + 1) * cw)
            ry1 = round(y0 + (row + 1) * ch)
            if tooltip_box is not None:
                tx, ty, tw, th = tooltip_box
                # Do not draw over a cell currently occluded by an active tooltip popup.
                if not (rx1 <= tx or rx0 >= tx + tw or ry1 <= ty or ry0 >= ty + th):
                    continue
            cur_fp = _cell_fingerprint(gray, rx0, ry0, rx1, ry1)
            if cur_fp is None:
                stale.append((grid_name, row, col))
                continue
            mean_diff = float(np.abs(cur_fp - saved_fp).mean())
            centered_cur = cur_fp - cur_fp.mean()
            centered_saved = saved_fp - saved_fp.mean()
            shape_diff = float(np.abs(centered_cur - centered_saved).mean())
            if mean_diff > 14.0 or shape_diff > 9.0:
                stale.append((grid_name, row, col))
                continue
            if verdict == "junk":
                out.append((rx0 + 2, ry0 + 2, font_size, ("bag_grey", max(4, rx1 - rx0 - 4), max(4, ry1 - ry0 - 4))))
            elif short:
                out.append((rx0 + 2, ry0 + 2, font_size, ("bag_badge", max(4, rx1 - rx0 - 4), max(4, ry1 - ry0 - 4), color, short)))
        for key in stale:
            self._cells.pop(key, None)
        return out
