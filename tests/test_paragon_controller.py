from concurrent.futures import Future
from pathlib import Path
import sys

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from paragon_highlight import ParagonTracking, locate_boards, paragon_view_shift, visible_paragon_markers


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


def test_ctrl_grid_outline_around_nodes_does_not_hide_paragon_markers():
    before = np.full((360, 640), 24, dtype=np.uint8)
    step = 10
    radius = step * .41
    marks = [(300., 180., radius), (320., 180., radius), (340., 180., radius)]
    for x, y, _r in marks:
        cv2.circle(before, (round(x), round(y)), 3, 160, 1)
    ctrl_held = before.copy()
    for x, y, _r in marks:
        cx, cy = round(x), round(y)
        cv2.rectangle(ctrl_held, (cx - step // 2, cy - step // 2), (cx + step // 2, cy + step // 2), 190, 1)
    assert visible_paragon_markers(before, ctrl_held, marks, (0., 0.), False) == marks
    # A solid tooltip covering one node must still hide that marker.
    cv2.rectangle(ctrl_held, (310, 170), (330, 190), 40, -1)
    assert visible_paragon_markers(before, ctrl_held, marks, (0., 0.), False) == [marks[0], marks[2]]


def test_locate_boards_prefers_full_aligned_board_over_shifted_edge_overlap():
    # Asymmetric 15x15 Paragon-like board with internal empty holes (~105 nodes)
    cells = []
    for r in range(15):
        for c in range(15):
            if abs(r - 7) + abs(c - 7) <= 7 and not (3 <= r <= 5 and 2 <= c <= 4) and not (9 <= r <= 12 and 10 <= c <= 12):
                cells.append((r, c))
            elif r == 0 and 4 <= c <= 10:
                cells.append((r, c))
            elif c == 0 and 5 <= r <= 9:
                cells.append((r, c))
    cells = sorted(set(cells))
    targets = [(0, 6), (4, 7), (7, 3), (7, 11), (11, 7)]
    board = np.full((360, 640), 22, dtype=np.uint8)
    step = 10.0
    ox, oy = 445.0, 102.0
    # Drop ~15% of nodes to mimic missed HoughCircles detections (allocated/glyph/legendary nodes).
    rng = np.random.default_rng(7)
    for r, c in cells:
        if (r, c) not in targets and rng.random() < 0.15:
            continue
        cv2.circle(board, (round(ox + c * step), round(oy + r * step)), 4, 185, -1)
    markers = locate_boards(board, [(cells, targets)], sidebar=True)
    assert len(markers) == len(targets)
    for (x, y, _radius), (tr, tc) in zip(markers, targets):
        assert abs(x - (ox + tc * step)) < 2.5
        assert abs(y - (oy + tr * step)) < 2.5

def test_node_glow_does_not_blink_or_mask_tooltip():
    before = board_image()
    marks = [(304., 184., 5.)]
    cv2.circle(before, (304, 184), 3, 180, 1)
    tracker = ParagonTracking()
    try:
        tracker.image, tracker.markers = before, marks
        for i, glow in enumerate([0, 30, 55, 30, 0] * 4):
            frame = before.copy()
            patch = frame[177:192, 297:312]
            patch[:] = cv2.add(patch, glow)
            assert tracker.update(frame, (), i / 30, False) == marks
        frame[170:200, 290:320] = 30
        assert tracker.update(frame, (), 1., False) == []
        assert tracker.update(before, (), 1.1, False) == marks
    finally:
        tracker.close()


def test_captured_green_outlines_do_not_break_board_lock():
    tracker = ParagonTracking()
    try:
        gray = np.full((360, 640), 18, np.uint8)
        marks = [(x, y, 3) for x in range(480, 536, 8) for y in range(120, 176, 8)]
        for x, y, _ in marks:
            cv2.circle(gray, (x, y), 1, 165, -1)
        raw = cv2.cvtColor(cv2.resize(gray, (1920, 1080)), cv2.COLOR_GRAY2BGRA)
        captured = raw.copy()
        for x, y, r in marks:
            cv2.rectangle(captured, ((x-r)*3, (y-r)*3), ((x+r)*3, (y+r)*3), (165, 214, 133, 255), 3)
        def sample(frame):
            return tracker.board_view(frame, cv2.cvtColor(frame, cv2.COLOR_BGRA2GRAY))
        tracker.image = sample(raw)
        tracker.markers = marks
        for i, frame in enumerate([captured, captured, raw] * 3):
            assert tracker.update(sample(frame), (), i / 30, True) == marks
        tracker.reset()
        assert tracker.previous_view is None
    finally:
        tracker.close()


def test_narrow_starter_board_does_not_false_match_inside_full_board_at_high_zoom():
    """A narrow 11-col starter board must not falsely beat a full 21x21 board when zoomed in."""
    starter_cells = sorted(
        (r, c)
        for r in range(15)
        for c in range(5, 16)
        if abs(c - 10) <= 2 + min(r, 14 - r) // 2
    )
    starter_targets = [(0, 10), (5, 10), (10, 10), (14, 10)]

    # Realistic 21x21 Diablo IV Paragon board (~165 cells with sparse arms & internal holes)
    full_cells = sorted(
        (r, c)
        for r in range(21)
        for c in range(21)
        if (
            (abs(r - 10) <= 2 and 1 <= c <= 19)
            or (abs(c - 10) <= 2 and 1 <= r <= 19)
            or (5 <= r <= 15 and 5 <= c <= 15 and (r + c) % 3 != 0)
        )
        and not (6 <= r <= 8 and 6 <= c <= 8)
        and not (12 <= r <= 14 and 12 <= c <= 14)
    )
    full_targets = [(10, 10), (10, 12), (12, 10), (8, 10)]

    # Render only the full 21x21 board zoomed in (step=20.0 in 360p -> clipped on all sides)
    frame = np.full((360, 640), 20, dtype=np.uint8)
    step = 20.0
    ox, oy = 180.0, -20.0
    for r, c in full_cells:
        px, py = round(ox + c * step), round(oy + r * step)
        if 128 < px < 620 and 28 < py < 334:
            cv2.circle(frame, (px, py), 7, 155, 2)
            cv2.circle(frame, (px, py), 3, 95, -1)

    markers = locate_boards(frame, [(starter_cells, starter_targets), (full_cells, full_targets)], sidebar=False)
    assert len(markers) == len(full_targets)
    for (x, y, _r), (tr, tc) in zip(markers, full_targets):
        assert abs(x - (ox + tc * step)) < step * 0.25
        assert abs(y - (oy + tr * step)) < step * 0.25


def test_paragon_tracking_accepts_single_board_after_two_board_lock():
    """Panning/zooming from 2 boards to 1 new board must not reject the 1-board search result."""
    from paragon_highlight import ParagonBoardState, _LocateResult

    before = board_image()
    cells_a = tuple((r, c) for r in range(10) for c in range(10))
    cells_b = tuple((r, c) for r in range(10) for c in range(10) if (r + c) % 2 == 0)
    cells_c = tuple((r, c) for r in range(12) for c in range(12) if r != c)
    state_a = ParagonBoardState(14.0, -200.0, 80.0, cells_a, ((5, 5),), ())  # off-screen
    state_b = ParagonBoardState(14.0, -200.0, 220.0, cells_b, ((4, 4),), ())  # off-screen
    state_c = ParagonBoardState(14.0, 260.0, 100.0, cells_c, ((2, 5), (5, 2)), ())  # on-screen

    tracker = ParagonTracking()
    try:
        tracker.image = before
        tracker.board_states = [state_a, state_b]
        tracker.live_states = [state_a, state_b]
        tracker.markers = [(10.0, 10.0, 5.0)]
        tracker.next_search = 999.0

        pending = Future()
        pending.set_result(_LocateResult([(330.0, 128.0, 5.7), (288.0, 170.0, 5.7)], [state_c]))
        tracker.pending = (pending, tracker.generation, before)

        shown = tracker.update(before, (), 1.0, False)
        assert len(tracker.board_states) == 1
        assert tracker.board_states[0].cells == cells_c
        assert len(shown) == 2
    finally:
        tracker.close()
