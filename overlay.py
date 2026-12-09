"""Windows desktop overlay for Helltides.com Hellwyrm spawn locations."""
import argparse
from contextlib import closing
import ctypes as ct
from ctypes import wintypes as wt
import logging
import math
import os
from pathlib import Path
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk
import webbrowser

import cv2
import mss
import numpy as np

from helltides_data import CACHE, load_maps, read_image
from minimap import MinimapTracker, minimap_bounds, terrain_patch
from tracker import MapTracker
from translations import COPYRIGHT, REPOSITORY, TEXT

VERSION = "0.3.1"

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


def world_marker_radius(locks):
    # Use the median scale so adjacent regions keep the same marker size.
    scale = float(np.median([lock.matrix[0, 0] for lock in locks.values()]))
    radius = 8 + 1.4 * math.log2(scale / .35)
    return round(max(6, min(12, radius)) * 4) / 4


def work(publish, stopping):
    publish(None, None, [], "loading")
    maps = load_maps()
    count = sum(len(markers) for _, _, markers in maps)
    tracker = MapTracker(maps)
    previous_window = previous_bounds = None
    game = world_visible = False
    with closing(MinimapTracker(maps)) as minimap, mss.MSS() as capture:
        while not stopping.is_set():
            started = time.monotonic()
            window = foreground()
            changed_window = window != previous_window
            if changed_window:
                game = is_game(window)
                previous_window = window
            bounds = client_bounds(window) if game else None
            if changed_window or bounds != previous_bounds:
                tracker.reset()
                minimap.reset()
                world_visible = False
                previous_bounds = bounds
            if not bounds:
                publish(None, None, [], "waiting", count)
                stopping.wait(.15)
                continue
            left, top, width, height = bounds
            shot = capture.grab(dict(left=left, top=top, width=width, height=height))
            full = cv2.cvtColor(np.asarray(shot), cv2.COLOR_BGRA2GRAY)
            gray = full
            factor = min(1, 1152 / width, 850 / height)
            if factor < 1:
                gray = cv2.resize(gray, (round(width * factor), round(height * factor)),
                                  interpolation=cv2.INTER_AREA)
            points = tracker.update(gray)
            if tracker.locks:
                if not world_visible:
                    minimap.reset()
                status = "world"
                sx, sy = width / gray.shape[1], height / gray.shape[0]
                radius = world_marker_radius(tracker.locks)
                markers = [(x * sx, y * sy, radius) for x, y in points
                           if radius < x * sx < width - radius and height * .13 < y * sy < height * .94]
            else:
                x0, y0, x1, y1 = minimap_bounds(width, height)
                crop = full[y0:y1, x0:x1]
                match = minimap.locate(crop)
                status = "mini" if match else "searching"
                radius = min(8, max(4, round(height / 240)))
                markers = [(x0 + x, y0 + y, radius) for x, y in minimap.project(crop, match)] if match else []
            world_visible = bool(tracker.locks)
            publish(window, bounds, markers, status, count, len(markers))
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
        for x, y, radius in markers:
            inner = radius - 1
            self.canvas.create_oval(x-radius, y-radius, x+radius, y+radius,
                                    outline="#220b26", width=4, tags="worm")
            self.canvas.create_oval(x-inner, y-inner, x+inner, y+inner,
                                    outline="#ef76ff", width=2, tags="worm")
            self.canvas.create_oval(x-2, y-2, x+2, y+2, fill="#fff4ff", outline="", tags="worm")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", type=Path, help="Check map recognition against a saved screenshot")
    parser.add_argument("--probe-minimap", type=Path, help="Check minimap recognition on a game screenshot")
    args = parser.parse_args()
    cv2.setNumThreads(min(4, os.cpu_count() or 1))
    CACHE.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=CACHE / "overlay.log", encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if args.probe_minimap:
        full = read_image(args.probe_minimap)
        x0, y0, x1, y1 = minimap_bounds(full.shape[1], full.shape[0])
        crop = full[y0:y1, x0:x1]
        with closing(MinimapTracker(load_maps())) as minimap:
            match = minimap.search(terrain_patch(crop)[0])
            print(match, minimap.project(crop, match) if match else [])
        return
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
    root.resizable(False, False)
    preference = CACHE / "language.txt"
    try:
        saved = preference.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        saved = ""
    language = tk.StringVar(value=saved if saved in TEXT else "简体中文")
    row = ttk.Frame(root, padding=(14, 12, 14, 0))
    row.pack()
    language_label = ttk.Label(row)
    language_label.pack(side="left", padx=(0, 8))
    selector = ttk.Combobox(row, textvariable=language, values=tuple(TEXT), state="readonly", width=12)
    selector.pack(side="left")
    status = tk.StringVar()
    tk.Label(root, textvariable=status, width=52, wraplength=380, padx=14, pady=14).pack()
    hint = tk.Label(root, wraplength=380, padx=14)
    hint.pack()
    free = ttk.Label(root)
    free.pack(pady=(12, 0))
    version_label = ttk.Label(root)
    version_label.pack()
    ttk.Label(root, text=COPYRIGHT).pack()
    ttk.Button(root, text=REPOSITORY, command=lambda: webbrowser.open(REPOSITORY)).pack(pady=(6, 0))
    exit_button = ttk.Button(root, command=root.destroy)
    exit_button.pack(pady=14)
    overlay = Overlay(root)
    stopping = threading.Event()
    updates = queue.Queue(maxsize=1)
    message = (None, None, [], "starting")

    def refresh_language():
        strings = TEXT[language.get()]
        root.title(strings["title"])
        language_label.configure(text=strings["language"])
        hint.configure(text=strings["hint"])
        free.configure(text=strings["free"])
        version_label.configure(text=strings["version"].format(VERSION))
        exit_button.configure(text=strings["exit"])
        key, *values = message[3:]
        status.set(strings[key].format(*values))

    def select_language(_event):
        refresh_language()
        try:
            preference.write_text(language.get(), encoding="utf-8")
        except OSError:
            logging.warning("Could not save language preference", exc_info=True)

    selector.bind("<<ComboboxSelected>>", select_language)
    refresh_language()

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
            publish(None, None, [], "failed", CACHE / "overlay.log")

    def poll():
        nonlocal message
        try:
            message = updates.get_nowait()
        except queue.Empty:
            pass
        game, bounds, markers, key, *values = message
        if game != foreground():
            bounds, markers = None, []
        if overlay.bounds != bounds or markers != poll.markers or overlay.visible != bool(markers):
            overlay.render(bounds, markers)
            poll.markers = markers
        status.set(TEXT[language.get()][key].format(*values))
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
