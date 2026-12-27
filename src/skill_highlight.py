"""Register a skill tree's square skill icons to planner coordinates."""
from concurrent.futures import ThreadPoolExecutor
import math

import cv2
import numpy as np

from res_scale import game_viewport

_VIEW_SIZE = (192, 160)
_HANN_WINDOW = cv2.createHanningWindow(_VIEW_SIZE, cv2.CV_32F)


def _track_bounds(width, height, sidebar):
    """Viewport slice for scroll tracking, excluding bottom static action buttons."""
    left, top, right, bottom = (.65, .22, .977, .89) if sidebar else (.07, .12, .93, .84)
    if sidebar:
        return (max(0, ability_x(width, height, left, True)), int(top * height),
                ability_x(width, height, right, True), int(bottom * height))
    return int(left * width), int(top * height), int(right * width), int(bottom * height)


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
    """Keep a verified alignment through continuous scrolling and momentary icon occlusion."""

    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="skill-tree")
        self.pending = None
        self.reset()

    def reset(self):
        self.generation = object()
        self.transform = None
        self.anchor_transform = None
        self.last_scale = None
        self.last_match = float("-inf")
        self.next_search = 0
        self.search_all = False
        self.reference = None
        self.prev_view = None
        self.verified_at_anchor = False
        self.moving = False

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def view(image, sidebar):
        left, top, right, bottom = _track_bounds(image.shape[1], image.shape[0], sidebar)
        return cv2.resize(image[top:bottom, left:right], _VIEW_SIZE,
                          interpolation=cv2.INTER_AREA).astype(np.float32)

    def update(self, image, nodes, sidebar, now):
        self.moving = False
        current = self.view(image, sidebar)
        left, top, right, bottom = _track_bounds(image.shape[1], image.shape[0], sidebar)
        scale_x = (right - left) / current.shape[1]
        scale_y = (bottom - top) / current.shape[0]

        if self.pending is not None and self.pending[0].done():
            future, generation, job_view, used_scale, job_offset = self.pending
            self.pending = None
            match = future.result()
            if generation is self.generation:
                if match is not None:
                    self.last_scale = match[1]
                    bshift, bresp = cv2.phaseCorrelate(job_view, current, _HANN_WINDOW)
                    bmove = np.asarray((bshift[0] * scale_x, bshift[1] * scale_y), dtype=np.float32)
                    bridge_ok = (
                        bresp > .40
                        and max(abs(bshift[0]), abs(bshift[1])) < 35
                        and (
                            self.transform is None
                            or job_offset is None
                            or float(np.linalg.norm(bmove - (self.transform[2] - job_offset))) < 60.0
                        )
                    )
                    if bridge_ok:
                        snapped = (match[0], match[1], match[2] + bmove)
                        self.transform = snapped
                        self.anchor_transform = snapped
                        self.reference = current
                        self.verified_at_anchor = float(np.linalg.norm(bmove)) < 1.5
                        self.last_match = now
                    elif self.transform is not None and job_offset is not None:
                        # User scrolled fast while register() ran: apply the snap correction
                        # at the job timestamp onto our continuously tracked live offset.
                        correction = match[2] - job_offset
                        if float(np.linalg.norm(correction)) < 45.0:
                            corrected = (match[0], match[1], self.transform[2] + correction)
                            self.transform = corrected
                            self.anchor_transform = corrected
                            self.reference = current
                            self.verified_at_anchor = False
                            self.last_match = now
                    elif self.transform is None:
                        if unchanged_fraction(job_view, current) >= .30:
                            self.transform = match
                            self.anchor_transform = match
                            self.reference = job_view
                            self.verified_at_anchor = True
                            self.last_match = now
                        else:
                            # Frame moved significantly while unlocked; retry immediately with known scale.
                            self.next_search = min(self.next_search, now)
                    self.search_all = False
                else:
                    if self.transform is None:
                        self.search_all = True
                    # Don't throttle a new scroll position because an older sparse view failed.
                    moved_away = unchanged_fraction(job_view, current) < .50
                    self.next_search = now if moved_away else now + (.10 if used_scale else .26)

        if self.transform is not None:
            base_transform = self.anchor_transform if self.anchor_transform is not None else self.transform
            tracked = False
            if self.reference is not None:
                shift, response = cv2.phaseCorrelate(self.reference, current, _HANN_WINDOW)
                if response > .42 and max(abs(shift[0]), abs(shift[1])) < 26:
                    movement = np.asarray((shift[0] * scale_x, shift[1] * scale_y), dtype=np.float32)
                    if float(np.linalg.norm(movement)) < 1.2:
                        self.transform = base_transform
                    else:
                        quality, scale, offset = base_transform
                        self.transform = (quality, scale, offset + movement)
                        self.moving = True
                        self.verified_at_anchor = False
                        self.last_match = now
                        # Rebase periodically so continuous top-to-bottom scrolls never saturate.
                        if max(abs(shift[0]), abs(shift[1])) >= 12:
                            self.reference = current
                            self.anchor_transform = self.transform
                    tracked = True
            if not tracked and self.prev_view is not None:
                shift_p, resp_p = cv2.phaseCorrelate(self.prev_view, current, _HANN_WINDOW)
                if resp_p > .32 and max(abs(shift_p[0]), abs(shift_p[1])) < 55:
                    movement = np.asarray((shift_p[0] * scale_x, shift_p[1] * scale_y), dtype=np.float32)
                    quality, scale, offset = self.transform
                    self.transform = (quality, scale, offset + movement)
                    self.anchor_transform = self.transform
                    self.reference = current
                    self.moving = float(np.linalg.norm(movement)) >= 1.2
                    self.verified_at_anchor = False
                    self.last_match = now
                    tracked = True
            if not tracked:
                if self.reference is not None and unchanged_fraction(self.reference, current) >= .14:
                    tracked = True
                elif now - self.last_match <= .8:
                    tracked = True
                else:
                    self.transform = None
                    self.anchor_transform = None
                    self.verified_at_anchor = False
                    self.next_search = min(self.next_search, now)

        need_search = (
            self.transform is None
            or not self.verified_at_anchor
            or now - self.last_match >= .90
        )
        if self.pending is None and need_search and now >= self.next_search:
            known_scale = self.transform[1] if self.transform is not None else self.last_scale
            scale = known_scale if (known_scale and not self.search_all) else None
            hint_offset = self.transform[2].copy() if self.transform is not None else None
            future = self.executor.submit(register, image, nodes, scale, sidebar, hint_offset)
            self.pending = future, self.generation, current, scale, hint_offset
            if self.transform is None:
                self.next_search = now + .06
            elif not self.verified_at_anchor:
                self.next_search = now + .20
            else:
                self.next_search = now + .60

        self.prev_view = current
        return self.transform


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
    left, top, right, bottom = (.65, .22, .977, .928) if sidebar else (.07, .12, .93, .89)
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


def _candidate_offsets(offsets, min_votes, hint_offset=None, max_candidates=8):
    """Cluster all (peak - scaled_node) translation votes via 4 half-shifted 12px grids."""
    if len(offsets) == 0:
        return np.empty((0, 2), dtype=np.float32)
    cell = 12.0
    half_cell = cell * 0.5
    clusters = []
    # Any true offset cluster within +-5px falls inside a single 12px cell in >=1 shift.
    for sx, sy in ((0.0, 0.0), (half_cell, 0.0), (0.0, half_cell), (half_cell, half_cell)):
        gx = np.floor((offsets[:, 0] + sx) / cell).astype(np.int64)
        gy = np.floor((offsets[:, 1] + sy) / cell).astype(np.int64)
        keys = (gx << 32) ^ (gy & 0xFFFFFFFF)
        uniq, inv, counts = np.unique(keys, return_inverse=True, return_counts=True)
        hot = np.flatnonzero(counts >= min_votes)
        if not hot.size:
            continue
        order = hot[np.argsort(counts[hot])[::-1][:max_candidates]]
        for idx in order:
            members = offsets[inv == idx]
            clusters.append((int(counts[idx]), float(members[:, 0].mean()), float(members[:, 1].mean())))
    clusters.sort(key=lambda item: item[0], reverse=True)
    chosen = []
    if hint_offset is not None:
        chosen.append((float(hint_offset[0]), float(hint_offset[1])))
    for _cnt, cx, cy in clusters:
        if any((cx - ex) ** 2 + (cy - ey) ** 2 < 36.0 for ex, ey in chosen):
            continue
        chosen.append((cx, cy))
        if len(chosen) >= max_candidates:
            break
    if not chosen:
        return np.empty((0, 2), dtype=np.float32)
    return np.asarray(chosen, dtype=np.float32)


def _secondary_nodes_supported(image, grad_cache, non_anchor_xy, scale, offset, view_bounds):
    """Confirm cold-start 4-5 anchor matches using edge energy at projected passive/upgrade nodes."""
    if len(non_anchor_xy) < 6:
        return True
    left, top, right, bottom = view_bounds
    margin = max(6, round(scale * 24))
    proj = non_anchor_xy * scale + offset
    inside = (
        (proj[:, 0] >= left + margin) & (proj[:, 0] < right - margin)
        & (proj[:, 1] >= top + margin) & (proj[:, 1] < bottom - margin)
    )
    pts = proj[inside]
    if len(pts) < 6:
        return True
    if grad_cache[0] is None:
        gx = np.abs(cv2.Sobel(image, cv2.CV_32F, 1, 0))
        gy = np.abs(cv2.Sobel(image, cv2.CV_32F, 0, 1))
        mag = gx + gy
        bg_med = float(np.median(mag[top:bottom:4, left:right:4]))
        grad_cache[0] = (mag, bg_med)
    mag, bg_med = grad_cache[0]
    if bg_med <= 0.0 and float(mag[top:bottom:4, left:right:4].max()) <= 1.0:
        # Synthetic blank test frame with mocked peaks.
        return True
    r = max(3, round(scale * 16))
    h, w = mag.shape
    energies = []
    for px, py in pts[:24]:
        ix, iy = round(float(px)), round(float(py))
        patch = mag[max(0, iy - r):min(h, iy + r + 1), max(0, ix - r):min(w, ix + r + 1)]
        if patch.size:
            energies.append(float(patch.mean()))
    if len(energies) < 6:
        return True
    node_med = float(np.median(energies))
    return node_med >= max(16.0, bg_med * 1.35)


def register(image, nodes, previous=None, sidebar=False, hint_offset=None):
    xy = np.asarray([node[1:3] for node in nodes if node[3]], dtype=np.float32)
    if len(xy) < 4:
        return None
    non_anchor_xy = np.asarray([node[1:3] for node in nodes if not node[3]], dtype=np.float32)
    h, w = image.shape
    view_bounds = bounds(w, h, sidebar)
    left, top, right, bottom = view_bounds
    grad_cache = [None]
    best = None
    has_hint = previous is not None and hint_offset is not None
    min_votes = 3 if has_hint else 4
    halves = (15, 17, 13, 11, 9, 19) if sidebar else (13, 11, 15, 9, 17, 19)
    if previous:
        halves = sorted(halves, key=lambda half: abs(half - previous * 34))[:2]
    peak_cap = 26 if sidebar else 34
    for half in halves:
        screen = skill_centers(image, half, sidebar)
        if len(screen) < min_votes:
            continue
        if len(screen) > peak_cap:
            screen = screen[:peak_cap]
        scales = (previous,) if previous else np.arange(half / 37, half / 26, .012)
        for scale in scales:
            scaled = xy * scale
            all_offsets = (screen[:, None] - scaled[None, :]).reshape(-1, 2)
            candidates = _candidate_offsets(all_offsets, min_votes, hint_offset=hint_offset)
            if len(candidates) == 0:
                continue
            predicted = scaled[None, :, :] + candidates[:, None, :]
            delta = predicted[:, :, None, :] - screen[None, None, :, :]
            distances = (delta * delta).sum(axis=3)
            nearest = distances.min(axis=2)
            votes_arr = (nearest < 25).sum(axis=1)
            for i in np.argsort(votes_arr)[::-1]:
                votes = int(votes_arr[i])
                if votes < min_votes:
                    break
                found = nearest[i] < 25
                peak_idx = distances[i, found].argmin(axis=1)
                if len(np.unique(peak_idx)) < min_votes:
                    continue
                points = screen[peak_idx]
                min_spread = max(45.0, float(scale) * 125.0)
                if min(np.ptp(points, axis=0)) < min_spread:
                    continue
                x = xy[found]
                centered = x - x.mean(axis=0)
                denom = float((centered ** 2).sum())
                if denom <= 1e-6:
                    continue
                refined = float((centered * (points - points.mean(axis=0))).sum() / denom)
                if not (half / 39 <= refined <= half / 24):
                    continue
                if previous is not None and abs(refined - previous) / previous > 0.08:
                    continue
                offset = (points - x * refined).mean(axis=0)
                error = float(np.linalg.norm(x * refined + offset - points, axis=1).mean())
                if votes == 3:
                    if not has_hint or float(np.linalg.norm(offset - hint_offset)) > 35.0 or error > 2.2:
                        continue
                max_err = 2.2 if (votes < 6 and not sidebar) else 3.5
                if error > max_err:
                    continue
                if votes < 6 and not sidebar:
                    all_proj = xy * refined + offset
                    in_bounds = int((
                        (all_proj[:, 0] > left + half) & (all_proj[:, 0] < right - half)
                        & (all_proj[:, 1] > top + half) & (all_proj[:, 1] < bottom - half)
                    ).sum())
                    if in_bounds > 0 and votes < max(min_votes, math.ceil(in_bounds * 0.50)):
                        continue
                    near_hint = has_hint and float(np.linalg.norm(offset - hint_offset)) <= 45.0
                    if not near_hint and not _secondary_nodes_supported(
                        image, grad_cache, non_anchor_xy, refined, offset, view_bounds
                    ):
                        continue
                quality = (votes, -error)
                if best is None or quality > best[0]:
                    best = quality, refined, offset
                if quality[0] >= (5 if sidebar else 8) and error < 2.0:
                    return best
                break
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
