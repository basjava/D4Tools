"""Register the game map to Helltides terrain and follow it between searches."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import time

import cv2
import numpy as np

from skill_highlight import unchanged_fraction


RELOCK_SECONDS = 0.75
STATIC_RELOCK_SECONDS = 5.0
UNLOCKED_SEARCH_SECONDS = 1.0
UNLOCKED_MAX_BACKOFF = 5.0
MAX_TRACK_SECONDS = 1.4
MAX_RELOCK_FRAME_AGE = 0.55
MAX_FLOW_POINTS = 160
SIFT_FEATURES = 1400


@dataclass
class Lock:
    region: str
    terrain: np.ndarray
    screen: np.ndarray
    markers: np.ndarray
    kinds: tuple[str, ...]
    matrix: np.ndarray
    verified_at: float


def fit(terrain, screen, minimum, coverage, tolerance=3.5):
    if len(terrain) < minimum:
        return None
    matrix, accepted = cv2.estimateAffinePartial2D(
        terrain, screen, method=cv2.RANSAC, ransacReprojThreshold=tolerance,
        maxIters=1800, confidence=0.995,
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
        self.matcher = cv2.BFMatcher(cv2.NORM_L2)
        self.regions = []
        for name, image, markers, *extra in maps:
            kinds = extra[0] if extra else ("worm",) * len(markers)
            # Store compact uint8 descriptors (~2.5 MB total vs ~57 MB for 7 FLANN KD-trees).
            points, features = [], []
            for ratio in (1., .28):
                layer = image if ratio == 1 else cv2.resize(
                    image, None, fx=ratio, fy=ratio, interpolation=cv2.INTER_AREA)
                keys, desc = self.sift.detectAndCompute(layer, None)
                if desc is None:
                    continue
                points.extend(((k.pt[0] + .5) / ratio - .5, (k.pt[1] + .5) / ratio - .5,
                               k.angle, k.size / ratio) for k in keys)
                features.append(np.clip(np.rint(desc), 0, 255).astype(np.uint8))
            if len(points) < 2:
                continue
            self.regions.append((name, np.float32(points), np.vstack(features), markers, kinds))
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
        for name, terrain, train_u8, markers, kinds in self.regions:
            matched = {}
            for pair in self.matcher.knnMatch(descriptors, train_u8.astype(np.float32), k=2):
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
                locks[name] = Lock(name, source, target, markers, kinds, matrix, now)
        return locks

    def move(self, image, now):
        return self._advance(self.locks, self.previous, image, now)

    @staticmethod
    def _advance(locks, previous, image, now):
        if previous is None or previous.shape != image.shape:
            return {}
        tracked = [lock for lock in locks.values()
                   if now - lock.verified_at <= MAX_TRACK_SECONDS and len(lock.screen)]
        if not tracked:
            return {}
        # Build the two image pyramids once per frame pair, not once per region.
        before = np.concatenate([lock.screen for lock in tracked]).reshape(-1, 1, 2)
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
        good &= (xy[:, 0] > .05*w) & (xy[:, 0] < .91*w)
        good &= (xy[:, 1] > .12*h) & (xy[:, 1] < .94*h)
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
                )
            start = end
        return moved

    def update(self, image):
        now = time.monotonic()
        if self.previous is not None and image.shape != self.previous.shape:
            self.reset()
        h, w = image.shape
        thumb = cv2.resize(
            image[int(h * .14):int(h * .91), int(w * .05):int(w * .94)],
            (192, 160),
            interpolation=cv2.INTER_AREA,
        )
        stability = unchanged_fraction(self.prev_thumb, thumb) if self.prev_thumb is not None else 0.0
        self.prev_thumb = thumb

        # On a stationary locked World Map, skip optical flow and SIFT relocks completely.
        is_stationary = self.previous is not None and stability >= 0.96
        if is_stationary and self.locks:
            self.static = True
            moved = {
                name: Lock(lock.region, lock.terrain, lock.screen, lock.markers, lock.kinds, lock.matrix, now)
                for name, lock in self.locks.items()
            }
        else:
            self.static = False
            moved = self.move(image, now)

        if self.pending is not None and self.pending.done():
            generation, captured_at, relock_frame, locks, *extra = self.pending.result()
            job_thumb = extra[0] if extra else None
            self.pending = None
            if generation == self.generation:
                if locks and now - captured_at <= MAX_RELOCK_FRAME_AGE:
                    # The asynchronous search describes a past capture. Only use it
                    # after matching that capture to the current frame; a bad bridge
                    # must never replace the latest incremental track.
                    moved.update(self._advance(locks, relock_frame, image, now))
                    self.last_failed_thumb = None
                    self.fail_backoff = UNLOCKED_SEARCH_SECONDS
                elif not locks and not moved:
                    self.last_failed_thumb = job_thumb
                    self.fail_backoff = min(UNLOCKED_MAX_BACKOFF, self.fail_backoff * 2.0)

        if moved:
            interval = STATIC_RELOCK_SECONDS if is_stationary else RELOCK_SECONDS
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
        return self.project()

    def _find_frame(self, image, now, generation, thumb=None):
        return generation, now, image, self.find(image, now), thumb

    def project(self):
        markers = []
        for lock in self.locks.values():
            if not len(lock.markers):
                continue
            points = cv2.transform(lock.markers[None], lock.matrix)[0]
            scale = float(lock.matrix[0, 0])
            for (x, y), kind in zip(points.tolist(), lock.kinds):
                markers.append((x, y, kind, lock.region, scale))
        return markers
