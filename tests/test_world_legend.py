from functools import lru_cache
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from translations import TEXT
from world_legend import SECOND_ROW, world_legend_layout_for, world_legend_rail


KINDS = ("worm", "chest_mystery", "chest_steel", "helltide_event", "ritual", "world_event", "cellar")
KEYS = ("worms", "chest_mystery", "chest_steel", "helltide_events", "rituals", "world_events", "cellars")


@lru_cache
def _measure(text, size):
    return (sum(1.05 if ord(char) > 127 else .64 for char in text) + .5) * size, size * 1.3


@pytest.mark.parametrize("language", TEXT)
@pytest.mark.parametrize("width,height", [(1024, 768), (1280, 720), (1920, 1080),
                                           (2560, 1440), (3440, 1440), (3840, 2160)])
def test_all_map_categories_fit_left_header_without_overlap(language, width, height):
    entries = tuple((kind, TEXT[language][key]) for kind, key in zip(KINDS, KEYS))
    size, items = world_legend_layout_for(_measure)(width, height, entries)
    left, top, right, bottom = world_legend_rail(width, height)
    assert tuple(row[0] for row in items) == KINDS
    lines = sorted({row[3] for row in items})
    assert len(lines) == 2
    assert {row[0] for row in items if row[3] == lines[1]} == SECOND_ROW
    assert right <= min(round(width * .27), round(height * .475))
    assert bottom <= round(height * .051)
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


def test_categories_stay_on_assigned_lines_when_other_layers_are_disabled():
    layout = world_legend_layout_for(_measure)
    entries = (("worm", "地狱狂潮蠕虫"), ("ritual", "血之少女祭坛"))
    result = layout(1920, 1080, entries)
    _, items = result
    _, top, _, bottom = world_legend_rail(1920, 1080)
    mid = (top + bottom) / 2
    assert items[0][3] < mid < items[1][3]
    assert layout(1920, 1080, entries) is result
    assert layout(1920, 1080, ()) == (0, ())
    assert layout(1920, 1080, entries[1:])[1][0][3] > mid


def test_unusable_header_does_not_spill_into_game_ui():
    layout = world_legend_layout_for(_measure)
    assert layout(80, 100, (("ritual", "Blood Maiden"),)) == (0, ())
