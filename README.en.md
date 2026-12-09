# D4 Helltide Overlay

[简体中文](README.md) · English

[![GitHub release](https://img.shields.io/github/v/release/basjava/d4-helltide-overlay)](https://github.com/basjava/d4-helltide-overlay/releases/latest)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

A completely free Windows overlay for Diablo IV. Purple rings show possible Hellwyrm spawn locations on the world map and minimap.

**[Download for Windows x64](https://github.com/basjava/d4-helltide-overlay/releases/latest/download/D4HelltideOverlay.exe)** · [Release notes](https://github.com/basjava/d4-helltide-overlay/releases) · [Report an issue](https://github.com/basjava/d4-helltide-overlay/issues)

## Features

- Automatically shows markers on the world map or the default top-right minimap while Diablo IV is in the foreground.
- Follows world map panning and zooming. Marker sizes adjust gently as you zoom.
- Updates minimap markers as your character moves.
- Lets mouse input pass through to the game.
- Supports English and Simplified Chinese. The control window remembers your language selection.

## Quick start

1. Download and run `D4HelltideOverlay.exe` on Windows x64.
2. Set Diablo IV to **Windowed** or **Windowed Fullscreen**.
3. After the overlay loads its data, return to the game. Use the stock top-right minimap or open the world map to see nearby spawn points.
4. To close the app, select **Exit overlay** in the control window.

The first launch requires internet access to download maps and coordinates from [Helltides.com](https://helltides.com/). Later launches reuse the cache and attempt a refresh after 24 hours. The markers show possible spawn points. Actual spawns depend on the game instance, Helltide threat level, and War Plan.

To verify the download, compare its hash with `SHA256SUMS.txt` on the release page.

```powershell
Get-FileHash .\D4HelltideOverlay.exe -Algorithm SHA256
```

## Build from source

Use Windows x64 and Python 3.12 with Tk.

```powershell
git clone https://github.com/basjava/d4-helltide-overlay.git
cd d4-helltide-overlay
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe overlay.py
```

To build the standalone executable:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --noupx --onefile --windowed --name D4HelltideOverlay overlay.py
```

The build is written to `dist\D4HelltideOverlay.exe`.

Update `VERSION` in `overlay.py` for each release. The control window shows the version separately from the fixed application title and EXE filename.

## Troubleshooting and privacy

- **No world map markers** — Bring the game to the foreground, zoom in slightly, or move the Helltide region toward the center of the map.
- **No minimap markers** — Use the default top-right rectangular minimap. Markers appear only for spawn points in view. Towns, dungeons, and obscured terrain may prevent matching.
- **Loading error** — Check that Helltides.com is reachable and review `%LOCALAPPDATA%\D4HelltideOverlay\overlay.log`.

The overlay uses OpenCV to match the foreground game window to reference terrain. Captured frames are processed in memory on your PC. Maps, settings, and logs are stored under `%LOCALAPPDATA%\D4HelltideOverlay`.

Issues and pull requests are welcome. When reporting a map alignment problem, include the app version, game resolution, display mode, and map region.

## License and credits

Source code is licensed under the [MIT License](LICENSE). © 2026 basjava. Spawn coordinates and reference maps are provided by [Helltides.com](https://helltides.com/). Third-party dependency notices are included with the release. Diablo IV and related trademarks belong to their respective owners. This is an independent community project.
