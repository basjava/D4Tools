"""Pytest helpers: skip modules that require Windows WinDLL when not on win32."""
from __future__ import annotations

import sys
from pathlib import Path

_WINDOWS_ONLY = {
    "test_win_overlay.py",
    "test_phase3_loot.py",
}


def pytest_ignore_collect(collection_path: Path, config):
    if sys.platform == "win32":
        return False
    try:
        name = collection_path.name
    except AttributeError:
        return False
    if name in _WINDOWS_ONLY:
        return True
    return False
