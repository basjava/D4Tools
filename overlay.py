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

from build_window import create_build_panel
from helltides_data import CACHE, load_maps, read_image
from hud_readout import read_hud
from minimap import MinimapTracker, minimap_bounds, terrain_patch
from skill_highlight import SkillTracking, skill_tab_active, target_markers
from paragon_highlight import ParagonTracking, paragon_tab_active
from tracker import MapTracker
from translations import COPYRIGHT, REPOSITORY, TEXT

VERSION = "0.4.0-preview"
FRAME_INTERVAL = 1 / 60

USER32 = ct.WinDLL("user32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)
WINMM = ct.WinDLL("winmm")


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
begin_timer_period = bind(WINMM, "timeBeginPeriod", wt.UINT, wt.UINT)
end_timer_period = bind(WINMM, "timeEndPeriod", wt.UINT, wt.UINT)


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


def work(publish, stopping, selected_build, worms_enabled, hud_enabled):
    publish(None, None, [], "loading")
    maps = load_maps()
    count = sum(len(markers) for _, _, markers in maps)
    tracker = MapTracker(maps)
    previous_window = previous_bounds = None
    game = world_visible = False
    last_build = None
    skill_tracking = SkillTracking()
    build_sidebar = False
    last_skill_tab = float("-inf")
    paragon_layout = None
    tracking_worms = False
    with (closing(skill_tracking), closing(MinimapTracker(maps)) as minimap,
          closing(ParagonTracking()) as paragon_tracking, mss.MSS() as capture):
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
                skill_tracking.reset()
                last_skill_tab = float("-inf")
                paragon_tracking.reset()
                previous_bounds = bounds
            enabled = worms_enabled.is_set()
            if enabled != tracking_worms:
                tracker.reset()
                minimap.reset()
                world_visible = False
                tracking_worms = enabled
            build = selected_build()
            if not enabled and not build and not hud_enabled.is_set():
                publish(None, None, [], "worms_disabled")
                stopping.wait(.15)
                continue
            if not bounds:
                publish(None, None, [], "waiting", count)
                stopping.wait(.15)
                continue
            left, top, width, height = bounds
            shot = capture.grab(dict(left=left, top=top, width=width, height=height))
            pixels = np.asarray(shot)
            full = cv2.cvtColor(pixels, cv2.COLOR_BGRA2GRAY)
            if build is not last_build:
                skill_tracking.reset()
                last_skill_tab = float("-inf")
                paragon_tracking.reset()
                last_build = build
            nodes, ranks, boards = build if build else ((), {}, ())
            paragon_side = bool(boards and paragon_tab_active(pixels, sidebar=True))
            paragon_open = paragon_side or bool(boards and paragon_tab_active(pixels))
            if paragon_open:
                if paragon_layout != paragon_side:
                    skill_tracking.reset()
                    last_skill_tab = float("-inf")
                    paragon_tracking.reset()
                paragon_layout = paragon_side
                board_view = cv2.resize(full, (640, round(height / width * 640)),
                                        interpolation=cv2.INTER_AREA)
                sx, sy = width / board_view.shape[1], height / board_view.shape[0]
                markers = [(x*sx, y*sy, radius*min(sx, sy), "paragon")
                           for x, y, radius in paragon_tracking.update(board_view, boards, started, paragon_side)]
                publish(window, bounds, markers, "paragon_targets", len(markers))
                stopping.wait(max(0, FRAME_INTERVAL - (time.monotonic() - started)))
                continue
            if paragon_layout is not None:
                paragon_tracking.reset()
                paragon_layout = None
            sidebar = bool(ranks and skill_tab_active(pixels, sidebar=True))
            skill_open = bool(ranks and (sidebar or skill_tab_active(pixels, sidebar=False)))
            if skill_open:
                last_skill_tab = started
            elif ranks and started - last_skill_tab < .25 and skill_tracking.transform:
                skill_open, sidebar = True, build_sidebar
            if not skill_open or sidebar != build_sidebar:
                skill_tracking.reset()
            build_sidebar = sidebar
            if skill_open:
                tree = cv2.resize(full, (1280, round(height / width * 1280)), interpolation=cv2.INTER_AREA)
                build_transform = skill_tracking.update(tree, nodes, sidebar, started)
                if build_transform:
                    markers = target_markers(tree, nodes, ranks, build_transform,
                                             width/tree.shape[1], height/tree.shape[0], sidebar)
                    publish(window, bounds, markers, "skill_targets", len(markers))
                else:
                    publish(window, bounds, [], "skill_targets", 0)
                stopping.wait(max(0, FRAME_INTERVAL - (time.monotonic() - started)))
                continue
            if not enabled:
                markers = read_hud(pixels) if hud_enabled.is_set() else []
                publish(window, bounds, markers, "worms_disabled")
                stopping.wait(max(0, FRAME_INTERVAL - (time.monotonic() - started)))
                continue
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
            map_count = len(markers)
            if not world_visible and hud_enabled.is_set():
                markers.extend(read_hud(pixels))
            publish(window, bounds, markers, status, count, map_count)
            stopping.wait(max(0, FRAME_INTERVAL - (time.monotonic() - started)))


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
        for x, y, radius, *rank in markers:
            if rank:
                if isinstance(rank[0], tuple):
                    kind, value = rank[0]
                    color = {"life": "#ffb0aa", "resource": "#d2eaff", "experience": "#ffe3a3"}[kind]
                    if kind == "experience":
                        length = radius * 5
                        bar_y = y - radius - 4
                        self.canvas.create_rectangle(x-length, bar_y-3, x+length, bar_y+3,
                                                     fill="#251d1b", outline="#8e7862", tags="worm")
                        if value:
                            self.canvas.create_rectangle(x-length+1, bar_y-2,
                                                         x-length+1+(2*length-2)*value/100, bar_y+2,
                                                         fill="#eac079", outline="", tags="worm")
                    text = f"≈{value}%" if kind != "experience" else f"XP ≈{value}%"
                    font = ("Segoe UI", -radius, "bold")
                    self.canvas.create_text(x+1, y+2, text=text, fill="#151013", font=font, tags="worm")
                    self.canvas.create_text(x, y, text=text, fill=color, font=font, tags="worm")
                    continue
                if rank[0] == "paragon":
                    self.canvas.create_rectangle(x-radius, y-radius, x+radius, y+radius,
                                                 outline="#65e5ff", width=3, tags="worm")
                    continue
                self.canvas.create_rectangle(x-radius, y-radius, x+radius, y+radius,
                                             outline="#ffca65", width=3, tags="worm")
                self.canvas.create_text(x+radius+5, y-radius, anchor="w",
                                        text=str(rank[0]), fill="#ffca65",
                                        font=("Segoe UI", 12, "bold"), tags="worm")
                continue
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
    preference = CACHE / "language.txt"
    try:
        saved = preference.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        saved = ""
    language = tk.StringVar(value=saved if saved in TEXT else "简体中文")
    main_panel = ttk.Frame(root, padding=(0, 0, 0, 4))
    main_panel.pack(side="left", fill="both", expand=True)
    footer = ttk.Frame(main_panel, padding=(12, 10))
    footer.pack(side="bottom", fill="x")
    row = ttk.Frame(main_panel, padding=(14, 12, 14, 0))
    row.pack()
    language_label = ttk.Label(row)
    language_label.pack(side="left", padx=(0, 8))
    selector = ttk.Combobox(row, textvariable=language, values=tuple(TEXT), state="readonly", width=12)
    selector.pack(side="left")
    status = tk.StringVar()
    tk.Label(main_panel, textvariable=status, width=52, wraplength=380, padx=14, pady=14).pack()
    hint = tk.Label(footer, wraplength=380, padx=14, justify="center")
    hint.pack()
    free = ttk.Label(footer)
    free.pack(pady=(6, 0))
    version_label = ttk.Label(footer)
    version_label.pack()
    ttk.Label(footer, text=COPYRIGHT).pack()
    ttk.Button(footer, text=REPOSITORY, command=lambda: webbrowser.open(REPOSITORY)).pack(pady=(6, 0))
    active_build = None

    def select_build(build):
        nonlocal active_build
        active_build = build

    features = ttk.LabelFrame(main_panel, padding=8)
    features.pack(fill="x", padx=14, pady=(12, 0))
    features.columnconfigure((0, 1), weight=1, uniform="feature")
    worms_enabled = threading.Event()
    worms_enabled.set()
    worms_checked = tk.BooleanVar(value=True)
    def toggle_worms():
        if worms_checked.get():
            worms_enabled.set()
        else:
            worms_enabled.clear()

    worms = ttk.Checkbutton(features, variable=worms_checked, command=toggle_worms)
    worms.grid(row=0, column=0, padx=6, pady=4)
    hud_enabled = threading.Event()
    hud_enabled.set()
    hud_checked = tk.BooleanVar(value=True)
    hud_toggle = ttk.Checkbutton(
        features, variable=hud_checked,
        command=lambda: hud_enabled.set() if hud_checked.get() else hud_enabled.clear(),
    )
    hud_toggle.grid(row=1, column=0, padx=6, pady=4)
    build_panel = create_build_panel(root, language, select_build, CACHE / "build-history.json")

    def toggle_build_panel():
        if build_panel.winfo_manager():
            build_panel.pack_forget()
            main_panel.pack_configure(fill="both", expand=True)
        else:
            main_panel.pack_configure(fill="y", expand=False)
            build_panel.pack(side="right", fill="both", expand=True)
        refresh_language()
        root.geometry("")

    build_button = ttk.Button(features, command=toggle_build_panel)
    build_button.grid(row=0, column=1, padx=6, pady=4)
    exit_button = ttk.Button(footer, command=root.destroy)
    exit_button.pack(pady=(8, 0))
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
        features.configure(text=strings["features"])
        worms.configure(text=f"1. {strings['worms']}")
        hud_toggle.configure(text=f"3. {strings['hud']}")
        build_text = strings["builds_close" if build_panel.winfo_manager() else "builds"]
        build_button.configure(text=f"2. {build_text}")
        key, *values = message[3:]
        status.set(strings[key].format(*values))
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())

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
            work(publish, stopping, lambda: active_build, worms_enabled, hud_enabled)
        except Exception:
            logging.exception("Overlay stopped")
            publish(None, None, [], "failed", CACHE / "overlay.log")

    next_frame = time.monotonic()

    def poll():
        nonlocal message
        nonlocal next_frame
        try:
            message = updates.get_nowait()
        except queue.Empty:
            pass
        game, bounds, markers, key, *values = message
        if game != foreground():
            bounds, markers = None, []
        elif key not in {"skill_targets", "paragon_targets"}:
            markers = [mark for mark in markers if
                       (hud_enabled.is_set() if len(mark) == 4 else worms_enabled.is_set())]
        if overlay.bounds != bounds or markers != poll.markers or overlay.visible != bool(markers):
            overlay.render(bounds, markers)
            poll.markers = markers
        display_status = TEXT[language.get()][key].format(*values)
        if display_status != poll.status:
            status.set(display_status)
            poll.status = display_status
        next_frame += FRAME_INTERVAL
        now = time.monotonic()
        if next_frame <= now:
            next_frame = now + FRAME_INTERVAL
        root.after(max(1, round((next_frame - now) * 1000)), poll)

    poll.markers = []
    poll.status = None
    high_resolution_timer = begin_timer_period(1) == 0
    threading.Thread(target=run, daemon=True).start()
    root.after_idle(poll)
    try:
        root.mainloop()
    finally:
        stopping.set()
        if high_resolution_timer:
            end_timer_period(1)


if __name__ == "__main__":
    main()
