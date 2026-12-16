# D4Tools · Diablo IV Visual Overlay

<p align="center">
  <img src="assets/logo.png" width="180" alt="D4Tools Logo" />
</p>

[简体中文](README.md) · English

[![GitHub release](https://img.shields.io/github/v/release/basjava/D4Tools)](https://github.com/basjava/D4Tools/releases/latest)
[![Platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-0078D4)](#system-requirements)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A completely free, open-source, zero-injection Windows visual overlay for Diablo IV (no memory reading, no DLL injection). Powered by OpenCV matching, native Windows WinRT OCR, and a flicker-free Win32 layered overlay, D4Tools provides live map markers, dual Helltide & event countdowns, multi-platform build tracking (D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds), in-game Character & Talisman slot annotations, health/resource percentages, hover item scoring, vendor hit lists, backpack grid helpers, and ground loot alerts. Latest stable release: **v0.7.3** (Phases 1–3 complete; Phase 4 core features shipped).

**[Download Windows EXE](https://github.com/basjava/D4Tools/releases/latest/download/D4Tools.exe)** · [Release Notes](https://github.com/basjava/D4Tools/releases) · [Product Roadmap (PRD)](docs/PRD.md) · [Report an Issue](https://github.com/basjava/D4Tools/issues)

## Features

All modules are organized in a numbered two-column control window (`1–11`) with shape/color map legend icons:

- **1. Map & Helltide Overlay**: Follows world map panning/zooming and the top-right minimap with independent toggles for **Hellwyrms, Mystery chests, Steel chests, Helltide events, Blood Maiden altars, World events, and Cellars**, plus an **Active zone only** filter and a compact top-left world map legend.
- **2. Multi-Platform Build Tracker (D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds)**:
  - Direct URL import supporting **D2Core**, **Maxroll** (including `#N` variant selection and Season 16 formats), and **D4Builds** (including `?var=N` variants and automatic Chinese/English localization);
  - **Mobalytics** and **InfinityBuilds** open a local Edge WebView2 window (the runtime that ships with Windows 11). After you pass Cloudflare once and the build page is visible, choose **Read build**. The window reads the planner payload, including the canvas skill tree and paragon nodes. Public InfinityBuilds skill and paragon coordinates are cached under `%LOCALAPPDATA%\D4HelltideOverlay\infinity-catalog`.
  - Highlights target nodes on both **Skill Tree** and **Paragon** panels (fullscreen and sidebar, including minimum-zoom sidebar detection, fast weighted pitch matching, and tooltip occlusion retention);
  - Displays **Paragon board unlock order, rotation counts**, and aligned **Legendary Node - Glyph** pairs alongside the board without obstructing the keyword search bar;
  - Includes a full-slot gear/aspect checklist and **duplicate equipped aspect conflict warnings**.
- **3. Health & Resource Percentages**: Draws clean percentage readouts directly on the health and primary resource globes (e.g., `85%`) and auto-hides in menus.
- **4–7. World Event Timers (Helltide / Boss / Legion)**: Hugs the outer bottom edge of the minimap without covering the Torment badge, tracking **both the `:00` base-Sanctuary Helltide and `:30` Expansion Helltide (Nahantu / Skovos)** alongside World Boss and Legion timers.
- **8. Hover Item Scoring (Tooltip OCR)**: Uses native `Windows.Media.Ocr` to evaluate item quality, Item Power, Greater Affixes, and build affix matches when hovering item tooltips; the same pipeline powers the **vendor session hit list** while a merchant panel is open.
- **9. Bag Grid Helper**: Tracks `3×11` backpack slot pixel hashes, dimming low-match gear and keeping green badges on matches (auto-clearing when slot contents change). Backpack and stash also get **rune icon recognition**: runes are labelled in-cell without hovering (Ritual/Invocation colors) and runes in `watched-runes.json` get a gold frame (icon templates come from InfinityBuilds and are cached locally).
- **10. Ground Loot Alerts**: Periodically scans combat frames for Mythic/Unique/Greater-Affix item label strips and highlights high-value drops on screen.
- **11. Sidebar Gear & Talisman**: Automatically detects the in-game Character sidebar's **Equipment** and **Talisman** tabs (with multi-anchor & minimap guards so it never flickers in open-world combat), placing 2-line **Aspect/Unique + Gem/Rune** labels next to each paper-doll slot and quality-colored Seal/Charm labels directly beneath each Talisman wheel socket (hiding only pills overlapped by hover tooltips).
- **Seasonal markers / Global hotkeys / Update check**: Optional pluggable seasonal JSON map markers; customizable global hotkeys with automatic conflict repair; quiet startup update check against GitHub Releases, plus **Help → Check for updates**.
- **4K High-DPI & Flicker-Free Click-Through Canvas**: Dynamically scales the two-column control grid, modals, and 2160p overlay font caps for 4K monitors, rendered via Win32 `UpdateLayeredWindow` + GDI+ so cursor clicks and scrolling pass straight through to the game without cursor flicker.

## Development Progress ([PRD](docs/PRD.md))

- **Core Architecture & Layered Overlay**: ✅ Done (`win_overlay.py`, atomic `settings.py` writes, 4K DPI scaling, bilingual numbered control window)
- **Phase 1 — Maps & Event Timers** (`F-01`–`F-03`): ✅ Done (dual `:00`/`:30` Helltides, chests, events, rituals, cellars, compact world legend)
- **Phase 2 — Build, Paragon & Aspect Loop** (`F-05`, `F-07`): ✅ Done (D2Core/Maxroll/D4Builds imports, Mobalytics/InfinityBuilds WebView2 import, sidebar gear & talisman annotations, fast Paragon matching, unlock/rotation/glyph plan, duplicate aspect conflict warnings)
- **Phase 3 — Loot & Bag Intelligence** (`F-06`, `F-08`, `F-09`): ✅ Core Implemented (`win_ocr.py`, `tooltip_inspector.py`, `bag_grid.py`, `loot_detector.py`; `F-10` reference window simplified out of the main UI)
- **Phase 4 — Vendors, Seasonal Layers & Polish** (`F-11`, `F-12`): ⏳ In progress (stable release **v0.7.3**)
  - ✅ `F-12` pluggable seasonal JSON map packs
  - ✅ `F-11` vendor session hit list
  - ✅ Global hotkeys (customizable; conflict auto-repair; registration failures take priority in status)
  - ✅ GitHub Actions: EXE build on every branch push; `v*` tags publish Releases
  - ✅ Quiet startup update check + **Help → Check for updates** (non-blocking)
  - Remaining: stash icon OCR naming, UI theming / style customization

## System Requirements

- Windows x64 and Diablo IV PC client (**Windowed** or **Windowed Fullscreen**).
- Windows OCR language pack installed for the client language (Simplified Chinese / English) when using hover tooltip scoring.
- Internet access on first run to fetch reference maps, event feeds, and build links; cached under `%LOCALAPPDATA%\D4HelltideOverlay`.

## Quick Start

1. Download or build `D4Tools.exe` from [GitHub Releases](https://github.com/basjava/D4Tools/releases/latest).
2. Enable modules `1–11` and map highlight filters in the control window, or click **2. Build reference** to paste a **D2Core**, **Maxroll**, **D4Builds**, **Mobalytics**, or **InfinityBuilds** link. The last two open a local WebView2 window; choose **Read build** after the page is visible.
3. Switch back to Diablo IV; click **Exit overlay** in the control window when done.
4. Default global hotkeys: `Ctrl+Shift+H` show/hide overlay, `Ctrl+Shift+M` toggle map text overlays, `Ctrl+Shift+R` force hover rescan — customize or disable them in the control window. Features / map layers / hotkeys sections can be collapsed via their headers.
5. Use **Help → Check for updates** when you want a manual release check (a quiet check also runs shortly after launch).

You can switch between **English** and **简体中文** at any time; settings are persisted automatically.

```powershell
Get-FileHash .\D4Tools.exe -Algorithm SHA256
```

## Privacy & Architecture

Frame capture, OpenCV matching, and WinRT OCR execute entirely locally in memory with zero game memory reading or DLL injection. Network requests only contact [Helltides.com](https://helltides.com/) (map/timer data), the planner URLs you choose to import (D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds), the public InfinityBuilds skill and paragon datasets, and [GitHub Releases](https://github.com/basjava/D4Tools/releases) (update checks). Mobalytics and InfinityBuilds pages open in a local WebView2 window so you can pass Cloudflare yourself. Local cache, settings, and logs are stored in `%LOCALAPPDATA%\D4HelltideOverlay`.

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

- `src/` — Application entry point and core modules (`overlay.py`, `d2core.py`, `maxroll.py`, `d4builds.py`, `planner_import.py`, `webview_host.py`, `paragon_highlight.py`, `win_overlay.py`, `win_ocr.py`, etc.)
- `tests/` — Unit test suite
- `assets/` — Application icons
- `docs/` — Product roadmap ([PRD](docs/PRD.md))

Run the unit test suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Build standalone `dist\D4Tools.exe` from CMD (pulls latest code first, then packages):

```bat
build.cmd
```

The script runs `git pull`, installs `requirements-build.txt`, and writes `dist\D4Tools.exe`.

### GitHub Actions builds

Any branch push (or a manual **Run workflow** in Actions) builds on `windows-latest` with PyInstaller. Download the EXE from that run’s **Artifacts** (kept 30 days). Pushing a `v*` tag that matches `overlay.VERSION` also publishes a GitHub Release (current stable: [v0.7.3](https://github.com/basjava/D4Tools/releases/tag/v0.7.3)) for startup checks and **Help → Check for updates**.

## License & Credits

Source code is licensed under the [MIT License](LICENSE). Map coordinates and event feeds are sourced from community trackers such as [Helltides.com](https://helltides.com/). Diablo IV and related trademarks belong to their respective owners.
