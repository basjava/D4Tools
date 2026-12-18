"""Place the map key within the left side of the world-map header."""

from functools import lru_cache
from itertools import accumulate

from res_scale import overlay_px


def world_legend_rail(width, height):
    """Safe inset in client pixels, leaving the central game navigation clear."""
    return (round(width * .010), round(height * .012),
            round(width * .37), round(height * .060))


def layout_world_legend(width, height, size, entries, measure_text):
    """Return a compact single- or two-row arrangement, never spilling onto the map."""
    if not entries:
        return 0, ()
    left, top, right, bottom = world_legend_rail(width, height)
    for font_px in range(size, 6, -1):
        radius = max(3.0, font_px * .36)
        icon_slot = 2 * radius + max(5, round(font_px * .36))
        gap = max(6, round(font_px * .8))
        row_gap = max(1, round(font_px * .12))
        metrics = tuple(measure_text(label, font_px) for _, label in entries)
        row_h = max(2 * radius + 4, *(h + 1 for _, h in metrics))
        prefix = tuple(accumulate((icon_slot + w + gap for w, _ in metrics), initial=0))
        n = len(entries)
        breaks = [(n,)] if prefix[n] - gap <= right - left - 2 else []
        if not breaks and 2 * row_h + row_gap <= bottom - top:
            for i in sorted(range(1, n), key=lambda i: abs(prefix[n] - 2 * prefix[i])):
                if max(prefix[i], prefix[n] - prefix[i]) - gap <= right - left - 2:
                    breaks = [(i, n)]
                    break
        if not breaks:
            continue
        ends = breaks[0]
        total_h = len(ends) * row_h + (len(ends) - 1) * row_gap
        if total_h > bottom - top:
            continue
        cy = (top + bottom - total_h + row_h) / 2
        items = []
        for start, end in zip((0, *ends), ends):
            for i in range(start, end):
                kind, label = entries[i]
                x = left + 2 + prefix[i] - prefix[start]
                items.append((kind, label, x + radius, cy, radius,
                              x + icon_slot, cy - metrics[i][1] / 2))
            cy += row_h + row_gap
        return font_px, tuple(items)
    return 0, ()


def world_legend_layout_for(measure_text):
    """Retain layouts while the game redraws; resize or language changes give a new key."""
    @lru_cache(maxsize=12)
    def layout(width, height, entries):
        size = overlay_px(height, 9.5, floor=9)
        return layout_world_legend(width, height, size, entries, measure_text)
    return layout
