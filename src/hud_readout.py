"""Estimate life, resource and experience from the centered Diablo IV HUD."""
import cv2
import numpy as np

from paragon_highlight import paragon_tab_active
from res_scale import overlay_px
from skill_highlight import skill_tab_active


def orb_fill(patch, health=False):
    b, g, r = patch.astype(np.int16).transpose(2, 0, 1)
    if health:
        filled = (r > 13) & (r - g > 10) & (r - b > 9)
    else:
        brightest = np.maximum.reduce((b, g, r))
        darkest = np.minimum.reduce((b, g, r))
        filled = (brightest > 40) & (brightest - darkest > 22)
    rows = (filled.mean(axis=1) >= .48).astype(np.uint8)
    rows = cv2.morphologyEx(rows[:, None], cv2.MORPH_CLOSE, np.ones((7, 1), np.uint8)).ravel()
    colored = np.flatnonzero(rows)
    if not colored.size or colored[-1] < len(rows) - 18:
        return None
    return round(100 * (len(rows) - colored[0]) / len(rows))


def experience_fill(strip):
    b, g, r = strip.astype(np.int16).transpose(2, 0, 1)
    gold = (r > 62) & (r - b > 28) & (g > 33) & (r > g + 12)
    blue = (b > 63) & (b - r > 33) & (g > 39)
    colored = (gold | blue).mean(axis=0) > .60
    # Gaps between the ten ticks are part of the stock bar.
    contiguous = cv2.morphologyEx(colored[None].astype(np.uint8), cv2.MORPH_CLOSE,
                                  np.ones((1, 6), np.uint8)).ravel()
    ends = np.flatnonzero(~contiguous.astype(bool))
    return round(100 * (int(ends[0]) if ends.size else len(colored)) / len(colored))


def _region_stats(frame, x0, y0, x1, y1):
    patch = frame[max(0, y0):max(1, y1), max(0, x0):max(1, x1)]
    if not patch.size:
        return 0.0, 255.0, 255.0
    b, g, r = (patch[:, :, i].astype(np.int16) for i in range(3))
    red = float(np.mean((r > 55) & (r > g * 1.65) & (r > b * 1.65)))
    lum = r * 0.299 + g * 0.587 + b * 0.114
    return red, float(lum.mean()), float(np.percentile(lum, 90))


def _box_red(frame, width, height, x0_h, y0, x1_h, y1):
    px0 = max(0, round(width - height * x0_h))
    px1 = max(px0 + 1, round(width - height * x1_h))
    return _region_stats(frame, px0, round(height * y0), px1, round(height * y1))[0]


def _left_dialog_close_visible(frame, height):
    # NPC dialogs replace the Character top navigation with a second panel on the left.
    return _region_stats(
        frame, round(height * .613), round(height * .056),
        round(height * .651), round(height * .088),
    )[0] >= .12


def right_sidebar_open(frame):
    """Return True when a right-side Diablo IV panel (Character, Inventory, Abilities, etc.) is open."""
    if frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 60 or frame.shape[1] < 100:
        return False
    if skill_tab_active(frame, sidebar=True) or paragon_tab_active(frame, sidebar=True):
        return True
    height, width = frame.shape[:2]

    # Both Character layouts have a close (X) button in the top-right corner.
    if _box_red(frame, width, height, .042, .056, .004, .088) < .12:
        return False
    if _left_dialog_close_visible(frame, height) and _character_bag_tab(frame, width, height):
        return True

    hdr_red, hdr_lum, hdr_p90 = _region_stats(
        frame, round(width * .65), round(height * .005), round(width * .97), round(height * .045),
    )
    # Probe just inside the sidebar's dark inner vertical column (past the outer frame/level badge at ~0.64).
    edge_x0 = max(round(width * .640), round(width - height * .618))
    edge_x1 = max(edge_x0 + 2, round(width - height * .597))
    edge_red, edge_lum, edge_p90 = _region_stats(
        frame, edge_x0, round(height * .10), edge_x1, round(height * .90),
    )
    _bot_red, bot_lum, bot_p90 = _region_stats(
        frame, round(width * .650), round(height * .940), round(width * .985), round(height * .992),
    )
    return (
        .03 <= hdr_red <= .35 and hdr_lum <= 58 and hdr_p90 <= 85
        and edge_red <= .08 and edge_lum <= 48 and edge_p90 <= 85
        and bot_lum <= 42 and bot_p90 <= 58
    )


def character_sidebar_tab(frame, sidebar_open=None):
    """Return 'equip', 'talisman', or None depending on active right-side Character tab."""
    if sidebar_open is None:
        sidebar_open = right_sidebar_open(frame)
    if not sidebar_open:
        return None
    if skill_tab_active(frame, sidebar=True) or paragon_tab_active(frame, sidebar=True):
        return None
    height, width = frame.shape[:2]
    # The standalone Character panel has an active helm icon in the top navigation.
    top_slot1 = _box_red(frame, width, height, .225, .008, .170, .048)
    top_slot2 = _box_red(frame, width, height, .155, .008, .105, .048)
    if top_slot2 > .05:
        return None
    if top_slot1 < .16 and not _left_dialog_close_visible(frame, height):
        return None
    return _character_bag_tab(frame, width, height)


def _character_bag_tab(frame, width, height):
    # Bag category bar (Equipment, Talisman, Gems/Sockets, Consumables, Keys): require exactly one active tab.
    tab1 = _box_red(frame, width, height, .262, .616, .218, .648)
    tab2 = _box_red(frame, width, height, .213, .616, .169, .648)
    tab3 = _box_red(frame, width, height, .164, .616, .120, .648)
    tab4 = _box_red(frame, width, height, .115, .616, .071, .648)
    tab5 = _box_red(frame, width, height, .066, .616, .022, .648)
    if tab2 >= .20 and tab1 <= .06:
        return "talisman"
    if max(tab1, tab3, tab4, tab5) >= .20 and tab2 <= .06:
        return "equip"
    return None


def read_hud(frame, sidebar_open=None):
    """Return marker coordinates and percentages, or nothing without the HUD."""
    if sidebar_open is None:
        sidebar_open = right_sidebar_open(frame)
    if sidebar_open:
        return []
    height, width = frame.shape[:2]
    scale = height / 720
    origin = width / 2 - 640 * scale
    left, right = round(origin + 347*scale), round(origin + 933*scale)
    top = round(height - 124*scale)
    hud = cv2.resize(frame[top:, left:right, :3], (586, 124), interpolation=cv2.INTER_AREA)
    life = orb_fill(hud[24:108, 48:67], health=True)
    resource = orb_fill(hud[24:108, 514:536])
    # The saturated orb interiors and dark action-bar frame distinguish gameplay from menus.
    if life is None and resource is None:
        return []
    bar = hud[40:44, 177:422]
    frame_tone = hud[45:48, 177:422].mean()
    if frame_tone > 72 or (life is None and (resource or 0) < 15):
        return []
    experience = experience_fill(bar)
    size = overlay_px(height, 13, floor=11)
    xp_size = overlay_px(height, 10, floor=10)
    markers = []
    for x, y, item_size, kind, value in (
        (round(origin + 404 * scale), round(662 * scale), size, "life", life),
        (round(origin + 872 * scale), round(662 * scale), size, "resource", resource),
        (round(origin + 528 * scale), round(height - 82 * scale), xp_size, "experience", experience),
    ):
        if value is not None:
            markers.append((x, y, item_size, (kind, value)))
    return markers


class HudSmoother:
    """Stabilise per-frame percentages: median of recent reads, bounded dropout hold, no flicker."""

    def __init__(self, window=5, hold_seconds=0.6):
        self.window = window
        self.hold_seconds = hold_seconds
        self._history = {}
        self._last = {}

    def reset(self):
        self._history.clear()
        self._last.clear()

    def update(self, markers, now):
        if not markers:
            self.reset()
            return []
        seen = set()
        out = []
        for x, y, size, (kind, value) in markers:
            seen.add(kind)
            hist = self._history.setdefault(kind, [])
            hist.append(value)
            del hist[:-self.window]
            smooth = sorted(hist)[len(hist) // 2]
            self._last[kind] = (now, (x, y, size, (kind, smooth)))
            out.append((x, y, size, (kind, smooth)))
        for kind, (stamp, marker) in list(self._last.items()):
            if kind in seen:
                continue
            if now - stamp <= self.hold_seconds:
                out.append(marker)
            else:
                del self._last[kind]
                self._history.pop(kind, None)
        return out
