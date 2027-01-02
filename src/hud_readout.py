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
    if patch.shape[0] * patch.shape[1] > 2400:
        patch = patch[::2, ::2]
    b, g, r = (patch[:, :, i].astype(np.int16) for i in range(3))
    red = float(np.mean((r > 55) & (r > g * 1.65) & (r > b * 1.65)))
    lum = r * 0.299 + g * 0.587 + b * 0.114
    return red, float(lum.mean()), float(np.percentile(lum, 90))


def _box_red(frame, width, height, x0_h, y0, x1_h, y1):
    px0 = max(0, round(width - height * x0_h))
    px1 = max(px0 + 1, round(width - height * x1_h))
    return _region_stats(frame, px0, round(height * y0), px1, round(height * y1))[0]


_MOUSE_BAG_TABS = (
    (.262, .218),
    (.213, .169),
    (.164, .120),
    (.115, .071),
    (.066, .022),
)
# Controller mode places RT on the right of the bag category tabs, shifting all five tabs left.
_CONTROLLER_BAG_TABS = (
    (.299, .260),
    (.252, .213),
    (.206, .167),
    (.160, .121),
    (.114, .075),
)


def _mouse_close_visible(frame, width, height):
    # Mouse-mode Character panels have a crimson close (X) button under the top-right header.
    return _box_red(frame, width, height, .042, .056, .004, .088) >= .12


def _left_dialog_close_visible(frame, height):
    # NPC dialogs replace the Character top navigation with a second panel on the left.
    return _region_stats(
        frame, round(height * .613), round(height * .056),
        round(height * .651), round(height * .088),
    )[0] >= .12


def _sidebar_header_ok(frame, width, height):
    hdr_red, hdr_lum, hdr_p90 = _region_stats(
        frame, round(width - height * .622), round(height * .005), round(width - height * .053), round(height * .045),
    )
    return .03 <= hdr_red <= .35 and hdr_lum <= 58 and hdr_p90 <= 85


def _sidebar_edges_ok(frame, width, height):
    # Probe just inside the sidebar's dark inner vertical column (past the outer frame/level badge at ~0.64).
    edge_x0 = max(0, round(width - height * .618))
    edge_x1 = max(edge_x0 + 2, round(width - height * .597))
    edge_red, edge_lum, edge_p90 = _region_stats(
        frame, edge_x0, round(height * .10), edge_x1, round(height * .90),
    )
    _bot_red, bot_lum, bot_p90 = _region_stats(
        frame, round(width - height * .622), round(height * .940), round(width - height * .027), round(height * .992),
    )
    return (
        edge_red <= .08 and edge_lum <= 48 and edge_p90 <= 85
        and bot_lum <= 42 and bot_p90 <= 58
    )


def _sidebar_frame_ok(frame, width, height):
    return _sidebar_header_ok(frame, width, height) and _sidebar_edges_ok(frame, width, height)


def _controller_npc_header_visible(frame, width, height):
    # Controller NPC dialogs replace the top-right nav with a dark top bar and centered Craft/Inventory toggle.
    left_red, left_lum, left_p90 = _region_stats(
        frame, round(height * .053), round(height * .005), round(height * .622), round(height * .045),
    )
    right_red, right_lum, right_p90 = _region_stats(
        frame, round(width - height * .622), round(height * .005), round(width - height * .053), round(height * .045),
    )
    if not (
        left_red <= .05 and left_lum <= 45 and left_p90 <= 65
        and right_red <= .05 and right_lum <= 45 and right_p90 <= 65
    ):
        return False
    c_left = _region_stats(
        frame, round(width * .5 - height * .095), round(height * .008), round(width * .5), round(height * .048),
    )[0]
    c_right = _region_stats(
        frame, round(width * .5), round(height * .008), round(width * .5 + height * .095), round(height * .048),
    )[0]
    return (c_left >= .20 and c_right <= .05) or (c_right >= .20 and c_left <= .05)


def _controller_character_tab(frame, width, height):
    # Controller mode replaces the top-right X with bottom hints and shifts the top nav left for RB.
    top_slot1 = _box_red(frame, width, height, .248, .006, .202, .048)
    top_slot2 = _box_red(frame, width, height, .184, .006, .138, .048)
    if top_slot1 < .20 or top_slot2 > .05:
        return None
    return _active_bag_tab(frame, width, height, _CONTROLLER_BAG_TABS, .620, .666)


def _controller_npc_tab(frame, width, height):
    if not _controller_npc_header_visible(frame, width, height):
        return None
    return _active_bag_tab(frame, width, height, _CONTROLLER_BAG_TABS, .620, .666)


def right_sidebar_open(frame):
    """Return True when a right-side Diablo IV panel (Character, Inventory, Abilities, etc.) is open."""
    if frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 60 or frame.shape[1] < 100:
        return False
    if skill_tab_active(frame, sidebar=True) or paragon_tab_active(frame, sidebar=True):
        return True
    height, width = frame.shape[:2]

    if _mouse_close_visible(frame, width, height):
        if _left_dialog_close_visible(frame, height) and _active_bag_tab(frame, width, height, _MOUSE_BAG_TABS, .616, .648):
            return True
        # Bright armor and tooltip borders can spill into the edge samples.
        return _sidebar_frame_ok(frame, width, height) or _mouse_character_tab(frame, width, height) is not None

    # Controller mode hides the top-right close (X) button; confirm via dark sidebar frame + Character/bag tabs.
    return (
        (_sidebar_header_ok(frame, width, height) and _controller_character_tab(frame, width, height) is not None)
        or (_sidebar_edges_ok(frame, width, height) and _controller_npc_tab(frame, width, height) is not None)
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
    if not _mouse_close_visible(frame, width, height):
        return _controller_character_tab(frame, width, height) or _controller_npc_tab(frame, width, height)
    return _mouse_character_tab(frame, width, height)


def _mouse_character_tab(frame, width, height):
    # The standalone Character panel has an active helm icon in the top navigation.
    top_slot1 = _box_red(frame, width, height, .225, .008, .170, .048)
    top_slot2 = _box_red(frame, width, height, .155, .008, .105, .048)
    if top_slot2 > .05:
        # Early characters have three navigation icons and no Talisman bag tab.
        # Equipment occupies the normal Talisman position in this layout.
        # Confirm the neighboring inactive icon to exclude other selected menus,
        # and verify top_slot1 has no inactive Character helm icon (which would mean
        # a 4/5-icon nav bar where top_slot2 is the Abilities panel).
        _, _, left_slot_p90 = _region_stats(
            frame, width - round(.212 * height), round(.010 * height),
            width - round(.168 * height), round(.044 * height),
        )
        _, _, icon_luma = _region_stats(frame, width - round(.100 * height), round(.010 * height),
                                        width - round(.070 * height), round(.044 * height))
        if (left_slot_p90 < 65 and icon_luma >= 55 and top_slot1 < .05
                and _box_red(frame, width, height, .150, .010, .115, .044) >= .20
                and _box_red(frame, width, height, .096, .010, .012, .044) < .05):
            tabs = [_box_red(frame, width, height, x + .017, .625, x - .017, .654)
                    for x in (.195, .149, .103, .057)]
            if sum(v >= .20 for v in tabs) == 1:
                return "equip"
        return None
    if top_slot1 < .16 and not _left_dialog_close_visible(frame, height):
        # The expanded navigation row puts the helmet one icon farther left.
        helmet = _box_red(frame, width, height, .260, .008, .216, .048)
        adjacent = _box_red(frame, width, height, .206, .008, .164, .048)
        if helmet < .16 or adjacent > .05:
            return None
    return _active_bag_tab(frame, width, height, _MOUSE_BAG_TABS, .616, .648)


def _active_bag_tab(frame, width, height, boxes, y0, y1):
    # Bag category bar (Equipment, Talisman, Gems/Sockets, Consumables, Keys): require exactly one active tab.
    # Ignore the border shared with the next tab in scaled windows.
    tabs = tuple(_box_red(frame, width, height, x0 - .004, y0, x1 + .004, y1) for x0, x1 in boxes)
    if sum(v >= .20 for v in tabs) != 1:
        return None
    tab1, tab2, tab3, tab4, tab5 = tabs
    if tab2 >= .20 and tab1 <= .06:
        if boxes is _MOUSE_BAG_TABS:
            # Navigation can expand before the fifth bag category unlocks.
            def icon_peak(x):
                return _region_stats(frame, width - round((x + .016) * height), round(.624 * height),
                                     width - round((x - .016) * height), round(.651 * height))[2]

            if icon_peak(.241) < 65 and min(icon_peak(.149), icon_peak(.103), icon_peak(.057)) > 80:
                return "equip"
        return "talisman"
    if max(tab1, tab3, tab4, tab5) >= .20 and tab2 <= .06:
        return "equip"
    return None


def read_hud(frame, sidebar_open=None, layout=None):
    """Return marker coordinates and percentages, or nothing without the HUD."""
    if sidebar_open is None:
        sidebar_open = right_sidebar_open(frame)
    if sidebar_open:
        return []
    height, width = frame.shape[:2]
    scale = height / 720
    if layout is None or getattr(layout, "hud_bar", None) is None:
        from ui_anchor import prior_layout
        layout = prior_layout((0, 0, width, height))
    left, top, right, _bottom = layout.hud_bar.as_tuple()
    origin = left - 347 * scale
    left = max(0, min(width - 2, left))
    right = max(left + 2, min(width, right))
    top = max(0, min(height - 2, top))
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
        (round(origin + 404 * scale), round(top + 66 * scale), size, "life", life),
        (round(origin + 872 * scale), round(top + 66 * scale), size, "resource", resource),
        (round(origin + 528 * scale), round(top + 42 * scale), xp_size, "experience", experience),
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
