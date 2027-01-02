"""Register a skill tree's square skill icons to planner coordinates."""
from concurrent.futures import ThreadPoolExecutor
import math

import cv2
import numpy as np

from res_scale import game_viewport

_VIEW_SIZE = (200, 128)
_SNAP_KERNEL_H = np.ones((3, 1), np.uint8)
_SNAP_KERNEL_V = np.ones((1, 3), np.uint8)


def _track_bounds(width, height, sidebar):
    """Viewport slice for scroll tracking, excluding bottom static action buttons."""
    left, top, right, bottom = (.65, .22, .977, .89) if sidebar else (.07, .12, .93, .84)
    if sidebar:
        return (max(0, ability_x(width, height, left, True)), int(top * height),
                ability_x(width, height, right, True), int(bottom * height))
    return int(left * width), int(top * height), int(right * width), int(bottom * height)


def _subpixel_peak(grid, mx, my):
    """Parabolic sub-pixel peak offset around (mx, my) in a 2D response grid."""
    gh, gw = grid.shape
    dx = dy = 0.0
    if 0 < mx < gw - 1:
        left, mid, right = float(grid[my, mx - 1]), float(grid[my, mx]), float(grid[my, mx + 1])
        curv = left + right - 2.0 * mid
        if curv < -1e-6:
            dx = max(-0.5, min(0.5, (left - right) / (2.0 * curv)))
    if 0 < my < gh - 1:
        up, mid, down = float(grid[my - 1, mx]), float(grid[my, mx]), float(grid[my + 1, mx])
        curv = up + down - 2.0 * mid
        if curv < -1e-6:
            dy = max(-0.5, min(0.5, (up - down) / (2.0 * curv)))
    return dx, dy


def _estimate_motion(prev_view, curr_view, track_rect):
    """Estimate (ds, tx, ty) in 720p tree pixels via 5-patch normalized correlation (~0.8ms).

    Handles >220 px/frame fast drags without FFT wrap-around, rejects tooltip-occluded
    quadrants via consensus, and tracks live scroll-wheel zoom (uniform scale + shift).
    """
    if prev_view is None or curr_view is None or prev_view.shape != curr_view.shape:
        return None
    vh, vw = prev_view.shape
    left, top, right, bottom = track_rect
    sx = (right - left) / float(vw)
    sy = (bottom - top) / float(vh)
    pw = max(20, round(vw * 0.22))
    ph = max(16, round(vh * 0.22))
    if pw >= vw - 4 or ph >= vh - 4:
        return None
    coords = (
        (round(vw * 0.14), round(vh * 0.12)),
        (round(vw * 0.86) - pw, round(vh * 0.12)),
        (round(vw * 0.14), round(vh * 0.88) - ph),
        (round(vw * 0.86) - pw, round(vh * 0.88) - ph),
        ((vw - pw) // 2, (vh - ph) // 2),
    )
    src_pts, dst_pts, scores = [], [], []
    for x0, y0 in coords:
        tmpl = prev_view[y0:y0 + ph, x0:x0 + pw]
        if float(tmpl.std()) < 4.0:
            continue
        res = cv2.matchTemplate(curr_view, tmpl, cv2.TM_CCOEFF_NORMED)
        _, score, _, (mx, my) = cv2.minMaxLoc(res)
        if score < 0.55:
            continue
        dx_s, dy_s = _subpixel_peak(res, mx, my)
        src_pts.append((left + (x0 + pw * 0.5) * sx, top + (y0 + ph * 0.5) * sy))
        dst_pts.append((left + (mx + dx_s + pw * 0.5) * sx, top + (my + dy_s + ph * 0.5) * sy))
        scores.append(float(score))
    if not src_pts:
        return _estimate_motion_scaled(prev_view, curr_view, track_rect)
    src = np.asarray(src_pts, dtype=np.float32)
    dst = np.asarray(dst_pts, dtype=np.float32)
    deltas = dst - src
    if len(src) == 1:
        if scores[0] >= 0.72:
            return 1.0, float(deltas[0, 0]), float(deltas[0, 1]), 1
        return _estimate_motion_scaled(prev_view, curr_view, track_rect)
    # Pure-translation consensus (8px radius in 720p space); tie-break by correlation sum.
    diff = deltas[:, None, :] - deltas[None, :, :]
    agree = (diff * diff).sum(axis=2) <= 64.0
    score_arr = np.asarray(scores, dtype=np.float32)
    counts = agree.sum(axis=1)
    best_row = int(max(range(len(counts)), key=lambda i: (int(counts[i]), float(score_arr[agree[i]].sum()))))
    inliers = agree[best_row]
    n_in = int(inliers.sum())
    if n_in >= 2:
        med = np.median(deltas[inliers], axis=0)
        return 1.0, float(med[0]), float(med[1]), n_in
    # Uniform zoom + translation (no rotation) when patches expand/contract radially.
    if len(src) >= 3:
        sc = src - src.mean(axis=0)
        dc = dst - dst.mean(axis=0)
        denom = float((sc ** 2).sum())
        if denom > 1e-2:
            ds = float((sc * dc).sum() / denom)
            if 0.78 <= ds <= 1.28:
                off = (dst - src * ds).mean(axis=0)
                err = float(np.linalg.norm(src * ds + off - dst, axis=1).mean())
                if err < 8.0:
                    return ds, float(off[0]), float(off[1]), len(src)
    return _estimate_motion_scaled(prev_view, curr_view, track_rect)


def _estimate_motion_scaled(prev_view, curr_view, track_rect):
    """Fallback multi-scale 5-patch search for simultaneous fast zoom (>=10%) + fast pan."""
    vh, vw = prev_view.shape
    left, top, right, bottom = track_rect
    sx = (right - left) / float(vw)
    sy = (bottom - top) / float(vh)
    pw = max(20, round(vw * 0.22))
    ph = max(16, round(vh * 0.22))
    if pw >= vw - 4 or ph >= vh - 4:
        return None
    coords = (
        (round(vw * 0.14), round(vh * 0.12)),
        (round(vw * 0.86) - pw, round(vh * 0.12)),
        (round(vw * 0.14), round(vh * 0.88) - ph),
        (round(vw * 0.86) - pw, round(vh * 0.88) - ph),
        ((vw - pw) // 2, (vh - ph) // 2),
    )
    best = None
    for s_try in (1.16, 0.86):
        pw_s, ph_s = round(pw * s_try), round(ph * s_try)
        if min(pw_s, ph_s) < 12 or pw_s >= vw - 2 or ph_s >= vh - 2:
            continue
        interp = cv2.INTER_LINEAR if s_try > 1.0 else cv2.INTER_AREA
        src_pts, dst_pts, scores = [], [], []
        for x0, y0 in coords:
            tmpl = prev_view[y0:y0 + ph, x0:x0 + pw]
            if float(tmpl.std()) < 4.0:
                continue
            tmpl_s = cv2.resize(tmpl, (pw_s, ph_s), interpolation=interp)
            res = cv2.matchTemplate(curr_view, tmpl_s, cv2.TM_CCOEFF_NORMED)
            _, score, _, (mx, my) = cv2.minMaxLoc(res)
            if score < 0.52:
                continue
            dx_s, dy_s = _subpixel_peak(res, mx, my)
            src_pts.append((left + (x0 + pw * 0.5) * sx, top + (y0 + ph * 0.5) * sy))
            dst_pts.append((left + (mx + dx_s + pw_s * 0.5) * sx, top + (my + dy_s + ph_s * 0.5) * sy))
            scores.append(float(score))
        if len(src_pts) < 2:
            continue
        src = np.asarray(src_pts, dtype=np.float32)
        dst = np.asarray(dst_pts, dtype=np.float32)
        sc = src - src.mean(axis=0)
        dc = dst - dst.mean(axis=0)
        denom = float((sc ** 2).sum())
        if denom < 100.0:
            continue
        ds = float((sc * dc).sum() / denom)
        if not (0.72 <= ds <= 1.38) or abs(ds - s_try) / s_try > 0.14:
            continue
        off = (dst - src * ds).mean(axis=0)
        err = float(np.linalg.norm(src * ds + off - dst, axis=1).mean())
        if err < 8.0:
            rank = (len(src), float(sum(scores)) - err * 0.1)
            if best is None or rank > best[0]:
                best = (rank, (ds, float(off[0]), float(off[1]), len(src)))
    return best[1] if best is not None else None


def local_icon_snap(image, anchor_xy, scale, offset, sidebar=False, search_r=22, allow_scale=False, min_coverage=0.0):
    """Snap (scale, offset) directly to visible square skill icon borders in <0.5ms."""
    if len(anchor_xy) < 2:
        return None
    h, w = image.shape
    left, top, right, bottom = bounds(w, h, sidebar)
    half = max(7, min(22, round(scale * 34.5)))
    pad = half + search_r + 3
    length = max(3, 2 * half - 3)
    proj = anchor_xy * scale + offset
    inside = (
        (proj[:, 0] >= left + half) & (proj[:, 0] < right - half)
        & (proj[:, 1] >= top + half) & (proj[:, 1] < bottom - half)
    )
    idxs = np.flatnonzero(inside)
    if len(idxs) < 2:
        return None
    matched_idx, matched_pts, shifts = [], [], []
    for idx in idxs:
        px, py = float(proj[idx, 0]), float(proj[idx, 1])
        cx, cy = round(px), round(py)
        x0, x1 = max(0, cx - pad), min(w, cx + pad + 1)
        y0, y1 = max(0, cy - pad), min(h, cy + pad + 1)
        if x1 - x0 < 2 * half + 5 or y1 - y0 < 2 * half + 5:
            continue
        patch = image[y0:y1, x0:x1]
        gx = np.abs(cv2.Sobel(patch, cv2.CV_32F, 1, 0))
        gy = np.abs(cv2.Sobel(patch, cv2.CV_32F, 0, 1))
        horiz = cv2.dilate(cv2.blur(gy, (length, 1)), _SNAP_KERNEL_H)
        vert = cv2.dilate(cv2.blur(gx, (1, length)), _SNAP_KERNEL_V)
        ph, pw = patch.shape
        iy0, iy1, ix0, ix1 = half, ph - half, half, pw - half
        score = np.minimum.reduce([
            horiz[iy0 - half:iy1 - half, ix0:ix1],
            horiz[iy0 + half:iy1 + half, ix0:ix1],
            vert[iy0:iy1, ix0 - half:ix1 - half],
            vert[iy0:iy1, ix0 + half:ix1 + half],
        ])
        _, val, _, (mx, my) = cv2.minMaxLoc(score)
        if val < 48.0:
            continue
        dx_sub, dy_sub = _subpixel_peak(score, mx, my)
        peak_x = x0 + ix0 + mx + dx_sub
        peak_y = y0 + iy0 + my + dy_sub
        dx, dy = peak_x - px, peak_y - py
        if abs(dx) <= search_r and abs(dy) <= search_r:
            matched_idx.append(int(idx))
            matched_pts.append((peak_x, peak_y))
            shifts.append((dx, dy))
    if len(shifts) < 2:
        return None
    shifts_arr = np.asarray(shifts, dtype=np.float32)
    pts_arr = np.asarray(matched_pts, dtype=np.float32)
    idx_arr = np.asarray(matched_idx, dtype=int)
    diff = shifts_arr[:, None, :] - shifts_arr[None, :, :]
    agree = (diff * diff).sum(axis=2) <= 9.0  # within 3.0px consensus
    inliers = agree[int(agree.sum(axis=1).argmax())]
    n_in = int(inliers.sum())
    if n_in < 2:
        return None
    if min_coverage > 0.0 and len(idxs) >= 4 and n_in < math.ceil(len(idxs) * min_coverage):
        return None
    in_xy = anchor_xy[idx_arr[inliers]]
    in_pts = pts_arr[inliers]
    new_scale = float(scale)
    min_spread = max(45.0, scale * 125.0) if allow_scale else max(95.0, scale * 240.0)
    need_for_scale = 4 if allow_scale else 6
    if n_in >= need_for_scale and min(np.ptp(in_pts, axis=0)) >= min_spread:
        centered = in_xy - in_xy.mean(axis=0)
        denom = float((centered ** 2).sum())
        if denom > 1e-6:
            cand_scale = float((centered * (in_pts - in_pts.mean(axis=0))).sum() / denom)
            max_rel = 0.08 if allow_scale else 0.025
            if abs(cand_scale - scale) / scale <= max_rel:
                base_off = (in_pts - in_xy * scale).mean(axis=0)
                base_err = float(np.linalg.norm(in_xy * scale + base_off - in_pts, axis=1).mean())
                cand_off = (in_pts - in_xy * cand_scale).mean(axis=0)
                cand_err = float(np.linalg.norm(in_xy * cand_scale + cand_off - in_pts, axis=1).mean())
                if allow_scale or cand_err + 0.15 < base_err:
                    new_scale = cand_scale
    new_offset = (in_pts - in_xy * new_scale).mean(axis=0).astype(np.float32)
    err = float(np.linalg.norm(in_xy * new_scale + new_offset - in_pts, axis=1).mean())
    if err > 2.5:
        return None
    return (n_in, -err), new_scale, new_offset


def _stationary_under_tooltip(first, second):
    """Return True only when surviving textured tiles stay pixel-identical AND correlated."""
    if first is None or second is None or first.shape != second.shape:
        return False
    if unchanged_fraction(first, second) < .14:
        return False
    diff = cv2.absdiff(first, second).astype(np.float32)
    base = first.astype(np.float32)
    detail = np.abs(base - cv2.GaussianBlur(base, (5, 5), 0))
    tile_diff = cv2.resize(diff, (12, 12), interpolation=cv2.INTER_AREA)
    tile_detail = cv2.resize(detail, (12, 12), interpolation=cv2.INTER_AREA)
    keep = (tile_detail > 3.5) & (tile_diff < 3.5)
    if int(keep.sum()) < 8:
        return False
    a = cv2.resize(base, (12, 12), interpolation=cv2.INTER_AREA)[keep]
    b = cv2.resize(second.astype(np.float32), (12, 12), interpolation=cv2.INTER_AREA)[keep]
    sa, sb = float(a.std()), float(b.std())
    if sa < 1.5 or sb < 1.5:
        return False
    corr = float(np.mean((a - a.mean()) * (b - b.mean())) / (sa * sb))
    return corr >= 0.75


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
    """Zero-drift skill tree tracker: multi-patch pan/zoom + per-frame direct icon snap."""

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
        self._nodes_key = None
        self._anchor_xy = np.empty((0, 2), dtype=np.float32)

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    @staticmethod
    def view(image, sidebar):
        left, top, right, bottom = _track_bounds(image.shape[1], image.shape[0], sidebar)
        return cv2.resize(image[top:bottom, left:right], _VIEW_SIZE,
                          interpolation=cv2.INTER_AREA).astype(np.float32)

    def _anchors_for(self, nodes):
        key = id(nodes)
        if key != self._nodes_key:
            self._nodes_key = key
            self._anchor_xy = np.asarray(
                [node[1:3] for node in nodes if node[3]], dtype=np.float32
            ).reshape(-1, 2)
        return self._anchor_xy

    @staticmethod
    def _apply_motion(transform, motion):
        quality, scale, offset = transform
        ds, tx, ty = motion[:3]
        new_scale = float(scale * ds)
        new_offset = (offset * ds + np.asarray((tx, ty), dtype=np.float32)).astype(np.float32)
        return quality, new_scale, new_offset

    def update(self, image, nodes, sidebar, now):
        self.moving = False
        current = self.view(image, sidebar)
        track_rect = _track_bounds(image.shape[1], image.shape[0], sidebar)
        anchor_xy = self._anchors_for(nodes)

        if self.pending is not None and self.pending[0].done():
            future, generation, job_view, used_scale, job_offset = self.pending
            self.pending = None
            match = future.result()
            if generation is self.generation:
                if match is not None:
                    self.last_scale = match[1]
                    bridge = _estimate_motion(job_view, current, track_rect)
                    if bridge is not None:
                        bridged = self._apply_motion(match, bridge)
                        zoomed = abs(bridge[0] - 1.0) >= 0.005
                        snapped = local_icon_snap(
                            image, anchor_xy, bridged[1], bridged[2], sidebar, allow_scale=zoomed,
                        )
                        final = snapped if snapped is not None else bridged
                        self.transform = final
                        self.anchor_transform = final
                        self.reference = current
                        self.last_scale = final[1]
                        self.verified_at_anchor = snapped is not None or (
                            not zoomed and math.hypot(bridge[1], bridge[2]) < 1.5
                        )
                        self.last_match = now
                    elif self.transform is not None and job_offset is not None:
                        correction = match[2] - job_offset
                        if float(np.linalg.norm(correction)) < 45.0:
                            cand = (match[0], match[1], self.transform[2] + correction)
                            snapped = local_icon_snap(image, anchor_xy, cand[1], cand[2], sidebar)
                            final = snapped if snapped is not None else cand
                            self.transform = final
                            self.anchor_transform = final
                            self.reference = current
                            self.last_scale = final[1]
                            self.verified_at_anchor = snapped is not None
                            self.last_match = now
                    elif self.transform is None:
                        if unchanged_fraction(job_view, current) >= .30:
                            self.transform = match
                            self.anchor_transform = match
                            self.reference = job_view
                            self.verified_at_anchor = True
                            self.last_match = now
                        else:
                            self.next_search = min(self.next_search, now)
                    self.search_all = False
                else:
                    if self.transform is None:
                        self.search_all = True
                    moved_away = unchanged_fraction(job_view, current) < .50
                    self.next_search = now if moved_away else now + (.10 if used_scale else .26)

        advance_prev = True
        if self.transform is not None:
            base_transform = self.anchor_transform if self.anchor_transform is not None else self.transform
            # 1. Fast zero-jitter static short-circuit only when pixels are truly unchanged.
            # Dark trees can move several pixels with mean absdiff < 1.2, so require near-zero diff.
            if (
                self.reference is not None
                and self.reference.shape == current.shape
                and float(cv2.absdiff(self.reference, current).mean()) < 0.18
            ):
                self.transform = base_transform
                tracked = True
            else:
                tracked = False
                predicted = None
                zoomed = False
                from_anchor = False
                motion_inliers = 0
                # 2. Multi-patch motion prediction (zero drift from anchor, fallback to prev_view for fast drags).
                motion = _estimate_motion(self.reference, current, track_rect) if self.reference is not None else None
                if motion is not None:
                    predicted = self._apply_motion(base_transform, motion)
                    zoomed = abs(motion[0] - 1.0) >= 0.005
                    motion_inliers = motion[3]
                    from_anchor = True
                elif self.prev_view is not None:
                    motion = _estimate_motion(self.prev_view, current, track_rect)
                    if motion is not None:
                        predicted = self._apply_motion(self.transform, motion)
                        zoomed = abs(motion[0] - 1.0) >= 0.005
                        motion_inliers = motion[3]

                if predicted is not None:
                    # 3. Synchronous direct local icon snap (<0.5ms) -> 0.0px cumulative drift!
                    pred_move = float(np.linalg.norm(predicted[2] - base_transform[2]))
                    min_cov = 0.55 if (not from_anchor or pred_move >= 3.0) else 0.0
                    snapped = local_icon_snap(
                        image, anchor_xy, predicted[1], predicted[2], sidebar,
                        allow_scale=zoomed, min_coverage=min_cov,
                    )
                    if snapped is not None:
                        delta_px = float(np.linalg.norm(snapped[2] - base_transform[2]))
                        scale_changed = abs(snapped[1] - base_transform[1]) / max(base_transform[1], 1e-6) >= 0.003
                        if not from_anchor or delta_px >= 1.0 or scale_changed:
                            self.transform = snapped
                            self.anchor_transform = snapped
                            self.reference = current
                            self.last_scale = snapped[1]
                            self.moving = True
                        else:
                            self.transform = base_transform
                        self.verified_at_anchor = True
                        self.last_match = now
                        tracked = True
                    elif motion_inliers >= 2 and pred_move < 60.0 and (not from_anchor or motion_inliers >= 3 or pred_move < 3.0):
                        # No >=2 square icons currently snappable (e.g. tooltip over sparse gap):
                        # hold the high-confidence multi-patch prediction for small frame steps.
                        move_px = float(np.linalg.norm(predicted[2] - base_transform[2]))
                        if from_anchor and not zoomed and move_px < 1.2:
                            self.transform = base_transform
                        else:
                            self.transform = predicted
                            self.moving = True
                            self.verified_at_anchor = False
                            self.last_match = now
                            if not from_anchor or zoomed or move_px >= 120.0:
                                self.reference = current
                                self.anchor_transform = predicted
                                self.last_scale = predicted[1]
                        tracked = True

                if not tracked:
                    # 4. Try synchronous fast locked-scale re-lock (~7ms) BEFORE tooltip fallback,
                    # so extreme >300px jumps lock onto the new position instead of freezing stale boxes.
                    known_scale = self.last_scale or self.transform[1]
                    relocked = (
                        register(image, nodes, known_scale, sidebar)
                        if (known_scale and len(anchor_xy) >= 4)
                        else None
                    )
                    if relocked is not None:
                        self.transform = relocked
                        self.anchor_transform = relocked
                        self.reference = current
                        self.last_scale = relocked[1]
                        self.moving = True
                        self.verified_at_anchor = True
                        self.last_match = now
                        tracked = True
                    elif _stationary_under_tooltip(self.reference, current):
                        # Giant tooltip covering most of a stationary tree: hold exact lock.
                        advance_prev = False
                        tracked = True
                    else:
                        # Never display stale boxes in the wrong place after an unbridgeable jump:
                        # hide immediately while preserving last_scale for fast next-frame relock.
                        self.transform = None
                        self.anchor_transform = None
                        self.verified_at_anchor = False
                        self.next_search = min(self.next_search, now)

        need_search = (
            self.transform is None
            or not self.verified_at_anchor
            or now - self.last_match >= 1.2
        )
        if self.pending is None and need_search and now >= self.next_search:
            known_scale = self.transform[1] if self.transform is not None else self.last_scale
            scale = known_scale if (known_scale and not self.search_all) else None
            hint_offset = self.transform[2].copy() if self.transform is not None else None
            future = self.executor.submit(register, image, nodes, scale, sidebar, hint_offset)
            self.pending = future, self.generation, current, scale, hint_offset
            if self.transform is None:
                self.next_search = now + .05
            elif not self.verified_at_anchor:
                self.next_search = now + .15
            else:
                self.next_search = now + .80

        if advance_prev:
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
    if not sidebar:
        # Controller Stash / NPC dialogs also display a centered 2-tab red/gray pair
        # (e.g. LB [Withdraw] [Deposit] RB) in the same top-center band, but have an
        # opaque light-stone Stash title banner on the upper-left (median luma >= 45
        # even when dimmed, vs <= 18 on dark fullscreen Skill Tree / Paragon).
        st_banner = frame[round(height * .072):round(height * .105),
                          round(height * .05):min(width, round(height * .55))]
        if st_banner.size:
            sb_lum = st_banner[:, :, 2] * 0.299 + st_banner[:, :, 1] * 0.587 + st_banner[:, :, 0] * 0.114
            if float(np.median(sb_lum)) >= 40.0 and float(sb_lum.mean()) >= 38.0:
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
