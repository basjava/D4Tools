"""Register a skill tree's square skill icons to planner coordinates."""
import cv2
import numpy as np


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


def bounds(width, height, sidebar):
    left, top, right, bottom = (.65, .22, .977, .928) if sidebar else (.07, .12, .81, .89)
    return int(left * width), int(top * height), int(right * width), int(bottom * height)


def skill_tab_active(frame, sidebar):
    height, width = frame.shape[:2]
    x0, y0, x1, y1 = (.76, .079, .80, .12) if sidebar else (.442, .019, .48, .057)
    tab = frame[round(height*y0):round(height*y1), round(width*x0):round(width*x1)]
    blue, green, red = (tab[:, :, i].astype(np.int16) for i in range(3))
    return np.mean((red > 55) & (red > green * 1.65) & (red > blue * 1.65)) > .28


def register(image, nodes, previous=None, sidebar=False):
    xy = np.asarray([node[1:3] for node in nodes if node[3]], dtype=np.float32)
    if len(xy) < 7:
        return None
    best = None
    minimum = 4 if sidebar else 7
    halves = (15, 17, 13, 11, 9, 19) if sidebar else (13, 11, 15, 9, 17, 19)
    if previous:
        halves = sorted(halves, key=lambda half: abs(half - previous * 34))[:2]
    for half in halves:
        screen = skill_centers(image, half, sidebar)
        if len(screen) < minimum:
            continue
        scales = (previous,) if previous else np.arange(half/37, half/26, .008)
        for scale in scales:
            scaled = xy * scale
            offsets = (screen[:, None] - scaled[None, :]).reshape(-1, 2)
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


class SkillTracker:
    """Use full planner registration only to acquire a screen lock."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.previous = self.points = self.reference = self.transform = None
        self.search_at = 0.0

    def seed(self, image, nodes, transform, sidebar):
        _, scale, offset = transform
        h, w = image.shape
        left, top, right, bottom = bounds(w, h, sidebar)
        mask = np.zeros_like(image)
        radius = max(8, round(scale * 39))
        for _, x, y, anchor in nodes:
            if anchor:
                cx, cy = np.rint(np.array([x, y]) * scale + offset).astype(int)
                if left < cx < right and top < cy < bottom:
                    cv2.circle(mask, (int(cx), int(cy)), radius, 255, -1)
        mask[:top] = mask[bottom:] = 0
        mask[:, :left] = mask[:, right:] = 0
        return cv2.goodFeaturesToTrack(image, 72, .035, 8, mask=mask)

    def follow(self, image, sidebar):
        if self.points is None or len(self.points) < 8:
            return None
        options = dict(winSize=(21, 21), maxLevel=3)
        after, ok, error = cv2.calcOpticalFlowPyrLK(self.previous, image, self.points, None, **options)
        if after is None:
            return None
        back, returned, _ = cv2.calcOpticalFlowPyrLK(image, self.previous, after, None, **options)
        if back is None:
            return None
        good = (ok.ravel() != 0) & (returned.ravel() != 0) & (error.ravel() < 24)
        good &= np.linalg.norm((back - self.points).reshape(-1, 2), axis=1) < 1.5
        xy = after.reshape(-1, 2)
        left, top, right, bottom = bounds(image.shape[1], image.shape[0], sidebar)
        good &= (xy[:, 0] > left) & (xy[:, 0] < right) & (xy[:, 1] > top) & (xy[:, 1] < bottom)
        xy, reference = xy[good], self.reference[good]
        if len(xy) < 8:
            return None
        matrix, inliers = cv2.estimateAffinePartial2D(reference, xy, method=cv2.RANSAC,
                                                      ransacReprojThreshold=2.0)
        if matrix is None:
            return None
        keep = inliers.ravel().astype(bool)
        if keep.sum() < max(8, .65 * len(xy)) or min(np.ptp(xy[keep], axis=0)) < 35:
            return None
        scale = float(matrix[0, 0])
        shift = matrix[:, 2]
        if not (.18 < scale < 1.1 and abs(matrix[0, 1]) < .025 * scale):
            return None
        self.points = xy[keep].reshape(-1, 1, 2)
        self.reference = reference[keep]
        return (int(keep.sum()), 0.0), scale, shift

    def update(self, image, nodes, now, sidebar=False):
        if self.previous is not None and image.shape != self.previous.shape:
            self.reset()
        transform = self.follow(image, sidebar) if self.transform else None
        if transform is None and now >= self.search_at:
            transform = register(image, nodes, sidebar=sidebar)
            self.search_at = now + .30 if transform is None else now
            if transform is not None:
                self.points = self.seed(image, nodes, transform, sidebar)
                if self.points is not None:
                    self.reference = (self.points.reshape(-1, 2) - transform[2]) / transform[1]
        self.previous = image
        self.transform = transform
        return transform
