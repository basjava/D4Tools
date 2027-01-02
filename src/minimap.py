"""Locate the top-right minimap by matching its terrain at several zoom levels."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import math
import time

import cv2
import numpy as np

ATLAS_SCALE = .42
# Coarse cold search first; local refine restores the denser width ladder.
SEARCH_WIDTHS = (24, 29, 35, 41, 47, 57, 70, 85, 104, 127)
SEARCH_MARGIN = 21
SEARCH_MARGIN_MOVING = 26
TERRAIN_INSET = .035
MIN_NEEDLE_WIDTH = 22
ZOOM_REFINE_RATIO = .07
ZOOM_REFINE_MIN_STEP = 2
LOCKED_REFINE_RADIUS = 1
FAST_LOCK_SCORE = .52
FAST_LOCK_MARGIN = .065
FULL_REFINE_SECONDS = 1.20
RETRY_INITIAL_SECONDS = 1.6
RETRY_MAX_SECONDS = 12.0
STATIC_LOCKED_DIFF = .75
STATIC_FAILED_DIFF = 5.0
MAX_PRED_STEP = 18.0


def _patch_fingerprint(patch):
    return cv2.resize(patch, (16, 12), interpolation=cv2.INTER_AREA).astype(np.int16)


def _patch_diff(first, second):
    if first is None or second is None or first.shape != second.shape:
        return 255.0
    return float(np.abs(first - second).mean())


@dataclass(frozen=True)
class Match:
    region: str
    x: float
    y: float
    width: int
    score: float


def minimap_bounds(width, height, layout=None):
    """Return the MaaFramework-anchored minimap box (or unified UiLayout prior)."""
    if layout is None or getattr(layout, "minimap", None) is None:
        from ui_anchor import prior_layout
        layout = prior_layout((0, 0, width, height))
    return layout.minimap.as_tuple()


def filtered(image, width):
    # Comparing local contrast reduces differences in the Helltide tint and
    # parchment shading between the live HUD and the reference images.
    sigma = width * .027
    return (cv2.GaussianBlur(image, (0, 0), max(.45, sigma * .13))
            - cv2.GaussianBlur(image, (0, 0), sigma))


def terrain_patch(image):
    h, w = image.shape
    dx, dy = round(w * TERRAIN_INSET), round(h * TERRAIN_INSET)
    return image[dy:h-dy, dx:w-dx], dx, dy


class MinimapTracker:
    def __init__(self, maps):
        self.maps = {}
        for region, image, markers, *extra in maps:
            kinds = extra[0] if extra else ("worm",) * len(markers)
            # Store uint8 atlases (~1.7 MB total vs ~75 MB for float32 + 70 cached DoG copies).
            scaled = cv2.resize(image, None, fx=ATLAS_SCALE, fy=ATLAS_SCALE,
                                interpolation=cv2.INTER_AREA)
            self.maps[region] = (scaled, markers, kinds)
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="minimap")
        self.pending = None
        self.generation = 0
        self.match = None
        self.moving = False
        self.retry_at = 0.0
        self.retry_delay = RETRY_INITIAL_SECONDS
        self.last_full_refine = float("-inf")
        self._last_match_fp = None
        self._last_failed_fp = None
        self._vel = (0.0, 0.0)
        self._last_locate_at = float("-inf")

    def close(self):
        self.executor.shutdown(wait=False, cancel_futures=True)

    def reset(self):
        self.match = None
        self.moving = False
        self.retry_at = 0.0
        self.retry_delay = RETRY_INITIAL_SECONDS
        self.last_full_refine = float("-inf")
        self._last_match_fp = None
        self._last_failed_fp = None
        self._vel = (0.0, 0.0)
        self._last_locate_at = float("-inf")
        self.generation += 1
        if self.pending and self.pending.cancel():
            self.pending = None

    def needle(self, patch, width):
        height = round(width * patch.shape[0] / patch.shape[1])
        smaller = cv2.resize(patch, (width, height), interpolation=cv2.INTER_AREA)
        return filtered(smaller.astype(np.float32), width)

    def compare(self, region, needle, previous=None, target_atlas=None, center=None, margin=SEARCH_MARGIN):
        height, width = needle.shape
        if previous is not None or center is not None:
            # Use a small velocity-predicted neighborhood for frame-to-frame tracking.
            image = self.maps[region][0]
            ih, iw = image.shape
            cx, cy = center if center is not None else (previous.x, previous.y)
            u = max(0, min(iw - width, round(cx)))
            v = max(0, min(ih - height, round(cy)))
            x = max(0, u - margin)
            y = max(0, v - margin)
            crop = image[y:min(ih, v + height + margin), x:min(iw, u + width + margin)]
            target = filtered(crop.astype(np.float32), width)
        else:
            x = y = 0
            target = (target_atlas if target_atlas is not None
                      else filtered(self.maps[region][0].astype(np.float32), width))
        if target.shape[0] < height or target.shape[1] < width:
            return ()
        scores = cv2.matchTemplate(target, needle, cv2.TM_CCOEFF_NORMED)
        _, score, _, (u, v) = cv2.minMaxLoc(scores)
        # Fit the peak between pixels so icons move smoothly on large displays.
        dx = peak_offset(scores[v], u)
        dy = peak_offset(scores[:, u], v)
        # Exclude neighboring translations when checking for ambiguous matches.
        extent = max(6, round(width * .23))
        scores[max(0, v-extent):v+extent+1, max(0, u-extent):u+extent+1] = -1
        _, second, _, (p, q) = cv2.minMaxLoc(scores)
        return Match(region, x + u + dx, y + v + dy, width, score), Match(
            region, x + p, y + q, width, second
        )

    def refine(self, patch, previous, full=True, center=None, margin=SEARCH_MARGIN, step_ratio=ZOOM_REFINE_RATIO):
        if full:
            step = max(ZOOM_REFINE_MIN_STEP, math.ceil(previous.width * step_ratio))
        else:
            step = LOCKED_REFINE_RADIUS
        results = []
        for width in range(max(MIN_NEEDLE_WIDTH, previous.width - step), previous.width + step + 1):
            matches = self.compare(
                previous.region, self.needle(patch, width), previous,
                center=center, margin=margin,
            )
            results.extend(matches)
        return self.choose(results, .39, .045)

    @staticmethod
    def choose(matches, threshold, margin):
        if not matches:
            return None
        top = max(matches, key=lambda m: m.score)
        if top.score < threshold:
            return None
        for match in matches:
            distinct = (match.region != top.region or
                        math.hypot(match.x - top.x, match.y - top.y) > max(7, top.width * .27))
            if distinct and match.score > top.score - margin:
                return None
        return top

    def search(self, patch):
        needles = [(width, self.needle(patch, width)) for width in SEARCH_WIDTHS]
        results = []
        # Filter one region at a time and discard immediately so zero atlas cache lingers in RAM.
        # Reuse the fine blur across all widths where max(0.45, sigma * 0.13) == 0.45 (~2x faster).
        for region, (atlas_u8, _markers, _kinds) in self.maps.items():
            atlas_f = atlas_u8.astype(np.float32)
            fine_045 = cv2.GaussianBlur(atlas_f, (0, 0), 0.45)
            for width, needle in needles:
                sigma = width * .027
                fine = fine_045 if sigma * .13 <= .45 else cv2.GaussianBlur(atlas_f, (0, 0), sigma * .13)
                target = fine - cv2.GaussianBlur(atlas_f, (0, 0), sigma)
                results.extend(self.compare(region, needle, target_atlas=target))
        candidate = self.choose(results, .43, .085)
        if candidate:
            match = self.refine(patch, candidate)
            if match and match.score >= .46:
                return match
        return None

    def locate(self, image):
        patch, _, _ = terrain_patch(image)
        fp = _patch_fingerprint(patch)
        now = time.monotonic()
        previous = self.match
        if previous is None and self.pending and self.pending.done():
            gen, found, job_fp = self.pending.result()
            self.pending = None
            if gen == self.generation:
                if found is not None:
                    previous = found
                    self.retry_delay = RETRY_INITIAL_SECONDS
                    self._last_failed_fp = None
                else:
                    self._last_failed_fp = job_fp
                    self.retry_at = now + self.retry_delay
                    self.retry_delay = min(RETRY_MAX_SECONDS, self.retry_delay * 2.0)
        if previous:
            # Skip redundant per-frame blur + matchTemplate when the minimap is stationary.
            diff = (
                _patch_diff(fp, self._last_match_fp)
                if self.match is not None and self._last_match_fp is not None
                else 255.0
            )
            if self.match is not None and diff < STATIC_LOCKED_DIFF:
                self.moving = False
                self._vel = (0.0, 0.0)
                self._last_locate_at = now
                return self.match
            dt = now - self._last_locate_at
            if self.match is not None and 0.0 < dt < 0.25:
                vx, vy = self._vel
                px = max(-MAX_PRED_STEP, min(MAX_PRED_STEP, vx))
                py = max(-MAX_PRED_STEP, min(MAX_PRED_STEP, vy))
                pred_center = (previous.x + px, previous.y + py)
                margin = SEARCH_MARGIN_MOVING if math.hypot(px, py) >= 1.5 else SEARCH_MARGIN
            else:
                pred_center = (previous.x, previous.y)
                margin = SEARCH_MARGIN
            full = now - self.last_full_refine >= FULL_REFINE_SECONDS
            matched = None
            if not full:
                # Fast 1-width direct atlas lock (~0.4ms, 0 drift); fall back on zoom changes.
                fast_matches = self.compare(
                    previous.region, self.needle(patch, previous.width), previous,
                    center=pred_center, margin=margin,
                )
                matched = self.choose(fast_matches, FAST_LOCK_SCORE, FAST_LOCK_MARGIN)
            if matched is None:
                matched = self.refine(patch, previous, full=full, center=pred_center, margin=margin)
                if not full and (
                    matched is None
                    or (matched.score < .50 and abs(matched.width - previous.width) >= LOCKED_REFINE_RADIUS)
                ):
                    wider = self.refine(
                        patch, previous, full=True, center=pred_center,
                        margin=SEARCH_MARGIN_MOVING, step_ratio=.16,
                    )
                    if wider is not None:
                        matched = wider
                    full = True
            self.match = matched
            if self.match is not None:
                dx = self.match.x - previous.x
                dy = self.match.y - previous.y
                dist = math.hypot(dx, dy)
                self.moving = dist > 0.15 or diff >= STATIC_LOCKED_DIFF
                if dist > 0.15 and 0.0 < dt < 0.25:
                    self._vel = (0.55 * dx + 0.45 * self._vel[0], 0.55 * dy + 0.45 * self._vel[1])
                else:
                    self._vel = (0.0, 0.0)
                self._last_locate_at = now
                self._last_match_fp = fp
                self.retry_delay = RETRY_INITIAL_SECONDS
                if full:
                    self.last_full_refine = now
            else:
                self.moving = False
                self._vel = (0.0, 0.0)
                self._last_match_fp = None
        else:
            self.match = None
            self.moving = False
            self._vel = (0.0, 0.0)
        if self.match is None and self.pending is None and patch.std() > 8:
            # Reset backoff immediately if the minimap changed drastically (e.g. teleported out of dungeon).
            if self._last_failed_fp is not None and _patch_diff(fp, self._last_failed_fp) > 28.0:
                self.retry_delay = RETRY_INITIAL_SECONDS
                self.retry_at = 0.0
                self._last_failed_fp = None
            unchanged_fail = (
                self._last_failed_fp is not None
                and _patch_diff(fp, self._last_failed_fp) < STATIC_FAILED_DIFF
            )
            if not unchanged_fail and now >= self.retry_at:
                generation = self.generation
                self.retry_at = now + self.retry_delay
                self.pending = self.executor.submit(self.search_frame, patch.copy(), generation, fp)
        return self.match

    def search_frame(self, patch, generation, fp=None):
        return generation, self.search(patch), fp

    def project(self, image, match):
        patch, left, top = terrain_patch(image)
        scale = patch.shape[1] / match.width
        _, markers, kinds = self.maps[match.region]
        if not len(markers):
            return []
        marker_atlas = markers * ATLAS_SCALE
        xy = (marker_atlas - (match.x, match.y)) * scale + (left, top)
        height, width = image.shape
        inset = max(4, round(width * .019))
        return [(x, y, kind, match.region) for (x, y), kind in zip(xy, kinds)
                if inset < x < width - inset and inset < y < height - inset]


def peak_offset(values, index):
    if not 0 < index < len(values) - 1:
        return 0.0
    left, middle, right = map(float, values[index-1:index+2])
    curvature = left + right - 2 * middle
    return (left - right) / (2 * curvature) if curvature < -1e-6 else 0.0
