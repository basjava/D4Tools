"""Physical game coordinates stay independent of Windows UI scaling."""
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from res_scale import control_scale, game_viewport
from skill_highlight import skill_tab_active, target_markers
from hud_readout import character_sidebar_tab, read_hud
from minimap import minimap_bounds

SIZES = [(1280, 720), (1366, 768), (1600, 900), (1920, 1080), (2560, 1440),
         (3840, 2160), (1280, 800), (1920, 1200), (2560, 1600), (2880, 1800),
         (2560, 1080), (3440, 1440), (5120, 1440), (3840, 2054), (1920, 991)]


@pytest.mark.parametrize("width,height", SIZES)
@pytest.mark.parametrize("percent", [100, 125, 150, 175, 200, 225, 250, 300])
def test_control_layout(width, height, percent):
    scale = control_scale(width, height, percent / 100)
    assert 1 <= scale <= percent / 100
    assert round(905 * scale) + round(48 * scale) <= width
    assert round(525 * scale) + round(96 * scale) <= height


@pytest.mark.parametrize("width,height", SIZES)
def test_game_coordinates(width, height):
    frame = np.full((height, width, 4), 18, np.uint8)
    client = (-width, 37, width, height)
    assert game_viewport(frame, client)[1] == client

    def paint(x0, y0, x1, y1, color):
        frame[round(y0*height):round(y1*height),
              width-round(x0*height):width-round(x1*height), :3] = color

    red = (20, 22, 145)
    paint(.437, .079, .354, .12, red)
    paint(.324, .096, .228, .103, 85)
    assert skill_tab_active(frame, True)
    assert not skill_tab_active(frame, False)
    # Map the normalized tree back to native pixels, including fractional scales.
    w = round(width * 720 / height)
    tree = np.zeros((720, w), np.uint8)
    marks = target_markers(tree, [(1, 0, 0, True)], {1: 2},
                           (None, .4, (w-180, 360)), width/w, height/720, True)
    assert len(marks) == 1
    assert abs(marks[0][0] - (width - height/4)) < 1
    assert abs(marks[0][1] - height/2) < 1

    frame[:round(.13*height)] = 18
    paint(.042, .056, .004, .088, red)
    paint(.15, .01, .115, .044, red)
    paint(.10, .01, .07, .044, 130)
    paint(.212, .625, .178, .654, red)
    assert character_sidebar_tab(frame) == "equip"

    frame[:] = 18
    c = width // 2
    frame[round(.87*height):round(.99*height), c-round(.34*height):c-round(.30*height), :3] = red
    assert any(m[3][0] == "life" for m in read_hud(frame))
    x0, y0, x1, y1 = minimap_bounds(width, height)
    assert 0 < x0 < x1 < width and 0 < y0 < y1 < height


@pytest.mark.parametrize("w,h,dx,dy", [(1920,1200,0,60), (2560,1600,0,80),
                                        (3440,1440,440,0), (5120,1440,400,0)])
def test_black_bars_and_negative_monitor_origin(w, h, dx, dy):
    frame = np.zeros((h, w, 4), np.uint8)
    client = (-w, 40, w, h)
    assert game_viewport(frame, client)[1] == client
    frame[dy:h-dy, dx:w-dx, :3] = 34
    view, rect = game_viewport(frame, client)
    assert rect == (-w+dx, 40+dy, w-2*dx, h-2*dy)
    assert view.shape[:2] == (rect[3], rect[2])
    assert np.shares_memory(frame, view)
    frame[:h//2, :w//2, :3] = 34
    assert game_viewport(frame, client)[1] == client


def test_top_only_black_bar_is_trimmed_for_windowed_client():
    frame = np.zeros((1993, 3002, 4), np.uint8)
    client = (826, 58, 3002, 1993)
    frame[58:, :, :3] = 28
    view, rect = game_viewport(frame, client)
    assert rect == (826, 116, 3002, 1935)
    assert view.shape[:2] == (1935, 3002)
    assert np.shares_memory(frame, view)


@pytest.mark.parametrize("w,h,top_bar,bot_bar", [
    (2000, 1556, 152, 152),  # 16:10 symmetric letterbox in narrow window
    (2000, 1536, 165, 117),  # 16:10 letterbox with asymmetric windowed titlebar offset
    (1000, 1400, 388, 387),  # Portrait / very narrow window letterboxed to 16:10
])
def test_16_10_letterbox_and_win11_rounded_corners(w, h, top_bar, bot_bar):
    frame = np.zeros((h, w, 4), np.uint8)
    frame[top_bar:h - bot_bar, :, :3] = 36
    # Simulate Windows 11 rounded-corner anti-aliasing pixels in the outer corners.
    frame[-10:, :8, :3] = 48
    frame[-10:, -8:, :3] = 48
    frame[:10, :8, :3] = 48
    frame[:10, -8:, :3] = 48
    client = (120, 40, w, h)
    view, rect = game_viewport(frame, client)
    assert rect == (120, 40 + top_bar, w, h - top_bar - bot_bar)
    assert view.shape[:2] == (rect[3], rect[2])
    assert np.shares_memory(frame, view)


def test_fullscreen_chinese_skill_tab_crossing_centerline_and_nav_guard():
    from paragon_highlight import board_bounds, paragon_tab_active
    from skill_highlight import ability_x

    w, h = 2000, 1252
    frame = np.full((h, w, 4), 18, np.uint8)
    red = (20, 22, 150)
    # Chinese "技能树" ends at 0.502 (crossing 0.500), gap is [0.502, 0.508], "巅峰" is [0.508, 0.544].
    sx0, sx1 = ability_x(w, h, .456, False), ability_x(w, h, .502, False)
    px0, px1 = ability_x(w, h, .508, False), ability_x(w, h, .544, False)
    y0, y1 = round(.019 * h), round(.057 * h)
    frame[y0:y1, sx0:sx1, :3] = red
    frame[y0:y1, px0:px1, :3] = 88
    assert skill_tab_active(frame, False)
    assert not paragon_tab_active(frame, False)

    # Fullscreen Paragon board bounds scale left margin by height, not width.
    left_1610, _, right_1610, _ = board_bounds((1252, 2000), False)
    left_329, _, right_329, _ = board_bounds((1440, 5120), False)
    assert left_1610 > round(1252 * .33)
    assert left_329 < round(1440 * .40)
    assert right_1610 < 2000 and right_329 < 5120

    # A 4-icon nav bar with Abilities active (top_slot2 red) and an inactive Character helm at
    # top_slot1 must NOT misclassify as early-character Equipment even if red art hits y=0.63.
    sb = np.full((h, w, 4), 18, np.uint8)
    def paint_r(x0_h, y0_f, x1_h, y1_f, color):
        sb[round(y0_f * h):round(y1_f * h), w - round(x0_h * h):w - round(x1_h * h), :3] = color
    paint_r(.042, .056, .004, .088, red)       # close X
    paint_r(.202, .010, .166, .044, 150)       # inactive Character helm in top_slot1
    paint_r(.151, .010, .114, .044, red)       # active Abilities icon in top_slot2
    paint_r(.100, .010, .070, .044, 140)       # neighboring inactive icon
    paint_r(.212, .625, .178, .654, red)       # red Paragon board border crossing bag-tab row
    assert character_sidebar_tab(sb, sidebar_open=True) is None
