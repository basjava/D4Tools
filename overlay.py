"""Windows desktop overlay for Helltides.com Hellwyrm spawn locations."""
import argparse
import ctypes as ct
from ctypes import wintypes as wt
import logging
import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk

import cv2
import mss
import numpy as np

from helltides_data import CACHE, load_maps, read_image
from tracker import MapTracker

USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)


def bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype, function.argtypes = result, arguments
    return function


foreground = bind(USER32, "GetForegroundWindow", wt.HWND)
get_ancestor = bind(USER32, "GetAncestor", wt.HWND, wt.HWND, wt.UINT)
window_pid = bind(USER32, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ct.POINTER(wt.DWORD))
client_rect = bind(USER32, "GetClientRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
client_screen = bind(USER32, "ClientToScreen", wt.BOOL, wt.HWND, ct.POINTER(wt.POINT))
open_process = bind(KERNEL32, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
close_handle = bind(KERNEL32, "CloseHandle", wt.BOOL, wt.HANDLE)
process_path = bind(KERNEL32, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD,
                    wt.LPWSTR, ct.POINTER(wt.DWORD))
get_style = bind(USER32, "GetWindowLongW", wt.LONG, wt.HWND, ct.c_int)
set_style = bind(USER32, "SetWindowLongW", wt.LONG, wt.HWND, ct.c_int, wt.LONG)
set_pos = bind(USER32, "SetWindowPos", wt.BOOL, wt.HWND, wt.HWND,
               ct.c_int, ct.c_int, ct.c_int, ct.c_int, wt.UINT)
affinity = bind(USER32, "SetWindowDisplayAffinity", wt.BOOL, wt.HWND, wt.DWORD)
set_dpi = bind(USER32, "SetProcessDpiAwarenessContext", wt.BOOL, wt.HANDLE)
show_window = bind(USER32, "ShowWindow", wt.BOOL, wt.HWND, ct.c_int)


def is_game(window):
    if not window:
        return False
    pid = wt.DWORD()
    window_pid(window, ct.byref(pid))
    process = open_process(0x1000, False, pid.value)
    if not process:
        return False
    try:
        buffer = ct.create_unicode_buffer(32768)
        length = wt.DWORD(len(buffer))
        return bool(process_path(process, 0, buffer, ct.byref(length))
                    and Path(buffer.value).name.casefold() == "diablo iv.exe")
    finally:
        close_handle(process)


def client_bounds(window):
    rect, origin = wt.RECT(), wt.POINT()
    if not client_rect(window, ct.byref(rect)) or not client_screen(window, ct.byref(origin)):
        return None
    if rect.right < 640 or rect.bottom < 360:
        return None
    return origin.x, origin.y, rect.right, rect.bottom


def work(publish, stopping):
    publish(None, None, [], "正在读取 Helltides.com 地图与坐标…")
    maps = load_maps()
    count = sum(len(markers) for _, _, markers in maps)
    tracker = MapTracker(maps)
    previous_window = previous_bounds = None
    game = False
    with mss.MSS() as capture:
        while not stopping.is_set():
            started = time.monotonic()
            window = foreground()
            if window != previous_window:
                game = is_game(window)
                tracker.reset()
                previous_window = window
            bounds = client_bounds(window) if game else None
            if bounds != previous_bounds:
                tracker.reset()
                previous_bounds = bounds
            if not bounds:
                publish(None, None, [], f"已载入 {count} 个生成点 · 等待游戏位于前台")
                stopping.wait(.15)
                continue
            left, top, width, height = bounds
            shot = capture.grab(dict(left=left, top=top, width=width, height=height))
            gray = cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2GRAY)
            factor = min(1, 1152 / width, 850 / height)
            if factor < 1:
                gray = cv2.resize(gray, (round(width * factor), round(height * factor)),
                                  interpolation=cv2.INTER_AREA)
            points = tracker.update(gray)
            status = "大地图已定位" if tracker.locks else "等待大地图或可识别的地图地形"
            sx, sy = width / gray.shape[1], height / gray.shape[0]
            markers = [(x * sx, y * sy) for x, y in points
                       if 8 < x * sx < width - 8 and height * .13 < y * sy < height * .94]
            publish(window, bounds, markers, f"{status} · 已载入 {count} 个生成点 · 当前显示 {len(markers)} 个")
            stopping.wait(max(0, .045 - (time.monotonic() - started)))


class Overlay:
    KEY = "#000001"

    def __init__(self, root):
        self.window = tk.Toplevel(root, bg=self.KEY)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-transparentcolor", self.KEY)
        self.canvas = tk.Canvas(self.window, bg=self.KEY, bd=0, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.window.update_idletasks()
        self.handle = get_ancestor(self.window.winfo_id(), 2)
        # WS_EX_TRANSPARENT, WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW.
        set_style(self.handle, -20, get_style(self.handle, -20) | 0x080800A0)
        self.bounds = None
        self.visible = False

    def render(self, bounds, markers):
        if not bounds or not markers:
            if self.visible:
                show_window(self.handle, 0)
                self.visible = False
            return
        if bounds != self.bounds or not self.visible:
            if not self.window.winfo_ismapped():
                self.window.deiconify()
            set_pos(self.handle, -1, *bounds, 0x0010 | 0x0040)
            if not affinity(self.handle, 0x11):
                logging.debug("Windows screen capture exclusion unavailable")
            self.bounds = bounds
            self.visible = True
        self.canvas.delete("worm")
        for x, y in markers:
            self.canvas.create_oval(x-8, y-8, x+8, y+8, outline="#220b26", width=4, tags="worm")
            self.canvas.create_oval(x-7, y-7, x+7, y+7, outline="#ef76ff", width=2, tags="worm")
            self.canvas.create_oval(x-2, y-2, x+2, y+2, fill="#fff4ff", outline="", tags="worm")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", type=Path, help="Check map recognition against a saved screenshot")
    args = parser.parse_args()
    cv2.setNumThreads(min(4, os.cpu_count() or 1))
    CACHE.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=CACHE / "overlay.log", encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if args.probe:
        tracker = MapTracker(load_maps())
        gray = read_image(args.probe)
        factor = min(1, 1152 / gray.shape[1], 850 / gray.shape[0])
        if factor < 1:
            gray = cv2.resize(gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
        locks = tracker.find(gray, time.monotonic())
        print({name: len(lock.screen) for name, lock in locks.items()})
        return

    set_dpi(-4)
    root = tk.Tk()
    root.title("暗黑4 · 地狱狂潮蠕虫")
    root.resizable(False, False)
    status = tk.StringVar(value="正在启动…")
    tk.Label(root, textvariable=status, width=52, wraplength=380, padx=14, pady=14).pack()
    tk.Label(root, text="切回暗黑4并打开世界地图。紫色圆环表示蠕虫生成点。", padx=14).pack()
    tk.Button(root, text="退出浮窗", command=root.destroy, padx=10).pack(pady=14)
    overlay = Overlay(root)
    stopping = threading.Event()
    updates = queue.Queue(maxsize=1)
    message = (None, None, [], "正在启动…")

    def publish(*result):
        try:
            updates.get_nowait()
        except queue.Empty:
            pass
        updates.put_nowait(result)

    def run():
        try:
            work(publish, stopping)
        except Exception:
            logging.exception("Overlay stopped")
            publish(None, None, [], f"浮窗停止。错误详情见 {CACHE / 'overlay.log'}")

    def poll():
        nonlocal message
        try:
            message = updates.get_nowait()
        except queue.Empty:
            pass
        game, bounds, markers, info = message
        if game != foreground():
            bounds, markers = None, []
        if overlay.bounds != bounds or markers != poll.markers or overlay.visible != bool(markers):
            overlay.render(bounds, markers)
            poll.markers = markers
        status.set(info)
        root.after(30, poll)

    poll.markers = []
    threading.Thread(target=run, daemon=True).start()
    root.after(30, poll)
    try:
        root.mainloop()
    finally:
        stopping.set()


if __name__ == "__main__":
    main()
