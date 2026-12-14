"""Align D2Core board layouts to the visible in-game Paragon grid."""
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

import cv2
import numpy as np

from skill_highlight import abilities_tab_active, unchanged_fraction


class ParagonTracking:
    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="paragon")
        self.pending = None
        self.reset()

    def reset(self):
        self.generation = object()
        self.image = None
        self.markers = []
        self.next_search = 0

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def same_view(first, second, sidebar):
        if first is None:
            return False
        x, y, right, bottom = board_bounds(first.shape, sidebar)
        return unchanged_fraction(first[y:bottom, x:right], second[y:bottom, x:right]) >= .72

    @staticmethod
    def still_aligned(first, second, sidebar):
        if first is None:
            return False
        x, y, right, bottom = board_bounds(first.shape, sidebar)
        return unchanged_fraction(first[y:bottom, x:right], second[y:bottom, x:right]) >= .14

    def update(self, image, boards, now, sidebar):
        if self.pending is not None and self.pending[0].done():
            future, generation, reference = self.pending
            self.pending = None
            marks = future.result()
            if generation is self.generation and (
                self.same_view(reference, image, sidebar)
                or (marks and self.still_aligned(reference, image, sidebar))
            ):
                if marks or not self.still_aligned(self.image, image, sidebar):
                    self.image, self.markers = reference, marks
        displayed = self.markers
        changed = bool(self.markers and not self.same_view(self.image, image, sidebar))
        if changed:
            x, y, right, bottom = board_bounds(image.shape, sidebar)
            previous = self.image[y:bottom, x:right].astype(np.float32)
            current = image[y:bottom, x:right].astype(np.float32)
            shift, response = cv2.phaseCorrelate(previous, current)
            if response > .6 and max(abs(delta) for delta in shift) < 35:
                displayed = [(px+shift[0], py+shift[1], radius)
                             for px, py, radius in self.markers
                             if x+radius < px+shift[0] < right-radius
                             and y+radius < py+shift[1] < bottom-radius]
            elif self.still_aligned(self.image, image, sidebar):
                changed = False
            else:
                self.image, self.markers = None, []
                displayed = []
        if self.pending is None and (not self.markers or changed) and now >= self.next_search:
            self.pending = self.executor.submit(locate_boards, image, boards, sidebar), self.generation, image
            # Hold longer between searches once a board lock is stable.
            self.next_search = now + (.12 if not self.markers else .55)
        return displayed


def rotate_cell(row, column, turns):
    for _ in range(turns % 4):
        row, column = column, 20 - row
    return row, column


def prepare_board(board, rows):
    rotation = int(board.get("rotation") or 0) % 4
    cells, targets = set(), set()
    for y, row in enumerate(rows):
        for x, value in enumerate(row.split(",")):
            if value:
                cells.add(rotate_cell(y, x, rotation))
    for key in board["nodes"]:
        parts = key.split("_", 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            cell = rotate_cell(int(parts[0]), int(parts[1]), rotation)
            if cell in cells:
                targets.add(cell)
    return tuple(sorted(cells)), tuple(sorted(targets))


def board_bounds(shape, sidebar):
    h, w = shape[:2]
    x, y, right, bottom = (.65, .22, .986, .785) if sidebar else (.205, .07, .98, .94)
    return round(w*x), round(h*y), round(w*right), round(h*bottom)


@lru_cache(maxsize=256)
def _board_template(cells, step):
    ys, xs = zip(*cells)
    y0, x0 = min(ys), min(xs)
    occupied = np.zeros((round((max(ys) - y0) * step) + 1,
                         round((max(xs) - x0) * step) + 1), np.float32)
    for y, x in cells:
        occupied[round((y - y0) * step), round((x - x0) * step)] = 1
    return x0, y0, occupied


@lru_cache(maxsize=256)
def _visible_counts(ch, cw, pad, cells, step):
    _x0, _y0, occupied = _board_template(cells, step)
    if occupied.shape[0] > ch + 2 * pad or occupied.shape[1] > cw + 2 * pad:
        return None
    visible = np.zeros((ch + 2 * pad, cw + 2 * pad), dtype=np.float32)
    visible[pad:pad + ch, pad:pad + cw] = 1
    return cv2.matchTemplate(visible, occupied, cv2.TM_CCORR)


def locate_boards(gray, boards, sidebar=False):
    left, top, right, bottom = board_bounds(gray.shape, sidebar)
    crop = gray[top:bottom, left:right]
    image = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 6)).apply(crop)
    smooth = cv2.medianBlur(image, 3)
    passes = ((5, 2, 4, 6), (7, 3, 7, 8), (7, 6, 10, 12), (7, 9, 15, 12))
    circles = [cv2.HoughCircles(smooth, cv2.HOUGH_GRADIENT, 1, min_dist, param1=68,
                                param2=threshold, minRadius=lo, maxRadius=hi)
               for min_dist, lo, hi, threshold in passes]
    groups = [group[0] for group in circles if group is not None]
    if not groups:
        return []
    ch, cw = crop.shape
    pad = 160
    markers = []
    best = [None for _ in boards]
    points = np.concatenate(groups)
    delta = np.abs(points[:, None, :2] - points[None, :, :2])
    gaps = np.concatenate((delta[:, :, 0][delta[:, :, 1] < 2],
                           delta[:, :, 1][delta[:, :, 0] < 2]))
    gaps = gaps[(gaps >= 6) & (gaps < 34)]
    if not len(gaps):
        return []
    weights = np.bincount(np.rint(gaps * 2).astype(int), minlength=70)
    pitches = sorted(range(12, 68), key=lambda k: weights[k], reverse=True)[:5]
    pitch_groups = [tuple(pitch / 2 + off for off in (0, -.25, .25)) for pitch in pitches]
    pitch_groups.append((12.25, 12.5, 12.75, 13.0))

    norm_boards = [(tuple(cells), targets) for cells, targets in boards]
    seen_steps = set()
    for step_group in pitch_groups:
        for step in step_group:
            if step in seen_steps or step <= 0:
                continue
            seen_steps.add(step)
            min_ratio, max_ratio = (.28, .52) if step < 9.5 else (.33, .49)
            matched_pts = points[(points[:, 2] >= step * min_ratio) & (points[:, 2] <= step * max_ratio)]
            if len(matched_pts) < 18:
                continue
            stamp_r = 2 if step < 9.5 else 3
            min_scores = 90 if step < 9.5 else 150
            scores = np.zeros((ch + 2 * pad, cw + 2 * pad), dtype=np.float32)
            for x, y, _radius in matched_pts:
                cv2.circle(scores, (round(x) + pad, round(y) + pad), stamp_r, 1, -1)
            if np.count_nonzero(scores) < min_scores:
                continue
            for i, (cells, targets) in enumerate(norm_boards):
                if not cells or not targets:
                    continue
                x0, y0, occupied = _board_template(cells, step)
                if any(a > b for a, b in zip(occupied.shape, scores.shape)):
                    continue
                hits = cv2.matchTemplate(scores, occupied, cv2.TM_CCORR)
                if float(hits.max()) < 17.0:
                    continue
                count = _visible_counts(ch, cw, pad, cells, step)
                if count is None:
                    continue
                quality = hits / np.maximum(count, 18)
                quality[(hits < 17) | (count < 18)] = 0
                _, ratio, _, (u, v) = cv2.minMaxLoc(quality)
                hits_at_peak = float(hits[v, u])
                confidence = ratio * min(1, hits_at_peak / 29)
                threshold = .53 if len(cells) < 90 else .55
                if ratio >= threshold and (best[i] is None or confidence > best[i][0]):
                    best[i] = confidence, step, u - pad - x0 * step + left, v - pad - y0 * step + top
        if any(best):
            break
    accepted = []
    candidates = sorted((match[0], i, match) for i, match in enumerate(best) if match is not None)
    for _, i, (_, step, x0, y0) in reversed(candidates):
        cells, targets = boards[i]
        projected = np.asarray([(x0+x*step, y0+y*step) for y,x in cells])
        overlaps = False
        for other in accepted:
            distance = projected[:, None, :] - other[None, :, :]
            if ((distance**2).sum(axis=2).min(axis=1) < (step*.55)**2).sum() >= 6:
                overlaps = True
                break
        if overlaps:
            continue
        accepted.append(projected)
        radius = step*.41
        for y, x in targets:
            px, py = x0+x*step, y0+y*step
            if left+radius < px < right-radius and top+radius < py < bottom-radius:
                markers.append((px,py,radius))
    return markers


def paragon_tab_active(frame, sidebar=False):
    return abilities_tab_active(frame, "paragon", sidebar)
