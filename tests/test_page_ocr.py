"""Unit tests for Windows native OCR page locking and aspect-invariant ROIs."""
from pathlib import Path
import sys
import time

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from page_ocr import PageOcrTracker, classify_ocr_texts, normalize_ocr_text, roi_rects


@pytest.mark.parametrize("raw,expected", [
    ({"fs_top": "技 能 树 巔 峰", "fs_left": "已 花 费 76 点 可 用 点 数", "fs_bot": "技 能 分 配 重 置 模 式"}, "full_skill"),
    ({"fs_top": "技 能 树 巔 峰", "fs_left": "已 花 费 0 点 可 用 点 数 84", "fs_bot": "全 部 返 还"}, "full_paragon"),
    ({"fs_top": "SKILL TREE PARAGON", "fs_left": "Points Spent 58", "fs_bot": "Skill Assignment Refund Mode"}, "full_skill"),
    ({"fs_top": "SKILL TREE PARAGON", "fs_left": "Available Points 12", "fs_bot": "Refund All"}, "full_paragon"),
    ({"sb_hdr": "能 力 技 能 树 巔 峰", "sb_bot": "重 置 模 式 技 能 分 配"}, "sidebar_skill"),
    ({"sb_hdr": "能 力 技 能 树 巔 峰", "sb_bot": "全 部 返 还"}, "sidebar_paragon"),
    ({"sb_hdr": "Abilities", "sb_bot": "Refund All"}, "sidebar_paragon"),
    ({"sb_hdr": "Abilities", "sb_bot": "Skill Assignment"}, "sidebar_skill"),
    ({"sb_hdr": "角 色", "sb_bag": "装 备"}, "sidebar_equip"),
    ({"sb_hdr": "角 色", "sb_bag": "护 身 符"}, "sidebar_talisman"),
    ({"sb_hdr": "Character", "sb_bag": "Equipment"}, "sidebar_equip"),
    ({"sb_hdr": "Character", "sb_bag": "Talisman"}, "sidebar_talisman"),
    # NPC / Stash dialogs may not show the "角色" header, but the bag label still locks the tab.
    ({"sb_hdr": "", "sb_bag": "護 身 符"}, "sidebar_talisman"),
    ({"sb_hdr": "", "sb_bag": "鑲 嵌 物"}, "sidebar_equip"),
    # Abilities header without readable bottom buttons guards against Character/Equip false positives.
    ({"sb_hdr": "能 力 可 用 点 数 2", "sb_bag": "分 裂 能 量 之 威 能", "sb_bot": ""}, "sidebar_other"),
    # Long tooltip text covering the bag label must not falsely lock equip/talisman.
    ({"sb_hdr": "角 色", "sb_bag": "先祖传奇护身符使你的核心技能伤害提高百分之五十并增加护甲"}, None),
    # Gameplay / world map yields None.
    ({"fs_top": "", "fs_left": "", "fs_bot": "4", "sb_hdr": "TAB", "sb_bag": "", "sb_bot": ""}, None),
])
def test_classify_ocr_texts(raw, expected):
    assert classify_ocr_texts(raw) == expected


def test_normalize_ocr_text():
    assert normalize_ocr_text(" 技 能 树 · Skill Tree! ") == "技能树skilltree"


@pytest.mark.parametrize("w,h", [(1280, 800), (2000, 1252), (1920, 1080), (3440, 1440), (5120, 1440)])
def test_roi_rects_valid_across_aspect_ratios(w, h):
    rects = roi_rects(w, h)
    for name, (x0, y0, x1, y1) in rects.items():
        assert 0 <= x0 < x1 <= w, f"{name} bad x in {w}x{h}: {(x0, y0, x1, y1)}"
        assert 0 <= y0 < y1 <= h, f"{name} bad y in {w}x{h}: {(x0, y0, x1, y1)}"
    # Fullscreen tabs stay centered horizontally regardless of aspect ratio.
    fx0, _, fx1, _ = rects["fs_top"]
    assert abs((fx0 + fx1) / 2 - w / 2) <= 2


class _FakeOcrEngine:
    def __init__(self, responses, available=True):
        self.available = available
        self.responses = responses
        self.calls = 0

    def recognize_bgra(self, bgra):
        self.calls += 1
        mean_val = int(round(float(bgra[:, :, 1].mean())))
        for key_val, text in self.responses.items():
            if abs(mean_val - key_val) <= 2:
                return text
        return ""

    def close(self):
        self.available = False


def test_page_ocr_tracker_caches_static_and_ignores_paragon_pan():
    # Encode distinct green intensities in sb_hdr (20) and sb_bot (35) for fake OCR.
    engine = _FakeOcrEngine({20: "能力 巅峰", 35: "全部返还"})
    tracker = PageOcrTracker(engine_factory=lambda: engine)
    try:
        frame = np.full((720, 1280, 4), 160, np.uint8)  # bright gameplay elsewhere
        rects = roi_rects(1280, 720)
        for name, val in (("sb_hdr", 20), ("sb_bag", 28), ("sb_bot", 35)):
            x0, y0, x1, y1 = rects[name]
            frame[y0:y1, x0:x1, :3] = val

        assert tracker.update(frame, 1.0) is None
        assert tracker.update(frame, 1.05) is None  # submits job on 2nd stable frame
        deadline = time.monotonic() + 1.0
        locked = None
        while time.monotonic() < deadline:
            locked = tracker.update(frame, 1.15)
            if locked is not None:
                break
            time.sleep(0.01)
        assert locked == "sidebar_paragon"
        calls_after_lock = engine.calls

        # Static frames hit cache with zero extra OCR calls.
        assert tracker.update(frame, 1.50) == "sidebar_paragon"
        assert engine.calls == calls_after_lock

        # Panning the Paragon board changes sb_bag pixels, but MUST NOT drop the sidebar_paragon lock.
        panned = frame.copy()
        bx0, by0, bx1, by1 = rects["sb_bag"]
        panned[by0:by1, bx0:bx1, :3] = 55
        assert tracker.update(panned, 1.60) == "sidebar_paragon"
        assert engine.calls == calls_after_lock

        # Returning to bright gameplay immediately clears the lock without calling OCR.
        gameplay = np.full((720, 1280, 4), 140, np.uint8)
        assert tracker.update(gameplay, 1.70) is None
        assert engine.calls == calls_after_lock
    finally:
        tracker.close()


def test_page_ocr_tracker_disables_gracefully_when_engine_unavailable():
    engine = _FakeOcrEngine({}, available=False)
    tracker = PageOcrTracker(engine_factory=lambda: engine)
    try:
        dark = np.full((720, 1280, 4), 22, np.uint8)
        assert tracker.update(dark, 1.0) is None
        assert tracker.update(dark, 1.05) is None
        time.sleep(0.05)
        assert tracker.update(dark, 1.15) is None
        assert tracker._disabled is True
        tracker.reset()
        assert tracker._disabled is True
    finally:
        tracker.close()


def test_page_ocr_skips_fullscreen_in_gameplay_and_caches_negative_dark_chrome():
    engine = _FakeOcrEngine({})
    tracker = PageOcrTracker(engine_factory=lambda: engine)
    try:
        # Dark top-center only (like a dark dungeon during live gameplay where HUD orbs are visible).
        frame = np.full((720, 1280, 4), 150, np.uint8)
        fx0, fy0, fx1, fy1 = roi_rects(1280, 720)["fs_top"]
        frame[fy0:fy1, fx0:fx1, :3] = 20

        # With allow_fullscreen=False, zero OCR calls should ever run.
        assert tracker.update(frame, 1.0, allow_fullscreen=False) is None
        assert tracker.update(frame, 1.1, allow_fullscreen=False) is None
        assert engine.calls == 0

        # With allow_fullscreen=True on an unrecognized dark scene, OCR runs once and caches the negative.
        assert tracker.update(frame, 2.0, allow_fullscreen=True) is None
        assert tracker.update(frame, 2.1, allow_fullscreen=True) is None
        deadline = time.monotonic() + 1.0
        while tracker._pending is not None and time.monotonic() < deadline:
            tracker.update(frame, 2.2, allow_fullscreen=True)
            time.sleep(0.01)
        calls_after_first = engine.calls
        assert calls_after_first > 0
        # Even after cooldown elapses, unchanged negative chrome must not re-spam OCR.
        assert tracker.update(frame, 5.0, allow_fullscreen=True) is None
        assert tracker.update(frame, 6.0, allow_fullscreen=True) is None
        assert engine.calls == calls_after_first
    finally:
        tracker.close()
