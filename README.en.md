# D4Tools · Diablo IV Visual Overlay

<p align="center">
  <img src="assets/logo.png" width="180" alt="D4Tools Logo" />
</p>

[简体中文](README.md) · English

[![GitHub release](https://img.shields.io/github/v/release/basjava/D4Tools)](https://github.com/basjava/D4Tools/releases/latest)
[![Platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-0078D4)](#system-requirements)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A completely free, open-source, zero-injection Windows visual overlay for Diablo IV (no memory reading, no DLL injection). Powered by OpenCV matching and a flicker-free Win32 layered overlay, D4Tools provides live map markers, dual Helltide & event countdowns, multi-platform build tracking (D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds), in-game Character & Talisman slot annotations, health/resource percentages, and backpack/stash rune icon recognition. Latest stable release: **v0.7.17** (Phases 1–3 complete; Phase 4 core features shipped).

**[Download Windows EXE](https://github.com/basjava/D4Tools/releases/latest/download/D4Tools.exe)** · [Release Notes](https://github.com/basjava/D4Tools/releases) · [Product Roadmap (PRD)](docs/PRD.md) · [Report an Issue](https://github.com/basjava/D4Tools/issues)

## Features

All modules are organized in a numbered two-column control window (`1–9`) with shape/color map legend icons:

- **1. Map & Helltide Overlay**: Follows world map panning/zooming and the top-right minimap with independent toggles for **Hellwyrms, Mystery chests, Steel chests, Helltide events, Blood Maiden altars, World events, and Cellars**, plus an **Active zone only** filter and a compact top-left world map legend.
- **2. Multi-Platform Build Tracker (D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds)**:
  - Direct URL import supporting **D2Core**, **Maxroll** (including `#N` variant selection and Season 16 formats), and **D4Builds** (including `?var=N` variants and automatic Chinese/English localization);
  - **Mobalytics** and **InfinityBuilds** open a local Edge WebView2 window (the runtime that ships with Windows 11). After you pass Cloudflare once and the build page is visible, choose **Read build**. The window reads the planner payload, including the canvas skill tree and paragon nodes. Public InfinityBuilds skill and paragon coordinates are cached under `%LOCALAPPDATA%\D4HelltideOverlay\infinity-catalog`.
  - Highlights target nodes on both **Skill Tree** and **Paragon** panels (fullscreen and sidebar, including minimum-zoom sidebar detection, fast weighted pitch matching, and tooltip occlusion retention);
  - Displays **Paragon board unlock order, rotation counts**, and aligned **Legendary Node - Glyph** pairs alongside the board without obstructing the keyword search bar;
  - Includes a full-slot gear/aspect checklist and **duplicate equipped aspect conflict warnings**.
- **3. Health, Resource & Experience Percentages**: Draws clean percentage readouts directly on the health and primary resource globes (e.g., `85%`) and auto-hides in menus.
- **4–7. World Event Timers (Helltide / Boss / Legion)**: Hugs the outer bottom edge of the minimap without covering the Torment badge, tracking **both the base-Sanctuary Helltide (starts at `:00`) and the Expansion Helltide (starts at `:30`, Nahantu / Skovos)**, each lasting 55 minutes followed by a 5-minute cooldown, alongside World Boss and Legion timers.
- **8. Bag Rune Icon Recognition**: Backpack (`3×11`) and stash (`5×10`) runes are labelled in-cell without hovering (Ritual/Invocation colors) and runes in `watched-runes.json` get a gold frame (icon templates come from InfinityBuilds and are cached locally).
- **9. Sidebar Gear & Talisman**: Automatically detects the in-game Character sidebar's **Equipment** and **Talisman** tabs (with multi-anchor & minimap guards so it never flickers in open-world combat), placing 2-line **Aspect/Unique + Gem/Rune** labels next to each paper-doll slot and quality-colored Seal/Charm labels directly beneath each Talisman wheel socket (hiding only pills overlapped by hover tooltips).
- **Global hotkeys / Update check**: Customizable global hotkeys with automatic conflict repair; quiet startup update check against GitHub Releases, plus **Help → Check for updates**.
- **4K High-DPI & Flicker-Free Click-Through Canvas**: Dynamically scales the two-column control grid, modals, and 2160p overlay font caps for 4K monitors, rendered via Win32 `UpdateLayeredWindow` + GDI+ so cursor clicks and scrolling pass straight through to the game without cursor flicker.

## Development Progress ([PRD](docs/PRD.md))

- **Core Architecture & Layered Overlay**: ✅ Done (`win_overlay.py`, atomic `settings.py` writes, 4K DPI scaling, bilingual numbered control window)
- **Phase 1 — Maps & Event Timers** (`F-01`–`F-03`): ✅ Done (dual `:00`/`:30` Helltides, 55 min active + 5 min cooldown each, chests, events, rituals, cellars, compact world legend)
- **Phase 2 — Build, Paragon & Aspect Loop** (`F-05`, `F-07`): ✅ Done (D2Core/Maxroll/D4Builds imports, Mobalytics/InfinityBuilds WebView2 import, sidebar gear & talisman annotations, fast Paragon matching, unlock/rotation/glyph plan, duplicate aspect conflict warnings)
- **Phase 3 — Bag Intelligence** (`F-09`): ✅ Done (backpack/stash rune icon recognition)
- **Phase 4 — Polish**: ⏳ In progress (stable release **v0.7.17**)
  - ✅ Global hotkeys (customizable; conflict auto-repair; registration failures take priority in status)
  - ✅ GitHub Actions: EXE build on every branch push; `v*` tags publish Releases
  - ✅ Quiet startup update check + **Help → Check for updates** (non-blocking)
  - Remaining: UI theming / style customization

## System Requirements

- Windows x64 and Diablo IV PC client (**Windowed** or **Windowed Fullscreen**).
- Internet access on first run to fetch reference maps, event feeds, and build links; cached under `%LOCALAPPDATA%\D4HelltideOverlay`.

## Quick Start

1. Download or build `D4Tools.exe` from [GitHub Releases](https://github.com/basjava/D4Tools/releases/latest).
2. Enable modules `1–9` and map highlight filters in the control window, or click **2. Build reference** to paste a **D2Core**, **Maxroll**, **D4Builds**, **Mobalytics**, or **InfinityBuilds** link. The last two open a local WebView2 window; choose **Read build** after the page is visible.
3. Switch back to Diablo IV; click **Exit overlay** in the control window when done.
4. Default global hotkeys: `Ctrl+Shift+H` show/hide overlay, `Ctrl+Shift+M` toggle map text overlays — customize or disable them in the control window. Features / map layers / hotkeys sections can be collapsed via their headers.
5. Use **Help → Check for updates** when you want a manual release check (a quiet check also runs shortly after launch).

You can switch between **English** and **简体中文** at any time; settings are persisted automatically.

```powershell
Get-FileHash .\D4Tools.exe -Algorithm SHA256
```

## Privacy & Architecture

Frame capture, and OpenCV matching execute entirely locally in memory with zero game memory reading or DLL injection. Network requests only contact [Helltides.com](https://helltides.com/) (map/timer data), the planner URLs you choose to import (D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds), the public InfinityBuilds skill and paragon datasets, and [GitHub Releases](https://github.com/basjava/D4Tools/releases) (update checks). Mobalytics and InfinityBuilds pages open in a local WebView2 window so you can pass Cloudflare yourself. Local cache, settings, and logs are stored in `%LOCALAPPDATA%\D4HelltideOverlay`.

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

- `src/` — Application entry point and core modules (`overlay.py`, `d2core.py`, `maxroll.py`, `d4builds.py`, `planner_import.py`, `webview_host.py`, `paragon_highlight.py`, `win_overlay.py`, etc.)
- `tests/` — Unit test suite
- `assets/` — Application icons
- `docs/` — Product roadmap ([PRD](docs/PRD.md))

Run the unit test suite:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Build standalone `D4Tools.exe` directly on your Desktop from CMD (pulls latest code first, then packages):

```bat
build.cmd
```

The script runs `git pull`, installs `requirements-build.txt`, and writes `D4Tools.exe` to your Desktop.

### GitHub Actions builds

**v0.7.15** delivers **4K performance overhaul, zero-drift glued tracking across all views, Build Intro & local caching, and a 14.9 MB slimmer EXE**: adds non-blocking Windows Graphics Capture (WGC) and dirty-rect `UpdateLayeredWindowIndirect` updates to eliminate 4K stutter; brings multi-patch fast-pan/zoom prediction and per-frame direct feature snapping / keyframe anchoring to Skill Tree, Paragon Board, World Map, and Minimap (fixing lower skill tree highlights, revealing newly scrolled-in Paragon targets immediately, and adding 40 FPS velocity-predicted minimap tracking); adds lazy WinRT OCR page locking, timer position switching, and 16:10/Win11 bezel cropping fixes; adds a **Build Intro** tab (extracting guides from D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds with localized headings and clickable links), per-URL persistent local build caching (instant startup restore with silent background refresh and no unsolicited verification popups), a **Delete** button for history entries, and widened dropdowns with full-URL hover/keyboard preview; and trims standalone EXE size from ~63 MB down to ~48 MB.

**v0.7.14** improves world map highlights. At extreme zoom levels, or when fog and quest popups obscured most roads, the previous matcher could lose its position and hide all markers. D4Tools now compares terrain at multiple scales and checks feature orientation and scale to reject false matches. If no terrain is visible, move the popup or pan to an area with visible roads.

**v0.7.13** fixes overlay alignment on high-DPI displays, ultrawide screens and windows with black bars. Skill highlights now work before Paragon unlocks, and the Character panel recognizes four inventory tabs. Press Enter in the build link field to import. This release also includes the InfinityBuilds import fixes ([#14](https://github.com/basjava/D4Tools/issues/14)).

Any branch push (or a manual **Run workflow** in Actions) builds on `windows-latest` with PyInstaller. Download the EXE from that run’s **Artifacts** (kept 30 days). Pushing a `v*` tag that matches `overlay.VERSION` also publishes a GitHub Release (current stable: [v0.7.15](https://github.com/basjava/D4Tools/releases/tag/v0.7.15)) for startup checks and **Help → Check for updates**.

## Offline Maps

Maps load in the background. D4Tools can use its last valid cache or a private pack at `%LOCALAPPDATA%\D4HelltideOverlay\offline-maps` containing your saved `maps.json` and the matching terrain images. With no valid snapshot, map markers are disabled while other overlays keep running; the download retries automatically. Third-party maps are not bundled.

## License & Credits

Source code is licensed under the [MIT License](LICENSE). Map coordinates and event feeds are sourced from community trackers such as [Helltides.com](https://helltides.com/). Diablo IV and related trademarks belong to their respective owners.
