"""Place the map key within the left side of the world-map header."""

from functools import lru_cache

from res_scale import overlay_px


SECOND_ROW = frozenset({"ritual", "world_event", "cellar"})
WORLD_MAP_HEADER_BOTTOM = .060

# Keep the same meanings on unusually narrow game windows.
_COMPACT_LABELS = {
    "Helltide Hellwyrms": "Hellwyrms",
    "Mystery chests": "Mystery",
    "Steel chests": "Steel",
    "Helltide events": "Helltide",
}


def world_legend_rail(width, height):
    """Inset in the left black strip, before the native Season/navigation area."""
    return (round(width * .010), round(height * .005),
            min(round(width * .270), round(height * .475)), round(height * .051))


def layout_world_legend(width, height, size, entries, measure_text):
    """Keep the event group in its own row and never draw outside the strip."""
    if not entries:
        return 0, ()
    left, top, right, bottom = world_legend_rail(width, height)
    compact_entries = tuple((kind, _COMPACT_LABELS.get(label, label)) for kind, label in entries)
    candidates = (entries,) if compact_entries == entries else (entries, compact_entries)
    for labels in candidates:
        for font_px in range(size, 6, -1):
            radius = max(3.0, font_px * .36)
            icon_slot = 2 * radius + max(5, round(font_px * .36))
            gap = max(5, round(font_px * .62))
            row_gap = max(1, round(font_px * .10))
            rows = ([], [])
            row_h = 2 * radius + 4
            for kind, label in labels:
                w, h = measure_text(label, font_px)
                rows[kind in SECOND_ROW].append((kind, label, w, h))
                row_h = max(row_h, h + 1)
            total_h = 2 * row_h + row_gap
            needed_w = max(sum(icon_slot + w for _, _, w, _ in row)
                           + gap * max(0, len(row) - 1) for row in rows)
            if total_h > bottom - top or needed_w + 3 > right - left:
                continue
            cy = (top + bottom - total_h + row_h) / 2
            items = []
            for row in rows:
                x = left + 2
                for kind, label, w, h in row:
                    items.append((kind, label, x + radius, cy, radius,
                                  x + icon_slot, cy - h / 2))
                    x += icon_slot + w + gap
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
