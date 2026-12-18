from functools import lru_cache
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from translations import TEXT
from world_legend import world_legend_layout_for, world_legend_rail


KEYS = ("worms", "chest_mystery", "chest_steel", "helltide_events", "rituals",
        "world_events", "cellars")


@lru_cache
def _measure(text, size):
    return (sum(1.05 if ord(char) > 127 else .64 for char in text) + .5) * size, size * 1.3


@pytest.mark.parametrize("language", TEXT)
@pytest.mark.parametrize("width,height", [(1024, 768), (1280, 720), (1920, 1080),
                                           (2560, 1440), (3440, 1440), (3840, 2160)])
def test_all_map_categories_fit_left_header_without_overlap(language, width, height):
    entries = tuple((key, TEXT[language][key]) for key in KEYS)
    size, items = world_legend_layout_for(_measure)(width, height, entries)
    left, top, right, bottom = world_legend_rail(width, height)
    assert len({row[3] for row in items}) <= 2
    assert tuple((row[0], row[1]) for row in items) == entries
    row_ends = {}
    for _, label, cx, cy, radius, tx, ty in items:
        tw, th = _measure(label, size)
        assert left <= cx - radius - 2
        assert top <= min(cy - radius - 2, ty)
        assert max(cy + radius + 2, ty + th + 1) <= bottom + 1e-9
        assert cx + radius + 2 <= tx
        assert tx + tw + 1 <= right
        assert row_ends.get(cy, left) <= cx - radius - 2
        row_ends[cy] = tx + tw + 1


def test_small_legend_centers_in_one_row_and_caches_repeated_measurements():
    layout = world_legend_layout_for(_measure)
    entries = (("worm", "地狱狂潮蠕虫"), ("ritual", "血之少女祭坛"))
    result = layout(1920, 1080, entries)
    _, items = result
    _, top, _, bottom = world_legend_rail(1920, 1080)
    assert {row[3] for row in items} == {(top + bottom) / 2}
    assert layout(1920, 1080, entries) is result
    assert layout(1920, 1080, ()) == (0, ())
    assert layout(1920, 1080, entries[:1]) != result
