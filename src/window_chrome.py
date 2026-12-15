"""Custom title bar so menus can sit on the same row as window buttons."""
from __future__ import annotations

import sys
import tkinter as tk
from tkinter import ttk

import ctypes as ct
from ctypes import wintypes as wt

SW_MINIMIZE = 6
GWL_EXSTYLE = -20
WS_EX_APPWINDOW = 0x00040000
WS_EX_TOOLWINDOW = 0x00000080
SPI_GETWORKAREA = 0x0030


class RECT(ct.Structure):
    _fields_ = (("left", wt.LONG), ("top", wt.LONG), ("right", wt.LONG), ("bottom", wt.LONG))


def _hwnd(root):
    root.update_idletasks()
    hwnd = ct.windll.user32.GetParent(root.winfo_id())
    return hwnd or root.winfo_id()


def _force_taskbar_button(root):
    if sys.platform != "win32":
        return
    try:
        hwnd = _hwnd(root)
        style = ct.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        style = (style | WS_EX_APPWINDOW) & ~WS_EX_TOOLWINDOW
        ct.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        root.withdraw()
        root.after(10, root.deiconify)
    except Exception:
        pass


def _work_area():
    area = RECT()
    if sys.platform == "win32" and ct.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ct.byref(area), 0):
        return area.left, area.top, area.right - area.left, area.bottom - area.top
    return 0, 0, 1280, 720


def install_custom_chrome(root, *, dpi_scale=1.0, on_close=None):
    """Replace the native title/menu strip with a single custom chrome row.

    Returns a dict with ``title_bar``, ``title_label``, ``file_btn``, ``help_btn``,
    ``content``, and helpers to refresh menu button labels.
    """
    on_close = on_close or root.destroy
    bg = "#f3f3f3"
    btn_font = ("Segoe UI", max(9, round(9 * dpi_scale)))
    root.overrideredirect(True)
    shell = tk.Frame(root, bg=bg, highlightthickness=1, highlightbackground="#d0d0d0")
    shell.pack(fill="both", expand=True)

    title_bar = tk.Frame(shell, bg=bg, height=round(32 * dpi_scale))
    title_bar.pack(fill="x", side="top")
    title_bar.pack_propagate(False)

    left = tk.Frame(title_bar, bg=bg)
    left.pack(side="left", fill="y")
    icon_holder = tk.Label(left, bg=bg, padx=round(6 * dpi_scale))
    icon_holder.pack(side="left")
    try:
        photo = getattr(root, "_icon_photo", None)
        if photo is not None:
            icon_holder.configure(image=photo)
    except tk.TclError:
        pass

    file_btn = tk.Menubutton(
        left, text="文件(F)", bg=bg, activebackground="#e5e5e5",
        relief="flat", bd=0, padx=8, pady=4, font=btn_font,
    )
    file_btn.pack(side="left", padx=(2, 0))
    help_btn = tk.Menubutton(
        left, text="帮助(H)", bg=bg, activebackground="#e5e5e5",
        relief="flat", bd=0, padx=8, pady=4, font=btn_font,
    )
    help_btn.pack(side="left")

    title_label = tk.Label(title_bar, text="", bg=bg, fg="#1f1f1f", font=btn_font, anchor="w")
    title_label.pack(side="left", fill="both", expand=True, padx=(8, 8))

    controls = tk.Frame(title_bar, bg=bg)
    controls.pack(side="right", fill="y")

    state = {"maximized": False, "restore": None, "drag": None}

    def paint_button(btn, hover_bg, hover_fg="#1f1f1f"):
        def enter(_e):
            btn.configure(bg=hover_bg, fg=hover_fg)
        def leave(_e):
            btn.configure(bg=bg, fg="#1f1f1f")
        btn.bind("<Enter>", enter)
        btn.bind("<Leave>", leave)

    min_btn = tk.Label(controls, text="—", width=4, bg=bg, font=btn_font, cursor="hand2")
    min_btn.pack(side="left", fill="y")
    max_btn = tk.Label(controls, text="□", width=4, bg=bg, font=btn_font, cursor="hand2")
    max_btn.pack(side="left", fill="y")
    close_btn = tk.Label(controls, text="✕", width=4, bg=bg, font=btn_font, cursor="hand2")
    close_btn.pack(side="left", fill="y")
    paint_button(min_btn, "#e5e5e5")
    paint_button(max_btn, "#e5e5e5")
    paint_button(close_btn, "#e81123", "#ffffff")

    def minimize(_event=None):
        if sys.platform == "win32":
            try:
                ct.windll.user32.ShowWindow(_hwnd(root), SW_MINIMIZE)
                return
            except Exception:
                pass
        root.iconify()

    def toggle_maximize(_event=None):
        if state["maximized"]:
            geom = state["restore"]
            state["maximized"] = False
            max_btn.configure(text="□")
            if geom:
                root.geometry(geom)
            return
        state["restore"] = root.geometry()
        x, y, w, h = _work_area()
        root.geometry(f"{w}x{h}+{x}+{y}")
        state["maximized"] = True
        max_btn.configure(text="❐")

    def start_drag(event):
        if state["maximized"]:
            return
        state["drag"] = (event.x_root - root.winfo_x(), event.y_root - root.winfo_y())

    def on_drag(event):
        if state["drag"] is None or state["maximized"]:
            return
        dx, dy = state["drag"]
        root.geometry(f"+{event.x_root - dx}+{event.y_root - dy}")

    def stop_drag(_event=None):
        state["drag"] = None

    for widget in (title_bar, title_label, icon_holder):
        widget.bind("<ButtonPress-1>", start_drag)
        widget.bind("<B1-Motion>", on_drag)
        widget.bind("<ButtonRelease-1>", stop_drag)
    title_label.bind("<Double-Button-1>", toggle_maximize)
    title_bar.bind("<Double-Button-1>", toggle_maximize)
    min_btn.bind("<Button-1>", minimize)
    max_btn.bind("<Button-1>", toggle_maximize)
    close_btn.bind("<Button-1>", lambda _e: on_close())

    content = ttk.Frame(shell)
    content.pack(fill="both", expand=True)

    file_menu = tk.Menu(file_btn, tearoff=0)
    help_menu = tk.Menu(help_btn, tearoff=0)
    file_btn.configure(menu=file_menu)
    help_btn.configure(menu=help_menu)

    root.after(50, lambda: _force_taskbar_button(root))

    return {
        "shell": shell,
        "title_bar": title_bar,
        "title_label": title_label,
        "file_btn": file_btn,
        "help_btn": help_btn,
        "file_menu": file_menu,
        "help_menu": help_menu,
        "content": content,
        "state": state,
    }
