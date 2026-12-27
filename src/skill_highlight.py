"""Register a skill tree's square skill icons to planner coordinates."""
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from res_scale import game_viewport


def unchanged_fraction(first, second):
    """Return the fraction of textured 12x12 tiles that stayed pixel-aligned."""
    diff = cv2.absdiff(first, second).astype(np.float32)
    base = first.astype(np.float32)
    detail = np.abs(base - cv2.GaussianBlur(base, (5, 5), 0))
    tile_diff = cv2.resize(diff, (12, 12), interpolation=cv2.INTER_AREA)
    tile_detail = cv2.resize(detail, (12, 12), interpolation=cv2.INTER_AREA)
    textured = tile_detail > 2.0
    if int(textured.sum()) < 8:
        textured = np.ones_like(tile_diff, dtype=bool)
    return float((tile_diff[textured] < 3.5).mean())


class SkillTracking:
    """Keep a verified alignment through momentary icon occlusion."""

    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="skill-tree")
        self.pending = None
        self.reset()

    def reset(self):
        self.generation = object()
        self.transform = None
        self.last_match = float("-inf")
        self.next_search = 0
        self.search_all = False
        self.reference = None

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def view(image, sidebar):
        left, top, right, bottom = bounds(image.shape[1], image.shape[0], sidebar)
        return cv2.resize(image[top:bottom, left:right], (192, 160),
                          interpolation=cv2.INTER_AREA).astype(np.float32)

    def update(self, image, nodes, sidebar, now):
        current = self.view(image, sidebar)
        if self.pending is not None and self.pending[0].done():
            future, generation, reference, scale = self.pending
            self.pending = None
            match = future.result()
            if generation is self.generation:
                if match is not None:
                    self.transform = match
                    self.last_match = now
                    self.reference = reference
                    self.search_all = False
                else:
                    self.search_all = True
                    self.next_search = now + (.10 if scale else .30)

        if self.pending is None and now >= self.next_search:
            scale = self.transform[1] if self.transform and not self.search_all else None
            future = self.executor.submit(register, image, nodes, scale, sidebar)
            self.pending = future, self.generation, current, scale
            # Keep the worker free while a verified tree transform is holding.
            self.next_search = now + (.22 if scale is not None else .06)

        if self.transform is not None:
            shift, response = cv2.phaseCorrelate(self.reference, current)
            if response > .52 and max(abs(delta) for delta in shift) < 20:
                left, top, right, bottom = bounds(image.shape[1], image.shape[0], sidebar)
                quality, scale, offset = self.transform
                movement = np.asarray((shift[0] * (right-left) / current.shape[1],
                                       shift[1] * (bottom-top) / current.shape[0]))
                if np.linalg.norm(movement) < 1.5:
                    return self.transform
                return quality, scale, offset + movement
            if unchanged_fraction(self.reference, current) >= .14:
                return self.transform
            if now - self.last_match <= .8:
                return self.transform
            self.transform = None
            self.next_search = min(self.next_search, now)
        return None


def skill_centers(image, half, sidebar=False):
    h, w = image.shape
    gx = np.abs(cv2.Sobel(image, cv2.CV_32F, 1, 0))
    gy = np.abs(cv2.Sobel(image, cv2.CV_32F, 0, 1))
    length = 2 * half - 3
    horizontal = cv2.blur(gy, (length, 1))
    vertical = cv2.blur(gx, (1, length))
    # Allow the border to span a few pixels at different render scales.
    horizontal = cv2.dilate(horizontal, np.ones((3, 1), np.uint8))
    vertical = cv2.dilate(vertical, np.ones((1, 3), np.uint8))
    score = np.minimum.reduce([
        np.roll(horizontal, half, axis=0), np.roll(horizontal, -half, axis=0),
        np.roll(vertical, half, axis=1), np.roll(vertical, -half, axis=1),
    ])
    left, top, right, bottom = bounds(w, h, sidebar)
    score[:top] = 0
    score[bottom:] = 0
    score[:, :left] = 0
    score[:, right:] = 0
    peaks = []
    for _ in range(30):
        _, value, _, (x, y) = cv2.minMaxLoc(score)
        if value < 55:
            break
        peaks.append((x, y))
        score[max(0,y-half):y+half+1,max(0,x-half):x+half+1] = 0
    return np.asarray(peaks, dtype=np.float32).reshape(-1, 2)


def ability_viewport(frame):
    """Exclude symmetric black bars when a window contains a letterboxed 16:9 view."""
    height, width = frame.shape[:2]
    view, (_, top, _, _) = game_viewport(frame, (0, 0, width, height))
    return view, top


def ability_x(width, height, fraction, sidebar):
    """Map a 16:9 reference position to a right-aligned sidebar or centered tab bar."""
    anchor = 1.0 if sidebar else .5
    return round(width * anchor + (fraction - anchor) * height * 16 / 9)


def bounds(width, height, sidebar):
    left, top, right, bottom = (.65, .22, .977, .928) if sidebar else (.07, .12, .81, .89)
    if sidebar:
        return (max(0, ability_x(width, height, left, True)), int(top * height),
                ability_x(width, height, right, True), int(bottom * height))
    return int(left * width), int(top * height), int(right * width), int(bottom * height)


def _red_fraction(patch):
    blue, green, red = (patch[:, :, i].astype(np.int16) for i in range(3))
    return float(np.mean((red > 55) & (red > green * 1.65) & (red > blue * 1.65)))


def _luma_stats(patch):
    lum = patch[:, :, 2] * 0.299 + patch[:, :, 1] * 0.587 + patch[:, :, 0] * 0.114
    return float(lum.mean()), float(np.percentile(lum, 90))


def _has_tab_gap(patch, min_cols):
    """Return True if a dark non-red vertical separator exists inside the tab gap band."""
    if patch.size == 0 or patch.shape[1] < min_cols:
        return False
    blue, green, red = (patch[:, :, i].astype(np.int16) for i in range(3))
    col_red = np.mean((red > 55) & (red > green * 1.65) & (red > blue * 1.65), axis=0)
    col_lum = np.mean(red * 0.299 + green * 0.587 + blue * 0.114, axis=0)
    ok = (col_red < .08) & (col_lum < 55)
    run = 0
    for valid in ok:
        if valid:
            run += 1
            if run >= min_cols:
                return True
        else:
            run = 0
    return False


def abilities_tab_active(frame, target, sidebar=False):
    """Return True only when the Abilities panel's Skill/Paragon tab pair is visible."""
    if frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 40 or frame.shape[1] < 40:
        return False
    height, width = frame.shape[:2]
    if sidebar:
        y0, y1 = .079, .120
        boxes = {
            "skill": (.776, y0, .815, y1),
            "paragon": (.829, y0, .860, y1),
            "gap": (.812, y0, .833, y1),
            "left": (.670, y0, .745, y1),
            "right": (.875, y0, .950, y1),
        }
    else:
        y0, y1 = .019, .057
        boxes = {
            "skill": (.460, y0, .496, y1),
            "paragon": (.511, y0, .540, y1),
            "gap": (.493, y0, .513, y1),
            "left": (.350, y0, .425, y1),
            "right": (.565, y0, .640, y1),
        }

    def crop(box):
        x0 = ability_x(width, height, box[0], sidebar)
        x1 = ability_x(width, height, box[2], sidebar)
        return frame[round(height * box[1]):round(height * box[3]),
                     max(0, x0):max(0, x1)]

    active = crop(boxes[target])
    sibling = crop(boxes["paragon" if target == "skill" else "skill"])
    gap = crop(boxes["gap"])
    left = crop(boxes["left"])
    right = crop(boxes["right"])
    if any(p.size == 0 for p in (active, sibling, gap, left, right)):
        return False

    if _red_fraction(active) <= .35:
        return False
    s_lum, s_p90 = _luma_stats(sibling)
    # Before level 70 the disabled Paragon label is dim and wider.
    # Require the shifted red skill tab and its dark separator as well.
    if target == "skill" and 12 <= s_lum < 30 and s_p90 >= 55:
        shift = .018
        x0, _, x1, _ = boxes["skill"]
        shifted = crop((x0 - shift, y0, x1 - shift, y1))
        separator = crop((x1 - .010, y0, x1 - .004, y1))
        if not shifted.size or not separator.size or _red_fraction(shifted) < .45:
            return False
        if _red_fraction(separator) >= .08 or _luma_stats(separator)[0] >= 45:
            return False
    elif not (30 <= s_lum <= 115) or s_p90 < 55:
        return False
    if _red_fraction(sibling) >= .08:
        return False
    min_gap_cols = max(2, round(height * .004))
    if not _has_tab_gap(gap, min_gap_cols):
        return False
    for flank in (left, right):
        f_lum, f_p90 = _luma_stats(flank)
        if _red_fraction(flank) >= .06 or f_lum >= 34 or f_p90 >= 50:
            return False
    return True


def skill_tab_active(frame, sidebar):
    return abilities_tab_active(frame, "skill", sidebar)


def register(image, nodes, previous=None, sidebar=False):
    xy = np.asarray([node[1:3] for node in nodes if node[3]], dtype=np.float32)
    if len(xy) < 7:
        return None
    best = None
    minimum = 4 if sidebar else 7
    halves = (15, 17, 13, 11, 9, 19) if sidebar else (13, 11, 15, 9, 17, 19)
    if previous:
        halves = sorted(halves, key=lambda half: abs(half - previous * 34))[:2]
    # Cap peak icons so offset voting stays responsive on dense trees.
    peak_cap = 22 if sidebar else 30
    for half in halves:
        screen = skill_centers(image, half, sidebar)
        if len(screen) < minimum:
            continue
        if len(screen) > peak_cap:
            screen = screen[:peak_cap]
        scales = (previous,) if previous else np.arange(half/37, half/26, .012)
        for scale in scales:
            scaled = xy * scale
            # Sample a bounded set of icon→node offsets instead of every pairing.
            sample_nodes = xy if len(xy) <= 14 else xy[np.linspace(0, len(xy) - 1, 14, dtype=int)]
            sample_scaled = sample_nodes * scale
            offsets = (screen[:, None] - sample_scaled[None, :]).reshape(-1, 2)
            if len(offsets) > 180:
                offsets = offsets[np.linspace(0, len(offsets) - 1, 180, dtype=int)]
            predicted = scaled[None, :, :] + offsets[:, None, :]
            delta = predicted[:, :, None, :] - screen[None, None, :, :]
            distances = (delta * delta).sum(axis=3)
            nearest = distances.min(axis=2)
            votes = (nearest < 25).sum(axis=1)
            i = int(np.argmax(votes))
            if votes[i] < minimum:
                continue
            found = nearest[i] < 25
            points = screen[distances[i, found].argmin(axis=1)]
            if min(np.ptp(points, axis=0)) < 75:
                continue
            x = xy[found]
            centered = x - x.mean(axis=0)
            refined = float((centered * (points - points.mean(axis=0))).sum() / (centered**2).sum())
            offset = (points - x * refined).mean(axis=0)
            error = float(np.linalg.norm(x * refined + offset - points, axis=1).mean())
            quality = (int(votes[i]), -error)
            if best is None or quality > best[0]:
                best = quality, refined, offset
            if quality[0] >= (5 if sidebar else 9) and error < 2:
                return best
    return best


def target_markers(image, nodes, ranks, transform, sx, sy, sidebar=False):
    _, scale, (tx, ty) = transform
    h, w = image.shape
    left, top, right, bottom = bounds(w, h, sidebar)
    markers = []
    for node, x, y, anchor in nodes:
        radius = round(scale * (38 if anchor else 21) * min(sx, sy))
        inset = radius / min(sx, sy)
        rank = ranks.get(node, 0)
        x, y = x * scale + tx, y * scale + ty
        if (isinstance(rank, int) and rank > 0 and
                left + inset < x < right - inset and top + inset < y < bottom - inset):
            markers.append((x * sx, y * sy, radius, rank))
    return markers
