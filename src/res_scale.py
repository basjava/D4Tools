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


def control_scale(width, height, dpi_scale):
    """Keep both panes and the title bar reachable on high-DPI laptop displays."""
    return max(1., min(dpi_scale, width / 960, height / 630))


def game_viewport(frame, bounds):
    """Return the active pixels and their physical desktop rectangle.

    Only trim paired black bars with a visible edge at a known game aspect.
    Never scale capture coordinates by the desktop text scaling factor.
    """
    left, top, width, height = bounds
    if height * 16 > width * 9:
        pad = round((height - width * 9 / 16) / 2)
        if pad >= 3:
            rows = frame[:, ::16, :3]
            if (rows[:pad-1:3].max() <= 5 and rows[-pad+1::3].max() <= 5
                    and rows[pad:pad+8].max() > 5 and rows[-pad-8:-pad].max() > 5):
                return frame[pad:-pad], (left, top + pad, width, height - 2 * pad)
    elif width > height * 1.8:
        columns = frame[::16, :, :3]
        if columns[:, :3].max() <= 5 and columns[:, -3:].max() <= 5:
            for aspect in (3., 43/18, 64/27, 7/3, 16/9):
                pad = round((width - height * aspect) / 2)
                if (pad >= 4 and columns[:, :pad-1:3].max() <= 5 and columns[:, -pad+1::3].max() <= 5
                        and columns[:, pad:pad+8].max() > 5 and columns[:, -pad-8:-pad].max() > 5):
                    return frame[:, pad:-pad], (left + pad, top, width - 2 * pad, height)
    return frame, bounds
