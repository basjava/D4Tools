# D4Tools · 暗黑4工具箱

<p align="center">
  <img src="assets/logo.png" width="180" alt="D4Tools Logo" />
</p>

简体中文 · [English](README.en.md)

[![GitHub release](https://img.shields.io/github/v/release/basjava/D4Tools)](https://github.com/basjava/D4Tools/releases/latest)
[![Platform: Windows x64](https://img.shields.io/badge/platform-Windows%20x64-0078D4)](#系统要求)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

《暗黑破坏神 IV》完全免费、开源的纯外部视觉辅助浮窗工具（**零内存读取、零 DLL 注入**）。基于 Windows Graphics Capture（WGC）、OpenCV、**MaaFramework 多尺度 UI 锚点引擎**与 Windows 原生 WinRT OCR，在 Win32 无闪烁分层鼠标穿透浮窗上提供大地图/小地图追踪、暗黑风世界事件倒计时、血球/资源/经验实时百分比、五大构筑站导入与全链路游戏内原位高亮（技能树、巅峰盘、角色装备与词条详情卡、护身符、雇佣兵、战争计划）、背包/仓库符文图标直识及 Gitee 应用内自动更新。

当前正式版：**v0.8.1**

**[GitHub 下载 EXE](https://github.com/basjava/D4Tools/releases/latest/download/D4Tools.exe)** · **[Gitee 国内下载](https://gitee.com/basjava/D4Tools/releases/latest)** · [发行说明](https://github.com/basjava/D4Tools/releases) · [功能路线图 PRD](docs/PRD.md) · [反馈问题](https://github.com/basjava/D4Tools/issues)

---

## 核心功能一览

控制窗左侧以可折叠分区管理「**功能**」「**地图高亮与筛选**」「**全局热键**」，右侧可一键展开/收起「**构筑对照**」面板，所有地图图层选项旁均附直观图示（形状与颜色）。

### 1. 地图点位增强与大地图 / 小地图追踪
- **零漂移实时追踪**：自动识别游戏大地图与右上角小地图，支持多缩放级地形匹配、40 FPS 移速预测跟随与快速拖拽/缩放防丢锁。
- **7 类独立图层开关**：**地狱狂潮蠕虫、神秘宝箱、钢铁宝箱、狂潮事件、血之少女祭坛、世界事件、地窖**。
- **实用筛选与图例**：支持「仅活跃区」筛选，大地图左上角自动绘制紧凑双列图例。
- **离线底图兜底**：后台加载并自动缓存，支持自备离线包 `%LOCALAPPDATA%\D4HelltideOverlay\offline-maps`；无底图时仅暂停地图标记，其他浮窗功能照常运行。

### 2. 世界事件倒计时（暗黑风定制 UI）
- **双位置自由切换**：支持显示在**游戏左上角**（默认）或**右上角小地图下方**（紧贴下沿，不遮挡折磨度标识）。
- **暗黑哥特切角卡片与符印**：同时追踪**本体整点狂潮（`:00` 开始）与资料片半点狂潮（`:30` 开始，纳汉图 / 斯科沃斯）**（各持续 55 分钟、冷却 5 分钟）、**世界首领**与**军团事件**。
- **独立开关与离线周期兜底**：狂潮、首领、军团可各自独立显示或隐藏，断网时自动按固定周期推算狂潮倒计时。

### 3. 血量、资源与经验实时百分比
- 紧贴血球、主资源球与经验条直接显示百分比数值（如 `85%`），内置中值防抖滤波，支持居中与左对齐 HUD。
- 打开角色面板、技能树、巅峰盘或世界地图时自动隐藏避让；**关闭装备界面后当帧即时恢复**，无锚点滞留延迟。

### 4. 多平台构筑导入与全链路游戏内原位高亮
支持导入五大主流构筑平台，并在构筑侧栏内独立开关「侧面板构筑与护身符」「雇佣兵高亮」「战争计划高亮」：
- **五大平台导入与变体支持**：
  - **暗黑核（D2Core）**、**Maxroll**（支持 `#N` 变体）、**D4Builds**（支持 `?var=N` 变体与全中文化映射）：粘贴链接即可回车直连导入；
  - **Mobalytics** 与 **InfinityBuilds**：通过 Windows 自带 Edge WebView2 打开页面，由用户亲自完成一次 Cloudflare 验证后点击「读取构筑」（读取页面构筑与 `<canvas>` 技能/巅峰数据，绝不绕过验证；公开坐标缓存于 `%LOCALAPPDATA%\D4HelltideOverlay\infinity-catalog`）。
- **构筑简介与本地缓存**：
  - 内置「构筑简介」页签，自动提取并本地化五大站点的玩法攻略、注意事项与可点击链接；
  - 按链接本地持久化缓存构筑，重启秒开并在后台静默刷新；历史下拉支持悬停/键盘完整 URL 预览与一键删除。
- **角色装备页标注 + 装备词条悬浮详情卡（v0.8.0 新增）**：
  - 纸娃娃各槽位旁两行精准标注构筑推荐的**威能/暗金**与**宝石/符文**，自动检测并红字告警**重复传奇威能冲突**；
  - 键鼠悬停或手柄白框选中任意装备槽位时，屏幕左上角自动弹出暗黑哥特风**装备详情卡**，完整列出构筑推荐的**基础词条、回火词条、太古（GA）标记、精造（MW）命中次数、赫拉迪姆调谐棱柱（侵略/保护/资源/实用/多彩/娴熟）、圣化与镶嵌方案**；
  - 悬停查看游戏内装备对比框时，自动避让被提示框遮挡的槽位标签。
- **护身符页标注**：自动识别护身符页，在中心封印与外圈 6 槽正下方按品质配色标注推荐护身符。
- **技能树与巅峰盘高亮**：
  - 同时支持**全屏**与**右侧小面板**（含最小缩放），快拖/缩放预测直吸，提示框短暂遮挡仍保持锁定；
  - 巅峰面板旁自动列出导入构筑的**解锁顺序、旋转次数**及**传奇节点 - 巅峰雕文**对照清单。
- **雇佣兵高亮**：打开雇佣兵面板（总览 / 技能 / 援兵）自动原位高亮构筑推荐的主/副雇佣兵、技能分支与援兵触发技能，切至「默契度」页签时自动隐藏。
- **战争计划高亮**：打开活动/战争计划面板自动原位高亮构筑推荐的终局活动与战术分支节点（常驻节点全中文化）。

### 5. 背包与仓库符文图标直识
- 无需鼠标悬停，直接在背包（`3×11`）与仓库（`5×10`）格位上标注符文名称（区分仪式 / 祈告配色）。
- 支持通过 `watched-runes.json` 配置关注符文，命中时额外绘制金框高亮。
- 结合 MaaFramework 多尺度模板定位，同时兼容键鼠与手柄（Xbox / PS）背包与仓库布局。

### 6. 底层引擎、交互体验与自动更新
- **MaaFramework 多尺度 UI 锚点引擎（v0.8.0 新增）**：统一锚定血球 HUD、小地图、右侧边栏、背包格、储物箱与全屏/侧栏能力面板，自适应 16:9 / 16:10 / 21:9 超宽屏、居左/居中 HUD 及键鼠/手柄界面；配合每帧 `<0.02ms` 锚点指纹校验，面板开关即时切换无拖影。
- **4K 流畅渲染与防截屏保护**：采用 WGC 零阻塞采集 + 脏矩形局部提交（`UpdateLayeredWindowIndirect`）+ GDI+ 分层鼠标穿透绘制，自适应 4K 高 DPI，默认启用防截屏保护（`WDA_EXCLUDEFROMCAPTURE`）。
- **延迟加载 WinRT OCR**：仅在视觉探针无法唯一区分暗色面板时按需启用 Windows 原生 OCR，不增加打包体积。
- **全局热键**：默认 `Ctrl+Shift+H` 显示/隐藏浮窗，`Ctrl+Shift+M` 开关地图文字叠加；支持自定义、一键恢复默认与冲突自动修复。
- **环境诊断**：菜单「帮助 → 环境诊断」可实时查看前台进程、屏幕采集后端、MaaFramework UI 锚点锁定状态，并支持一键浮层显示测试。
- **Gitee 实时内更**：启动及后台定期检查 Gitee Releases（也可在「帮助 → 检查更新」手动触发），发现新版本后支持应用内一键下载、进度/网速显示、校验并自动替换重启。
- **中英双语**：随时切换「简体中文」与「English」，所有偏好原子写入 `%LOCALAPPDATA%\D4HelltideOverlay\settings.json`。

---

## v0.8.1 更新说明

- **巅峰盘高倍缩放与多盘切换修复**：引入 21×21 空白护边模板、正向 DoG 节点概率图与动态边界 `pad`，杜绝窄盘（如「开始」盘）在高倍缩放下误套完整盘及边缘截断错位；修复 2 盘切 1 盘时旧锁拒绝更新与静止悬停微漂移。
- **窗口最大化/缩小坐标对齐与战争计划零抖动**：窗口最大化/还原（`IsZoomed`）或尺寸变化时自动重建 WGC 采集会话，彻底消除 Windows 11 缩小窗口后的 `(-2, -13)` 像素偏移；修复战争计划树 `sidebar_offset` 双倍叠加与帧间抖动。

## v0.8.0 重点更新

- **MaaFramework 统一 UI 锚点引擎**：引入多尺度 UI 模板与颜色锚定，全面适配超宽屏、左对齐 HUD、键鼠与手柄（Xbox / PS）背包及储物箱布局，并在环境诊断窗口展示锚点状态。
- **装备词条 / 回火 / 精造悬浮详情卡**：角色装备页悬停或手柄选中任意槽位时，左上角弹出暗黑风词条卡，完整呈现基础词条、回火、太古（GA）、精造（MW）、赫拉迪姆调谐棱柱、圣化与镶嵌信息（覆盖 D2Core / Maxroll / D4Builds 等构筑数据）。
- **关闭装备栏零延迟恢复**：新增每帧 `<0.02ms` 侧边栏与全屏关闭锚点即时失效校验与过期在途探测丢弃，彻底消除关闭装备界面后倒计时与血条百分比约 1.6 秒的延迟。
- **大地图追踪与拖拽平滑升级**：优化 PyrLK 单次光流追踪与速度预测防过冲机制，快速平移/转向更稳更跟手。

---

## 系统要求

- Windows 10 / 11 x64（推荐 Windows 11，内置 Edge WebView2 与 WGC）与《暗黑破坏神 IV》PC 版。
- 游戏显示模式需设为「**窗口化全屏**」或「**窗口化**」。
- 首次拉取参考地图、事件时间、符文模板或构筑链接需要联网；之后均可复用本地缓存。

## 快速开始

1. 从 [GitHub Releases](https://github.com/basjava/D4Tools/releases/latest) 或 [Gitee Releases](https://gitee.com/basjava/D4Tools/releases/latest) 下载 `D4Tools.exe` 并运行。
2. 在左侧控制窗按需勾选功能与地图高亮图层；点击右上角「**构筑对照**」展开构筑面板，粘贴 **暗黑核 / Maxroll / D4Builds / Mobalytics / InfinityBuilds** 链接并回车导入（后两个站点会在本机 WebView2 窗口打开，完成一次 Cloudflare 验证后点击「读取构筑」）。
3. 切回《暗黑破坏神 IV》即可生效；按 `Ctrl+Shift+H` 可随时显示/隐藏浮窗，结束时点击「退出」。
4. 需要更新时，应用会自动检测 Gitee 新版本并提示内更，也可通过菜单「帮助 → 检查更新」手动触发。

校验下载文件哈希：

```powershell
Get-FileHash .\D4Tools.exe -Algorithm SHA256
```

## 原理与隐私

浮窗仅捕获前台游戏客户区画面并在本机内存中运行视觉识别，**绝不读取游戏进程内存、绝不注入 DLL、绝不修改游戏文件**。联网仅用于访问：
- [Helltides.com](https://helltides.com/)（地图底图与世界事件时间）
- 你主动粘贴的构筑站链接（D2Core / Maxroll / D4Builds / Mobalytics / InfinityBuilds）与公开静态坐标/图标模板
- [Gitee Releases](https://gitee.com/basjava/D4Tools/releases)（检查更新与安装包下载）

所有本地缓存、设置与诊断日志均保存在 `%LOCALAPPDATA%\D4HelltideOverlay`。

## 从源码运行与构建

开发环境需要 Windows x64、Python 3.12 和 Tk：

```powershell
git clone https://github.com/basjava/D4Tools.git
cd D4Tools
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe src\overlay.py
```

主要目录结构：
- `src/`：主程序与核心模块（`overlay.py`、`ui_anchor.py`、`win_overlay.py`、`tracker.py`、`minimap.py`、`hud_readout.py`、`event_timers.py`、`bag_grid.py`、`page_ocr.py`、`skill_highlight.py`、`paragon_highlight.py`、`mercenary_highlight.py`、`warplan_highlight.py`、`builds.py`、`build_window.py`、`d2core.py`、`maxroll.py`、`d4builds.py`、`planner_import.py`、`webview_host.py`、`updates.py` 等）
- `assets/`：应用图标与 MaaFramework 多尺度 UI 锚点模板（`assets/ui-anchors/`、`assets/maa-pipeline.json`）
- `tests/`：单元测试套件
- `scripts/`：GitHub / Gitee 双端推送与发布脚本
- `docs/`：产品需求文档（[PRD](docs/PRD.md)）与项目主页

运行单元测试：

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

打包独立单文件 `D4Tools.exe` 到桌面：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
$Desktop = [Environment]::GetFolderPath('Desktop')
.\.venv\Scripts\python.exe -m PyInstaller --noconfirm --distpath "$Desktop" "D4Tools.spec"
```

## 排查与反馈

| 现象 | 处理方法 |
| --- | --- |
| 首次启动地图加载失败 | 确认可访问 Helltides.com，并查看 `%LOCALAPPDATA%\D4HelltideOverlay\overlay.log`；离线可将自备 `maps.json` 与底图放入 `%LOCALAPPDATA%\D4HelltideOverlay\offline-maps`。 |
| 打开大地图后没有标记 | 确认游戏位于前台且为窗口化 / 窗口化全屏；适当缩放或将包含道路的区域移入画面中央。 |
| 浮层无法显示或偏移 | 打开菜单「帮助 → 环境诊断」检查前台窗口识别、采集后端与 MaaFramework 锚点状态，并点击「浮层测试」。 |
| 无法自动更新 | 确认 `D4Tools.exe` 所在目录有写入权限（如桌面），或直接从 GitHub / Gitee Releases 手动下载覆盖。 |

欢迎提交 [Issue](https://github.com/basjava/D4Tools/issues) 或 Pull Request。反馈识别或定位问题时，请附上版本号、分辨率、显示模式、输入设备（键鼠/手柄）及可复现截图。

## 许可与致谢

本仓库源码采用 [MIT License](LICENSE)。地图坐标与事件数据由 [Helltides.com](https://helltides.com/) 等社区站点提供，UI 锚点引擎基于 [MaaFramework](https://github.com/MaaXYZ/MaaFramework)。《暗黑破坏神 IV》及相关商标归其权利人所有，本项目为独立社区工具。
