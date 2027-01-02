"""Windows desktop overlay for Helltides.com Hellwyrm spawn locations."""
import argparse
from contextlib import ExitStack, closing
import ctypes as ct
from ctypes import wintypes as wt
import gc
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

from bag_grid import RuneIconScanner
from icon_catalog import ensure_rune_templates, load_watched_runes
from build_window import create_build_panel
from diagnostics import sample_diagnostics, show_diagnostics
from event_timers import EventTimerStore
from helltides_data import CACHE, load_maps, read_image, stream_map_updates
from hotkeys import (
    DEFAULT_BINDINGS,
    HotkeyService,
    first_hotkey_conflict,
    format_hotkey_label,
    hotkey_from_tk_event,
    normalize_hotkey,
    resolve_hotkey_conflicts,
)
from hud_readout import HudSmoother, character_sidebar_tab, read_hud, right_sidebar_open
from mercenary_highlight import (
    MERCENARY_COLOR,
    MERCENARY_REINF_COLOR,
    MERCENARY_SWITCH_COLOR,
    MercenaryTracking,
    detect_mercenary_sidebar_visual,
    mercenary_rapport_tab_active_visual,
    mercenary_subpanel_open_visual,
)
from minimap import MinimapTracker, minimap_bounds, terrain_patch
from skill_highlight import SkillTracking, ability_x, skill_tab_active, target_markers
from page_ocr import PageOcrTracker, has_dark_ui_chrome
from paragon_highlight import PARAGON_COLOR, ParagonTracking, paragon_tab_active
from settings import load_settings, save_settings
from tooltip_box import TooltipBoxTracker
from tracker import MapTracker
from translations import COPYRIGHT, REPOSITORY, TEXT
from res_scale import control_scale, game_viewport, overlay_px, ui_dpi_scale
from ui_anchor import UiAnchorEngine
from ui_icons import build_legend_icons
from updates import (
    RELEASES_PAGE,
    UPDATE_POLL_INTERVAL_SECONDS,
    UpdateCancelledError,
    check_latest_release,
    cleanup_stale_updates,
    current_exe_path,
    download_release_exe,
    is_dir_writable,
    launch_executable,
    launch_self_updater,
)
from warplan_highlight import (
    WARPLAN_ACTIVE_COLOR,
    WARPLAN_COLOR,
    WarPlanTracking,
    detect_warplan_tab_visual,
)
from win_overlay import LayeredCanvas, ScreenCapture
from world_data import REGION_SCALE
from world_legend import WORLD_MAP_HEADER_BOTTOM, world_legend_layout_for

VERSION = "0.8.1"
SKILL_INTERVAL = 1 / 60
ACTIVE_INTERVAL = 1 / 60
MINIMAP_ACTIVE_INTERVAL = 1 / 40
GAMEPLAY_INTERVAL = 1 / 15
STATIC_INTERVAL = 1 / 15
SIDEBAR_INTERVAL = 1 / 15
IDLE_WAIT_SECONDS = 0.30
POLL_INTERACTIVE_MS = 4
POLL_ACTIVE_MS = 16
POLL_IDLE_MS = 200
WORLD_LEAD_SECONDS = 0.0
OPENCV_THREAD_LIMIT = 2
NORMAL_PRIORITY_CLASS = 0x00000020
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
WORLD_DETAIL_MIN_ZOOM = 0.38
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
set_thread_dpi = bind(USER32, "SetThreadDpiAwarenessContext", wt.HANDLE, wt.HANDLE)
window_dpi = bind(USER32, "GetDpiForWindow", wt.UINT, wt.HWND)
current_process = bind(KERNEL32, "GetCurrentProcess", wt.HANDLE)
set_priority_class = bind(KERNEL32, "SetPriorityClass", wt.BOOL, wt.HANDLE, wt.DWORD)
set_working_set = bind(KERNEL32, "SetProcessWorkingSetSize", wt.BOOL, wt.HANDLE, ct.c_size_t, ct.c_size_t)
begin_timer_period = bind(WINMM, "timeBeginPeriod", wt.UINT, wt.UINT)
end_timer_period = bind(WINMM, "timeEndPeriod", wt.UINT, wt.UINT)


def apply_process_priority(lower):
    """Drop D4Tools below the game while recognition is active; restore otherwise."""
    priority = BELOW_NORMAL_PRIORITY_CLASS if lower else NORMAL_PRIORITY_CLASS
    return bool(set_priority_class(current_process(), priority))


def trim_working_set():
    """Ask Windows to reclaim cold startup and idle pages from this process."""
    gc.collect()
    try:
        set_working_set(current_process(), ct.c_size_t(-1), ct.c_size_t(-1))
    except Exception:
        pass


def window_process(window):
    """Return the executable basename and any Win32 lookup error."""
    if not window:
        return None, None
    ct.set_last_error(0)
    pid = wt.DWORD()
    if not window_pid(window, ct.byref(pid)):
        return None, ct.get_last_error()
    process = open_process(0x1000, False, pid.value)
    if not process:
        return None, ct.get_last_error()
    try:
        buffer = ct.create_unicode_buffer(32768)
        length = wt.DWORD(len(buffer))
        if process_path(process, 0, buffer, ct.byref(length)):
            return Path(buffer.value).name, None
        return None, ct.get_last_error()
    finally:
        close_handle(process)


def is_game_process(name):
    name = (name or "").casefold()
    return name.endswith(".exe") and "diablo" in name


def client_bounds(window):
    rect, origin = wt.RECT(), wt.POINT()
    if not client_rect(window, ct.byref(rect)) or not client_screen(window, ct.byref(origin)):
        return None
    if rect.right < 640 or rect.bottom < 360:
        return None
    return origin.x, origin.y, rect.right, rect.bottom


def world_marker_radius(locks, height):
    # Use the median scale so adjacent regions keep the same marker size.
    scale = float(np.median([lock.matrix[0, 0] for lock in locks.values()]))
    radius = 8 + 1.4 * math.log2(scale / .35)
    return overlay_px(height, max(6, min(12, radius)) / 1.5, floor=4)


def timer_marker(width, height, position="minimap", layout=None):
    if position == "top_left":
        size = overlay_px(height, 14.5, floor=13)
        max_width = max(round(width * .55), round(height * .60))
        return 0, 0, size, ("timers", max_width)
    x0, _y0, x1, y1 = minimap_bounds(width, height, layout=layout)
    scale = height / 720
    size = overlay_px(height, 8.5, floor=8)
    return x0, y1 + max(1, round(2 * scale)), size, ("timers", x1 - x0)


_EQUIP_SLOT_BOXES = (
    ("helm",    0.423, 0.072, 0.365, 0.155),
    ("chest",   0.423, 0.161, 0.365, 0.244),
    ("gloves",  0.423, 0.249, 0.365, 0.332),
    ("legs",    0.423, 0.336, 0.365, 0.419),
    ("boots",   0.423, 0.424, 0.365, 0.507),
    ("weapon",  0.423, 0.514, 0.358, 0.607),
    ("amulet",  0.085, 0.164, 0.028, 0.246),
    ("ring1",   0.085, 0.251, 0.028, 0.333),
    ("ring2",   0.085, 0.340, 0.028, 0.422),
    ("offhand", 0.091, 0.514, 0.028, 0.607),
)


def detect_selected_equip_slot(frame, width, height, cursor=None, offset=(0, 0), cursor_active=True):
    """Detect which Character equipment slot is selected (works for both KBM and Controller)."""
    sdx, sdy = (int(offset[0]), int(offset[1])) if offset else (0, 0)
    rects = []
    for key, rx0, y0f, rx1, y1f in _EQUIP_SLOT_BOXES:
        sx0 = max(0, min(width - 2, round(width - height * rx0) + sdx))
        sx1 = max(sx0 + 2, min(width, round(width - height * rx1) + sdx))
        sy0 = max(0, min(height - 2, round(height * y0f) + sdy))
        sy1 = max(sy0 + 2, min(height, round(height * y1f) + sdy))
        rects.append((key, sx0, sy0, sx1, sy1))

    # 1. Detect Diablo IV's bright 4-sided white-ivory selection frame (works for Controller & KBM).
    # Keep outward vertical search strictly below half the inter-slot gap (~0.006*h) so a
    # neighboring Ancestral item's bright top shimmer never bleeds into the adjacent slot's
    # bottom edge, and trim 20% from vertical ends so Ancestral corner flares are ignored while
    # a true continuous selection border still scores ~0.95-1.00 on left/right/bottom.
    slot_scores = {}
    has_frame = frame is not None and getattr(frame, "ndim", 0) >= 3 and frame.shape[0] >= 120 and frame.shape[1] >= 200
    if has_frame:
        fh, fw = frame.shape[:2]
        pad_out_y = max(2, round(height * 0.0025))
        pad_in_y = max(4, round(height * 0.0055))
        pad_out_x = max(3, round(height * 0.0040))
        pad_in_x = max(4, round(height * 0.0055))
        scored = []
        for key, sx0, sy0, sx1, sy1 in rects:
            if sx1 > fw or sy1 > fh or (sx1 - sx0) < 10 or (sy1 - sy0) < 10:
                continue
            rx0 = max(0, sx0 - pad_out_x)
            rx1 = min(fw, sx1 + pad_out_x)
            ry0 = max(0, sy0 - pad_out_y)
            ry1 = min(fh, sy1 + pad_out_y)
            roi = frame[ry0:ry1, rx0:rx1, :3]
            b, g, r = roi[:, :, 0], roi[:, :, 1], roi[:, :, 2]
            mx = np.maximum(np.maximum(r, g), b)
            mn = np.minimum(np.minimum(r, g), b)
            mask = (r >= 165) & (g >= 155) & (b >= 145) & ((mx.astype(np.int16) - mn.astype(np.int16)) <= 65)

            w_slot = sx1 - sx0
            h_slot = sy1 - sy0
            ix0 = max(0, (sx0 - rx0) + round(w_slot * 0.15))
            ix1 = min(roi.shape[1], (sx1 - rx0) - round(w_slot * 0.15))
            iy0 = max(0, (sy0 - ry0) + round(h_slot * 0.20))
            iy1 = min(roi.shape[0], (sy1 - ry0) - round(h_slot * 0.20))
            ty_b = min(roi.shape[0], (sy0 - ry0) + pad_in_y + 1)
            by_a = max(0, (sy1 - ry0) - pad_in_y)
            lx_b = min(roi.shape[1], (sx0 - rx0) + pad_in_x + 1)
            rx_a = max(0, (sx1 - rx0) - pad_in_x)

            top_s = float(mask[0:ty_b, ix0:ix1].mean(axis=1).max()) if ty_b > 0 and ix1 > ix0 else 0.0
            bot_s = float(mask[by_a:roi.shape[0], ix0:ix1].mean(axis=1).max()) if by_a < roi.shape[0] and ix1 > ix0 else 0.0
            lft_s = float(mask[iy0:iy1, 0:lx_b].mean(axis=0).max()) if lx_b > 0 and iy1 > iy0 else 0.0
            rgt_s = float(mask[iy0:iy1, rx_a:roi.shape[1]].mean(axis=0).max()) if rx_a < roi.shape[1] and iy1 > iy0 else 0.0
            sides = sorted((top_s, bot_s, lft_s, rgt_s))
            s1, min_side, min_lr = sides[1], sides[0], min(lft_s, rgt_s)
            slot_scores[key] = s1
            scored.append((s1, min_lr, min_side, key))
        if scored:
            scored.sort(reverse=True)
            best_s1, best_lr, best_min, best_key = scored[0]
            second_s1 = scored[1][0] if len(scored) > 1 else 0.0
            if best_s1 >= 0.60 and best_lr >= 0.60 and best_min >= 0.25 and (best_s1 - second_s1) >= 0.20:
                return best_key

    # 2. Mouse-cursor hit-test fallback for KBM. Guard against a stale parked mouse cursor
    # hijacking the card during Controller navigation: require recent cursor motion or a real
    # border highlight on the hovered slot itself.
    if cursor is not None:
        cx, cy = cursor
        hit_pad = max(3, round(height * 0.004))
        for key, sx0, sy0, sx1, sy1 in rects:
            if (sx0 - hit_pad) <= cx <= (sx1 + hit_pad) and (sy0 - hit_pad) <= cy <= (sy1 + hit_pad):
                if (not has_frame) or cursor_active or slot_scores.get(key, 0.0) >= 0.35:
                    return key
                return None
    return None


def cursor_client_pos(left, top, width, height):
    pt = wt.POINT()
    if not get_cursor_pos(ct.byref(pt)):
        return None
    cx, cy = pt.x - left, pt.y - top
    if 0 <= cx < width and 0 <= cy < height:
        return cx, cy
    return None


class GameplayContinuity:
    """Bridge brief capture gaps without carrying markers across UI transitions."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.until = self.fast_until = 0.0

    def accept(self, markers, now):
        if markers:
            self.until = now + 0.18
            return True
        return now >= self.until

    def interval(self, moving, now):
        if moving:
            self.fast_until = now + 0.20
        return MINIMAP_ACTIVE_INTERVAL if now < self.fast_until else GAMEPLAY_INTERVAL


def work(
    publish,
    stopping,
    selected_build,
    map_enabled,
    hud_enabled,
    timers_enabled,
    selected_build_aspects=lambda: None,
    english_enabled=lambda: False,
    bag_grid_enabled=None,
    sidebar_build_enabled=None,
    mercenary_highlight_enabled=None,
    warplan_highlight_enabled=None,
    diagnostic_state=None,
    overlay_visible=None,
):
    # Capture can run on a different DPI context from the Tk thread.
    set_thread_dpi(-4)
    cv2.setNumThreads(OPENCV_THREAD_LIMIT)
    continuity = GameplayContinuity()
    send = publish

    def publish(*result):
        continuity.reset()
        send(*result)

    def gameplay(window, bounds, markers, *status):
        if continuity.accept(markers, time.monotonic()):
            send(window, bounds, markers, *status)

    publish(None, None, [], "loading")
    map_updates = queue.SimpleQueue()
    threading.Thread(
        target=stream_map_updates, args=(map_updates.put, stopping),
        name="d4tools-map-data", daemon=True,
    ).start()
    tracker = minimap = None
    count = 0
    previous_window = previous_bounds = previous_view = None
    game = world_visible = False
    process_name = process_error = None
    retry_process_at = 0.0
    next_diagnostic_sample = 0.0
    last_paragon_tab = float("-inf")
    last_build = None
    skill_tracking = SkillTracking()
    mercenary_tracking = MercenaryTracking()
    warplan_tracking = WarPlanTracking()
    build_sidebar = False
    last_skill_tab = float("-inf")
    paragon_layout = None
    tracking_maps = False
    tooltip_box = TooltipBoxTracker()
    hud_smoother = HudSmoother()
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
    last_sidebar_tab = None
    sidebar_tab_streak = 0
    last_equip_cursor = None
    last_equip_cursor_ts = 0.0
    gray_slot = None
    was_idle = False
    last_mode = None
    with (closing(skill_tracking), closing(ParagonTracking()) as paragon_tracking,
          closing(PageOcrTracker()) as page_ocr,
          closing(UiAnchorEngine()) as anchor_engine,
          ExitStack() as map_trackers, ScreenCapture() as capture):
        if diagnostic_state is not None:
            diagnostic_state["ui_anchor"] = (
                anchor_engine.diagnostics_summary(english=False),
                anchor_engine.diagnostics_summary(english=True),
            )
        def enter_idle():
            nonlocal gray_slot, was_idle
            if not was_idle:
                capture.release()
                gray_slot = None
                was_idle = True

        while not stopping.is_set():
            started = time.monotonic()
            try:
                maps = map_updates.get_nowait()
            except queue.Empty:
                pass
            else:
                try:
                    with ExitStack() as prepared:
                        new_tracker = prepared.enter_context(closing(MapTracker(maps)))
                        new_minimap = prepared.enter_context(closing(MinimapTracker(maps)))
                        if not new_tracker.regions:
                            raise ValueError("Map snapshot has no usable terrain features")
                        new_count = sum(
                            sum(kind == "worm" for kind in entry[3]) if len(entry) > 3 else len(entry[2])
                            for entry in maps
                        )
                        map_trackers.close()
                        map_trackers.enter_context(prepared.pop_all())
                        tracker, minimap, count = new_tracker, new_minimap, new_count
                        world_visible = False
                except Exception:
                    logging.exception("Could not initialize map tracking; keeping other overlays active")
                finally:
                    # Drop the temporary full-res map images (~10-17 MB) immediately after indexing.
                    maps = None
                    trim_working_set()
            window = foreground()
            changed_window = window != previous_window
            if changed_window or (process_error is not None and started >= retry_process_at):
                process_name, process_error = window_process(window)
                game = is_game_process(process_name)
                previous_window = window
                retry_process_at = started + 1
            bounds = client_bounds(window) if game else None
            diagnose = bool(diagnostic_state and diagnostic_state["open"])
            if diagnose and (changed_window or started >= next_diagnostic_sample):
                next_diagnostic_sample = started + .3
                diagnostic_state["foreground"] = (game, process_error)
                if process_error is not None:
                    diagnostic_state["errors"]["process_lookup_win32"] = process_error
                diagnostic_state["maps"] = len(tracker.regions) if tracker is not None else 0
                if game:
                    diagnostic_state["game"] = (process_name, bounds[2:] if bounds else None, window_dpi(window))
                    if not bounds:
                        diagnostic_state["capture"] = ("not_checked", None)
                        diagnostic_state["tabs"] = None
                    sample = bool(bounds)
                else:
                    sample = False
            else:
                sample = False
            if changed_window or bounds != previous_bounds:
                continuity.reset()
                anchor_engine.reset()
                if tracker is not None:
                    tracker.reset()
                    minimap.reset()
                world_visible = False
                skill_tracking.reset()
                last_skill_tab = float("-inf")
                paragon_tracking.reset()
                paragon_layout = None
                mercenary_tracking.reset()
                warplan_tracking.reset()
                tooltip_box.reset()
                hud_smoother.reset()
                rune_icons.reset()
                page_ocr.reset()
                last_sidebar_tab = None
                sidebar_tab_streak = 0
                previous_bounds = bounds
                previous_view = None
                last_mode = None
            enabled = map_enabled.is_set() and tracker is not None
            bag_on = bool(bag_grid_enabled and bag_grid_enabled.is_set())
            sidebar_build_on = bool(sidebar_build_enabled is None or sidebar_build_enabled.is_set())
            mercenary_on = bool(mercenary_highlight_enabled is None or mercenary_highlight_enabled.is_set())
            warplan_on = bool(warplan_highlight_enabled is None or warplan_highlight_enabled.is_set())
            if enabled != tracking_maps:
                if tracker is not None:
                    tracker.reset()
                    minimap.reset()
                world_visible = False
                tracking_maps = enabled
            build = selected_build()
            build_info_now = selected_build_aspects()
            if (
                not diagnose and not enabled and not build and not build_info_now and not hud_enabled.is_set()
                and not timers_enabled.is_set() and not bag_on
            ):
                publish(None, None, [], "worms_disabled", count)
                enter_idle()
                stopping.wait(IDLE_WAIT_SECONDS)
                continue
            if not diagnose and overlay_visible is not None and not overlay_visible.is_set():
                publish(window, None, [], "waiting", count)
                enter_idle()
                stopping.wait(IDLE_WAIT_SECONDS)
                continue
            if not bounds:
                publish(None, None, [], "waiting", count)
                enter_idle()
                stopping.wait(IDLE_WAIT_SECONDS)
                continue
            was_idle = False
            left, top, width, height = bounds
            pixels = capture.grab(left, top, width, height, hwnd=window)
            if sample:
                sample_diagnostics(diagnostic_state, pixels, capture.last_error)
            if pixels is None:
                if not continuity.accept([], time.monotonic()):
                    stopping.wait(MINIMAP_ACTIVE_INTERVAL)
                    continue
                publish(window, None, [], "waiting", count)
                stopping.wait(IDLE_WAIT_SECONDS)
                continue

            # When WGC confirms the game window has not produced a new frame and an interactive
            # panel is stably locked, skip CV completely (~0.005ms) so we can poll at 60Hz for
            # instant zero-lag motion wakeup the very millisecond the user starts dragging.
            if (
                not capture.frame_changed
                and not sample
                and build is last_build
                and (
                    (last_mode == "skill" and skill_tracking.transform is not None and skill_tracking.pending is None)
                    or (last_mode == "paragon" and paragon_tracking.markers and paragon_tracking.pending is None)
                    or (last_mode == "world" and enabled and tracker is not None and tracker.locks and tracker.pending is None)
                )
            ):
                stopping.wait(max(0, SKILL_INTERVAL - (time.monotonic() - started)))
                continue

            pixels, bounds = game_viewport(pixels, bounds)
            left, top, width, height = bounds
            if previous_view is not None and bounds != previous_view:
                continuity.reset()
                anchor_engine.reset()
                skill_tracking.reset()
                paragon_tracking.reset()
                mercenary_tracking.reset()
                warplan_tracking.reset()
                hud_smoother.reset()
                tooltip_box.reset()
                rune_icons.reset()
                page_ocr.reset()
                last_sidebar_tab = None
                sidebar_tab_streak = 0
                paragon_layout = None
                world_visible = False
                gray_slot = None
                if tracker is not None:
                    tracker.reset()
                    minimap.reset()
            previous_view = bounds
            # Keep MaaFramework non-blocking (~0.01ms) and pause background template probes
            # while the user is actively dragging the World Map, Skill Tree, or Paragon canvas.
            canvas_moving = (
                (world_visible and tracker is not None and bool(tracker.locks) and not tracker.static)
                or skill_tracking.moving
                or paragon_tracking.moving
            )
            ui_layout = anchor_engine.update(pixels, bounds, started, pause_probe=canvas_moving)
            if diagnostic_state is not None:
                diagnostic_state["ui_anchor"] = (
                    anchor_engine.diagnostics_summary(english=False),
                    anchor_engine.diagnostics_summary(english=True),
                )

            def gray_frame():
                nonlocal gray_slot
                if gray_slot is None or gray_slot.shape != pixels.shape[:2]:
                    gray_slot = np.empty(pixels.shape[:2], dtype=np.uint8)
                cv2.cvtColor(pixels, cv2.COLOR_BGRA2GRAY, dst=gray_slot)
                return gray_slot

            if build is not last_build:
                skill_tracking.reset()
                last_skill_tab = float("-inf")
                paragon_tracking.reset()
                paragon_layout = None
                mercenary_tracking.reset()
                warplan_tracking.reset()
                last_build = build
            nodes, ranks, boards, *extra = build if build else ((), {}, (), ())
            board_plan = extra[0] if len(extra) > 0 else ()
            mercenary_target = extra[1] if len(extra) > 1 else None
            warplan_targets = extra[2] if len(extra) > 2 else ()
            has_paragon_plan = bool(boards or board_plan)

            # Run ultra-fast visual tab/sidebar checks first (~0.4ms, 0 MB); invoke WinRT OCR
            # lazily only when a dark UI panel is present that visual probes could not classify
            # (or while an existing OCR lock is active), avoiding a 23 MB OCR model load normally.
            vis_para_side = paragon_tab_active(pixels, sidebar=True)
            vis_para_full = False if vis_para_side else paragon_tab_active(pixels)
            vis_skill_side = False if (vis_para_side or vis_para_full) else skill_tab_active(pixels, sidebar=True)
            vis_skill_full = False if (vis_para_side or vis_para_full or vis_skill_side) else skill_tab_active(pixels, sidebar=False)
            world_locked_fast = bool(world_visible and tracker is not None and tracker.locks)
            vis_warplan_key = (
                detect_warplan_tab_visual(pixels)
                if not (world_locked_fast or vis_para_side or vis_para_full or vis_skill_side or vis_skill_full)
                else ""
            )
            vis_merc_side = (
                detect_mercenary_sidebar_visual(pixels)
                if not (world_locked_fast or vis_para_side or vis_para_full or vis_skill_side or vis_skill_full or vis_warplan_key)
                else False
            )
            maa_sidebar = "sidebar" in ui_layout.active_anchors
            vis_sidebar = (
                vis_para_side or vis_skill_side or bool(vis_warplan_key) or vis_merc_side or maa_sidebar
                or right_sidebar_open(pixels)
            ) if not (vis_para_full or vis_skill_full or ui_layout.ability_mode == "fullscreen") else False
            vis_char_tab = (
                character_sidebar_tab(pixels, sidebar_open=True)
                if vis_sidebar and not (vis_para_side or vis_skill_side or vis_warplan_key or vis_merc_side)
                else None
            )
            raw_hud_probe = None
            if not (vis_para_full or vis_skill_full or vis_sidebar):
                raw_hud_probe = read_hud(pixels, sidebar_open=False, layout=ui_layout)
            allow_fs_ocr = not bool(raw_hud_probe)
            visual_certain = bool(
                vis_para_side or vis_para_full or vis_skill_side or vis_skill_full
                or vis_char_tab or vis_warplan_key
            )
            # Skip WinRT OCR completely while actively locked on the World Map to keep panning latency minimal.
            if world_visible and tracker is not None and tracker.locks:
                ocr_page = None
            elif page_ocr.has_lock or (not visual_certain and (vis_merc_side or has_dark_ui_chrome(pixels, allow_fullscreen=allow_fs_ocr))):
                ocr_page = page_ocr.update(pixels, started, allow_fullscreen=allow_fs_ocr)
            else:
                ocr_page = None

            _merc_subpanel_pages = (
                "sidebar_mercenary_skills",
                "sidebar_mercenary_reinforcement",
                "mercenary_skills",
                "mercenary_reinforcement",
            )
            _merc_pages = ("sidebar_mercenary_overview", *_merc_subpanel_pages)
            _wp_pages = ("sidebar_warplan", "warplan")
            if (ocr_page in _merc_pages or vis_merc_side) and mercenary_on and mercenary_target:
                skill_tracking.reset()
                paragon_tracking.reset()
                paragon_layout = None
                warplan_tracking.reset()
                if vis_merc_side and mercenary_rapport_tab_active_visual(pixels):
                    # On the '默契度' (Rapport) tab, hide all skill & reinforcement highlights.
                    mercenary_tracking.reset()
                    publish(window, bounds, [], "mercenary_targets", 0)
                    last_mode = "mercenary"
                    stopping.wait(max(0, STATIC_INTERVAL - (time.monotonic() - started)))
                    continue
                subpanel_open = mercenary_subpanel_open_visual(pixels)
                if vis_merc_side and not subpanel_open:
                    # Visually confirmed Overview page: stay locked on Overview so OCR hitting
                    # "默契度" or "援兵" inside the overview cards never flickers to sub-panel mode.
                    effective_merc_page = "sidebar_mercenary_overview"
                elif ocr_page in _merc_subpanel_pages:
                    effective_merc_page = ocr_page
                elif subpanel_open and mercenary_tracking.last_subtab in ("skills", "reinforcement"):
                    # Keep the active sub-panel lock while OCR re-scans (e.g. hover tooltip,
                    # tab highlight, or spending points changing sb_sub) so highlights never blink off.
                    effective_merc_page = (
                        "sidebar_mercenary_reinforcement"
                        if mercenary_tracking.last_subtab == "reinforcement"
                        else "sidebar_mercenary_skills"
                    )
                elif ocr_page == "sidebar_mercenary_overview" and not subpanel_open:
                    effective_merc_page = ocr_page
                elif subpanel_open:
                    # Initial sub-panel entry before OCR has locked Skills vs Reinforcement.
                    effective_merc_page = None
                else:
                    effective_merc_page = "sidebar_mercenary_overview"
                if effective_merc_page:
                    active_box = tooltip_box.update(
                        pixels, cursor_client_pos(left, top, width, height), started,
                    )
                    markers = mercenary_tracking.update(
                        width,
                        height,
                        mercenary_target,
                        effective_merc_page,
                        ocr_texts=page_ocr.last_texts if ocr_page in _merc_pages else {},
                        gray=None,
                        english=english_enabled(),
                        tooltip_box=active_box,
                        sidebar_offset=ui_layout.sidebar_offset,
                    )
                else:
                    markers = []
                target_count = sum(
                    1 for m in markers
                    if len(m) >= 4 and isinstance(m[3], tuple) and m[3][0] in {"mercenary_node", "mercenary_slot"}
                )
                publish(window, bounds, markers, "mercenary_targets", target_count)
                last_mode = "mercenary"
                stopping.wait(max(0, STATIC_INTERVAL - (time.monotonic() - started)))
                continue
            if mercenary_tracking.last_subtab is not None:
                mercenary_tracking.reset()

            if (vis_warplan_key or ocr_page in _wp_pages) and warplan_on and warplan_targets:
                skill_tracking.reset()
                paragon_tracking.reset()
                paragon_layout = None
                mercenary_tracking.reset()
                full = gray_frame()
                active_box = tooltip_box.update(
                    pixels, cursor_client_pos(left, top, width, height), started,
                )
                markers = warplan_tracking.update(
                    width,
                    height,
                    warplan_targets,
                    ocr_page=ocr_page,
                    ocr_texts=page_ocr.last_texts if ocr_page in _wp_pages else {},
                    gray=full,
                    english=english_enabled(),
                    tooltip_box=active_box,
                    visual_key=vis_warplan_key,
                    sidebar_offset=ui_layout.sidebar_offset,
                )
                node_count = sum(
                    1 for m in markers
                    if len(m) >= 4 and isinstance(m[3], tuple) and m[3][0] == "warplan_node"
                )
                if not node_count:
                    node_count = sum(
                        1 for m in markers
                        if len(m) >= 4 and isinstance(m[3], tuple) and m[3][0] == "warplan_activity"
                    )
                publish(window, bounds, markers, "warplan_targets", node_count)
                last_mode = "warplan"
                stopping.wait(max(0, STATIC_INTERVAL - (time.monotonic() - started)))
                continue

            if ocr_page == "sidebar_paragon":
                paragon_side, paragon_open = True, has_paragon_plan
            elif ocr_page == "full_paragon":
                paragon_side, paragon_open = False, has_paragon_plan
            elif ocr_page in ("sidebar_skill", "full_skill", "sidebar_equip", "sidebar_talisman", *_merc_pages, *_wp_pages):
                paragon_side, paragon_open = False, False
            else:
                paragon_side = bool(has_paragon_plan and vis_para_side)
                paragon_open = paragon_side or bool(has_paragon_plan and vis_para_full)
            if paragon_open:
                last_paragon_tab = started
            elif (paragon_layout is not None and started - last_paragon_tab < .35
                  and paragon_tracking.markers
                  and ocr_page not in ("sidebar_skill", "full_skill", "sidebar_equip", "sidebar_talisman")
                  and not vis_skill_side and not vis_skill_full):
                # Keep the lock through brief tab dropouts. update() still verifies the canvas.
                paragon_open, paragon_side = True, paragon_layout
            if paragon_open:
                if paragon_layout != paragon_side:
                    skill_tracking.reset()
                    last_skill_tab = float("-inf")
                    paragon_tracking.reset()
                paragon_layout = paragon_side
                wgc_live = getattr(capture, "_wgc", None) is not None and capture._wgc._has_frame
                if boards:
                    full = gray_frame()
                    board_view = paragon_tracking.board_view(pixels, full, skip_pen_mask=wgc_live)
                    sx, sy = width / board_view.shape[1], height / board_view.shape[0]
                    markers = [(x*sx, y*sy, radius*min(sx, sy), "paragon")
                               for x, y, radius in paragon_tracking.update(board_view, boards, started, paragon_side)]
                else:
                    markers = []
                node_count = len(markers)
                if board_plan:
                    if paragon_side:
                        px = ability_x(width, height, .635, True) + ui_layout.sidebar_offset[0]
                        py = round(height * .012) + ui_layout.sidebar_offset[1]
                        psize = overlay_px(height, 9.5, floor=9)
                    else:
                        px = width - round(height * .021)
                        py = round(height * .145)
                        psize = overlay_px(height, 11.5, floor=11)
                    markers.append((px, py, psize, ("paragon_plan", tuple(board_plan))))
                publish(window, bounds, markers, "paragon_targets", node_count)
                last_mode = "paragon"
                wait_for = ACTIVE_INTERVAL if (wgc_live or paragon_tracking.moving or (boards and not node_count)) else STATIC_INTERVAL
                stopping.wait(max(0, wait_for - (time.monotonic() - started)))
                continue
            if paragon_layout is not None:
                paragon_tracking.reset()
                paragon_layout = None
            if ocr_page == "sidebar_skill":
                sidebar, skill_open = True, bool(ranks)
            elif ocr_page == "full_skill":
                sidebar, skill_open = False, bool(ranks)
            elif ocr_page in ("sidebar_paragon", "full_paragon", "sidebar_equip", "sidebar_talisman", *_merc_pages, *_wp_pages):
                sidebar, skill_open = False, False
            else:
                sidebar = bool(ranks and vis_skill_side)
                skill_open = bool(ranks and (sidebar or vis_skill_full))
            if skill_open:
                last_skill_tab = started
            elif (ranks and started - last_skill_tab < .35 and skill_tracking.transform
                  and ocr_page not in ("sidebar_paragon", "full_paragon", "sidebar_equip", "sidebar_talisman")):
                skill_open, sidebar = True, build_sidebar
            if not skill_open or sidebar != build_sidebar:
                skill_tracking.reset()
            build_sidebar = sidebar
            if skill_open:
                full = gray_frame()
                tree = cv2.resize(full, (round(width * 720 / height), 720), interpolation=cv2.INTER_AREA)
                build_transform = skill_tracking.update(tree, nodes, sidebar, started)
                if build_transform:
                    markers = target_markers(tree, nodes, ranks, build_transform,
                                             width/tree.shape[1], height/tree.shape[0], sidebar)
                    publish(window, bounds, markers, "skill_targets", len(markers))
                else:
                    publish(window, bounds, [], "skill_targets", 0)
                last_mode = "skill"
                wgc_live = getattr(capture, "_wgc", None) is not None and capture._wgc._has_frame
                wait_for = SKILL_INTERVAL if (wgc_live or skill_tracking.moving or not build_transform) else STATIC_INTERVAL
                stopping.wait(max(0, wait_for - (time.monotonic() - started)))
                continue
            last_mode = None

            def collect_screen_helpers(sidebar_open=False, gray=None):
                extra_marks = []
                active_box = None
                english = english_enabled()
                if sidebar_open:
                    active_box = tooltip_box.update(
                        pixels, cursor_client_pos(left, top, width, height), started,
                    )
                if bag_on:
                    if rune_icon_templates["ready"] is not None:
                        rune_icons.set_templates(rune_icon_templates["ready"])
                        rune_icon_templates["ready"] = None
                    if sidebar_open and rune_icons.ready:
                        bag_gray = gray if gray is not None else gray_frame()
                        if started - watched_runes["at"] >= 2.0:
                            watched_runes["keys"] = load_watched_runes()
                            watched_runes["at"] = started
                        extra_marks.extend(rune_icons.markers(
                            bag_gray, watched=watched_runes["keys"], english=english,
                            tooltip_box=active_box, layout=ui_layout,
                        ))
                nonlocal last_sidebar_tab, sidebar_tab_streak, last_equip_cursor, last_equip_cursor_ts
                if sidebar_open and sidebar_build_on and build_info_now:
                    if ocr_page == "sidebar_equip":
                        sidebar_tab = "equip"
                    elif ocr_page == "sidebar_talisman":
                        sidebar_tab = "talisman"
                    elif ocr_page in ("sidebar_skill", "sidebar_paragon", "full_skill", "full_paragon", "sidebar_other"):
                        sidebar_tab = None
                    else:
                        sidebar_tab = vis_char_tab
                    if sidebar_tab:
                        if ocr_page in ("sidebar_equip", "sidebar_talisman"):
                            sidebar_tab_streak = max(2, sidebar_tab_streak + 1)
                        else:
                            sidebar_tab_streak = sidebar_tab_streak + 1 if sidebar_tab == last_sidebar_tab else 1
                        last_sidebar_tab = sidebar_tab
                    else:
                        sidebar_tab_streak = 0
                        last_sidebar_tab = None
                    panel_key = "sidebar_panel_en" if english else "sidebar_panel_zh"
                    panel_data = build_info_now.get(panel_key) or build_info_now.get("sidebar_panel")
                    if sidebar_tab and sidebar_tab_streak >= 2 and panel_data:
                        selected_slot = None
                        if sidebar_tab == "equip":
                            cur_pos = cursor_client_pos(left, top, width, height)
                            if cur_pos != last_equip_cursor:
                                last_equip_cursor = cur_pos
                                last_equip_cursor_ts = started
                            cursor_active = cur_pos is not None and (started - last_equip_cursor_ts) <= 0.45
                            selected_slot = detect_selected_equip_slot(
                                pixels,
                                width,
                                height,
                                cursor=cur_pos,
                                offset=ui_layout.sidebar_offset,
                                cursor_active=cursor_active,
                            )
                        extra_marks.append((
                            width,
                            height,
                            overlay_px(height, 8.0, floor=8),
                            (
                                "sidebar_build",
                                sidebar_tab,
                                panel_data,
                                active_box,
                                ui_layout.sidebar_offset,
                                selected_slot,
                                english,
                            ),
                        ))
                else:
                    sidebar_tab_streak = 0
                    last_sidebar_tab = None
                return extra_marks

            if ocr_page in ("sidebar_equip", "sidebar_talisman", "sidebar_skill", "sidebar_paragon", "sidebar_other", *_merc_pages, *_wp_pages):
                sidebar_open = True
            elif ocr_page in ("full_skill", "full_paragon"):
                sidebar_open = False
            else:
                sidebar_open = vis_sidebar

            # When a right sidebar is open, neither the World Map nor the top-right minimap
            # is visible — skip heavy SIFT and minimap template matching completely.
            if sidebar_open:
                if world_visible and tracker is not None:
                    tracker.reset()
                    world_visible = False
                hud_smoother.reset()
                markers = collect_screen_helpers(sidebar_open=True)
                status = "searching" if enabled else "worms_disabled"
                publish(window, bounds, markers, status, count, 0)
                stopping.wait(max(0, SIDEBAR_INTERVAL - (time.monotonic() - started)))
                continue

            raw_hud = raw_hud_probe if raw_hud_probe is not None else read_hud(pixels, sidebar_open=False, layout=ui_layout)
            hud_marks = hud_smoother.update(raw_hud, started) if (hud_enabled.is_set() or timers_enabled.is_set() or raw_hud) else []

            if not enabled:
                markers = list(hud_marks) if hud_enabled.is_set() else []
                if timers_enabled.is_set() and hud_marks:
                    markers.append(timer_marker(width, height, layout=ui_layout))
                gameplay(window, bounds, markers, "worms_disabled", count)
                stopping.wait(max(0, GAMEPLAY_INTERVAL - (time.monotonic() - started)))
                continue

            # Live gameplay HUD orbs prove the World Map is closed: bypass full-screen
            # grayscale conversion, resize, and SIFT World Map search completely (0% SIFT CPU).
            if raw_hud:
                if world_visible:
                    tracker.reset()
                    world_visible = False
                gray_slot = None
                x0, y0, x1, y1 = minimap_bounds(width, height, layout=ui_layout)
                crop = cv2.cvtColor(pixels[y0:y1, x0:x1], cv2.COLOR_BGRA2GRAY)
                match = minimap.locate(crop)
                status = "mini" if match else "searching"
                radius = overlay_px(height, 3, floor=4)
                markers = [(x0 + x, y0 + y, radius, ("map", kind, region))
                           for x, y, kind, region in minimap.project(crop, match)] if match else []
                map_count = len(markers)
                if hud_enabled.is_set():
                    markers.extend(hud_marks)
                if timers_enabled.is_set() and (hud_marks or match):
                    markers.append(timer_marker(width, height, layout=ui_layout))
                sidebar_tab_streak = 0
                last_sidebar_tab = None
                gameplay(window, bounds, markers, status, count, map_count)
                wait_for = continuity.interval(match and minimap.moving, started)
                stopping.wait(max(0, wait_for - (time.monotonic() - started)))
                continue

            # No HUD orbs and no right sidebar: could be World Map, menu, or loading screen.
            factor = min(1, 1152 / width, 850 / height)
            if factor < 1:
                small_bgra = cv2.resize(
                    pixels, (round(width * factor), round(height * factor)),
                    interpolation=cv2.INTER_LINEAR,
                )
                gray = cv2.cvtColor(small_bgra, cv2.COLOR_BGRA2GRAY)
            else:
                gray = gray_frame()
            points = tracker.update(gray, lead_seconds=WORLD_LEAD_SECONDS)
            match = None
            if tracker.locks:
                if not world_visible:
                    minimap.reset()
                status = "world"
                sx, sy = width / gray.shape[1], height / gray.shape[0]
                radius = world_marker_radius(tracker.locks, height)
                markers = []
                for x, y, kind, region, lock_scale in points:
                    if not (radius < x * sx < width - radius and height * .13 < y * sy < height * .94):
                        continue
                    if kind in {"world_event", "cellar"}:
                        world_zoom = lock_scale * sx * (REGION_SCALE.get(region, 14.4) / 14.4)
                        if world_zoom < WORLD_DETAIL_MIN_ZOOM:
                            continue
                    markers.append((x * sx, y * sy, radius, ("map", kind, region)))
            else:
                x0, y0, x1, y1 = minimap_bounds(width, height, layout=ui_layout)
                crop = cv2.cvtColor(pixels[y0:y1, x0:x1], cv2.COLOR_BGRA2GRAY)
                match = minimap.locate(crop)
                status = "mini" if match else "searching"
                radius = overlay_px(height, 3, floor=4)
                markers = [(x0 + x, y0 + y, radius, ("map", kind, region))
                           for x, y, kind, region in minimap.project(crop, match)] if match else []
            world_visible = bool(tracker.locks)
            map_count = len(markers)
            if not world_visible:
                if hud_enabled.is_set():
                    markers.extend(hud_marks)
                if timers_enabled.is_set() and (hud_marks or match):
                    markers.append(timer_marker(width, height, layout=ui_layout))
            sidebar_tab_streak = 0
            last_sidebar_tab = None
            output = publish if world_visible else gameplay
            output(window, bounds, markers, status, count, map_count)
            wgc_live = getattr(capture, "_wgc", None) is not None and capture._wgc._has_frame
            if world_visible:
                last_mode = "world"
                wait_for = ACTIVE_INTERVAL if (wgc_live or not tracker.static) else STATIC_INTERVAL
            else:
                last_mode = None
                wait_for = continuity.interval(match and minimap.moving, started)
            stopping.wait(max(0, wait_for - (time.monotonic() - started)))


class Overlay:
    def __init__(self, _root=None, allow_capture=False):
        self.surface = LayeredCanvas()
        self.surface.set_capture_allowed(allow_capture)
        self._world_legend_layout = world_legend_layout_for(self.surface.measure_text)
        self.bounds = None
        self.visible = False
        self._has_content = False

    def set_capture_allowed(self, allowed):
        return self.surface.set_capture_allowed(allowed)

    def close(self):
        self.surface.close()

    @staticmethod
    def _chamfer_rect_pts(x0, y0, x1, y1, cut):
        c = max(0.0, min(float(cut), (x1 - x0) * 0.25, (y1 - y0) * 0.45))
        return (
            x0 + c, y0,
            x1 - c, y0,
            x1, y0 + c,
            x1, y1 - c,
            x1 - c, y1,
            x0 + c, y1,
            x0, y1 - c,
            x0, y0 + c,
        )

    @staticmethod
    def _split_timer_segments(text):
        """Split a timer string into typed tokens: ('label' | 'time' | 'sep', text)."""
        tokens = []
        pattern = re.compile(r"(\s*/\s*|[+]?\d{1,2}:\d{2}(?::\d{2})?|--:--)")
        pos = 0
        for match in pattern.finditer(text):
            if match.start() > pos:
                tokens.append(("label", text[pos:match.start()]))
            seg = match.group(0)
            if "/" in seg:
                tokens.append(("sep", seg))
            else:
                tokens.append(("time", seg))
            pos = match.end()
        if pos < len(text):
            tokens.append(("label", text[pos:]))
        return tokens or [("label", text)]

    def _draw_timer_sigil(self, cx, cy, r, kind, state):
        """Draw a compact Sanctuary-style gothic emblem for each world event."""
        muted = state == "muted"
        hot = state in {"active", "urgent"}
        if kind == "helltide":
            glow = "#4AEE4028" if hot else "#24A63B2C"
            outer = "#6E655E" if muted else ("#FF5E3A" if state == "active" else ("#FF9A4D" if state == "urgent" else "#C25B4A"))
            core = "#A3988E" if muted else ("#FFE299" if hot else "#E8A08C")
            if not muted:
                self.surface.draw_oval(cx - r * 1.45, cy - r * 1.45, cx + r * 1.45, cy + r * 1.45, fill=glow)
            # Stylized Hellfire flame crest (pointed diamond + twin ember spurs)
            flame = (
                cx, cy - r * 1.15,
                cx + r * 0.72, cy - r * 0.10,
                cx + r * 0.92, cy + r * 0.35,
                cx, cy + r * 1.05,
                cx - r * 0.92, cy + r * 0.35,
                cx - r * 0.72, cy - r * 0.10,
            )
            self.surface.draw_polygon(flame, fill="#2A0908" if not muted else "#1E1B1A", outline=outer, width=1.4)
            inner = (
                cx, cy - r * 0.58,
                cx + r * 0.38, cy + r * 0.18,
                cx, cy + r * 0.62,
                cx - r * 0.38, cy + r * 0.18,
            )
            self.surface.draw_polygon(inner, fill=core)
            return

        if kind == "boss":
            glow = "#42F0B948" if hot else "#20A8874A"
            outer = "#6E655E" if muted else ("#FFD364" if hot else "#C9A86A")
            core = "#9E958C" if muted else ("#FF5A47" if hot else "#E0C48B")
            if not muted:
                self.surface.draw_oval(cx - r * 1.45, cy - r * 1.45, cx + r * 1.45, cy + r * 1.45, fill=glow)
            # Horned Sanctuary boss crest
            crest = (
                cx - r * 0.95, cy - r * 0.95,
                cx - r * 0.35, cy - r * 0.45,
                cx, cy - r * 0.95,
                cx + r * 0.35, cy - r * 0.45,
                cx + r * 0.95, cy - r * 0.95,
                cx + r * 0.78, cy + r * 0.32,
                cx, cy + r * 1.05,
                cx - r * 0.78, cy + r * 0.32,
            )
            self.surface.draw_polygon(crest, fill="#23190B" if not muted else "#1E1B1A", outline=outer, width=1.35)
            gem = (
                cx, cy - r * 0.22,
                cx + r * 0.32, cy + r * 0.18,
                cx, cy + r * 0.56,
                cx - r * 0.32, cy + r * 0.18,
            )
            self.surface.draw_polygon(gem, fill=core)
            return

        # Legion: arcane twin-lance diamond banner
        glow = "#3E62D4FF" if hot else "#1E5B8FA8"
        outer = "#6E655E" if muted else ("#82E4FF" if hot else "#7EAAC4")
        core = "#9E958C" if muted else ("#E8FAFF" if hot else "#B8D6E8")
        if not muted:
            self.surface.draw_oval(cx - r * 1.45, cy - r * 1.45, cx + r * 1.45, cy + r * 1.45, fill=glow)
        diamond = (
            cx, cy - r * 1.10,
            cx + r * 0.85, cy,
            cx, cy + r * 1.10,
            cx - r * 0.85, cy,
        )
        self.surface.draw_polygon(diamond, fill="#0D1C26" if not muted else "#1E1B1A", outline=outer, width=1.35)
        self.surface.draw_line(cx, cy - r * 0.55, cx, cy + r * 0.55, core, width=1.2)
        self.surface.draw_line(cx - r * 0.42, cy, cx + r * 0.42, cy, core, width=1.2)

    def _draw_timers(self, x, y, size, max_width, entries):
        if not entries:
            return
        palette = {
            ("helltide", "active"): ("#E8B5A2", "#FF8666", "#D9442E", "#2ED93A26"),
            ("helltide", "urgent"): ("#E6BE9E", "#FFBC6E", "#D97F34", "#28D98332"),
            ("helltide", "normal"): ("#C9B39E", "#E6C2B0", "#7D583F", ""),
            ("boss", "active"): ("#E8D5A7", "#FFD86B", "#D9A438", "#2AE0AD3E"),
            ("boss", "urgent"): ("#E8D5A7", "#FFD86B", "#D9A438", "#26E0AD3E"),
            ("boss", "normal"): ("#CBBBA4", "#EFE0C4", "#7D6243", ""),
            ("legion", "active"): ("#B8D6E6", "#8CE8FF", "#4EBCE6", "#264EC2E8"),
            ("legion", "urgent"): ("#B8D6E6", "#8CE8FF", "#4EBCE6", "#224EC2E8"),
            ("legion", "normal"): ("#B4C2CC", "#D2E2EE", "#61727E", ""),
        }

        # Offset slightly from screen (0, 0) in top-left mode so the gothic bevel & end caps never clip.
        draw_x = x + (6 if x <= 2 else 0)
        draw_y = y + (6 if y <= 2 else 0)
        avail_w = max(80, max_width - (draw_x - x))

        # Fit all chambers onto one sleek Sanctuary ribbon, shrinking font only if narrow (minimap).
        fit_size = size
        while fit_size > 7:
            icon_r = max(3.5, fit_size * 0.40)
            icon_gap = max(4, round(fit_size * 0.36))
            cell_pad_x = max(5, round(fit_size * 0.52))
            cap_pad = max(3, round(fit_size * 0.25))
            cell_widths = [
                cell_pad_x * 2 + round(icon_r * 2.2) + icon_gap + self.surface.measure_text(text, fit_size)[0]
                for _k, text, _s in entries
            ]
            total_w = sum(cell_widths) + cap_pad * 2
            if total_w <= avail_w:
                break
            fit_size -= 1

        icon_r = max(3.5, fit_size * 0.40)
        icon_gap = max(4, round(fit_size * 0.36))
        cell_pad_x = max(5, round(fit_size * 0.52))
        cap_pad = max(3, round(fit_size * 0.25))
        pad_y = max(3, round(fit_size * 0.34))
        sample_h = max(self.surface.measure_text(text, fit_size)[1] for _k, text, _s in entries)
        bar_h = max(round(fit_size * 1.55), round(sample_h)) + pad_y * 2
        chamfer = max(3.0, min(7.0, bar_h * 0.26))
        # GenericTypographic trims trailing spaces in MeasureString; measure space width explicitly.
        space_w = max(
            fit_size * 0.28,
            self.surface.measure_text("0 0", fit_size)[0] - self.surface.measure_text("00", fit_size)[0],
        )

        def measure_segment(seg):
            lead = len(seg) - len(seg.lstrip(" "))
            trail = len(seg) - len(seg.rstrip(" "))
            core = seg.strip(" ")
            core_w = self.surface.measure_text(core, fit_size)[0] if core else 0.0
            return lead * space_w, core, core_w, trail * space_w

        cell_widths = []
        cell_tokens = []
        for _k, text, _s in entries:
            tokens = self._split_timer_segments(text)
            measured = []
            text_w = 0.0
            for seg_type, seg in tokens:
                lead_w, core, core_w, trail_w = measure_segment(seg)
                measured.append((seg_type, lead_w, core, core_w, trail_w))
                text_w += lead_w + core_w + trail_w
            cell_widths.append(cell_pad_x * 2 + round(icon_r * 2.2) + icon_gap + text_w)
            cell_tokens.append(measured)

        total_w = sum(cell_widths) + cap_pad * 2
        x0, y0 = float(draw_x), float(draw_y)
        x1, y1 = x0 + total_w, y0 + bar_h

        # 1. Outer drop shadow for separation over bright snow/sand terrain
        shadow_pts = self._chamfer_rect_pts(x0 + 1.5, y0 + 2.0, x1 + 1.5, y1 + 2.0, chamfer)
        self.surface.draw_polygon(shadow_pts, fill="#8A040202")

        # 2. Chamfered obsidian slate base + layered stone shading
        outer_pts = self._chamfer_rect_pts(x0, y0, x1, y1, chamfer)
        self.surface.draw_polygon(outer_pts, fill="#E8120D0C")
        # Subtle warm dark-bronze upper bevel sheen & deep obsidian lower half
        top_h = max(2.0, bar_h * 0.42)
        top_pts = (
            x0 + chamfer, y0 + 1.0,
            x1 - chamfer, y0 + 1.0,
            x1 - 1.0, y0 + chamfer,
            x1 - 1.0, y0 + top_h,
            x0 + 1.0, y0 + top_h,
            x0 + 1.0, y0 + chamfer,
        )
        self.surface.draw_polygon(top_pts, fill="#302E231D")
        bot_pts = (
            x0 + 1.0, y0 + top_h,
            x1 - 1.0, y0 + top_h,
            x1 - 1.0, y1 - chamfer,
            x1 - chamfer, y1 - 1.0,
            x0 + chamfer, y1 - 1.0,
            x0 + 1.0, y1 - chamfer,
        )
        self.surface.draw_polygon(bot_pts, fill="#55060404")

        # 3. Per-chamber ambient wash, top status accent rim, sigil emblem, and two-tone text
        has_hot = any(state in {"active", "urgent"} for _k, _t, state in entries)
        cursor_x = x0 + cap_pad
        cy = y0 + bar_h * 0.5
        inner_cut = max(1.5, chamfer - 1.4)
        for idx, ((kind, _text, state), cw, segs) in enumerate(zip(entries, cell_widths, cell_tokens)):
            if state == "muted":
                label_col, time_col, accent_col, wash_col = ("#877E76", "#9E958C", "#4E453E", "")
            else:
                label_col, time_col, accent_col, wash_col = palette.get(
                    (kind, state), ("#CBBBA4", "#EFE0C4", "#7D6243", "")
                )

            is_first = idx == 0
            is_last = idx == len(entries) - 1
            cell_l = cursor_x
            cell_r = cursor_x + cw
            # Hug the chamfered outer frame cleanly on first/last chambers
            fill_l = (x0 + 1.8) if is_first else (cell_l + 1.0)
            fill_r = (x1 - 1.8) if is_last else (cell_r - 1.0)
            if wash_col and fill_r > fill_l:
                cut_l = inner_cut if is_first else 0.0
                cut_r = inner_cut if is_last else 0.0
                wash_pts = (
                    fill_l + cut_l, y0 + 1.8,
                    fill_r - cut_r, y0 + 1.8,
                    fill_r, y0 + 1.8 + cut_r,
                    fill_r, y1 - 1.8 - cut_r,
                    fill_r - cut_r, y1 - 1.8,
                    fill_l + cut_l, y1 - 1.8,
                    fill_l, y1 - 1.8 - cut_l,
                    fill_l, y0 + 1.8 + cut_l,
                )
                self.surface.draw_polygon(wash_pts, fill=wash_col)
            rim_l = fill_l + (inner_cut if is_first else 1.0)
            rim_r = fill_r - (inner_cut if is_last else 1.0)
            if state in {"active", "urgent"} and rim_r > rim_l:
                self.surface.draw_line(rim_l, y0 + 2.2, rim_r, y0 + 2.2, accent_col, width=1.8)

            # Vertical gothic divider with miniature bronze diamond stud between chambers
            if idx > 0:
                self.surface.draw_line(cell_l, y0 + 4.5, cell_l, y1 - 4.5, "#6E5236", width=1.0)
                stud = max(1.6, min(2.6, fit_size * 0.16))
                stud_pts = (
                    cell_l, cy - stud,
                    cell_l + stud, cy,
                    cell_l, cy + stud,
                    cell_l - stud, cy,
                )
                self.surface.draw_polygon(stud_pts, fill="#B88E54", outline="#2E2012", width=0.8)

            # Draw Sanctuary sigil icon
            sigil_cx = cell_l + cell_pad_x + icon_r * 1.05
            self._draw_timer_sigil(sigil_cx, cy, icon_r, kind, state)

            # Draw two-tone text vertically centered with crisp shadow
            tx = cell_l + cell_pad_x + round(icon_r * 2.2) + icon_gap
            ty = y0 + (bar_h - sample_h) * 0.5
            for seg_type, lead_w, core, core_w, trail_w in segs:
                tx += lead_w
                if core:
                    if seg_type == "time":
                        seg_col = time_col
                    elif seg_type == "sep":
                        seg_col = "#7E6448"
                    else:
                        seg_col = label_col
                    self.surface.draw_text(tx + 1.0, ty + 1.2, core, "#E8070505", fit_size, anchor="nw")
                    self.surface.draw_text(tx, ty, core, seg_col, fit_size, anchor="nw")
                    tx += core_w
                tx += trail_w

            cursor_x = cell_r

        # 4. Double hammered-bronze metallic frame + subtle top specular highlight
        inner_pts = self._chamfer_rect_pts(x0 + 1.6, y0 + 1.6, x1 - 1.6, y1 - 1.6, max(2.0, chamfer - 1.2))
        self.surface.draw_polygon(inner_pts, outline="#4A3623", width=1.0)
        border_col = "#B58749" if has_hot else "#866742"
        self.surface.draw_polygon(outer_pts, outline="#CC070505", width=2.4)
        self.surface.draw_polygon(outer_pts, outline=border_col, width=1.2)
        # Subtle top metallic gold edge gleam
        self.surface.draw_line(x0 + chamfer + 2.0, y0 + 0.8, x1 - chamfer - 2.0, y0 + 0.8, "#66E8C88A", width=0.9)

        # 5. Gothic forged-gold diamond end-caps on left and right edges
        cap_r = max(2.2, min(3.8, bar_h * 0.14))
        for ex in (x0, x1):
            cap_pts = (
                ex, cy - cap_r,
                ex + cap_r, cy,
                ex, cy + cap_r,
                ex - cap_r, cy,
            )
            self.surface.draw_polygon(cap_pts, fill="#D8AF68" if has_hot else "#A88450", outline="#2E1E10", width=0.9)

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
        inner = radius - 1
        self.surface.draw_oval(x - radius, y - radius, x + radius, y + radius, outline="#220b26", width=4)
        self.surface.draw_oval(x - inner, y - inner, x + inner, y + inner, outline="#ef76ff", width=2)
        self.surface.draw_oval(x - 2, y - 2, x + 2, y + 2, fill="#fff4ff")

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

    def _draw_summary_card(self, x_right, y_top, size, title, lines, accent_color):
        if not lines and not title:
            return
        pad_x = max(8, round(size * .7))
        pad_y = max(6, round(size * .5))
        row_gap = max(4, round(size * .32))
        title_size = max(size, round(size * 1.06))
        line_h = round(size * 1.25)
        title_h = round(title_size * 1.28) if title else 0
        widths = [self.surface.measure_text(line, size)[0] for line in lines]
        if title:
            widths.append(self.surface.measure_text(title, title_size)[0])
        box_w = pad_x * 2 + max(widths, default=60)
        sec_gap = max(6, round(size * .55)) if (title and lines) else 0
        lines_h = len(lines) * line_h + max(0, len(lines) - 1) * row_gap
        box_h = pad_y * 2 + title_h + sec_gap + lines_h
        left = max(4, x_right - box_w)
        self.surface.draw_rect(left, y_top, left + box_w, y_top + box_h, fill="#D8141010", outline=accent_color, width=1)
        tx = left + pad_x
        cursor_y = y_top + pad_y
        if title:
            self.surface.draw_text(tx + 1, cursor_y + 1, title, "#0f0b0a", title_size, anchor="nw")
            self.surface.draw_text(tx, cursor_y, title, accent_color, title_size, anchor="nw")
            cursor_y += title_h
            if lines:
                div_y = cursor_y + sec_gap * 0.45
                self.surface.draw_rect(tx, div_y, left + box_w - pad_x, div_y + 1, fill="#5c432d")
                cursor_y += sec_gap
        for idx, line in enumerate(lines):
            ty = cursor_y + idx * (line_h + row_gap)
            self.surface.draw_text(tx + 1, ty + 1, line, "#0f0b0a", size, anchor="nw")
            self.surface.draw_text(tx, ty, line, "#efe5d5", size, anchor="nw")

    def _draw_mercenary_node(self, x, y, radius, is_large, label):
        if is_large:
            self.surface.draw_rect(x - radius - 1, y - radius - 1, x + radius + 1, y + radius + 1, outline="#0b241d", width=5)
            self.surface.draw_rect(x - radius, y - radius, x + radius, y + radius, outline=MERCENARY_COLOR, width=3)
        else:
            self.surface.draw_oval(x - radius - 1, y - radius - 1, x + radius + 1, y + radius + 1, outline="#0b241d", width=5)
            self.surface.draw_oval(x - radius, y - radius, x + radius, y + radius, outline=MERCENARY_COLOR, width=3)
        if label:
            fsize = max(8, min(13, round(radius * 0.48)))
            tw, th = self.surface.measure_text(label, fsize)
            pad_x, pad_y = 4, 2
            bx0 = round(x - tw * 0.5 - pad_x)
            by0 = round(y + radius + 3)
            self.surface.draw_rect(bx0, by0, bx0 + tw + pad_x * 2, by0 + th + pad_y * 2, fill="#D8121010", outline=MERCENARY_COLOR, width=1)
            self.surface.draw_text(bx0 + pad_x + 1, by0 + pad_y + 1, label, "#0f0b0a", fsize, anchor="nw")
            self.surface.draw_text(bx0 + pad_x, by0 + pad_y, label, MERCENARY_COLOR, fsize, anchor="nw")

    def _draw_mercenary_slot(self, x, y, size, rw, rh, mode, label):
        color = {
            "switch": MERCENARY_SWITCH_COLOR,
            "active": MERCENARY_COLOR,
            "reinforce": MERCENARY_REINF_COLOR,
            "skill": MERCENARY_REINF_COLOR,
            "opportunity": MERCENARY_SWITCH_COLOR,
        }.get(mode, MERCENARY_COLOR)
        if rw <= 0 or rh <= 0:
            if label:
                fsize = max(10, round(size * 1.0))
                tw, th = self.surface.measure_text(label, fsize)
                pad_x, pad_y = 6, 2
                bx0 = round(x)
                by0 = max(2, round(y - (th + pad_y * 2) * 0.5))
                self.surface.draw_rect(bx0, by0, bx0 + tw + pad_x * 2, by0 + th + pad_y * 2, fill="#DC141010", outline=color, width=1)
                self.surface.draw_text(bx0 + pad_x + 1, by0 + pad_y + 1, label, "#0f0b0a", fsize, anchor="nw")
                self.surface.draw_text(bx0 + pad_x, by0 + pad_y, label, color, fsize, anchor="nw")
            return
        self.surface.draw_rect(x - 1, y - 1, x + rw + 1, y + rh + 1, outline="#120d0b", width=5)
        self.surface.draw_rect(x, y, x + rw, y + rh, outline=color, width=3)
        if label:
            fsize = max(8, round(size * 0.85))
            tw, th = self.surface.measure_text(label, fsize)
            pad_x, pad_y = 4, 1
            bx0 = round(x)
            by0 = max(2, round(y - th - pad_y * 2 - 2))
            self.surface.draw_rect(bx0, by0, bx0 + tw + pad_x * 2, by0 + th + pad_y * 2, fill="#DC141010", outline=color, width=1)
            self.surface.draw_text(bx0 + pad_x + 1, by0 + pad_y + 1, label, "#0f0b0a", fsize, anchor="nw")
            self.surface.draw_text(bx0 + pad_x, by0 + pad_y, label, color, fsize, anchor="nw")

    def _draw_warplan_node(self, x, y, radius, rank, max_rank, label, height):
        self.surface.draw_oval(x - radius - 1, y - radius - 1, x + radius + 1, y + radius + 1, outline="#0b241d", width=5)
        self.surface.draw_oval(x - radius, y - radius, x + radius, y + radius, outline=WARPLAN_COLOR, width=3)
        if max_rank > 1 or rank > 1:
            badge_size = max(8, min(overlay_px(height, 11.5, floor=10), round(radius * 0.56)))
            rtxt = f"{rank}/{max_rank}" if max_rank > 1 else str(rank)
            tw, th = self.surface.measure_text(rtxt, badge_size)
            pad_x, pad_y = 4, 1
            bx0 = round(x - tw * 0.5 - pad_x)
            by0 = max(2, round(y - radius - th - pad_y * 2 - 4))
            self.surface.draw_rect(bx0, by0, bx0 + tw + pad_x * 2, by0 + th + pad_y * 2, fill="#E0141010", outline=WARPLAN_COLOR, width=1)
            self.surface.draw_text(bx0 + pad_x + 1, by0 + pad_y + 1, rtxt, "#0d0a09", badge_size, anchor="nw")
            self.surface.draw_text(bx0 + pad_x, by0 + pad_y, rtxt, WARPLAN_COLOR, badge_size, anchor="nw")
        elif label:
            fsize = max(8, min(12, round(radius * 0.45)))
            tw, th = self.surface.measure_text(label, fsize)
            pad_x, pad_y = 4, 2
            bx0 = round(x - tw * 0.5 - pad_x)
            by0 = max(2, round(y - radius - th - pad_y * 2 - 4))
            self.surface.draw_rect(bx0, by0, bx0 + tw + pad_x * 2, by0 + th + pad_y * 2, fill="#D8121010", outline=WARPLAN_COLOR, width=1)
            self.surface.draw_text(bx0 + pad_x + 1, by0 + pad_y + 1, label, "#0f0b0a", fsize, anchor="nw")
            self.surface.draw_text(bx0 + pad_x, by0 + pad_y, label, WARPLAN_COLOR, fsize, anchor="nw")

    def _draw_warplan_activity(self, x, y, size, rw, rh, is_active, badge):
        color = WARPLAN_ACTIVE_COLOR if is_active else WARPLAN_COLOR
        self.surface.draw_rect(x - 1, y - 1, x + rw + 1, y + rh + 1, outline="#0b241d", width=4)
        self.surface.draw_rect(x, y, x + rw, y + rh, outline=color, width=2)
        if badge:
            fsize = max(7, round(size * 0.90))
            tw, th = self.surface.measure_text(badge, fsize)
            pad_x, pad_y = 3, 1
            bx0 = round(x + rw - tw - pad_x * 2 + 2)
            by0 = round(y + rh - th - pad_y * 2 + 2)
            self.surface.draw_rect(bx0, by0, bx0 + tw + pad_x * 2, by0 + th + pad_y * 2, fill="#E0141010", outline=color, width=1)
            self.surface.draw_text(bx0 + pad_x + 1, by0 + pad_y + 1, badge, "#0f0b0a", fsize, anchor="nw")
            self.surface.draw_text(bx0 + pad_x, by0 + pad_y, badge, color, fsize, anchor="nw")

    def _draw_world_legend(self, width, height, entries):
        size, items = self._world_legend_layout(width, height, entries)
        for kind, label, cx, cy, radius, tx, ty in items:
            self._draw_map_marker(cx, cy, radius, kind)
            self.surface.draw_text(tx + 1, ty + 1, label, "#0f0b0a", size, anchor="nw")
            self.surface.draw_text(tx, ty, label, "#efe7dc", size, anchor="nw")

    def _draw_equip_detail_card(self, width, height, size, detail, english=False):
        """Draw the Sanctuary gothic crafting/affix breakdown card in the top-left corner."""
        if not isinstance(detail, dict):
            return
        rarity_theme = {
            "mythic":    ("#EF76FF", "#F5A8FF", "#2A1530", "#B25AC2"),
            "unique":    ("#E8B954", "#FFE08C", "#292010", "#B58E3C"),
            "legendary": ("#E87E2A", "#FFB067", "#2A180D", "#B56A2C"),
        }
        # Horadric Cube Tuning Prisms (调谐棱柱 1..6): (zh_label, en_label, fg, bg, border, crystal)
        prism_meta = {
            1: ("侵略", "Off",   "#FF7A7A", "#3D1414", "#C94242", "#FF4D4D"),
            2: ("保护", "Def",   "#73C2FF", "#10283E", "#3B86C4", "#47A8FF"),
            3: ("资源", "Res",   "#72F2A8", "#11331F", "#3BA868", "#42E38A"),
            4: ("实用", "Util",  "#CFA0FF", "#2A183B", "#9562C2", "#B87BFF"),
            5: ("多彩", "Resi",  "#FF9CE6", "#381632", "#C45EA8", "#FF70D8"),
            6: ("娴熟", "Skill", "#FFD873", "#3A290D", "#C4953A", "#FFC13B"),
        }
        mw_palette = {
            1: ("#67E8F9", "#132D36", "#3BAEC2"),
            2: ("#FFD166", "#38290E", "#C4953A"),
            3: ("#FF8282", "#3A1414", "#C95252"),
        }
        rarity = str(detail.get("rarity") or "").strip().lower()
        accent, title_col, hdr_tint, border_hi = rarity_theme.get(
            rarity, ("#B89B6A", "#EDE3D5", "#1F1A16", "#8F744A")
        )
        base_affixes = tuple(detail.get("base") or ())
        temper_affixes = tuple(detail.get("temper") or ())
        sockets = str(detail.get("sockets") or "").strip()
        transfigured = str(detail.get("transfigured") or "").strip()
        quality = int(detail.get("quality") or 0)
        slot_label = str(detail.get("slot_label") or "").strip()
        item_name = str(detail.get("name") or slot_label).strip()

        def _unpack_row(row):
            if len(row) >= 4:
                return str(row[0] or ""), bool(row[1]), int(row[2] or 0), tuple(row[3] or ())
            return str(row[0] or ""), bool(row[1]), int(row[2] or 0), ()

        def _row_pills(is_ga, mw_hits, prisms):
            # Order left-to-right: [GA] [MW] [Prisms...]
            pills = []
            if is_ga:
                pills.append(("GA" if english else "太古", "#FFE082", "#47310D", "#C4983E", None))
            if mw_hits > 0:
                mw_lbl = (
                    (f"MW×{mw_hits}" if mw_hits > 1 else "MW")
                    if english
                    else (f"精造×{mw_hits}" if mw_hits > 1 else "精造")
                )
                fg, bg, bd = mw_palette.get(min(3, mw_hits), mw_palette[3])
                pills.append((mw_lbl, fg, bg, bd, None))
            for pid in prisms:
                info = prism_meta.get(int(pid))
                if info:
                    zh_l, en_l, fg, bg, bd, cry = info
                    pills.append((en_l if english else zh_l, fg, bg, bd, cry))
            return pills

        # Match Diablo IV's in-game equipment tooltip typography 1:1 across resolutions
        # (measured at 1051p: title ink ~24px, affix ink ~18-19px, row step ~30px).
        scale = max(0.85, height / 720.0)
        x0 = max(10, round(height * 0.010))
        y0 = max(10, round(height * 0.010))
        pad_x = max(14, round(14 * scale))
        pad_y = max(10, round(10 * scale))
        cut = max(7, round(7 * scale))

        title_f = max(16, round(height * 0.0225))
        body_f = max(13, round(height * 0.0180))
        sec_f = max(12, round(height * 0.0155))
        badge_f = max(11, round(height * 0.0142))

        def _fit_text(text, max_px, start_f, min_f=11):
            cur = start_f
            while cur > min_f and self.surface.measure_text(text, cur)[0] > max_px:
                cur -= 1
            if self.surface.measure_text(text, cur)[0] <= max_px:
                return text, cur
            trimmed = text
            while len(trimmed) > 3 and self.surface.measure_text(trimmed + "…", cur)[0] > max_px:
                trimmed = trimmed[:-1]
            return (trimmed + "…" if trimmed != text else text), cur

        sections = []
        if base_affixes:
            sections.append(("base", "Affixes" if english else "基础词条", base_affixes))
        if temper_affixes:
            sections.append(("temper", "Tempering" if english else "回火词条", temper_affixes))

        # Auto-size card width so affixes + badges + prisms fit at full in-game font size.
        p_pad_x = max(5, round(5.5 * scale))
        p_pad_y = max(2, round(2 * scale))
        pill_gap = max(4, round(4.5 * scale))
        crystal_r = max(3.5, round(3.8 * scale))
        crystal_extra = round(crystal_r * 2 + 4 * scale)
        bullet_gap = max(7, round(6 * scale))
        q_txt = (f"MW {quality}" if english else f"精造 {quality}") if quality > 0 else ""
        q_pad_x = max(7, round(6 * scale))
        q_pad_y = max(2, round(2.5 * scale))
        hdr_prefix = f"[{slot_label}] " if slot_label else ""
        hdr_full = hdr_prefix + item_name
        needed_inner_w = self.surface.measure_text(hdr_full, title_f)[0]
        if q_txt:
            needed_inner_w += self.surface.measure_text(q_txt, badge_f)[0] + q_pad_x * 2 + round(12 * scale)
        for sec_key, _slbl, rows in sections:
            for raw_row in rows:
                aff_txt, is_ga, mw_hits, prisms = _unpack_row(raw_row)
                bullet = "★" if is_ga else ("✦" if sec_key == "temper" else "◆")
                bw_px, _ = self.surface.measure_text(bullet, body_f)
                tw_px, _ = self.surface.measure_text(aff_txt, body_f)
                pw_sum = 0
                for p_txt, _fg, _bg, _bd, cry in _row_pills(is_ga, mw_hits, prisms):
                    pw_sum += self.surface.measure_text(p_txt, badge_f)[0] + p_pad_x * 2 + (crystal_extra if cry else 0) + pill_gap
                needed_inner_w = max(needed_inner_w, bw_px + bullet_gap + tw_px + (pw_sum + round(10 * scale) if pw_sum else 0))
        if transfigured:
            tf_lbl = f"❖ {'Sanctified' if english else '圣化'}: {transfigured}"
            needed_inner_w = max(needed_inner_w, self.surface.measure_text(tf_lbl, body_f)[0])
        if sockets:
            sk_lbl = f"◇ {'Sockets' if english else '镶嵌'}: {sockets}"
            needed_inner_w = max(needed_inner_w, self.surface.measure_text(sk_lbl, body_f)[0])

        min_card_w = max(350, round(height * 0.385))
        max_card_w = max(min_card_w, min(round(width * 0.42), round(height * 0.56)))
        card_w = max(min_card_w, min(max_card_w, round(needed_inner_w + pad_x * 2 + 4)))

        inner_w = card_w - pad_x * 2
        row_h = max(round(body_f * 1.58), 22)
        sec_h = max(round(sec_f * 1.55), 20)
        hdr_h = max(round(title_f * 1.72), 34)

        total_h = pad_y + hdr_h + round(8 * scale)
        for s_idx, (_sk, _slbl, rows) in enumerate(sections):
            total_h += (round(10 * scale) if s_idx > 0 else 0) + sec_h + len(rows) * row_h + round(4 * scale)
        if not sections:
            total_h += row_h + round(6 * scale)
        if transfigured:
            total_h += round(6 * scale) + row_h
        if sockets:
            total_h += round(10 * scale) + row_h
        total_h += pad_y

        x1 = x0 + card_w
        y1 = min(height - 10, y0 + total_h)

        # 1. Chamfered gothic slate panel + double bronze trim + corner diamonds.
        outer_pts = self._chamfer_rect_pts(x0, y0, x1, y1, cut)
        self.surface.draw_polygon(outer_pts, fill="#EB120E0D", outline=border_hi, width=2.0)
        inner_pts = self._chamfer_rect_pts(x0 + 3.0, y0 + 3.0, x1 - 3.0, y1 - 3.0, max(2, cut - 2))
        self.surface.draw_polygon(inner_pts, outline="#3B2F25", width=1.0)

        # Subtle tinted header wash inside top chamfer
        hy1 = y0 + pad_y + hdr_h
        hdr_pts = (
            x0 + cut, y0 + 2,
            x1 - cut, y0 + 2,
            x1 - 2, y0 + cut,
            x1 - 2, hy1,
            x0 + 2, hy1,
            x0 + 2, y0 + cut,
        )
        self.surface.draw_polygon(hdr_pts, fill=hdr_tint)
        self.surface.draw_line(x0 + pad_x, hy1, x1 - pad_x, hy1, border_hi, width=1.2)

        # Gilded side diamond accents on left & right of header divider
        d = max(3.0, round(3.5 * scale))
        for dx in (x0 + pad_x, x1 - pad_x):
            self.surface.draw_polygon(
                (dx, hy1 - d, dx + d, hy1, dx, hy1 + d, dx - d, hy1),
                fill=accent,
            )

        # 2. Header: [Slot] Item/Aspect Name + right-aligned Masterwork quality pill
        cy = y0 + pad_y + round(hdr_h * 0.48)
        qual_w = 0
        if q_txt:
            qw, qh = self.surface.measure_text(q_txt, badge_f)
            qx1 = x1 - pad_x
            qx0 = qx1 - qw - q_pad_x * 2
            qy0 = round(cy - (qh + q_pad_y * 2) * 0.5)
            qy1 = qy0 + qh + q_pad_y * 2
            self.surface.draw_rect(qx0, qy0, qx1, qy1, fill="#2A2013", outline="#C99D4A", width=1.2)
            self.surface.draw_text(qx0 + q_pad_x, qy0 + q_pad_y, q_txt, "#FFE08C", badge_f, anchor="nw")
            qual_w = (qx1 - qx0) + round(8 * scale)

        hdr_text, hdr_fs = _fit_text(hdr_full, inner_w - qual_w, title_f, min_f=13)
        _, th = self.surface.measure_text(hdr_text, hdr_fs)
        ty = round(cy - th * 0.5)
        self.surface.draw_text(x0 + pad_x + 1, ty + 1, hdr_text, "#090706", hdr_fs, anchor="nw")
        self.surface.draw_text(x0 + pad_x, ty, hdr_text, title_col, hdr_fs, anchor="nw")

        # 3. Affix & Tempering sections
        cur_y = hy1 + round(8 * scale)
        _, body_th = self.surface.measure_text("词", body_f)
        for s_idx, (sec_key, sec_title, rows) in enumerate(sections):
            if s_idx > 0:
                cur_y += round(4 * scale)
                self.surface.draw_line(x0 + pad_x, cur_y, x1 - pad_x, cur_y, "#3C3027", width=1.0)
                cur_y += round(6 * scale)
            sec_col = "#F0A24A" if sec_key == "temper" else "#B8A99A"
            self.surface.draw_text(x0 + pad_x, cur_y, sec_title, sec_col, sec_f, anchor="nw")
            cur_y += sec_h
            for raw_row in rows:
                aff_txt, is_ga, mw_hits, prisms = _unpack_row(raw_row)
                pills = _row_pills(is_ga, mw_hits, prisms)
                pill_total_w = 0
                pill_layouts = []
                for p_txt, fg, bg, bd, cry in pills:
                    pw, ph = self.surface.measure_text(p_txt, badge_f)
                    box_w = pw + p_pad_x * 2 + (crystal_extra if cry else 0)
                    box_h = ph + p_pad_y * 2
                    pill_layouts.append((p_txt, fg, bg, bd, cry, box_w, box_h))
                    pill_total_w += box_w + pill_gap

                bullet = "★" if is_ga else ("✦" if sec_key == "temper" else "◆")
                bullet_col = "#FFE082" if is_ga else ("#F4A950" if sec_key == "temper" else "#9E8D7B")
                txt_col = (
                    "#FFF1C2" if (is_ga or mw_hits > 0)
                    else ("#FFD99E" if sec_key == "temper" else "#E6DDD2")
                )
                bw_px, _ = self.surface.measure_text(bullet, body_f)
                avail_w = max(60, inner_w - bw_px - bullet_gap - pill_total_w - round(6 * scale))
                fitted, f_sz = _fit_text(aff_txt, avail_w, body_f, min_f=11)
                self.surface.draw_text(x0 + pad_x, cur_y, bullet, bullet_col, body_f, anchor="nw")
                self.surface.draw_text(x0 + pad_x + bw_px + bullet_gap + 1, cur_y + 1, fitted, "#0A0807", f_sz, anchor="nw")
                self.surface.draw_text(x0 + pad_x + bw_px + bullet_gap, cur_y, fitted, txt_col, f_sz, anchor="nw")

                rx = x1 - pad_x
                for p_txt, fg, bg, bd, cry, box_w, box_h in reversed(pill_layouts):
                    px0 = rx - box_w
                    py0 = cur_y + max(0, round((body_th - box_h) * 0.5))
                    self.surface.draw_rect(px0, py0, rx, py0 + box_h, fill=bg, outline=bd, width=1)
                    tx_off = px0 + p_pad_x
                    if cry:
                        cx_c = tx_off + crystal_r
                        cy_c = py0 + box_h * 0.5
                        cr_y = crystal_r * 1.15
                        cr_x = crystal_r * 0.85
                        self.surface.draw_polygon(
                            (cx_c, cy_c - cr_y, cx_c + cr_x, cy_c, cx_c, cy_c + cr_y, cx_c - cr_x, cy_c),
                            fill=cry,
                            outline="#FFF6E5",
                            width=0.8,
                        )
                        tx_off += crystal_extra
                    self.surface.draw_text(tx_off, py0 + p_pad_y, p_txt, fg, badge_f, anchor="nw")
                    rx = px0 - pill_gap
                cur_y += row_h
            cur_y += round(3 * scale)

        if not sections:
            empty_msg = "No affix data in build" if english else "当前构筑未填写该部位词条"
            self.surface.draw_text(x0 + pad_x, cur_y, empty_msg, "#998C7E", body_f, anchor="nw")
            cur_y += row_h

        if transfigured:
            cur_y += round(4 * scale)
            tf_lbl = f"❖ {'Sanctified' if english else '圣化'}: {transfigured}"
            tf_txt, tf_sz = _fit_text(tf_lbl, inner_w, body_f, min_f=11)
            self.surface.draw_text(x0 + pad_x, cur_y, tf_txt, "#DFB8FF", tf_sz, anchor="nw")
            cur_y += row_h

        if sockets:
            cur_y += round(4 * scale)
            self.surface.draw_line(x0 + pad_x, cur_y, x1 - pad_x, cur_y, "#3C3027", width=1.0)
            cur_y += round(6 * scale)
            sk_lbl = f"◇ {'Sockets' if english else '镶嵌'}: {sockets}"
            sk_col = "#9BE3FF" if " + " in sockets else "#CFE8B8"
            sk_txt, sk_sz = _fit_text(sk_lbl, inner_w, body_f, min_f=11)
            self.surface.draw_text(x0 + pad_x, cur_y, sk_txt, sk_col, sk_sz, anchor="nw")

    def _draw_sidebar_build(self, width, height, size, tab_kind, panel_data, tooltip_box=None, offset=(0, 0), selected_slot=None, english=False):
        if not isinstance(panel_data, dict):
            return
        sdx, sdy = (int(offset[0]), int(offset[1])) if offset else (0, 0)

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

            left_x = round(width - height * .360) + sdx
            for y_frac, row in zip((.113, .201, .283, .372, .459, .557), left_rows):
                _draw_slot_pill(left_x, round(height * y_frac) + sdy, row, align_right=False)

            right_x = round(width - height * .088) + sdx
            for y_frac, row in zip((.206, .292, .379, .557), right_rows[:4]):
                _draw_slot_pill(right_x, round(height * y_frac) + sdy, row, align_right=True)
            extra_right_x = round(width - height * .018) + sdx
            for y_frac, row in zip((.440, .486), right_rows[4:]):
                _draw_slot_pill(extra_right_x, round(height * y_frac) + sdy, row, align_right=True)
            if selected_slot:
                slot_details = panel_data.get("slot_details") or {}
                detail = slot_details.get(selected_slot)
                if detail is not None:
                    self._draw_equip_detail_card(width, height, size, detail, english=english)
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
                (width - height * .326 + sdx, height * .398 + sdy),
                (width - height * .326 + sdx, height * .270 + sdy),
                (width - height * .203 + sdx, height * .338 + sdy),
                (width - height * .203 + sdx, height * .483 + sdy),
                (width - height * .326 + sdx, height * .548 + sdy),
                (width - height * .450 + sdx, height * .488 + sdy),
                (width - height * .450 + sdx, height * .342 + sdy),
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
                    if rank[0][0] == "conflict":
                        self._draw_conflict_banner(x, y, radius, rank[0][1])
                        continue
                    if rank[0][0] == "diagnostic_test":
                        text = rank[0][1]
                        text_w, text_h = self.surface.measure_text(text, radius)
                        self.surface.draw_rect(x, y, x + text_w + 24, y + text_h + 16,
                                               fill="#18283b", outline="#65e5ff", width=2)
                        self.surface.draw_text(x + 12, y + 8, text, "#ffffff", radius, anchor="nw")
                        continue
                    if rank[0][0] == "legend":
                        entries = rank[0][1]
                        if entries:
                            self._draw_world_legend(bounds[2], bounds[3], entries)
                        continue
                    if rank[0][0] == "paragon_plan":
                        lines = rank[0][1]
                        if lines:
                            self._draw_paragon_plan(x, y, radius, lines)
                        continue
                    if rank[0][0] == "mercenary_node":
                        _, _tier, is_large, label = rank[0]
                        self._draw_mercenary_node(x, y, radius, is_large, label)
                        continue
                    if rank[0][0] == "mercenary_slot":
                        _, rw, rh, mode, label = rank[0]
                        self._draw_mercenary_slot(x, y, radius, rw, rh, mode, label)
                        continue
                    if rank[0][0] == "mercenary_card":
                        _, title, lines = rank[0]
                        self._draw_summary_card(x, y, radius, title, lines, MERCENARY_COLOR)
                        continue
                    if rank[0][0] == "warplan_node":
                        _, n_rank, max_rank, label = rank[0]
                        self._draw_warplan_node(x, y, radius, n_rank, max_rank, label, bounds[3])
                        continue
                    if rank[0][0] == "warplan_activity":
                        _, rw, rh, is_active, badge = rank[0]
                        self._draw_warplan_activity(x, y, radius, rw, rh, is_active, badge)
                        continue
                    if rank[0][0] == "warplan_card":
                        _, title, lines = rank[0]
                        self._draw_summary_card(x, y, radius, title, lines, WARPLAN_COLOR)
                        continue
                    if rank[0][0] == "sidebar_build":
                        _, tab_kind, panel_data, tooltip_box, *sb_extra = rank[0]
                        sb_offset = sb_extra[0] if len(sb_extra) >= 1 else (0, 0)
                        selected_slot = sb_extra[1] if len(sb_extra) >= 2 else None
                        sb_english = bool(sb_extra[2]) if len(sb_extra) >= 3 else False
                        self._draw_sidebar_build(
                            x, y, radius, tab_kind, panel_data, tooltip_box,
                            offset=sb_offset, selected_slot=selected_slot, english=sb_english,
                        )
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
                    self.surface.draw_rect(x - radius, y - radius, x + radius, y + radius, outline=PARAGON_COLOR, width=3)
                    continue
                self.surface.draw_rect(x - radius, y - radius, x + radius, y + radius, outline=PARAGON_COLOR, width=3)
                rank_size = overlay_px(bounds[3], 17, floor=20)
                rx = x + radius + max(5, round(rank_size * .20))
                ry = y - radius
                rank_text = str(rank[0])
                self.surface.draw_text(rx + 1, ry + 1, rank_text, "#0d0a09", rank_size, anchor="w")
                self.surface.draw_text(rx, ry, rank_text, PARAGON_COLOR, rank_size, anchor="w")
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
    parser.add_argument("--dev-capture", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    cv2.setNumThreads(min(4, os.cpu_count() or 1))
    CACHE.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=CACHE / "overlay.log", encoding="utf-8", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")
    if args.probe_minimap:
        full_bgr = cv2.imdecode(np.fromfile(args.probe_minimap, dtype=np.uint8), cv2.IMREAD_COLOR)
        full = read_image(args.probe_minimap)
        with closing(UiAnchorEngine()) as probe_anchor:
            probe_layout = probe_anchor.update(full_bgr, (0, 0, full.shape[1], full.shape[0]), force=True)
        x0, y0, x1, y1 = minimap_bounds(full.shape[1], full.shape[0], layout=probe_layout)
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

    if not set_dpi(-4) and not set_thread_dpi(-4):
        logging.warning("Could not enable per-monitor DPI awareness")
    root = tk.Tk()
    scale = control_scale(root.winfo_screenwidth(), root.winfo_screenheight(), ui_dpi_scale(root))
    if scale < ui_dpi_scale(root):
        root.tk.call("tk", "scaling", scale * 96 / 72)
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
    GRID_PADX = round(4 * dpi_scale)
    GRID_PADY = round(4 * dpi_scale)
    GRID_MIN_COL = round(174 * dpi_scale)
    col_gap = round(12 * dpi_scale)
    CONTROL_W = round(440 * dpi_scale)
    CONTROL_H = round(525 * dpi_scale)
    BUILD_W = round(465 * dpi_scale)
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
        bbox = left_canvas.bbox("all")
        if bbox:
            # Anchor the region at the origin and never let it be shorter than the viewport,
            # otherwise the canvas can be scrolled past the content, showing blank space.
            region_w = max(bbox[2], 1)
            region_h = max(bbox[3], left_canvas.winfo_height(), 1)
            left_canvas.configure(scrollregion=(0, 0, region_w, region_h))
            if bbox[3] <= left_canvas.winfo_height():
                left_canvas.yview_moveto(0)
        width = left_canvas.winfo_width()
        req = main_panel.winfo_reqwidth()
        if width > 1:
            # Never squeeze the two-column grid below its natural width (clips right-side icons).
            left_canvas.itemconfigure(main_window_id, width=max(width, req))

    def on_left_mousewheel(event):
        content_h = main_panel.winfo_reqheight()
        if content_h <= left_canvas.winfo_height():
            # Everything fits; nothing to scroll (avoids scrolling into blank space).
            left_canvas.yview_moveto(0)
            return "break"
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
        prefs["hud_enabled"] = bool(hud_checked.get())
        prefs["timers_enabled"] = bool(timers_checked.get())
        prefs["timer_position"] = timer_position.get()
        prefs["timer_helltide"] = bool(timer_helltide.get())
        prefs["timer_boss"] = bool(timer_boss.get())
        prefs["timer_legion"] = bool(timer_legion.get())
        prefs["bag_grid_enabled"] = bool(bag_grid_checked.get())
        prefs["sidebar_build_enabled"] = bool(sidebar_build_checked.get())
        prefs["mercenary_highlight_enabled"] = bool(mercenary_highlight_checked.get())
        prefs["warplan_highlight_enabled"] = bool(warplan_highlight_checked.get())
        prefs["hotkeys_enabled"] = bool(hotkeys_checked.get())
        prefs["hotkey_toggle_overlay"] = hotkey_specs["toggle_overlay"]
        prefs["hotkey_toggle_map"] = hotkey_specs["toggle_map"]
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

    def lock_left_column(width):
        """Keep the feature pane at a stable width so the build panel cannot squeeze it."""
        left_host.configure(width=width)
        left_host.pack_propagate(False)
        left_canvas.configure(width=max(1, width - left_scroll.winfo_reqwidth()))

    def unlock_left_column():
        left_host.pack_propagate(True)

    def measure_control_size():
        """Fit the control window to content on 1K–4K DPI without clipping icons."""
        root.update_idletasks()
        need_w = max(CONTROL_W, main_panel.winfo_reqwidth() + left_scroll.winfo_reqwidth())
        screen_w = max(1, root.winfo_screenwidth() - round(48 * dpi_scale))
        screen_h = max(1, root.winfo_screenheight() - round(96 * dpi_scale))
        return min(need_w, screen_w), min(CONTROL_H, screen_h)

    def apply_default_window_size():
        unlock_left_column()
        need_w, need_h = measure_control_size()
        root.minsize(need_w, min(MIN_H, need_h))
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
    active_zone_checked = tk.BooleanVar(value=prefs["active_zone_only"])
    world_events_checked = tk.BooleanVar(value=bool(prefs.get("world_events_enabled", False)))
    cellars_checked = tk.BooleanVar(value=bool(prefs.get("cellars_enabled", False)))

    def sync_map_enabled():
        if any((
            worms_checked.get(),
            chest_mystery_checked.get(),
            chest_steel_checked.get(),
            events_checked.get(),
            rituals_checked.get(),
            world_events_checked.get(),
            cellars_checked.get(),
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
        cell.columnconfigure(1, weight=1)
        check = ttk.Checkbutton(cell, variable=variable, command=command)
        check.grid(row=0, column=0, sticky="w")
        icon = legend_icons.get(icon_key) if icon_key else None
        if icon is not None:
            badge = ttk.Label(cell, image=icon, cursor="hand2")
            badge.grid(row=0, column=1, sticky="w", padx=(round(2 * dpi_scale), round(2 * dpi_scale)))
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

    timer_position = tk.StringVar(value=prefs.get("timer_position", "top_left"))
    if timer_position.get() not in {"top_left", "minimap"}:
        timer_position.set("top_left")
    timer_pos_options = (("top_left", "timer_pos_top_left"), ("minimap", "timer_pos_minimap"))
    timer_pos_display = tk.StringVar()
    timer_helltide = tk.BooleanVar(value=bool(prefs.get("timer_helltide", True)))
    timer_boss = tk.BooleanVar(value=bool(prefs.get("timer_boss", True)))
    timer_legion = tk.BooleanVar(value=bool(prefs.get("timer_legion", True)))

    # Unified world-event timer module (master toggle + position + 3 sub-event toggles).
    timer_group = ttk.Frame(
        features,
        relief="groove",
        borderwidth=1,
        padding=(round(8 * dpi_scale), round(6 * dpi_scale)),
    )
    timer_group.columnconfigure(0, weight=1)

    timer_header = ttk.Frame(timer_group)
    timer_header.grid(row=0, column=0, sticky="ew")
    timer_header.columnconfigure(0, weight=1)

    def sync_timer_subcontrols():
        enabled = bool(timers_checked.get())
        for check in (timer_ht_check, timer_boss_check, timer_legion_check):
            check.state(["!disabled"] if enabled else ["disabled"])
        if enabled:
            timer_pos_combo.state(["!disabled", "readonly"])
        else:
            timer_pos_combo.state(["disabled"])

    def toggle_timers():
        if timers_checked.get():
            timers_enabled.set()
        else:
            timers_enabled.clear()
        sync_timer_subcontrols()
        persist_settings()

    timers_cell, timers_toggle = make_icon_checkbutton(timer_header, timers_checked, toggle_timers, "timers")
    timers_cell.grid(row=0, column=0, sticky="w")

    timer_pos_cell = ttk.Frame(timer_header)
    timer_pos_cell.grid(row=0, column=1, sticky="e", padx=(round(8 * dpi_scale), 0))
    timer_pos_label = ttk.Label(timer_pos_cell)
    timer_pos_label.grid(row=0, column=0, sticky="w", padx=(0, round(4 * dpi_scale)))
    timer_pos_combo = ttk.Combobox(
        timer_pos_cell,
        textvariable=timer_pos_display,
        state="readonly",
        width=10,
    )
    timer_pos_combo.grid(row=0, column=1, sticky="e")

    def on_timer_position_change(_event=None):
        strings = TEXT[language.get()]
        selected = timer_pos_display.get()
        for value, text_key in timer_pos_options:
            if strings[text_key] == selected:
                timer_position.set(value)
                break
        persist_settings()

    timer_pos_combo.bind("<<ComboboxSelected>>", on_timer_position_change)

    timer_sub_row = ttk.Frame(timer_group)
    timer_sub_row.grid(
        row=1,
        column=0,
        sticky="ew",
        padx=(round(18 * dpi_scale), 0),
        pady=(round(5 * dpi_scale), 0),
    )
    for col in range(3):
        timer_sub_row.columnconfigure(col, weight=1)
    timer_ht_cell, timer_ht_check = make_icon_checkbutton(timer_sub_row, timer_helltide, persist_settings, "timer_helltide")
    timer_boss_cell, timer_boss_check = make_icon_checkbutton(timer_sub_row, timer_boss, persist_settings, "timer_boss")
    timer_legion_cell, timer_legion_check = make_icon_checkbutton(timer_sub_row, timer_legion, persist_settings, "timer_legion")
    timer_ht_cell.grid(row=0, column=0, sticky="w", padx=(0, round(6 * dpi_scale)))
    timer_boss_cell.grid(row=0, column=1, sticky="w", padx=(0, round(6 * dpi_scale)))
    timer_legion_cell.grid(row=0, column=2, sticky="w")
    timer_sub_widgets = (
        (timer_ht_check, "timer_helltide"),
        (timer_boss_check, "timer_boss"),
        (timer_legion_check, "timer_legion"),
    )
    sync_timer_subcontrols()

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

    # Build-specific highlight & sidebar toggles live inside the right-hand Build Reference panel.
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

    mercenary_highlight_enabled = threading.Event()
    mercenary_highlight_checked = tk.BooleanVar(value=bool(prefs.get("mercenary_highlight_enabled", True)))
    if mercenary_highlight_checked.get():
        mercenary_highlight_enabled.set()

    def toggle_mercenary_highlight():
        if mercenary_highlight_checked.get():
            mercenary_highlight_enabled.set()
        else:
            mercenary_highlight_enabled.clear()
        persist_settings()

    warplan_highlight_enabled = threading.Event()
    warplan_highlight_checked = tk.BooleanVar(value=bool(prefs.get("warplan_highlight_enabled", True)))
    if warplan_highlight_checked.get():
        warplan_highlight_enabled.set()

    def toggle_warplan_highlight():
        if warplan_highlight_checked.get():
            warplan_highlight_enabled.set()
        else:
            warplan_highlight_enabled.clear()
        persist_settings()

    build_panel = create_build_panel(
        content, language, select_build, CACHE / "build-history.json",
        on_build_aspects=select_build_aspects,
        sidebar_build_var=sidebar_build_checked,
        on_sidebar_build_toggle=toggle_sidebar_build,
        mercenary_var=mercenary_highlight_checked,
        on_mercenary_toggle=toggle_mercenary_highlight,
        warplan_var=warplan_highlight_checked,
        on_warplan_toggle=toggle_warplan_highlight,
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
            control_w, control_h = measure_control_size()
            lock_left_column(control_w)
            left_host.pack_configure(side="left", fill="y", expand=False)
            build_panel.pack(side="right", fill="both", expand=True)
            sync_topmost = getattr(build_panel, "sync_topmost", None)
            if callable(sync_topmost):
                sync_topmost(True)
            total_w = min(control_w + BUILD_W, max(1, root.winfo_screenwidth() - round(48 * dpi_scale)))
            height = min(max(control_h, root.winfo_height()), max(1, root.winfo_screenheight() - round(96 * dpi_scale)))
            root.minsize(min(control_w + round(360 * dpi_scale), total_w), min(MIN_H, height))
            root.geometry(f"{total_w}x{height}")
            root.after_idle(sync_left_scroll)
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

    # Top 2x2 core feature grid: (1, 2 / 3, 4), followed by grouped module (5) World Event Timers.
    register_feature(build_cell, build_button, lambda strings: strings["builds_close" if build_panel.winfo_manager() else "builds"])
    register_feature(hud_cell, hud_toggle, lambda strings: strings["hud"])
    register_feature(bag_grid_cell, bag_grid_check, lambda strings: strings["bag_grid"])
    timer_module_number = len(feature_entries) + 1
    timer_group_row = (len(feature_entries) + GRID_COLS - 1) // GRID_COLS
    timer_group.grid(
        row=timer_group_row,
        column=0,
        columnspan=3,
        sticky="ew",
        padx=GRID_PADX,
        pady=(GRID_PADY + round(2 * dpi_scale), GRID_PADY),
    )
    feature_entries.append((timer_module_number, timers_toggle, lambda strings: strings["timers"]))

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
        (active_zone_checked, "active_zone_only", persist_settings, None),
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
    # Same column contract as features/layers so the chord buttons line up with the right column.
    configure_two_column_grid(hotkeys_frame, "hotkey")
    hotkeys_toggle = ttk.Checkbutton(hotkeys_frame, variable=hotkeys_checked)
    hotkeys_toggle.grid(row=0, column=0, columnspan=3, sticky="w", padx=GRID_PADX, pady=(0, GRID_PADY))
    hotkey_rows = {}
    for offset, key in enumerate(("toggle_overlay", "toggle_map"), start=1):
        name_label = ttk.Label(hotkeys_frame)
        name_label.grid(row=offset, column=0, sticky="w", padx=GRID_PADX, pady=GRID_PADY)
        button_cell = ttk.Frame(hotkeys_frame)
        button_cell.grid(row=offset, column=2, sticky="w", padx=GRID_PADX, pady=GRID_PADY)
        chord_btn = ttk.Button(button_cell, width=HOTKEY_CHORD_WIDTH)
        chord_btn.grid(row=0, column=0, sticky="w")
        reset_btn = ttk.Button(button_cell, width=HOTKEY_RESET_WIDTH)
        reset_btn.grid(row=0, column=1, sticky="w", padx=(GRID_PADX, 0))
        hotkey_rows[key] = (name_label, chord_btn, reset_btn)
    hotkeys_status = ttk.Label(hotkeys_frame)
    hotkeys_status.grid(
        row=len(hotkey_rows) + 1, column=0, columnspan=3,
        sticky="w", padx=GRID_PADX, pady=(GRID_PADY, 0),
    )

    dev_capture = {"on": bool(args.dev_capture)}
    overlay = Overlay(root, allow_capture=dev_capture["on"])
    timer_store = EventTimerStore()
    stopping = threading.Event()
    overlay_visible = threading.Event()
    overlay_visible.set()
    diagnostic_state = {"open": False, "errors": {}}
    test_deadline = test_until = 0.0
    test_window = None
    test_game = False

    def start_overlay_test():
        nonlocal test_deadline, test_until, test_window
        test_deadline, test_until = time.monotonic() + 30, 0.0
        test_window = None
        diagnostic_state["test"] = ("armed", None)

    def open_diagnostics():
        show_diagnostics(root, language.get() == "English", VERSION, diagnostic_state,
                         start_overlay_test, overlay_visible.is_set)
    map_labels_enabled = threading.Event()
    map_labels_enabled.set()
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
        version_label = ttk.Label(body, text=strings["version"].format(VERSION))
        version_label.pack(anchor="w", pady=(4, 0))
        ttk.Label(body, text=strings["free"]).pack(anchor="w", pady=(2, 0))
        ttk.Label(body, text=strings["about_blurb"], wraplength=round(420 * dpi_scale), justify="left").pack(
            anchor="w", pady=(10, 0)
        )
        ttk.Label(body, text=COPYRIGHT).pack(anchor="w", pady=(10, 0))
        dev_slot = ttk.Frame(body)
        dev_clicks = {"n": 0, "open": False}

        def reveal_dev(_event=None):
            if dev_clicks["open"]:
                return
            dev_clicks["n"] += 1
            if dev_clicks["n"] < 7:
                return
            dev_clicks["open"] = True
            dev_slot.pack(fill="x", pady=(10, 0), before=actions)
            ttk.Separator(dev_slot, orient="horizontal").pack(fill="x", pady=(0, 8))
            dev_var = tk.BooleanVar(value=dev_capture["on"])

            def on_dev_capture():
                dev_capture["on"] = bool(dev_var.get())
                overlay.set_capture_allowed(dev_capture["on"])

            label = "Developer: Allow screen capture" if language.get() == "English" else "开发者选项：允许截屏捕获"
            ttk.Checkbutton(dev_slot, text=label, variable=dev_var, command=on_dev_capture).pack(anchor="w")
            dialog.update_idletasks()

        version_label.bind("<Button-1>", reveal_dev)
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
    update_session = {"active": False, "dialog": None, "dismissed": set()}

    def _format_bytes(num_bytes):
        value = float(max(num_bytes, 0))
        if value < 1024:
            return f"{int(value)} B"
        if value < 1024 * 1024:
            return f"{value / 1024:.1f} KB"
        return f"{value / (1024 * 1024):.1f} MB"

    def start_in_app_update(result):
        """Show a foreground progress dialog, download the latest Gitee EXE, and apply it."""
        if not root.winfo_exists():
            return False
        if update_session["active"]:
            existing = update_session.get("dialog")
            if existing is not None:
                try:
                    if existing.winfo_exists():
                        existing.lift()
                        existing.focus_force()
                except tk.TclError:
                    pass
            return True

        download_url = str(result.get("download_url") or "").strip()
        if not download_url:
            return False
        latest = str(result.get("latest") or "").strip() or VERSION
        release_url = str(result.get("url") or RELEASES_PAGE).strip() or RELEASES_PAGE
        strings = TEXT[language.get()]

        update_session["active"] = True
        dialog = tk.Toplevel(root)
        dialog.title(strings["update_dialog_title"])
        dialog.transient(root)
        dialog.resizable(False, False)
        try:
            dialog.attributes("-topmost", True)
        except tk.TclError:
            pass
        update_session["dialog"] = dialog

        body = ttk.Frame(dialog, padding=16)
        body.pack(fill="both", expand=True)
        wrap_px = round(380 * dpi_scale)
        heading_font = tkfont.nametofont("TkDefaultFont").copy()
        heading_font.configure(weight="bold")
        ttk.Label(
            body,
            text=strings["update_dialog_heading"].format(latest, VERSION),
            font=heading_font,
            wraplength=wrap_px,
            justify="left",
        ).pack(anchor="w")

        progress = ttk.Progressbar(
            body,
            orient="horizontal",
            mode="indeterminate",
            length=round(360 * dpi_scale),
            maximum=100,
        )
        progress.pack(fill="x", pady=(12, 8))

        status_var = tk.StringVar(value=strings["update_connecting"])
        ttk.Label(body, textvariable=status_var, wraplength=wrap_px, justify="left").pack(anchor="w")

        actions = ttk.Frame(body)
        actions.pack(fill="x", pady=(14, 0))

        cancel_event = threading.Event()
        state = {"restarting": False, "indeterminate": True}

        def clear_actions():
            for child in actions.winfo_children():
                child.destroy()

        def close_dialog(dismiss=True):
            if state["restarting"]:
                return
            cancel_event.set()
            if dismiss and latest:
                update_session["dismissed"].add(latest)
            update_session["active"] = False
            update_session["dialog"] = None
            try:
                if dialog.winfo_exists():
                    dialog.destroy()
            except tk.TclError:
                pass

        dialog.protocol("WM_DELETE_WINDOW", lambda: close_dialog(dismiss=True))

        def position_dialog():
            dialog.update_idletasks()
            dw = dialog.winfo_reqwidth()
            dh = dialog.winfo_reqheight()
            sw = dialog.winfo_screenwidth()
            sh = dialog.winfo_screenheight()
            try:
                if root.state() == "normal" and root.winfo_viewable():
                    px = root.winfo_rootx() + (root.winfo_width() - dw) // 2
                    py = root.winfo_rooty() + (root.winfo_height() - dh) // 2
                else:
                    px = (sw - dw) // 2
                    py = (sh - dh) // 2
            except tk.TclError:
                px = (sw - dw) // 2
                py = (sh - dh) // 2
            px = max(16, min(px, max(16, sw - dw - 16)))
            py = max(16, min(py, max(16, sh - dh - 16)))
            dialog.geometry(f"+{px}+{py}")
            dialog.lift()
            try:
                dialog.focus_force()
            except tk.TclError:
                pass

        def show_error(message_text, allow_retry=True):
            if not dialog.winfo_exists():
                return
            if state["indeterminate"]:
                progress.stop()
                state["indeterminate"] = False
            progress.configure(mode="determinate", value=0)
            status_var.set(message_text)
            clear_actions()
            if allow_retry:
                ttk.Button(actions, text=strings["update_retry"], command=begin_download).pack(side="left")
            ttk.Button(
                actions,
                text=strings["update_open_page"],
                command=lambda: webbrowser.open(release_url),
            ).pack(side="left", padx=(8 if allow_retry else 0, 0))
            ttk.Button(
                actions,
                text=strings["update_close"],
                command=lambda: close_dialog(dismiss=True),
            ).pack(side="right")
            dialog.update_idletasks()

        def begin_download():
            if not dialog.winfo_exists():
                return
            cancel_event.clear()
            clear_actions()
            ttk.Button(
                actions,
                text=strings["update_cancel"],
                command=lambda: close_dialog(dismiss=True),
            ).pack(side="right")
            status_var.set(strings["update_connecting"])
            progress.configure(mode="indeterminate", value=0)
            progress.start(12)
            state["indeterminate"] = True

            target_exe = current_exe_path()
            if target_exe is not None and not is_dir_writable(target_exe.parent):
                show_error(strings["update_dir_readonly"].format(target_exe.parent), allow_retry=False)
                return

            update_dir = CACHE / "updates"
            staged_exe = update_dir / f"D4Tools-{latest}.exe"

            def on_progress(downloaded, total, speed_bps):
                def apply_progress():
                    if not dialog.winfo_exists() or cancel_event.is_set() or state["restarting"]:
                        return
                    if total > 0:
                        if state["indeterminate"]:
                            progress.stop()
                            progress.configure(mode="determinate")
                            state["indeterminate"] = False
                        pct = min(100, int(downloaded * 100 / total))
                        progress.configure(value=pct)
                        status_var.set(
                            strings["update_downloading"].format(
                                _format_bytes(downloaded),
                                _format_bytes(total),
                                pct,
                                _format_bytes(speed_bps),
                            )
                        )
                    else:
                        status_var.set(
                            strings["update_downloading_unknown"].format(
                                _format_bytes(downloaded),
                                _format_bytes(speed_bps),
                            )
                        )

                try:
                    root.after(0, apply_progress)
                except tk.TclError:
                    pass

            def download_worker():
                try:
                    download_release_exe(
                        download_url,
                        staged_exe,
                        current_version=VERSION,
                        progress_cb=on_progress,
                        cancel_event=cancel_event,
                    )
                except UpdateCancelledError:
                    return
                except Exception as exc:
                    logging.warning("In-app update download failed: %s", exc)
                    try:
                        root.after(
                            0,
                            lambda msg=str(exc): show_error(strings["update_download_failed"].format(msg)),
                        )
                    except tk.TclError:
                        pass
                    return

                if cancel_event.is_set():
                    return

                if target_exe is not None:
                    def finish_frozen_update():
                        if not dialog.winfo_exists():
                            return
                        state["restarting"] = True
                        if state["indeterminate"]:
                            progress.stop()
                            progress.configure(mode="determinate")
                            state["indeterminate"] = False
                        progress.configure(value=100)
                        status_var.set(strings["update_restarting"])
                        clear_actions()
                        dialog.update_idletasks()
                        try:
                            launch_self_updater(staged_exe, target_exe, work_dir=update_dir)
                        except Exception as exc:
                            logging.exception("Failed to launch self-updater")
                            state["restarting"] = False
                            show_error(strings["update_download_failed"].format(exc))
                            return
                        root.after(300, root.destroy)

                    try:
                        root.after(0, finish_frozen_update)
                    except tk.TclError:
                        pass
                else:
                    def finish_source_download():
                        if not dialog.winfo_exists():
                            return
                        if state["indeterminate"]:
                            progress.stop()
                            progress.configure(mode="determinate")
                            state["indeterminate"] = False
                        progress.configure(value=100)
                        status_var.set(strings["update_source_downloaded"].format(staged_exe))
                        clear_actions()

                        def launch_downloaded():
                            try:
                                launch_executable(staged_exe)
                            except OSError as exc:
                                show_error(strings["update_download_failed"].format(exc), allow_retry=False)
                                return
                            root.after(150, root.destroy)

                        def open_update_folder():
                            try:
                                os.startfile(str(staged_exe.parent))
                            except OSError:
                                pass

                        ttk.Button(actions, text=strings["update_launch_new"], command=launch_downloaded).pack(
                            side="left"
                        )
                        ttk.Button(actions, text=strings["update_open_folder"], command=open_update_folder).pack(
                            side="left", padx=(8, 0)
                        )
                        ttk.Button(
                            actions,
                            text=strings["update_close"],
                            command=lambda: close_dialog(dismiss=True),
                        ).pack(side="right")
                        dialog.update_idletasks()

                    try:
                        root.after(0, finish_source_download)
                    except tk.TclError:
                        pass

            threading.Thread(target=download_worker, name="d4tools-update-download", daemon=True).start()

        position_dialog()
        begin_download()
        return True

    def present_update_result(result, *, quiet=False):
        """Show update UI. Automatically downloads & installs when Gitee has a newer EXE."""
        if not root.winfo_exists():
            return
        strings = TEXT[language.get()]
        status = result.get("status")
        if status == "update":
            latest = result.get("latest") or ""
            if result.get("download_url"):
                if quiet and latest in update_session["dismissed"]:
                    return
                start_in_app_update(result)
                return
            if quiet:
                # Release tag exists on Gitee, but the EXE attachment is not ready yet; wait for next poll.
                return
            if messagebox.askyesno(
                strings["menu_check_updates"],
                strings["update_available"].format(latest, VERSION),
                parent=root,
            ):
                webbrowser.open(result.get("url") or RELEASES_PAGE)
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
        if update_session["active"]:
            existing = update_session.get("dialog")
            if existing is not None:
                try:
                    if existing.winfo_exists():
                        existing.lift()
                        existing.focus_force()
                except tk.TclError:
                    pass
            return
        if update_check_busy["on"]:
            return
        update_session["dismissed"].clear()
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

    def start_update_poller():
        """Poll Gitee Releases on launch and periodically to auto-update in real time."""

        def worker():
            cleanup_stale_updates(CACHE / "updates")
            while not stopping.is_set():
                if not update_session["active"] and not update_check_busy["on"]:
                    try:
                        result = check_latest_release(VERSION)
                    except Exception as exc:
                        logging.info("Background update check failed: %s", exc)
                        result = {"status": "error", "message": str(exc)}
                    if result.get("status") == "update" and result.get("download_url"):
                        try:
                            root.after(0, lambda r=result: present_update_result(r, quiet=True))
                        except tk.TclError:
                            return
                if stopping.wait(UPDATE_POLL_INTERVAL_SECONDS):
                    return

        threading.Thread(target=worker, name="d4tools-update-poller", daemon=True).start()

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
        help_menu.add_command(label=strings["menu_diagnostics"], command=open_diagnostics)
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
        timer_pos_label.configure(text=strings["timer_position"])
        timer_pos_combo.configure(values=[strings[key] for _value, key in timer_pos_options])
        current_pos_key = dict(timer_pos_options).get(timer_position.get(), "timer_pos_top_left")
        timer_pos_display.set(strings[current_pos_key])
        for check, text_key in timer_sub_widgets:
            check.configure(text=strings[text_key])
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
    # Delay slightly so the control window finishes first layout before any update dialog.
    root.after(600, start_update_poller)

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
                bag_grid_enabled=bag_grid_enabled,
                sidebar_build_enabled=sidebar_build_enabled,
                mercenary_highlight_enabled=mercenary_highlight_enabled,
                warplan_highlight_enabled=warplan_highlight_enabled,
                diagnostic_state=diagnostic_state,
                overlay_visible=overlay_visible,
            )
        except Exception as exc:
            diagnostic_state["worker_error"] = True
            diagnostic_state["errors"]["recognition_worker"] = type(exc).__name__
            logging.exception("Overlay stopped")
            publish(None, None, [], "failed", CACHE / "overlay.log")

    next_render_retry = 0.0

    def poll():
        nonlocal message, next_render_retry, test_deadline, test_until, test_window, test_game
        has_new = False
        try:
            message = updates.get_nowait()
            has_new = True
        except queue.Empty:
            pass
        game, bounds, markers, key, *values = message
        build_info = active_build_aspects
        current_window = foreground()
        visible_flag = overlay_visible.is_set()
        timer_sec = int(time.time()) if timers_enabled.is_set() else 0
        state_key = (
            current_window,
            visible_flag,
            language.get(),
            worms_checked.get(),
            chest_mystery_checked.get(),
            chest_steel_checked.get(),
            events_checked.get(),
            rituals_checked.get(),
            world_events_checked.get(),
            cellars_checked.get(),
            active_zone_checked.get(),
            map_labels_enabled.is_set(),
            hud_enabled.is_set(),
            timers_enabled.is_set(),
            timer_position.get(),
            timer_helltide.get(),
            timer_boss.get(),
            timer_legion.get(),
            timer_sec,
            id(build_info),
            bool(test_deadline),
        )
        if not has_new and state_key == poll.last_state_key and not test_deadline and next_render_retry == 0.0:
            if bounds and visible_flag and game == current_window:
                poll_ms = POLL_INTERACTIVE_MS if key in {"skill_targets", "paragon_targets", "mercenary_targets", "warplan_targets", "world", "mini"} else POLL_ACTIVE_MS
            else:
                poll_ms = POLL_IDLE_MS
            root.after(poll_ms, poll)
            return
        poll.last_state_key = state_key
        english = language.get() == "English"
        world_legend_added = False
        if not visible_flag:
            bounds, markers = None, []
        elif game != current_window:
            bounds, markers = None, []
        elif key not in {"skill_targets", "paragon_targets", "mercenary_targets", "warplan_targets"}:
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
            zone_filter = timer_store.active_helltide_zones() if active_zone_checked.get() else None
            map_visible_count = 0
            for mark in markers:
                if len(mark) == 4 and isinstance(mark[3], tuple):
                    tag = mark[3][0]
                    if tag == "map":
                        if not map_labels_enabled.is_set():
                            continue
                        _, kind, region = mark[3]
                        in_zone = zone_filter is None or kind not in HELLTIDE_MARKER_KINDS or region in zone_filter
                        if enabled_map_kinds.get(kind) and in_zone:
                            filtered.append((mark[0], mark[1], mark[2], ("map", kind)))
                            map_visible_count += 1
                    elif tag == "timers":
                        if timers_enabled.is_set():
                            entries = timer_store.snapshot(
                                english=english,
                                show_helltide=timer_helltide.get(),
                                show_boss=timer_boss.get(),
                                show_legion=timer_legion.get(),
                            )
                            if entries:
                                pos = timer_position.get()
                                if bounds and len(bounds) == 4:
                                    tx, ty, tsize, (_, tmax_w) = timer_marker(bounds[2], bounds[3], position=pos)
                                    filtered.append((tx, ty, tsize, ("timers", tmax_w, entries)))
                                else:
                                    filtered.append((mark[0], mark[1], mark[2], ("timers", mark[3][1], entries)))
                    elif tag in {
                        "icon_label", "icon_watch",
                        "sidebar_build",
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
                ):
                    if enabled_map_kinds.get(kind):
                        legend_items.append((kind, strings[label_key]))
                if legend_items:
                    filtered.append((0, 0, 0, ("legend", tuple(legend_items))))
                    world_legend_added = True
            markers = filtered
        if bounds and overlay_visible.is_set() and build_info and build_info.get("duplicates"):
            scale = bounds[3] / 720
            alert_size = overlay_px(bounds[3], 11.5, floor=11)
            prefix = "⚠ Duplicate aspect: " if english else "⚠ 威能重复冲突："
            alert_y = round(18 * scale)
            if world_legend_added:
                alert_y = round(bounds[3] * WORLD_MAP_HEADER_BOTTOM) + round(6 * scale)
            markers = list(markers) + [(
                round(18 * scale), alert_y, alert_size,
                ("conflict", prefix + ", ".join(build_info["duplicates"])),
            )]
        now = time.monotonic()
        testing = False
        if test_deadline:
            if test_window != current_window:
                test_window = current_window
                test_game = is_game_process(window_process(current_window)[0])
            test_bounds = client_bounds(current_window) if test_game else None
            if test_bounds and now < test_deadline:
                if not test_until:
                    test_until = now + 5
                    test_deadline = test_until
                    next_render_retry = 0
                bounds = test_bounds
                text = "D4Tools · Overlay test" if english else "D4Tools · 浮层测试"
                size = overlay_px(bounds[3], 18, floor=16)
                markers = [(24, round(bounds[3] * .3), size, ("diagnostic_test", text))]
                testing = True
            elif now >= test_deadline:
                if not test_until:
                    diagnostic_state["test"] = ("timeout", None)
                test_deadline = 0.0
        if (overlay.bounds != bounds or markers != poll.markers) and (not bounds or now >= next_render_retry):
            try:
                overlay.render(bounds, markers)
            except (OSError, RuntimeError) as exc:
                error = getattr(exc, "winerror", None)
                diagnostic_state["render"] = ("failed", error)
                diagnostic_state["errors"]["render"] = error if error is not None else type(exc).__name__
                if testing:
                    diagnostic_state["test"] = ("failed", error)
                logging.exception("Overlay render failed")
                next_render_retry = now + 1
            else:
                next_render_retry = 0.0
                poll.markers = markers
                if markers:
                    diagnostic_state["render"] = ("ok", None)
                if testing:
                    diagnostic_state["test"] = ("shown", None)
        if bounds or testing:
            poll_ms = POLL_INTERACTIVE_MS if key in {"skill_targets", "paragon_targets", "mercenary_targets", "warplan_targets", "world", "mini"} else POLL_ACTIVE_MS
        else:
            poll_ms = POLL_IDLE_MS
        root.after(poll_ms, poll)

    poll.markers = []
    poll.last_state_key = None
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
