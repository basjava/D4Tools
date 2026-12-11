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
from tkinter import font as tkfont
from tkinter import ttk
import webbrowser

import cv2
import mss
import numpy as np

from aspects_data import load_unlocked_aspects
from build_window import create_build_panel
from event_timers import EventTimerStore
from helltides_data import CACHE, load_maps, read_image
from hud_readout import read_hud
from minimap import MinimapTracker, minimap_bounds, terrain_patch
from skill_highlight import SkillTracking, skill_tab_active, target_markers
from paragon_highlight import ParagonTracking, paragon_tab_active
from settings import load_settings, save_settings
from tracker import MapTracker
from rune_window import LABELS as RUNE_LABELS, open_rune_window
from translations import COPYRIGHT, REPOSITORY, TEXT
from world_data import REGION_SCALE

VERSION = "0.5.0-preview.1"
FRAME_INTERVAL = 1 / 60
WORLD_DETAIL_MIN_ZOOM = 0.38
DUNGEON_MIN_ZOOM = 0.38
DUNGEON_BUILD_MIN_ZOOM = 0.26
HELLTIDE_MARKER_KINDS = {"worm", "chest_mystery", "chest_steel", "helltide_event", "ritual"}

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


def timer_marker(width, height):
    x0, _y0, x1, y1 = minimap_bounds(width, height)
    scale = height / 720
    size = max(10, min(26, round(10.5 * scale)))
    return x0, y1 + round(22 * scale), size, ("timers", x1 - x0)


def work(publish, stopping, selected_build, map_enabled, hud_enabled, timers_enabled):
    publish(None, None, [], "loading")
    maps = load_maps()
    count = sum(
        sum(1 for kind in entry[3] if kind == "worm") if len(entry) > 3 else len(entry[2])
        for entry in maps
    )
    tracker = MapTracker(maps)
    previous_window = previous_bounds = None
    game = world_visible = False
    last_build = None
    skill_tracking = SkillTracking()
    build_sidebar = False
    last_skill_tab = float("-inf")
    paragon_layout = None
    tracking_maps = False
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
            enabled = map_enabled.is_set()
            if enabled != tracking_maps:
                tracker.reset()
                minimap.reset()
                world_visible = False
                tracking_maps = enabled
            build = selected_build()
            if not enabled and not build and not hud_enabled.is_set() and not timers_enabled.is_set():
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
                need_hud = hud_enabled.is_set() or timers_enabled.is_set()
                hud_marks = read_hud(pixels) if need_hud else []
                markers = list(hud_marks) if hud_enabled.is_set() else []
                if timers_enabled.is_set() and hud_marks:
                    markers.append(timer_marker(width, height))
                publish(window, bounds, markers, "worms_disabled")
                stopping.wait(max(0, FRAME_INTERVAL - (time.monotonic() - started)))
                continue
            gray = full
            factor = min(1, 1152 / width, 850 / height)
            if factor < 1:
                gray = cv2.resize(gray, (round(width * factor), round(height * factor)),
                                  interpolation=cv2.INTER_AREA)
            points = tracker.update(gray)
            match = None
            if tracker.locks:
                if not world_visible:
                    minimap.reset()
                status = "world"
                sx, sy = width / gray.shape[1], height / gray.shape[0]
                radius = world_marker_radius(tracker.locks)
                markers = []
                for x, y, kind, region, lock_scale in points:
                    if not (radius < x * sx < width - radius and height * .13 < y * sy < height * .94):
                        continue
                    if kind in {"world_event", "cellar"}:
                        world_zoom = lock_scale * sx * (REGION_SCALE.get(region, 14.4) / 14.4)
                        if world_zoom < WORLD_DETAIL_MIN_ZOOM:
                            continue
                    markers.append((x * sx, y * sy, radius, ("map", kind, region)))
                dungeon_size = max(10, min(18, round(10.5 * height / 720)))
                for x, y, region, lock_scale, meta in tracker.project_dungeons():
                    px, py = x * sx, y * sy
                    if 40 < px < width - 40 and height * .13 < py < height * .92:
                        world_zoom = lock_scale * sx * (REGION_SCALE.get(region, 14.4) / 14.4)
                        markers.append((px, py, dungeon_size, ("dungeon_raw", world_zoom, meta)))
            else:
                x0, y0, x1, y1 = minimap_bounds(width, height)
                crop = full[y0:y1, x0:x1]
                match = minimap.locate(crop)
                status = "mini" if match else "searching"
                radius = min(8, max(4, round(height / 240)))
                markers = [(x0 + x, y0 + y, radius, ("map", kind, region))
                           for x, y, kind, region in minimap.project(crop, match)] if match else []
            world_visible = bool(tracker.locks)
            map_count = len(markers)
            if not world_visible:
                need_hud = hud_enabled.is_set() or timers_enabled.is_set()
                hud_marks = read_hud(pixels) if need_hud else []
                if hud_enabled.is_set():
                    markers.extend(hud_marks)
                if timers_enabled.is_set() and (hud_marks or match):
                    markers.append(timer_marker(width, height))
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
        self._timer_fonts = {}

    def _timer_font(self, size):
        font = self._timer_fonts.get(size)
        if font is None:
            font = tkfont.Font(self.window, family="Segoe UI", size=-size, weight="bold")
            self._timer_fonts[size] = font
        return font

    def _draw_timers(self, x, y, size, max_width, entries):
        font_obj = self._timer_font(size)
        font_spec = ("Segoe UI", -size, "bold")
        pad_x = max(5, round(size * .45))
        pad_y = max(2, round(size * .22))
        gap_x = max(5, round(size * .45))
        gap_y = max(3, round(size * .25))
        line_height = size + 2 * pad_y + 4
        colors = {
            ("helltide", "active"): "#ff846b",
            ("helltide", "urgent"): "#ffb86c",
            ("helltide", "normal"): "#d9a594",
            ("boss", "active"): "#ffcf66",
            ("boss", "urgent"): "#ffcf66",
            ("boss", "normal"): "#e8d8be",
            ("legion", "active"): "#7be3ff",
            ("legion", "urgent"): "#7be3ff",
            ("legion", "normal"): "#c5d8e8",
        }
        cursor_x, cursor_y = x, y
        for kind, text, state in entries:
            badge_w = font_obj.measure(text) + 2 * pad_x
            if cursor_x > x and cursor_x - x + badge_w > max_width:
                cursor_x = x
                cursor_y += line_height + gap_y
            color = "#8f857c" if state == "muted" else colors.get((kind, state), "#e8d8be")
            outline = "#7d5533" if state in {"active", "urgent"} else "#4c3e32"
            self.canvas.create_rectangle(
                cursor_x, cursor_y, cursor_x + badge_w, cursor_y + line_height,
                fill="#141010", outline=outline, width=1, tags="worm",
            )
            tx, ty = cursor_x + pad_x, cursor_y + pad_y + 1
            self.canvas.create_text(tx + 1, ty + 1, anchor="nw", text=text,
                                    fill="#0f0b0a", font=font_spec, tags="worm")
            self.canvas.create_text(tx, ty, anchor="nw", text=text,
                                    fill=color, font=font_spec, tags="worm")
            cursor_x += badge_w + gap_x

    def _draw_map_marker(self, x, y, radius, kind):
        if kind == "chest_mystery":
            pts = (x, y - radius, x + radius, y, x, y + radius, x - radius, y)
            self.canvas.create_polygon(pts, fill="", outline="#332005", width=4, tags="worm")
            self.canvas.create_polygon(pts, fill="", outline="#ffd24d", width=2, tags="worm")
            self.canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#fff7cc", outline="", tags="worm")
            return
        if kind == "chest_steel":
            r = radius * .85
            self.canvas.create_rectangle(x - r, y - r, x + r, y + r, outline="#2b1203", width=4, tags="worm")
            self.canvas.create_rectangle(x - r, y - r, x + r, y + r, outline="#ff8c38", width=2, tags="worm")
            self.canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#ffe0c2", outline="", tags="worm")
            return
        if kind == "helltide_event":
            r = radius * .95
            pts = (x, y - radius, x + r, y + radius * .8, x - r, y + radius * .8)
            self.canvas.create_polygon(pts, fill="", outline="#072430", width=4, tags="worm")
            self.canvas.create_polygon(pts, fill="", outline="#54d6ff", width=2, tags="worm")
            return
        if kind == "ritual":
            pts = (x, y - radius, x + radius, y, x, y + radius, x - radius, y)
            self.canvas.create_polygon(pts, fill="", outline="#2e060a", width=4, tags="worm")
            self.canvas.create_polygon(pts, fill="", outline="#ff4d5a", width=2, tags="worm")
            dot = max(2, round(radius * .28))
            self.canvas.create_oval(x - dot, y - dot, x + dot, y + dot, fill="#ffd6d9", outline="", tags="worm")
            return
        if kind == "world_event":
            inner = max(2, radius - 1)
            self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                    outline="#102330", width=4, tags="worm")
            self.canvas.create_oval(x - inner, y - inner, x + inner, y + inner,
                                    outline="#7cb8ff", width=2, tags="worm")
            return
        if kind == "cellar":
            r = radius * .78
            self.canvas.create_rectangle(x - r, y - r, x + r, y + r, outline="#0b261d", width=4, tags="worm")
            self.canvas.create_rectangle(x - r, y - r, x + r, y + r, outline="#5ce0a8", width=2, tags="worm")
            return
        inner = radius - 1
        self.canvas.create_oval(x - radius, y - radius, x + radius, y + radius,
                                outline="#220b26", width=4, tags="worm")
        self.canvas.create_oval(x - inner, y - inner, x + inner, y + inner,
                                outline="#ef76ff", width=2, tags="worm")
        self.canvas.create_oval(x - 2, y - 2, x + 2, y + 2, fill="#fff4ff", outline="", tags="worm")

    def _draw_dungeon_aspect(self, x, y, size, label, highlighted):
        font_obj = self._timer_font(size)
        font_spec = ("Segoe UI", -size, "bold")
        pad_x = max(4, round(size * .35))
        pad_y = max(2, round(size * .18))
        text_w = font_obj.measure(label)
        box_w = text_w + 2 * pad_x
        box_h = size + 2 * pad_y + 3
        top_y = y + max(8, round(size * .9))
        left_x = x - box_w / 2
        if highlighted:
            fill, outline, width, fg = "#172613", "#76e86b", 2, "#a3ff94"
        else:
            fill, outline, width, fg = "#141110", "#4b4238", 1, "#d8cfc4"
        self.canvas.create_rectangle(
            left_x, top_y, left_x + box_w, top_y + box_h,
            fill=fill, outline=outline, width=width, tags="worm",
        )
        self.canvas.create_text(
            x + 1, top_y + pad_y + 2, anchor="n", text=label,
            fill="#0d0a09", font=font_spec, tags="worm",
        )
        self.canvas.create_text(
            x, top_y + pad_y + 1, anchor="n", text=label,
            fill=fg, font=font_spec, tags="worm",
        )

    def _draw_conflict_banner(self, x, y, size, text):
        font_obj = self._timer_font(size)
        font_spec = ("Segoe UI", -size, "bold")
        pad_x = max(6, round(size * .5))
        pad_y = max(3, round(size * .25))
        box_w = font_obj.measure(text) + 2 * pad_x
        box_h = size + 2 * pad_y + 4
        self.canvas.create_rectangle(
            x, y, x + box_w, y + box_h,
            fill="#2b0e10", outline="#ff5c5c", width=2, tags="worm",
        )
        self.canvas.create_text(
            x + pad_x + 1, y + pad_y + 2, anchor="nw", text=text,
            fill="#120607", font=font_spec, tags="worm",
        )
        self.canvas.create_text(
            x + pad_x, y + pad_y + 1, anchor="nw", text=text,
            fill="#ff9e9e", font=font_spec, tags="worm",
        )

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
                    if rank[0][0] == "map":
                        self._draw_map_marker(x, y, radius, rank[0][1])
                        continue
                    if rank[0][0] == "dungeon":
                        self._draw_dungeon_aspect(x, y, radius, rank[0][1], rank[0][2])
                        continue
                    if rank[0][0] == "conflict":
                        self._draw_conflict_banner(x, y, radius, rank[0][1])
                        continue
                    if rank[0][0] == "timers":
                        _, max_width, entries = rank[0]
                        if entries:
                            self._draw_timers(x, y, radius, max_width, entries)
                        continue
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
    settings_path = CACHE / "settings.json"
    prefs = load_settings(settings_path)
    preference = CACHE / "language.txt"
    saved = prefs.get("language", "")
    if saved not in TEXT:
        try:
            saved = preference.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            saved = ""
    language = tk.StringVar(value=saved if saved in TEXT else "简体中文")
    prefs["language"] = language.get()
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
    active_build_aspects = None
    unlocked_path = CACHE / "unlocked-aspects.json"
    initial_unlocked = load_unlocked_aspects(unlocked_path)

    def select_build(build):
        nonlocal active_build
        active_build = build

    def select_build_aspects(info):
        nonlocal active_build_aspects
        active_build_aspects = info

    def persist_settings():
        prefs["language"] = language.get()
        prefs["worms_enabled"] = bool(worms_checked.get())
        prefs["chest_mystery_enabled"] = bool(chest_mystery_checked.get())
        prefs["chest_steel_enabled"] = bool(chest_steel_checked.get())
        prefs["helltide_events_enabled"] = bool(events_checked.get())
        prefs["rituals_enabled"] = bool(rituals_checked.get())
        prefs["active_zone_only"] = bool(active_zone_checked.get())
        prefs["world_events_enabled"] = bool(world_events_checked.get())
        prefs["cellars_enabled"] = bool(cellars_checked.get())
        prefs["dungeon_aspects_enabled"] = bool(dungeon_aspects_checked.get())
        prefs["only_build_aspects"] = bool(only_build_aspects_checked.get())
        prefs["hide_unlocked_aspects"] = bool(hide_unlocked_checked.get())
        prefs["hud_enabled"] = bool(hud_checked.get())
        prefs["timers_enabled"] = bool(timers_checked.get())
        prefs["timer_helltide"] = bool(timer_helltide.get())
        prefs["timer_boss"] = bool(timer_boss.get())
        prefs["timer_legion"] = bool(timer_legion.get())
        save_settings(settings_path, prefs)

    features = ttk.LabelFrame(main_panel, padding=8)
    features.pack(fill="x", padx=14, pady=(12, 0))
    features.columnconfigure((0, 1), weight=1, uniform="feature")
    map_enabled = threading.Event()
    worms_checked = tk.BooleanVar(value=bool(prefs.get("worms_enabled", True)))
    chest_mystery_checked = tk.BooleanVar(value=bool(prefs.get("chest_mystery_enabled", True)))
    chest_steel_checked = tk.BooleanVar(value=bool(prefs.get("chest_steel_enabled", True)))
    events_checked = tk.BooleanVar(value=bool(prefs.get("helltide_events_enabled", True)))
    rituals_checked = tk.BooleanVar(value=bool(prefs.get("rituals_enabled", True)))
    active_zone_checked = tk.BooleanVar(value=bool(prefs.get("active_zone_only", False)))
    world_events_checked = tk.BooleanVar(value=bool(prefs.get("world_events_enabled", False)))
    cellars_checked = tk.BooleanVar(value=bool(prefs.get("cellars_enabled", False)))
    dungeon_aspects_checked = tk.BooleanVar(value=bool(prefs.get("dungeon_aspects_enabled", True)))
    only_build_aspects_checked = tk.BooleanVar(value=bool(prefs.get("only_build_aspects", False)))
    hide_unlocked_checked = tk.BooleanVar(value=bool(prefs.get("hide_unlocked_aspects", True)))

    def sync_map_enabled():
        if any((
            worms_checked.get(),
            chest_mystery_checked.get(),
            chest_steel_checked.get(),
            events_checked.get(),
            rituals_checked.get(),
            world_events_checked.get(),
            cellars_checked.get(),
            dungeon_aspects_checked.get(),
        )):
            map_enabled.set()
        else:
            map_enabled.clear()

    def toggle_map_layer():
        sync_map_enabled()
        persist_settings()

    sync_map_enabled()
    worms = ttk.Checkbutton(features, variable=worms_checked, command=toggle_map_layer)
    worms.grid(row=0, column=0, sticky="w", padx=6, pady=4)
    hud_enabled = threading.Event()
    hud_checked = tk.BooleanVar(value=bool(prefs.get("hud_enabled", True)))
    if hud_checked.get():
        hud_enabled.set()

    def toggle_hud():
        if hud_checked.get():
            hud_enabled.set()
        else:
            hud_enabled.clear()
        persist_settings()

    hud_toggle = ttk.Checkbutton(features, variable=hud_checked, command=toggle_hud)
    hud_toggle.grid(row=1, column=0, sticky="w", padx=6, pady=4)
    timers_enabled = threading.Event()
    timers_checked = tk.BooleanVar(value=bool(prefs.get("timers_enabled", True)))
    if timers_checked.get():
        timers_enabled.set()

    def toggle_timers():
        if timers_checked.get():
            timers_enabled.set()
        else:
            timers_enabled.clear()
        persist_settings()

    timers_toggle = ttk.Checkbutton(features, variable=timers_checked, command=toggle_timers)
    timers_toggle.grid(row=2, column=0, sticky="w", padx=6, pady=4)
    timer_filters = ttk.Frame(features)
    timer_filters.grid(row=2, column=1, sticky="w", padx=6, pady=4)
    timer_helltide = tk.BooleanVar(value=bool(prefs.get("timer_helltide", True)))
    timer_boss = tk.BooleanVar(value=bool(prefs.get("timer_boss", True)))
    timer_legion = tk.BooleanVar(value=bool(prefs.get("timer_legion", True)))
    timer_ht_check = ttk.Checkbutton(timer_filters, variable=timer_helltide, command=persist_settings)
    timer_ht_check.pack(side="left")
    timer_boss_check = ttk.Checkbutton(timer_filters, variable=timer_boss, command=persist_settings)
    timer_boss_check.pack(side="left", padx=(4, 0))
    timer_legion_check = ttk.Checkbutton(timer_filters, variable=timer_legion, command=persist_settings)
    timer_legion_check.pack(side="left", padx=(4, 0))
    build_panel = create_build_panel(
        root, language, select_build, CACHE / "build-history.json",
        unlocked_path=unlocked_path, on_build_aspects=select_build_aspects,
    )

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
    build_button.grid(row=0, column=1, sticky="ew", padx=6, pady=4)
    rune_window = None

    def show_runes():
        nonlocal rune_window
        if rune_window is None or not rune_window.winfo_exists():
            rune_window = open_rune_window(root, language, CACHE / "watched-runes.json")
        else:
            rune_window.deiconify()
            rune_window.lift()
            rune_window.focus_set()

    rune_button = ttk.Button(features, command=show_runes)
    rune_button.grid(row=1, column=1, sticky="ew", padx=6, pady=4)
    helltide_layers = ttk.Frame(features)
    helltide_layers.grid(row=3, column=0, columnspan=2, sticky="ew", padx=6, pady=(4, 2))
    chest_mystery_toggle = ttk.Checkbutton(helltide_layers, variable=chest_mystery_checked, command=toggle_map_layer)
    chest_mystery_toggle.grid(row=0, column=0, sticky="w", padx=(0, 8))
    chest_steel_toggle = ttk.Checkbutton(helltide_layers, variable=chest_steel_checked, command=toggle_map_layer)
    chest_steel_toggle.grid(row=0, column=1, sticky="w", padx=(0, 8))
    events_toggle = ttk.Checkbutton(helltide_layers, variable=events_checked, command=toggle_map_layer)
    events_toggle.grid(row=0, column=2, sticky="w", padx=(0, 8))
    rituals_toggle = ttk.Checkbutton(helltide_layers, variable=rituals_checked, command=toggle_map_layer)
    rituals_toggle.grid(row=1, column=0, sticky="w", padx=(0, 8), pady=(2, 0))
    active_zone_toggle = ttk.Checkbutton(helltide_layers, variable=active_zone_checked, command=persist_settings)
    active_zone_toggle.grid(row=1, column=1, columnspan=2, sticky="w", pady=(2, 0))
    world_events_toggle = ttk.Checkbutton(helltide_layers, variable=world_events_checked, command=toggle_map_layer)
    world_events_toggle.grid(row=2, column=0, sticky="w", padx=(0, 8), pady=(2, 0))
    cellars_toggle = ttk.Checkbutton(helltide_layers, variable=cellars_checked, command=toggle_map_layer)
    cellars_toggle.grid(row=2, column=1, sticky="w", padx=(0, 8), pady=(2, 0))
    dungeon_aspects_toggle = ttk.Checkbutton(helltide_layers, variable=dungeon_aspects_checked, command=toggle_map_layer)
    dungeon_aspects_toggle.grid(row=3, column=0, sticky="w", padx=(0, 8), pady=(2, 0))
    only_build_aspects_toggle = ttk.Checkbutton(helltide_layers, variable=only_build_aspects_checked, command=persist_settings)
    only_build_aspects_toggle.grid(row=3, column=1, sticky="w", padx=(0, 8), pady=(2, 0))
    hide_unlocked_toggle = ttk.Checkbutton(helltide_layers, variable=hide_unlocked_checked, command=persist_settings)
    hide_unlocked_toggle.grid(row=3, column=2, sticky="w", pady=(2, 0))
    exit_button = ttk.Button(footer, command=root.destroy)
    exit_button.pack(pady=(8, 0))
    overlay = Overlay(root)
    timer_store = EventTimerStore()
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
        chest_mystery_toggle.configure(text=strings["chest_mystery"])
        chest_steel_toggle.configure(text=strings["chest_steel"])
        events_toggle.configure(text=strings["helltide_events"])
        rituals_toggle.configure(text=strings["rituals"])
        active_zone_toggle.configure(text=strings["active_zone_only"])
        world_events_toggle.configure(text=strings["world_events"])
        cellars_toggle.configure(text=strings["cellars"])
        dungeon_aspects_toggle.configure(text=strings["dungeon_aspects"])
        only_build_aspects_toggle.configure(text=strings["only_build_aspects"])
        hide_unlocked_toggle.configure(text=strings["hide_unlocked_aspects"])
        hud_toggle.configure(text=f"3. {strings['hud']}")
        timers_toggle.configure(text=f"4. {strings['timers']}")
        timer_ht_check.configure(text=strings["timer_helltide"])
        timer_boss_check.configure(text=strings["timer_boss"])
        timer_legion_check.configure(text=strings["timer_legion"])
        build_text = strings["builds_close" if build_panel.winfo_manager() else "builds"]
        build_button.configure(text=f"2. {build_text}")
        rune_button.configure(text=RUNE_LABELS[language.get()]["title"])
        key, *values = message[3:]
        status.set(strings[key].format(*values))
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())

    def select_language(_event):
        refresh_language()
        persist_settings()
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
            work(publish, stopping, lambda: active_build, map_enabled, hud_enabled, timers_enabled)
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
        build_info = active_build_aspects
        english = language.get() == "English"
        if game != foreground():
            bounds, markers = None, []
        elif key not in {"skill_targets", "paragon_targets"}:
            filtered = []
            enabled_map_kinds = {
                "worm": worms_checked.get(),
                "chest_mystery": chest_mystery_checked.get(),
                "chest_steel": chest_steel_checked.get(),
                "helltide_event": events_checked.get(),
                "ritual": rituals_checked.get(),
                "world_event": world_events_checked.get(),
                "cellar": cellars_checked.get(),
            }
            zone_filter = timer_store.active_helltide_zone() if active_zone_checked.get() else None
            build_keys = build_info["keys"] if build_info else set()
            build_nids = build_info["nids"] if build_info else set()
            build_names = build_info["names"] if build_info else set()
            unlocked_set = build_info["unlocked"] if build_info else initial_unlocked
            map_visible_count = 0
            for mark in markers:
                if len(mark) == 4 and isinstance(mark[3], tuple):
                    tag = mark[3][0]
                    if tag == "map":
                        _, kind, region = mark[3]
                        in_zone = zone_filter is None or kind not in HELLTIDE_MARKER_KINDS or region == zone_filter
                        if enabled_map_kinds.get(kind) and in_zone:
                            filtered.append((mark[0], mark[1], mark[2], ("map", kind)))
                            map_visible_count += 1
                    elif tag == "dungeon_raw":
                        if not dungeon_aspects_checked.get():
                            continue
                        _, world_zoom, meta = mark[3]
                        aspect_key, nid, zh_name, en_name, _dungeon = meta
                        if hide_unlocked_checked.get() and aspect_key in unlocked_set:
                            continue
                        highlighted = bool(
                            build_info and (
                                aspect_key.lower() in build_keys
                                or (nid and nid in build_nids)
                                or zh_name.lower() in build_names
                                or en_name.lower() in build_names
                            )
                        )
                        if only_build_aspects_checked.get() and not highlighted:
                            continue
                        min_zoom = DUNGEON_BUILD_MIN_ZOOM if highlighted else DUNGEON_MIN_ZOOM
                        if world_zoom < min_zoom:
                            continue
                        label = en_name if english else zh_name
                        filtered.append((mark[0], mark[1], mark[2], ("dungeon", label, highlighted)))
                    elif tag == "timers":
                        if timers_enabled.is_set():
                            entries = timer_store.snapshot(
                                english=english,
                                show_helltide=timer_helltide.get(),
                                show_boss=timer_boss.get(),
                                show_legion=timer_legion.get(),
                            )
                            if entries:
                                filtered.append((mark[0], mark[1], mark[2], ("timers", mark[3][1], entries)))
                    elif hud_enabled.is_set():
                        filtered.append(mark)
                elif worms_checked.get():
                    filtered.append(mark)
            if key in {"world", "mini"} and len(values) >= 2:
                values = (values[0], map_visible_count, *values[2:])
            markers = filtered
        if bounds and build_info and build_info.get("duplicates"):
            scale = bounds[3] / 720
            alert_size = max(11, min(22, round(11.5 * scale)))
            prefix = "⚠ Duplicate aspect: " if english else "⚠ 威能重复冲突："
            markers = list(markers) + [(
                round(18 * scale), round(18 * scale), alert_size,
                ("conflict", prefix + ", ".join(build_info["duplicates"])),
            )]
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
    timer_store.start()
    threading.Thread(target=run, daemon=True).start()
    root.after_idle(poll)
    try:
        root.mainloop()
    finally:
        stopping.set()
        timer_store.close()
        if high_resolution_timer:
            end_timer_period(1)


if __name__ == "__main__":
    main()
