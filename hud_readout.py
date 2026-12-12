"""Estimate life, resource and experience from the centered Diablo IV HUD."""
import cv2
import numpy as np

from paragon_highlight import paragon_tab_active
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


def read_hud(frame):
    """Return marker coordinates and percentages, or nothing without the HUD."""
    if skill_tab_active(frame, sidebar=True) or paragon_tab_active(frame, sidebar=True):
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
    size = max(11, min(32, round(13 * scale)))
    xp_size = max(10, min(26, round(10 * scale)))
    markers = []
    for x, y, item_size, kind, value in (
        (round(origin + 404 * scale), round(662 * scale), size, "life", life),
        (round(origin + 872 * scale), round(662 * scale), size, "resource", resource),
        (round(origin + 528 * scale), round(height - 82 * scale), xp_size, "experience", experience),
    ):
        if value is not None:
            markers.append((x, y, item_size, (kind, value)))
    return markers
