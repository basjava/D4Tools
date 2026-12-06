# D4 Helltide Overlay

[![GitHub release](https://img.shields.io/github/v/release/basjava/d4-helltide-overlay)](https://github.com/basjava/d4-helltide-overlay/releases/latest)
[![Platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-0078D4)](#系统要求)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

《暗黑破坏神 IV》地狱狂潮蠕虫（Hellwyrm）地图浮窗。打开游戏的世界地图，紫色圆环会显示视野内的可能生成点，并随地图平移和缩放更新。

**[下载 Windows EXE](https://github.com/basjava/d4-helltide-overlay/releases/latest/download/D4HelltideOverlay.exe)** · [发行说明](https://github.com/basjava/d4-helltide-overlay/releases) · [反馈问题](https://github.com/basjava/d4-helltide-overlay/issues)

## 功能

- **自动识别大地图**：游戏在前台时，通过截图中的地形判断地图是否打开。关闭地图、切出游戏或定位失败时，自动隐藏标记。
- **实时跟随地图**：将 [Helltides.com](https://helltides.com/) 的坐标投影到游戏地图上。拖动地图或滚轮缩放时，标记随画面移动。
- **鼠标穿透**：浮窗保留地图原有的点击、拖动和缩放操作。
- **本地缓存**：首次运行下载参考地图和坐标。后续启动时，缓存超过 24 小时才尝试更新。

首版已核对 7 个区域的 269 个可能生成点。实际生成情况取决于游戏的威胁等级、战策和当前实例。

## 系统要求

- Windows x64 和《暗黑破坏神 IV》PC 版。
- 游戏显示模式设为「窗口化全屏」或「窗口化」。
- 首次下载参考地图和坐标需要联网。EXE 已打包运行环境。

## 快速开始

1. 从 [GitHub Releases](https://github.com/basjava/d4-helltide-overlay/releases/latest) 下载并双击 `D4HelltideOverlay.exe`。
2. 等待控制窗载入坐标后，切回游戏并打开**世界地图**。
3. 在地图上查看紫色圆环。结束时，回到控制窗点击「退出浮窗」。

发行页提供 `SHA256SUMS.txt`。如需校验下载文件，运行以下命令，并对照其中的 SHA-256 值。

```powershell
Get-FileHash .\D4HelltideOverlay.exe -Algorithm SHA256
```

## 原理与隐私

浮窗捕获前台游戏的客户区，用 OpenCV 匹配游戏地图和参考地图的地形特征。定位成功后，用光流跟踪地图的移动，并定期用参考地图校正。截图只在本机内存中处理。应用获取地图和坐标时会访问 Helltides.com，本地数据和日志目录为 `%LOCALAPPDATA%\D4HelltideOverlay`。

## 从源码运行和构建

开发环境需要 Windows x64、Python 3.12 和 Tk。克隆仓库后，在项目目录的 PowerShell 中运行：

```powershell
git clone https://github.com/basjava/d4-helltide-overlay.git
cd d4-helltide-overlay
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe overlay.py
```

如需生成独立 EXE：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --noupx --onefile --windowed --name D4HelltideOverlay overlay.py
```

输出文件为 `dist\D4HelltideOverlay.exe`。

## 排查与反馈

| 现象 | 处理方法 |
| --- | --- |
| 首次启动加载失败 | 确认可以访问 Helltides.com，并查看本地日志 `overlay.log`。 |
| 打开大地图后没有标记 | 确认游戏位于前台。试着放大地图、把狂潮区域移到中央，或收起任务面板。 |
| 标记在拖动时短暂消失 | 地形匹配丢失时，浮窗会隐藏标记，重新定位后会自动恢复。 |

欢迎提交 [Issue](https://github.com/basjava/d4-helltide-overlay/issues) 或 Pull Request。报告定位问题时，请附上发行版本、游戏分辨率、显示模式及可复现的地图区域。公开截图或日志前，请检查是否包含个人信息。

## 许可与致谢

本仓库源码采用 [MIT License](LICENSE)。蠕虫坐标和参考地图由 [Helltides.com](https://helltides.com/) 提供；发行页附有打包依赖的第三方许可说明。《暗黑破坏神 IV》及相关商标归其权利人所有。本项目是独立的社区工具。
