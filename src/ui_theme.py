"""CustomTkinter look-and-feel for the D4Tools control window."""
from __future__ import annotations

import customtkinter as ctk

# Warm charcoal / parchment accents — closer to Diablo IV UI than default blue CTk.
COLORS = {
    "bg": "#16110e",
    "panel": "#221a14",
    "panel_alt": "#2a2119",
    "border": "#5c432d",
    "accent": "#c9a227",
    "accent_hover": "#dbb53a",
    "text": "#f3e6d0",
    "muted": "#b5a48f",
    "danger": "#e25b4c",
    "success": "#6fbf73",
    "entry": "#1a1410",
}


def apply_app_theme():
    """Enable dark CustomTkinter chrome with D4-leaning accent colors."""
    ctk.set_appearance_mode("Dark")
    ctk.set_default_color_theme("dark-blue")


def style_root(root):
    root.configure(fg_color=COLORS["bg"])


def section(parent, title=""):
    """Return (shell, body, title_label) as a titled card section."""
    shell = ctk.CTkFrame(parent, fg_color=COLORS["panel"], corner_radius=12, border_width=1, border_color=COLORS["border"])
    title_label = ctk.CTkLabel(
        shell,
        text=title,
        anchor="w",
        font=ctk.CTkFont(size=14, weight="bold"),
        text_color=COLORS["accent"],
    )
    title_label.pack(fill="x", padx=14, pady=(12, 4))
    body = ctk.CTkFrame(shell, fg_color="transparent")
    body.pack(fill="both", expand=True, padx=10, pady=(0, 12))
    return shell, body, title_label


def set_enabled(widget, enabled):
    """Enable/disable CTk or ttk widgets with a single call."""
    state = "normal" if enabled else "disabled"
    try:
        widget.configure(state=state)
    except Exception:
        try:
            widget.state(["!disabled"] if enabled else ["disabled"])
        except Exception:
            pass


def text_width(text, *, min_width=88, pad=32, cjk=13, latin=8):
    """Estimate a CTk control width that fits `text` without clipping."""
    units = sum(cjk if ord(ch) > 127 else latin for ch in str(text or ""))
    return max(min_width, units + pad)


def fit_widget(widget, text, *, min_width=88, pad=32):
    """Resize a CTk button/checkbox so its label is fully visible."""
    # Checkboxes include the box + gap before the label, so they need extra pad.
    if "CheckBox" in type(widget).__name__:
        pad = max(pad, 56)
        min_width = max(min_width, 140)
    try:
        widget.configure(width=text_width(text, min_width=min_width, pad=pad))
    except Exception:
        pass


class IndexedCombo:
    """CTkComboBox wrapper that preserves ttk-style current()/set-by-index helpers."""

    def __init__(self, widget, on_change=None):
        self.widget = widget
        self._values = list(widget.cget("values") or ())
        self._on_change = on_change
        if on_change is not None:
            widget.configure(command=self._emit)

    def _emit(self, _choice=None):
        if self._on_change is not None:
            self._on_change()

    def configure(self, **kwargs):
        if "values" in kwargs:
            self._values = list(kwargs["values"] or ())
            kwargs["values"] = self._values
        self.widget.configure(**kwargs)

    def cget(self, key):
        if key == "values":
            return tuple(self._values)
        return self.widget.cget(key)

    def get(self):
        return self.widget.get()

    def set(self, value):
        self.widget.set(value if value is not None else "")

    def current(self, index=None):
        if index is None:
            value = self.widget.get()
            try:
                return self._values.index(value)
            except ValueError:
                return -1
        if 0 <= index < len(self._values):
            self.widget.set(self._values[index])
        return index

    def bind(self, sequence, callback, add=None):
        # Prefer command callback for selection; still allow Enter/Leave tips etc.
        if sequence == "<<ComboboxSelected>>":
            previous = self._on_change

            def chained(_choice=None, _prev=previous, _cb=callback):
                if _prev is not None:
                    _prev()
                _cb(None)

            self._on_change = lambda: chained()
            self.widget.configure(command=chained)
            return
        return self.widget.bind(sequence, callback, add=add)

    def winfo_rootx(self):
        return self.widget.winfo_rootx()

    def winfo_rooty(self):
        return self.widget.winfo_rooty()

    def winfo_height(self):
        return self.widget.winfo_height()

    def winfo_screenwidth(self):
        return self.widget.winfo_screenwidth()

    def winfo_screenheight(self):
        return self.widget.winfo_screenheight()

    def winfo_fpixels(self, spec):
        return self.widget.winfo_fpixels(spec)

    def after(self, ms, func=None):
        return self.widget.after(ms, func)

    def after_cancel(self, ident):
        return self.widget.after_cancel(ident)
