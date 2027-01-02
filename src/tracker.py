"""Register the game map to Helltides terrain and follow it between searches."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import logging
import time

import cv2
import numpy as np

from skill_highlight import _estimate_motion, unchanged_fraction


RELOCK_SECONDS = 0.50
HEALTHY_MOVING_RELOCK_SECONDS = 2.50
HEALTHY_FLOW_POINTS = 18
STATIC_RELOCK_SECONDS = 5.0
UNLOCKED_SEARCH_SECONDS = 1.0
UNLOCKED_MAX_BACKOFF = 5.0
MAX_TRACK_SECONDS = 1.4
MAX_RELOCK_FRAME_AGE = 1.0
MAX_STATIC_RELOCK_AGE = 2.0
_STATIC_RELOCK_UNCHANGED = 0.90
_STALE_LOG_INTERVAL = 5.0
MAX_FLOW_POINTS = 160
SIFT_FEATURES = 1400
_THUMB_SIZE = (200, 128)
_STATIC_MEAN_DIFF = 0.35
_COARSE_DIFF_MIN = 4.0
_MAX_LEAD_PX = 38.0


@dataclass
class Lock:
    region: str
    terrain: np.ndarray
    screen: np.ndarray
    markers: np.ndarray
    kinds: tuple[str, ...]
    matrix: np.ndarray
    verified_at: float
    anchor_frame: np.ndarray | None = None
    anchor_terrain: np.ndarray | None = None
    anchor_screen: np.ndarray | None = None


def _map_roi(shape):
    h, w = shape[:2]
    return int(w * .05), int(h * .14), int(w * .94), int(h * .91)


def _map_thumb(image):
    left, top, right, bottom = _map_roi(image.shape)
    return cv2.resize(image[top:bottom, left:right], _THUMB_SIZE, interpolation=cv2.INTER_AREA)


def fit(terrain, screen, minimum, coverage, tolerance=3.5):
    if len(terrain) < minimum:
        return None
    matrix, accepted = cv2.estimateAffinePartial2D(
        terrain, screen, method=cv2.RANSAC, ransacReprojThreshold=tolerance,
        maxIters=450, confidence=0.99,
    )
    if matrix is None:
        return None
    a, b = matrix[0, :2]
    if not (0.08 < a < 7 and abs(b) < a * 0.045):
        return None
    inliers = accepted.ravel().astype(bool)
    terrain, screen = terrain[inliers], screen[inliers]
    if len(terrain) < minimum or len(terrain) / len(inliers) < 0.26:
        return None
    spread = np.ptp(screen, axis=0)
    if min(spread) < coverage or np.prod(spread) < coverage ** 2 * 1.8:
        return None
    return matrix, terrain, screen


class MapTracker:
    def __init__(self, maps):
        self.sift = cv2.SIFT_create(nfeatures=SIFT_FEATURES, contrastThreshold=0.027)
        self.regions = []
        for name, image, markers, *extra in maps:
            kinds = extra[0] if extra else ("worm",) * len(markers)
            # Keep every octave in original map pixels with FLANN KD-trees (trees=4) for fast matching.
            points, features = [], []
            for ratio in (1., .28):
                layer = image if ratio == 1 else cv2.resize(
                    image, None, fx=ratio, fy=ratio, interpolation=cv2.INTER_AREA)
                keys, desc = self.sift.detectAndCompute(layer, None)
                if desc is None:
                    continue
                points.extend(((k.pt[0] + .5) / ratio - .5, (k.pt[1] + .5) / ratio - .5,
                               k.angle, k.size / ratio) for k in keys)
                features.append(desc)
            if len(points) < 2:
                continue
            index = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=32))
            index.add([np.vstack(features)])
            index.train()
            self.regions.append((name, np.float32(points), index, markers, kinds))
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="world-map")
        self.pending = None
        self.generation = 0
        self.reset()

    def close(self):
        self.generation += 1
        if self.pending and self.pending.cancel():
            self.pending = None
        self.executor.shutdown(wait=False, cancel_futures=True)

    def reset(self):
        self.previous = None
        self.prev_thumb = None
        self.last_failed_thumb = None
        self.static = False
        self.locks = {}
        self.last_search = float("-inf")
        self.fail_backoff = UNLOCKED_SEARCH_SECONDS
        self._last_stale_log = float("-inf")
        self._vel = (0.0, 0.0)
        self._vel_frames = 0
        self._prev_update_at = None
        self._moving_frames = 0
        self.generation += 1
        if self.pending and self.pending.cancel():
            self.pending = None

    def find(self, image, now):
        h, w = image.shape
        mask = np.zeros((h, w), dtype=np.uint8)
        mask[int(h*.14):int(h*.91), int(w*.05):int(w*.94)] = 255
        mask[:int(h*.25), int(w*.83):] = 0
        keypoints, descriptors = self.sift.detectAndCompute(image, mask)
        if descriptors is None:
            return {}
        # Include a smaller view for enlarged roads, in the same client space.
        ratio = .35
        small = cv2.resize(image, None, fx=ratio, fy=ratio, interpolation=cv2.INTER_AREA)
        small_mask = cv2.resize(mask, small.shape[::-1], interpolation=cv2.INTER_NEAREST)
        extra, desc = self.sift.detectAndCompute(small, small_mask)
        if desc is not None:
            for k in extra:
                k.pt = ((k.pt[0] + .5) / ratio - .5, (k.pt[1] + .5) / ratio - .5)
                k.size /= ratio
            keypoints = (*keypoints, *extra)
            descriptors = np.vstack((descriptors, desc))
        screen = np.float32([point.pt for point in keypoints])
        locks = {}
        for name, terrain, index, markers, kinds in self.regions:
            matched = {}
            for pair in index.knnMatch(descriptors, k=2):
                if len(pair) != 2:
                    continue
                first, second = pair
                if first.distance >= second.distance * .94:
                    continue
                # The world map never rotates. Reject inconsistent local directions.
                key = keypoints[first.queryIdx]
                if abs((key.angle - float(terrain[first.trainIdx, 2]) + 180) % 360 - 180) > 16:
                    continue
                old = matched.get(first.trainIdx)
                if old is None or old.distance > first.distance:
                    matched[first.trainIdx] = first
            candidates = list(matched.values())
            if len(candidates) < 10:
                continue
            scales = np.array([keypoints[m.queryIdx].size / terrain[m.trainIdx, 3] for m in candidates])
            src = terrain[[m.trainIdx for m in candidates], :2]
            dst = screen[[m.queryIdx for m in candidates]]
            result = None
            # Compare nearby zoom levels before fitting to reject lookalike roads.
            for scale in (.16, .25, .4, .63, 1., 1.6, 2.5, 4., 6.3):
                keep = (scales > scale * .68) & (scales < scale * 1.47)
                trial = fit(src[keep], dst[keep], 10, h * .075, 5.5 if scale >= 2.5 else 3.5)
                if trial and (result is None or len(trial[1]) > len(result[1])):
                    result = trial
            if result:
                matrix, source, target = result
                if len(source) > MAX_FLOW_POINTS:
                    # SIFT returns points throughout the image. Keep a bounded
                    # sample so optical flow stays responsive on a dense map.
                    keep = np.linspace(0, len(source) - 1, MAX_FLOW_POINTS, dtype=int)
                    source, target = source[keep], target[keep]
                locks[name] = Lock(
                    name, source, target, markers, kinds, matrix, now,
                    anchor_frame=image, anchor_terrain=source, anchor_screen=target,
                )
        return locks

    def move(self, image, now, prev_thumb=None, curr_thumb=None, *, refine=True):
        moved = self._advance(
            self.locks, self.previous, image, now,
            prev_thumb=prev_thumb, curr_thumb=curr_thumb,
        )
        if not moved or not refine:
            return moved
        # Snap directly back to each region's SIFT-verified keyframe whenever enough
        # anchor points remain inside the viewport, eliminating multi-frame chain drift.
        for name, lock in list(moved.items()):
            refined = self._refine_from_anchor(lock, image, self.previous)
            if refined is not None:
                moved[name] = refined
        return moved

    @staticmethod
    def _refine_from_anchor(lock, image, previous):
        anchor = lock.anchor_frame
        if (anchor is None or anchor is previous or anchor.shape != image.shape
                or lock.anchor_terrain is None or lock.anchor_screen is None
                or len(lock.anchor_terrain) < 14):
            return None
        h, w = image.shape
        pred = cv2.transform(lock.anchor_terrain[None], lock.matrix)[0]
        vis = (
            (pred[:, 0] > .05 * w) & (pred[:, 0] < .91 * w)
            & (pred[:, 1] > .12 * h) & (pred[:, 1] < .94 * h)
        )
        if int(vis.sum()) < 14:
            return None
        a0 = lock.anchor_screen[vis]
        p0 = pred[vis]
        if min(np.ptp(p0, axis=0)) < h * .075:
            return None
        a_norm = float(np.linalg.norm(a0 - a0.mean(axis=0)))
        p_norm = float(np.linalg.norm(p0 - p0.mean(axis=0)))
        if a_norm < 1e-3:
            return None
        s_ratio = p_norm / a_norm
        if not (0.72 <= s_ratio <= 1.38):
            return None
        before = a0.reshape(-1, 1, 2).astype(np.float32)
        seed = p0.reshape(-1, 1, 2).astype(np.float32)
        after, success, error = cv2.calcOpticalFlowPyrLK(
            anchor, image, before, seed.copy(),
            winSize=(25, 25), maxLevel=3, flags=cv2.OPTFLOW_USE_INITIAL_FLOW,
        )
        if after is None:
            return None
        after_xy = after.reshape(-1, 2)
        inv_seed = (a0 + (after_xy - p0) / s_ratio).reshape(-1, 1, 2).astype(np.float32)
        back, returned, _ = cv2.calcOpticalFlowPyrLK(
            image, anchor, after, inv_seed,
            winSize=(25, 25), maxLevel=3, flags=cv2.OPTFLOW_USE_INITIAL_FLOW,
        )
        if back is None:
            return None
        good = (success.ravel() & returned.ravel()).astype(bool)
        good &= np.linalg.norm((back - before).reshape(-1, 2), axis=1) < 1.6
        good &= error.ravel() < 20
        good &= (after_xy[:, 0] > .05 * w) & (after_xy[:, 0] < .91 * w)
        good &= (after_xy[:, 1] > .12 * h) & (after_xy[:, 1] < .94 * h)
        tolerance = 5.5 if lock.matrix[0, 0] > 2 else 3.5
        result = fit(lock.anchor_terrain[vis][good], after_xy[good], 12, h * .075, tolerance)
        if not result:
            return None
        matrix, source, target = result
        return Lock(
            lock.region, source, target, lock.markers, lock.kinds, matrix, lock.verified_at,
            anchor_frame=lock.anchor_frame,
            anchor_terrain=lock.anchor_terrain,
            anchor_screen=lock.anchor_screen,
        )

    @staticmethod
    def _advance_lk(tracked, previous, image, coarse=None):
        before = np.concatenate([lock.screen for lock in tracked]).reshape(-1, 1, 2).astype(np.float32)
        if coarse is not None:
            ds_c, tx_c, ty_c = coarse
            seed = (before * ds_c + np.float32([tx_c, ty_c])).astype(np.float32)
            after, success, error = cv2.calcOpticalFlowPyrLK(
                previous, image, before, seed.copy(),
                winSize=(25, 25), maxLevel=4, flags=cv2.OPTFLOW_USE_INITIAL_FLOW,
            )
            if after is None:
                return {}
            inv_seed = ((after - np.float32([tx_c, ty_c])) / ds_c).astype(np.float32)
            back, returned, _ = cv2.calcOpticalFlowPyrLK(
                image, previous, after, inv_seed,
                winSize=(25, 25), maxLevel=4, flags=cv2.OPTFLOW_USE_INITIAL_FLOW,
            )
        else:
            after, success, error = cv2.calcOpticalFlowPyrLK(
                previous, image, before, None, winSize=(25, 25), maxLevel=4,
            )
            if after is None:
                return {}
            back, returned, _ = cv2.calcOpticalFlowPyrLK(
                image, previous, after, None, winSize=(25, 25), maxLevel=4,
            )
        if back is None:
            return {}
        good = (success.ravel() & returned.ravel()).astype(bool)
        good &= np.linalg.norm((back - before).reshape(-1, 2), axis=1) < 1.6
        good &= error.ravel() < 20
        h, w = image.shape
        xy = after.reshape(-1, 2)
        good &= (xy[:, 0] > .05 * w) & (xy[:, 0] < .91 * w)
        good &= (xy[:, 1] > .12 * h) & (xy[:, 1] < .94 * h)
        moved, start = {}, 0
        for lock in tracked:
            end = start + len(lock.screen)
            keep = good[start:end]
            tolerance = 5.5 if lock.matrix[0, 0] > 2 else 3.5
            result = fit(lock.terrain[keep], xy[start:end][keep], 9, h * .075, tolerance)
            if result:
                matrix, source, target = result
                moved[lock.region] = Lock(
                    lock.region, source, target, lock.markers, lock.kinds, matrix, lock.verified_at,
                    anchor_frame=lock.anchor_frame,
                    anchor_terrain=lock.anchor_terrain,
                    anchor_screen=lock.anchor_screen,
                )
            start = end
        return moved

    @staticmethod
    def _advance(locks, previous, image, now, prev_thumb=None, curr_thumb=None,
                 max_age=MAX_TRACK_SECONDS):
        if previous is None or previous.shape != image.shape:
            return {}
        tracked = [lock for lock in locks.values()
                   if now - lock.verified_at <= max_age and len(lock.screen)]
        if not tracked:
            return {}
        # Estimate coarse pan/zoom via 5-patch correlation only on large rapid swipes;
        # normal drags stay well inside PyrLK(maxLevel=4)'s +-60px single-pass radius.
        p_thumb = prev_thumb if prev_thumb is not None else _map_thumb(previous)
        c_thumb = curr_thumb if curr_thumb is not None else _map_thumb(image)
        coarse = None
        if float(cv2.absdiff(p_thumb, c_thumb).mean()) >= _COARSE_DIFF_MIN:
            est = _estimate_motion(p_thumb, c_thumb, _map_roi(image.shape))
            if est is not None:
                ds_c, tx_c, ty_c, _n_in = est
                if abs(ds_c - 1.0) >= 0.004 or max(abs(tx_c), abs(ty_c)) >= 4.0:
                    coarse = (ds_c, tx_c, ty_c)
        if coarse is not None:
            moved = MapTracker._advance_lk(tracked, previous, image, coarse=coarse)
            if len(moved) < len(tracked):
                missed = [lock for lock in tracked if lock.region not in moved]
                moved.update(MapTracker._advance_lk(missed, previous, image, coarse=None))
            return moved
        return MapTracker._advance_lk(tracked, previous, image, coarse=None)

    def _update_velocity(self, prev_locks, moved, dt, shape):
        if not prev_locks or not moved or not (0.004 <= dt <= 0.08):
            self._vel = (0.0, 0.0)
            self._vel_frames = 0
            return
        h, w = shape[:2]
        cx, cy = w * 0.5, h * 0.5
        dxs, dys = [], []
        for name, lock in moved.items():
            old = prev_locks.get(name)
            if old is None:
                continue
            s_old = float(old.matrix[0, 0])
            s_new = float(lock.matrix[0, 0])
            if s_old < 1e-4 or abs(s_new - s_old) > 0.015 * s_old:
                self._vel = (0.0, 0.0)
                self._vel_frames = 0
                return
            # Measure true screen-center displacement (immune to scale wobble at terrain origin).
            tx = (cx - float(old.matrix[0, 2])) / s_old
            ty = (cy - float(old.matrix[1, 2])) / s_old
            nx = float(lock.matrix[0, 0]) * tx + float(lock.matrix[0, 1]) * ty + float(lock.matrix[0, 2])
            ny = float(lock.matrix[1, 0]) * tx + float(lock.matrix[1, 1]) * ty + float(lock.matrix[1, 2])
            dxs.append(nx - cx)
            dys.append(ny - cy)
        if not dxs:
            self._vel = (0.0, 0.0)
            self._vel_frames = 0
            return
        vx = float(np.median(dxs)) / dt
        vy = float(np.median(dys)) / dt
        speed = float(np.hypot(vx, vy))
        if speed < 30.0:
            self._vel = (0.0, 0.0)
            self._vel_frames = 0
            return
        pvx, pvy = self._vel
        prev_speed = float(np.hypot(pvx, pvy))
        if prev_speed >= 30.0:
            cos_sim = (vx * pvx + vy * pvy) / (speed * prev_speed)
            if cos_sim < 0.70:
                # Direction reversed or sharp turn -> reset immediately to prevent overshoot.
                self._vel = (vx, vy)
                self._vel_frames = 1
                return
            self._vel = (0.45 * pvx + 0.55 * vx, 0.45 * pvy + 0.55 * vy)
            self._vel_frames = min(10, self._vel_frames + 1)
        else:
            self._vel = (vx, vy)
            self._vel_frames = 1

    def update(self, image, *, lead_seconds=0.0):
        now = time.monotonic()
        prev_at = self._prev_update_at
        self._prev_update_at = now
        if self.previous is not None and image.shape != self.previous.shape:
            self.reset()
            self._prev_update_at = now
        thumb = _map_thumb(image)
        prev_thumb = self.prev_thumb
        stability = unchanged_fraction(prev_thumb, thumb) if prev_thumb is not None else 0.0
        mean_diff = float(cv2.absdiff(prev_thumb, thumb).mean()) if prev_thumb is not None else 255.0
        self.prev_thumb = thumb

        # On a stationary locked World Map, skip optical flow and SIFT relocks completely.
        is_stationary = self.previous is not None and stability >= 0.96 and mean_diff < _STATIC_MEAN_DIFF
        prev_locks = self.locks
        if is_stationary and self.locks:
            self.static = True
            self._moving_frames = 0
            self._vel = (0.0, 0.0)
            self._vel_frames = 0
            moved = {
                name: Lock(
                    lock.region, lock.terrain, lock.screen, lock.markers, lock.kinds, lock.matrix, now,
                    anchor_frame=lock.anchor_frame,
                    anchor_terrain=lock.anchor_terrain,
                    anchor_screen=lock.anchor_screen,
                )
                for name, lock in self.locks.items()
            }
        else:
            self.static = False
            self._moving_frames += 1
            moved = self.move(image, now, prev_thumb=prev_thumb, curr_thumb=thumb, refine=True)
            if lead_seconds > 0.0 and prev_at is not None:
                self._update_velocity(prev_locks, moved, now - prev_at, image.shape)
            else:
                self._vel = (0.0, 0.0)
                self._vel_frames = 0

        if self.pending is not None and self.pending.done():
            generation, captured_at, relock_frame, locks, *extra = self.pending.result()
            job_thumb = extra[0] if extra else None
            self.pending = None
            if generation == self.generation:
                age = now - captured_at
                same_scene = (
                    job_thumb is not None
                    and unchanged_fraction(job_thumb, thumb) >= _STATIC_RELOCK_UNCHANGED
                )
                age_limit = MAX_STATIC_RELOCK_AGE if same_scene else MAX_RELOCK_FRAME_AGE
                if locks and age <= age_limit:
                    # Attach the SIFT capture frame as the keyframe anchor for zero-drift tracking.
                    anchored = {
                        name: (
                            lock if lock.anchor_frame is not None else Lock(
                                lock.region, lock.terrain, lock.screen, lock.markers, lock.kinds,
                                lock.matrix, lock.verified_at,
                                anchor_frame=relock_frame,
                                anchor_terrain=lock.terrain,
                                anchor_screen=lock.screen,
                            )
                        )
                        for name, lock in locks.items()
                    }
                    # The asynchronous search describes a past capture. Only use it
                    # after matching that capture to the current frame; a bad bridge
                    # must never replace the latest incremental track.
                    bridged = self._advance(
                        anchored, relock_frame, image, now,
                        prev_thumb=job_thumb, curr_thumb=thumb,
                        max_age=max(MAX_TRACK_SECONDS, age_limit),
                    )
                    if age > MAX_RELOCK_FRAME_AGE:
                        bridged = {
                            name: Lock(
                                lock.region, lock.terrain, lock.screen, lock.markers, lock.kinds,
                                lock.matrix, now,
                                anchor_frame=lock.anchor_frame,
                                anchor_terrain=lock.anchor_terrain,
                                anchor_screen=lock.anchor_screen,
                            )
                            for name, lock in bridged.items()
                        }
                    moved.update(bridged)
                    self.last_failed_thumb = None
                    self.fail_backoff = UNLOCKED_SEARCH_SECONDS
                elif locks:
                    if now - self._last_stale_log >= _STALE_LOG_INTERVAL:
                        self._last_stale_log = now
                        logging.info(
                            "Discarded stale world map relock (age=%.2fs, limit=%.2fs, same_scene=%s, regions=%d)",
                            age, age_limit, same_scene, len(locks),
                        )
                elif not moved:
                    self.last_failed_thumb = job_thumb
                    self.fail_backoff = min(UNLOCKED_MAX_BACKOFF, self.fail_backoff * 2.0)

        if moved:
            if is_stationary:
                interval = STATIC_RELOCK_SECONDS
            elif all(len(lock.screen) >= HEALTHY_FLOW_POINTS for lock in moved.values()):
                interval = HEALTHY_MOVING_RELOCK_SECONDS
            else:
                interval = RELOCK_SECONDS
            should_search = now - self.last_search >= interval
        else:
            same_failed = (
                self.last_failed_thumb is not None
                and unchanged_fraction(self.last_failed_thumb, thumb) >= 0.90
            )
            should_search = not same_failed and now - self.last_search >= self.fail_backoff
        if self.pending is None and should_search:
            self.last_search = now
            # Copy so the worker keeps a stable frame while the main loop swaps buffers.
            generation = self.generation
            self.pending = self.executor.submit(self._find_frame, image.copy(), now, generation, thumb.copy())
        self.locks = moved
        self.previous = image
        return self.project(lead_seconds=lead_seconds)

    def _find_frame(self, image, now, generation, thumb=None):
        return generation, now, image, self.find(image, now), thumb

    def project(self, *, lead_seconds=0.0):
        lead_dx = lead_dy = 0.0
        if lead_seconds > 0.0 and not self.static and self._vel_frames >= 2:
            vx, vy = self._vel
            speed = float(np.hypot(vx, vy))
            if speed >= 35.0:
                ramp = min(1.0, (speed - 35.0) / 85.0)
                lead_dx = vx * lead_seconds * ramp
                lead_dy = vy * lead_seconds * ramp
                mag = float(np.hypot(lead_dx, lead_dy))
                if mag > _MAX_LEAD_PX:
                    scale_clamp = _MAX_LEAD_PX / mag
                    lead_dx *= scale_clamp
                    lead_dy *= scale_clamp
        markers = []
        for lock in self.locks.values():
            if not len(lock.markers):
                continue
            points = cv2.transform(lock.markers[None], lock.matrix)[0]
            scale = float(lock.matrix[0, 0])
            for (x, y), kind in zip(points.tolist(), lock.kinds):
                markers.append((x + lead_dx, y + lead_dy, kind, lock.region, scale))
        return markers
