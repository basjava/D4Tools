"""Hover cards and a height-capped detail bar for planner skill trees."""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont, ttk

DETAIL_BG = "#f7f4ea"
DETAIL_FG = "#202020"
DETAIL_MAX_LINES = 4
DETAIL_PAD_X = 4
DETAIL_PAD_Y = 3
DETAIL_MIN_CHARS = 20
TIP_BG = "#fff8dc"
TIP_FG = "#202020"
TIP_BORDER = 1
TIP_PAD_X = 8
TIP_PAD_Y = 5
TIP_DELAY_MS = 120
TIP_OFFSET_X = 14
TIP_OFFSET_Y = 16
TIP_SCREEN_PAD = 8
TIP_WRAP = 320
TIP_MIN_WRAP = 180
WHEEL_STEP = 1


def hit_canvas_node(hits, x, y):
    """Return the node id under canvas coordinates, or ``None``."""
    for node_id, nx, ny, radius in hits or ():
        if (x - nx) ** 2 + (y - ny) ** 2 <= radius ** 2:
            return node_id
    return None


class CappedDetailPane:
    """Bottom skill text with a fixed height so the tree above does not shift."""

    def __init__(self, parent, *, wraplength, background=DETAIL_BG):
        self.wraplength = max(int(wraplength), TIP_MIN_WRAP)
        self.host = tk.Frame(parent, background=background)
        self.text = tk.Text(
            self.host,
            wrap="word",
            height=DETAIL_MAX_LINES,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            padx=DETAIL_PAD_X,
            pady=DETAIL_PAD_Y,
            background=background,
            foreground=DETAIL_FG,
            cursor="arrow",
        )
        self.scroll = ttk.Scrollbar(self.host, command=self.text.yview)
        self.text.configure(yscrollcommand=self.scroll.set, state="disabled")
        self.text.grid(row=0, column=0, sticky="nsew")
        self.scroll.grid(row=0, column=1, sticky="ns")
        self.host.columnconfigure(0, weight=1)
        self.host.rowconfigure(0, weight=1)
        self.text.bind("<MouseWheel>", self._on_wheel)
        self.text.bind("<Button-4>", self._on_wheel)
        self.text.bind("<Button-5>", self._on_wheel)
        self._fit_width()

    def grid(self, **kwargs):
        self.host.grid(**kwargs)

    def set(self, value):
        body = str(value or "")
        self._fit_width()
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        if body:
            self.text.insert("1.0", body)
        self.text.configure(state="disabled", height=DETAIL_MAX_LINES)
        self.text.yview_moveto(0)

    def _on_wheel(self, event):
        if getattr(event, "num", None) == 4 or getattr(event, "delta", 0) > 0:
            step = -WHEEL_STEP
        else:
            step = WHEEL_STEP
        self.text.yview_scroll(step, "units")
        return "break"

    def _fit_width(self):
        face = tkfont.nametofont(self.text.cget("font") or "TkDefaultFont")
        char_w = max(face.measure("测"), face.measure("0"), 1)
        chars = max(self.wraplength // char_w, DETAIL_MIN_CHARS)
        self.text.configure(width=chars)


class CanvasNodeTip:
    """Show a floating skill card while the pointer stays on a canvas node."""

    def __init__(self, canvas, hits_getter, text_getter, *, wraplength=TIP_WRAP):
        self.canvas = canvas
        self.hits_getter = hits_getter
        self.text_getter = text_getter
        self.wraplength = wraplength
        self._popup = None
        self._timer = None
        self._node_id = None
        canvas.bind("<Motion>", self._on_motion, add="+")
        canvas.bind("<Leave>", self.hide, add="+")
        canvas.bind("<ButtonPress>", self.hide, add="+")
        canvas.bind("<Unmap>", self.hide, add="+")

    def hide(self, _event=None):
        if self._timer is not None:
            self.canvas.after_cancel(self._timer)
            self._timer = None
        if self._popup is not None:
            self._popup.destroy()
            self._popup = None
        self._node_id = None

    def _on_motion(self, event):
        node_id = hit_canvas_node(self.hits_getter(), event.x, event.y)
        if node_id is None:
            self.hide()
            return
        if node_id == self._node_id and (self._popup is not None or self._timer is not None):
            return
        self.hide()
        self._node_id = node_id
        self._timer = self.canvas.after(
            TIP_DELAY_MS,
            lambda nid=node_id, xr=event.x_root, yr=event.y_root: self._show(nid, xr, yr),
        )

    def _show(self, node_id, x_root, y_root):
        self._timer = None
        if node_id != self._node_id:
            return
        value = self.text_getter(node_id)
        if not value or not str(value).strip():
            self.hide()
            return
        popup = tk.Toplevel(self.canvas)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        wrap = min(max(int(self.wraplength), TIP_MIN_WRAP), TIP_WRAP)
        tk.Label(
            popup,
            text=str(value),
            justify="left",
            padx=TIP_PAD_X,
            pady=TIP_PAD_Y,
            relief="solid",
            borderwidth=TIP_BORDER,
            wraplength=wrap,
            background=TIP_BG,
            foreground=TIP_FG,
        ).pack()
        popup.update_idletasks()
        self._place(popup, x_root, y_root)
        popup.deiconify()
        self._popup = popup

    def _place(self, popup, x_root, y_root):
        width, height = popup.winfo_reqwidth(), popup.winfo_reqheight()
        screen_w = self.canvas.winfo_screenwidth()
        screen_h = self.canvas.winfo_screenheight()
        x = x_root + TIP_OFFSET_X
        y = y_root + TIP_OFFSET_Y
        if x + width > screen_w - TIP_SCREEN_PAD:
            x = x_root - width - TIP_OFFSET_X
        if y + height > screen_h - TIP_SCREEN_PAD:
            y = y_root - height - TIP_OFFSET_Y
        popup.geometry(f"+{max(TIP_SCREEN_PAD, x)}+{max(TIP_SCREEN_PAD, y)}")
