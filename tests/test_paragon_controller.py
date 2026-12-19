from concurrent.futures import Future
from pathlib import Path
import sys

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from paragon_highlight import ParagonTracking, paragon_view_shift, visible_paragon_markers


def board_image():
    image = np.full((360, 640), 24, dtype=np.uint8)
    rng = np.random.default_rng(17)
    for y in range(44, 317, 14):
        for x in range(150, 610, 14):
            if rng.random() > .84:
                continue
            cv2.circle(image, (x, y), 5, int(rng.integers(69, 210)), 1)
            cv2.line(image, (x-2, y-2), (x+int(rng.integers(0, 4)), y+2), int(rng.integers(90, 220)), 1)
    return image


def controller_ui(image):
    covered = image.copy()
    cv2.rectangle(covered, (130, 85), (346, 211), 40, -1)
    cv2.rectangle(covered, (130, 85), (346, 211), 215, 2)
    for y in range(103, 189, 13):
        cv2.line(covered, (138, y), (316 - (y % 31), y), 215, 2)
    cx, cy = 375, 180
    for u, v in [(0, -16), (16, 0), (0, 16), (-16, 0)]:
        p = np.array([(cx+u, cy+v), (cx+v//3+u//2, cy-u//3+v//2),
                      (cx-v//3+u//2, cy+u//3+v//2)])
        cv2.polylines(covered, [p], True, 255, 2)
    return covered


def test_controller_focus_and_tooltip_do_not_move_locked_board_or_draw_over_card():
    before = board_image()
    after = controller_ui(before)
    marks = [(248., 128., 5.), (374., 184., 6.), (486., 240., 5.), (570., 268., 5.)]
    tracker = ParagonTracking()
    try:
        tracker.image, tracker.markers = before, marks
        tracker.next_search = 999.
        assert tracker.update(after, (), 1., False) == marks[2:]
        assert tracker.update(before, (), 2., False) == marks
    finally:
        tracker.close()


def test_sparse_node_survives_dimming_but_not_a_flat_tooltip():
    board = np.full((360, 640), 24, dtype=np.uint8)
    cv2.circle(board, (400, 180), 7, 175, 1)
    marks = [(400., 180., 10.)]
    dimmed = board - 8
    assert visible_paragon_markers(board, dimmed, marks, (0., 0.), False) == marks
    dimmed[160:200, 380:420] = 16
    assert visible_paragon_markers(board, dimmed, marks, (0., 0.), False) == []


def test_delayed_board_lock_tracks_real_pan_with_controller_overlay():
    before = board_image()
    translated = cv2.warpAffine(before, np.float32([[1, 0, 8], [0, 1, -5]]), (640, 360), borderValue=24)
    after = controller_ui(translated)
    tracker = ParagonTracking()
    try:
        marks = [(248., 128., 5.), (486., 240., 5.), (570., 268., 5.)]
        pending = Future()
        pending.set_result(marks)
        tracker.pending = pending, tracker.generation, before
        tracker.next_search = 999.
        shown = tracker.update(after, (), 1., False)
        assert len(shown) == 2
        assert np.allclose(np.array(shown)[:, :2], [[494, 235], [578, 263]], atol=.7)
    finally:
        tracker.close()


def test_no_board_evidence_does_not_display_stale_marks():
    before = board_image()
    other = np.random.default_rng(9).integers(0, 255, before.shape, dtype=np.uint8)
    assert paragon_view_shift(before, other, False) is None
    assert visible_paragon_markers(before, other, [(400., 180., 5.)], (0., 0.), False) == []
