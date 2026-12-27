"""Lightweight Windows native OCR page lock for Diablo IV UI panels.

Uses Windows 10/11 built-in WinRT ``Windows.Media.Ocr.OcrEngine`` via pure
``ctypes`` (zero third-party dependencies, zero extra bundle size) to identify
the active panel from UI text anchors (e.g. 装备 / 护身符 / 全部返还 /
技能分配 / 重置模式 / 可用点数 / 已花费) across any window aspect ratio.
"""
from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
import logging
import re
import sys
import time
import uuid

import cv2
import numpy as np

from skill_highlight import ability_x


_DARK_CHROME_MAX_MEAN = 72.0
_DARK_CHROME_MAX_MEDIAN = 62.0
_FP_STABLE_MEAN = 6.0
_FP_KEEP_MEAN = 8.5
_OCR_COOLDOWN_SECONDS = 0.25
_OCR_NEG_COOLDOWN_SECONDS = 1.20
_OCR_ASYNC_TIMEOUT_SECONDS = 0.5

# Normalized text keywords (Simplified Chinese, Traditional Chinese, English, plus common OCR confusions).
_SKILL_BUTTON_KWS = (
    "技能分配", "技能指派", "重置模式",
    "skillassignment", "refundmode",
    "重模式", "重首模式", "重置模", "技分配", "技詭分配",
)
_PARAGON_BUTTON_KWS = (
    "全部返还", "全部退還", "返还全部", "退還全部",
    "refundall",
    "全部返", "全部還", "部返还", "部退還", "全部亟还",
)
_TAB_ABILITY_KWS = (
    "技能树", "技能樹", "巅峰", "巔峰", "垴峰", "能树", "技能挝",
    "skilltree", "paragon",
    "可用点数", "可用點數", "availablepoints", "available",
)
_SPENT_KWS = (
    "已花费", "已花費", "已花", "巳花", "也花",
    "pointsspent", "spent",
)
_ABILITIES_HDR_KWS = ("能力", "abilities")
_CHARACTER_HDR_KWS = ("角色", "character")
_TALISMAN_BAG_KWS = ("护身符", "護身符", "talisman", "charm")
_EQUIP_BAG_KWS = (
    "装备", "裝備", "equipment",
    "镶嵌物", "鑲嵌物", "socketable",
    "消耗品", "consumable",
    "地城钥匙", "地城鑰匙", "钥匙", "鑰匙", "dungeonkey",
)
_MERCENARY_HDR_KWS = (
    "雇佣兵", "僱傭兵", "佣兵", "傭兵",
    "mercenaries", "mercenary",
)
_MERCENARY_SKILL_TAB_KWS = (
    "技能", "skills", "skill",
)
_MERCENARY_RAPPORT_KWS = (
    "默契度", "默契", "rapport",
)
_REINFORCEMENT_KWS = (
    "援兵", "援军", "援軍", "後援", "后援",
    "reinforcement", "reinforcements",
    "选择一项技能", "選擇一項技能", "选择时机", "選擇時機", "selectopportunity", "selectaskill",
)
_MERCENARY_NAME_KWS = (
    "拉赫尔", "拉海尔", "raheir",
    "瓦尔亚纳", "瓦里安娜", "瓦爾亞納", "varyana",
    "奥德金", "奥尔德金", "奧德金", "aldkin",
    "苏波", "蘇波", "subo",
)
_ACTIVITIES_HDR_KWS = (
    "活动", "活動", "activities", "activity",
)
_WARPLAN_HDR_KWS = (
    "战争计划", "戰爭計畫", "战争规划",
    "warplans", "warplan",
    "战争计划战术", "戰爭計畫戰術", "warplantactics",
    "泰瑞尔的恩惠", "泰瑞爾的恩惠", "tyraelsboons",
)
_WARPLAN_TREE_KWS = (
    "战争计划战术", "戰爭計畫戰術", "warplantactics",
    "秘语之树", "秘語之樹", "treeofwhispers",
    "梦魇地下城", "夢魘地下城", "nightmaredungeons",
    "地狱狂潮", "地獄狂潮", "helltide",
    "幽暗之城", "theundercity", "undercity",
    "巢穴首领", "巢穴首領", "lairbosses",
    "炼狱魔潮", "煉獄魔潮", "infernalhordes",
    "魔渊", "魔淵", "thepit",
    "泰瑞尔的恩惠", "泰瑞爾的恩惠", "tyraelsboons",
)

_PAGE_WATCH_ROIS = {
    "full_skill": ("fs_top", "fs_left", "fs_bot"),
    "full_paragon": ("fs_top", "fs_left", "fs_bot"),
    "sidebar_skill": ("sb_hdr", "sb_bot"),
    "sidebar_paragon": ("sb_hdr", "sb_bot"),
    "sidebar_equip": ("sb_hdr", "sb_bag"),
    "sidebar_talisman": ("sb_hdr", "sb_bag"),
    "sidebar_other": ("sb_hdr", "sb_bag", "sb_bot"),
    "sidebar_mercenary_overview": ("sb_hdr", "sb_sub"),
    "sidebar_mercenary_skills": ("sb_hdr", "sb_sub"),
    "sidebar_mercenary_reinforcement": ("sb_hdr", "sb_sub"),
    "sidebar_warplan": ("sb_hdr", "sb_sub"),
    "mercenary_skills": ("fs_top", "fs_title"),
    "mercenary_reinforcement": ("fs_top", "fs_title"),
    "warplan": ("fs_top", "fs_title", "fs_left"),
}

_STRIP_RE = re.compile(r"[\s·•:：,，.。/\\|_\-\[\](){}<>《》「」【】'\"`~!?！？@]+")


def normalize_ocr_text(text):
    """Strip whitespace/punctuation and fold ASCII to lowercase for resilient keyword matching."""
    if not text:
        return ""
    return _STRIP_RE.sub("", str(text)).casefold()


def _has_any(text, keywords):
    return bool(text) and any(kw in text for kw in keywords)


def classify_ocr_texts(raw_texts):
    """Classify the active Diablo IV page from ROI OCR text snippets.

    Returns one of:
    - ``"full_paragon"``, ``"full_skill"``
    - ``"sidebar_paragon"``, ``"sidebar_skill"``
    - ``"sidebar_talisman"``, ``"sidebar_equip"``
    - ``"sidebar_other"`` (non-Character sidebar guard, e.g. Abilities header)
    - ``None`` (undecided; defer to fast color/geometry detectors)
    """
    fs_top = normalize_ocr_text(raw_texts.get("fs_top", ""))
    fs_title = normalize_ocr_text(raw_texts.get("fs_title", ""))
    fs_left = normalize_ocr_text(raw_texts.get("fs_left", ""))
    fs_bot = normalize_ocr_text(raw_texts.get("fs_bot", ""))
    sb_hdr = normalize_ocr_text(raw_texts.get("sb_hdr", ""))
    sb_sub = normalize_ocr_text(raw_texts.get("sb_sub", ""))
    sb_bag = normalize_ocr_text(raw_texts.get("sb_bag", ""))
    sb_bot = normalize_ocr_text(raw_texts.get("sb_bot", ""))

    fs_context = _has_any(fs_top, _TAB_ABILITY_KWS) or _has_any(fs_left, _SPENT_KWS) or _has_any(fs_left, _TAB_ABILITY_KWS)
    if fs_context:
        if _has_any(fs_bot, _SKILL_BUTTON_KWS):
            return "full_skill"
        if _has_any(fs_bot, _PARAGON_BUTTON_KWS):
            return "full_paragon"

    sb_abilities = _has_any(sb_hdr, _ABILITIES_HDR_KWS) or _has_any(sb_hdr, _TAB_ABILITY_KWS)
    sb_has_skill_btn = _has_any(sb_bot, _SKILL_BUTTON_KWS)
    sb_has_para_btn = _has_any(sb_bot, _PARAGON_BUTTON_KWS)

    if sb_has_skill_btn and (sb_abilities or ("分配" in sb_bot and "模式" in sb_bot)):
        return "sidebar_skill"
    if sb_has_para_btn and (sb_abilities or not (_has_any(sb_bag, _EQUIP_BAG_KWS) or _has_any(sb_bag, _TALISMAN_BAG_KWS))):
        return "sidebar_paragon"

    # Right-sidebar War Plans ("活动" / Activities Shift+A) and Mercenaries ("雇佣兵" Shift+M).
    sb_hdr_sub = sb_hdr + sb_sub
    if not sb_abilities and not sb_has_skill_btn and not sb_has_para_btn:
        if (
            (_has_any(sb_hdr, _ACTIVITIES_HDR_KWS) and (_has_any(sb_sub, _WARPLAN_TREE_KWS) or _has_any(sb_sub, _TAB_ABILITY_KWS)))
            or _has_any(sb_hdr_sub, _WARPLAN_HDR_KWS)
        ):
            return "sidebar_warplan"
        if _has_any(sb_hdr, _MERCENARY_HDR_KWS) or (
            _has_any(sb_hdr, _MERCENARY_NAME_KWS) and _has_any(sb_sub, _MERCENARY_RAPPORT_KWS)
        ):
            if _has_any(sb_sub + sb_bag, _REINFORCEMENT_KWS):
                return "sidebar_mercenary_reinforcement"
            if _has_any(sb_sub, _MERCENARY_SKILL_TAB_KWS) or _has_any(sb_sub, _MERCENARY_RAPPORT_KWS):
                return "sidebar_mercenary_skills"
            return "sidebar_mercenary_overview"

    # Fullscreen fallback for Mercenaries & War Plans panels.
    hdr_all = fs_top + fs_title + fs_left
    if _has_any(hdr_all, _WARPLAN_HDR_KWS):
        return "warplan"
    if _has_any(hdr_all, _MERCENARY_HDR_KWS) or (
        _has_any(hdr_all, _REINFORCEMENT_KWS) and _has_any(hdr_all, _MERCENARY_NAME_KWS)
    ):
        if _has_any(hdr_all + fs_bot, _REINFORCEMENT_KWS):
            return "mercenary_reinforcement"
        return "mercenary_skills"

    # Bag titles sit on the left of the 3x11 bag header ("装备" / "护身符").
    # Restrict length so hovered item tooltip paragraphs never trigger bag classification.
    if not sb_abilities and not sb_has_skill_btn and not sb_has_para_btn and len(sb_bag) <= 18:
        if _has_any(sb_bag, _TALISMAN_BAG_KWS):
            return "sidebar_talisman"
        if _has_any(sb_bag, _EQUIP_BAG_KWS):
            return "sidebar_equip"

    if _has_any(sb_hdr, _ABILITIES_HDR_KWS) and not _has_any(sb_hdr, _CHARACTER_HDR_KWS):
        return "sidebar_other"
    return None


def roi_rects(width, height):
    """Return aspect-ratio-invariant pixel rectangles ``(x0, y0, x1, y1)`` for each OCR anchor."""
    def clamp(x0, y0, x1, y1):
        x0 = max(0, min(width, round(x0)))
        x1 = max(x0, min(width, round(x1)))
        y0 = max(0, min(height, round(y0)))
        y1 = max(y0, min(height, round(y1)))
        return x0, y0, x1, y1

    return {
        "fs_top": clamp(ability_x(width, height, .42, False), height * .005,
                        ability_x(width, height, .58, False), height * .075),
        "fs_title": clamp(ability_x(width, height, .20, False), height * .010,
                          ability_x(width, height, .80, False), height * .115),
        "fs_left": clamp(0, height * .060, height * .35, height * .220),
        "fs_bot": clamp(ability_x(width, height, .38, False), height * .890,
                        ability_x(width, height, .62, False), height * .995),
        "sb_hdr": clamp(width - height * .64, 0, width, height * .140),
        "sb_sub": clamp(width - height * .60, height * .115, width - height * .04, height * .240),
        "sb_bag": clamp(width - height * .63, height * .600, width - height * .32, height * .670),
        "sb_bot": clamp(width - height * .54, height * .930, width - height * .10, height * .998),
    }


def _is_dark_chrome(patch):
    if patch.size == 0 or patch.shape[0] < 4 or patch.shape[1] < 4:
        return False
    # Green channel stays low on dark stone and crimson buttons alike, while bright on gameplay/minimap.
    ch = patch[::2, ::2, 1]
    return float(ch.mean()) <= _DARK_CHROME_MAX_MEAN and float(np.median(ch)) <= _DARK_CHROME_MAX_MEDIAN


def has_dark_ui_chrome(frame, allow_fullscreen=True):
    """Cheaply check (~0.15ms) whether fullscreen or right-sidebar dark UI chrome is visible."""
    if frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 120 or frame.shape[1] < 160:
        return False
    h, w = frame.shape[:2]
    rects = roi_rects(w, h)
    names = ("fs_top", "sb_hdr", "sb_bag") if allow_fullscreen else ("sb_hdr", "sb_bag")
    for name in names:
        x0, y0, x1, y1 = rects[name]
        if _is_dark_chrome(frame[y0:y1, x0:x1]):
            return True
    return False


def _roi_fingerprint(patch):
    if patch.size == 0 or patch.shape[0] < 2 or patch.shape[1] < 2:
        return None
    return cv2.resize(patch[:, :, 1], (16, 6), interpolation=cv2.INTER_AREA).astype(np.int16)


def _fp_diff(first, second):
    if first is None or second is None or first.shape != second.shape:
        return 255.0
    return float(np.abs(first - second).mean())


def prep_ocr_crop(bgr_or_bgra, min_height=64):
    """Prepare a small UI crop for Windows OCR: suppress crimson fills, stretch dim text, cleanly 2x-upscale tiny crops."""
    ch = bgr_or_bgra[:, :, 1]
    p5, p99 = np.percentile(ch, (5, 99.5))
    if p99 - p5 > 12:
        ch = np.clip((ch.astype(np.float32) - p5) * (255.0 / (p99 - p5)), 0, 255).astype(np.uint8)
    # Use clean 2x upscaling only on genuinely small crops; fractional ~1.1x resampling blurs thin strokes.
    if ch.shape[0] < min_height:
        scale = 3.0 if ch.shape[0] * 2 < min_height else 2.0
        ch = cv2.resize(ch, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
    return cv2.cvtColor(ch, cv2.COLOR_GRAY2BGRA)


_ROI_MIN_H = {
    "fs_top": 64,
    "fs_title": 72,
    "fs_left": 96,
    "fs_bot": 80,
    "sb_hdr": 96,
    "sb_sub": 80,
    "sb_bag": 64,
    "sb_bot": 64,
}


class _GUID(ct.Structure):
    _fields_ = [
        ("Data1", ct.c_uint32),
        ("Data2", ct.c_uint16),
        ("Data3", ct.c_uint16),
        ("Data4", ct.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, text):
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class _WinRtOcrEngine:
    """Minimal pure-ctypes WinRT wrapper around ``Windows.Media.Ocr.OcrEngine``."""

    _IID_OCR_STATICS = "5BFFA85A-3384-3540-9940-699120D428A8"
    _IID_SB_STATICS = "DF0385DB-672F-4A9D-806E-C2442F343E86"
    _IID_BUF_FACTORY = "71AF914D-C10F-484B-BC50-14BC623B3A27"
    _IID_BUFFER_BYTE_ACCESS = "905A0FEF-BC53-11DF-8C49-001E4FC686DA"
    _IID_ASYNC_INFO = "00000036-0000-0000-C000-000000000046"

    def __init__(self):
        self.available = False
        self._combase = None
        self._ocr_statics = None
        self._engine = None
        self._sb_statics = None
        self._buf_factory = None
        self._iid_bba = None
        self._iid_async = None
        self._ro_inited = False
        if sys.platform != "win32":
            return
        try:
            self._init_winrt()
        except Exception:
            logging.debug("Windows OCR unavailable; using visual tab detectors only", exc_info=True)
            self.close()

    def _init_winrt(self):
        combase = ct.WinDLL("combase.dll")
        hstring = ct.c_void_p
        combase.RoInitialize.argtypes = [ct.c_int]
        combase.RoInitialize.restype = ct.c_long
        combase.RoUninitialize.argtypes = []
        combase.RoUninitialize.restype = None
        combase.WindowsCreateString.argtypes = [ct.c_wchar_p, ct.c_uint32, ct.POINTER(hstring)]
        combase.WindowsCreateString.restype = ct.c_long
        combase.WindowsDeleteString.argtypes = [hstring]
        combase.WindowsDeleteString.restype = ct.c_long
        combase.WindowsGetStringRawBuffer.argtypes = [hstring, ct.POINTER(ct.c_uint32)]
        combase.WindowsGetStringRawBuffer.restype = ct.c_wchar_p
        combase.RoGetActivationFactory.argtypes = [hstring, ct.POINTER(_GUID), ct.POINTER(ct.c_void_p)]
        combase.RoGetActivationFactory.restype = ct.c_long
        self._combase = combase

        hr = combase.RoInitialize(1)  # RO_INIT_MULTITHREADED
        # S_OK (0), S_FALSE (1), or RPC_E_CHANGED_MODE (-2147417850) are all usable.
        if hr in (0, 1):
            self._ro_inited = True
        elif hr != -2147417850:
            raise OSError(f"RoInitialize failed: {hr:#x}")

        self._iid_bba = _GUID.from_str(self._IID_BUFFER_BYTE_ACCESS)
        self._iid_async = _GUID.from_str(self._IID_ASYNC_INFO)
        self._ocr_statics = self._get_factory("Windows.Media.Ocr.OcrEngine", self._IID_OCR_STATICS)
        engine = ct.c_void_p()
        hr = self._vcall(self._ocr_statics, 10, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(engine))
        if hr != 0 or not engine.value:
            # Fallback to the first installed OCR recognizer language if user profile has none.
            engine = self._try_first_available_language()
        if not engine or not engine.value:
            raise RuntimeError("No Windows OCR recognizer language installed")
        self._engine = engine
        self._sb_statics = self._get_factory("Windows.Graphics.Imaging.SoftwareBitmap", self._IID_SB_STATICS)
        self._buf_factory = self._get_factory("Windows.Storage.Streams.Buffer", self._IID_BUF_FACTORY)
        self.available = True

    def _try_first_available_language(self):
        langs = ct.c_void_p()
        hr = self._vcall(self._ocr_statics, 7, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(langs))
        if hr != 0 or not langs.value:
            return None
        try:
            count = ct.c_uint32(0)
            if self._vcall(langs, 7, ct.c_long, [ct.POINTER(ct.c_uint32)], ct.byref(count)) != 0 or count.value == 0:
                return None
            lang = ct.c_void_p()
            if self._vcall(langs, 6, ct.c_long, [ct.c_uint32, ct.POINTER(ct.c_void_p)], 0, ct.byref(lang)) != 0:
                return None
            try:
                engine = ct.c_void_p()
                hr = self._vcall(
                    self._ocr_statics, 9, ct.c_long,
                    [ct.c_void_p, ct.POINTER(ct.c_void_p)], lang, ct.byref(engine),
                )
                return engine if hr == 0 and engine.value else None
            finally:
                self._release(lang)
        finally:
            self._release(langs)

    @staticmethod
    def _vcall(obj, index, restype, argtypes, *args):
        vtbl = ct.cast(ct.cast(obj, ct.POINTER(ct.c_void_p))[0], ct.POINTER(ct.c_void_p))
        return ct.WINFUNCTYPE(restype, ct.c_void_p, *argtypes)(vtbl[index])(obj, *args)

    def _release(self, obj):
        if obj and getattr(obj, "value", obj):
            try:
                self._vcall(obj, 2, ct.c_ulong, [])
            except Exception:
                pass

    def _qi(self, obj, iid):
        out = ct.c_void_p()
        hr = self._vcall(obj, 0, ct.c_long, [ct.POINTER(_GUID), ct.POINTER(ct.c_void_p)], ct.byref(iid), ct.byref(out))
        if hr != 0 or not out.value:
            raise OSError(f"QueryInterface failed: {hr:#x}")
        return out

    def _get_factory(self, class_name, iid_str):
        hs = ct.c_void_p()
        hr = self._combase.WindowsCreateString(class_name, len(class_name), ct.byref(hs))
        if hr != 0:
            raise OSError(f"WindowsCreateString failed: {hr:#x}")
        out = ct.c_void_p()
        try:
            iid = _GUID.from_str(iid_str)
            hr = self._combase.RoGetActivationFactory(hs, ct.byref(iid), ct.byref(out))
            if hr != 0 or not out.value:
                raise OSError(f"RoGetActivationFactory({class_name}) failed: {hr:#x}")
            return out
        finally:
            self._combase.WindowsDeleteString(hs)

    def recognize_bgra(self, bgra):
        """Return recognized plain text for a contiguous uint8 BGRA image."""
        if not self.available or bgra is None or bgra.ndim != 3 or bgra.shape[2] != 4:
            return ""
        h, w = bgra.shape[:2]
        if h < 4 or w < 4 or h > 4096 or w > 4096:
            return ""
        data = np.ascontiguousarray(bgra, dtype=np.uint8)
        nbytes = data.nbytes
        ibuf = bba = sbm = op = ainfo = res = None
        hs = ct.c_void_p()
        try:
            ibuf = ct.c_void_p()
            if self._vcall(self._buf_factory, 6, ct.c_long, [ct.c_uint32, ct.POINTER(ct.c_void_p)], nbytes, ct.byref(ibuf)) != 0:
                return ""
            if self._vcall(ibuf, 8, ct.c_long, [ct.c_uint32], nbytes) != 0:
                return ""
            bba = self._qi(ibuf, self._iid_bba)
            ptr = ct.c_void_p()
            if self._vcall(bba, 3, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(ptr)) != 0 or not ptr.value:
                return ""
            ct.memmove(ptr.value, data.ctypes.data, nbytes)
            self._release(bba)
            bba = None

            sbm = ct.c_void_p()
            if self._vcall(
                self._sb_statics, 9, ct.c_long,
                [ct.c_void_p, ct.c_int32, ct.c_int32, ct.c_int32, ct.POINTER(ct.c_void_p)],
                ibuf, 87, w, h, ct.byref(sbm),
            ) != 0:
                return ""
            self._release(ibuf)
            ibuf = None

            op = ct.c_void_p()
            if self._vcall(self._engine, 6, ct.c_long, [ct.c_void_p, ct.POINTER(ct.c_void_p)], sbm, ct.byref(op)) != 0:
                return ""
            self._release(sbm)
            sbm = None

            ainfo = self._qi(op, self._iid_async)
            status = ct.c_int32(0)
            deadline = time.monotonic() + _OCR_ASYNC_TIMEOUT_SECONDS
            while True:
                if self._vcall(ainfo, 7, ct.c_long, [ct.POINTER(ct.c_int32)], ct.byref(status)) != 0:
                    return ""
                if status.value != 0:
                    break
                if time.monotonic() >= deadline:
                    return ""
                time.sleep(0.0005)
            self._release(ainfo)
            ainfo = None
            if status.value != 1:
                return ""

            res = ct.c_void_p()
            if self._vcall(op, 8, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(res)) != 0 or not res.value:
                return ""
            if self._vcall(res, 8, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(hs)) != 0 or not hs.value:
                return ""
            length = ct.c_uint32(0)
            return self._combase.WindowsGetStringRawBuffer(hs, ct.byref(length)) or ""
        except Exception:
            return ""
        finally:
            if hs.value and self._combase is not None:
                self._combase.WindowsDeleteString(hs)
            for obj in (res, ainfo, op, sbm, bba, ibuf):
                self._release(obj)

    def close(self):
        self.available = False
        for attr in ("_engine", "_sb_statics", "_buf_factory", "_ocr_statics"):
            self._release(getattr(self, attr, None))
            setattr(self, attr, None)
        if self._ro_inited and self._combase is not None:
            try:
                self._combase.RoUninitialize()
            except Exception:
                pass
            self._ro_inited = False


class PageOcrTracker:
    """Asynchronous, fingerprint-cached OCR page lock for Diablo IV panels."""

    def __init__(self, engine_factory=_WinRtOcrEngine):
        self._engine_factory = engine_factory
        self._engine = None
        self._engine_initialized = False
        self._disabled = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="page-ocr")
        self._pending = None
        self.reset()

    @property
    def has_lock(self):
        return self._page is not None or self._pending is not None

    @property
    def last_texts(self):
        return dict(self._texts)

    def reset(self):
        self._generation = object()
        self._page = None
        self._texts = {}
        self._page_fps = None
        self._neg_fps = None
        self._neg_keys = ()
        self._last_fps = None
        self._next_submit = 0.0

    def close(self):
        self._generation = object()
        if self._engine_initialized:
            try:
                self._executor.submit(self._close_engine).result(timeout=1.0)
            except Exception:
                pass
        self._executor.shutdown(wait=False, cancel_futures=True)

    def _close_engine(self):
        if self._engine is not None:
            self._engine.close()
            self._engine = None

    def _ensure_engine(self):
        if not self._engine_initialized:
            self._engine_initialized = True
            self._engine = self._engine_factory()
        return self._engine

    def _run_job(self, fs_crops, sb_crops):
        engine = self._ensure_engine()
        if engine is None or not engine.available:
            return False, None, {}
        texts = {}
        if fs_crops:
            for name, crop in fs_crops.items():
                texts[name] = engine.recognize_bgra(prep_ocr_crop(crop, _ROI_MIN_H[name]))
            page = classify_ocr_texts(texts)
            if page in ("full_skill", "full_paragon", "mercenary_skills", "mercenary_reinforcement", "warplan"):
                return True, page, texts
        if sb_crops:
            for name, crop in sb_crops.items():
                texts[name] = engine.recognize_bgra(prep_ocr_crop(crop, _ROI_MIN_H[name]))
        return True, classify_ocr_texts(texts), texts

    def _extract_state(self, frame):
        h, w = frame.shape[:2]
        rects = roi_rects(w, h)
        patches = {}
        fps = {}
        for name, (x0, y0, x1, y1) in rects.items():
            patch = frame[y0:y1, x0:x1]
            patches[name] = patch
            fps[name] = _roi_fingerprint(patch)
        return patches, fps

    def classify_sync(self, frame):
        """Synchronously classify a single frame via the OCR worker (for tests/diagnostics)."""
        if frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 120 or frame.shape[1] < 160:
            return None
        patches, _ = self._extract_state(frame)
        fs_dark = _is_dark_chrome(patches["fs_top"])
        sb_dark = _is_dark_chrome(patches["sb_hdr"]) or _is_dark_chrome(patches["sb_bag"])
        if not fs_dark and not sb_dark:
            return None
        fs_crops = {k: patches[k].copy() for k in ("fs_top", "fs_title", "fs_left", "fs_bot")} if fs_dark else {}
        sb_crops = {k: patches[k].copy() for k in ("sb_hdr", "sb_sub", "sb_bag", "sb_bot")} if sb_dark else {}
        ok, page, _texts = self._executor.submit(self._run_job, fs_crops, sb_crops).result(timeout=2.0)
        return page if ok else None

    def update(self, frame, now, allow_fullscreen=True):
        """Return the active OCR-locked page name or ``None``, without blocking the main loop."""
        if self._disabled or frame is None or getattr(frame, "ndim", 0) < 3 or frame.shape[0] < 120 or frame.shape[1] < 160:
            return None

        patches, fps = self._extract_state(frame)

        # Collect any completed background OCR result first.
        if self._pending is not None and self._pending[0].done():
            future, generation, job_fps, job_keys = self._pending
            self._pending = None
            try:
                ok, page, texts = future.result()
            except Exception:
                ok, page, texts = True, None, {}
            if not ok:
                self._disabled = True
                self._page = None
                self._texts = {}
                self._page_fps = None
                self._neg_fps = None
                self._neg_keys = ()
                return None
            if generation is self._generation:
                if page is not None:
                    watch = _PAGE_WATCH_ROIS.get(page, tuple(fps))
                    still_matches = all(_fp_diff(job_fps.get(k), fps.get(k)) <= _FP_KEEP_MEAN for k in watch)
                    if still_matches:
                        self._page = page
                        self._texts = texts
                        self._page_fps = job_fps
                        self._neg_fps = None
                        self._neg_keys = ()
                    else:
                        self._page = None
                        self._texts = {}
                        self._page_fps = None
                else:
                    self._page = None
                    self._texts = {}
                    self._page_fps = None
                    self._neg_fps = job_fps
                    self._neg_keys = job_keys
                    self._next_submit = max(self._next_submit, now + _OCR_NEG_COOLDOWN_SECONDS)

        fs_dark = allow_fullscreen and _is_dark_chrome(patches["fs_top"])
        sb_dark = _is_dark_chrome(patches["sb_hdr"]) or _is_dark_chrome(patches["sb_bag"])
        if not fs_dark and not sb_dark:
            # Bright gameplay / world map: clear any stale page lock and do zero OCR work.
            self._page = None
            self._texts = {}
            self._page_fps = None
            self._neg_fps = None
            self._neg_keys = ()
            self._last_fps = fps
            return None

        # Verify whether our existing page lock's anchor chrome is still intact.
        if self._page is not None and self._page_fps is not None:
            if not allow_fullscreen and self._page in ("full_skill", "full_paragon", "mercenary_skills", "mercenary_reinforcement", "warplan"):
                self._page = None
                self._texts = {}
                self._page_fps = None
            else:
                watch = _PAGE_WATCH_ROIS.get(self._page, tuple(fps))
                if all(_fp_diff(self._page_fps.get(k), fps.get(k)) <= _FP_KEEP_MEAN for k in watch):
                    self._last_fps = fps
                    return self._page
                # Relevant UI chrome changed (panel closed or tab switched): drop stale lock immediately.
                self._page = None
                self._texts = {}
                self._page_fps = None

        # Only require static chrome on non-scrolling anchor strips (sb_bag overlaps the
        # Paragon/Skill canvas when Abilities is open, so watch sb_hdr+sb_bot when sb_hdr is dark).
        stable_keys = []
        candidate_keys = []
        if fs_dark:
            stable_keys.extend(("fs_top", "fs_bot"))
            candidate_keys.extend(("fs_top", "fs_left", "fs_bot"))
        if sb_dark:
            if _is_dark_chrome(patches["sb_hdr"]):
                stable_keys.extend(("sb_hdr", "sb_sub", "sb_bot"))
            else:
                stable_keys.append("sb_bag")
            candidate_keys.extend(("sb_hdr", "sb_sub", "sb_bag", "sb_bot"))

        prev_fps = self._last_fps
        self._last_fps = fps
        if self._pending is None and now >= self._next_submit and prev_fps is not None:
            stable = all(_fp_diff(prev_fps.get(k), fps.get(k)) <= _FP_STABLE_MEAN for k in stable_keys)
            already_checked = (
                self._neg_fps is not None
                and self._neg_keys
                and all(_fp_diff(self._neg_fps.get(k), fps.get(k)) <= _FP_KEEP_MEAN for k in self._neg_keys)
            )
            if stable and not already_checked:
                fs_crops = {k: patches[k].copy() for k in ("fs_top", "fs_title", "fs_left", "fs_bot")} if fs_dark else {}
                sb_crops = {k: patches[k].copy() for k in ("sb_hdr", "sb_sub", "sb_bag", "sb_bot")} if sb_dark else {}
                future = self._executor.submit(self._run_job, fs_crops, sb_crops)
                self._pending = (future, self._generation, fps, tuple(stable_keys))
                self._next_submit = now + _OCR_COOLDOWN_SECONDS

        return self._page
