# D4Tools 产品需求文档（PRD）— 对标 JackCeparou/Troubadour 功能演进规划

> **文档状态**：Draft v1.0  
> **参考项目**：[JackCeparou/Troubadour](https://github.com/JackCeparou/Troubadour)（基于 TurboHUD D4 的 C# 插件合集，v90）  
> **目标项目**：D4Tools（`d4-helltide-overlay`，纯外部视觉识别与公开数据浮窗）  
> **创建日期**：2026-12-11  

---

## 1. 产品定位与技术边界

### 1.1 产品定位
D4Tools 是一款面向《暗黑破坏神 IV》（Diablo IV）PC 端的**纯免费、开源、免注入**游戏辅助浮窗工具，提供地图点位指引、世界事件提醒、构筑对照与装备/符文辅助能力。

### 1.2 核心技术原则（与 Troubadour 的本质差异）
`JackCeparou/Troubadour` 运行在 TurboHUD D4 框架之上，直接通过内存接口（`Game.Items`、`Game.Monsters`、`Game.GizmoActors`、`UserInterface.*`）读取游戏内实时对象坐标、隐藏词缀与屏幕外实体。

**D4Tools 坚持零内存读取、零 DLL 注入的技术路线**，仅依赖：
1. **前台画面捕获与计算机视觉（CV / OCR）**：`mss` 截屏 + `OpenCV` 模板/特征匹配/光流跟踪 + 局部 OCR。
2. **公开数据源与构筑接口**：`Helltides.com`、`D2Core`、`Maxroll`、`D4Guides` 等公开地图与构筑数据。
3. **透明鼠标穿透浮窗**：Windows `Tkinter` 分层/穿透覆盖层（`overlay.py`）。

因此，模仿 Troubadour 时我们将所有功能分为三类：
- **A 类｜直接复刻（Direct Port）**：基于公开数据/时间算法 + 现有地图地形追踪或游戏 UI 区域识别即可完整实现。
- **B 类｜视觉/交互替代（Visual Adaptation）**：原依赖内存读取背包/地面实体，在 D4Tools 中通过**悬停 Tooltip OCR、打开面板时的局部图像扫描、屏幕内掉落文字识别**等方式实现等价体验。
- **C 类｜明确不纳入（Out of Scope）**：强依赖毫秒级内存实体坐标（如屏幕外随机宝箱、地下城开关状态、实时怪物危险地面圈、死灵尸体坐标），纯视觉方案延迟高、易遮挡误报且违背免注入原则，不纳入开发计划。

---

## 2. 现有能力基线（Current Baseline / M0）

以下能力已在当前代码库中实现或处于本地开发中，后续新功能应直接复用这些基础模块：

| 已有模块 | 核心能力 | 对应源码 |
| --- | --- | --- |
| 地图地形追踪引擎 | 世界大地图特征匹配与光流跟踪、右上角小地图多尺度地形定位 | [tracker.py](file:///d:/dev/zc/d4-helltide-overlay/tracker.py), [minimap.py](file:///d:/dev/zc/d4-helltide-overlay/minimap.py) |
| 地狱狂潮蠕虫标记 | 从 Helltides.com 拉取地图与坐标并实时投影到大地图/小地图 | [helltides_data.py](file:///d:/dev/zc/d4-helltide-overlay/helltides_data.py), [overlay.py](file:///d:/dev/zc/d4-helltide-overlay/overlay.py) |
| 构筑导入与对照 | 导入 D2Core / Maxroll 构筑链接，并在技能树、巅峰盘画面自动对齐高亮目标节点 | [builds.py](file:///d:/dev/zc/d4-helltide-overlay/builds.py), [d2core.py](file:///d:/dev/zc/d4-helltide-overlay/d2core.py), [build_window.py](file:///d:/dev/zc/d4-helltide-overlay/build_window.py), [skill_highlight.py](file:///d:/dev/zc/d4-helltide-overlay/skill_highlight.py), [paragon_highlight.py](file:///d:/dev/zc/d4-helltide-overlay/paragon_highlight.py) |
| HUD 实时读数 | 从底部居中 HUD 识别血球、主资源球与经验条百分比并在浮窗显示 | [hud_readout.py](file:///d:/dev/zc/d4-helltide-overlay/hud_readout.py) |
| 符文图鉴与关注 | 离线中英双语符文数据库检索、关注列表本地持久化（开发中） | [runes.py](file:///d:/dev/zc/d4-helltide-overlay/runes.py), [rune_window.py](file:///d:/dev/zc/d4-helltide-overlay/rune_window.py) |

---

## 3. Troubadour 全量功能对标与可行性矩阵

| Troubadour 模块 | 原核心功能 | D4Tools 适配方案 | 可行性分类 | 优先级 | 对应 PRD 编号 |
| --- | --- | --- | --- | --- | --- |
| `EventTimersBelowMinimap` | 小地图下方显示狂潮、世界首领、军团倒计时 | 公开事件接口/固定周期算法 + 小地图锚点绘制倒计时条 | A 类 | **P0** | `F-01`（✅ 已实现） |
| `Helltides`（神秘宝箱/事件/特殊点） | 狂潮神秘宝箱（含按小时轮换）、狂潮事件、余烬箱/玫瑰点位 | 扩展 `Helltides.com` 数据解析（神秘宝箱/活体钢铁宝箱/事件/矿草）投影到大/小地图 | A 类 | **P0** | `F-02`（✅ 已实现） |
| `WorldEventsOnMap` & `CellarsOnMap` | 大地图显示世界事件与地窖位置（支持缩放阈值） | 静态世界坐标点库 + `MapTracker` 缩放阈值过滤与图标分层 | A 类 | **P1** | `F-03`（✅ 已实现） |
| `DungeonAspectNameOnMap` | 大地图地下城入口显示奖励威能名称，高亮构筑关注 & 隐藏已解锁 | 地下城-威能坐标映射表 + 联动构筑列表高亮 + 本地勾选“已解锁隐藏” | A 类 | **P1** | `F-04`（✅ 已实现） |
| `AspectName` | 力量法典与玄术师刻印面板图标叠加清晰威能名与构筑高亮 | 基于模板/OCR 识别面板翻页/槽位图标 + 叠加清晰名称与构筑高亮框 | A 类/B 类 | **P1** | `F-05`（✅ 已实现） |
| `PaperDoll`（重复威能与装等检查） | 人物面板显示装等、近断点、威能名及**重复传奇威能红字告警** | 结合构筑对比 + 悬停装备 Tooltip OCR 校验（装等、断点、淬炼、重复威能冲突提示） | B 类 | **P1** | `F-06`, `F-07`（✅ `F-07` 已实现） |
| `TreasureHunter` & `AspectHunter`（词缀/战利品过滤） | 自定义规则高亮关注装备/威能/暗金，显示命中数与规则名 | 构筑目标词缀 + 自定义规则引擎；悬停 Tooltip OCR 实时评分（命中词缀数/太古/推荐度）+ 掉落提示 | B 类 | **P1** | `F-06`, `F-08` |
| `PlayerBackpack` & `PlayerStash` | 背包/仓库格子显示装等、秘境层数/怪物等级、药剂名、非目标置灰 | 打开背包/仓库时对格子做视觉扫描（识别独特/暗金/符文/罗盘层数/药剂）+ 悬停详情联动 | B 类 | **P2** | `F-09` |
| `Elixirs` & `MountCosmetics` | 关注药剂筛选高亮、坐骑/马具外观永不置灰与掉落提示 | 扩充图鉴关注列表（如现有 `rune_window` 模式扩展至药剂/暗金/坐骑外观）+ 屏幕掉落标签识别提示 | B 类 | **P2** | `F-10` |
| `Vendors` | 商人列表高亮符合筛选条件的装备并列出命中原因 | 打开商人面板时快捷逐格/悬停扫描 Tooltip，或高亮匹配项提示 | B 类 | **P2** | `F-11` |
| `S01OfTheMalignant` | 赛季机制物体（如 S1 魔心）地图/地面标注 | 抽象为“赛季地图事件/机制点位”可插拔图层（如狂潮/赛季区固定交互点） | A 类 | **P2** | `F-12` |
| `HelltideChestIconsFeature` | 狂潮宝箱图标按装备部位分类绘制 | 受限于仅能基于静态刷新点或小地图图标纹理识别，可作为 `F-02` 的小地图图标增强 | B 类 | **P2** | `F-02` |
| `GetOut` | 地面危险词缀/陷阱/弹道实时画圈 | 需毫秒级读取战斗动态实体坐标，纯视觉无法稳定支撑 | C 类 | **Out of Scope** | — |
| `Cursed` | 诅咒宝箱/圣坛实时状态预警 | 需读取 gizmo 隐藏脚本状态 | C 类 | **Out of Scope** | — |
| `DungeonQuests` | 地下城开关/钥匙/石像内存坐标 | 随机地下城无固定参考地图且目标在视野外 | C 类 | **Out of Scope** | — |
| `NecroCorpses` | 死灵地面尸体符号/圆圈 | 需读取实时地面大量尸体实体坐标 | C 类 | **Out of Scope** | — |
| `ChestsOnMap`（普通/低语箱） | 动态普通箱/静谧箱内存位置 | 随机刷新，无内存读取无法预知 | C 类 | **Out of Scope** | — |

---

## 4. 平台级基础能力需求（开发前置 / 贯穿各阶段）

随着功能从单一蠕虫扩展到多图层、多辅助工具，需在 Phase 1 同步升级基础框架（参考 Troubadour 的 `TroubadourPlugin` / `Feature` 体系）：

1. **统一配置持久化（`settings.json`）**
   - 位置：`%LOCALAPPDATA%\D4HelltideOverlay\settings.json`（或统一配置目录）。
   - 覆盖所有功能模块的启用开关、渲染样式（颜色、透明度、图标/字号缩放）、快捷键绑定、已解锁威能集合、自定义战利品筛选规则。
2. **分层浮窗渲染与控制窗分组导航**
   - 当前控制窗仅有一组平铺按钮（且 `hud_toggle` 与本地 `rune_button` 存在 `grid row=1, column=0` 重叠问题，开发初期需优先重构控制窗布局）。
   - 按功能域分组：`地图与事件`、`构筑与面板`、`战利品与词缀`、`图鉴（符文/威能）`、`系统与外观`。
3. **全局热键系统（Hotkeys）**
   - 支持不切出游戏即可触发操作：如一键开启/隐藏浮窗、手动触发当前鼠标悬停装备扫描、快速开关大地图文字叠加。
4. **双语国际化（`translations.py`）**
   - 所有新增 UI、状态栏提示、游戏内悬浮标签均需同时支持 `简体中文` 与 `English`（且 OCR 词库需支持中/英双语游戏客户端）。

---

## 5. 可模仿功能详细规格（Feature Backlog）

以下按推荐开发顺序编号（`F-01` ~ `F-12`），后续可逐条拆解开发与验收。

---

### F-01：小地图下方世界事件倒计时条（Event Timers） ✅ 已实现

- **参考来源**：`World/EventTimersBelowMinimap.cs`
- **优先级**：P0（Phase 1）
- **实现文件**：[event_timers.py](file:///d:/dev/zc/d4-helltide-overlay/event_timers.py)、[settings.py](file:///d:/dev/zc/d4-helltide-overlay/settings.py)、[overlay.py](file:///d:/dev/zc/d4-helltide-overlay/overlay.py)、[translations.py](file:///d:/dev/zc/d4-helltide-overlay/translations.py)
- **用户价值**：无需频繁按 `M` 打开大地图或切出浏览器查网页，在游戏右上角小地图正下方即可一眼掌握当前与下一场**地狱狂潮、世界首领（World Boss）、军团集结（Legion）**的剩余/倒计时状态。
- **功能规格**：
  1. 仅在游戏处于前台且小地图可见时渲染，自动紧贴右上角小地图下沿水平排布（对齐 `minimap_bounds`）。
  2. 支持展示三类事件：
     - **地狱狂潮（Helltide）**：进行中显示剩余时间（如 `34:12`）与当前所在区域名；未开始时显示距下次开启倒计时（如 `+05:18`）。
     - **世界首领（World Boss）**：显示下次刷新倒计时、首领名称（可选）及所在区域。
     - **军团集结（Legion）**：显示下次刷新倒计时及所在区域。
  3. 视觉状态区分：进行中或即将开启（如 `< 5 分钟`）采用醒目高亮色（橙/金），常规倒计时采用低干扰半透明浅米色，与暗黑4原生 UI 风格融合。
  4. 控制窗支持单独开关三类事件显示、调整字体大小与纵向偏移微调。
- **技术实现方案**：
  - 数据源：复用/扩展 `helltides_data.py` 接入 `Helltides.com` API（或 Diablo4.life / 固定整点周期算法作为离线兜底，如现代赛季狂潮为每小时整点开启 55 分钟、休整 5 分钟），后台线程定期异步刷新并缓存，不阻塞主渲染帧。
  - 坐标锚定：基于 `minimap.py` 的 `minimap_bounds(width, height)` 计算小地图左下角坐标，避开游戏自带的坐标/世界层级角标，并通过 `hud_readout.py` 的菜单状态检测在打开技能树/巅峰盘/大地图时自动隐藏。
- **验收标准**：
  - [ ] 游戏在前台且处于野外/主城界面时，小地图下方稳定显示狂潮、世界首领、军团倒计时，不遮挡小地图与右侧任务栏。
  - [ ] 打开世界地图、技能树、巅峰盘或切出游戏窗口时，倒计时条自动隐藏。
  - [ ] 断网状态下可通过本地周期算法推算狂潮时间，不崩溃、不卡顿。
  - [ ] 支持在控制窗独立开关各事件及切换中/英文显示。

---

### F-02：地狱狂潮综合点位增强（神秘宝箱、活体钢铁宝箱与狂潮事件） ✅ 已实现

- **参考来源**：`Helltides/Helltides.cs`、`MysteriousChestsFeature.cs`、`HelltideEventsFeature.cs`、`HelltideCinderCachesFeature.cs`
- **优先级**：P0（Phase 1）
- **实现文件**：[helltides_data.py](file:///d:/dev/zc/d4-helltide-overlay/helltides_data.py)、[tracker.py](file:///d:/dev/zc/d4-helltide-overlay/tracker.py)、[minimap.py](file:///d:/dev/zc/d4-helltide-overlay/minimap.py)、[overlay.py](file:///d:/dev/zc/d4-helltide-overlay/overlay.py)、[settings.py](file:///d:/dev/zc/d4-helltide-overlay/settings.py)、[translations.py](file:///d:/dev/zc/d4-helltide-overlay/translations.py)
- **用户价值**：从单一的“蠕虫点位”升级为完整的“地狱狂潮刷余烬/开箱导航”，在大地图与小地图同时标出高价值神秘宝箱、活体钢铁（Living Steel）宝箱、狂潮区域事件点及已知余烬/恶魔玫瑰刷新簇。
- **功能规格**：
  1. **图层分类与图例区分**（可在控制窗分别勾选开关）：
     - 地狱狂潮蠕虫（紫色圆环，已有）。
     - 神秘宝箱 / 折磨之礼（金色宝箱图标/圆环，标注所需余烬数或区域分组）。
     - 狂潮区域事件点（蓝色/黄色事件徽标，方便速刷余烬）。
     - 恶魔玫瑰 / 余烬交互点（可选低饱和度小点，默认关闭以免杂乱）。
  2. **实时激活筛选**：结合 `Helltides.com` 提供的当前活跃神秘宝箱/狂潮区域数据（或社区投票确认的高概率点位），仅在当前狂潮活跃区域渲染，并区分“已确认当前点位”与“候选点位”。
  3. **按小时轮换逻辑**：若使用静态点位库作为兜底，参考 `HelltidesStore.cs` 实现基于游戏时段（整点刷新）的宝箱组轮换高亮。
- **技术实现方案**：
  - 在 `helltides_data.py` 中解析 `Helltides.com` JS bundle / API 里除 `hellworms` 外的 `chests`、`events` 等点位数组（并做 24h 本地缓存 + 定期 API 同步）。
  - 复用 `MapTracker` 与 `MinimapTracker` 的坐标投影管线，扩展 `markers` 数据结构以携带 `marker_type`（取代目前仅靠元组长度区分蠕虫/技能/HUD 的方式）。
- **验收标准**：
  - [ ] 大地图与小地图能同时区分绘制至少 3 类狂潮标记（蠕虫、宝箱、事件），颜色/形状清晰可辨。
  - [ ] 支持在控制窗独立勾选每一类标记的开启/关闭。
  - [ ] 仅显示当前正在进行狂潮的区域点位（或提供“显示全部已知点位”选项）。

---

### F-03：世界事件点与地窖大地图标记（World Events & Cellars） ✅ 已实现

- **参考来源**：`World/WorldEventsOnMap.cs`、`World/CellarsOnMap.cs`
- **优先级**：P1（Phase 1）
- **实现文件**：[world_data.py](file:///d:/dev/zc/d4-helltide-overlay/world_data.py)、[helltides_data.py](file:///d:/dev/zc/d4-helltide-overlay/helltides_data.py)、[tracker.py](file:///d:/dev/zc/d4-helltide-overlay/tracker.py)、[overlay.py](file:///d:/dev/zc/d4-helltide-overlay/overlay.py)、[settings.py](file:///d:/dev/zc/d4-helltide-overlay/settings.py)、[translations.py](file:///d:/dev/zc/d4-helltide-overlay/translations.py)
- **用户价值**：做低语悬赏（Whispers）、刷低语古币（Obols）或赛季地窖任务时，在大地图快速定位附近世界事件刷新点与地窖入口。
- **功能规格**：
  1. 支持在大地图上切换显示「世界事件点」与「地窖入口」。
  2. **缩放阈值过滤（MaxMapZoomLevel）**：参考 Troubadour 设计，仅当大地图放大到一定比例（如 `scale >= 阈值`）时才渲染密集的世界事件与地窖图标，避免缩放到全大陆视图时图标糊成一团。
  3. 图层默认关闭，按需在控制窗开启。
- **技术实现方案**：
  - 采集并校验一份静态世界地图点位 JSON（来源于 `Helltides.com` 或社区全地图坐标，与参考地图坐标系对齐）。
  - `MapTracker` 输出当前仿射变换矩阵的缩放倍率 `scale`，在 `overlay.py` 渲染前依据阈值过滤。
- **验收标准**：
  - [ ] 大地图缩放至全图俯瞰视角时，地窖与世界事件自动隐藏；放大到区域视角时自动浮现且位置准确。
  - [ ] 小地图同步可选择性显示附近地窖/事件图标。

---

### F-04：大地图地下城威能名称与构筑高亮（Dungeon Aspect Map） ✅ 已实现

- **参考来源**：`Dungeons/DungeonAspectNameOnMap.cs`
- **优先级**：P1（Phase 2）
- **实现文件**：[aspects_data.py](file:///d:/dev/zc/d4-helltide-overlay/aspects_data.py)、[tracker.py](file:///d:/dev/zc/d4-helltide-overlay/tracker.py)、[builds.py](file:///d:/dev/zc/d4-helltide-overlay/builds.py)、[overlay.py](file:///d:/dev/zc/d4-helltide-overlay/overlay.py)、[settings.py](file:///d:/dev/zc/d4-helltide-overlay/settings.py)、[translations.py](file:///d:/dev/zc/d4-helltide-overlay/translations.py)
- **用户价值**：开荒或起小号时，无需鼠标逐个悬停大地图上的地下城图标才能知道奖励什么威能；直接在大地图上看见文字标签，并高亮“当前导入构筑需要但尚未解锁”的威能所在地下城。
- **功能规格**：
  1. **直接文字叠加**：在大地图地下城入口下方绘制简明威能名称（支持中英文，支持缩放阈值过滤）。
  2. **构筑联动高亮**：若用户已导入 D2Core / Maxroll 构筑，自动匹配构筑装备栏中所需的传奇威能；命中的地下城名称以**亮绿色/金色加框**突出显示。
  3. **仅看构筑所需（Only Interesting）**：一键过滤只显示当前构筑相关的威能地下城，彻底消除地图文字噪音。
  4. **隐藏已解锁威能（Hide Unlocked）**：因为纯外部无法读取游戏内“法典是否已解锁”，提供**交互式本地勾选记录**（在构筑清单或威能列表里勾选“已拿/已解锁”，勾选后大地图自动隐藏该地下城标签）。
- **技术实现方案**：
  - 构建静态映射表 `dungeons_aspects.json`：包含地下城 ID、名称（中/英）、世界地图坐标、所属职业、奖励威能 ID/名称。
  - 复用 `builds.py` 中 `gear_targets()` 已提取的 `legendaryPower.nid` 列表，关联到地下城威能 ID。
  - 在 `overlay.py` 的大地图 Canvas 上根据缩放等级动态调整文字字号和换行宽度。
- **验收标准**：
  - [ ] 打开世界地图放大后，可见地下城旁的清晰威能名称标签。
  - [ ] 导入构筑后，构筑所需的威能地下城自动高亮；勾选“仅看构筑所需”后隐藏其余地下城。
  - [ ] 标记某个威能为“已解锁”后，对应地下城不再提示，且状态持久化到本地 JSON。

---

### F-05：力量法典 / 玄术师面板威能名称叠加（Aspect Name Overlay） ✅ 已实现

- **参考来源**：`Aspects/AspectName.cs`
- **优先级**：P1（Phase 2）
- **实现文件**：[build_window.py](file:///d:/dev/zc/d4-helltide-overlay/build_window.py)、[aspects_data.py](file:///d:/dev/zc/d4-helltide-overlay/aspects_data.py)（提供「威能与装备核对」分页、中英法典精简搜索词一键复制到剪贴板、已解锁状态与 F-04 实时联动）
- **用户价值**：游戏内力量法典（Codex of Power）和玄术师（Occultist）刻印列表中，威能图标高度相似且默认不显示文字名称。在面板上直接为图标叠加短名称并高亮构筑所需威能，大幅减少逐个鼠标悬停寻找的时间。
- **功能规格**：
  1. 自动识别游戏当前是否打开了「力量法典」或「玄术师刻印」面板。
  2. 根据当前面板过滤/搜索结果或可见网格位置，高亮当前导入构筑所需的威能格子（边框高亮 + 简短名称提示）。
  3. 提供快捷“威能检索辅助窗”（类似现有 `rune_window.py`）：如果面板滚动导致纯视觉格子定位受限，支持输入/点击构筑所需威能，一键显示其“精确中文/英文搜索关键词”及可点击复制按钮，方便直接粘贴到游戏内法典搜索框！
- **技术实现方案**：
  - **方案结合**：
    - 视觉侧：参考 `skill_highlight.py` 检测面板标题栏/特征区域 + 网格格子定位，对可见格子的威能图标做局部特征/模板匹配后叠加标签。
    - 交互侧（高可靠兜底）：在构筑面板新增「威能清单」卡片，点击任意威能自动复制到剪贴板，切回游戏直接 `Ctrl+V` 搜索。
- **验收标准**：
  - [ ] 打开构筑详情时可查看本构筑全部所需传奇威能列表，并支持一键复制名称到剪贴板。
  - [ ] 在玄术师/法典界面打开时，支持对已识别图标或面板区域叠加构筑高亮提示。

---

### F-06：装备悬停 Tooltip 实时评分与词缀分析（Hover Item Inspector）

- **参考来源**：`TreasureHunter.cs`、`AspectHunter.cs`、`InventoryFeatures.cs`（`ItemLevel` / `NearBreakpointIcon` / `TreasureHunterFilterCount`）
- **优先级**：P1（Phase 2-3 核心亮点）
- **用户价值**：这是纯外部工具对 Troubadour「战利品过滤/背包高亮」最核心的等价替代。刷完一背包装备回城，只需鼠标快速扫过每件装备弹出 Tooltip，浮窗立即在 Tooltip 旁给出：**构筑契合度评分、命中核心词缀数、太古/装等评价、威能是否为构筑所需、是否可替代当前装备或直接分解**。
- **功能规格**：
  1. **自动触发识别**：当背包/仓库/商人界面打开，且鼠标停留在某件装备上出现 Tooltip 悬浮窗超过短阈值（如 `80~120ms`）或按下快捷键时，自动截取鼠标附近的装备提示框。
  2. **解析信息维度**：
     - **装备部位与品质**：识别太古（Greater Affix 星标数量）、暗金/先祖传奇/稀有。
     - **物品强度（Item Power）**：识别当前装等（如 `800` / `750`）并判断是否满档。
     - **词缀逐行匹配**：与当前导入的 D2Core / Maxroll 构筑该部位的**目标词缀（Target Affixes）**和**回火/淬炼目标（Tempering）**逐条比对。
     - **威能匹配**：识别底部的传奇威能/独特特效是否为构筑所需或当前已收录高Roll替换。
  3. **极简结果浮窗（HUD Badge）**：在 Tooltip 旁显示紧凑徽章，例如：
     - `[★ 3/3 毕业词缀] 推荐保留 · 需洗：暴击几率 -> 爆伤`
     - `[⚠ 0/3 匹配] 可安全分解 / 出售`
     - `[🔥 构筑核心威能]`
  4. **自定义筛选规则**：支持用户不导入构筑时，按职业/通用规则（如“移动速度 + 冷却缩减 + 主属性”）配置自定义过滤器。
- **技术实现方案**：
  - **Tooltip 框体定位**：基于暗黑4 Tooltip 特有的深色半透明底框 + 顶部品质色条（橙/暗金/紫/黄）特征，在光标左侧或右侧区域快速裁切矩形框。
  - **高性能 OCR 管线**：集成轻量本地 OCR（如 `RapidOCR` / `Windows.Media.Ocr` WinRT API——Windows 原生自带、零额外大体积模型、支持中英文、耗时 ~20-40ms！），辅以图像哈希缓存（同一件装备画面未变化时不重复 OCR）。
  - **词缀模糊匹配**：对游戏内词缀文本做正则清洗（剥离数值括号 `[12.0 - 18.0]%`），与构筑词缀字典做高容错模糊匹配。
- **验收标准**：
  - [ ] 鼠标悬停任意装备弹出 Tooltip 后 150ms 内在旁侧显示构筑匹配评分与命中词缀数。
  - [ ] 支持中文与英文游戏客户端。
  - [ ] 能准确识别太古词缀星标数（1GA/2GA/3GA）与核心传奇威能名称。
  - [ ] 鼠标移开或关闭背包后，提示徽章立即消失。

---

### F-07：已装备重复威能冲突检测与构筑装备清单对照（Duplicate Aspect & Gear Audit） ✅ 已实现

- **参考来源**：`Inventory/PaperDoll.cs`、`Affixes.cs`（`DuplicateEquippedLegendaryAffixes`）
- **优先级**：P1（Phase 2）
- **实现文件**：[builds.py](file:///d:/dev/zc/d4-helltide-overlay/builds.py)、[d2core.py](file:///d:/dev/zc/d4-helltide-overlay/d2core.py)、[build_window.py](file:///d:/dev/zc/d4-helltide-overlay/build_window.py)、[overlay.py](file:///d:/dev/zc/d4-helltide-overlay/overlay.py)（全槽位装备与威能对照表、导入构筑与手动「自查身上冲突」双重检测、游戏画面顶部红色重复威能冲突警告横幅）
- **用户价值**：暗黑4中穿戴两件相同传奇威能的装备时，较低数值（或其中一件）会失效（游戏内虽有灰字提示但极易忽略）。同时玩家需要直观对比自己身上 10~12 个部位是否已齐备构筑所需的暗金/威能/符文组合。
- **功能规格**：
  1. **构筑装备核对面板**：在 `build_window.py` 扩展或新增「装备与威能对照」视图，清晰展示当前构筑每个槽位（头/胸/手/腿/鞋/项链/双戒/武器）的目标暗金或目标威能、目标词缀、镶嵌符文之语。
  2. **装备槽位状态追踪**：支持“一键/悬停校验身上装备”（配合 `F-06` 扫描人物面板 PaperDoll 的各个装备槽），自动记录当前已装备的威能列表。
  3. **重复威能红字告警**：当检测到已装备槽位中出现两个相同威能（或与构筑槽位冲突）时，在人物面板对应装备格旁以**红色高亮框 + 警告文本**提示「威能重复！」。
- **技术实现方案**：
  - 复用 `builds.py` 解析 D2Core / Maxroll `items` 结构，提取每个槽位的传奇威能、暗金名、词缀优先级、宝石/符文之语。
  - 结合 `F-06` 的 Tooltip OCR 与人物面板（Paper Doll）固定槽位区域检测，缓存每个槽位最近一次扫描到的威能，当出现重名威能时通过透明浮窗在左右两侧装备槽叠加红色告警标识。
- **验收标准**：
  - [ ] 构筑面板完整展示全槽位装备目标、威能与符文搭配。
  - [ ] 检测到身上两个槽位装备了同一威能时，在人物界面对应槽位显示醒目红色警告。

---

### F-08：高价值掉落提示与屏幕内掉落高亮（Loot Drop Alert）

- **参考来源**：`Loot/TreasureHunter.cs`（`OnDrop` / `OnGround`）、`Aspects/AspectHunter.cs`（`OnGround`）
- **优先级**：P1（Phase 3）
- **用户价值**：刷怪/打 Boss 满地掉装备时，快速发现屏幕内掉落的**神话暗金（紫装）、多太古装备、关注的高级符文、特定钥匙/罗盘**，避免漏捡或逐个查看。
- **功能规格**：
  1. **屏幕掉落标签识别**：监测游戏地面可见的掉落物品文字标签颜色与文本特征（如神话暗金紫光、暗金橙光、传奇符文铭文等）。
  2. **命中关注列表提醒**：
     - 联动 `rune_window.py` 的**已关注符文列表**（`watched-runes.json`），当屏幕内出现关注符文名称时，在标签旁画高亮方框，并支持**可选提示音/控制窗状态提醒**。
     - 对神话暗金（Mythic Unique）或带星标（`★` / `★★` / `★★★`）掉落标签自动高亮描边。
  3. 仅在非菜单战斗画面运行，且可设置采样频率（如每 200ms 扫描一次彩色标签区域）以保证极低 CPU 占用。
- **技术实现方案**：
  - 颜色掩码过滤：先用 OpenCV HSV/BGR 阈值在画面中提取极小面积的紫色（神话暗金）、暗金/橙色、符文特有颜色的窄矩形文字条区域（避开中心人物技能特效与四周 UI）。
  - 仅对候选文字条做快速 OCR 或符号检测（太古星标、关注符文名），大幅缩小计算量。
- **验收标准**：
  - [ ] 屏幕内掉落被用户勾选关注的符文或带太古星标的装备标签时，1 秒内在其标签旁绘出高亮提示框（可选音效）。
  - [ ] 日常战斗跑图时 CPU 占用增量可控（单帧检测开销 < 10ms 或异步降频采样），无明显虚警闪烁。

---

### F-09：背包与仓库网格视觉辅助（Bag & Stash Grid Helper）

- **参考来源**：`Inventory/PlayerBackpack.cs`、`Inventory/PlayerStash.cs`、`Inventory/Painters/*`
- **优先级**：P2（Phase 3）
- **用户价值**：在打开背包或储藏箱时，对特殊物品（关注符文、秘境/罗盘钥匙、太古标记、已扫描评估过的垃圾装备）在对应格子上给出视觉标记（高亮框或半透明置灰遮罩），方便批量标记垃圾与快速清理仓库。
- **功能规格**：
  1. **网格状态记忆（Session Scan Cache）**：配合 `F-06` 悬停扫描，记录当前打开的背包/仓库中每一个格子 `(tab, row, col)` 最近一次被悬停评估的结果：
     - 命中构筑目标 -> 格子左上角画绿色/金色小角标（显示命中数如 `3/3`）。
     - 评估为无用（`0/3` 且非关注威能）-> 在该格子上叠加一层半透明黑色「置灰（Grey Out）」遮罩，实现类似 Troubadour `InventoryGreyOut` 的“一眼看出哪些可直接全部分解”的效果！
  2. **无需悬停的图标识别**：对「镶嵌物/符文页」与「消耗品/罗盘页」，通过格子图标模板匹配直接识别关注符文（联动 `watched-runes.json`）与药剂/门票类型，直接打上高亮框。
  3. 背包翻页、关闭或拾取新物品导致格子像素变化时，自动失效该格子的遮罩缓存，避免错位误导。
- **技术实现方案**：
  - 借鉴 `paragon_highlight.py` 的 `same_view` 思路：切分背包（3×11 格）与仓库（5×10 格）固定比例区域，对每个格子计算小型像素指纹（如 8×8 缩略图哈希）。
  - 仅当格子图像指纹未变时维持其「保留/置灰」覆盖层；一旦物品移动、卖出或分解导致格子指纹改变，立即清除该格遮罩。
- **验收标准**：
  - [ ] 鼠标快速划过一排装备后，未达标装备格自动变灰，达标装备格保留亮色并显示匹配角标。
  - [ ] 移动、分解或换页导致格子内容变化时，旧遮罩在 100ms 内自动清除，绝不误灰其他物品。
  - [ ] 在符文背包页，已关注的符文格子自动亮框标出。

---

### F-10：收藏品、药剂与外观图鉴及关注系统（Reference & Watchlists）

- **参考来源**：`Loot/Elixirs.cs`、`Loot/MountCosmetics.cs`（并整合本地 `rune_window.py`）
- **优先级**：P2（Phase 3-4）
- **用户价值**：将本地已有的「符文图鉴（`rune_window.py`）」扩展为统一的离线百科与关注中心，支持检索当前版本符文组合、药剂/薰香效果、重要暗金/坐骑外观，并将关注清单同步联动到 `F-06`/`F-08`/`F-09` 的高亮规则中。
- **功能规格**：
  1. **多标签图鉴窗口**：
     - 标签 1：符文之语图鉴（仪式 / 祈告，已有 `runes.py`，补全关注联动与常用双符文推荐组合）。
     - 标签 2：药剂与薰香图鉴（按属性/用途筛选，支持关注特定冲层药剂）。
     - 标签 3：高价值暗金 & 坐骑/外观关注列表（防误拆、掉落提醒）。
  2. **关注同步**：在图鉴里点击「关注」后，自动写入对应本地 JSON，并在游戏内悬停或掉落识别时自动高亮提示。
- **技术实现方案**：
  - 基于现有的 `rune_window.py` 重构为多 Tab `ttk.Notebook` 窗口，数据以静态 Python/JSON 字典内置并随版本更新。
- **验收标准**：
  - [ ] 控制窗点击「图鉴与关注」可打开多标签查询窗，支持中英文搜索与分类过滤。
  - [ ] 关注任意符文或药剂后，保存并在重启后保留；与 `F-08` / `F-09` 联动生效。

---

### F-11：商人商品快速排查（Vendor Inspector）

- **参考来源**：`Inventory/Vendors.cs`
- **优先级**：P2（Phase 4）
- **用户价值**：逛铁匠/珠宝匠/古币赌博商人时，快速识别列表中是否有符合构筑词缀的高装等散件或关注威能。
- **功能规格**：
  1. 识别游戏内左侧商人垂直商品列表区域打开状态。
  2. 支持 `F-06` 悬停 Tooltip 自动在商人列表旁累加显示当前刷新出过的“命中构筑商品”清单，避免看过即忘。
- **技术实现方案**：
  - 复用 `F-06` 的 Tooltip OCR 结果与商人面板区域检测，维护一个临时当前商店会话列表（关闭商人窗口即清空）。
- **验收标准**：
  - [ ] 在商人界面浏览装备时，所有符合规则的装备会在列表旁记录并汇总提示。

---

### F-12：可插拔赛季地图标记层（Seasonal Map Layer）

- **参考来源**：`Seasons/S01OfTheMalignant.cs`
- **优先级**：P2（Phase 4）
- **用户价值**：暗黑4每个赛季都有专属野外机制（如赛季 Boss 召唤祭坛、赛季区域高密度宝箱/首领刷新点、军械库/罗盘入口等）。建立统一的可配置点位层，方便随新赛季快速上线点位数据，而无需修改核心代码。
- **功能规格**：
  1. 定义标准点位包 JSON Schema（支持版本、区域、坐标、图标类型、中英文标签、是否随时间轮换）。
  2. 支持从公开数据源拉取或读取本地扩展包 JSON，在控制窗以“当前赛季辅助”独立开关展示。
- **技术实现方案**：
  - 将 `helltides_data.py` 中的点位加载抽象为通用的 `MapMarkerLayer`，后续赛季仅需更新静态/远端 JSON 配置即可在大地图与小地图渲染。
- **验收标准**：
  - [ ] 新增任意符合 Schema 的测试点位 JSON 文件即可在大/小地图正确投影并受控制窗开关控制，无需改动渲染引擎代码。

---

## 6. 分阶段开发路线图（Roadmap）

为了保证每个阶段都有明确、可独立交付的用户价值，建议按以下四个 Phase 依次推进：

```mermaid
flowchart LR
    P0["前置修复<br/>修复控制窗按钮重叠<br/>统一配置持久化"] --> P1["Phase 1: 地图与世界事件<br/>F-01 事件倒计时条<br/>F-02 狂潮宝箱/事件点<br/>F-03 世界事件与地窖"]
    P1 --> P2["Phase 2: 构筑与法典增强<br/>F-04 地下城威能地图<br/>F-05 法典/玄术师辅助<br/>F-07 构筑清单与重复威能告警"]
    P2 --> P3["Phase 3: 装备与战利品视觉识别<br/>F-06 悬停Tooltip实时OCR评分<br/>F-08 地面掉落高亮<br/>F-09 背包/仓库网格置灰与角标<br/>F-10 图鉴关注联动"]
    P3 --> P4["Phase 4: 生态与打磨<br/>F-11 商人排查<br/>F-12 赛季点位扩展层<br/>全局热键与样式自定义"]
```

### 各阶段里程碑与工作重点

1. **前置清理（Pre-work，1 天）**
   - 解决 `overlay.py` 中 `hud_toggle` 与 `rune_button` 的网格位置冲突（`row=1, column=0`）。
   - 抽离 `settings.py` 配置持久化模块与通用 `markers` 类型结构，梳理控制窗分类排版。
2. **Phase 1：地图与事件辅助（对应 `F-01`, `F-02`, `F-03`）**
   - **目标**：完全复用现有 `MapTracker`、`MinimapTracker` 和 `Helltides.com` 管线，零 OCR 依赖，最快速度落地最高频刚需功能（小地图事件倒计时 + 狂潮神秘宝箱/事件 + 世界地窖）。
3. **Phase 2：构筑与威能闭环（对应 `F-04`, `F-05`, `F-07`）**
   - **目标**：打通从“导入构筑 -> 大地图找威能地下城 -> 法典/玄术师找威能 -> 检查身上重复威能”的完整构筑成型闭环。
4. **Phase 3：战利品与背包视觉智能（对应 `F-06`, `F-08`, `F-09`, `F-10`）**
   - **目标**：引入 Windows 原生 OCR / 轻量 OCR 与格子像素指纹技术，攻克“刷装后如何不靠记忆筛选装备、快速分解、不错过关注符文与太古”的痛点。
5. **Phase 4：商店、赛季扩展与体验完善（对应 `F-11`, `F-12`）**
   - **目标**：补齐商人会话辅助、可插拔赛季点位 JSON Schema、全局热键与颜色/字号自定义。

---

## 7. 风险与应对策略

| 风险点 | 影响 | 应对策略 |
| --- | --- | --- |
| 游戏版本更新导致 UI 比例或词缀文案微调 | `hud_readout`、Tooltip OCR、面板定位失效 | 所有坐标采用基于分辨率高度的相对比例；词缀匹配使用正则归一化 + 模糊相似度；OCR 仅在必要区域触发 |
| 游戏内不同语言客户端（简中/繁中/英文）词缀差异 | 构筑匹配率下降 | 维护简中/英文词缀同义映射词库（可从 D2Core 与 Maxroll 本地化数据自动提取） |
| 高频截屏与 OCR 导致 CPU 占用飙升或游戏掉帧 | 影响玩家战斗手感 | 严格遵循降频 + 脏矩形/像素指纹缓存（内容不变不重算）+ 独立后台线程池异步推理 |
| 第三方网站（Helltides.com / D2Core / Maxroll）接口变动 | 在线数据拉取失败 | 本地 24 小时缓存兜底 + 周期计算算法兜底（如狂潮整点周期）+ 详细 `overlay.log` 报错降级 |
