# D4Tools

<p align="center">
  <img src="assets/logo.png" width="180" alt="D4Tools Logo" />
</p>

[简体中文](README.md) · English

[![GitHub release](https://img.shields.io/github/v/release/basjava/D4Tools)](https://github.com/basjava/D4Tools/releases/latest)
[![Platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-0078D4)](#system-requirements)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A completely free, open-source, zero-injection Windows visual overlay for Diablo IV. Using OpenCV matching, native Windows OCR, and a flicker-free Win32 layered overlay, D4Tools provides live map markers, dual Helltide & event countdowns, build tracking for skill trees & paragon boards, resource/health percentages, hover item scoring, backpack grid helpers, and ground loot alerts.

**[Download for Windows x64](https://github.com/basjava/D4Tools/releases/latest/download/D4Tools.exe)** · [Release notes](https://github.com/basjava/D4Tools/releases) · [Product Roadmap (PRD)](docs/PRD.md) · [Report an issue](https://github.com/basjava/D4Tools/issues)

## Features

All modules are organized in a numbered two-column control window (`1–11`) with shape/color map legend icons:

- **1. Map & Helltide Overlay**: Follows world map panning/zooming and the top-right minimap with independent toggles for **Hellwyrms, Mystery chests, Steel chests, Helltide events, Blood Maiden altars, World events, Cellars, and Dungeon aspects**, plus an **Active zone only** filter and a compact top-left world map legend.
- **2. Build Comparison (D2Core / Maxroll)**:
  - Highlights target nodes on both **Skill Tree** and **Paragon** panels (fullscreen and sidebar, including minimum-zoom sidebar detection and tooltip occlusion retention);
  - Displays **Paragon board unlock order, rotation counts**, and **Legendary Node - Glyph** pairs alongside the board without obstructing the keyword search bar;
  - Includes a full-slot gear/aspect checklist, **dungeon aspect map labels & build highlights** (with build-only & hide-unlocked filters), and **duplicate equipped aspect conflict warnings**.
- **3. Health & Resource Percentages**: Draws clean percentage readouts directly on the health and primary resource globes (e.g., `85%`) and auto-hides in menus.
- **4–7. World Event Timers (Helltide / Boss / Legion)**: Hugs the outer bottom edge of the minimap without covering the Torment badge, tracking **both the `:00` base-Sanctuary Helltide and `:30` Expansion Helltide (Nahantu / Skovos)** alongside World Boss and Legion timers.
- **8. Hover Item Scoring (Tooltip OCR)**: Uses native `Windows.Media.Ocr` to evaluate item quality, Item Power, Greater Affixes, and build affix matches when hovering item tooltips.
- **9. Bag Grid Helper**: Tracks `3×11` backpack slot pixel hashes, dimming low-match gear and keeping green badges on matches (auto-clearing when slot contents change).
- **10. Ground Loot Alerts**: Periodically scans combat frames for Mythic/Unique/Greater-Affix item label strips and highlights high-value drops on screen.
- **11. Sidebar Gear & Talisman**: Automatically detects the in-game Character panel's **Equipment** and **Talisman** tabs, placing 2-line **Aspect/Unique + Gem/Rune** labels next to each equipped paper-doll slot and quality-colored Seal/Charm labels directly beneath each Talisman wheel socket (hiding only pills overlapped by hover tooltips).
- **4K DPI & Flicker-Free Click-Through Canvas**: Scales Tk/Treeview layouts and overlay font caps cleanly at 4K/high-DPI, rendered via Win32 `UpdateLayeredWindow` + GDI+ so cursor clicks and scrolling pass straight through to the game without cursor flicker.

## Development Progress ([PRD](docs/PRD.md))

- **Core Architecture & Layered Overlay**: ✅ Done (`win_overlay.py`, `settings.py`, bilingual numbered control window)
- **Phase 1 — Maps & Event Timers** (`F-01`–`F-03`): ✅ Done (dual `:00`/`:30` Helltides, chests, events, rituals, cellars, compact world legend)
- **Phase 2 — Build, Paragon & Aspect Loop** (`F-04`, `F-05`, `F-07`): ✅ Done (min-zoom sidebar Paragon matching, unlock/rotation plan box, duplicate aspect conflict warnings)
- **Phase 3 — Loot & Bag Intelligence** (`F-06`, `F-08`, `F-09`): ✅ Core Implemented (`win_ocr.py`, `tooltip_inspector.py`, `bag_grid.py`, `loot_detector.py`; `F-10` reference window simplified out of the main UI)
- **Phase 4 — Vendors, Seasonal Layers & Hotkeys** (`F-11`, `F-12`): ⏳ Planned

## System Requirements

- Windows x64 and Diablo IV PC client (**Windowed** or **Windowed Fullscreen**).
- Windows OCR language pack installed for the client language (Simplified Chinese / English) when using hover tooltip scoring.
- Internet access on first run to fetch reference maps and event feeds; cached under `%LOCALAPPDATA%\D4HelltideOverlay`.

## Build and Run from Source

Requires Windows x64, Python 3.12, and Tk:

```powershell
git clone https://github.com/basjava/D4Tools.git
cd D4Tools
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe src\overlay.py
```

Project layout:

- `src/` — Application entry point and core modules (`overlay.py`, `tracker.py`, `win_overlay.py`, `win_ocr.py`, etc.)
- `tests/` — Unit test suite
- `assets/` — Application icons
- `docs/` — Product roadmap ([PRD](docs/PRD.md))

Run the unit test suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Build standalone `dist\D4Tools.exe`:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\build.ps1
```

## Privacy & License

Frame capture, computer vision, and OCR run locally in memory with no memory reading or DLL injection. Source code is licensed under the [MIT License](LICENSE). Spawn coordinates and event feeds are sourced from community trackers such as [Helltides.com](https://helltides.com/). Diablo IV and related trademarks belong to their respective owners.
