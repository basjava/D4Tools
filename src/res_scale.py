"""Scale overlay chrome from a 720p baseline across ~1K / 2K / 4K game clients."""
import numpy as np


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


_LETTERBOX_ASPECTS = (16 / 10, 16 / 9)
_PILLARBOX_ASPECTS = (3.0, 43 / 18, 64 / 27, 7 / 3, 16 / 9, 16 / 10)
_BAR_DARK_MAX = 6


def _trim_vertical_bars(frame, bounds):
    left, top, width, height = bounds
    if height < 120 or width < 120:
        return frame, bounds
    # Skip outer edges so Windows 11 rounded corners or 1px window borders never poison dark-bar checks.
    mx = min(max(16, width // 64), max(0, width // 8))
    span_x = width - 2 * mx
    step_x = max(1, span_x // 64)
    interior = frame[:, mx:width - mx:step_x, :3]
    if interior.size == 0:
        return frame, bounds
    row_max = interior.max(axis=(1, 2))
    lit = np.flatnonzero(row_max > _BAR_DARK_MAX)
    if not lit.size:
        return frame, bounds
    top_bar = int(lit[0])
    bot_end = int(lit[-1]) + 1
    bot_bar = height - bot_end
    content_h = bot_end - top_bar

    if top_bar >= 3 and bot_bar >= 3 and content_h >= 240:
        aspect = width / content_h
        max_asym = max(10, height // 10)
        if (abs(top_bar - bot_bar) <= max_asym
                and any(abs(aspect - target) <= 0.05 for target in _LETTERBOX_ASPECTS)
                and row_max[top_bar:min(bot_end, top_bar + 8)].max() > _BAR_DARK_MAX
                and row_max[max(top_bar, bot_end - 8):bot_end].max() > _BAR_DARK_MAX):
            return frame[top_bar:bot_end], (left, top + top_bar, width, content_h)

    # Trim an asymmetric top-only black band (e.g. windowed D4 title/frame offset on high-DPI displays).
    if bot_bar < 3 and 4 <= top_bar <= height // 8:
        if row_max[top_bar:min(height, top_bar + 8)].max() > _BAR_DARK_MAX:
            return frame[top_bar:], (left, top + top_bar, width, height - top_bar)
    return frame, bounds


def _trim_horizontal_bars(frame, bounds):
    left, top, width, height = bounds
    if height < 120 or width <= height * 1.8:
        return frame, bounds
    my = min(max(16, height // 64), max(0, height // 8))
    span_y = height - 2 * my
    step_y = max(1, span_y // 64)
    interior = frame[my:height - my:step_y, :, :3]
    if interior.size == 0:
        return frame, bounds
    col_max = interior.max(axis=(0, 2))
    lit = np.flatnonzero(col_max > _BAR_DARK_MAX)
    if not lit.size:
        return frame, bounds
    left_bar = int(lit[0])
    right_end = int(lit[-1]) + 1
    right_bar = width - right_end
    content_w = right_end - left_bar
    if left_bar >= 4 and right_bar >= 4 and content_w >= 320:
        aspect = content_w / height
        max_asym = max(10, width // 10)
        if (abs(left_bar - right_bar) <= max_asym
                and any(abs(aspect - target) <= 0.06 for target in _PILLARBOX_ASPECTS)
                and col_max[left_bar:min(right_end, left_bar + 8)].max() > _BAR_DARK_MAX
                and col_max[max(left_bar, right_end - 8):right_end].max() > _BAR_DARK_MAX):
            return frame[:, left_bar:right_end], (left + left_bar, top, content_w, height)
    return frame, bounds


def game_viewport(frame, bounds):
    """Return the active pixels and their physical desktop rectangle.

    Trims Diablo IV letterbox (16:10 or 16:9), ultrawide pillarbox, and
    windowed high-DPI top offsets while ignoring rounded window corners.
    Never scale capture coordinates by the desktop text scaling factor.
    """
    view, rect = _trim_vertical_bars(frame, bounds)
    return _trim_horizontal_bars(view, rect)
