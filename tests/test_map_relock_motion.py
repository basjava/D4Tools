from concurrent.futures import Future
from unittest.mock import patch

import cv2
import numpy as np

from tracker import Lock, MapTracker


def textured_map():
    return np.random.default_rng(42).integers(0, 256, (360, 480), dtype=np.uint8)


def make_lock(t=10.0, dx=0.0):
    terrain = np.float32([(x, y) for x in range(100, 381, 40) for y in range(95, 266, 35)])
    return Lock("test", terrain, terrain + np.float32([dx, 0]),
                np.float32([[210, 165]]), ("worm",), np.float64([[1, 0, dx], [0, 1, 0]]), t)


def translated(image, dx, scale=1.0):
    return cv2.warpAffine(image, np.float32([[scale, 0, dx], [0, scale, 0]]), image.shape[::-1])


def pending(tracker, captured_at, frame, lock, generation=None):
    tracker.last_search = 10.2
    tracker.pending = Future()
    tracker.pending.set_result((tracker.generation if generation is None else generation,
                                captured_at, frame, {"test": lock}))


def test_async_relock_is_projected_on_current_frame_not_old_capture():
    old = textured_map()
    tracker = MapTracker([])
    try:
        tracker.previous = translated(old, 10)
        tracker.locks = {"test": make_lock(dx=10)}
        pending(tracker, 10.0, old, make_lock())
        with patch("tracker.time.monotonic", return_value=10.2):
            markers = tracker.update(translated(old, 22))
        assert abs(markers[0][0] - 232) < 1
    finally:
        tracker.close()


def test_async_relock_aligns_to_zoomed_frame():
    old = cv2.GaussianBlur(textured_map(), (5, 5), 1)
    tracker = MapTracker([])
    try:
        pending(tracker, 10.0, old, make_lock())
        with patch("tracker.time.monotonic", return_value=10.2):
            markers = tracker.update(translated(old, -5, 1.06))
        assert abs(markers[0][0] - (210 * 1.06 - 5)) < 1.5
        assert abs(markers[0][1] - 165 * 1.06) < 1.5
    finally:
        tracker.close()


def test_relocks_from_expired_or_reset_capture_do_not_resurrect_markers():
    old = textured_map()
    for captured_at, generation_delta in ((9.0, 0), (10.0, -1)):
        tracker = MapTracker([])
        try:
            pending(tracker, captured_at, old, make_lock(captured_at),
                    generation=tracker.generation + generation_delta)
            with patch("tracker.time.monotonic", return_value=10.2):
                assert tracker.update(old) == []
        finally:
            tracker.close()


def test_failed_bridge_does_not_override_working_live_track():
    old = textured_map()
    tracker = MapTracker([])
    try:
        tracker.previous = translated(old, 9)
        tracker.locks = {"test": make_lock(dx=9)}
        pending(tracker, 10.0, np.zeros_like(old), make_lock())
        with patch("tracker.time.monotonic", return_value=10.2):
            markers = tracker.update(translated(old, 15))
        assert abs(markers[0][0] - 225) < 1
    finally:
        tracker.close()
