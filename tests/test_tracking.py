import time
import unittest
from threading import Event
from unittest.mock import patch

import cv2
import numpy as np

from tracker import Lock, MapTracker
from skill_highlight import SkillTracker, register

cv2.setNumThreads(2)


def warp(image, matrix):
    h, w = image.shape
    return cv2.warpAffine(image, matrix, (w, h))


def skill_scene():
    image = np.full((480, 800), 15, np.uint8)
    centers = [(134, 152), (225, 121), (341, 202), (200, 269),
               (437, 267), (298, 297), (548, 157), (480, 367), (602, 290)]
    nodes = [(i, (x - 60) / .4, (y - 45) / .4, True)
             for i, (x, y) in enumerate(centers)]
    for i, (x, y) in enumerate(centers):
        cv2.rectangle(image, (x-13, y-13), (x+13, y+13), 230, 2)
        cv2.line(image, (x-5, y-5), (x+i % 5, y+5), 140, 2)
    return image, nodes


class SkillTests(unittest.TestCase):
    def test_drag_and_zoom_without_full_registration(self):
        frame, nodes = skill_scene()
        tracker = SkillTracker()
        initial = tracker.update(frame, nodes, 0.)
        self.assertIsNotNone(initial)
        _, initial_scale, initial_offset = initial
        with patch('skill_highlight.register', wraps=register) as register_spy:
            for ratio, dx, dy in [(1., 14, -7), (1.04, 25, -19), (1.025, 6, 9)]:
                matrix = np.float32([[ratio, 0, dx], [0, ratio, dy]])
                result = tracker.update(warp(frame, matrix), nodes, .02)
                self.assertIsNotNone(result)
                _, scale, offset = result
                self.assertAlmostEqual(scale, initial_scale * ratio, delta=.008)
                np.testing.assert_allclose(offset, initial_offset * ratio + [dx, dy], atol=2)
            register_spy.assert_not_called()

    def test_losing_visual_evidence_hides_then_reacquires(self):
        frame, nodes = skill_scene()
        tracker = SkillTracker()
        self.assertIsNotNone(tracker.update(frame, nodes, 0.))
        self.assertIsNone(tracker.update(np.zeros_like(frame), nodes, .1))
        self.assertIsNotNone(tracker.update(frame, nodes, .5))


class MapTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.random.default_rng(41).integers(0, 256, (420, 640), dtype=np.uint8)
        self.frame = cv2.GaussianBlur(self.frame, (5, 5), .8)
        self.screen = np.float32([(x, y) for y in range(80, 350, 50) for x in range(100, 540, 60)])
        self.markers = np.float32([[270, 190]])

    def search(self, _, at):
        return {'region': Lock('region', self.screen, self.screen, self.markers,
                               np.eye(2, 3), at)}

    def test_background_result_is_aligned_to_new_frame(self):
        tracker = MapTracker([], background=True)
        release = Event()
        ready = Event()

        def delayed(image, at):
            ready.set()
            release.wait(3)
            return self.search(image, at)

        tracker.find = delayed
        try:
            self.assertEqual(tracker.update(self.frame), [])
            self.assertTrue(ready.wait(1))
            future = tracker.pending[0]
            self.assertFalse(future.done())
            release.set()
            future.result(timeout=1)
            moved = warp(self.frame, np.float32([[1, 0, 13], [0, 1, -8]]))
            np.testing.assert_allclose(tracker.update(moved), [[283, 182]], atol=1.5)
        finally:
            release.set()
            tracker.close()

    def test_sift_acquisition_with_pan_and_zoom(self):
        rng = np.random.default_rng(42)
        scene = np.zeros((480, 800), np.uint8)
        for _ in range(700):
            x, y = map(int, rng.integers(15, [785, 465]))
            cv2.circle(scene, (x, y), int(rng.integers(2, 9)), int(rng.integers(50, 255)), -1)
        tracker = MapTracker([('test', scene, np.float32([[340, 186]]))], background=True)
        try:
            self.assertEqual(tracker.update(scene), [])
            self.assertTrue(tracker.pending[0].result(timeout=3))
            matrix = np.float32([[.99, 0, 9], [0, .99, -5]])
            np.testing.assert_allclose(tracker.update(warp(scene, matrix)),
                                       [(matrix @ [340, 186, 1])], atol=1.5)
        finally:
            tracker.close()

    def test_reset_discards_search_from_previous_view(self):
        tracker = MapTracker([], background=True)
        tracker.find = self.search
        try:
            self.assertEqual(tracker.update(self.frame), [])
            tracker.pending[0].result(timeout=1)
            tracker.reset()
            self.assertEqual(tracker.update(self.frame), [])
        finally:
            tracker.close()

    def test_search_does_not_block_existing_fast_follow(self):
        tracker = MapTracker([], background=True)
        release = Event()
        ready = Event()

        def delayed(image, at):
            ready.set()
            release.wait(3)
            return self.search(image, at)

        tracker.find = delayed
        tracker.previous = self.frame
        tracker.locks = self.search(self.frame, time.monotonic())
        try:
            np.testing.assert_allclose(tracker.update(self.frame), self.markers, atol=1.5)
            self.assertTrue(ready.wait(1))
            future = tracker.pending[0]
            shifted = warp(self.frame, np.float32([[1, 0, -11], [0, 1, 8]]))
            np.testing.assert_allclose(tracker.update(shifted), [[259, 198]], atol=1.5)
            self.assertFalse(future.done())
        finally:
            release.set()
            tracker.close()


if __name__ == '__main__':
    unittest.main()
