# D4Tools · 暗黑4工具箱

<p align="center">
  <img src="assets/logo.png" width="180" alt="D4Tools Logo" />
</p>

简体中文 · [English](README.en.md)

[![GitHub release](https://img.shields.io/github/v/release/basjava/D4Tools)](https://github.com/basjava/D4Tools/releases/latest)
[![Platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-0078D4)](#系统要求)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

《暗黑破坏神 IV》纯外部视觉识别与开源免费辅助浮窗工具（零内存读取、零 DLL 注入）。当前已覆盖地图与世界事件倒计时、多平台构筑导入（暗黑核 / Maxroll / D4Builds / Mobalytics / InfinityBuilds）、角色装备与护身符页就地标注、巅峰与技能树高亮、血量与资源实时百分比、装备悬停 OCR 评分、商人命中清单、背包格子置灰与地面掉落高亮，所有界面与数据均在 Win32 无闪烁分层穿透浮窗上绘制。最新正式版 **v0.7.3**（Phase 1–3 已完成，Phase 4 核心能力已落地）。

**[下载 Windows EXE](https://github.com/basjava/D4Tools/releases/latest/download/D4Tools.exe)** · [发行说明](https://github.com/basjava/D4Tools/releases) · [功能路线图 PRD](docs/PRD.md) · [反馈问题](https://github.com/basjava/D4Tools/issues)

## 功能概览

控制窗内按双列递增编号管理所有模块（`1~11`），并在选项旁直观展示地图图示（形状与颜色）：

- **1. 地狱狂潮与地图点位增强**：自动识别大地图与右上角小地图并跟随缩放/平移，支持独立开关 **地狱狂潮蠕虫、神秘宝箱、钢铁宝箱、狂潮事件、血之少女祭坛、世界事件、地窖**，并提供「仅活跃区」筛选与大地图左上角紧凑双列图例。
- **2. 多平台构筑对照（D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds）**：
  - 支持直接粘贴 **暗黑核（D2Core）**、**Maxroll（支持 `#N` 变体与第 16 赛季新格式）**、**D4Builds（支持 `?var=N` 变体与全中文化映射）** 构筑链接；
  - **Mobalytics** 与 **InfinityBuilds** 会弹出 Windows 11 自带的 Edge WebView2 窗口。用户自己完成一次 Cloudflare 验证并看到构筑页后，点击「读取构筑」；程序读取页面里的构筑数据（含 `<canvas>` 技能树与巅峰节点），不会绕过验证。InfinityBuilds 的公开技能/巅峰坐标会缓存在 `%LOCALAPPDATA%\D4HelltideOverlay\infinity-catalog`；
  - 导入构筑后，在**技能树**与**巅峰盘**（含全屏与右侧小面板最小缩放）自动高亮目标节点，优化巅峰盘权重搜索与模板缓存（匹配速度提升约 15 倍），鼠标悬停提示框短暂遮挡后仍保持高亮；
  - 在巅峰面板旁自动显示导入构筑的**解锁顺序、旋转次数**及对应**传奇节点 - 巅峰雕文**清单；
  - 全槽位装备/威能核对清单，以及**重复传奇威能冲突红字告警**。
- **3. 血量与资源百分比**：紧贴血球与主资源球直接显示直观百分比（如 `85%`），并在打开技能树、巅峰盘或世界地图时自动避让隐藏。
- **4~7. 世界事件倒计时（狂潮 / 首领 / 军团）**：紧贴右上角小地图外侧下沿显示倒计时且不遮挡折磨度标识；狂潮倒计时同时追踪**本体整点狂潮（`:00`）与资料片半点狂潮（`:30`，纳汉图 / 斯科沃斯）**，支持各自独立开关与离线周期兜底。
- **8. 装备悬停评分（Tooltip OCR）**：悬停装备弹出 Tooltip 时，通过 Windows 原生 WinRT OCR 异步识别装备品质、物品强度、太古星标与词缀，实时对比导入构筑给出命中评分与建议；同管道支持**商人命中会话清单**（打开商人面板时记录符合构筑的商品）。
- **9. 背包网格辅助**：追踪 `3×11` 背包格子像素指纹，将低匹配装备格半透明置灰，高匹配装备格保留亮色并显示角标；格子内容变动时自动失效旧遮罩。背包与仓库还支持**符文图标直识**：无需悬停即可在格子上标出符文名（仪式/祈告配色），并金框高亮 `watched-runes.json` 中的关注符文（图标模板取自 InfinityBuilds 并缓存到本地）。
- **10. 地面高价值掉落提醒**：战斗画面降频检测地面神话暗金/传奇/太古星标文字条带，在对应标签旁绘制高亮提示框。
- **11. 侧面板构筑与护身符**：打开游戏内角色侧面板时自动识别**装备页**与**护身符页**（通过多锚点检测、小地图互斥与连续帧防抖，彻底避免野外战斗误触闪烁）——装备页在各纸娃娃槽位旁以两行精准标注构筑推荐的**威能/暗金**与**宝石/符文**，护身符页在中心封印及外圈 6 槽正下方按品质配色标注推荐护身符；悬停查看装备对比时自动避让重叠格位。
- **赛季点位 / 全局热键 / 检查更新**：地图图层可开关可插拔赛季 JSON 点位；控制窗支持自定义全局热键（冲突自动修复）；启动时静默检查 GitHub Releases，也可在「帮助 → 检查更新」手动触发。
- **4K 高分屏与无闪烁鼠标穿透浮窗**：自适应 4K 高 DPI（控制窗双列网格、弹窗与 2160p 游戏内浮层字号上限同步缩放），采用 Win32 `UpdateLayeredWindow` + GDI+ 分层渲染，保留游戏内点击、拖动与缩放手感，不引起鼠标闪烁。

## 开发进度（对照 [PRD](docs/PRD.md)）

- **前置架构与渲染引擎**：✅ 已完成（Win32 无闪烁分层浮窗、4K DPI 适配、`settings.json` 原子写入、双语 UI 与双列编号控制窗）
- **Phase 1 — 地图与世界事件**（`F-01` ~ `F-03`）：✅ 已完成（含本体 `:00` + 资料片 `:30` 双狂潮周期、宝箱/事件/祭坛/世界事件/地窖与大地图图例）
- **Phase 2 — 构筑、技能/巅峰与威能闭环**（`F-05`, `F-07`）：✅ 已完成（D2Core/Maxroll/D4Builds 导入，以及 Mobalytics/InfinityBuilds 的 WebView2 弹窗导入、侧边栏装备与护身符标注、巅峰加速高亮与解锁/旋转/雕文清单、重复威能告警）
- **Phase 3 — 战利品与背包视觉智能**（`F-06`, `F-08`, `F-09`）：✅ 核心已完成（WinRT Tooltip OCR 评分、地面掉落高亮、背包网格置灰/角标；`F-10` 独立图鉴窗口已按实用性反馈精简）
- **Phase 4 — 生态与扩展打磨**（`F-11`, `F-12`）：⏳ 进行中（正式版已至 **v0.7.3**）
  - ✅ `F-12` 可插拔赛季点位 JSON 层
  - ✅ `F-11` 商人命中会话清单
  - ✅ 全局热键（可自定义；冲突自动修复；注册失败优先提示）
  - ✅ GitHub Actions：任意分支推送自动打包 EXE；推送 `v*` tag 发布 Release
  - ✅ 启动静默检查更新 + 菜单「检查更新」（不阻塞控制窗）
  - 待补：储藏箱图标直接识别、样式自定义

## 系统要求

- Windows x64 与《暗黑破坏神 IV》PC 版（推荐安装 Windows 中文/英文 OCR 语言包以使用悬停评分）。
- 游戏显示模式设为「窗口化全屏」或「窗口化」。
- 首次拉取参考地图、事件时间或构筑链接需要联网；离线也可复用本地缓存。

## 快速开始

1. 从 [GitHub Releases](https://github.com/basjava/D4Tools/releases/latest) 下载或自行构建 `D4Tools.exe`。
2. 在控制窗按需勾选 `1~11` 项功能与地图筛选图层，也可点击「2. 构筑对照」导入 **D2Core**、**Maxroll**、**D4Builds**、**Mobalytics** 或 **InfinityBuilds** 构筑链接。后两个站点会打开本机 WebView2 窗口，验证通过后点击「读取构筑」。
3. 切回《暗黑破坏神 IV》即可使用；结束时在控制窗点击「退出浮窗」。
4. 全局热键默认：`Ctrl+Shift+H` 显示/隐藏浮窗，`Ctrl+Shift+M` 开关地图文字叠加，`Ctrl+Shift+R` 手动触发悬停扫描；可在控制窗自定义或关闭。功能 / 地图高亮 / 热键分区支持点击标题收起。
5. 需要确认是否有新版本时，打开「帮助 → 检查更新」（启动时也会在后台静默检查一次）。

控制窗支持随时切换「简体中文」与「English」，设置会自动保存。本工具完全免费，源码采用 MIT 协议。

```powershell
Get-FileHash .\D4Tools.exe -Algorithm SHA256
```

## 原理与隐私

浮窗仅捕获前台游戏客户区并在本机内存中运行 OpenCV 视觉匹配与 Windows 原生 `Windows.Media.Ocr`，绝不读取游戏内存或注入 DLL。联网仅用于访问 [Helltides.com](https://helltides.com/)（地图与事件时间）、你主动粘贴的构筑链接（D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds）、InfinityBuilds 公开的技能与巅峰坐标，以及 [GitHub Releases](https://github.com/basjava/D4Tools/releases)（检查更新）。Mobalytics 与 InfinityBuilds 的页面在本机 WebView2 窗口中打开，由你自己完成 Cloudflare 验证。本地缓存、配置与日志存放在 `%LOCALAPPDATA%\D4HelltideOverlay`。

## 从源码运行和构建

开发环境需要 Windows x64、Python 3.12 和 Tk。克隆仓库后，在项目目录的 PowerShell 中运行：

```powershell
git clone https://github.com/basjava/D4Tools.git
cd D4Tools
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe src\overlay.py
```

项目结构：

- `src/`：应用主程序与核心功能模块（`overlay.py`、`d2core.py`、`maxroll.py`、`d4builds.py`、`planner_import.py`、`webview_host.py`、`paragon_highlight.py`、`win_overlay.py`、`win_ocr.py` 等）
- `tests/`：单元测试套件
- `assets/`：应用图标资源
- `docs/`：产品需求与规划文档（[PRD](docs/PRD.md)）

运行单元测试：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

如需生成独立 EXE（CMD 可直接运行；会先 `git pull` 再打包）：

```bat
build.cmd
```

构建脚本会拉取最新代码、安装 `requirements-build.txt`，并生成带有自定义图标的 `dist\D4Tools.exe`。

### GitHub Actions 自动打包

任意分支推送（或手动在 Actions 里 Run workflow）会在 Windows runner 上自动 PyInstaller 打包，产物在对应 run 的 **Artifacts** 里下载（保留 30 天）。推送与 `overlay.VERSION` 一致的 `v*` 标签时，会额外把 EXE 发布到 GitHub Releases（例如当前正式版 [v0.7.3](https://github.com/basjava/D4Tools/releases/tag/v0.7.3)），供启动检查与「帮助 → 检查更新」使用。

## 排查与反馈

| 现象 | 处理方法 |
| --- | --- |
| 首次启动地图加载失败 | 确认可以访问 Helltides.com，并查看 `%LOCALAPPDATA%\D4HelltideOverlay\overlay.log`。 |
| 打开大地图后没有标记 | 确认游戏位于前台且为窗口化/窗口化全屏，适当缩放或移动狂潮区域到视野中央。 |
| 装备悬停评分无文字识别结果 | 确认系统已启用对应语言（简体中文/英文）的 Windows OCR 功能包。 |
| 小地图没有标记 | 确认游戏使用默认的右上角矩形小地图；城镇或地形遮挡严重时可能暂无法定位。 |

欢迎提交 [Issue](https://github.com/basjava/D4Tools/issues) 或 Pull Request。报告识别或定位问题时，请附上版本、分辨率、显示模式及可复现截图。

## 许可与致谢

本仓库源码采用 [MIT License](LICENSE)。地图坐标与事件数据由 [Helltides.com](https://helltides.com/) 等社区站点提供。《暗黑破坏神 IV》及相关商标归其权利人所有，本项目为独立社区工具。
