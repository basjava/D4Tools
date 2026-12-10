"""Register the game map to Helltides terrain and follow it between searches."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import time

import cv2
import numpy as np

RELOCK_SECONDS = 0.48
MAX_TRACK_SECONDS = 1.4
MAX_FLOW_POINTS = 160
MAX_SEARCH_AGE = .90


@dataclass
class Lock:
    region: str
    terrain: np.ndarray
    screen: np.ndarray
    markers: np.ndarray
    matrix: np.ndarray
    verified_at: float


def fit(terrain, screen, minimum, coverage):
    if len(terrain) < minimum:
        return None
    matrix, accepted = cv2.estimateAffinePartial2D(
        terrain, screen, method=cv2.RANSAC, ransacReprojThreshold=3.5,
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
    def __init__(self, maps, *, background=False):
        self.sift = cv2.SIFT_create(nfeatures=3400, contrastThreshold=0.027)
        self.regions = []
        for name, image, markers in maps:
            keypoints, descriptors = self.sift.detectAndCompute(image, None)
            if descriptors is None or len(descriptors) < 2:
                continue
            index = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=38))
            index.add([descriptors])
            index.train()
            self.regions.append((name, np.float32([p.pt for p in keypoints]), index, markers))
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="map-search") if background else None
        self.pending = None
        self.generation = 0
        self.reset()

    def close(self):
        if self.executor is not None:
            self.executor.shutdown(wait=False, cancel_futures=True)

    def reset(self):
        self.generation += 1
        self.previous = None
        self.locks = {}
        self.last_search = float("-inf")

    def find(self, image, now):
        h, w = image.shape
        mask = np.zeros((h, w), dtype=np.uint8)
        # Exclude menus and the gameplay minimap from the screen evidence.
        mask[int(h * .14):int(h * .91), int(w * .09):int(w * .84)] = 255
        keypoints, descriptors = self.sift.detectAndCompute(image, mask)
        if descriptors is None:
            return {}
        screen = np.float32([point.pt for point in keypoints])
        locks = {}
        for name, terrain, index, markers in self.regions:
            matched = {}
            for pair in index.knnMatch(descriptors, k=2):
                if len(pair) != 2:
                    continue
                first, second = pair
                if first.distance >= second.distance * .75:
                    continue
                old = matched.get(first.trainIdx)
                if old is None or old.distance > first.distance:
                    matched[first.trainIdx] = first
            candidates = list(matched.values())
            result = fit(terrain[[m.trainIdx for m in candidates]],
                         screen[[m.queryIdx for m in candidates]], 12, h * .09)
            if result:
                matrix, source, target = result
                if len(source) > MAX_FLOW_POINTS:
                    # SIFT returns points throughout the image. Keep a bounded
                    # sample so optical flow stays responsive on a dense map.
                    keep = np.linspace(0, len(source) - 1, MAX_FLOW_POINTS, dtype=int)
                    source, target = source[keep], target[keep]
                locks[name] = Lock(name, source, target, markers, matrix, now)
        return locks

    @staticmethod
    def move(previous, image, locks, now):
        if not locks:
            return {}
        moved = {}
        for name, lock in locks.items():
            if now - lock.verified_at > MAX_TRACK_SECONDS:
                continue
            before = lock.screen.reshape(-1, 1, 2)
            after, success, error = cv2.calcOpticalFlowPyrLK(
                previous, image, before, None, winSize=(25, 25), maxLevel=4,
            )
            if after is None:
                continue
            back, returned, _ = cv2.calcOpticalFlowPyrLK(
                image, previous, after, None, winSize=(25, 25), maxLevel=4,
            )
            if back is None:
                continue
            good = (success.ravel() & returned.ravel()).astype(bool)
            good &= np.linalg.norm((back - before).reshape(-1, 2), axis=1) < 1.6
            good &= error.ravel() < 20
            h, w = image.shape
            xy = after.reshape(-1, 2)
            good &= (xy[:, 0] > .05*w) & (xy[:, 0] < .91*w)
            good &= (xy[:, 1] > .12*h) & (xy[:, 1] < .94*h)
            result = fit(lock.terrain[good], xy[good], 9, h * .075)
            if result:
                matrix, source, target = result
                moved[name] = Lock(name, source, target, lock.markers, matrix, lock.verified_at)
        return moved

    def update(self, image):
        now = time.monotonic()
        if self.previous is not None and image.shape != self.previous.shape:
            self.reset()
        moved = self.move(self.previous, image, self.locks, now)
        interval = RELOCK_SECONDS if moved else .20
        if self.executor is None:
            if now - self.last_search >= interval:
                self.last_search = now
                moved.update(self.find(image, now))
        else:
            if self.pending is not None and self.pending[0].done():
                future, reference, captured, generation = self.pending
                self.pending = None
                found = future.result()
                if generation == self.generation and now - captured <= MAX_SEARCH_AGE:
                    # A search result belongs to its capture, not the current
                    # frame. Reproject it via flow or discard it, never show it stale.
                    moved.update(self.move(reference, image, found, now))
            if self.pending is None and now - self.last_search >= interval:
                self.last_search = now
                self.pending = (self.executor.submit(self.find, image, now),
                                image, now, self.generation)
        self.locks = moved
        self.previous = image
        return self.project()

    def project(self):
        markers = []
        for lock in self.locks.values():
            points = cv2.transform(lock.markers[None], lock.matrix)[0]
            markers.extend(points.tolist())
        return markers
