"""Unified MaaFramework-powered UI anchor and window layout engine for D4Tools.

Replaces static per-module coordinate guesswork with a single real-time
``UiLayout`` anchored via MaaFramework's C++ recognition engine
(``ColorMatch`` / ``TemplateMatch`` / ``FeatureMatch``) and ``MaaToolkit``
window discovery, with seamless fallback to height-anchored priors when an
anchor is temporarily occluded (e.g. loading screens or tooltips).
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import json
import logging
from pathlib import Path
import sys
import time

import cv2
import numpy as np

from helltides_data import CACHE

try:
    import maa
    from maa.controller import CustomController
    from maa.pipeline import JColorMatch, JFeatureMatch, JRecognitionType, JTemplateMatch
    from maa.resource import Resource
    from maa.tasker import Tasker
    from maa.toolkit import Toolkit
    MAA_AVAILABLE = True
    MAA_VERSION = str(getattr(maa, "__version__", "") or "6.x")
except Exception as _maa_exc:  # pragma: no cover - optional runtime guard
    MAA_AVAILABLE = False
    MAA_VERSION = ""
    CustomController = object
    JColorMatch = JFeatureMatch = JRecognitionType = JTemplateMatch = None
    Resource = Tasker = Toolkit = None
    _MAA_IMPORT_ERROR = str(_maa_exc)
else:
    _MAA_IMPORT_ERROR = ""

ANCHOR_REFRESH_SECONDS = 0.30
ANCHOR_HOLD_SECONDS = 1.60
SMOOTH_ALPHA = 0.45
DEADBAND_PX = 2


@dataclass(frozen=True)
class AnchorBox:
    """Pixel bounding box ``[x0, y0, x1, y1]`` in viewport coordinates."""

    x0: int
    y0: int
    x1: int
    y1: int
    confidence: float = 0.0
    source: str = "prior"

    @property
    def width(self) -> int:
        return max(0, self.x1 - self.x0)

    @property
    def height(self) -> int:
        return max(0, self.y1 - self.y0)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) * 0.5

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) * 0.5

    def shifted(self, dx: int, dy: int, max_w: int, max_h: int, *, confidence: float | None = None, source: str | None = None) -> "AnchorBox":
        nx0 = max(0, min(max_w - 1, self.x0 + dx))
        ny0 = max(0, min(max_h - 1, self.y0 + dy))
        nx1 = max(nx0 + 1, min(max_w, self.x1 + dx))
        ny1 = max(ny0 + 1, min(max_h, self.y1 + dy))
        return AnchorBox(
            nx0, ny0, nx1, ny1,
            confidence=self.confidence if confidence is None else confidence,
            source=self.source if source is None else source,
        )

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x0, self.y0, self.x1, self.y1)


@dataclass(frozen=True)
class UiLayout:
    """Real-time anchored UI geometry for the active Diablo IV viewport."""

    viewport: tuple[int, int, int, int]
    ui_scale: float
    minimap: AnchorBox
    hud_bar: AnchorBox
    hud_orb_life: AnchorBox
    hud_orb_resource: AnchorBox
    right_sidebar: AnchorBox
    bag_grid: AnchorBox
    stash_grid: AnchorBox
    sidebar_offset: tuple[int, int] = (0, 0)
    close_btn: AnchorBox | None = None
    ability_mode: str = ""
    ability_canvas: AnchorBox | None = None
    anchored_by: str = "prior"
    active_anchors: tuple[str, ...] = ()

    @property
    def width(self) -> int:
        return self.viewport[2]

    @property
    def height(self) -> int:
        return self.viewport[3]


def prior_layout(bounds: tuple[int, int, int, int]) -> UiLayout:
    """Build the baseline height-anchored Diablo IV layout for *bounds*."""
    left, top, width, height = (int(bounds[0]), int(bounds[1]), max(1, int(bounds[2])), max(1, int(bounds[3])))
    scale = height / 720.0

    # Minimap (top-right anchor)
    mm = AnchorBox(
        max(0, width - round(0.292 * height)),
        round(0.044 * height),
        max(1, width - round(0.020 * height)),
        round(0.242 * height),
    )

    # Bottom HUD bar (586x124 at 720p baseline, centered by default)
    origin = width * 0.5 - 640.0 * scale
    hud_l = max(0, round(origin + 347.0 * scale))
    hud_r = min(width, round(origin + 933.0 * scale))
    hud_t = max(0, round(height - 124.0 * scale))
    hud_bar = AnchorBox(hud_l, hud_t, max(hud_l + 1, hud_r), height)
    life_orb = AnchorBox(
        max(0, round(hud_l + 48.0 * scale)),
        max(0, round(hud_t + 24.0 * scale)),
        min(width, round(hud_l + 112.0 * scale)),
        min(height, round(hud_t + 108.0 * scale)),
    )
    res_orb = AnchorBox(
        max(0, round(hud_l + 474.0 * scale)),
        max(0, round(hud_t + 24.0 * scale)),
        min(width, round(hud_l + 538.0 * scale)),
        min(height, round(hud_t + 108.0 * scale)),
    )

    # Right sidebar & grids
    sidebar = AnchorBox(max(0, width - round(0.625 * height)), 0, width, height)
    bag = AnchorBox(
        max(0, width - round(0.604 * height)),
        round(0.669 * height),
        max(1, width - round(0.042 * height)),
        round(0.894 * height),
    )
    stash = AnchorBox(
        round(0.042 * height),
        round(0.250 * height),
        round(0.608 * height),
        round(0.699 * height),
    )

    return UiLayout(
        viewport=(left, top, width, height),
        ui_scale=scale,
        minimap=mm,
        hud_bar=hud_bar,
        hud_orb_life=life_orb,
        hud_orb_resource=res_orb,
        right_sidebar=sidebar,
        bag_grid=bag,
        stash_grid=stash,
        sidebar_offset=(0, 0),
        close_btn=None,
        anchored_by="prior",
        active_anchors=(),
    )


def _asset_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent)) / "assets"


def _load_pipeline_spec() -> dict:
    path = _asset_root() / "maa-pipeline.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def find_diablo_windows() -> list[tuple[int, str, str]]:
    """Query desktop windows via MaaFramework Toolkit matching Diablo IV."""
    if not MAA_AVAILABLE or Toolkit is None:
        return []
    try:
        windows = Toolkit.find_desktop_windows()
    except Exception:
        return []
    matched = []
    for win in windows:
        title = str(getattr(win, "window_name", "") or "")
        cls = str(getattr(win, "class_name", "") or "")
        if "diablo" in title.casefold() or "diablo" in cls.casefold():
            hwnd = getattr(win, "hwnd", 0)
            if hasattr(hwnd, "value"):
                hwnd = int(hwnd.value or 0)
            else:
                hwnd = int(hwnd or 0)
            if hwnd:
                matched.append((hwnd, cls, title))
    return matched


if MAA_AVAILABLE:
    class _FrameFeedController(CustomController):
        """Lightweight in-memory controller used to bind a MaaFramework Tasker."""

        def __init__(self):
            super().__init__()
            self._frame = np.zeros((16, 16, 3), dtype=np.uint8)

        def connect(self) -> bool:
            return True

        def request_uuid(self) -> str:
            return "d4tools-ui-anchor"

        def screencap(self) -> np.ndarray:
            return self._frame
else:  # pragma: no cover
    class _FrameFeedController:
        pass


def _smooth_int(
    prev: int | None,
    cur: int,
    alpha: float = SMOOTH_ALPHA,
    deadband: int = DEADBAND_PX,
    snap_px: int = 24,
) -> int:
    if prev is None:
        return int(cur)
    delta = abs(cur - prev)
    if delta <= deadband:
        return prev
    if snap_px > 0 and delta >= snap_px:
        return int(cur)
    return round(prev * (1.0 - alpha) + cur * alpha)


def _anchor_patch_fp(frame: np.ndarray, box: AnchorBox) -> np.ndarray | None:
    """Capture a tiny 12x12 BGR fingerprint of an anchored UI widget for <0.02ms live checks."""
    h, w = frame.shape[:2]
    x0 = max(0, min(w - 1, int(box.x0)))
    y0 = max(0, min(h - 1, int(box.y0)))
    x1 = max(x0 + 1, min(w, int(box.x1)))
    y1 = max(y0 + 1, min(h, int(box.y1)))
    patch = frame[y0:y1, x0:x1, :3]
    if patch.size == 0 or patch.shape[0] < 4 or patch.shape[1] < 4:
        return None
    return cv2.resize(patch, (12, 12), interpolation=cv2.INTER_AREA).astype(np.int16)


def _patch_still_present(frame: np.ndarray, box: AnchorBox, ref_fp: np.ndarray | None) -> bool:
    """Fast per-frame check verifying whether an anchored UI icon is still on screen."""
    if ref_fp is None:
        return True
    cur_fp = _anchor_patch_fp(frame, box)
    if cur_fp is None or cur_fp.shape != ref_fp.shape:
        return False
    mad = float(np.abs(cur_fp - ref_fp).mean())
    if mad <= 12.0:
        return True
    # Allow hover highlight brightening/dimming of the exact same icon shape,
    # while immediately rejecting replacement by minimap or world terrain.
    if mad <= 28.0:
        a = cur_fp.astype(np.float32).ravel()
        b = ref_fp.astype(np.float32).ravel()
        a -= a.mean()
        b -= b.mean()
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denom > 1e-3 and float(np.dot(a, b)) / denom >= 0.78:
            return True
    return False


def _is_right_sidebar_open(frame: np.ndarray) -> bool:
    from hud_readout import right_sidebar_open
    return right_sidebar_open(frame)


def _smooth_box(prev: AnchorBox | None, cur: AnchorBox) -> AnchorBox:
    if prev is None:
        return cur
    return AnchorBox(
        _smooth_int(prev.x0, cur.x0),
        _smooth_int(prev.y0, cur.y0),
        _smooth_int(prev.x1, cur.x1),
        _smooth_int(prev.y1, cur.y1),
        confidence=cur.confidence,
        source=cur.source,
    )


class UiAnchorEngine:
    """Real-time MaaFramework UI anchor recognizer and layout stabilizer."""

    def __init__(self, *, refresh_seconds: float = ANCHOR_REFRESH_SECONDS, enable_maa: bool = True):
        self._refresh_seconds = max(0.05, float(refresh_seconds))
        self._pipeline_spec = _load_pipeline_spec()
        self._resource = None
        self._controller = None
        self._tasker = None
        self._templates: set[str] = set()
        self._master_templates: dict[str, tuple[np.ndarray, int | None]] = {}
        self._scaled_for_height: int | None = None
        self._init_error = ""
        self._maa_ready = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ui-anchor")
        self._pending = None
        self._generation = 0

        # Cached temporal state
        self._last_viewport: tuple[int, int, int, int] | None = None
        self._last_probe_at = float("-inf")
        self._layout: UiLayout | None = None
        self._hud_anchor: tuple[float, int, int, str] | None = None          # (ts, hud_left, hud_top, source)
        self._sidebar_anchor: tuple[float, int, int, AnchorBox] | None = None  # (ts, dx, dy, close_box)
        self._sidebar_fp: np.ndarray | None = None
        self._bag_anchor: tuple[float, AnchorBox] | None = None              # (ts, bag_box)
        self._bag_top_anchor: tuple[float, int] | None = None                # (ts, bag_y0)
        self._stash_anchor: tuple[float, AnchorBox] | None = None            # (ts, stash_box)
        self._minimap_anchor: tuple[float, AnchorBox] | None = None          # (ts, mm_box)
        self._ability_anchor: tuple[float, str, AnchorBox, AnchorBox] | None = None  # (ts, mode, canvas, btn)
        self._ability_fp: np.ndarray | None = None

        if enable_maa and MAA_AVAILABLE:
            self._init_maa()
        elif enable_maa and not MAA_AVAILABLE:
            self._init_error = _MAA_IMPORT_ERROR or "maafw unavailable"

    def _init_maa(self):
        try:
            # Keep MaaFramework quiet — no disk debug dumps or console spam.
            Tasker.set_debug_mode(False)
            Tasker.set_save_draw(False)
            Tasker.set_save_on_error(False)
            Tasker.set_stdout_level(0)

            ctrl = _FrameFeedController()
            if not ctrl.post_connection().wait().succeeded:
                raise RuntimeError("MaaFramework controller connection failed")

            res = Resource()
            res.use_cpu()
            if self._pipeline_spec:
                res.override_pipeline(self._pipeline_spec)
            self._load_templates(res)

            tasker = Tasker()
            if not tasker.bind(res, ctrl) or not tasker.inited:
                raise RuntimeError("MaaFramework Tasker bind failed")

            self._controller = ctrl
            self._resource = res
            self._tasker = tasker
            self._maa_ready = True
            logging.info("MaaFramework UI anchor engine initialized (templates=%d)", len(self._templates))
        except Exception as exc:
            self._init_error = str(exc)
            self._maa_ready = False
            logging.warning("MaaFramework init failed, falling back to geometric priors: %s", exc)

    def _load_templates(self, res):
        dirs = (_asset_root() / "ui-anchors", CACHE / "ui-anchors")
        for folder in dirs:
            if not folder.is_dir():
                continue
            meta: dict = {}
            meta_path = folder / "meta.json"
            if meta_path.is_file():
                try:
                    loaded_meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    if isinstance(loaded_meta, dict):
                        meta = loaded_meta
                except (OSError, ValueError):
                    meta = {}
            for img_path in sorted(folder.glob("*.png")):
                img = cv2.imread(str(img_path), cv2.IMREAD_COLOR)
                if img is not None and img.size > 0:
                    entry = meta.get(img_path.name) if isinstance(meta.get(img_path.name), dict) else {}
                    ref_h = entry.get("ref_height")
                    ref_height = int(ref_h) if isinstance(ref_h, (int, float)) and ref_h > 0 else None
                    self._master_templates[img_path.name] = (np.ascontiguousarray(img), ref_height)
                    res.override_image(img_path.name, img)
                    self._templates.add(img_path.name)

    def _sync_scaled_templates(self, height: int):
        """Scale height-calibrated master templates to *height* and push into MaaFramework Resource."""
        if not self._maa_ready or self._resource is None or self._scaled_for_height == height:
            return
        for name, (master, ref_height) in self._master_templates.items():
            if ref_height is None or ref_height == height:
                img = master
            else:
                ratio = height / float(ref_height)
                tw = max(4, round(master.shape[1] * ratio))
                th = max(4, round(master.shape[0] * ratio))
                interp = cv2.INTER_AREA if ratio < 1.0 else cv2.INTER_LINEAR
                img = np.ascontiguousarray(cv2.resize(master, (tw, th), interpolation=interp))
            self._resource.override_image(name, img)
        self._scaled_for_height = height

    def register_template(self, name: str, bgr_image: np.ndarray, *, ref_height: int | None = None) -> bool:
        """Dynamically register an in-memory anchor template into MaaFramework Resource."""
        if not self._maa_ready or self._resource is None:
            return False
        if bgr_image is None or bgr_image.ndim != 3 or bgr_image.shape[2] != 3:
            return False
        arr = np.ascontiguousarray(bgr_image)
        self._master_templates[name] = (arr, int(ref_height) if ref_height else None)
        self._scaled_for_height = None
        ok = bool(self._resource.override_image(name, arr))
        if ok:
            self._templates.add(name)
        return ok

    @property
    def available(self) -> bool:
        return self._maa_ready

    @property
    def backend_name(self) -> str:
        return "maafw" if self._maa_ready else "prior"

    @property
    def init_error(self) -> str:
        return self._init_error

    @property
    def layout(self) -> UiLayout | None:
        return self._layout

    def reset(self):
        self._generation += 1
        if self._pending is not None and self._pending.cancel():
            self._pending = None
        self._last_viewport = None
        self._last_probe_at = float("-inf")
        self._layout = None
        self._hud_anchor = None
        self._sidebar_anchor = None
        self._sidebar_fp = None
        self._bag_anchor = None
        self._bag_top_anchor = None
        self._stash_anchor = None
        self._minimap_anchor = None
        self._ability_anchor = None
        self._ability_fp = None

    def _clear_sidebar_anchors(self, *, clear_stash: bool = True):
        self._sidebar_anchor = None
        self._sidebar_fp = None
        self._bag_anchor = None
        self._bag_top_anchor = None
        if clear_stash:
            self._stash_anchor = None
        if self._ability_anchor is not None and self._ability_anchor[1] == "sidebar":
            self._ability_anchor = None
            self._ability_fp = None

    def close(self):
        self._generation += 1
        pending = self._pending
        self._pending = None
        if pending is not None:
            pending.cancel()
            try:
                pending.result(timeout=1.0)
            except Exception:
                pass
        self._executor.shutdown(wait=True, cancel_futures=True)
        self.reset()
        self._tasker = None
        self._resource = None
        self._controller = None
        self._maa_ready = False

    def _run_color_match(self, bgr: np.ndarray, roi: tuple[int, int, int, int], lower, upper, count: int) -> AnchorBox | None:
        if not self._maa_ready or self._tasker is None:
            return None
        rx, ry, rw, rh = (int(roi[0]), int(roi[1]), int(roi[2]), int(roi[3]))
        h, w = bgr.shape[:2]
        rx = max(0, min(w - 1, rx))
        ry = max(0, min(h - 1, ry))
        rw = max(1, min(w - rx, rw))
        rh = max(1, min(h - ry, rh))
        param = JColorMatch(
            lower=lower,
            upper=upper,
            roi=(rx, ry, rw, rh),
            count=max(1, int(count)),
            method=4,  # cv2.COLOR_BGR2RGB -> lower/upper in RGB order
            order_by="Area",
            connected=True,
        )
        job = self._tasker.post_recognition(JRecognitionType.ColorMatch, param, bgr).wait()
        detail = job.get()
        if not detail or not detail.nodes:
            return None
        reco = detail.nodes[0].recognition
        if not reco or not reco.hit or reco.box is None:
            return None
        b = reco.box
        return AnchorBox(int(b.x), int(b.y), int(b.x + b.w), int(b.y + b.h), confidence=1.0, source="maafw_color")

    def _run_template_match(self, bgr: np.ndarray, template_name: str, roi: tuple[int, int, int, int], threshold: float = 0.78) -> AnchorBox | None:
        if not self._maa_ready or self._tasker is None or template_name not in self._templates:
            return None
        rx, ry, rw, rh = (int(roi[0]), int(roi[1]), int(roi[2]), int(roi[3]))
        h, w = bgr.shape[:2]
        rx = max(0, min(w - 1, rx))
        ry = max(0, min(h - 1, ry))
        rw = max(1, min(w - rx, rw))
        rh = max(1, min(h - ry, rh))
        param = JTemplateMatch(
            template=[template_name],
            roi=(rx, ry, rw, rh),
            threshold=[float(threshold)],
            order_by="Score",
        )
        job = self._tasker.post_recognition(JRecognitionType.TemplateMatch, param, bgr).wait()
        detail = job.get()
        if not detail or not detail.nodes:
            return None
        reco = detail.nodes[0].recognition
        if not reco or not reco.hit or reco.box is None:
            return None
        score = float(getattr(reco.best_result, "score", 1.0) or 1.0)
        b = reco.box
        return AnchorBox(int(b.x), int(b.y), int(b.x + b.w), int(b.y + b.h), confidence=score, source="maafw_template")

    def _probe_hud(self, bgr: np.ndarray, width: int, height: int, scale: float) -> tuple[int, int, str] | None:
        """Locate bottom HUD via MaaFramework TemplateMatch (gargoyle ornament) with ColorMatch orb fallback."""
        # 1. Primary: multi-scale TemplateMatch on the opaque left HUD dragon gargoyle ornament.
        # Works for centered HUD, left-aligned HUD, ultrawide/custom windows, dark Helltide rain, AND Stash.
        if "hud_gargoyle.png" in self._templates:
            roi_y = max(0, round(height - 0.16 * height))
            roi_h = max(16, height - roi_y)
            spec = self._pipeline_spec.get("D4_HudGargoyleTemplate") or {}
            thr = float((spec.get("threshold") or [0.68])[0])
            hit = None
            # Fast-path: when already locked, probe a tight neighborhood first (~2 ms) before full-width scan.
            if self._hud_anchor is not None:
                est_x0 = round(self._hud_anchor[1] + 106.2 * scale)
                pad = max(40, round(64.0 * scale))
                local_x = max(0, est_x0 - pad)
                local_w = min(width - local_x, round(60.0 * scale) + pad * 2)
                if local_w >= 24:
                    hit = self._run_template_match(bgr, "hud_gargoyle.png", (local_x, roi_y, local_w, roi_h), threshold=thr)
            if hit is None:
                roi_w = max(32, round(width * 0.70))
                hit = self._run_template_match(bgr, "hud_gargoyle.png", (0, roi_y, roi_w, roi_h), threshold=thr)
            if hit is not None:
                hud_left = round(hit.x0 - 106.2 * scale)
                hud_right = hud_left + round(586.0 * scale)
                if -round(14 * scale) <= hud_left and hud_right <= width + round(14 * scale):
                    hud_left = max(0, min(width - round(586.0 * scale), hud_left))
                    hud_top = max(0, round(height - 124.0 * scale))
                    return hud_left, hud_top, "maafw_template"

        # 2. Fallback: ColorMatch on crimson health orb across centered or left-aligned HUD.
        roi_y = max(0, round(height - 130.0 * scale))
        roi_h = max(16, height - roi_y)
        roi_w = max(32, round(width * 0.65))
        spec = self._pipeline_spec.get("D4_HudHealthOrb") or {}
        lower = spec.get("lower") or [[115, 5, 5]]
        upper = spec.get("upper") or [[255, 65, 65]]
        min_area = max(35, round(180.0 * scale * scale))
        box = self._run_color_match(bgr, (0, roi_y, roi_w, roi_h), lower, upper, min_area)
        if box is None:
            return None

        # Reject wide banners or tiny red particles; health orb is compact and roughly circular.
        min_dim = max(10.0, 20.0 * scale)
        max_dim = max(36.0, 108.0 * scale)
        if not (min_dim <= box.width <= max_dim and min_dim <= box.height <= max_dim):
            return None
        aspect = box.width / max(1.0, float(box.height))
        if not (0.45 <= aspect <= 2.2):
            return None

        # On a real shaded Diablo IV orb, the bright red highlight (R>=115) sits on the right half
        # of the sphere; expand across the full dark-red orb body to recover the true sphere center.
        orb_cx = box.cx
        orb_offset = 57.5 * scale
        pad_x = max(12, round(55.0 * scale))
        pad_y = max(8, round(36.0 * scale))
        ox0 = max(0, round(box.cx) - pad_x)
        ox1 = min(width, round(box.cx) + pad_x)
        oy0 = max(0, round(box.cy) - pad_y)
        oy1 = min(height, round(box.cy) + pad_y)
        patch = bgr[oy0:oy1, ox0:ox1]
        if patch.size > 0:
            pb, pg, pr = (patch[:, :, i].astype(np.int16) for i in range(3))
            full_mask = (pr > 35) & (pr - pg > 20) & (pr - pb > 20)
            xs = np.flatnonzero(full_mask.any(axis=0))
            if xs.size >= max(10, round(box.width * 0.8)):
                full_w = int(xs[-1] - xs[0] + 1)
                if full_w > box.width * 1.25 and full_w <= round(115.0 * scale):
                    orb_cx = ox0 + (int(xs[0]) + int(xs[-1])) * 0.5
                    orb_offset = 65.0 * scale

        hud_left = round(orb_cx - orb_offset)
        hud_right = hud_left + round(586.0 * scale)
        if hud_left < -round(12 * scale) or hud_right > width + round(12 * scale):
            return None
        hud_left = max(0, min(width - round(586.0 * scale), hud_left))
        hud_top = max(0, round(height - 124.0 * scale))

        # Confirm dark action-bar chrome to the right of the orb so red spells/blood on the floor never false-lock.
        bar_x0 = max(0, min(width - 2, round(hud_left + 177.0 * scale)))
        bar_x1 = max(bar_x0 + 2, min(width, round(hud_left + 422.0 * scale)))
        bar_y0 = max(0, min(height - 2, round(hud_top + 45.0 * scale)))
        bar_y1 = max(bar_y0 + 1, min(height, round(hud_top + 49.0 * scale)))
        strip = bgr[bar_y0:bar_y1, bar_x0:bar_x1]
        if strip.size == 0 or float(strip.mean()) > 76.0:
            return None
        return hud_left, hud_top, "maafw_color"

    def _probe_fullscreen_close(self, bgr: np.ndarray, width: int, height: int) -> AnchorBox | None:
        """Locate the top-right square crimson [X] button shown on Fullscreen Skill Tree / Paragon."""
        if "fullscreen_close.png" not in self._templates:
            return None
        spec = self._pipeline_spec.get("D4_FullscreenCloseTemplate") or {}
        thr = float((spec.get("threshold") or [0.78])[0])
        roi_x = max(0, width - round(0.08 * height))
        roi = (roi_x, round(0.005 * height), max(16, width - roi_x), round(0.08 * height))
        return self._run_template_match(bgr, "fullscreen_close.png", roi, threshold=thr)

    def _probe_ability_expand(self, bgr: np.ndarray, width: int, height: int, sidebar_dx: int) -> AnchorBox | None:
        """Locate the circular crimson left-arrow expand button on Sidebar Skill Tree / Paragon."""
        if "ability_expand.png" not in self._templates:
            return None
        spec = self._pipeline_spec.get("D4_AbilityExpandTemplate") or {}
        thr = float((spec.get("threshold") or [0.76])[0])
        roi_x = max(0, width - round(0.72 * height) + sidebar_dx)
        roi = (roi_x, round(0.42 * height), min(width - roi_x, round(0.14 * height)), round(0.18 * height))
        if roi[2] < 16:
            return None
        return self._run_template_match(bgr, "ability_expand.png", roi, threshold=thr)

    def _probe_gold_coin(self, bgr: np.ndarray, width: int, height: int) -> tuple[int, int, AnchorBox] | None:
        """Locate the input-agnostic gold coin icon in the right-sidebar footer (KBM + Xbox + PS)."""
        if "gold_coin.png" not in self._templates:
            return None
        spec = self._pipeline_spec.get("D4_GoldCoinTemplate") or {}
        thr = float((spec.get("threshold") or [0.78])[0])
        roi_x = max(0, width - round(0.68 * height))
        roi_y = max(0, round(0.88 * height))
        roi = (roi_x, roi_y, min(width - roi_x, round(0.14 * height)), min(height - roi_y, round(0.10 * height)))
        if roi[2] < 16 or roi[3] < 16:
            return None
        hit = self._run_template_match(bgr, "gold_coin.png", roi, threshold=thr)
        if hit is None:
            return None
        dx = round(hit.x0 - (width - 0.6175 * height))
        dy = round(hit.y0 - 0.9096 * height)
        if abs(dx) > round(0.06 * height) or abs(dy) > round(0.05 * height):
            return None
        return dx, dy, hit

    def _probe_sidebar_finial(self, bgr: np.ndarray, width: int, height: int) -> tuple[int, int, AnchorBox] | None:
        """Locate the input-agnostic top-left ornate finial of the right sidebar (KBM + Xbox + PS)."""
        if "sidebar_finial.png" not in self._templates:
            return None
        spec = self._pipeline_spec.get("D4_SidebarFinialTemplate") or {}
        thr = float((spec.get("threshold") or [0.73])[0])
        roi_x = max(0, width - round(0.76 * height))
        roi = (roi_x, 0, min(width - roi_x, round(0.18 * height)), round(0.10 * height))
        if roi[2] < 16 or roi[3] < 16:
            return None
        hit = self._run_template_match(bgr, "sidebar_finial.png", roi, threshold=thr)
        if hit is None:
            return None
        dx = round(hit.x0 - (width - 0.7088 * height))
        dy = round(hit.y0)
        if abs(dx) > round(0.06 * height) or abs(dy) > round(0.05 * height):
            return None
        return dx, dy, hit

    def _probe_sidebar_close(
        self,
        bgr: np.ndarray,
        width: int,
        height: int,
        scale: float,
        *,
        allow_color_fallback: bool = True,
    ) -> tuple[int, int, AnchorBox] | None:
        """Locate the top-right crimson close (X) button via MaaFramework."""
        roi_x = max(0, width - round(0.11 * height))
        roi_y = max(0, round(0.02 * height))
        roi_w = max(16, width - roi_x)
        roi_h = max(16, round(0.12 * height))

        spec_t = self._pipeline_spec.get("D4_SidebarCloseTemplate") or {}
        thr = float((spec_t.get("threshold") or [0.76])[0])
        box = self._run_template_match(bgr, "sidebar_close.png", (roi_x, roi_y, roi_w, roi_h), threshold=thr)
        if box is not None:
            exp_cx = width - 0.0175 * height
            exp_cy = 0.0699 * height
            dx = round(box.cx - exp_cx)
            dy = round(box.cy - exp_cy)
            if abs(dx) <= round(0.06 * height) and abs(dy) <= round(0.05 * height):
                return dx, dy, box

        if not allow_color_fallback:
            return None

        spec = self._pipeline_spec.get("D4_SidebarCloseBtn") or {}
        lower = spec.get("lower") or [[120, 8, 8]]
        upper = spec.get("upper") or [[255, 72, 72]]
        min_area = max(16, round(50.0 * scale * scale))
        box = self._run_color_match(bgr, (roi_x, roi_y, roi_w, roi_h), lower, upper, min_area)
        if box is None:
            return None

        # Close button is compact square-ish crimson icon around (width - 0.023*H, 0.072*H).
        if not (round(0.010 * height) <= box.width <= round(0.055 * height)):
            return None
        if not (round(0.010 * height) <= box.height <= round(0.055 * height)):
            return None
        aspect = box.width / max(1.0, float(box.height))
        if not (0.50 <= aspect <= 2.0):
            return None

        exp_cx = width - 0.023 * height
        exp_cy = 0.072 * height
        dx = round(box.cx - exp_cx)
        dy = round(box.cy - exp_cy)
        if abs(dx) > round(0.06 * height) or abs(dy) > round(0.05 * height):
            return None
        return dx, dy, box

    def _probe_bag_sort(self, bgr: np.ndarray, width: int, height: int, sidebar_dx: int) -> AnchorBox | None:
        """Locate the bag sort (up/down) icon to lock the exact 3x11 bag grid bounding box."""
        if "sort_btn.png" not in self._templates:
            return None
        roi_x = max(0, width - round(0.68 * height) + sidebar_dx)
        roi_y = max(0, round(0.58 * height))
        roi_w = max(24, min(width - roi_x, round(0.16 * height)))
        roi_h = max(20, round(0.14 * height))
        spec = self._pipeline_spec.get("D4_SortBtnTemplate") or {}
        thr = float((spec.get("threshold") or [0.74])[0])
        hit = self._run_template_match(bgr, "sort_btn.png", (roi_x, roi_y, roi_w, roi_h), threshold=thr)
        if hit is None:
            return None
        x0 = max(0, round(hit.cx + 0.0143 * height))
        y0 = max(0, round(hit.cy + 0.0262 * height))
        x1 = min(width, max(x0 + 16, x0 + round(0.5604 * height)))
        y1 = min(height, max(y0 + 16, y0 + round(0.2245 * height)))
        return AnchorBox(x0, y0, x1, y1, confidence=hit.confidence, source="maafw_template")

    def _probe_bag_tab(self, bgr: np.ndarray, width: int, height: int, scale: float, sidebar_dx: int) -> int | None:
        """Locate the crimson active bag category tab bar to lock bag grid top Y."""
        roi_x = max(0, width - round(0.34 * height) + sidebar_dx)
        roi_y = max(0, round(0.585 * height))
        roi_w = max(24, min(width - roi_x, round(0.33 * height)))
        roi_h = max(16, round(0.105 * height))
        spec = self._pipeline_spec.get("D4_BagActiveTab") or {}
        lower = spec.get("lower") or [[120, 10, 10]]
        upper = spec.get("upper") or [[255, 75, 75]]
        min_area = max(20, round(70.0 * scale * scale))
        box = self._run_color_match(bgr, (roi_x, roi_y, roi_w, roi_h), lower, upper, min_area)
        if box is None:
            return None
        if not (round(0.016 * height) <= box.width <= round(0.075 * height)):
            return None
        if not (round(0.012 * height) <= box.height <= round(0.055 * height)):
            return None
        # Bag grid begins ~0.021*H below the bottom of the active tab badge.
        bag_y0 = round(box.y1 + 0.021 * height)
        expected_y0 = round(0.669 * height)
        if abs(bag_y0 - expected_y0) > round(0.045 * height):
            return None
        return bag_y0

    def _bag_from_gold_coin(self, coin_box: AnchorBox, width: int, height: int) -> AnchorBox:
        """Derive the exact 3x11 bag grid box from the input-agnostic gold coin footer icon."""
        x0 = max(0, round(coin_box.x0 + 0.0143 * height))
        y0 = max(0, round(coin_box.y0 - 0.2407 * height))
        x1 = min(width, max(x0 + 16, x0 + round(0.5604 * height)))
        y1 = min(height, max(y0 + 16, y0 + round(0.2245 * height)))
        return AnchorBox(x0, y0, x1, y1, confidence=coin_box.confidence, source="maafw_template")

    def _has_active_bag_tab(self, bgr: np.ndarray, width: int, height: int, sidebar_dx: int) -> bool:
        """Return True if an active crimson bag category tab is visible (works on both KBM and Controller)."""
        x0 = max(0, width - round(0.32 * height) + sidebar_dx)
        x1 = min(width, max(x0 + 8, width - round(0.04 * height) + sidebar_dx))
        y0 = max(0, round(0.616 * height))
        y1 = min(height, max(y0 + 6, round(0.654 * height)))
        patch = bgr[y0:y1, x0:x1]
        if patch.size == 0:
            return False
        b, g, r = (patch[:, :, i].astype(np.int16) for i in range(3))
        red_mask = (r > 65) & (r > g * 1.6) & (r > b * 1.6)
        # Active crimson bag tab covers ~12-18% of the 5-tab strip width.
        return float(red_mask.mean()) >= 0.045

    def _probe_stash(self, bgr: np.ndarray, width: int, height: int, base_stash: AnchorBox) -> AnchorBox | None:
        """Locate the left-side Stash panel via input-agnostic filter strip, sort button, or close (X)."""
        # 1. Primary: bottom Stash filter icon strip (works on KBM, Xbox, PS, dimmed Stash, and with tooltips!)
        if "stash_filter.png" in self._templates:
            spec = self._pipeline_spec.get("D4_StashFilterTemplate") or {}
            thr = float((spec.get("threshold") or [0.78])[0])
            roi = (0, round(0.75 * height), min(width, round(0.50 * height)), min(height - round(0.75 * height), round(0.16 * height)))
            if roi[2] >= 32 and roi[3] >= 16:
                hit = self._run_template_match(bgr, "stash_filter.png", roi, threshold=thr)
                if hit is not None:
                    x0 = max(0, round(hit.x0 - 0.0247 * height))
                    y0 = max(0, round(hit.y0 - 0.5605 * height))
                    x1 = min(width, max(x0 + 16, x0 + round(0.5661 * height)))
                    y1 = min(height, max(y0 + 16, y0 + round(0.4491 * height)))
                    return AnchorBox(x0, y0, x1, y1, confidence=hit.confidence, source="maafw_template")
        # 2. Secondary: KBM sort (up/down) button
        if "sort_btn.png" in self._templates:
            roi = (0, round(0.16 * height), min(width, round(0.20 * height)), round(0.14 * height))
            hit = self._run_template_match(bgr, "sort_btn.png", roi, threshold=0.70)
            if hit is not None:
                x0 = max(0, round(hit.cx - 0.0381 * height))
                y0 = max(0, round(hit.cy + 0.0290 * height))
                x1 = min(width, max(x0 + 16, x0 + round(0.5661 * height)))
                y1 = min(height, max(y0 + 16, y0 + round(0.4491 * height)))
                return AnchorBox(x0, y0, x1, y1, confidence=hit.confidence, source="maafw_template")
        # 3. Tertiary: KBM stash close (X) button
        if "sidebar_close.png" in self._templates:
            roi = (round(0.45 * height), round(0.02 * height), min(width - round(0.45 * height), round(0.30 * height)), round(0.12 * height))
            if roi[2] > 16:
                hit = self._run_template_match(bgr, "sidebar_close.png", roi, threshold=0.74)
                if hit is not None:
                    dx = round(hit.cx - 0.630 * height)
                    dy = round(hit.cy - 0.070 * height)
                    if abs(dx) <= round(0.08 * height) and abs(dy) <= round(0.06 * height):
                        return base_stash.shifted(dx, dy, width, height, confidence=hit.confidence, source="maafw_template")
        return None

    def _probe_minimap_border(self, bgr: np.ndarray, width: int, height: int) -> AnchorBox | None:
        """Input-agnostic & quest-agnostic minimap frame detector via parchment border gradients."""
        rx0 = max(0, width - round(0.34 * height))
        ry0 = round(0.025 * height)
        ry1 = min(height, round(0.28 * height))
        if width - rx0 < 48 or ry1 - ry0 < 48:
            return None
        sub = bgr[ry0:ry1, rx0:width]
        gray = cv2.cvtColor(sub, cv2.COLOR_BGR2GRAY)
        gx = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3))
        gy = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3))

        ey0, ey1 = round(0.046 * height) - ry0, round(0.240 * height) - ry0
        ex0, ex1 = (width - round(0.291 * height)) - rx0, (width - round(0.021 * height)) - rx0
        pad = max(8, round(0.025 * height))

        vy0 = max(0, ey0 + round(0.03 * height))
        vy1 = min(gray.shape[0], ey1 - round(0.03 * height))
        hx0 = max(0, ex0 + round(0.04 * height))
        hx1 = min(gray.shape[1], ex1 - round(0.04 * height))
        if vy1 <= vy0 + 8 or hx1 <= hx0 + 8:
            return None

        lx0, lx1 = max(0, ex0 - pad), min(gray.shape[1], ex0 + pad)
        rx_s0, rx_s1 = max(0, ex1 - pad), min(gray.shape[1], ex1 + pad)
        ty0, ty1 = max(0, ey0 - pad), min(gray.shape[0], ey0 + pad)
        by0, by1 = max(0, ey1 - pad), min(gray.shape[0], ey1 + pad)
        if any(b <= a for a, b in ((lx0, lx1), (rx_s0, rx_s1), (ty0, ty1), (by0, by1))):
            return None

        lp = gx[vy0:vy1, lx0:lx1].mean(axis=0)
        rp = gx[vy0:vy1, rx_s0:rx_s1].mean(axis=0)
        tp = gy[ty0:ty1, hx0:hx1].mean(axis=1)
        bp = gy[by0:by1, hx0:hx1].mean(axis=1)
        edge_min = min(float(lp.max()), float(rp.max()), float(tp.max()), float(bp.max()))
        if edge_min < 45.0:
            return None

        x0 = rx0 + lx0 + int(np.argmax(lp))
        x1 = rx0 + rx_s0 + int(np.argmax(rp))
        y0 = ry0 + ty0 + int(np.argmax(tp))
        y1 = ry0 + by0 + int(np.argmax(bp))
        bw, bh = x1 - x0, y1 - y0
        if not (round(0.250 * height) <= bw <= round(0.292 * height)):
            return None
        if not (round(0.175 * height) <= bh <= round(0.215 * height)):
            return None

        interior = bgr[max(0, y0 + 8):max(1, y1 - 8), max(0, x0 + 8):max(1, x1 - 8)]
        if interior.size == 0:
            return None
        mean_b, mean_g, mean_r = (float(interior[:, :, i].mean()) for i in range(3))
        # Reject dark UI panels; minimap interior is brighter parchment/terrain.
        if max(mean_r, mean_g, mean_b) < 68.0:
            return None
        return AnchorBox(x0, y0, x1, y1, confidence=min(1.0, edge_min / 120.0), source="maafw_border")

    def _probe_minimap(self, bgr: np.ndarray, prior_mm: AnchorBox, width: int, height: int, *, sidebar_open: bool) -> AnchorBox | None:
        """Locate the top-right minimap via MaaFramework TemplateMatch or border frame."""
        # 1. Explicit custom/user template override (exact match box)
        if "minimap_anchor.png" in self._templates:
            pad = round(0.04 * height)
            roi = (
                max(0, prior_mm.x0 - pad),
                max(0, prior_mm.y0 - pad),
                min(width, prior_mm.width + pad * 2),
                min(height, prior_mm.height + pad * 2),
            )
            hit = self._run_template_match(bgr, "minimap_anchor.png", roi)
            if hit is not None:
                return hit

        if sidebar_open:
            return None

        # 2. Built-in scaled top-right minimap corner emblem
        if "minimap_corner.png" in self._templates:
            spec = self._pipeline_spec.get("D4_MinimapCornerTemplate") or {}
            thr = float((spec.get("threshold") or [0.72])[0])
            roi_x = max(0, width - round(0.08 * height))
            roi = (roi_x, round(0.01 * height), max(16, width - roi_x), round(0.09 * height))
            hit = self._run_template_match(bgr, "minimap_corner.png", roi, threshold=thr)
            if hit is not None:
                x1 = min(width, round(hit.cx + 0.001 * height))
                x0 = max(0, round(x1 - 0.270 * height))
                y0 = max(0, round(hit.cy - 0.004 * height))
                y1 = min(height, max(y0 + 16, round(y0 + 0.195 * height)))
                return AnchorBox(x0, y0, x1, y1, confidence=hit.confidence, source="maafw_template")

        # 3. Universal input-agnostic & quest-agnostic parchment border frame detector (KBM + Controller)
        border_hit = self._probe_minimap_border(bgr, width, height)
        if border_hit is not None:
            return border_hit

        # 4. Secondary fallback: [TAB] map badge above minimap (KBM)
        if "minimap_tab.png" in self._templates:
            spec = self._pipeline_spec.get("D4_MinimapTabTemplate") or {}
            thr = float((spec.get("threshold") or [0.62])[0])
            roi_x = max(0, width - round(0.16 * height))
            roi = (roi_x, 0, min(width - roi_x, round(0.12 * height)), round(0.06 * height))
            hit = self._run_template_match(bgr, "minimap_tab.png", roi, threshold=thr)
            if hit is not None:
                x0 = max(0, round(hit.cx - 0.2036 * height))
                x1 = min(width, max(x0 + 16, round(hit.cx + 0.0658 * height)))
                y0 = max(0, round(hit.cy + 0.0258 * height))
                y1 = min(height, max(y0 + 16, round(hit.cy + 0.2204 * height)))
                return AnchorBox(x0, y0, x1, y1, confidence=hit.confidence, source="maafw_template")
        return None

    def _probe_frame_sync(
        self,
        bgr: np.ndarray,
        viewport: tuple[int, int, int, int],
        base: UiLayout,
        prev_hud_left: int | None,
    ) -> dict:
        """Run MaaFramework UI probes on *bgr* (executes inside single worker thread or forced sync call)."""
        height, width = bgr.shape[:2]
        scale = height / 720.0
        result: dict = {
            "fs_close": None,
            "fs_fp": None,
            "fs_tab": False,
            "hud": None,
            "stash": None,
            "sb": None,
            "sb_fp": None,
            "coin": None,
            "exp": None,
            "bag_box": None,
            "bag_y0": None,
            "minimap": None,
        }
        if not self._maa_ready:
            return result
        self._sync_scaled_templates(height)
        try:
            fs_close = self._probe_fullscreen_close(bgr, width, height)
            if fs_close is not None:
                result["fs_close"] = fs_close
                result["fs_fp"] = _anchor_patch_fp(bgr, fs_close)
                return result

            # Temporarily pass previous hud_left hint for fast-path local ROI search.
            saved_hud = self._hud_anchor
            if prev_hud_left is not None and saved_hud is None:
                self._hud_anchor = (0.0, prev_hud_left, 0, "maafw_template")
            try:
                hud_hit = self._probe_hud(bgr, width, height, scale)
            finally:
                self._hud_anchor = saved_hud
            result["hud"] = hud_hit

            stash_hit = self._probe_stash(bgr, width, height, base.stash_grid)
            result["stash"] = stash_hit

            # Prefer exact template matches (sidebar_close, gold_coin, ability_expand, sidebar_finial)
            # before the coarser crimson color-match fallback so hovering [X] never causes +-11px jitter.
            sb_hit = self._probe_sidebar_close(bgr, width, height, scale, allow_color_fallback=False)
            coin_hit = self._probe_gold_coin(bgr, width, height)
            result["coin"] = coin_hit
            exp_hit = None
            if sb_hit is None and coin_hit is not None:
                sb_hit = coin_hit
            if sb_hit is None:
                exp_probe = self._probe_ability_expand(bgr, width, height, 0)
                if exp_probe is not None:
                    exp_hit = exp_probe
                    edx = round(exp_probe.x0 - (width - 0.6832 * height))
                    edy = round(exp_probe.y0 - 0.4672 * height)
                    sb_hit = (edx, edy, exp_probe)
            if sb_hit is None:
                sb_hit = self._probe_sidebar_finial(bgr, width, height)
            if sb_hit is None:
                sb_hit = self._probe_sidebar_close(bgr, width, height, scale, allow_color_fallback=True)
            result["sb"] = sb_hit
            if sb_hit is not None:
                result["sb_fp"] = _anchor_patch_fp(bgr, sb_hit[2])

            if sb_hit is not None:
                sdx = sb_hit[0]
                if exp_hit is None:
                    exp_hit = self._probe_ability_expand(bgr, width, height, sdx)
                result["exp"] = exp_hit
                if exp_hit is None:
                    bag_box = self._probe_bag_sort(bgr, width, height, sdx)
                    if bag_box is None and coin_hit is not None:
                        if stash_hit is not None or self._has_active_bag_tab(bgr, width, height, sdx):
                            bag_box = self._bag_from_gold_coin(coin_hit[2], width, height)
                    result["bag_box"] = bag_box
                    if bag_box is None:
                        result["bag_y0"] = self._probe_bag_tab(bgr, width, height, scale, sdx)

            if stash_hit is None and hud_hit is None and sb_hit is None:
                from skill_highlight import abilities_tab_active
                if abilities_tab_active(bgr, "skill", sidebar=False) or abilities_tab_active(bgr, "paragon", sidebar=False):
                    result["fs_tab"] = True
                else:
                    result["minimap"] = self._probe_minimap(bgr, base.minimap, width, height, sidebar_open=False)
            else:
                result["minimap"] = self._probe_minimap(bgr, base.minimap, width, height, sidebar_open=(sb_hit is not None))
        except Exception:
            logging.debug("MaaFramework anchor probe error", exc_info=True)
        return result

    def _apply_probe_result(
        self,
        res: dict,
        width: int,
        height: int,
        now: float,
        current_frame: np.ndarray | None = None,
    ):
        fs_close = res["fs_close"]
        if (
            fs_close is not None
            and current_frame is not None
            and not _patch_still_present(current_frame, fs_close, res.get("fs_fp"))
        ):
            fs_close = None
        if fs_close is not None:
            self._hud_anchor = None
            self._clear_sidebar_anchors()
            self._minimap_anchor = None
            canvas = AnchorBox(
                round(0.06 * width), round(0.068 * height), round(0.97 * width), round(0.940 * height),
                confidence=fs_close.confidence, source="maafw_template",
            )
            self._ability_anchor = (now, "fullscreen", canvas, fs_close)
            self._ability_fp = res.get("fs_fp")
            return

        if self._ability_anchor and self._ability_anchor[1] == "fullscreen":
            self._ability_anchor = None
            self._ability_fp = None

        hud_hit = res["hud"]
        if hud_hit is not None:
            prev_l = self._hud_anchor[1] if self._hud_anchor else None
            prev_t = self._hud_anchor[2] if self._hud_anchor else None
            self._hud_anchor = (now, _smooth_int(prev_l, hud_hit[0]), _smooth_int(prev_t, hud_hit[1]), hud_hit[2])

        stash_hit = res["stash"]
        if stash_hit is not None:
            prev_st = self._stash_anchor[1] if self._stash_anchor else None
            self._stash_anchor = (now, _smooth_box(prev_st, stash_hit))

        sb_hit = res["sb"]
        if (
            sb_hit is not None
            and current_frame is not None
            and not _patch_still_present(current_frame, sb_hit[2], res.get("sb_fp"))
            and not _is_right_sidebar_open(current_frame)
        ):
            sb_hit = None
        if sb_hit is not None:
            prev_dx = self._sidebar_anchor[1] if self._sidebar_anchor else None
            prev_dy = self._sidebar_anchor[2] if self._sidebar_anchor else None
            self._sidebar_anchor = (
                now,
                _smooth_int(prev_dx, sb_hit[0]),
                _smooth_int(prev_dy, sb_hit[1]),
                sb_hit[2],
            )
            self._sidebar_fp = res.get("sb_fp")
            self._minimap_anchor = None
            sdx = self._sidebar_anchor[1]
            exp_hit = res["exp"]
            if exp_hit is not None:
                sb_canvas = AnchorBox(
                    min(width - 16, max(0, exp_hit.x1 + round(0.008 * height))),
                    round(0.220 * height),
                    min(width, width - round(0.014 * height) + sdx),
                    round(0.928 * height),
                    confidence=exp_hit.confidence,
                    source="maafw_template",
                )
                self._ability_anchor = (now, "sidebar", sb_canvas, exp_hit)
                self._ability_fp = None
                self._bag_anchor = None
                self._bag_top_anchor = None
            else:
                if self._ability_anchor and self._ability_anchor[1] == "sidebar":
                    self._ability_anchor = None
                    self._ability_fp = None
                bag_box = res["bag_box"]
                if bag_box is not None:
                    prev_box = self._bag_anchor[1] if self._bag_anchor else None
                    self._bag_anchor = (now, _smooth_box(prev_box, bag_box))
                    self._bag_top_anchor = None
                elif res["bag_y0"] is not None:
                    prev_by0 = self._bag_top_anchor[1] if self._bag_top_anchor else None
                    self._bag_top_anchor = (now, _smooth_int(prev_by0, res["bag_y0"]))
        else:
            self._clear_sidebar_anchors(clear_stash=(stash_hit is None))

        if res["fs_tab"]:
            canvas = AnchorBox(
                round(0.06 * width), round(0.068 * height), round(0.97 * width), round(0.940 * height),
                confidence=1.0, source="maafw_tab",
            )
            self._ability_anchor = (now, "fullscreen", canvas, canvas)
            self._ability_fp = None
            self._minimap_anchor = None
        elif res["minimap"] is not None and sb_hit is None:
            prev_mm = self._minimap_anchor[1] if self._minimap_anchor else None
            self._minimap_anchor = (now, _smooth_box(prev_mm, res["minimap"]))

    def update(
        self,
        frame: np.ndarray | None,
        bounds: tuple[int, int, int, int],
        now: float | None = None,
        *,
        force: bool = False,
        pause_probe: bool = False,
    ) -> UiLayout:
        """Return the real-time MaaFramework-anchored ``UiLayout`` without blocking the main loop."""
        now = time.monotonic() if now is None else float(now)
        viewport = (int(bounds[0]), int(bounds[1]), max(1, int(bounds[2])), max(1, int(bounds[3])))
        viewport_changed = self._last_viewport != viewport
        if viewport_changed:
            self.reset()
            self._last_viewport = viewport

        base = prior_layout(viewport)
        if frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 120 or frame.shape[1] < 200:
            self._layout = base
            return base

        height, width = frame.shape[:2]
        scale = height / 720.0
        state_updated = viewport_changed or self._layout is None

        # 1. Harvest any finished async background probe (~0.01ms, zero main-thread blocking).
        if self._pending is not None and self._pending.done():
            fut = self._pending
            self._pending = None
            try:
                job_gen, job_now, job_res = fut.result()
                if job_gen == self._generation:
                    self._apply_probe_result(job_res, width, height, job_now, current_frame=frame)
                    state_updated = True
            except Exception:
                logging.debug("Async MaaFramework probe collection failed", exc_info=True)

        # 1.5. Instant (<0.02ms) live-frame invalidation when a sidebar or fullscreen panel closes,
        # so HUD readout and timers reappear on the very first frame without waiting for ANCHOR_HOLD_SECONDS.
        if not force:
            live_invalidated = False
            if self._sidebar_anchor is not None:
                sb_box = self._sidebar_anchor[3]
                if not _patch_still_present(frame, sb_box, self._sidebar_fp) and not _is_right_sidebar_open(frame):
                    self._clear_sidebar_anchors()
                    live_invalidated = True
            if self._ability_anchor is not None and self._ability_anchor[1] == "fullscreen":
                ab_box = self._ability_anchor[3]
                if self._ability_fp is not None:
                    if not _patch_still_present(frame, ab_box, self._ability_fp):
                        self._ability_anchor = None
                        self._ability_fp = None
                        live_invalidated = True
                elif ab_box.source == "maafw_tab":
                    from skill_highlight import abilities_tab_active
                    if not (
                        abilities_tab_active(frame, "skill", sidebar=False)
                        or abilities_tab_active(frame, "paragon", sidebar=False)
                    ):
                        self._ability_anchor = None
                        self._ability_fp = None
                        live_invalidated = True
            if live_invalidated:
                self._generation += 1
                self._last_probe_at = float("-inf")
                state_updated = True

        # 2. Either run synchronously (force=True, e.g. tests/CLI) or submit an async probe on schedule.
        if self._maa_ready:
            if force:
                if self._pending is not None:
                    try:
                        self._pending.result(timeout=1.0)
                    except Exception:
                        pass
                    self._pending = None
                self._last_probe_at = now
                bgr = np.ascontiguousarray(frame[:, :, :3])
                prev_hl = self._hud_anchor[1] if self._hud_anchor else None
                res = self._probe_frame_sync(bgr, viewport, base, prev_hl)
                self._apply_probe_result(res, width, height, now)
                state_updated = True
            elif not pause_probe and self._pending is None and (
                viewport_changed or (now - self._last_probe_at) >= self._refresh_seconds
            ):
                self._last_probe_at = now
                bgr_copy = np.ascontiguousarray(frame[:, :, :3]).copy()
                prev_hl = self._hud_anchor[1] if self._hud_anchor else None
                gen = self._generation
                self._pending = self._executor.submit(
                    lambda: (gen, now, self._probe_frame_sync(bgr_copy, viewport, base, prev_hl))
                )

        if not state_updated and self._layout is not None:
            # Check if any held anchor has expired; otherwise return cached layout in ~0.005ms.
            expired = any(
                anchor is not None and (now - anchor[0]) > ANCHOR_HOLD_SECONDS
                for anchor in (
                    self._hud_anchor, self._sidebar_anchor, self._bag_anchor,
                    self._bag_top_anchor, self._stash_anchor, self._minimap_anchor,
                    self._ability_anchor,
                )
            )
            if not expired:
                return self._layout

        # Expire stale held anchors
        if self._hud_anchor and (now - self._hud_anchor[0]) > ANCHOR_HOLD_SECONDS:
            self._hud_anchor = None
        if self._sidebar_anchor and (now - self._sidebar_anchor[0]) > ANCHOR_HOLD_SECONDS:
            self._sidebar_anchor = None
            self._sidebar_fp = None
        if self._bag_anchor and (now - self._bag_anchor[0]) > ANCHOR_HOLD_SECONDS:
            self._bag_anchor = None
        if self._bag_top_anchor and (now - self._bag_top_anchor[0]) > ANCHOR_HOLD_SECONDS:
            self._bag_top_anchor = None
        if self._stash_anchor and (now - self._stash_anchor[0]) > ANCHOR_HOLD_SECONDS:
            self._stash_anchor = None
        if self._minimap_anchor and (now - self._minimap_anchor[0]) > ANCHOR_HOLD_SECONDS:
            self._minimap_anchor = None
        if self._ability_anchor and (now - self._ability_anchor[0]) > ANCHOR_HOLD_SECONDS:
            self._ability_anchor = None
            self._ability_fp = None

        # Assemble final anchored UiLayout
        active: list[str] = []
        hud_bar = base.hud_bar
        life_orb = base.hud_orb_life
        res_orb = base.hud_orb_resource
        if self._hud_anchor is not None:
            _, hl, ht, hsrc = self._hud_anchor
            hr = min(width, hl + round(586.0 * scale))
            hud_bar = AnchorBox(hl, ht, max(hl + 1, hr), height, confidence=1.0, source=hsrc)
            life_orb = AnchorBox(
                max(0, round(hl + 48.0 * scale)),
                max(0, round(ht + 24.0 * scale)),
                min(width, round(hl + 112.0 * scale)),
                min(height, round(ht + 108.0 * scale)),
                confidence=1.0,
                source=hsrc,
            )
            res_orb = AnchorBox(
                max(0, round(hl + 474.0 * scale)),
                max(0, round(ht + 24.0 * scale)),
                min(width, round(hl + 538.0 * scale)),
                min(height, round(ht + 108.0 * scale)),
                confidence=1.0,
                source=hsrc,
            )
            active.append("hud")

        sidebar = base.right_sidebar
        bag = base.bag_grid
        sidebar_offset = (0, 0)
        close_btn = None
        if self._sidebar_anchor is not None:
            _, sdx, sdy, close_btn = self._sidebar_anchor
            sidebar_offset = (sdx, sdy)
            sidebar = base.right_sidebar.shifted(sdx, 0, width, height, confidence=close_btn.confidence, source=close_btn.source)
            bag = base.bag_grid.shifted(sdx, sdy, width, height, confidence=close_btn.confidence, source=close_btn.source)
            active.append("sidebar")

        if self._bag_anchor is not None:
            bag = self._bag_anchor[1]
            active.append("bag")
        elif self._bag_top_anchor is not None:
            _, by0 = self._bag_top_anchor
            bag_h = base.bag_grid.height
            bag = AnchorBox(
                bag.x0,
                max(0, by0),
                bag.x1,
                min(height, max(by0 + 16, by0 + bag_h)),
                confidence=1.0,
                source="maafw_color",
            )
            active.append("bag")

        stash = base.stash_grid
        if self._stash_anchor is not None:
            stash = self._stash_anchor[1]
            active.append("stash")

        minimap = base.minimap
        if self._minimap_anchor is not None:
            minimap = self._minimap_anchor[1]
            active.append("minimap")

        ability_mode = ""
        ability_canvas = None
        if self._ability_anchor is not None:
            _, ability_mode, ability_canvas, ab_btn = self._ability_anchor
            if ability_mode == "fullscreen":
                close_btn = ab_btn
                active.append("abilities_fs")
            else:
                active.append("abilities_sb")

        self._layout = UiLayout(
            viewport=viewport,
            ui_scale=scale,
            minimap=minimap,
            hud_bar=hud_bar,
            hud_orb_life=life_orb,
            hud_orb_resource=res_orb,
            right_sidebar=sidebar,
            bag_grid=bag,
            stash_grid=stash,
            sidebar_offset=sidebar_offset,
            close_btn=close_btn,
            ability_mode=ability_mode,
            ability_canvas=ability_canvas,
            anchored_by="maafw" if active else ("maafw_ready" if self._maa_ready else "prior"),
            active_anchors=tuple(active),
        )
        return self._layout

    def diagnostics_summary(self, *, english: bool = False) -> str:
        if not self._maa_ready:
            if english:
                return f"Fallback prior ({self._init_error or 'maafw unavailable'})"
            return f"几何回退（{self._init_error or 'MaaFramework 未就绪'}）"
        ver = f"MaaFramework {MAA_VERSION}".strip()
        if self._layout is None:
            return f"{ver} · {'Ready' if english else '已就绪'}"
        if not self._layout.active_anchors:
            return f"{ver} · {'Standby (prior)' if english else '待命（默认比例）'}"
        names_zh = {
            "hud": "血球HUD", "sidebar": "侧边栏", "bag": "背包", "stash": "储物箱",
            "minimap": "小地图", "abilities_sb": "技能/巅峰侧栏", "abilities_fs": "技能/巅峰全屏",
        }
        names_en = {
            "hud": "HUD", "sidebar": "Sidebar", "bag": "Bag", "stash": "Stash",
            "minimap": "Minimap", "abilities_sb": "Abilities (Side)", "abilities_fs": "Abilities (Full)",
        }
        mapping = names_en if english else names_zh
        locked = " / ".join(mapping.get(k, k) for k in self._layout.active_anchors)
        return f"{ver} · {'Anchored' if english else '已锚定'}: {locked}"
