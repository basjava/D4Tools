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
import re
import sys
import threading
import time
import tkinter as tk
from tkinter import font as tkfont, messagebox, ttk
import webbrowser

import cv2
import numpy as np

from aspects_data import load_unlocked_aspects
from bag_grid import BagGridTracker, RuneIconScanner
from icon_catalog import ensure_rune_templates, load_watched_runes
from build_window import create_build_panel
from event_timers import EventTimerStore
from helltides_data import CACHE, load_maps, read_image
from hotkeys import (
    DEFAULT_BINDINGS,
    HotkeyService,
    first_hotkey_conflict,
    format_hotkey_label,
    hotkey_from_tk_event,
    normalize_hotkey,
    resolve_hotkey_conflicts,
)
from hud_readout import character_sidebar_tab, read_hud, right_sidebar_open
from loot_detector import detect_ground_loot
from minimap import MinimapTracker, minimap_bounds, terrain_patch
from skill_highlight import SkillTracking, skill_tab_active, target_markers
from paragon_highlight import ParagonTracking, paragon_tab_active
from settings import load_settings, save_settings
from tooltip_inspector import TooltipInspector
from tracker import MapTracker
from translations import COPYRIGHT, REPOSITORY, TEXT
from res_scale import overlay_px, ui_dpi_scale
from ui_icons import build_legend_icons
from updates import check_latest_release
from vendor_inspector import VendorSession, vendor_panel_open
from win_overlay import LayeredCanvas, ScreenCapture
from world_data import REGION_SCALE

VERSION = "0.7.3"
FRAME_INTERVAL = 1 / 60
HELPERS_INTERVAL = 1 / 45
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
get_cursor_pos = bind(USER32, "GetCursorPos", wt.BOOL, ct.POINTER(wt.POINT))
window_pid = bind(USER32, "GetWindowThreadProcessId", wt.DWORD, wt.HWND, ct.POINTER(wt.DWORD))
client_rect = bind(USER32, "GetClientRect", wt.BOOL, wt.HWND, ct.POINTER(wt.RECT))
client_screen = bind(USER32, "ClientToScreen", wt.BOOL, wt.HWND, ct.POINTER(wt.POINT))
open_process = bind(KERNEL32, "OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
close_handle = bind(KERNEL32, "CloseHandle", wt.BOOL, wt.HANDLE)
process_path = bind(KERNEL32, "QueryFullProcessImageNameW", wt.BOOL, wt.HANDLE, wt.DWORD,
                    wt.LPWSTR, ct.POINTER(wt.DWORD))
set_dpi = bind(USER32, "SetProcessDpiAwarenessContext", wt.BOOL, wt.HANDLE)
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
    size = overlay_px(height, 8.5, floor=8)
    return x0, y1 + max(1, round(2 * scale)), size, ("timers", x1 - x0)


def cursor_client_pos(left, top, width, height):
    pt = wt.POINT()
    if not get_cursor_pos(ct.byref(pt)):
        return None
    cx, cy = pt.x - left, pt.y - top
    if 0 <= cx < width and 0 <= cy < height:
        return cx, cy
    return None


def work(
    publish,
    stopping,
    selected_build,
    map_enabled,
    hud_enabled,
    timers_enabled,
    selected_build_aspects=lambda: None,
    english_enabled=lambda: False,
    hover_inspect_enabled=None,
    bag_grid_enabled=None,
    loot_alert_enabled=None,
    sidebar_build_enabled=None,
    vendor_inspect_enabled=None,
    force_scan_request=None,
):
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
    tooltip_inspector = TooltipInspector()
    bag_grid = BagGridTracker()
    rune_icons = RuneIconScanner()
    rune_icon_templates = {"ready": None}
    watched_runes = {"keys": frozenset(), "at": float("-inf")}

    def load_rune_icons():
        try:
            rune_icon_templates["ready"] = ensure_rune_templates()
        except Exception:
            logging.exception("Rune icon templates unavailable")
            rune_icon_templates["ready"] = []

    threading.Thread(target=load_rune_icons, name="d4tools-rune-icons", daemon=True).start()
    vendor_session = VendorSession()
    last_loot_scan = 0.0
    cached_loot = []
    last_sidebar_tab = None
    sidebar_tab_streak = 0
    gray_slots = [None, None]
    gray_active = 0
    with (closing(skill_tracking), closing(MinimapTracker(maps)) as minimap,
          closing(ParagonTracking()) as paragon_tracking,
          closing(tooltip_inspector), closing(tracker), ScreenCapture() as capture):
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
                tooltip_inspector.reset()
                bag_grid.reset()
                rune_icons.reset()
                vendor_session.reset()
                cached_loot = []
                last_sidebar_tab = None
                sidebar_tab_streak = 0
                previous_bounds = bounds
            if force_scan_request is not None and force_scan_request.is_set():
                force_scan_request.clear()
                tooltip_inspector.force_rescan()
                last_loot_scan = 0.0
            enabled = map_enabled.is_set()
            inspect_on = bool(hover_inspect_enabled and hover_inspect_enabled.is_set())
            bag_on = bool(bag_grid_enabled and bag_grid_enabled.is_set())
            loot_on = bool(loot_alert_enabled and loot_alert_enabled.is_set())
            vendor_on = bool(vendor_inspect_enabled and vendor_inspect_enabled.is_set())
            sidebar_build_on = bool(sidebar_build_enabled is None or sidebar_build_enabled.is_set())
            if enabled != tracking_maps:
                tracker.reset()
                minimap.reset()
                world_visible = False
                tracking_maps = enabled
            build = selected_build()
            build_info_now = selected_build_aspects()
            if (
                not enabled and not build and not build_info_now and not hud_enabled.is_set()
                and not timers_enabled.is_set() and not inspect_on and not bag_on and not loot_on
                and not vendor_on
            ):
                publish(None, None, [], "worms_disabled", count)
                stopping.wait(.15)
                continue
            if not bounds:
                publish(None, None, [], "waiting", count)
                stopping.wait(.15)
                continue
            left, top, width, height = bounds
            pixels = capture.grab(left, top, width, height)
            if pixels is None:
                stopping.wait(.15)
                continue

            def gray_frame():
                nonlocal gray_active
                gray_active ^= 1
                slot = gray_slots[gray_active]
                if slot is None or slot.shape != pixels.shape[:2]:
                    slot = np.empty(pixels.shape[:2], dtype=np.uint8)
                    gray_slots[gray_active] = slot
                cv2.cvtColor(pixels, cv2.COLOR_BGRA2GRAY, dst=slot)
                return slot

            if build is not last_build:
                skill_tracking.reset()
                last_skill_tab = float("-inf")
                paragon_tracking.reset()
                last_build = build
            nodes, ranks, boards, *extra = build if build else ((), {}, (), ())
            board_plan = extra[0] if extra else ()
            paragon_side = bool((boards or board_plan) and paragon_tab_active(pixels, sidebar=True))
            paragon_open = paragon_side or bool((boards or board_plan) and paragon_tab_active(pixels))
            if paragon_open:
                if paragon_layout != paragon_side:
                    skill_tracking.reset()
                    last_skill_tab = float("-inf")
                    paragon_tracking.reset()
                paragon_layout = paragon_side
                if boards:
                    full = gray_frame()
                    board_view = cv2.resize(full, (640, round(height / width * 640)),
                                            interpolation=cv2.INTER_AREA)
                    sx, sy = width / board_view.shape[1], height / board_view.shape[0]
                    markers = [(x*sx, y*sy, radius*min(sx, sy), "paragon")
                               for x, y, radius in paragon_tracking.update(board_view, boards, started, paragon_side)]
                else:
                    markers = []
                node_count = len(markers)
                if board_plan:
                    if paragon_side:
                        px = round(width * .635)
                        py = round(height * .012)
                        psize = overlay_px(height, 9.5, floor=9)
                    else:
                        px = round(width * .988)
                        py = round(height * .145)
                        psize = overlay_px(height, 11.5, floor=11)
                    markers.append((px, py, psize, ("paragon_plan", tuple(board_plan))))
                publish(window, bounds, markers, "paragon_targets", node_count)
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
                full = gray_frame()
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

            def collect_screen_helpers(hud_active, sidebar_open=False, minimap_matched=False, gray=None):
                extra_marks = []
                active_box = None
                english = english_enabled()
                vendor_open = False
                if vendor_on:
                    vendor_open = vendor_session.observe(vendor_panel_open(pixels))
                elif vendor_session.open:
                    vendor_session.reset()
                if inspect_on or bag_on or vendor_on:
                    cursor_xy = cursor_client_pos(left, top, width, height)
                    res = tooltip_inspector.update(
                        pixels, cursor_xy, started, build_info_now, None, english,
                    )
                    if res is not None:
                        active_box, evaluation, eval_cursor = res
                        if bag_on:
                            bag_grid.record(gray if gray is not None else gray_frame(), eval_cursor, evaluation)
                        if vendor_on and vendor_open and evaluation:
                            vendor_session.record(evaluation, title=(evaluation.get("badge") or ""), english=english)
                        if (inspect_on or vendor_on) and evaluation:
                            scale = height / 720
                            badge_size = overlay_px(height, 10.5, floor=10)
                            bx, by, _bw, _bh = active_box
                            badge_y = max(4, by - round(badge_size * 1.9))
                            extra_marks.append((
                                bx, badge_y, badge_size,
                                ("tooltip_badge", evaluation["badge"], evaluation["color"]),
                            ))
                if bag_on:
                    bag_gray = gray if gray is not None else gray_frame()
                    extra_marks.extend(bag_grid.markers(bag_gray, tooltip_box=active_box))
                    if rune_icon_templates["ready"] is not None:
                        rune_icons.set_templates(rune_icon_templates["ready"])
                        rune_icon_templates["ready"] = None
                    if sidebar_open and rune_icons.ready:
                        if started - watched_runes["at"] >= 2.0:
                            watched_runes["keys"] = load_watched_runes()
                            watched_runes["at"] = started
                        extra_marks.extend(rune_icons.markers(
                            bag_gray, watched=watched_runes["keys"], english=english, tooltip_box=active_box,
                        ))
                if vendor_on:
                    vendor_mark = vendor_session.marker(width, height, english=english)
                    if vendor_mark is not None:
                        extra_marks.append(vendor_mark)
                nonlocal last_sidebar_tab, sidebar_tab_streak
                if sidebar_open and sidebar_build_on and build_info_now and not minimap_matched:
                    sidebar_tab = character_sidebar_tab(pixels, sidebar_open=True)
                    if sidebar_tab:
                        sidebar_tab_streak = sidebar_tab_streak + 1 if sidebar_tab == last_sidebar_tab else 1
                        last_sidebar_tab = sidebar_tab
                    else:
                        sidebar_tab_streak = 0
                        last_sidebar_tab = None
                    panel_key = "sidebar_panel_en" if english else "sidebar_panel_zh"
                    panel_data = build_info_now.get(panel_key) or build_info_now.get("sidebar_panel")
                    if sidebar_tab and sidebar_tab_streak >= 2 and panel_data:
                        extra_marks.append((
                            width,
                            height,
                            overlay_px(height, 8.0, floor=8),
                            ("sidebar_build", sidebar_tab, panel_data, active_box),
                        ))
                else:
                    sidebar_tab_streak = 0
                    last_sidebar_tab = None
                nonlocal last_loot_scan, cached_loot
                if loot_on and hud_active:
                    if started - last_loot_scan >= 0.28:
                        cached_loot = detect_ground_loot(pixels)
                        last_loot_scan = started
                    extra_marks.extend(cached_loot)
                else:
                    cached_loot = []
                return extra_marks

            if not enabled:
                sidebar_open = right_sidebar_open(pixels)
                need_hud = (hud_enabled.is_set() or timers_enabled.is_set() or loot_on) and not sidebar_open
                hud_marks = read_hud(pixels, sidebar_open=False) if need_hud else []
                markers = list(hud_marks) if hud_enabled.is_set() and not sidebar_open else []
                if timers_enabled.is_set() and not sidebar_open and hud_marks:
                    markers.append(timer_marker(width, height))
                helpers_gray = gray_frame() if bag_on else None
                markers.extend(collect_screen_helpers(
                    bool(hud_marks) and not sidebar_open,
                    sidebar_open=sidebar_open,
                    minimap_matched=False,
                    gray=helpers_gray,
                ))
                publish(window, bounds, markers, "worms_disabled", count)
                stopping.wait(max(0, HELPERS_INTERVAL - (time.monotonic() - started)))
                continue
            full = gray_frame()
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
                    if kind in {"world_event", "cellar", "seasonal"}:
                        world_zoom = lock_scale * sx * (REGION_SCALE.get(region, 14.4) / 14.4)
                        if world_zoom < WORLD_DETAIL_MIN_ZOOM:
                            continue
                    markers.append((x * sx, y * sy, radius, ("map", kind, region)))
                dungeon_size = overlay_px(height, 10.5, floor=10)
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
                sidebar_open = right_sidebar_open(pixels)
                need_hud = (hud_enabled.is_set() or timers_enabled.is_set() or loot_on) and not sidebar_open
                hud_marks = read_hud(pixels, sidebar_open=False) if need_hud else []
                if hud_enabled.is_set() and not sidebar_open:
                    markers.extend(hud_marks)
                if timers_enabled.is_set() and not sidebar_open and (hud_marks or match):
                    markers.append(timer_marker(width, height))
                markers.extend(collect_screen_helpers(
                    bool(hud_marks) and not sidebar_open,
                    sidebar_open=sidebar_open,
                    minimap_matched=bool(match),
                    gray=full,
                ))
            else:
                sidebar_tab_streak = 0
                last_sidebar_tab = None
            publish(window, bounds, markers, status, count, map_count)
            stopping.wait(max(0, FRAME_INTERVAL - (time.monotonic() - started)))


class Overlay:
    def __init__(self, _root=None):
        self.surface = LayeredCanvas()
        self.bounds = None
        self.visible = False
        self._has_content = False

    def close(self):
        self.surface.close()

    def _draw_timers(self, x, y, size, max_width, entries):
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
        # Shrink font slightly if needed so all badges stay on one tight row above the difficulty icon.
        fit_size = size
        while fit_size > 7:
            pad_x = max(3, round(fit_size * .35))
            gap_x = max(3, round(fit_size * .35))
            widths = [self.surface.measure_text(text, fit_size)[0] + 2 * pad_x for _k, text, _s in entries]
            total_w = sum(widths) + gap_x * max(0, len(widths) - 1)
            if total_w <= max_width:
                break
            fit_size -= 1
        pad_x = max(3, round(fit_size * .35))
        pad_y = max(1, round(fit_size * .14))
        gap_x = max(3, round(fit_size * .35))
        line_height = fit_size + 2 * pad_y + 2
        cursor_x = x
        for kind, text, state in entries:
            text_w, _ = self.surface.measure_text(text, fit_size)
            badge_w = text_w + 2 * pad_x
            color = "#8f857c" if state == "muted" else colors.get((kind, state), "#e8d8be")
            outline = "#7d5533" if state in {"active", "urgent"} else "#4c3e32"
            self.surface.draw_rect(
                cursor_x, y, cursor_x + badge_w, y + line_height,
                fill="#141010", outline=outline, width=1,
            )
            tx, ty = cursor_x + pad_x, y + pad_y + 1
            self.surface.draw_text(tx + 1, ty + 1, text, "#0f0b0a", fit_size, anchor="nw")
            self.surface.draw_text(tx, ty, text, color, fit_size, anchor="nw")
            cursor_x += badge_w + gap_x

    def _draw_map_marker(self, x, y, radius, kind):
        if kind == "chest_mystery":
            pts = (x, y - radius, x + radius, y, x, y + radius, x - radius, y)
            self.surface.draw_polygon(pts, outline="#332005", width=4)
            self.surface.draw_polygon(pts, outline="#ffd24d", width=2)
            self.surface.draw_oval(x - 2, y - 2, x + 2, y + 2, fill="#fff7cc")
            return
        if kind == "chest_steel":
            r = radius * .85
            self.surface.draw_rect(x - r, y - r, x + r, y + r, outline="#2b1203", width=4)
            self.surface.draw_rect(x - r, y - r, x + r, y + r, outline="#ff8c38", width=2)
            self.surface.draw_oval(x - 2, y - 2, x + 2, y + 2, fill="#ffe0c2")
            return
        if kind == "helltide_event":
            r = radius * .95
            pts = (x, y - radius, x + r, y + radius * .8, x - r, y + radius * .8)
            self.surface.draw_polygon(pts, outline="#072430", width=4)
            self.surface.draw_polygon(pts, outline="#54d6ff", width=2)
            return
        if kind == "ritual":
            pts = (x, y - radius, x + radius, y, x, y + radius, x - radius, y)
            self.surface.draw_polygon(pts, outline="#2e060a", width=4)
            self.surface.draw_polygon(pts, outline="#ff4d5a", width=2)
            dot = max(2, round(radius * .28))
            self.surface.draw_oval(x - dot, y - dot, x + dot, y + dot, fill="#ffd6d9")
            return
        if kind == "world_event":
            inner = max(2, radius - 1)
            self.surface.draw_oval(x - radius, y - radius, x + radius, y + radius, outline="#102330", width=4)
            self.surface.draw_oval(x - inner, y - inner, x + inner, y + inner, outline="#7cb8ff", width=2)
            return
        if kind == "cellar":
            r = radius * .78
            self.surface.draw_rect(x - r, y - r, x + r, y + r, outline="#0b261d", width=4)
            self.surface.draw_rect(x - r, y - r, x + r, y + r, outline="#5ce0a8", width=2)
            return
        if kind == "seasonal":
            r = radius * .95
            pts = (
                x, y - radius,
                x + r * .7, y - r * .35,
                x + r, y + r * .2,
                x + r * .45, y + radius,
                x - r * .45, y + radius,
                x - r, y + r * .2,
                x - r * .7, y - r * .35,
            )
            self.surface.draw_polygon(pts, outline="#2a1a08", width=4)
            self.surface.draw_polygon(pts, outline="#f0c35a", width=2)
            self.surface.draw_oval(x - 2, y - 2, x + 2, y + 2, fill="#ffe9b0")
            return
        inner = radius - 1
        self.surface.draw_oval(x - radius, y - radius, x + radius, y + radius, outline="#220b26", width=4)
        self.surface.draw_oval(x - inner, y - inner, x + inner, y + inner, outline="#ef76ff", width=2)
        self.surface.draw_oval(x - 2, y - 2, x + 2, y + 2, fill="#fff4ff")

    def _draw_dungeon_aspect(self, x, y, size, label, highlighted):
        pad_x = max(4, round(size * .35))
        pad_y = max(2, round(size * .18))
        text_w, _ = self.surface.measure_text(label, size)
        box_w = text_w + 2 * pad_x
        box_h = size + 2 * pad_y + 3
        top_y = y + max(8, round(size * .9))
        left_x = x - box_w / 2
        if highlighted:
            fill, outline, width, fg = "#172613", "#76e86b", 2, "#a3ff94"
        else:
            fill, outline, width, fg = "#141110", "#4b4238", 1, "#d8cfc4"
        self.surface.draw_rect(left_x, top_y, left_x + box_w, top_y + box_h, fill=fill, outline=outline, width=width)
        self.surface.draw_text(x + 1, top_y + pad_y + 2, label, "#0d0a09", size, anchor="n")
        self.surface.draw_text(x, top_y + pad_y + 1, label, fg, size, anchor="n")

    def _draw_conflict_banner(self, x, y, size, text):
        pad_x = max(6, round(size * .5))
        pad_y = max(3, round(size * .25))
        text_w, _ = self.surface.measure_text(text, size)
        box_w = text_w + 2 * pad_x
        box_h = size + 2 * pad_y + 4
        self.surface.draw_rect(x, y, x + box_w, y + box_h, fill="#2b0e10", outline="#ff5c5c", width=2)
        self.surface.draw_text(x + pad_x + 1, y + pad_y + 2, text, "#120607", size, anchor="nw")
        self.surface.draw_text(x + pad_x, y + pad_y + 1, text, "#ff9e9e", size, anchor="nw")

    def _draw_paragon_plan(self, x_right, y_top, size, lines):
        pad_x = max(8, round(size * .7))
        pad_y = max(6, round(size * .5))
        row_gap = max(4, round(size * .35))
        line_h = round(size * 1.25)

        rot_lines = []
        pair_items = []
        for line in lines:
            matched = re.match(r"^(\d+[、.]\s*)(.+?)\s+-\s+(.+)$", line)
            if matched:
                pair_items.append(matched.groups())
            else:
                rot_lines.append(line)

        rot_w = max((self.surface.measure_text(line, size)[0] for line in rot_lines), default=0)
        cols = 1 if pair_items else 0
        pair_rows = len(pair_items)
        col_gap = max(14, round(size * 1.35))
        sep_w = self.surface.measure_text(" - ", size)[0] if pair_items else 0

        col_left_w = []
        col_right_w = []
        col_total_w = []
        for col in range(cols):
            items_in_col = [pair_items[i] for i in range(len(pair_items)) if i % cols == col]
            lw = max((self.surface.measure_text(f"{num}{left}", size)[0] for num, left, _r in items_in_col), default=0)
            rw = max((self.surface.measure_text(right, size)[0] for _n, _l, right in items_in_col), default=0)
            col_left_w.append(lw)
            col_right_w.append(rw)
            col_total_w.append(lw + sep_w + rw)

        table_w = sum(col_total_w) + col_gap * max(0, cols - 1)
        box_w = pad_x * 2 + max(rot_w, table_w)

        rot_h = len(rot_lines) * line_h + max(0, len(rot_lines) - 1) * row_gap
        sec_gap = max(7, round(size * .65)) if (rot_lines and pair_items) else 0
        pair_h = pair_rows * line_h + max(0, pair_rows - 1) * row_gap
        box_h = pad_y * 2 + rot_h + sec_gap + pair_h

        left = x_right - box_w
        self.surface.draw_rect(left, y_top, x_right, y_top + box_h, fill="#D8141010", outline="#7d5533", width=1)
        tx = left + pad_x
        cursor_y = y_top + pad_y
        for idx, line in enumerate(rot_lines):
            ty = cursor_y + idx * (line_h + row_gap)
            self.surface.draw_text(tx + 1, ty + 1, line, "#0f0b0a", size, anchor="nw")
            self.surface.draw_text(tx, ty, line, "#ffb347", size, anchor="nw")

        if pair_items:
            if rot_lines:
                div_y = cursor_y + rot_h + sec_gap * 0.5
                self.surface.draw_rect(tx, div_y, x_right - pad_x, div_y + 1, fill="#5c432d")
            table_y = cursor_y + rot_h + sec_gap
            col_offsets = []
            cx = tx
            for w_col in col_total_w:
                col_offsets.append(cx)
                cx += w_col + col_gap
            for idx, (num, left_name, right_glyph) in enumerate(pair_items):
                row = idx // cols
                col = idx % cols
                bx = col_offsets[col]
                by = table_y + row * (line_h + row_gap)
                left_txt = f"{num}{left_name}"
                self.surface.draw_text(bx + 1, by + 1, left_txt, "#0f0b0a", size, anchor="nw")
                self.surface.draw_text(bx, by, left_txt, "#ffd266", size, anchor="nw")
                sx = bx + col_left_w[col]
                self.surface.draw_text(sx, by, " - ", "#a8998a", size, anchor="nw")
                gx = sx + sep_w
                glyph_color = "#7a7068" if right_glyph in {"无", "None"} else "#8be0ff"
                self.surface.draw_text(gx + 1, by + 1, right_glyph, "#0f0b0a", size, anchor="nw")
                self.surface.draw_text(gx, by, right_glyph, glyph_color, size, anchor="nw")

    def _draw_world_legend(self, x, y, size, entries):
        cols = 2 if len(entries) > 2 else 1
        rows = (len(entries) + cols - 1) // cols
        pad_x = max(6, round(size * .58))
        pad_y = max(4, round(size * .40))
        row_gap = max(2, round(size * .22))
        col_gap = max(7, round(size * .72))
        icon_r = max(4.0, size * .42)
        icon_col_w = round(icon_r * 2 + max(5, size * .45))
        row_h = max(round(size * 1.25), round(icon_r * 2 + 2))
        col_widths = []
        for col in range(cols):
            col_entries = [entries[idx] for idx in range(len(entries)) if idx // rows == col]
            max_label_w = max((self.surface.measure_text(label, size)[0] for _kind, label in col_entries), default=0)
            col_widths.append(icon_col_w + max_label_w)
        col_offsets = []
        cursor_x = x + pad_x
        for col_w in col_widths:
            col_offsets.append(cursor_x)
            cursor_x += col_w + col_gap
        box_w = pad_x * 2 + sum(col_widths) + col_gap * max(0, cols - 1)
        box_h = pad_y * 2 + rows * row_h + max(0, rows - 1) * row_gap
        self.surface.draw_rect(x, y, x + box_w, y + box_h, fill="#D8141010", outline="#6E5A46", width=1)
        for idx, (kind, label) in enumerate(entries):
            col = idx // rows
            row = idx % rows
            col_x = col_offsets[col]
            cy = y + pad_y + row * (row_h + row_gap) + row_h * 0.5
            cx = col_x + icon_r
            if kind in {"dungeon", "dungeon_build"}:
                bw, bh = icon_r * 2.1, icon_r * 1.35
                if kind == "dungeon_build":
                    fill, outline, bar = "#172613", "#76e86b", "#a3ff94"
                else:
                    fill, outline, bar = "#141110", "#4b4238", "#d8cfc4"
                self.surface.draw_rect(cx - bw * .5, cy - bh * .5, cx + bw * .5, cy + bh * .5,
                                       fill=fill, outline=outline, width=1.5)
                self.surface.draw_rect(cx - bw * .3, cy - bh * .14, cx + bw * .3, cy + bh * .14, fill=bar)
            else:
                self._draw_map_marker(cx, cy, icon_r, kind)
            tx = col_x + icon_col_w
            self.surface.draw_text(tx + 1, cy + 1, label, "#0f0b0a", size, anchor="w")
            self.surface.draw_text(tx, cy, label, "#efe7dc", size, anchor="w")

    def _draw_vendor_hits(self, x, y, size, title, lines, colors):
        pad_x = max(6, round(size * .45))
        pad_y = max(3, round(size * .22))
        gap = max(2, round(size * .18))
        widths = [self.surface.measure_text(title, size)[0]]
        widths.extend(self.surface.measure_text(line, size)[0] for line in lines)
        box_w = max(widths) + 2 * pad_x
        box_h = pad_y * 2 + size + 2 + (size + gap) * len(lines)
        self.surface.draw_rect(x, y, x + box_w, y + box_h, fill="#E4141010", outline="#f0c35a", width=2)
        self.surface.draw_text(x + pad_x, y + pad_y, title, "#f0c35a", size, anchor="nw")
        cursor_y = y + pad_y + size + 2
        for index, line in enumerate(lines):
            color = colors[index] if index < len(colors) else "#ffd24d"
            self.surface.draw_text(x + pad_x, cursor_y, line, color, size, anchor="nw")
            cursor_y += size + gap

    def _draw_sidebar_build(self, width, height, size, tab_kind, panel_data, tooltip_box=None):
        if not isinstance(panel_data, dict):
            return

        def _overlaps_tooltip(px0, py0, px1, py1):
            if not tooltip_box:
                return False
            bx, by, bw, bh = tooltip_box
            return not (px1 < bx - 6 or px0 > bx + bw + 6 or py1 < by - 6 or py0 > by + bh + 6)

        def _fit_text_size(text, base_size, max_w, min_size):
            cur = base_size
            while cur > min_size and self.surface.measure_text(text, cur)[0] > max_w:
                cur -= 1
            return cur

        if tab_kind == "equip":
            left_rows = panel_data.get("left") or ()
            right_rows = panel_data.get("right") or ()
            if not left_rows and not right_rows:
                return
            rarity_colors = {
                "mythic": ("#ef76ff", "#f49bff"),
                "unique": ("#ffd266", "#ffd87d"),
                "legendary": ("#ff8c2b", "#ff9e42"),
                "empty": ("#4a423b", "#6e655d"),
            }
            sub_size = max(7, round(size * .86))
            min_f1 = max(7, round(size * .72))
            min_f2 = max(6, round(sub_size * .75))
            pad_x = max(5, round(size * .45))
            pad_y = max(3, round(size * .30))
            bar_w = max(2, round(size * .22))
            bar_gap = max(4, round(size * .32))
            max_text_w = max(48, round(height * .086))

            def _compact_gem(slot_lbl, gem_line):
                prefix = f"{slot_lbl} · "
                return gem_line[len(prefix):] if gem_line.startswith(prefix) else gem_line

            def _draw_slot_pill(anchor_x, cy, row, align_right=False):
                slot_lbl, line1, gem_line, rarity = row
                if rarity == "empty":
                    return
                gem_txt = _compact_gem(slot_lbl, gem_line)
                f1 = _fit_text_size(line1, size, max_text_w, min_f1)
                f2 = _fit_text_size(gem_txt, sub_size, max_text_w, min_f2)
                w1, h1 = self.surface.measure_text(line1, f1)
                w2, h2 = self.surface.measure_text(gem_txt, f2)
                line_h1 = max(round(f1 * 1.20), h1)
                line_h2 = max(round(f2 * 1.18), h2)
                pill_w = pad_x * 2 + bar_w + bar_gap + max(w1, w2)
                pill_h = pad_y * 2 + line_h1 + line_h2 + 2
                px0 = (anchor_x - pill_w) if align_right else anchor_x
                px1 = px0 + pill_w
                py0 = round(cy - pill_h * 0.5)
                py1 = py0 + pill_h
                if _overlaps_tooltip(px0, py0, px1, py1):
                    return
                bar_col, text_col = rarity_colors.get(rarity, ("#c7beb5", "#e8dfd6"))
                self.surface.draw_rect(px0, py0, px1, py1, fill="#CC110E0D", outline="#4A3D32", width=1)
                bx0 = (px1 - pad_x - bar_w) if align_right else (px0 + pad_x * .6)
                self.surface.draw_rect(bx0, py0 + pad_y, bx0 + bar_w, py1 - pad_y, fill=bar_col)
                tx = (px0 + pad_x) if align_right else (bx0 + bar_w + bar_gap)
                if gem_txt in {"无镶嵌", "No gem", slot_lbl}:
                    gem_col = "#8e847b"
                elif " + " in gem_txt:
                    gem_col = "#9be3ff"
                else:
                    gem_col = "#d6e8c8"
                ty1 = py0 + pad_y
                ty2 = ty1 + line_h1 + 1
                self.surface.draw_text(tx + 1, ty1 + 1, line1, "#0f0b0a", f1, anchor="nw")
                self.surface.draw_text(tx, ty1, line1, text_col, f1, anchor="nw")
                self.surface.draw_text(tx + 1, ty2 + 1, gem_txt, "#0f0b0a", f2, anchor="nw")
                self.surface.draw_text(tx, ty2, gem_txt, gem_col, f2, anchor="nw")

            left_x = round(width - height * .360)
            for y_frac, row in zip((.113, .201, .283, .372, .459, .557), left_rows):
                _draw_slot_pill(left_x, round(height * y_frac), row, align_right=False)

            right_x = round(width - height * .088)
            for y_frac, row in zip((.206, .292, .379, .557), right_rows):
                _draw_slot_pill(right_x, round(height * y_frac), row, align_right=True)
            return

        if tab_kind == "talisman":
            talismans = panel_data.get("talismans") or ()
            if not talismans:
                return
            t_size = max(7, round(size * .86))
            min_ts = max(6, round(t_size * .72))
            pad_x = max(5, round(t_size * .42))
            pad_y = max(2, round(t_size * .22))
            max_w = max(52, round(height * .102))

            def _wrap_charm(text, is_center=False):
                text = str(text or "").strip()
                if not text:
                    return ()
                if any(ord(ch) > 127 for ch in text):
                    limit = 9 if is_center else 6
                    return (text,) if len(text) <= limit else (text[:limit], text[limit:limit * 2])
                limit = 15 if is_center else 11
                if len(text) <= limit or " " not in text:
                    return (text,)
                words = text.split()
                mid = len(words) // 2
                return (" ".join(words[:mid]), " ".join(words[mid:]))

            quality_colors = {
                "mythic": "#ef76ff",
                "set": "#48e660",
                "unique": "#ffd29d",
                "legendary": "#ff9438",
                "rare": "#ffe45e",
                "magic": "#6ea8ff",
            }
            anchors = (
                (width - height * .326, height * .398),
                (width - height * .326, height * .270),
                (width - height * .203, height * .338),
                (width - height * .203, height * .483),
                (width - height * .326, height * .548),
                (width - height * .450, height * .488),
                (width - height * .450, height * .342),
            )
            for idx, ((name, quality), (cx, y0)) in enumerate(zip(talismans[:7], anchors)):
                lines = _wrap_charm(name, is_center=(idx == 0))
                if not lines:
                    continue
                fs = min(_fit_text_size(ln, t_size, max_w, min_ts) for ln in lines)
                widths_heights = [self.surface.measure_text(ln, fs) for ln in lines]
                text_w = max(wh[0] for wh in widths_heights)
                line_h = max(round(fs * 1.15), max(wh[1] for wh in widths_heights))
                pill_w = text_w + pad_x * 2
                pill_h = len(lines) * line_h + pad_y * 2
                px0 = round(cx - pill_w * 0.5)
                py0 = round(y0)
                if _overlaps_tooltip(px0, py0, px0 + pill_w, py0 + pill_h):
                    continue
                col = quality_colors.get(str(quality or "").strip().lower(), "#d8cfc4")
                self.surface.draw_rect(px0, py0, px0 + pill_w, py0 + pill_h, fill="#D8120F0E", outline=col, width=1)
                for ln_idx, ln in enumerate(lines):
                    ly = py0 + pad_y + ln_idx * line_h
                    self.surface.draw_text(cx + 1, ly + 1, ln, "#0f0b0a", fs, anchor="n")
                    self.surface.draw_text(cx, ly, ln, col, fs, anchor="n")

    def render(self, bounds, markers):
        if not bounds:
            if self.visible:
                self.surface.hide()
                self.visible = False
            self._has_content = False
            self.bounds = None
            return
        self.surface.ensure_surface(bounds[2], bounds[3])
        if not markers:
            if self.visible and (self._has_content or bounds != self.bounds):
                self.surface.clear()
                self.surface.present(*bounds)
                if bounds != self.bounds:
                    self.surface.ensure_topmost()
            self._has_content = False
            self.bounds = bounds
            return
        self.surface.clear()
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
                    if rank[0][0] == "legend":
                        entries = rank[0][1]
                        if entries:
                            self._draw_world_legend(x, y, radius, entries)
                        continue
                    if rank[0][0] == "paragon_plan":
                        lines = rank[0][1]
                        if lines:
                            self._draw_paragon_plan(x, y, radius, lines)
                        continue
                    if rank[0][0] == "sidebar_build":
                        _, tab_kind, panel_data, tooltip_box = rank[0]
                        self._draw_sidebar_build(x, y, radius, tab_kind, panel_data, tooltip_box)
                        continue
                    if rank[0][0] == "tooltip_badge":
                        _, text, color = rank[0]
                        pad_x = max(6, round(radius * .55))
                        pad_y = max(3, round(radius * .28))
                        text_w, _ = self.surface.measure_text(text, radius)
                        box_w = text_w + 2 * pad_x
                        box_h = radius + 2 * pad_y + 4
                        self.surface.draw_rect(x, y, x + box_w, y + box_h, fill="#E4141010", outline=color, width=2)
                        self.surface.draw_text(x + pad_x + 1, y + pad_y + 2, text, "#0f0b0a", radius, anchor="nw")
                        self.surface.draw_text(x + pad_x, y + pad_y + 1, text, color, radius, anchor="nw")
                        continue
                    if rank[0][0] == "vendor_hits":
                        _, title, lines, colors = rank[0]
                        self._draw_vendor_hits(x, y, radius, title, lines, colors)
                        continue
                    if rank[0][0] == "bag_grey":
                        _, bw, bh = rank[0]
                        self.surface.draw_rect(x, y, x + bw, y + bh, fill="#AD060608", outline="#5a504a", width=1)
                        continue
                    if rank[0][0] == "bag_badge":
                        _, bw, bh, color, short = rank[0]
                        self.surface.draw_rect(x, y, x + bw, y + bh, outline=color, width=2)
                        tw, _ = self.surface.measure_text(short, radius)
                        pill_w = tw + 6
                        pill_h = radius + 4
                        self.surface.draw_rect(x, y, x + pill_w, y + pill_h, fill="#DC141010", outline=color, width=1)
                        self.surface.draw_text(x + 3, y + 1, short, color, radius, anchor="nw")
                        continue
                    if rank[0][0] == "icon_label":
                        _, color, text = rank[0]
                        tw, _ = self.surface.measure_text(text, radius)
                        pill_w = tw + 6
                        pill_h = radius + 4
                        self.surface.draw_rect(x, y, x + pill_w, y + pill_h, fill="#DC141010", outline=color, width=1)
                        self.surface.draw_text(x + 3, y + 1, text, color, radius, anchor="nw")
                        continue
                    if rank[0][0] == "icon_watch":
                        _, bw, bh = rank[0]
                        self.surface.draw_rect(x, y, x + bw, y + bh, outline="#ffd54a", width=3)
                        continue
                    if rank[0][0] == "loot":
                        _, bw, bh, color, _kind = rank[0]
                        self.surface.draw_rect(x, y, x + bw, y + bh, outline=color, width=2)
                        continue
                    if rank[0][0] == "timers":
                        _, max_width, entries = rank[0]
                        if entries:
                            self._draw_timers(x, y, radius, max_width, entries)
                        continue
                    kind, value = rank[0]
                    if kind == "experience":
                        text = f"{value} %"
                        self.surface.draw_text(x + 1, y + 1, text, "#0d0a09", radius, anchor="w")
                        self.surface.draw_text(x, y, text, "#f0ede6", radius, anchor="w")
                        continue
                    color = {"life": "#ffb0aa", "resource": "#d2eaff"}[kind]
                    text = f"{value}%"
                    self.surface.draw_text(x + 1, y + 2, text, "#151013", radius)
                    self.surface.draw_text(x, y, text, color, radius)
                    continue
                if rank[0] == "paragon":
                    self.surface.draw_rect(x - radius, y - radius, x + radius, y + radius, outline="#65e5ff", width=3)
                    continue
                self.surface.draw_rect(x - radius, y - radius, x + radius, y + radius, outline="#ffca65", width=3)
                self.surface.draw_text(x + radius + 5, y - radius, str(rank[0]), "#ffca65", 16, anchor="w")
                continue
            inner = radius - 1
            self.surface.draw_oval(x - radius, y - radius, x + radius, y + radius, outline="#220b26", width=4)
            self.surface.draw_oval(x - inner, y - inner, x + inner, y + inner, outline="#ef76ff", width=2)
            self.surface.draw_oval(x - 2, y - 2, x + 2, y + 2, fill="#fff4ff")
        self.surface.present(*bounds)
        if not self.visible:
            self.surface.show()
            self.visible = True
        elif bounds != self.bounds:
            self.surface.ensure_topmost()
        self.bounds = bounds
        self._has_content = True


def asset_path(name):
    """Return the path to a bundled asset file."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "assets" / name


def apply_window_icon(root):
    """Set the application window icon and return the UI logo image if available."""
    ico = asset_path("logo.ico")
    if ico.is_file():
        try:
            root.iconbitmap(str(ico))
        except tk.TclError:
            logging.warning("Could not apply window iconbitmap", exc_info=True)
    ui_png = asset_path("logo-ui.png")
    if not ui_png.is_file():
        return None
    try:
        photo = tk.PhotoImage(master=root, file=str(ui_png))
        root.iconphoto(True, photo)
        root._icon_photo = photo
        return photo
    except tk.TclError:
        logging.warning("Could not apply window iconphoto", exc_info=True)
        return None


def make_collapsible_section(parent, expanded, *, on_change=None, padx=14, pady=(8, 0), body_padding=(8, 4, 8, 6)):
    """Build a clickable header + body frame. Returns (title_label, body, sync)."""
    outer = ttk.Frame(parent)
    outer.pack(fill="x", padx=padx, pady=pady)
    header = ttk.Frame(outer)
    header.pack(fill="x")
    arrow = ttk.Label(header, width=2, cursor="hand2")
    arrow.pack(side="left")
    title = ttk.Label(header, cursor="hand2")
    title.pack(side="left", fill="x", expand=True)
    body = ttk.Frame(outer, padding=body_padding)

    def sync():
        if expanded.get():
            if not body.winfo_manager():
                body.pack(fill="x", pady=(2, 0))
            arrow.configure(text="▼")
        else:
            body.pack_forget()
            arrow.configure(text="▶")

    def toggle(_event=None):
        expanded.set(not expanded.get())
        sync()
        if on_change is not None:
            on_change()

    for widget in (arrow, title):
        widget.bind("<Button-1>", toggle)
    sync()
    return title, body, sync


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
        with closing(MapTracker(load_maps())) as probe_tracker:
            gray = read_image(args.probe)
            factor = min(1, 1152 / gray.shape[1], 850 / gray.shape[0])
            if factor < 1:
                gray = cv2.resize(gray, None, fx=factor, fy=factor, interpolation=cv2.INTER_AREA)
            locks = probe_tracker.find(gray, time.monotonic())
            print({name: len(lock.screen) for name, lock in locks.items()})
        return

    set_dpi(-4)
    root = tk.Tk()
    apply_window_icon(root)
    dpi_scale = ui_dpi_scale(root)
    try:
        default_linespace = tkfont.nametofont("TkDefaultFont", root=root).metrics("linespace")
    except tk.TclError:
        default_linespace = round(16 * dpi_scale)
    ttk.Style(root).configure(
        "Treeview",
        rowheight=max(round(24 * dpi_scale), default_linespace + round(8 * dpi_scale)),
    )
    legend_icons = build_legend_icons(root, size=max(22, round(20 * dpi_scale)))
    root._legend_icons = legend_icons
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
    # Plain flag for the worker thread — do not call Tk StringVar from non-UI threads.
    english_ui = {"value": language.get() == "English"}
    # Two feature columns + icons + section chrome + scrollbar must fit on 1K–4K DPI.
    GRID_PADX = round(6 * dpi_scale)
    GRID_PADY = round(4 * dpi_scale)
    GRID_MIN_COL = round(268 * dpi_scale)
    col_gap = round(20 * dpi_scale)
    SECTION_X = round(14 * dpi_scale) * 2 + round(8 * dpi_scale) * 2
    SCROLL_RESERVE = round(20 * dpi_scale)
    CONTROL_W = max(
        round(600 * dpi_scale),
        2 * GRID_MIN_COL + col_gap + 4 * GRID_PADX + SECTION_X + SCROLL_RESERVE,
    )
    CONTROL_H = round(660 * dpi_scale)
    MIN_W = max(round(520 * dpi_scale), CONTROL_W - round(40 * dpi_scale))
    MIN_H = round(420 * dpi_scale)
    content = ttk.Frame(root)
    content.pack(fill="both", expand=True)
    menubar = tk.Menu(root)
    file_menu = tk.Menu(menubar, tearoff=0)
    help_menu = tk.Menu(menubar, tearoff=0)
    language_menu = tk.Menu(file_menu, tearoff=0)
    root.config(menu=menubar)

    left_host = ttk.Frame(content)
    left_host.pack(side="left", fill="both", expand=True)
    left_canvas = tk.Canvas(left_host, highlightthickness=0, borderwidth=0)
    left_scroll = ttk.Scrollbar(left_host, orient="vertical", command=left_canvas.yview)
    left_canvas.configure(yscrollcommand=left_scroll.set)
    left_scroll.pack(side="right", fill="y")
    left_canvas.pack(side="left", fill="both", expand=True)
    main_panel = ttk.Frame(left_canvas, padding=(0, 0, round(4 * dpi_scale), round(4 * dpi_scale)))
    main_window_id = left_canvas.create_window((0, 0), window=main_panel, anchor="nw")

    def sync_left_scroll(_event=None):
        left_canvas.configure(scrollregion=left_canvas.bbox("all"))
        width = left_canvas.winfo_width()
        req = main_panel.winfo_reqwidth()
        if width > 1:
            # Never squeeze the two-column grid below its natural width (clips right-side icons).
            left_canvas.itemconfigure(main_window_id, width=max(width, req))

    def on_left_mousewheel(event):
        if getattr(event, "delta", 0):
            left_canvas.yview_scroll(int(-event.delta / 120), "units")
        elif getattr(event, "num", None) == 4:
            left_canvas.yview_scroll(-1, "units")
        elif getattr(event, "num", None) == 5:
            left_canvas.yview_scroll(1, "units")
        return "break"

    def bind_left_wheel(_event=None):
        left_canvas.bind_all("<MouseWheel>", on_left_mousewheel)
        left_canvas.bind_all("<Button-4>", on_left_mousewheel)
        left_canvas.bind_all("<Button-5>", on_left_mousewheel)

    def unbind_left_wheel(_event=None):
        left_canvas.unbind_all("<MouseWheel>")
        left_canvas.unbind_all("<Button-4>")
        left_canvas.unbind_all("<Button-5>")

    main_panel.bind("<Configure>", sync_left_scroll)
    left_canvas.bind("<Configure>", sync_left_scroll)
    left_host.bind("<Enter>", bind_left_wheel)
    left_host.bind("<Leave>", unbind_left_wheel)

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
        prefs["seasonal_layer_enabled"] = bool(seasonal_checked.get())
        prefs["dungeon_aspects_enabled"] = bool(dungeon_aspects_checked.get())
        prefs["only_build_aspects"] = bool(only_build_aspects_checked.get())
        prefs["hide_unlocked_aspects"] = bool(hide_unlocked_checked.get())
        prefs["hud_enabled"] = bool(hud_checked.get())
        prefs["timers_enabled"] = bool(timers_checked.get())
        prefs["timer_helltide"] = bool(timer_helltide.get())
        prefs["timer_boss"] = bool(timer_boss.get())
        prefs["timer_legion"] = bool(timer_legion.get())
        prefs["hover_inspect_enabled"] = bool(hover_inspect_checked.get())
        prefs["vendor_inspect_enabled"] = bool(vendor_inspect_checked.get())
        prefs["bag_grid_enabled"] = bool(bag_grid_checked.get())
        prefs["loot_alert_enabled"] = bool(loot_alert_checked.get())
        prefs["sidebar_build_enabled"] = bool(sidebar_build_checked.get())
        prefs["hotkeys_enabled"] = bool(hotkeys_checked.get())
        prefs["hotkey_toggle_overlay"] = hotkey_specs["toggle_overlay"]
        prefs["hotkey_toggle_map"] = hotkey_specs["toggle_map"]
        prefs["hotkey_force_scan"] = hotkey_specs["force_scan"]
        prefs["section_features_expanded"] = bool(features_expanded.get())
        prefs["section_layers_expanded"] = bool(layers_expanded.get())
        prefs["section_hotkeys_expanded"] = bool(hotkeys_expanded.get())
        save_settings(settings_path, prefs)

    features_expanded = tk.BooleanVar(value=bool(prefs.get("section_features_expanded", True)))
    layers_expanded = tk.BooleanVar(value=bool(prefs.get("section_layers_expanded", True)))
    hotkeys_expanded = tk.BooleanVar(value=bool(prefs.get("section_hotkeys_expanded", True)))
    hotkeys_checked = tk.BooleanVar(value=bool(prefs.get("hotkeys_enabled", True)))
    hotkey_specs = {}
    for key, fallback in DEFAULT_BINDINGS.items():
        raw = prefs.get(f"hotkey_{key}", fallback)
        try:
            hotkey_specs[key] = normalize_hotkey(raw)
        except ValueError:
            hotkey_specs[key] = fallback

    resolve_hotkey_conflicts(hotkey_specs)

    def lock_left_column(width=None):
        """Keep the feature pane at a stable width so the build panel cannot squeeze it."""
        target = int(width if width is not None else CONTROL_W)
        left_host.configure(width=target)
        left_host.pack_propagate(False)
        left_canvas.configure(width=max(1, target - left_scroll.winfo_reqwidth()))

    def unlock_left_column():
        left_host.pack_propagate(True)

    def measure_control_size():
        """Fit the control window to content on 1K–4K DPI without clipping icons."""
        root.update_idletasks()
        scroll_w = max(left_scroll.winfo_reqwidth(), SCROLL_RESERVE)
        margin = round(16 * dpi_scale)
        need_w = max(CONTROL_W, main_panel.winfo_reqwidth() + scroll_w + margin)
        need_h = max(CONTROL_H, main_panel.winfo_reqheight() + round(56 * dpi_scale))
        screen_w = max(CONTROL_W, root.winfo_screenwidth() - round(48 * dpi_scale))
        screen_h = max(CONTROL_H, root.winfo_screenheight() - round(96 * dpi_scale))
        return min(need_w, screen_w), min(need_h, screen_h)

    def apply_default_window_size():
        unlock_left_column()
        need_w, need_h = measure_control_size()
        root.minsize(min(MIN_W, need_w), MIN_H)
        root.geometry(f"{need_w}x{need_h}")
        root.after_idle(sync_left_scroll)

    def after_section_toggle():
        persist_settings()
        root.update_idletasks()
        sync_left_scroll()

    # Fixed control-panel grid contract (future rows must follow this):
    # - Features / map layers: 2 content columns + 1 spacer, uniform column widths
    # - Each feature/layer cell: [control][text...][optional icon], sticky="ew"
    # - Hotkeys: 3-column table [label | chord button | reset], fixed button widths
    GRID_COLS = 2
    HOTKEY_CHORD_WIDTH = 16
    HOTKEY_RESET_WIDTH = 6
    section_padx = round(14 * dpi_scale)
    section_body_pad = (
        round(8 * dpi_scale), round(4 * dpi_scale), round(8 * dpi_scale), round(6 * dpi_scale),
    )

    def configure_two_column_grid(frame, uniform):
        frame.columnconfigure(0, weight=1, uniform=uniform, minsize=GRID_MIN_COL)
        frame.columnconfigure(1, minsize=col_gap)
        frame.columnconfigure(2, weight=1, uniform=uniform, minsize=GRID_MIN_COL)

    def place_two_column_item(frame, widget, index, *, sticky="ew"):
        row, col = divmod(index, GRID_COLS)
        widget.grid(
            row=row,
            column=0 if col == 0 else 2,
            sticky=sticky,
            padx=GRID_PADX,
            pady=GRID_PADY,
        )

    features_title, features, sync_features = make_collapsible_section(
        main_panel, features_expanded, on_change=after_section_toggle,
        padx=section_padx, pady=(round(10 * dpi_scale), 0), body_padding=section_body_pad,
    )
    configure_two_column_grid(features, "feature")
    map_enabled = threading.Event()
    worms_checked = tk.BooleanVar(value=bool(prefs.get("worms_enabled", True)))
    chest_mystery_checked = tk.BooleanVar(value=bool(prefs.get("chest_mystery_enabled", True)))
    chest_steel_checked = tk.BooleanVar(value=bool(prefs.get("chest_steel_enabled", True)))
    events_checked = tk.BooleanVar(value=bool(prefs.get("helltide_events_enabled", True)))
    rituals_checked = tk.BooleanVar(value=bool(prefs.get("rituals_enabled", True)))
    active_zone_checked = tk.BooleanVar(value=bool(prefs.get("active_zone_only", False)))
    world_events_checked = tk.BooleanVar(value=bool(prefs.get("world_events_enabled", False)))
    cellars_checked = tk.BooleanVar(value=bool(prefs.get("cellars_enabled", False)))
    seasonal_checked = tk.BooleanVar(value=bool(prefs.get("seasonal_layer_enabled", False)))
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
            seasonal_checked.get(),
            dungeon_aspects_checked.get(),
        )):
            map_enabled.set()
        else:
            map_enabled.clear()

    def toggle_map_layer():
        sync_map_enabled()
        persist_settings()

    sync_map_enabled()

    def make_icon_checkbutton(parent, variable, command, icon_key=None):
        cell = ttk.Frame(parent)
        cell.columnconfigure(0, weight=1)
        check = ttk.Checkbutton(cell, variable=variable, command=command)
        check.grid(row=0, column=0, sticky="w")
        icon = legend_icons.get(icon_key) if icon_key else None
        if icon is not None:
            badge = ttk.Label(cell, image=icon, cursor="hand2")
            badge.grid(row=0, column=1, sticky="e", padx=(round(4 * dpi_scale), round(2 * dpi_scale)))
            badge.bind("<Button-1>", lambda _e, target=check: target.invoke())
        return cell, check

    feature_entries = []

    def register_feature(cell_widget, text_widget, text_builder, sticky="ew"):
        idx = len(feature_entries)
        place_two_column_item(features, cell_widget, idx, sticky=sticky)
        feature_entries.append((idx + 1, text_widget, text_builder))

    worms_cell, worms = make_icon_checkbutton(features, worms_checked, toggle_map_layer, "worm")
    register_feature(worms_cell, worms, lambda strings: strings["worms"])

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

    hud_cell, hud_toggle = make_icon_checkbutton(features, hud_checked, toggle_hud, "hud")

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

    timers_cell, timers_toggle = make_icon_checkbutton(features, timers_checked, toggle_timers, "timers")
    timer_helltide = tk.BooleanVar(value=bool(prefs.get("timer_helltide", True)))
    timer_boss = tk.BooleanVar(value=bool(prefs.get("timer_boss", True)))
    timer_legion = tk.BooleanVar(value=bool(prefs.get("timer_legion", True)))
    timer_ht_cell, timer_ht_check = make_icon_checkbutton(features, timer_helltide, persist_settings, "timer_helltide")
    timer_boss_cell, timer_boss_check = make_icon_checkbutton(features, timer_boss, persist_settings, "timer_boss")
    timer_legion_cell, timer_legion_check = make_icon_checkbutton(features, timer_legion, persist_settings, "timer_legion")

    hover_inspect_enabled = threading.Event()
    hover_inspect_checked = tk.BooleanVar(value=bool(prefs.get("hover_inspect_enabled", True)))
    if hover_inspect_checked.get():
        hover_inspect_enabled.set()

    def toggle_hover_inspect():
        if hover_inspect_checked.get():
            hover_inspect_enabled.set()
        else:
            hover_inspect_enabled.clear()
        persist_settings()

    hover_inspect_cell, hover_inspect_check = make_icon_checkbutton(
        features, hover_inspect_checked, toggle_hover_inspect, "inspector"
    )

    vendor_inspect_enabled = threading.Event()
    vendor_inspect_checked = tk.BooleanVar(value=bool(prefs.get("vendor_inspect_enabled", True)))
    if vendor_inspect_checked.get():
        vendor_inspect_enabled.set()

    def toggle_vendor_inspect():
        if vendor_inspect_checked.get():
            vendor_inspect_enabled.set()
        else:
            vendor_inspect_enabled.clear()
        persist_settings()

    vendor_inspect_cell, vendor_inspect_check = make_icon_checkbutton(
        features, vendor_inspect_checked, toggle_vendor_inspect, "vendor"
    )

    bag_grid_enabled = threading.Event()
    bag_grid_checked = tk.BooleanVar(value=bool(prefs.get("bag_grid_enabled", True)))
    if bag_grid_checked.get():
        bag_grid_enabled.set()

    def toggle_bag_grid():
        if bag_grid_checked.get():
            bag_grid_enabled.set()
        else:
            bag_grid_enabled.clear()
        persist_settings()

    bag_grid_cell, bag_grid_check = make_icon_checkbutton(
        features, bag_grid_checked, toggle_bag_grid, "bag_grid"
    )

    loot_alert_enabled = threading.Event()
    loot_alert_checked = tk.BooleanVar(value=bool(prefs.get("loot_alert_enabled", True)))
    if loot_alert_checked.get():
        loot_alert_enabled.set()

    def toggle_loot_alert():
        if loot_alert_checked.get():
            loot_alert_enabled.set()
        else:
            loot_alert_enabled.clear()
        persist_settings()

    loot_alert_cell, loot_alert_check = make_icon_checkbutton(
        features, loot_alert_checked, toggle_loot_alert, "loot_alert"
    )

    sidebar_build_enabled = threading.Event()
    sidebar_build_checked = tk.BooleanVar(value=bool(prefs.get("sidebar_build_enabled", True)))
    if sidebar_build_checked.get():
        sidebar_build_enabled.set()

    def toggle_sidebar_build():
        if sidebar_build_checked.get():
            sidebar_build_enabled.set()
        else:
            sidebar_build_enabled.clear()
        persist_settings()

    sidebar_build_cell, sidebar_build_check = make_icon_checkbutton(
        features, sidebar_build_checked, toggle_sidebar_build, "sidebar_build"
    )

    build_panel = create_build_panel(
        content, language, select_build, CACHE / "build-history.json",
        unlocked_path=unlocked_path, on_build_aspects=select_build_aspects,
    )

    def toggle_build_panel():
        if build_panel.winfo_manager():
            build_panel.pack_forget()
            sync_topmost = getattr(build_panel, "sync_topmost", None)
            if callable(sync_topmost):
                sync_topmost(False)
            left_host.pack_configure(side="left", fill="both", expand=True)
            apply_default_window_size()
        else:
            # Reserve the full control width on the left; grow the window for the build pane.
            lock_left_column(CONTROL_W)
            left_host.pack_configure(side="left", fill="y", expand=False)
            build_panel.pack(side="right", fill="both", expand=True)
            sync_topmost = getattr(build_panel, "sync_topmost", None)
            if callable(sync_topmost):
                sync_topmost(True)
            root.update_idletasks()
            build_w = max(build_panel.winfo_reqwidth(), round(480 * dpi_scale))
            height = max(CONTROL_H, root.winfo_height(), build_panel.winfo_reqheight() + round(80 * dpi_scale))
            # left_host is already CONTROL_W wide (includes scrollbar); do not add scrollbar again.
            total_w = CONTROL_W + build_w
            root.minsize(CONTROL_W + round(360 * dpi_scale), MIN_H)
            root.geometry(f"{total_w}x{height}")
            root.after_idle(lambda: (lock_left_column(CONTROL_W), sync_left_scroll()))
        refresh_language()

    build_cell = ttk.Frame(features)
    build_cell.columnconfigure(0, weight=1)
    build_button = ttk.Button(
        build_cell,
        image=legend_icons.get("builds", ""),
        compound="right",
        padding=(8, 2),
        command=toggle_build_panel,
    )
    build_button.grid(row=0, column=0, sticky="ew")

    # Register features in strict 2-column incremental numbering order (1, 2 / 3, 4 / 5, 6 / 7, ...).
    register_feature(build_cell, build_button, lambda strings: strings["builds_close" if build_panel.winfo_manager() else "builds"])
    register_feature(hud_cell, hud_toggle, lambda strings: strings["hud"])
    register_feature(timers_cell, timers_toggle, lambda strings: strings["timers"])
    register_feature(timer_ht_cell, timer_ht_check, lambda strings: strings["timer_helltide"])
    register_feature(timer_boss_cell, timer_boss_check, lambda strings: strings["timer_boss"])
    register_feature(timer_legion_cell, timer_legion_check, lambda strings: strings["timer_legion"])
    register_feature(hover_inspect_cell, hover_inspect_check, lambda strings: strings["hover_inspect"])
    register_feature(vendor_inspect_cell, vendor_inspect_check, lambda strings: strings["vendor_inspect"])
    register_feature(bag_grid_cell, bag_grid_check, lambda strings: strings["bag_grid"])
    register_feature(loot_alert_cell, loot_alert_check, lambda strings: strings["loot_alert"])
    register_feature(sidebar_build_cell, sidebar_build_check, lambda strings: strings["sidebar_build"])

    layers_title, layers_frame, sync_layers = make_collapsible_section(
        main_panel, layers_expanded, on_change=after_section_toggle,
        padx=section_padx, body_padding=section_body_pad,
    )
    configure_two_column_grid(layers_frame, "layer")

    layer_specs = (
        (chest_mystery_checked, "chest_mystery", toggle_map_layer, "chest_mystery"),
        (chest_steel_checked, "chest_steel", toggle_map_layer, "chest_steel"),
        (events_checked, "helltide_events", toggle_map_layer, "helltide_event"),
        (rituals_checked, "rituals", toggle_map_layer, "ritual"),
        (world_events_checked, "world_events", toggle_map_layer, "world_event"),
        (cellars_checked, "cellars", toggle_map_layer, "cellar"),
        (seasonal_checked, "seasonal_layer", toggle_map_layer, "seasonal"),
        (dungeon_aspects_checked, "dungeon_aspects", toggle_map_layer, "dungeon_aspects"),
        (active_zone_checked, "active_zone_only", persist_settings, None),
        (only_build_aspects_checked, "only_build_aspects", persist_settings, None),
        (hide_unlocked_checked, "hide_unlocked_aspects", persist_settings, None),
    )
    layer_widgets = []
    for idx, (var, text_key, cmd, icon_key) in enumerate(layer_specs):
        cell, check = make_icon_checkbutton(layers_frame, var, cmd, icon_key)
        place_two_column_item(layers_frame, cell, idx, sticky="ew")
        layer_widgets.append((check, text_key))

    hotkeys_title, hotkeys_frame, sync_hotkeys_section = make_collapsible_section(
        main_panel, hotkeys_expanded, on_change=after_section_toggle,
        padx=section_padx, body_padding=section_body_pad,
    )
    hotkeys_frame.columnconfigure(0, weight=1, minsize=GRID_MIN_COL)
    hotkeys_frame.columnconfigure(1, minsize=round(148 * dpi_scale))
    hotkeys_frame.columnconfigure(2, minsize=round(72 * dpi_scale))
    hotkeys_toggle = ttk.Checkbutton(hotkeys_frame, variable=hotkeys_checked)
    hotkeys_toggle.grid(row=0, column=0, columnspan=3, sticky="w", padx=GRID_PADX, pady=(0, GRID_PADY))
    hotkey_rows = {}
    for offset, key in enumerate(("toggle_overlay", "toggle_map", "force_scan"), start=1):
        name_label = ttk.Label(hotkeys_frame)
        name_label.grid(row=offset, column=0, sticky="w", padx=GRID_PADX, pady=GRID_PADY)
        chord_btn = ttk.Button(hotkeys_frame, width=HOTKEY_CHORD_WIDTH)
        chord_btn.grid(row=offset, column=1, sticky="e", padx=(GRID_PADX, GRID_PADY), pady=GRID_PADY)
        reset_btn = ttk.Button(hotkeys_frame, width=HOTKEY_RESET_WIDTH)
        reset_btn.grid(row=offset, column=2, sticky="e", padx=(0, GRID_PADX), pady=GRID_PADY)
        hotkey_rows[key] = (name_label, chord_btn, reset_btn)
    hotkeys_status = ttk.Label(hotkeys_frame)
    hotkeys_status.grid(
        row=len(hotkey_rows) + 1, column=0, columnspan=3,
        sticky="w", padx=GRID_PADX, pady=(GRID_PADY, 0),
    )

    overlay = Overlay(root)
    timer_store = EventTimerStore()
    stopping = threading.Event()
    overlay_visible = threading.Event()
    overlay_visible.set()
    map_labels_enabled = threading.Event()
    map_labels_enabled.set()
    force_scan_request = threading.Event()
    updates = queue.Queue(maxsize=1)
    message = (None, None, [], "starting")
    hotkey_service = HotkeyService()
    capture_key = {"name": None}
    capture_bind_id = {"id": None}
    # Sticky status key shown by refresh_language: "conflict" | None
    hotkey_note = {"key": None}

    def refresh_hotkey_rows(strings=None):
        strings = strings or TEXT[language.get()]
        for key, (name_label, chord_btn, reset_btn) in hotkey_rows.items():
            name_label.configure(text=strings[f"hotkey_{key}"])
            if capture_key["name"] == key:
                chord_btn.configure(text="...")
            else:
                chord_btn.configure(text=format_hotkey_label(hotkey_specs[key]))
            reset_btn.configure(text=strings["hotkey_reset"])

    def show_about():
        strings = TEXT[language.get()]
        dialog = tk.Toplevel(root)
        dialog.title(strings["about_title"])
        dialog.transient(root)
        dialog.resizable(False, False)
        body = ttk.Frame(dialog, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="D4Tools", font=tkfont.nametofont("TkDefaultFont")).pack(anchor="w")
        ttk.Label(body, text=strings["version"].format(VERSION)).pack(anchor="w", pady=(4, 0))
        ttk.Label(body, text=strings["free"]).pack(anchor="w", pady=(2, 0))
        ttk.Label(body, text=strings["about_blurb"], wraplength=round(360 * dpi_scale), justify="left").pack(
            anchor="w", pady=(10, 0)
        )
        ttk.Label(body, text=COPYRIGHT).pack(anchor="w", pady=(10, 0))
        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(14, 0))
        ttk.Button(actions, text=strings["about_open_repo"], command=lambda: webbrowser.open(REPOSITORY)).pack(
            side="left"
        )
        ttk.Button(actions, text=strings["about_close"], command=dialog.destroy).pack(side="right")
        dialog.update_idletasks()
        dialog.geometry(f"+{root.winfo_rootx() + 40}+{root.winfo_rooty() + 60}")
        dialog.grab_set()
        dialog.focus_set()

    update_check_busy = {"on": False}

    def present_update_result(result, *, quiet=False):
        """Show update UI. Startup checks use quiet=True (prompt only when newer)."""
        if not root.winfo_exists():
            return
        strings = TEXT[language.get()]
        status = result.get("status")
        if status == "update":
            latest = result.get("latest") or ""
            if messagebox.askyesno(
                strings["menu_check_updates"],
                strings["update_available"].format(latest, VERSION),
                parent=root,
            ):
                webbrowser.open(result.get("url") or REPOSITORY)
            return
        if quiet:
            return
        if status == "current":
            latest = result.get("latest") or VERSION
            messagebox.showinfo(
                strings["menu_check_updates"],
                strings["update_current"].format(latest),
                parent=root,
            )
            return
        messagebox.showwarning(
            strings["menu_check_updates"],
            strings["update_failed"].format(result.get("message") or "unknown"),
            parent=root,
        )

    def check_for_updates():
        if update_check_busy["on"]:
            return
        update_check_busy["on"] = True
        root.config(cursor="watch")
        root.update_idletasks()

        def worker():
            try:
                result = check_latest_release(VERSION)
            except Exception as exc:
                logging.info("Update check failed: %s", exc)
                result = {"status": "error", "message": str(exc)}

            def show():
                update_check_busy["on"] = False
                try:
                    root.config(cursor="")
                except tk.TclError:
                    return
                present_update_result(result, quiet=False)

            try:
                root.after(0, show)
            except tk.TclError:
                update_check_busy["on"] = False

        threading.Thread(target=worker, name="d4tools-update-check", daemon=True).start()

    def startup_update_check():
        """Every launch: check GitHub Releases in the background."""

        def worker():
            try:
                result = check_latest_release(VERSION)
            except Exception as exc:
                logging.info("Startup update check failed: %s", exc)
                result = {"status": "error", "message": str(exc)}
            try:
                root.after(0, lambda: present_update_result(result, quiet=True))
            except tk.TclError:
                pass

        threading.Thread(target=worker, name="d4tools-startup-update", daemon=True).start()

    def choose_language(name):
        language.set(name)
        english_ui["value"] = name == "English"
        refresh_language()
        persist_settings()
        try:
            preference.write_text(name, encoding="utf-8")
        except OSError:
            logging.warning("Could not save language preference", exc_info=True)

    def rebuild_menubar(strings):
        file_menu.delete(0, "end")
        help_menu.delete(0, "end")
        language_menu.delete(0, "end")
        for name in TEXT:
            language_menu.add_radiobutton(
                label=name,
                variable=language,
                value=name,
                command=lambda chosen=name: choose_language(chosen),
            )
        file_menu.add_cascade(label=strings["menu_language"], menu=language_menu)
        file_menu.add_separator()
        file_menu.add_command(label=strings["menu_exit"], command=root.destroy)
        help_menu.add_command(label=strings["menu_check_updates"], command=check_for_updates)
        help_menu.add_separator()
        help_menu.add_command(label=strings["menu_about"], command=show_about)
        menubar.delete(0, "end")
        menubar.add_cascade(label=strings["menu_file"], menu=file_menu)
        menubar.add_cascade(label=strings["menu_help"], menu=help_menu)

    def refresh_language():
        strings = TEXT[language.get()]
        root.title(strings["title"])
        rebuild_menubar(strings)
        features_title.configure(text=strings["features"])
        layers_title.configure(text=strings["map_layers"])
        hotkeys_title.configure(text=strings["hotkeys"])
        hotkeys_toggle.configure(text=strings["hotkeys_enabled"])
        refresh_hotkey_rows(strings)
        if capture_key["name"]:
            hotkeys_status.configure(text=strings["hotkey_listening"])
        elif hotkey_note["key"] == "failed" or hotkey_service.failed:
            hotkeys_status.configure(text=strings["hotkeys_failed"])
        elif hotkey_note["key"] == "conflict":
            hotkeys_status.configure(text=strings["hotkey_conflict"])
        else:
            hotkeys_status.configure(text="")
        for number, widget, text_builder in feature_entries:
            suffix = " " if widget is build_button else ""
            widget.configure(text=f"{number}. {text_builder(strings)}{suffix}")
        for check, text_key in layer_widgets:
            check.configure(text=strings[text_key])
        root.update_idletasks()
        sync_left_scroll()
        # Language switches change label widths; grow the window if icons would clip.
        if not build_panel.winfo_manager():
            need_w, need_h = measure_control_size()
            cur_w = max(root.winfo_width(), 1)
            cur_h = max(root.winfo_height(), 1)
            if cur_w < need_w or cur_h < need_h:
                root.geometry(f"{max(cur_w, need_w)}x{max(cur_h, need_h)}")

    def on_ui(callback):
        """Marshal hotkey callbacks onto the Tk thread."""
        try:
            root.after(0, callback)
        except tk.TclError:
            pass

    def toggle_overlay_visibility():
        if overlay_visible.is_set():
            overlay_visible.clear()
        else:
            overlay_visible.set()

    def toggle_map_labels():
        if map_labels_enabled.is_set():
            map_labels_enabled.clear()
        else:
            map_labels_enabled.set()

    def request_force_scan():
        force_scan_request.set()

    def cancel_hotkey_capture(restart=True):
        name = capture_key["name"]
        capture_key["name"] = None
        bind_id = capture_bind_id["id"]
        capture_bind_id["id"] = None
        if bind_id is not None:
            try:
                root.unbind("<KeyPress>", bind_id)
            except tk.TclError:
                pass
        try:
            root.grab_release()
        except tk.TclError:
            pass
        if restart and hotkeys_checked.get():
            restart_hotkeys()
        else:
            refresh_language()
        return name

    def on_hotkey_capture(event):
        target = capture_key["name"]
        if not target:
            return None
        keysym = str(event.keysym or "").lower()
        strings = TEXT[language.get()]
        if keysym == "escape":
            cancel_hotkey_capture(restart=True)
            return "break"
        try:
            chord = hotkey_from_tk_event(event)
        except ValueError as exc:
            message = str(exc)
            if "modifier" in message:
                hotkeys_status.configure(text=strings["hotkey_need_modifier"])
            else:
                hotkeys_status.configure(text=strings["hotkey_unsupported"])
            return "break"
        if chord is None:
            return "break"
        for other, spec in hotkey_specs.items():
            if other != target and spec == chord:
                hotkeys_status.configure(text=strings["hotkey_conflict"])
                return "break"
        hotkey_specs[target] = chord
        cancel_hotkey_capture(restart=True)
        return "break"

    def begin_hotkey_capture(name):
        if capture_key["name"] == name:
            cancel_hotkey_capture(restart=True)
            return
        cancel_hotkey_capture(restart=False)
        hotkey_service.stop()
        capture_key["name"] = name
        capture_bind_id["id"] = root.bind("<KeyPress>", on_hotkey_capture, add="+")
        try:
            root.grab_set()
            root.focus_force()
        except tk.TclError:
            pass
        refresh_language()

    def reset_hotkey(name):
        cancel_hotkey_capture(restart=False)
        candidate = DEFAULT_BINDINGS[name]
        if first_hotkey_conflict({**hotkey_specs, name: candidate}) is not None:
            # Capture may have stopped the service — restore previous bindings.
            restart_hotkeys(note="conflict")
            return
        hotkey_specs[name] = candidate
        restart_hotkeys(note=None)

    def restart_hotkeys(note=None):
        if not hotkeys_checked.get():
            hotkey_service.stop()
            hotkey_note["key"] = None
            persist_settings()
            refresh_language()
            return
        # Repair duplicates before stop so capture/reset cannot leave hotkeys dead.
        repaired = resolve_hotkey_conflicts(hotkey_specs)
        hotkey_service.stop()
        hotkey_service.bind(1, hotkey_specs["toggle_overlay"], lambda: on_ui(toggle_overlay_visibility), "toggle_overlay")
        hotkey_service.bind(2, hotkey_specs["toggle_map"], lambda: on_ui(toggle_map_labels), "toggle_map")
        hotkey_service.bind(3, hotkey_specs["force_scan"], lambda: on_ui(request_force_scan), "force_scan")
        started = hotkey_service.start()
        if (sys.platform == "win32" and not started) or hotkey_service.failed:
            # Keep preference enabled so the next launch retries; registration beats conflict text.
            hotkey_note["key"] = "failed"
        elif note is not None:
            hotkey_note["key"] = note
        elif repaired:
            hotkey_note["key"] = "conflict"
        else:
            hotkey_note["key"] = None
        persist_settings()
        refresh_language()

    for key, (_name_label, chord_btn, reset_btn) in hotkey_rows.items():
        chord_btn.configure(command=lambda name=key: begin_hotkey_capture(name))
        reset_btn.configure(command=lambda name=key: reset_hotkey(name))
    hotkeys_toggle.configure(command=restart_hotkeys)
    refresh_language()
    if hotkeys_checked.get():
        restart_hotkeys()
    root.after_idle(apply_default_window_size)
    # Delay slightly so the control window finishes first layout before any prompt.
    root.after(600, startup_update_check)

    def publish(*result):
        try:
            updates.get_nowait()
        except queue.Empty:
            pass
        updates.put_nowait(result)

    def run():
        try:
            work(
                publish,
                stopping,
                lambda: active_build,
                map_enabled,
                hud_enabled,
                timers_enabled,
                selected_build_aspects=lambda: active_build_aspects,
                english_enabled=lambda: english_ui["value"],
                hover_inspect_enabled=hover_inspect_enabled,
                bag_grid_enabled=bag_grid_enabled,
                loot_alert_enabled=loot_alert_enabled,
                sidebar_build_enabled=sidebar_build_enabled,
                vendor_inspect_enabled=vendor_inspect_enabled,
                force_scan_request=force_scan_request,
            )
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
        if not overlay_visible.is_set():
            bounds, markers = None, []
        elif game != foreground():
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
                "seasonal": seasonal_checked.get(),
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
                        if not map_labels_enabled.is_set():
                            continue
                        _, kind, region = mark[3]
                        in_zone = zone_filter is None or kind not in HELLTIDE_MARKER_KINDS or region == zone_filter
                        if enabled_map_kinds.get(kind) and in_zone:
                            filtered.append((mark[0], mark[1], mark[2], ("map", kind)))
                            map_visible_count += 1
                    elif tag == "dungeon_raw":
                        if not map_labels_enabled.is_set() or not dungeon_aspects_checked.get():
                            continue
                        _, world_zoom, meta = mark[3]
                        aspect_key, nid, zh_name, en_name, _dungeon = meta
                        aspect_key = str(aspect_key or "")
                        zh_name = str(zh_name or "")
                        en_name = str(en_name or "")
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
                    elif tag in {
                        "tooltip_badge", "vendor_hits", "bag_grey", "bag_badge", "icon_label", "icon_watch",
                        "loot", "sidebar_build",
                    }:
                        filtered.append(mark)
                    elif hud_enabled.is_set():
                        filtered.append(mark)
                elif map_labels_enabled.is_set() and worms_checked.get():
                    filtered.append(mark)
            if key in {"world", "mini"} and len(values) >= 2:
                values = (values[0], map_visible_count, *values[2:])
            if key == "world" and bounds and map_labels_enabled.is_set():
                strings = TEXT[language.get()]
                legend_items = []
                for kind, label_key in (
                    ("worm", "worms"),
                    ("chest_mystery", "chest_mystery"),
                    ("chest_steel", "chest_steel"),
                    ("helltide_event", "helltide_events"),
                    ("ritual", "rituals"),
                    ("world_event", "world_events"),
                    ("cellar", "cellars"),
                    ("seasonal", "seasonal_layer"),
                ):
                    if enabled_map_kinds.get(kind):
                        legend_items.append((kind, strings[label_key]))
                if dungeon_aspects_checked.get():
                    if build_info:
                        legend_items.append(("dungeon_build", strings["build_aspects"]))
                    if not only_build_aspects_checked.get():
                        legend_items.append(("dungeon", strings["dungeon_aspects"]))
                if legend_items:
                    scale = bounds[3] / 720
                    legend_size = overlay_px(bounds[3], 9.5, floor=9)
                    legend_y = round(bounds[3] * .015)
                    filtered.append((
                        round(8 * scale),
                        legend_y,
                        legend_size,
                        ("legend", tuple(legend_items)),
                    ))
            markers = filtered
        if bounds and overlay_visible.is_set() and build_info and build_info.get("duplicates"):
            scale = bounds[3] / 720
            alert_size = overlay_px(bounds[3], 11.5, floor=11)
            prefix = "⚠ Duplicate aspect: " if english else "⚠ 威能重复冲突："
            markers = list(markers) + [(
                round(18 * scale), round(18 * scale), alert_size,
                ("conflict", prefix + ", ".join(build_info["duplicates"])),
            )]
        if overlay.bounds != bounds or markers != poll.markers:
            overlay.render(bounds, markers)
            poll.markers = markers
        next_frame += FRAME_INTERVAL
        now = time.monotonic()
        if next_frame <= now:
            next_frame = now + FRAME_INTERVAL
        root.after(max(1, round((next_frame - now) * 1000)), poll)

    poll.markers = []
    high_resolution_timer = begin_timer_period(1) == 0
    timer_store.start()
    threading.Thread(target=run, daemon=True).start()
    root.after_idle(poll)
    try:
        root.mainloop()
    finally:
        stopping.set()
        hotkey_service.stop()
        timer_store.close()
        overlay.close()
        if high_resolution_timer:
            end_timer_period(1)


if __name__ == "__main__":
    main()
