# D4Tools · Diablo IV Visual Overlay

<p align="center">
  <img src="assets/logo.png" width="180" alt="D4Tools Logo" />
</p>

[简体中文](README.md) · English

[![GitHub release](https://img.shields.io/github/v/release/basjava/D4Tools)](https://github.com/basjava/D4Tools/releases/latest)
[![Platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-0078D4)](#system-requirements)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A completely free, open-source, pure external visual overlay for Diablo IV (**zero memory reading, zero DLL injection**). Powered by Windows Graphics Capture (WGC), OpenCV, a **MaaFramework multi-scale UI anchor engine**, and lazy Windows WinRT OCR, D4Tools renders world/minimap tracking, Sanctuary-styled event timers, live life/resource/XP percentages, five-platform build tracking with full in-game highlights (Skill Tree, Paragon, Character gear & affix detail card, Talisman, Mercenaries, War Plans), backpack/stash rune icon recognition, and in-app Gitee self-updates on a flicker-free Win32 click-through layered canvas.

Latest stable release: **v0.8.1**

**[Download Windows EXE (GitHub)](https://github.com/basjava/D4Tools/releases/latest/download/D4Tools.exe)** · **[Gitee Mirror (CN)](https://gitee.com/basjava/D4Tools/releases/latest)** · [Release Notes](https://github.com/basjava/D4Tools/releases) · [Product Roadmap (PRD)](docs/PRD.md) · [Report an Issue](https://github.com/basjava/D4Tools/issues)

---

## Features

The control window organizes **Features**, **Map highlights & filters**, and **Global hotkeys** into collapsible sections on the left (with shape/color map legend icons next to every layer), alongside an expandable **Build reference** panel on the right.

### 1. World Map & Minimap Overlay
- **Zero-Drift Tracking**: Automatically tracks the world map and top-right minimap with multi-scale terrain matching, 40 FPS velocity-predicted minimap follow, and fast pan/zoom lock retention.
- **7 Independent Map Layers**: **Helltide Hellwyrms, Mystery chests, Steel chests, Helltide events, Blood Maiden altars, World events, and Cellars**.
- **Active Zone Filter & World Legend**: Filter Helltide markers to the active zone only, plus a compact two-column legend in the top-left of the world map.
- **Offline Map Fallback**: Loads in the background with local caching and optional user packs under `%LOCALAPPDATA%\D4HelltideOverlay\offline-maps`; other overlays keep working even while offline.

### 2. World Event Timers (Sanctuary Gothic UI)
- **Flexible Placement**: Display in the **top-left corner** (default) or **below the top-right minimap** without obscuring the Torment badge.
- **Dual Helltide + Boss + Legion**: Tracks both the **base-Sanctuary Helltide (`:00`)** and the **Expansion Helltide (`:30`, Nahantu / Skovos)** (55 min active + 5 min cooldown each), plus **World Boss** and **Legion** events, each independently toggleable with offline cycle fallback.

### 3. Live Life, Resource & Experience Percentages
- Displays smoothed percentage readouts directly on the health globe, primary resource globe, and XP bar (supporting both centered and left-aligned HUDs).
- Automatically hides in menus, sidebars, and the world map, and **recovers on the very first frame** after closing the Character/Equipment panel with zero anchor-hold delay.

### 4. Multi-Platform Build Reference & Full In-Game Highlights
Import builds from five major planners and independently toggle **Sidebar gear & talisman**, **Mercenary highlight**, and **War Plans highlight**:
- **Five Supported Planners**:
  - **D2Core**, **Maxroll** (with `#N` variant selection), and **D4Builds** (with `?var=N` variants and full ZH/EN localization): paste a URL and press Enter to import directly;
  - **Mobalytics** and **InfinityBuilds**: open in a local Edge WebView2 window so you can pass Cloudflare once and click **Read build** (extracts planner payloads including `<canvas>` skill/paragon trees without bypassing challenges; public coordinates cache in `%LOCALAPPDATA%\D4HelltideOverlay\infinity-catalog`).
- **Build Intro & Local Caching**:
  - Embedded **Build Intro** tab extracts localized guide notes and clickable links from all five sites;
  - Per-URL persistent local build cache restores instantly on startup with silent background refresh; history dropdown supports full-URL hover/keyboard preview and one-click deletion.
- **Character Gear Labels + Affix/Tempering/Masterworking Detail Card (New in v0.8.0)**:
  - Draws 2-line **Aspect/Unique + Gem/Rune** labels beside each paper-doll slot and flags **duplicate equipped legendary aspect conflicts**;
  - Hovering with mouse or selecting a slot with a controller automatically opens a Sanctuary gothic **Equipment Detail Card** in the top-left corner displaying recommended **Base Affixes, Tempering, Greater Affix (GA) badges, Masterworking (MW) hits, Horadric Tuning Prisms (Off/Def/Res/Util/Resi/Skill), Sanctified mods, and Sockets**;
  - Automatically hides slot labels overlapped by in-game comparison tooltips.
- **Talisman Annotations**: Detects the Talisman tab and draws quality-colored Seal/Charm labels beneath the center seal and six outer sockets.
- **Skill Tree & Paragon Board Highlights**:
  - Works in both **Fullscreen** and **Sidebar** layouts (including minimum zoom) with fast-pan snapping and tooltip occlusion retention;
  - Displays **Paragon board unlock order, rotation counts**, and **Legendary Node - Glyph** checklists alongside the board.
- **Mercenary Highlights**: Highlights your build's hired mercenary, skill path, and reinforcement trigger in-place across Overview, Skills, and Reinforcement tabs (automatically hiding on the Rapport tab).
- **War Plans Highlights**: Highlights recommended endgame activities and tactic nodes directly on the Activities / War Plans panel.

### 5. Backpack & Stash Rune Icon Recognition
- Labels runes directly inside backpack (`3×11`) and stash (`5×10`) cells without hovering (colored by Ritual / Invocation type).
- Highlights watched runes from `watched-runes.json` with a gold border.
- Uses MaaFramework multi-scale anchors to support both Keyboard/Mouse and Controller (Xbox / PlayStation) bag and stash layouts.

### 6. Engine, Diagnostics & In-App Self-Updates
- **MaaFramework Multi-Scale UI Anchor Engine (New in v0.8.0)**: Anchors HUD, minimap, right sidebar, bag grid, stash grid, and fullscreen/sidebar ability panels across 16:9 / 16:10 / 21:9 ultrawide displays, left-aligned HUDs, and KBM/Controller UIs, paired with `<0.02ms` per-frame anchor patch verification for instant close recovery.
- **4K Flicker-Free Rendering & Capture Exclusion**: Uses non-blocking WGC capture, dirty-rect `UpdateLayeredWindowIndirect` commits, and GDI+ click-through rendering with automatic 4K DPI scaling and capture exclusion (`WDA_EXCLUDEFROMCAPTURE`).
- **Lazy Native WinRT OCR**: Loads Windows built-in OCR only when visual probes cannot disambiguate dark UI chrome (zero extra bundle size).
- **Global Hotkeys**: Default `Ctrl+Shift+H` show/hide overlay and `Ctrl+Shift+M` toggle map text overlays; customizable with one-click reset and automatic conflict repair.
- **Environment Diagnostics**: **Help → Environment diagnostics** inspects the foreground process, capture backend, live MaaFramework anchor lock state, and provides a one-click overlay visibility test.
- **In-App Gitee Self-Updates**: Checks Gitee Releases on startup and periodically (or via **Help → Check for Updates**), downloading with live progress/speed, verifying the EXE, and restarting automatically.
- **Bilingual UI**: Switch seamlessly between **English** and **简体中文**; settings persist atomically in `%LOCALAPPDATA%\D4HelltideOverlay\settings.json`.

---

## Highlights in v0.8.1

- **Paragon High-Zoom & Multi-Board Fix**: Added 21×21 empty flank guard templates, positive DoG node probability matching, and dynamic board padding to prevent narrow starter boards from false-matching inside full boards or clipping at viewport edges; fixed stale 2-board locks rejecting 1-board pans and static hover jitter.
- **Maximize/Restore Alignment & Zero-Jitter War Plans**: Recreate the WGC `GraphicsCaptureItem` session on `IsZoomed` or window resize to eliminate the Windows 11 restore frame shift (`-2, -13px`); fixed War Plans double-applied `sidebar_offset` and per-frame snap jitter.

## Highlights in v0.8.0

- **MaaFramework Unified UI Anchor Engine**: Multi-scale template and color anchoring across ultrawide monitors, left-aligned HUDs, and KBM/Controller bag & stash layouts, surfaced in Environment Diagnostics.
- **Equipment Affix / Tempering / Masterworking Detail Card**: Hovering or controller-selecting any Character gear slot displays a gothic top-left breakdown card with Base Affixes, Tempering, GA, MW hits, Horadric Tuning Prisms, Sanctified mods, and Sockets.
- **Zero-Delay Recovery After Closing Equipment Panel**: Added `<0.02ms` per-frame live anchor invalidation and stale async probe guards so timers and life/resource readouts reappear immediately without waiting out the 1.6s anchor hold.
- **Smoother World Map Panning**: Refined single-pass PyrLK optical flow and velocity-reversal overshoot guards for steadier high-speed dragging.

---

## System Requirements

- Windows 10 / 11 x64 (Windows 11 recommended for built-in Edge WebView2 & WGC) and Diablo IV PC client.
- Diablo IV display mode set to **Windowed Fullscreen** or **Windowed**.
- Internet access on first run to fetch maps, timers, rune templates, or build URLs; cached locally thereafter.

## Quick Start

1. Download and run `D4Tools.exe` from [GitHub Releases](https://github.com/basjava/D4Tools/releases/latest) or [Gitee Releases](https://gitee.com/basjava/D4Tools/releases/latest).
2. Enable desired features and map layers on the left; click **Build reference** to import a **D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds** URL (the last two open in a local WebView2 window — pass Cloudflare once and click **Read build**).
3. Switch back to Diablo IV. Use `Ctrl+Shift+H` to toggle the overlay anytime, or click **Exit** when finished.
4. Updates are detected automatically from Gitee Releases or via **Help → Check for Updates**.

Verify file checksum:

```powershell
Get-FileHash .\D4Tools.exe -Algorithm SHA256
```

## Privacy & Architecture

Screen capture and vision matching run 100% locally in memory with **zero game memory reads, zero DLL injection, and zero game file modification**. Network requests only contact:
- [Helltides.com](https://helltides.com/) (reference maps and world event schedules)
- Planner URLs you explicitly import (D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds) and public static coordinate/icon catalogs
- [Gitee Releases](https://gitee.com/basjava/D4Tools/releases) (update checks and EXE downloads)

Local cache, settings, and logs live in `%LOCALAPPDATA%\D4HelltideOverlay`.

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
- `src/` — Core application and feature modules (`overlay.py`, `ui_anchor.py`, `win_overlay.py`, `tracker.py`, `minimap.py`, `hud_readout.py`, `event_timers.py`, `bag_grid.py`, `page_ocr.py`, `skill_highlight.py`, `paragon_highlight.py`, `mercenary_highlight.py`, `warplan_highlight.py`, `builds.py`, `build_window.py`, `d2core.py`, `maxroll.py`, `d4builds.py`, `planner_import.py`, `webview_host.py`, `updates.py`, etc.)
- `assets/` — App icons and MaaFramework multi-scale UI anchor templates (`assets/ui-anchors/`, `assets/maa-pipeline.json`)
- `tests/` — Unit test suite
- `scripts/` — GitHub & Gitee dual-push and release upload scripts
- `docs/` — Product roadmap ([PRD](docs/PRD.md)) and project homepage

Run tests:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Package a standalone `D4Tools.exe` onto your Desktop:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
$Desktop = [Environment]::GetFolderPath('Desktop')
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --distpath "$Desktop" "D4Tools.spec"
```

## Troubleshooting

| Symptom | Resolution |
| --- | --- |
| Map data fails on first launch | Verify access to Helltides.com and inspect `%LOCALAPPDATA%\D4HelltideOverlay\overlay.log`; offline packs can be placed in `%LOCALAPPDATA%\D4HelltideOverlay\offline-maps`. |
| No markers on the world map | Ensure Diablo IV is foregrounded in Windowed / Windowed Fullscreen mode and pan to an area with visible roads. |
| Overlay missing or misaligned | Open **Help → Environment diagnostics** to inspect process detection, capture backend, and MaaFramework anchors, then run **Overlay test**. |
| Auto-update fails | Ensure the folder containing `D4Tools.exe` is writable (e.g., Desktop), or download manually from GitHub / Gitee Releases. |

Issues and pull requests are welcome at [GitHub Issues](https://github.com/basjava/D4Tools/issues).

## License & Credits

Licensed under the [MIT License](LICENSE). Map coordinates and event data come from community trackers such as [Helltides.com](https://helltides.com/); UI anchoring is powered by [MaaFramework](https://github.com/MaaXYZ/MaaFramework). Diablo IV and related trademarks belong to their respective owners.
