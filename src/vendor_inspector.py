"""Detect the left-side vendor list and remember build hits for the current shop visit (F-11)."""
import numpy as np

from hud_readout import _region_stats
from res_scale import overlay_px


def vendor_list_bounds(width, height):
    """Return the approximate left vendor merchandise column in client pixels."""
    x0 = round(0.018 * height)
    x1 = round(0.42 * height)
    y0 = round(0.10 * height)
    y1 = round(0.90 * height)
    return x0, y0, min(x1, width - 1), min(y1, height - 1)


def vendor_panel_open(frame):
    """True when a dark left-side merchant list panel is visible."""
    if frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 80 or frame.shape[1] < 160:
        return False
    height, width = frame.shape[:2]
    x0, y0, x1, y1 = vendor_list_bounds(width, height)
    if x1 - x0 < 40 or y1 - y0 < 80:
        return False
    mid = (x0 + x1) // 2
    # Dark parchment column with a brighter right edge separating the 3D shop scene.
    _red, lum, p90 = _region_stats(frame, x0, y0, mid, y1)
    edge_red, edge_lum, edge_p90 = _region_stats(frame, max(mid, x1 - 8), y0, x1, y1)
    outdoor_red, outdoor_lum, outdoor_p90 = _region_stats(
        frame, min(width - 2, x1 + 12), y0, min(width - 1, x1 + 40), y1,
    )
    header_red, header_lum, header_p90 = _region_stats(
        frame, x0, round(height * 0.04), x1, round(height * 0.10),
    )
    return (
        lum <= 46 and p90 <= 78
        and edge_lum <= 55 and edge_p90 <= 95
        and outdoor_lum >= lum + 8
        and header_lum <= 60
        and header_red <= 0.25
        and outdoor_red <= 0.35
    )


class VendorSession:
    """Accumulate keep/maybe tooltip hits while a vendor panel stays open."""

    def __init__(self, limit=12):
        self.limit = limit
        self.open = False
        self.hits = []
        self._keys = set()
        self._streak = 0

    def reset(self):
        self.open = False
        self.hits.clear()
        self._keys.clear()
        self._streak = 0

    def observe(self, panel_open):
        """Update open-state with a short streak so brief flickers do not wipe the list."""
        if panel_open:
            self._streak = min(self._streak + 1, 8)
        else:
            self._streak = max(self._streak - 1, 0)
        was_open = self.open
        self.open = self._streak >= 2
        if was_open and not self.open:
            self.hits.clear()
            self._keys.clear()
        return self.open

    def record(self, evaluation, title="", english=False):
        """Store a hit when the tooltip matches build rules (keep/maybe)."""
        if not self.open or not evaluation:
            return False
        verdict = evaluation.get("verdict")
        if verdict not in {"keep", "maybe"}:
            return False
        label = " ".join(str(title or evaluation.get("badge") or "").split())
        if not label:
            return False
        key = label.casefold()
        if key in self._keys:
            return False
        self._keys.add(key)
        self.hits.append({
            "title": label[:48],
            "badge": str(evaluation.get("short") or evaluation.get("badge") or verdict),
            "color": str(evaluation.get("color") or "#ffd24d"),
            "verdict": verdict,
        })
        if len(self.hits) > self.limit:
            dropped = self.hits.pop(0)
            self._keys.discard(dropped["title"].casefold())
        return True

    def marker(self, width, height, english=False):
        """Return one overlay marker for the session hit list, or None."""
        if not self.open or not self.hits:
            return None
        scale = height / 720
        size = overlay_px(height, 9.0, floor=9)
        title = "Vendor hits" if english else "商人命中"
        lines = tuple(
            f"{index}. {hit['title']} · {hit['badge']}"
            for index, hit in enumerate(self.hits, 1)
        )
        x0, _y0, x1, _y1 = vendor_list_bounds(width, height)
        return (
            max(8, x1 + round(8 * scale)),
            round(height * 0.12),
            size,
            ("vendor_hits", title, lines, tuple(hit["color"] for hit in self.hits)),
        )
