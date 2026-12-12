"""Native Windows.Media.Ocr wrapper using pure ctypes WinRT COM calls."""
import ctypes as ct
from ctypes import wintypes as wt
import logging
import re
import threading
import time
import uuid

import cv2
import numpy as np

COMBASE = ct.WinDLL("combase", use_last_error=True)

RO_INIT_MULTITHREADED = 1
BITMAP_PIXEL_FORMAT_BGRA8 = 87
ASYNC_STATUS_STARTED = 0
ASYNC_STATUS_COMPLETED = 1

IID_IBUFFER = "905A0FE0-BC53-11DF-8C49-001E4FC686DA"
IID_IBUFFER_BYTE_ACCESS = "905A0FEF-BC53-11DF-8C49-001E4FC686DA"
IID_IBUFFER_FACTORY = "71AF914D-C10F-484B-BC50-14BC623B3A27"
IID_ISOFTWARE_BITMAP_STATICS = "DF0385DB-672F-4A9D-806E-C2442F343E86"
IID_IOCR_ENGINE_STATICS = "5BFFA85A-3384-3540-9940-699120D428A8"
IID_ILANGUAGE_FACTORY = "9B0252AC-0C27-44F8-B792-9793FB66C63E"
IID_IASYNC_INFO = "00000036-0000-0000-C000-000000000046"

_FULLWIDTH_MAP = str.maketrans("％．＋－（）：，．／！", "%.+-():,./!")


class GUID(ct.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ct.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, text):
        parsed = uuid.UUID(text)
        guid = cls()
        guid.Data1 = parsed.time_low
        guid.Data2 = parsed.time_mid
        guid.Data3 = parsed.time_hi_version
        guid.Data4 = (ct.c_ubyte * 8)(*parsed.bytes[8:])
        return guid


COMBASE.WindowsCreateString.argtypes = [wt.LPCWSTR, wt.UINT, ct.POINTER(ct.c_void_p)]
COMBASE.WindowsCreateString.restype = ct.c_long
COMBASE.WindowsDeleteString.argtypes = [ct.c_void_p]
COMBASE.WindowsDeleteString.restype = ct.c_long
COMBASE.WindowsGetStringRawBuffer.argtypes = [ct.c_void_p, ct.POINTER(wt.UINT)]
COMBASE.WindowsGetStringRawBuffer.restype = wt.LPCWSTR
COMBASE.RoInitialize.argtypes = [ct.c_int]
COMBASE.RoInitialize.restype = ct.c_long
COMBASE.RoUninitialize.argtypes = []
COMBASE.RoUninitialize.restype = None
COMBASE.RoGetActivationFactory.argtypes = [ct.c_void_p, ct.POINTER(GUID), ct.POINTER(ct.c_void_p)]
COMBASE.RoGetActivationFactory.restype = ct.c_long


def _make_hstring(text):
    hs = ct.c_void_p()
    hr = COMBASE.WindowsCreateString(wt.LPCWSTR(text), len(text), ct.byref(hs))
    if hr != 0:
        raise OSError(f"WindowsCreateString failed: {hr:#x}")
    return hs


def _free_hstring(hs):
    if hs:
        COMBASE.WindowsDeleteString(hs)


def _hstring_to_str(hs):
    if not hs:
        return ""
    length = wt.UINT()
    ptr = COMBASE.WindowsGetStringRawBuffer(hs, ct.byref(length))
    return ct.wstring_at(ptr, length.value) if ptr else ""


def _vtbl_call(obj, idx, restype, argtypes, *args):
    vtbl = ct.cast(ct.cast(obj, ct.POINTER(ct.c_void_p))[0], ct.POINTER(ct.c_void_p))
    fn = ct.WINFUNCTYPE(restype, ct.c_void_p, *argtypes)(vtbl[idx])
    return fn(obj, *args)


def _qi(obj, iid_str):
    iid = GUID.from_str(iid_str)
    out = ct.c_void_p()
    hr = _vtbl_call(obj, 0, ct.c_long, [ct.POINTER(GUID), ct.POINTER(ct.c_void_p)], ct.byref(iid), ct.byref(out))
    if hr != 0:
        raise OSError(f"QueryInterface({iid_str}) failed: {hr:#x}")
    return out


def _release(obj):
    if obj:
        _vtbl_call(obj, 2, wt.ULONG, [])


def _activate_factory(class_name, iid_str):
    hs = _make_hstring(class_name)
    try:
        iid = GUID.from_str(iid_str)
        out = ct.c_void_p()
        hr = COMBASE.RoGetActivationFactory(hs, ct.byref(iid), ct.byref(out))
        if hr != 0:
            raise OSError(f"RoGetActivationFactory({class_name}) failed: {hr:#x}")
        return out
    finally:
        _free_hstring(hs)


def normalize_ocr_text(text):
    """Normalize Windows OCR spacing and fullwidth punctuation for CJK + English matching."""
    text = text.translate(_FULLWIDTH_MAP)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])", "", text)
    text = re.sub(r"(\d)\s*[·.]\s*(\d)", r"\1.\2", text)
    text = re.sub(r"(\d)\s*([.%])\s*", r"\1\2", text)
    text = re.sub(r"([+])\s+(\d)", r"\1\2", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


class WinOcrEngine:
    """Thread-affine Windows.Media.Ocr engine with reusable transfer buffer."""

    def __init__(self, preferred_languages=("zh-Hans-CN", "en-US")):
        self._preferred = tuple(preferred_languages)
        self._local = threading.local()
        self._lock = threading.Lock()
        self._disabled = False

    def _ensure_state(self):
        state = getattr(self._local, "state", None)
        if state is not None:
            return state
        hr = COMBASE.RoInitialize(RO_INIT_MULTITHREADED)
        # S_OK (0), S_FALSE (1), RPC_E_CHANGED_MODE (0x80010106) are all valid initialized states.
        if hr not in (0, 1, -2147417850):
            raise OSError(f"RoInitialize failed: {hr:#x}")
        ocr_statics = _activate_factory("Windows.Media.Ocr.OcrEngine", IID_IOCR_ENGINE_STATICS)
        engine = ct.c_void_p()
        try:
            _vtbl_call(ocr_statics, 10, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(engine))
            if not engine.value:
                lang_factory = _activate_factory("Windows.Globalization.Language", IID_ILANGUAGE_FACTORY)
                try:
                    for tag in self._preferred:
                        hs_tag = _make_hstring(tag)
                        lang = ct.c_void_p()
                        try:
                            _vtbl_call(lang_factory, 6, ct.c_long, [ct.c_void_p, ct.POINTER(ct.c_void_p)], hs_tag, ct.byref(lang))
                            if lang.value:
                                _vtbl_call(ocr_statics, 9, ct.c_long, [ct.c_void_p, ct.POINTER(ct.c_void_p)], lang, ct.byref(engine))
                        finally:
                            _release(lang)
                            _free_hstring(hs_tag)
                        if engine.value:
                            break
                finally:
                    _release(lang_factory)
        finally:
            _release(ocr_statics)
        if not engine.value:
            raise RuntimeError("No Windows OCR recognizer language available")
        buf_factory = _activate_factory("Windows.Storage.Streams.Buffer", IID_IBUFFER_FACTORY)
        bmp_statics = _activate_factory("Windows.Graphics.Imaging.SoftwareBitmap", IID_ISOFTWARE_BITMAP_STATICS)
        state = {
            "engine": engine,
            "buf_factory": buf_factory,
            "bmp_statics": bmp_statics,
            "ibuf": None,
            "ibuf_iface": None,
            "access": None,
            "ptr": None,
            "capacity": 0,
        }
        self._local.state = state
        return state

    def _get_buffer(self, state, needed):
        if state["capacity"] >= needed and state["ibuf_iface"] is not None:
            _vtbl_call(state["ibuf_iface"], 8, ct.c_long, [wt.UINT], needed)
            return state["ibuf_iface"], state["ptr"]
        for key in ("access", "ibuf_iface", "ibuf"):
            if state[key]:
                _release(state[key])
                state[key] = None
        cap = max(needed, 256 * 1024)
        ibuf = ct.c_void_p()
        hr = _vtbl_call(state["buf_factory"], 6, ct.c_long, [wt.UINT, ct.POINTER(ct.c_void_p)], cap, ct.byref(ibuf))
        if hr != 0:
            raise OSError(f"Buffer.Create failed: {hr:#x}")
        ibuf_iface = _qi(ibuf, IID_IBUFFER)
        _vtbl_call(ibuf_iface, 8, ct.c_long, [wt.UINT], needed)
        access = _qi(ibuf, IID_IBUFFER_BYTE_ACCESS)
        ptr = ct.c_void_p()
        hr = _vtbl_call(access, 3, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(ptr))
        if hr != 0:
            _release(access)
            _release(ibuf_iface)
            _release(ibuf)
            raise OSError(f"IBufferByteAccess.Buffer failed: {hr:#x}")
        state["ibuf"] = ibuf
        state["ibuf_iface"] = ibuf_iface
        state["access"] = access
        state["ptr"] = ptr.value
        state["capacity"] = cap
        return ibuf_iface, ptr.value

    def recognize_lines(self, image, upscale=None):
        """Run Windows OCR on a BGR or BGRA ndarray and return normalized lines."""
        if self._disabled or image is None or image.size == 0:
            return []
        if image.ndim == 2:
            bgra = cv2.cvtColor(image, cv2.COLOR_GRAY2BGRA)
        elif image.shape[2] == 3:
            bgra = cv2.cvtColor(image, cv2.COLOR_BGR2BGRA)
        else:
            bgra = image
        h, w = bgra.shape[:2]
        if upscale is None:
            upscale = 1.6 if (h < 360 or w < 520) else 1.0
        if upscale > 1.01:
            bgra = cv2.resize(bgra, (round(w * upscale), round(h * upscale)), interpolation=cv2.INTER_CUBIC)
            h, w = bgra.shape[:2]
        raw = np.ascontiguousarray(bgra).tobytes()
        try:
            with self._lock:
                state = self._ensure_state()
                ibuf_iface, ptr = self._get_buffer(state, len(raw))
                ct.memmove(ptr, raw, len(raw))
                sbmp = ct.c_void_p()
                hr = _vtbl_call(
                    state["bmp_statics"],
                    9,
                    ct.c_long,
                    [ct.c_void_p, ct.c_int, ct.c_int, ct.c_int, ct.POINTER(ct.c_void_p)],
                    ibuf_iface,
                    BITMAP_PIXEL_FORMAT_BGRA8,
                    w,
                    h,
                    ct.byref(sbmp),
                )
                if hr != 0:
                    raise OSError(f"CreateCopyFromBuffer failed: {hr:#x}")
                async_op = async_info = result = lines_vec = None
                try:
                    async_op = ct.c_void_p()
                    hr = _vtbl_call(state["engine"], 6, ct.c_long, [ct.c_void_p, ct.POINTER(ct.c_void_p)], sbmp, ct.byref(async_op))
                    if hr != 0:
                        raise OSError(f"RecognizeAsync failed: {hr:#x}")
                    async_info = _qi(async_op, IID_IASYNC_INFO)
                    status = ct.c_int(ASYNC_STATUS_STARTED)
                    deadline = time.monotonic() + 1.5
                    while status.value == ASYNC_STATUS_STARTED and time.monotonic() < deadline:
                        _vtbl_call(async_info, 7, ct.c_long, [ct.POINTER(ct.c_int)], ct.byref(status))
                        if status.value == ASYNC_STATUS_STARTED:
                            time.sleep(0.001)
                    if status.value != ASYNC_STATUS_COMPLETED:
                        return []
                    result = ct.c_void_p()
                    hr = _vtbl_call(async_op, 8, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(result))
                    if hr != 0 or not result.value:
                        return []
                    lines_vec = ct.c_void_p()
                    _vtbl_call(result, 6, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(lines_vec))
                    count = wt.UINT()
                    _vtbl_call(lines_vec, 7, ct.c_long, [ct.POINTER(wt.UINT)], ct.byref(count))
                    lines = []
                    for idx in range(count.value):
                        line_obj = ct.c_void_p()
                        _vtbl_call(lines_vec, 6, ct.c_long, [wt.UINT, ct.POINTER(ct.c_void_p)], idx, ct.byref(line_obj))
                        hs = ct.c_void_p()
                        try:
                            _vtbl_call(line_obj, 7, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(hs))
                            cleaned = normalize_ocr_text(_hstring_to_str(hs))
                            if cleaned:
                                lines.append(cleaned)
                        finally:
                            _free_hstring(hs)
                            _release(line_obj)
                    return lines
                finally:
                    _release(lines_vec)
                    _release(result)
                    _release(async_info)
                    _release(async_op)
                    _release(sbmp)
        except Exception:
            logging.warning("Windows OCR failed", exc_info=True)
            self._disabled = True
            return []

    def close(self):
        state = getattr(self._local, "state", None)
        if not state:
            return
        for key in ("access", "ibuf_iface", "ibuf", "bmp_statics", "buf_factory", "engine"):
            if state.get(key):
                _release(state[key])
                state[key] = None
        self._local.state = None
