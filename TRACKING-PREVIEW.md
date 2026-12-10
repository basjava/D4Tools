# D4Tools 跟随优化预览

基于 D4Tools 的 `bd6e97f`。保留现有外部浮窗、截图方式和小地图追踪，不读取游戏内存，不注入。

- 大地图：SIFT 搜索移到后台，光流仍负责连续跟随；搜索结果必须重新对齐当前画面，切换场景时丢弃旧结果。
- 技能树：先定位画布，锁定后追踪图标边缘并用同一个平移、缩放变换更新所有高亮。丢失可靠画面特征后隐藏标记并重新定位。
- Tk：更频繁地取最新结果，不累计中间帧。

## Windows 试跑

在解压后的目录打开 PowerShell，需要 Windows x64 和 Python 3.12（含 Tk）：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe overlay.py
```

使用相同分辨率和窗口模式对照旧版：大地图和技能树分别快速拖动、反向、连续缩放，再停手观察标记位置。关闭技能树、切回大地图和小地图各检查一次。如果录屏同时能看到游戏画面和浮窗，用同一组锚点逐帧对比移动起始及停手时的偏差。没有在 Windows 游戏内验证，也未构建 EXE。

## 回归测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```
