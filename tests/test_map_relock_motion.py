from concurrent.futures import Future
from unittest.mock import patch

import cv2
import numpy as np

from tracker import Lock, MapTracker, _map_thumb


def textured_map():
    return np.random.default_rng(42).integers(0, 256, (360, 480), dtype=np.uint8)


def make_lock(t=10.0, dx=0.0):
    terrain = np.float32([(x, y) for x in range(100, 381, 40) for y in range(95, 266, 35)])
    return Lock("test", terrain, terrain + np.float32([dx, 0]),
                np.float32([[210, 165]]), ("worm",), np.float64([[1, 0, dx], [0, 1, 0]]), t)


def translated(image, dx, scale=1.0):
    return cv2.warpAffine(image, np.float32([[scale, 0, dx], [0, scale, 0]]), image.shape[::-1])


def pending(tracker, captured_at, frame, lock, generation=None, thumb=None):
    tracker.last_search = 10.2
    tracker.pending = Future()
    result = (tracker.generation if generation is None else generation,
              captured_at, frame, {"test": lock})
    if thumb is not None:
        result = (*result, thumb)
    tracker.pending.set_result(result)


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


def test_relock_accepts_moderate_age_within_relaxed_window():
    old = textured_map()
    tracker = MapTracker([])
    try:
        pending(tracker, 9.45, old, make_lock(9.45))
        with patch("tracker.time.monotonic", return_value=10.2):
            markers = tracker.update(translated(old, 12))
        assert len(markers) == 1
        assert abs(markers[0][0] - 222) < 1
    finally:
        tracker.close()


def test_relock_accepts_slow_static_frame_and_drops_changed_frame():
    old = textured_map()
    thumb = _map_thumb(old)

    # Same scene at 1.6s age is accepted and verified_at is refreshed for subsequent frames.
    tracker = MapTracker([])
    try:
        pending(tracker, 8.6, old, make_lock(8.6), thumb=thumb)
        with patch("tracker.time.monotonic", return_value=10.2):
            assert len(tracker.update(old)) == 1
        with patch("tracker.time.monotonic", return_value=10.3):
            assert len(tracker.update(old)) == 1
    finally:
        tracker.close()

    # Changed scene at 1.6s age must be dropped.
    changed = np.random.default_rng(99).integers(0, 256, old.shape, dtype=np.uint8)
    tracker = MapTracker([])
    try:
        pending(tracker, 8.6, old, make_lock(8.6), thumb=thumb)
        with patch("tracker.time.monotonic", return_value=10.2):
            assert tracker.update(changed) == []
    finally:
        tracker.close()

    # Same scene beyond MAX_STATIC_RELOCK_AGE (2.0s) is dropped and logged.
    tracker = MapTracker([])
    try:
        pending(tracker, 7.7, old, make_lock(7.7), thumb=thumb)
        with patch("tracker.time.monotonic", return_value=10.2):
            with patch("tracker.logging.info") as log_info:
                assert tracker.update(old) == []
                log_info.assert_called_once()
    finally:
        tracker.close()


def test_zoomed_and_partially_obscured_terrain():
    rng = np.random.default_rng(73)
    terrain = np.zeros((1024, 1400), np.uint8)
    for _ in range(2200):
        x, y = rng.integers((0, 0), (1400, 1024))
        cv2.circle(terrain, (int(x), int(y)), int(rng.integers(3, 18)), int(rng.integers(50, 245)), -1)
    tracker = MapTracker([("region", terrain, np.float32([[700, 512]]), ("worm",))])
    try:
        for scale in (.28, 1., 3.8):
            matrix = np.float32([[scale, 0, 576 - 700*scale], [0, scale, 324 - 512*scale]])
            frame = cv2.warpAffine(terrain, matrix, (1152, 648))
            frame[:355, 450:640] = 32
            locks = tracker.find(frame, 0.)
            tracker.locks = tracker._advance(locks, frame, frame, .2)
            x, y, kind, region, _ = tracker.project()[0]
            assert abs(x-576) < 4 and abs(y-324) < 4
            assert (kind, region) == ("worm", "region")
        assert not tracker.find(np.full_like(frame, 42), 1.)
        assert not tracker.find(textured_map(), 1.)
    finally:
        tracker.close()


def test_world_map_velocity_lead_predicts_steady_pan_and_zeroes_on_stop():
    rng = np.random.default_rng(101)
    terrain = np.zeros((720, 1280), np.uint8)
    for _ in range(1800):
        x, y = int(rng.integers(10, 1270)), int(rng.integers(10, 710))
        cv2.circle(terrain, (x, y), int(rng.integers(3, 14)), int(rng.integers(55, 245)), -1)
    tracker = MapTracker([("region", terrain, np.float32([[640.0, 360.0]]), ("worm",))])
    try:
        def view(dx):
            mat = np.float32([[1.0, 0.0, dx], [0.0, 1.0, 0.0]])
            return cv2.warpAffine(terrain, mat, (960, 540))

        f0 = view(0.0)
        tracker.locks = tracker.find(f0, 10.0)
        assert "region" in tracker.locks
        tracker.previous = f0
        tracker.prev_thumb = _map_thumb(f0)
        tracker.last_search = 999999.0
        tracker._prev_update_at = 10.0

        # Steady rightward pan at +15 px / 0.016s (~937 px/s): after >=2 frames lead should push x ahead.
        pts = None
        for step, dx in enumerate((15.0, 30.0, 45.0), start=1):
            with patch("tracker.time.monotonic", return_value=10.0 + step * 0.016):
                pts = tracker.update(view(dx), lead_seconds=0.024)
        assert len(pts) == 1
        exact_x = 640.0 + 45.0
        assert pts[0][0] > exact_x + 10.0
        assert pts[0][0] <= exact_x + 39.0

        # Stopping immediately zeroes velocity lead (zero overshoot / zero bounce).
        with patch("tracker.time.monotonic", return_value=10.0 + 4 * 0.016):
            stopped = tracker.update(view(45.0), lead_seconds=0.024)
        assert abs(stopped[0][0] - exact_x) < 1.5
    finally:
        tracker.close()
