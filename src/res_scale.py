"""Scale overlay chrome from a 720p baseline across ~1K / 2K / 4K game clients."""


def overlay_px(height, base, *, floor=None, ceil=None):
    """Return a pixel size grown with client height.

    ``base`` is the intended size at 720p. Floors keep HUD readable on small
    windows; ceilings track about 4K (2160p ≈ 3×) with a little headroom so
    markers and labels do not freeze at 1440p caps.
    """
    scale = max(0.75, float(height) / 720.0)
    lo = int(base if floor is None else floor)
    hi = int(round(base * 3.4) if ceil is None else ceil)
    return max(lo, min(hi, round(base * scale)))


def ui_dpi_scale(root):
    """Tk pixels per 96-DPI CSS pixel for control-window layout."""
    return max(1.0, float(root.winfo_fpixels("1i")) / 96.0)
