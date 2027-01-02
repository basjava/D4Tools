"""Align D2Core board layouts to the visible in-game Paragon grid."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from skill_highlight import (
    _estimate_motion,
    _stationary_under_tooltip,
    _subpixel_peak,
    abilities_tab_active,
    ability_x,
    unchanged_fraction,
)


PARAGON_COLOR = "#85d6a5"
_PEN_BGR = bytes.fromhex(PARAGON_COLOR[1:])[::-1]
_PEN_LOW = (*[max(0, c - 6) for c in _PEN_BGR], 0)
_PEN_HIGH = (*[min(255, c + 6) for c in _PEN_BGR], 255)
_SNAP_OFFSETS = np.arange(-4, 5, dtype=np.int32)
_SNAP_DY, _SNAP_DX = np.meshgrid(_SNAP_OFFSETS, _SNAP_OFFSETS, indexing="ij")


@dataclass(frozen=True)
class ParagonBoardState:
    step: float
    x0: float
    y0: float
    cells: tuple
    targets: tuple
    holes: tuple


@dataclass(frozen=True)
class _LocateResult:
    markers: list
    states: list


def _transform_board_states(states, ds, tx, ty):
    return [
        ParagonBoardState(
            step=s.step * ds,
            x0=s.x0 * ds + tx,
            y0=s.y0 * ds + ty,
            cells=s.cells,
            targets=s.targets,
            holes=s.holes,
        )
        for s in states
    ]


def _project_board_markers(states, shape, sidebar):
    left, top, right, bottom = board_bounds(shape, sidebar)
    markers = []
    for s in states:
        radius = s.step * .41
        for y, x in s.targets:
            px, py = s.x0 + x * s.step, s.y0 + y * s.step
            if left + radius < px < right - radius and top + radius < py < bottom - radius:
                markers.append((px, py, radius))
    return markers


def _sample_grid_bilinear(resp, xs, ys):
    """Evaluate 9x9 shift grid of mean bilinear response around (xs, ys)."""
    ix0 = np.floor(xs).astype(np.int32)[:, None, None] + _SNAP_DX[None, :, :]
    iy0 = np.floor(ys).astype(np.int32)[:, None, None] + _SNAP_DY[None, :, :]
    fx = (xs - np.floor(xs))[:, None, None]
    fy = (ys - np.floor(ys))[:, None, None]
    v00 = resp[iy0, ix0]
    v10 = resp[iy0, ix0 + 1]
    v01 = resp[iy0 + 1, ix0]
    v11 = resp[iy0 + 1, ix0 + 1]
    vals = (1.0 - fx) * (1.0 - fy) * v00 + fx * (1.0 - fy) * v10 + (1.0 - fx) * fy * v01 + fx * fy * v11
    return vals.mean(axis=0)


def _snap_paragon_boards(image, states, sidebar, allow_scale=False, refine_locate=False):
    """Snap predicted Paragon board lattices directly to circular nodes (~0.35ms, 0 drift)."""
    if not states:
        return states, False
    left, top, right, bottom = board_bounds(image.shape, sidebar)
    crop = image[top:bottom, left:right]
    ch, cw = crop.shape
    if min(ch, cw) < 24:
        return states, False
    crop_f = crop.astype(np.float32)
    margin = 6
    snapped = []
    any_snapped = False
    resp_cache = {}
    for s in states:
        if not (4.5 <= s.step <= 45.0):
            snapped.append(s)
            continue
        sig_key = round(s.step, 1)
        resp = resp_cache.get(sig_key)
        if resp is None:
            sigma_bg = max(2.0, s.step * 0.62)
            sigma_fg = max(1.0, s.step * 0.31)
            # Positive local contrast avoids dark-background outer halos while peaking
            # dead-center on both filled nodes and hollow circular node rings.
            pos = np.maximum(0.0, crop_f - cv2.GaussianBlur(crop_f, (0, 0), sigma_bg))
            raw_resp = cv2.GaussianBlur(pos, (0, 0), sigma_fg)
            # Monotone soft compression keeps peak curvature sharp while preventing
            # bright tooltip edges from overpowering the board lattice.
            resp = raw_resp / (raw_resp + 45.0) * 100.0
            resp_cache[sig_key] = resp
        cells_arr = np.asarray(s.cells, dtype=np.float32)
        c_rows, c_cols = cells_arr[:, 0], cells_arr[:, 1]
        xs = s.x0 - left + c_cols * s.step
        ys = s.y0 - top + c_rows * s.step
        in_c = (xs >= margin) & (xs < cw - margin - 1) & (ys >= margin) & (ys < ch - margin - 1)
        if int(in_c.sum()) < 10:
            snapped.append(s)
            continue
        vis_r, vis_c = c_rows[in_c], c_cols[in_c]
        vis_hr = vis_hc = None
        if s.holes:
            holes_arr = np.asarray(s.holes, dtype=np.float32)
            h_rows, h_cols = holes_arr[:, 0], holes_arr[:, 1]
            hxs = s.x0 - left + h_cols * s.step
            hys = s.y0 - top + h_rows * s.step
            in_h = (hxs >= margin) & (hxs < cw - margin - 1) & (hys >= margin) & (hys < ch - margin - 1)
            if int(in_h.sum()) >= 6:
                vis_hr, vis_hc = h_rows[in_h], h_cols[in_h]

        # Keep scale from sub-pixel optical-flow similarity fit; only refine scale if
        # lattice response jumps decisively (>4% higher peak), preventing edge-hole bias.
        can_scale = (
            int(in_c.sum()) >= 16
            and float(np.ptp(xs[in_c])) >= 45.0 and float(np.ptp(ys[in_c])) >= 45.0
        )
        if refine_locate and can_scale:
            scale_factors = (1.0, 0.985, 0.992, 1.008, 1.015, 1.022)
            scale_margin = 1.04
        elif allow_scale and can_scale:
            scale_factors = (1.0, 0.99, 1.01)
            scale_margin = 1.04
        else:
            scale_factors = (1.0,)
            scale_margin = 1.04
        cx_c = float(vis_c.mean())
        cy_r = float(vis_r.mean())
        cx_px = s.x0 - left + cx_c * s.step
        cy_px = s.y0 - top + cy_r * s.step

        best = None
        base_peak = None
        for sf in scale_factors:
            cand_step = s.step * sf
            cand_x0_crop = cx_px - cx_c * cand_step
            cand_y0_crop = cy_px - cy_r * cand_step
            cxs = cand_x0_crop + vis_c * cand_step
            cys = cand_y0_crop + vis_r * cand_step
            ok_c = (cxs >= margin) & (cxs < cw - margin - 1) & (cys >= margin) & (cys < ch - margin - 1)
            if int(ok_c.sum()) < 10:
                continue
            grid = _sample_grid_bilinear(resp, cxs[ok_c], cys[ok_c])
            if vis_hr is not None:
                hxs = cand_x0_crop + vis_hc * cand_step
                hys = cand_y0_crop + vis_hr * cand_step
                ok_h = (hxs >= margin) & (hxs < cw - margin - 1) & (hys >= margin) & (hys < ch - margin - 1)
                if int(ok_h.sum()) >= 6:
                    grid = grid - 0.55 * _sample_grid_bilinear(resp, hxs[ok_h], hys[ok_h])
            flat_idx = int(np.argmax(grid))
            my, mx = divmod(flat_idx, grid.shape[1])
            peak = float(grid[my, mx])
            if sf == 1.0:
                base_peak = peak
                best = (peak, grid, mx, my, cand_step, cand_x0_crop + left, cand_y0_crop + top)
            elif best is None or (base_peak is not None and peak > base_peak * scale_margin and peak > best[0]):
                best = (peak, grid, mx, my, cand_step, cand_x0_crop + left, cand_y0_crop + top)

        if best is None:
            snapped.append(s)
            continue
        peak, grid, mx, my, cand_step, cand_x0, cand_y0 = best
        baseline = float(np.median(grid))
        if peak <= baseline + 1.2:
            snapped.append(s)
            continue
        sub_x, sub_y = _subpixel_peak(grid, mx, my)
        dx = float(_SNAP_OFFSETS[mx]) + sub_x
        dy = float(_SNAP_OFFSETS[my]) + sub_y
        if max(abs(dx), abs(dy)) <= 3.8:
            snapped.append(ParagonBoardState(
                step=cand_step,
                x0=cand_x0 + dx,
                y0=cand_y0 + dy,
                cells=s.cells,
                targets=s.targets,
                holes=s.holes,
            ))
            any_snapped = True
        else:
            snapped.append(s)
    return snapped, any_snapped


class ParagonTracking:
    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="paragon")
        self.pending = None
        self.reset()

    def reset(self):
        self.generation = object()
        self.image = None
        self.markers = []
        self.board_states = []
        self.prev_image = None
        self.live_states = []
        self.live_markers = []
        self.next_search = 0
        self.previous_view = None
        self.moving = False
        _visible_counts.cache_clear()
        _board_match_data.cache_clear()

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    def board_view(self, pixels, gray, skip_pen_mask=False):
        """Remove captured Paragon outlines before they can break motion tracking."""
        h, w = gray.shape
        size = (round(w * 360 / h), 360)
        view = cv2.resize(gray, size, interpolation=cv2.INTER_AREA)
        previous = self.previous_view
        if (not skip_pen_mask and (self.markers or self.board_states)
                and previous is not None and previous.shape == view.shape):
            # Detect the pen at native resolution, including BGRA screen captures.
            # Only fill covered pixels. The node centers and tooltips stay live.
            mask = cv2.inRange(pixels, _PEN_LOW, _PEN_HIGH)
            if cv2.countNonZero(mask):
                mask = cv2.dilate(mask, None)
                covered = cv2.resize(mask, size, interpolation=cv2.INTER_AREA) > 0
                view[covered] = previous[covered]
        self.previous_view = view
        return view

    def update(self, image, boards, now, sidebar):
        if self.pending is not None and self.pending[0].done():
            future, generation, reference = self.pending
            self.pending = None
            raw_result = future.result()
            if isinstance(raw_result, _LocateResult):
                marks, states = raw_result.markers, raw_result.states
            else:
                marks, states = raw_result, []
            if generation is self.generation and reference.shape == image.shape:
                # A late board search may describe a view before a fast pan or zoom.
                # Accept only frames with independent agreement outside the focus UI.
                motion = _estimate_paragon_motion(reference, image, sidebar)
                if motion is not None and (marks or states or not (self.markers or self.board_states)):
                    if states:
                        ds, tx, ty = motion
                        bridged = _transform_board_states(states, ds, tx, ty)
                        snapped, _ = _snap_paragon_boards(
                            image, bridged, sidebar, allow_scale=abs(ds - 1.0) > 1e-4,
                        )
                        cur_vis = _visible_board_count(self.live_states, image.shape, sidebar)
                        new_vis = _visible_board_count(snapped, image.shape, sidebar)
                        cur_sigs = {(s.cells, s.targets) for s in self.live_states}
                        has_new_board = any((s.cells, s.targets) not in cur_sigs for s in snapped)
                        if not self.board_states or new_vis >= cur_vis or has_new_board:
                            self.image = reference
                            self.board_states = states
                            self.markers = marks
                            self.live_states = snapped
                            self.live_markers = _project_board_markers(snapped, image.shape, sidebar)
                            self.prev_image = image
                    else:
                        self.image, self.markers = reference, marks
                        self.board_states = []
                        self.live_states = []
                        self.live_markers = []

        displayed = []
        changed = False
        has_lock = bool(self.markers or self.board_states)
        if has_lock:
            if self.image is None or self.image.shape != image.shape:
                self.image, self.markers, self.board_states = None, [], []
                self.prev_image, self.live_states, self.live_markers = None, [], []
            else:
                motion = _estimate_paragon_motion(self.image, image, sidebar)
                used_anchor = motion is not None
                if motion is None and self.prev_image is not None and self.prev_image.shape == image.shape:
                    inc = _estimate_paragon_motion(self.prev_image, image, sidebar)
                    if inc is not None:
                        ds, tx, ty = inc
                        changed = abs(ds - 1.0) > 1e-3 or max(abs(tx), abs(ty)) > .75
                        if self.live_states:
                            pred = _transform_board_states(self.live_states, ds, tx, ty)
                            snapped, did_snap = _snap_paragon_boards(
                                image, pred, sidebar, allow_scale=abs(ds - 1.0) > 1e-4,
                            )
                            projected = _project_board_markers(snapped, image.shape, sidebar)
                            self.live_states = snapped
                            self.live_markers = projected
                            if did_snap:
                                # Rebase anchor cleanly onto the snapped live frame so long pans stay zero-drift.
                                self.image = image
                                self.board_states = snapped
                                self.markers = projected
                            displayed = projected
                        elif self.live_markers:
                            moved_marks = [(x * ds + tx, y * ds + ty, r * ds) for x, y, r in self.live_markers]
                            self.live_markers = moved_marks
                            self.image = image
                            self.markers = moved_marks
                            displayed = visible_paragon_markers(image, image, moved_marks, (0.0, 0.0), sidebar)
                        self.prev_image = image
                    else:
                        changed = True
                elif used_anchor:
                    ds, tx, ty = motion
                    changed = abs(ds - 1.0) > 1e-3 or max(abs(tx), abs(ty)) > .75
                    if self.board_states:
                        if not changed:
                            snapped = self.board_states
                            did_snap = False
                        else:
                            pred = _transform_board_states(self.board_states, ds, tx, ty)
                            snapped, did_snap = _snap_paragon_boards(
                                image, pred, sidebar, allow_scale=abs(ds - 1.0) > 1e-4,
                            )
                        projected = _project_board_markers(snapped, image.shape, sidebar)
                        eff_ds, eff_tx, eff_ty = _effective_state_motion(self.board_states, snapped, (ds, tx, ty))
                        if abs(eff_ds - 1.0) > 0.015:
                            # Rebase cleanly on zoom steps so bilinear scale resampling cannot trigger
                            # false tooltip-occlusion drops and continuous zoom stays unbounded.
                            if did_snap:
                                self.image = image
                                self.board_states = snapped
                                self.markers = projected
                            displayed = projected
                        else:
                            # Align anchor image to current frame using exact snapped shift for tooltip masking.
                            aligned = _warp_reference(self.image, image.shape, eff_ds, eff_tx, eff_ty)
                            displayed = _filter_occluded_markers(
                                aligned, image, projected, sidebar,
                                motion=(eff_ds, eff_tx, eff_ty),
                            )
                        self.live_states = snapped
                        self.live_markers = projected
                        self.prev_image = image
                    else:
                        displayed = visible_paragon_markers(self.image, image, self.markers, (ds, tx, ty), sidebar)
                        self.live_markers = [(x * ds + tx, y * ds + ty, r * ds) for x, y, r in self.markers]
                        self.prev_image = image
                else:
                    # Don't display old positions on an unverified canvas.
                    changed = True
        self.moving = changed
        need_search = not (self.markers or self.board_states) or changed
        if self.pending is None and need_search and now >= self.next_search:
            self.pending = self.executor.submit(_locate_boards_detailed, image, boards, sidebar), self.generation, image
            # Hold longer between searches once a board lock is stable.
            self.next_search = now + (.12 if not (self.markers or self.board_states) else .55)
        return displayed


def _effective_state_motion(before_states, after_states, fallback):
    if before_states and len(before_states) == len(after_states):
        b, a = before_states[0], after_states[0]
        if b.step > 0:
            ds = a.step / b.step
            return ds, a.x0 - b.x0 * ds, a.y0 - b.y0 * ds
    return fallback


def _warp_reference(reference, target_shape, ds, tx, ty):
    if abs(ds - 1.0) < 1e-4 and abs(tx) < 1e-4 and abs(ty) < 1e-4:
        return reference
    transform = np.float32([[ds, 0.0, tx], [0.0, ds, ty]])
    return cv2.warpAffine(reference, transform, (target_shape[1], target_shape[0]))


def _fit_similarity_no_rot(starts, dst, left, top):
    """Fit pure translation or uniform zoom + translation from matched crop corners."""
    delta = dst - starts
    if len(delta) < 8:
        return None
    proximity = np.max(np.abs(delta[:, None] - delta[None, :]), axis=2) <= 1.6
    winners = proximity[int(proximity.sum(axis=1).argmax())]
    if np.count_nonzero(winners) >= max(8, .62 * len(delta)):
        spread = np.ptp(starts[winners], axis=0)
        dx, dy = map(float, np.median(delta[winners], axis=0))
        if min(spread) >= 14 and max(spread) >= 30:
            if max(abs(dx), abs(dy)) < .75:
                return 1.0, 0.0, 0.0
            return 1.0, dx, dy
    # Check uniform zoom + translation (Paragon boards never rotate during scroll-wheel zoom).
    if len(starts) >= 10:
        src_full = starts + np.float32([left, top])
        dst_full = dst + np.float32([left, top])
        mat, accepted = cv2.estimateAffinePartial2D(
            src_full, dst_full, method=cv2.RANSAC, ransacReprojThreshold=1.8, maxIters=500, confidence=0.99,
        )
        if mat is not None and accepted is not None:
            inliers = accepted.ravel().astype(bool)
            a, b = float(mat[0, 0]), float(mat[0, 1])
            if (0.68 <= a <= 1.45 and abs(b) < a * 0.035
                    and int(inliers.sum()) >= max(10, round(0.55 * len(starts)))):
                spread = np.ptp(starts[inliers], axis=0)
                if min(spread) >= 18 and max(spread) >= 36:
                    # Refit zero-rotation similarity on inliers for maximum precision.
                    s_in, d_in = src_full[inliers], dst_full[inliers]
                    sc = s_in - s_in.mean(axis=0)
                    denom = float((sc ** 2).sum())
                    if denom > 1e-2:
                        ds = float((sc * (d_in - d_in.mean(axis=0))).sum() / denom)
                        if 0.68 <= ds <= 1.45:
                            off = (d_in - s_in * ds).mean(axis=0)
                            if abs(ds - 1.0) < 0.004:
                                tx, ty = float(np.median(delta[inliers, 0])), float(np.median(delta[inliers, 1]))
                                return (1.0, 0.0, 0.0) if max(abs(tx), abs(ty)) < .75 else (1.0, tx, ty)
                            return ds, float(off[0]), float(off[1])
    return None


def _run_paragon_lk(before, after, points, left, top, coarse=None):
    lk = dict(winSize=(19, 19), maxLevel=3)
    src = points.reshape(-1, 2)
    if coarse is not None:
        ds_c, tx_c, ty_c = coarse
        init_full = (src + np.float32([left, top])) * ds_c + np.float32([tx_c, ty_c])
        init_crop = (init_full - np.float32([left, top])).reshape(-1, 1, 2).astype(np.float32)
        forward, good, err = cv2.calcOpticalFlowPyrLK(
            before, after, points, init_crop.copy(), flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk,
        )
        if forward is None:
            return None
        dst_full = forward.reshape(-1, 2) + np.float32([left, top])
        inv_crop = ((dst_full - np.float32([tx_c, ty_c])) / ds_c - np.float32([left, top])).reshape(-1, 1, 2).astype(np.float32)
        back, good_back, _ = cv2.calcOpticalFlowPyrLK(
            after, before, forward, inv_crop, flags=cv2.OPTFLOW_USE_INITIAL_FLOW, **lk,
        )
    else:
        forward, good, err = cv2.calcOpticalFlowPyrLK(before, after, points, None, **lk)
        if forward is None:
            return None
        back, good_back, _ = cv2.calcOpticalFlowPyrLK(after, before, forward, None, **lk)
    if back is None:
        return None
    dst = forward.reshape(-1, 2)
    keep = ((good.ravel() != 0) & (good_back.ravel() != 0)
            & (err.ravel() < 20) & (np.linalg.norm(back.reshape(-1, 2) - src, axis=1) < 1.35)
            & (dst[:, 0] > 4) & (dst[:, 1] > 4)
            & (dst[:, 0] < before.shape[1] - 4) & (dst[:, 1] < before.shape[0] - 4))
    return _fit_similarity_no_rot(src[keep], dst[keep], left, top)


def _estimate_paragon_motion(reference, image, sidebar):
    """Estimate (ds, tx, ty) in 360p board pixels, handling fast pan, zoom, and tooltips."""
    left, top, right, bottom = board_bounds(reference.shape, sidebar)
    before = reference[top:bottom, left:right]
    after = image[top:bottom, left:right]
    if min(before.shape) < 24:
        return None
    if float(cv2.absdiff(before, after).mean()) < 0.18:
        return 1.0, 0.0, 0.0

    # Stage 1: fast unseeded PyrLK handles 0..35px pans, tooltips, and mild zoom without grid aliasing.
    points = cv2.goodFeaturesToTrack(before, 110, .016, 7, blockSize=5)
    if points is not None and len(points) >= 8:
        direct = _run_paragon_lk(before, after, points, left, top, coarse=None)
        if direct is not None:
            return direct

    # Stage 2: 5-patch normalized correlation (downscaled for <0.4ms) + seeded PyrLK
    # handles >180px/frame fast drags & live zoom.
    if before.shape[1] > 220 or before.shape[0] > 140:
        b_small = cv2.resize(before, (200, 128), interpolation=cv2.INTER_AREA)
        a_small = cv2.resize(after, (200, 128), interpolation=cv2.INTER_AREA)
        coarse = _estimate_motion(b_small, a_small, (left, top, right, bottom))
    else:
        coarse = _estimate_motion(before, after, (left, top, right, bottom))
    if coarse is not None:
        ds_c, tx_c, ty_c, n_in = coarse
        if points is not None and len(points) >= 8:
            seeded = _run_paragon_lk(before, after, points, left, top, coarse=(ds_c, tx_c, ty_c))
            if seeded is not None:
                return seeded
        # Accept high-consensus 5-patch estimate directly on extreme drags where corners leave frame.
        if n_in >= 3 and (max(abs(tx_c), abs(ty_c)) >= 20.0 or abs(ds_c - 1.0) >= 0.04):
            return ds_c, tx_c, ty_c

    # A static board may be largely hidden by a card. Leave independently
    # stationary patches in place rather than using motion from the card.
    if unchanged_fraction(before, after) >= .26 and _stationary_under_tooltip(before, after):
        return 1.0, 0.0, 0.0
    return None


def paragon_view_shift(reference, image, sidebar):
    """Verify board travel from surviving corners, not from the focus/tooltip card."""
    motion = _estimate_paragon_motion(reference, image, sidebar)
    if motion is None:
        return None
    ds, tx, ty = motion
    if abs(ds - 1.0) > 0.04:
        return None
    return tx, ty


def _filter_occluded_markers(aligned, image, projected_markers, sidebar, motion=None):
    """Omit projected markers whose local node patch is covered by native focus/tooltip UI."""
    left, top, right, bottom = board_bounds(image.shape, sidebar)
    diff = cv2.absdiff(aligned, image)
    visible = []
    for px, py, radius in projected_markers:
        if not (left + radius < px < right - radius and top + radius < py < bottom - radius):
            continue
        if motion is not None:
            # Newly scrolled-in nodes were outside the reference board viewport;
            # their warped reference patch is invalid, so keep them visible directly.
            ds, tx, ty = motion
            orig_r = radius / ds if ds > 1e-4 else radius
            orig_x = (px - tx) / ds if ds > 1e-4 else px
            orig_y = (py - ty) / ds if ds > 1e-4 else py
            if not (left + orig_r < orig_x < right - orig_r and top + orig_r < orig_y < bottom - orig_r):
                visible.append((px, py, radius))
                continue
        cx, cy = round(px), round(py)
        pad = max(2, round(radius + 1))
        area = np.s_[max(top, cy-pad):min(bottom, cy+pad+1), max(left, cx-pad):min(right, cx+pad+1)]
        patch = diff[area]
        if not patch.size:
            continue
        if float((patch > 24).mean()) > .22:
            # Holding Ctrl draws a golden grid border on the cell perimeter while leaving the node core intact.
            core = max(2, round(radius * .75))
            inner = np.s_[max(top, cy-core):min(bottom, cy+core+1), max(left, cx-core):min(right, cx+core+1)]
            inner_patch = diff[inner]
            inner_before = cv2.meanStdDev(aligned[inner])[1].item() if inner_patch.size else 0.0
            if inner_before < 12 or cv2.meanStdDev(image[inner])[1].item() < inner_before * .35:
                continue
            # Animated node glow changes luminance without replacing the glyph.
            if float((inner_patch > 24).mean()) > .10:
                similarity = cv2.matchTemplate(image[inner], aligned[inner], cv2.TM_CCOEFF_NORMED)
                if similarity.item() < .88:
                    continue
        # A dark tooltip can erase a sparse node while barely changing its background.
        before_contrast = cv2.meanStdDev(aligned[area])[1].item()
        if before_contrast >= 12 and cv2.meanStdDev(image[area])[1].item() < before_contrast * .35:
            continue
        visible.append((px, py, radius))
    return visible


def visible_paragon_markers(reference, image, markers, shift, sidebar):
    """Omit markers when the local node patch is covered by native focus UI."""
    if len(shift) == 3:
        ds, tx, ty = shift
    else:
        ds, (tx, ty) = 1.0, shift
    aligned = _warp_reference(reference, image.shape, ds, tx, ty)
    projected = [(x * ds + tx, y * ds + ty, radius * ds) for x, y, radius in markers]
    return _filter_occluded_markers(aligned, image, projected, sidebar)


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
    if sidebar:
        return (max(0, ability_x(w, h, .65, True)), round(h * .22),
                ability_x(w, h, .986, True), round(h * .785))
    # Left Glyph panel scales with viewport height (~0.33*h), not width.
    left = min(round(w * .30), round(h * .345))
    right = max(left + 40, w - round(h * .035))
    return left, round(h * .07), min(w, right), round(h * .94)


def _visible_board_count(states, shape, sidebar):
    """Count how many tracked boards currently have meaningful visible cells inside the viewport."""
    if not states:
        return 0
    left, top, right, bottom = board_bounds(shape, sidebar)
    visible = 0
    for s in states:
        count = 0
        for y, x in s.cells:
            px, py = s.x0 + x * s.step, s.y0 + y * s.step
            if left <= px < right and top <= py < bottom:
                count += 1
                if count >= 10:
                    visible += 1
                    break
    return visible


@lru_cache(maxsize=64)
def _board_template(cells, step):
    ys, xs = zip(*cells)
    min_y, max_y = min(ys), max(ys)
    min_x, max_x = min(xs), max(xs)
    # Include empty guard flanks inside the 21x21 Paragon board bounds (0..20)
    # so narrow boards (e.g., Starter board x=5..15) penalize real nodes on their flanks
    # and cannot false-match inside full 21x21 boards when zoomed in.
    pad_x = 5 if (max_x - min_x) <= 14 else 2
    pad_y = 2
    x0 = max(0, min_x - pad_x)
    x1 = min(20, max_x + pad_x)
    y0 = max(0, min_y - pad_y)
    y1 = min(20, max_y + pad_y)
    cell_set = set(cells)
    shape = (round((y1 - y0) * step) + 1, round((x1 - x0) * step) + 1)
    occupied = np.zeros(shape, np.float32)
    empty = np.zeros(shape, np.float32)
    for y in range(y0, y1 + 1):
        ry = round((y - y0) * step)
        for x in range(x0, x1 + 1):
            rx = round((x - x0) * step)
            if (y, x) in cell_set:
                occupied[ry, rx] = 1
            else:
                empty[ry, rx] = 1
    return x0, y0, occupied, empty


@lru_cache(maxsize=96)
def _board_match_data(cells, step):
    x0, y0, occupied, empty = _board_template(cells, step)
    occ_ry, occ_rx = np.nonzero(occupied)
    emp_ry, emp_rx = np.nonzero(empty)
    signed = (occupied - 1.25 * empty).astype(np.float32)
    occ_int = cv2.integral(occupied).astype(np.float32)
    return (
        x0,
        y0,
        signed,
        occ_int,
        occ_ry.astype(np.int32),
        occ_rx.astype(np.int32),
        emp_ry.astype(np.int32),
        emp_rx.astype(np.int32),
    )


def _fast_visible_counts(integral_img, th, tw, ch, cw, pad):
    """Exact 2D visible occupied-cell counts for every matchTemplate shift via integral image."""
    out_h = ch + 2 * pad - th + 1
    out_w = cw + 2 * pad - tw + 1
    vs = np.arange(out_h, dtype=np.int32)
    us = np.arange(out_w, dtype=np.int32)
    ty0 = np.clip(pad - vs, 0, th)
    ty1 = np.clip(pad + ch - vs, 0, th)
    tx0 = np.clip(pad - us, 0, tw)
    tx1 = np.clip(pad + cw - us, 0, tw)
    return (
        integral_img[ty1[:, None], tx1[None, :]]
        - integral_img[ty0[:, None], tx1[None, :]]
        - integral_img[ty1[:, None], tx0[None, :]]
        + integral_img[ty0[:, None], tx0[None, :]]
    )


def _node_prob_map(crop_f, step):
    """Return (prob, sharp): clipped high-recall node map + unclipped center-peaked map."""
    sigma_bg = max(2.0, step * 0.62)
    sigma_fg = max(1.0, step * 0.20)
    pos = np.maximum(0.0, crop_f - cv2.GaussianBlur(crop_f, (0, 0), sigma_bg))
    raw = cv2.GaussianBlur(pos, (0, 0), sigma_fg)
    norm = raw / (raw + 25.0)
    prob = np.clip((norm - 0.12) / 0.14, 0.0, 1.0).astype(np.float32)
    sharp = (raw / (raw + 45.0)).astype(np.float32)
    return prob, sharp


@lru_cache(maxsize=24)
def _visible_counts(ch, cw, pad, cells, step):
    _x0, _y0, occupied, _empty = _board_template(cells, step)
    if occupied.shape[0] > ch + 2 * pad or occupied.shape[1] > cw + 2 * pad:
        return None
    visible = np.zeros((ch + 2 * pad, cw + 2 * pad), dtype=np.float32)
    visible[pad:pad + ch, pad:pad + cw] = 1
    return cv2.matchTemplate(visible, occupied, cv2.TM_CCORR)


def _locate_boards_detailed(gray, boards, sidebar=False):
    left, top, right, bottom = board_bounds(gray.shape, sidebar)
    crop = gray[top:bottom, left:right]
    ch, cw = crop.shape
    if min(ch, cw) < 24:
        return _LocateResult([], [])
    image = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 6)).apply(crop)
    smooth = cv2.medianBlur(image, 3)
    passes = ((5, 2, 4, 6), (7, 3, 7, 8), (7, 6, 10, 12), (7, 9, 15, 12))
    circles = [cv2.HoughCircles(smooth, cv2.HOUGH_GRADIENT, 1, min_dist, param1=68,
                                param2=threshold, minRadius=lo, maxRadius=hi)
               for min_dist, lo, hi, threshold in passes]
    groups = [group[0] for group in circles if group is not None]
    if not groups:
        return _LocateResult([], [])
    points = np.concatenate(groups)
    delta = np.abs(points[:, None, :2] - points[None, :, :2])
    gaps = np.concatenate((delta[:, :, 0][delta[:, :, 1] < 2],
                           delta[:, :, 1][delta[:, :, 0] < 2]))
    gaps = gaps[(gaps >= 6) & (gaps < 36)]
    if not len(gaps):
        return _LocateResult([], [])
    weights = np.bincount(np.rint(gaps * 2).astype(int), minlength=74)
    pitches = sorted(range(12, 72), key=lambda k: weights[k], reverse=True)[:5]
    pitch_groups = [tuple(pitch / 2 + off for off in (0, -.25, .25)) for pitch in pitches]
    pitch_groups.append((12.25, 12.5, 12.75, 13.0))

    crop_f = crop.astype(np.float32)
    norm_boards = [(tuple(cells), tuple(targets)) for cells, targets in boards]
    seen_steps = set()
    prob_cache = {}
    best_global_total = -1.0
    best_global_matches = []
    best_global_sep = 0.0

    def _eval_step(step):
        nonlocal best_global_total, best_global_matches, best_global_sep, best_global_step
        if step in seen_steps or step <= 5.0:
            return
        seen_steps.add(step)
        min_ratio, max_ratio = .28, .52
        matched_pts = points[(points[:, 2] >= step * min_ratio) & (points[:, 2] <= step * max_ratio)]
        if len(matched_pts) < 16:
            return
        # Size padding dynamically to board span so zoomed-in or edge-clipped boards never clamp.
        pad = max(140, round(step * 18.5))
        stamp_r = 2 if step < 9.5 else 3
        circ_mask = np.zeros((ch + 2 * pad, cw + 2 * pad), dtype=np.float32)
        for x, y, _radius in matched_pts:
            cv2.circle(circ_mask, (round(x) + pad, round(y) + pad), stamp_r, 1.0, -1)

        prob_key = round(step * 2) / 2.0
        cached_maps = prob_cache.get(prob_key)
        if cached_maps is None:
            cached_maps = _node_prob_map(crop_f, float(prob_key))
            prob_cache[prob_key] = cached_maps
        prob_crop, sharp_crop = cached_maps
        prob_pad = np.zeros((ch + 2 * pad, cw + 2 * pad), dtype=np.float32)
        prob_pad[pad:pad + ch, pad:pad + cw] = prob_crop
        sharp_pad = np.zeros((ch + 2 * pad, cw + 2 * pad), dtype=np.float32)
        sharp_pad[pad:pad + ch, pad:pad + cw] = sharp_crop

        step_cands = []
        for i, (cells, targets) in enumerate(norm_boards):
            if not cells or not targets:
                continue
            x0, y0, signed, occ_int, occ_ry, occ_rx, emp_ry, emp_rx = _board_match_data(cells, step)
            th, tw = signed.shape
            if th > prob_pad.shape[0] or tw > prob_pad.shape[1]:
                continue
            net = cv2.matchTemplate(prob_pad, signed, cv2.TM_CCORR)
            if float(net.max()) < 9.0:
                continue
            vis_occ = _fast_visible_counts(occ_int, th, tw, ch, cw, pad)
            min_occ = 15.0 if len(cells) < 90 else 18.0
            valid = (vis_occ >= min_occ) & (net >= min_occ * 0.42)
            if not np.any(valid):
                continue
            rank_map = np.where(valid, (net / np.maximum(vis_occ, 16.0)) * np.sqrt(np.maximum(net, 0.0)), 0.0)
            _, best_rank, _, (u, v) = cv2.minMaxLoc(rank_map)
            if best_rank <= 0:
                continue

            oy, ox = v + occ_ry, u + occ_rx
            in_occ = (oy >= pad) & (oy < pad + ch) & (ox >= pad) & (ox < pad + cw)
            vo_v = int(in_occ.sum())
            if vo_v < min_occ:
                continue
            oh_v = float(prob_pad[oy[in_occ], ox[in_occ]].sum())
            ch_v = float(circ_mask[oy[in_occ], ox[in_occ]].sum())
            occ_ratio = oh_v / max(vo_v, 16)
            circ_ratio = ch_v / max(vo_v, 16)

            if len(emp_ry):
                ey, ex = v + emp_ry, u + emp_rx
                in_emp = (ey >= pad) & (ey < pad + ch) & (ex >= pad) & (ex < pad + cw)
                ve_v = int(in_emp.sum())
                eh_v = float(prob_pad[ey[in_emp], ex[in_emp]].sum()) if ve_v > 0 else 0.0
                emp_ratio = eh_v / max(ve_v, 16)
            else:
                eh_v = 0.0
                emp_ratio = 0.0

            min_circ = 0.22 if step >= 9.5 else 0.0
            if occ_ratio < 0.60 or emp_ratio > 0.22 or circ_ratio < min_circ or (occ_ratio - emp_ratio) < 0.48:
                continue
            bx0 = u - pad - x0 * step + left
            by0 = v - pad - y0 * step + top
            sharp_occ = float(sharp_pad[oy[in_occ], ox[in_occ]].mean())
            sharp_emp = (
                float(sharp_pad[ey[in_emp], ex[in_emp]].mean())
                if (len(emp_ry) and ve_v > 0)
                else 0.0
            )
            score_val = (
                (occ_ratio - 1.05 * emp_ratio)
                * float(np.sqrt(max(oh_v - 1.15 * eh_v, 0.0)))
                * (1.0 + 0.85 * max(0.0, sharp_occ - 0.55 * sharp_emp))
            )
            step_cands.append((score_val, i, step, bx0, by0, occ_ratio - emp_ratio))

        if not step_cands:
            return
        # All boards visible on the same Paragon screen share one consistent zoom step.
        step_cands.sort(reverse=True)
        accepted_pts = []
        chosen = []
        total_score = 0.0
        max_sep = 0.0
        for val, i, st, bx0, by0, sep in step_cands:
            cells, _targets = norm_boards[i]
            projected = np.asarray([(bx0 + x * st, by0 + y * st) for y, x in cells])
            overlaps = False
            for other in accepted_pts:
                distance = projected[:, None, :] - other[None, :, :]
                if ((distance ** 2).sum(axis=2).min(axis=1) < (st * .55) ** 2).sum() >= 6:
                    overlaps = True
                    break
            if overlaps:
                continue
            accepted_pts.append(projected)
            chosen.append((i, st, bx0, by0))
            total_score += val
            max_sep = max(max_sep, sep)

        if total_score > best_global_total:
            best_global_total = total_score
            best_global_matches = chosen
            best_global_sep = max_sep
            best_global_step = step

    best_global_step = None
    for step_group in pitch_groups:
        for step in step_group:
            _eval_step(step)
        if best_global_sep >= 0.78 and best_global_matches and best_global_step is not None:
            # Hill-climb +-0.25 around the winning step so we never stop on the flank of the true pitch.
            for _ in range(3):
                prev_best = best_global_step
                _eval_step(round((prev_best - 0.25) * 4) / 4.0)
                _eval_step(round((prev_best + 0.25) * 4) / 4.0)
                if best_global_step == prev_best:
                    break
            break

    states = []
    for i, step, x0, y0 in best_global_matches:
        cells, targets = norm_boards[i]
        ys, xs = zip(*cells)
        cell_set = set(cells)
        holes = tuple(
            (y, x)
            for y in range(min(ys), max(ys) + 1)
            for x in range(min(xs), max(xs) + 1)
            if (y, x) not in cell_set
        )
        states.append(ParagonBoardState(step, float(x0), float(y0), cells, targets, holes))
    if states:
        states, _ = _snap_paragon_boards(gray, states, sidebar, allow_scale=True, refine_locate=True)
    markers = _project_board_markers(states, gray.shape, sidebar)
    return _LocateResult(markers, states)


def locate_boards(gray, boards, sidebar=False):
    return _locate_boards_detailed(gray, boards, sidebar=sidebar).markers


def paragon_tab_active(frame, sidebar=False):
    return abilities_tab_active(frame, "paragon", sidebar)
