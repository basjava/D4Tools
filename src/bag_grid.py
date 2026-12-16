"""Session-cached Bag & Stash grid grey-out, score badges and rune icon labels (F-09)."""
import time

import numpy as np
import cv2

from res_scale import overlay_px

ICON_MATCH_THRESHOLD = 0.62
ICON_MATCH_MARGIN = 0.05
ICON_SCALES = (0.78, 0.85, 0.92, 1.0)
ICON_BATCH = 4
ICON_SHORTLIST = 4
ICON_COARSE_FLOOR = 0.4
ICON_RECHECK_SECONDS = 0.35
ICON_EMPTY_STD = 7.0
ICON_PANEL_MAX_LUMA = 110.0
RITUAL_COLOR = "#f0a24a"
INVOCATION_COLOR = "#c58cff"
WATCH_COLOR = "#ffd54a"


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
        font_size = overlay_px(h, 8.5, floor=8)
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


def _fingerprint_changed(current, saved):
    mean_diff = float(np.abs(current - saved).mean())
    shape_diff = float(np.abs((current - current.mean()) - (saved - saved.mean())).mean())
    return mean_diff > 14.0 or shape_diff > 9.0


def _grid_cells(width, height):
    for name, bounds_fn in (("bag", bag_grid_bounds), ("stash", stash_grid_bounds)):
        x0, y0, x1, y1, rows, cols = bounds_fn(width, height)
        if x0 < 0 or x1 > width or y0 < 0 or y1 > height or x1 - x0 < 20 or y1 - y0 < 20:
            continue
        cw = (x1 - x0) / cols
        ch = (y1 - y0) / rows
        for row in range(rows):
            for col in range(cols):
                yield (name, row, col), (
                    round(x0 + col * cw), round(y0 + row * ch),
                    round(x0 + (col + 1) * cw), round(y0 + (row + 1) * ch),
                )


class RuneIconScanner:
    """Recognise rune icons in bag/stash cells without hovering, caching per cell fingerprint."""

    def __init__(self, templates=()):
        self._templates = tuple(templates)
        self._prepared = {}
        self._cells = {}

    @property
    def ready(self):
        return bool(self._templates)

    def set_templates(self, templates):
        self._templates = tuple(templates)
        self._prepared.clear()
        self._cells.clear()

    def reset(self):
        self._cells.clear()

    def _scaled(self, side):
        cached = self._prepared.get(side)
        if cached is not None:
            return cached
        prepared = []
        for template in self._templates:
            image = cv2.resize(template.image, (side, side), interpolation=cv2.INTER_AREA)
            alpha = image[:, :, 3].astype(np.float32) / 255.0
            gray = cv2.cvtColor(image[:, :, :3], cv2.COLOR_BGR2GRAY).astype(np.float32)
            prepared.append((template, gray * alpha, 1.0 - alpha))
        self._prepared[side] = prepared
        return prepared

    def _score_side(self, patch_f, background, side, scores, only=None):
        if side > patch_f.shape[0] or side > patch_f.shape[1]:
            return
        for template, premultiplied, inverse in self._scaled(side):
            if only is not None and template.key not in only:
                continue
            composite = premultiplied + background * inverse
            result = cv2.matchTemplate(patch_f, composite, cv2.TM_CCOEFF_NORMED)
            score = float(np.nan_to_num(result.max(), nan=0.0, posinf=0.0, neginf=0.0))
            if score > scores.get(template.key, (-1.0, None))[0]:
                scores[template.key] = (score, template)

    def classify(self, gray, rect):
        """Return ``(template, score)`` for the best rune icon in ``rect`` or ``(None, score)``.

        A half-resolution pass over every template and scale shortlists candidates; only the
        shortlist is verified at full resolution.
        """
        x0, y0, x1, y1 = rect
        height, width = gray.shape[:2]
        cell_side = min(x1 - x0, y1 - y0)
        if cell_side < 16:
            return None, 0.0
        pad = max(2, round(cell_side * 0.06))
        px0, py0 = max(0, x0 - pad), max(0, y0 - pad)
        px1, py1 = min(width, x1 + pad), min(height, y1 + pad)
        patch = gray[py0:py1, px0:px1]
        if patch.shape[0] < 16 or patch.shape[1] < 16:
            return None, 0.0
        patch_f = patch.astype(np.float32)
        background = float(np.percentile(patch_f, 10))
        coarse_patch = cv2.resize(patch_f, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        coarse = {}
        for scale in ICON_SCALES:
            self._score_side(coarse_patch, background, max(8, round(cell_side * scale * 0.5)), coarse)
        shortlist = sorted(coarse.values(), key=lambda item: item[0], reverse=True)[:ICON_SHORTLIST]
        shortlist = {template.key for score, template in shortlist if score >= ICON_COARSE_FLOOR}
        if not shortlist:
            return None, 0.0
        fine = {}
        for scale in ICON_SCALES:
            self._score_side(patch_f, background, max(12, round(cell_side * scale)), fine, only=shortlist)
        if not fine:
            return None, 0.0
        ranked = sorted(fine.values(), key=lambda item: item[0], reverse=True)
        best_score, best = ranked[0]
        runner_up = ranked[1][0] if len(ranked) > 1 else -1.0
        if best_score < ICON_MATCH_THRESHOLD or best_score - runner_up < ICON_MATCH_MARGIN:
            return None, best_score
        return best, best_score

    def markers(self, gray, watched=frozenset(), english=False, tooltip_box=None, budget=ICON_BATCH):
        """Overlay markers for recognised rune cells; classifies at most ``budget`` changed cells per call."""
        if not self._templates or gray is None:
            return []
        height, width = gray.shape[:2]
        font_size = overlay_px(height, 7.5, floor=8)
        now = time.monotonic()
        out = []
        work_left = budget
        panel_ok = {}
        for key, rect in _grid_cells(width, height):
            rx0, ry0, rx1, ry1 = rect
            if tooltip_box is not None:
                tx, ty, tw, th = tooltip_box
                if not (rx1 <= tx or rx0 >= tx + tw or ry1 <= ty or ry0 >= ty + th):
                    continue
            grid = key[0]
            if grid not in panel_ok:
                bounds_fn = bag_grid_bounds if grid == "bag" else stash_grid_bounds
                gx0, gy0, gx1, gy1, _r, _c = bounds_fn(width, height)
                panel_ok[grid] = float(gray[gy0:gy1, gx0:gx1].mean()) <= ICON_PANEL_MAX_LUMA
            if not panel_ok[grid]:
                self._cells.pop(key, None)
                continue
            fingerprint = _cell_fingerprint(gray, *rect)
            if fingerprint is None:
                continue
            cached = self._cells.get(key)
            if cached is not None and not _fingerprint_changed(fingerprint, cached[0]):
                template = cached[1]
            else:
                if cached is not None and now - cached[2] < ICON_RECHECK_SECONDS:
                    continue
                if work_left <= 0:
                    continue
                if float(fingerprint.std()) < ICON_EMPTY_STD:
                    template = None
                else:
                    work_left -= 1
                    template, _score = self.classify(gray, rect)
                self._cells[key] = (fingerprint, template, now)
            if template is None:
                continue
            color = INVOCATION_COLOR if template.key.startswith("invocation/") else RITUAL_COLOR
            cell_w, cell_h = max(4, rx1 - rx0 - 4), max(4, ry1 - ry0 - 4)
            label = template.label(english)
            out.append((rx0 + 2, max(ry0 + 2, ry1 - font_size - 6), font_size, ("icon_label", color, label)))
            if template.key in watched:
                out.append((rx0 + 2, ry0 + 2, font_size, ("icon_watch", cell_w, cell_h)))
        return out
