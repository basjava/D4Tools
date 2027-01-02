"""Flicker-free Win32 capture (WGC + GDI fallback) and UpdateLayeredWindow + GDI+ overlay backend."""
import ctypes as ct
from ctypes import wintypes as wt
import logging
import math
import sys
import time
import uuid

import numpy as np

USER32 = ct.WinDLL("user32", use_last_error=True)
GDI32 = ct.WinDLL("gdi32", use_last_error=True)
KERNEL32 = ct.WinDLL("kernel32", use_last_error=True)
GDIPLUS = ct.WinDLL("gdiplus", use_last_error=True)
try:
    DWMAPI = ct.WinDLL("dwmapi", use_last_error=True)
except OSError:
    DWMAPI = None

DWMWA_EXTENDED_FRAME_BOUNDS = 9

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0
PIXEL_FORMAT_32BPP_PARGB = 0xE200B

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
OVERLAY_EX_STYLE = (
    WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
)

SW_HIDE = 0
SW_SHOWNA = 8
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
HWND_TOPMOST = wt.HWND(-1)
WDA_NONE = 0x00
WDA_EXCLUDEFROMCAPTURE = 0x11
ULW_ALPHA = 0x02
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01

WM_ERASEBKGND = 0x0014
WM_MOUSEACTIVATE = 0x0021
WM_NCHITTEST = 0x0084
HTTRANSPARENT = -1
MA_NOACTIVATE = 3
ERROR_CLASS_ALREADY_EXISTS = 1410

UNIT_PIXEL = 2
FONT_STYLE_BOLD = 1
SMOOTHING_ANTI_ALIAS = 4
TEXT_RENDERING_ANTI_ALIAS_GRID_FIT = 4
OVERLAY_CLASS_NAME = "D4ToolsLayeredOverlay"


def _bind(library, name, result, *arguments):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments
    return function


class BITMAPINFOHEADER(ct.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", wt.LONG),
        ("biHeight", wt.LONG),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", wt.LONG),
        ("biYPelsPerMeter", wt.LONG),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


class BLENDFUNCTION(ct.Structure):
    _fields_ = [
        ("BlendOp", wt.BYTE),
        ("BlendFlags", wt.BYTE),
        ("SourceConstantAlpha", wt.BYTE),
        ("AlphaFormat", wt.BYTE),
    ]


class SIZE(ct.Structure):
    _fields_ = [("cx", wt.LONG), ("cy", wt.LONG)]


class UPDATELAYEREDWINDOWINFO(ct.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hdcDst", wt.HDC),
        ("pptDst", ct.POINTER(wt.POINT)),
        ("psize", ct.POINTER(SIZE)),
        ("hdcSrc", wt.HDC),
        ("pptSrc", ct.POINTER(wt.POINT)),
        ("crKey", wt.DWORD),
        ("pblend", ct.POINTER(BLENDFUNCTION)),
        ("dwFlags", wt.DWORD),
        ("prcDirty", ct.POINTER(wt.RECT)),
    ]


class PointF(ct.Structure):
    _fields_ = [("X", ct.c_float), ("Y", ct.c_float)]


class RectF(ct.Structure):
    _fields_ = [
        ("X", ct.c_float),
        ("Y", ct.c_float),
        ("Width", ct.c_float),
        ("Height", ct.c_float),
    ]


class GdiplusStartupInput(ct.Structure):
    _fields_ = [
        ("GdiplusVersion", wt.UINT),
        ("DebugEventCallback", ct.c_void_p),
        ("SuppressBackgroundCodecs", wt.BOOL),
        ("SuppressExternalCodecs", wt.BOOL),
    ]


WNDPROC = ct.WINFUNCTYPE(ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSEXW(ct.Structure):
    _fields_ = [
        ("cbSize", wt.UINT),
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ct.c_int),
        ("cbWndExtra", ct.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
        ("hIconSm", wt.HICON),
    ]


_get_module_handle = _bind(KERNEL32, "GetModuleHandleW", wt.HINSTANCE, wt.LPCWSTR)
_def_window_proc = _bind(
    USER32, "DefWindowProcW", ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM
)
_register_class = _bind(USER32, "RegisterClassExW", wt.ATOM, ct.POINTER(WNDCLASSEXW))
_create_window = _bind(
    USER32,
    "CreateWindowExW",
    wt.HWND,
    wt.DWORD,
    wt.LPCWSTR,
    wt.LPCWSTR,
    wt.DWORD,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    wt.HWND,
    wt.HMENU,
    wt.HINSTANCE,
    wt.LPVOID,
)
_destroy_window = _bind(USER32, "DestroyWindow", wt.BOOL, wt.HWND)
_show_window = _bind(USER32, "ShowWindow", wt.BOOL, wt.HWND, ct.c_int)
_is_zoomed = _bind(USER32, "IsZoomed", wt.BOOL, wt.HWND)
_set_window_pos = _bind(
    USER32,
    "SetWindowPos",
    wt.BOOL,
    wt.HWND,
    wt.HWND,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    wt.UINT,
)
_set_display_affinity = _bind(
    USER32, "SetWindowDisplayAffinity", wt.BOOL, wt.HWND, wt.DWORD
)
_update_layered_window = _bind(
    USER32,
    "UpdateLayeredWindow",
    wt.BOOL,
    wt.HWND,
    wt.HDC,
    ct.POINTER(wt.POINT),
    ct.POINTER(SIZE),
    wt.HDC,
    ct.POINTER(wt.POINT),
    wt.DWORD,
    ct.POINTER(BLENDFUNCTION),
    wt.DWORD,
)
_update_layered_window_indirect = _bind(
    USER32,
    "UpdateLayeredWindowIndirect",
    wt.BOOL,
    wt.HWND,
    ct.POINTER(UPDATELAYEREDWINDOWINFO),
)
_dwm_get_window_attr = (
    _bind(DWMAPI, "DwmGetWindowAttribute", ct.c_long, wt.HWND, wt.DWORD, ct.c_void_p, wt.DWORD)
    if DWMAPI is not None else None
)
_get_dc = _bind(USER32, "GetDC", wt.HDC, wt.HWND)
_release_dc = _bind(USER32, "ReleaseDC", ct.c_int, wt.HWND, wt.HDC)
_create_compatible_dc = _bind(GDI32, "CreateCompatibleDC", wt.HDC, wt.HDC)
_delete_dc = _bind(GDI32, "DeleteDC", wt.BOOL, wt.HDC)
_create_dib_section = _bind(
    GDI32,
    "CreateDIBSection",
    wt.HBITMAP,
    wt.HDC,
    ct.POINTER(BITMAPINFOHEADER),
    wt.UINT,
    ct.POINTER(ct.c_void_p),
    wt.HANDLE,
    wt.DWORD,
)
_select_object = _bind(GDI32, "SelectObject", wt.HGDIOBJ, wt.HDC, wt.HGDIOBJ)
_delete_object = _bind(GDI32, "DeleteObject", wt.BOOL, wt.HGDIOBJ)
_bit_blt = _bind(
    GDI32,
    "BitBlt",
    wt.BOOL,
    wt.HDC,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    wt.HDC,
    ct.c_int,
    ct.c_int,
    wt.DWORD,
)
_gdi_flush = _bind(GDI32, "GdiFlush", wt.BOOL)

_gdip_startup = _bind(
    GDIPLUS,
    "GdiplusStartup",
    ct.c_int,
    ct.POINTER(ct.c_void_p),
    ct.POINTER(GdiplusStartupInput),
    ct.c_void_p,
)
_gdip_shutdown = _bind(GDIPLUS, "GdiplusShutdown", None, ct.c_void_p)
_gdip_bitmap_from_scan0 = _bind(
    GDIPLUS,
    "GdipCreateBitmapFromScan0",
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_int,
    ct.c_void_p,
    ct.POINTER(ct.c_void_p),
)
_gdip_graphics_from_image = _bind(
    GDIPLUS,
    "GdipGetImageGraphicsContext",
    ct.c_int,
    ct.c_void_p,
    ct.POINTER(ct.c_void_p),
)
_gdip_delete_graphics = _bind(GDIPLUS, "GdipDeleteGraphics", ct.c_int, ct.c_void_p)
_gdip_dispose_image = _bind(GDIPLUS, "GdipDisposeImage", ct.c_int, ct.c_void_p)
_gdip_set_smoothing = _bind(GDIPLUS, "GdipSetSmoothingMode", ct.c_int, ct.c_void_p, ct.c_int)
_gdip_set_text_hint = _bind(GDIPLUS, "GdipSetTextRenderingHint", ct.c_int, ct.c_void_p, ct.c_int)
_gdip_clear = _bind(GDIPLUS, "GdipGraphicsClear", ct.c_int, ct.c_void_p, wt.DWORD)
_gdip_create_pen = _bind(
    GDIPLUS, "GdipCreatePen1", ct.c_int, wt.DWORD, ct.c_float, ct.c_int, ct.POINTER(ct.c_void_p)
)
_gdip_delete_pen = _bind(GDIPLUS, "GdipDeletePen", ct.c_int, ct.c_void_p)
_gdip_create_brush = _bind(
    GDIPLUS, "GdipCreateSolidFill", ct.c_int, wt.DWORD, ct.POINTER(ct.c_void_p)
)
_gdip_delete_brush = _bind(GDIPLUS, "GdipDeleteBrush", ct.c_int, ct.c_void_p)
_gdip_draw_ellipse = _bind(
    GDIPLUS,
    "GdipDrawEllipse",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.c_float,
    ct.c_float,
    ct.c_float,
    ct.c_float,
)
_gdip_fill_ellipse = _bind(
    GDIPLUS,
    "GdipFillEllipse",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.c_float,
    ct.c_float,
    ct.c_float,
    ct.c_float,
)
_gdip_draw_rect = _bind(
    GDIPLUS,
    "GdipDrawRectangle",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.c_float,
    ct.c_float,
    ct.c_float,
    ct.c_float,
)
_gdip_fill_rect = _bind(
    GDIPLUS,
    "GdipFillRectangle",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.c_float,
    ct.c_float,
    ct.c_float,
    ct.c_float,
)
_gdip_draw_polygon = _bind(
    GDIPLUS,
    "GdipDrawPolygon",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.POINTER(PointF),
    ct.c_int,
)
_gdip_fill_polygon = _bind(
    GDIPLUS,
    "GdipFillPolygon",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.POINTER(PointF),
    ct.c_int,
    ct.c_int,
)
_gdip_draw_line = _bind(
    GDIPLUS,
    "GdipDrawLine",
    ct.c_int,
    ct.c_void_p,
    ct.c_void_p,
    ct.c_float,
    ct.c_float,
    ct.c_float,
    ct.c_float,
)
_gdip_create_font_family = _bind(
    GDIPLUS,
    "GdipCreateFontFamilyFromName",
    ct.c_int,
    wt.LPCWSTR,
    ct.c_void_p,
    ct.POINTER(ct.c_void_p),
)
_gdip_generic_sans = _bind(
    GDIPLUS, "GdipGetGenericFontFamilySansSerif", ct.c_int, ct.POINTER(ct.c_void_p)
)
_gdip_delete_font_family = _bind(GDIPLUS, "GdipDeleteFontFamily", ct.c_int, ct.c_void_p)
_gdip_create_font = _bind(
    GDIPLUS,
    "GdipCreateFont",
    ct.c_int,
    ct.c_void_p,
    ct.c_float,
    ct.c_int,
    ct.c_int,
    ct.POINTER(ct.c_void_p),
)
_gdip_delete_font = _bind(GDIPLUS, "GdipDeleteFont", ct.c_int, ct.c_void_p)
_gdip_generic_typographic = _bind(
    GDIPLUS, "GdipStringFormatGetGenericTypographic", ct.c_int, ct.POINTER(ct.c_void_p)
)
_gdip_delete_string_format = _bind(GDIPLUS, "GdipDeleteStringFormat", ct.c_int, ct.c_void_p)
_gdip_measure_string = _bind(
    GDIPLUS,
    "GdipMeasureString",
    ct.c_int,
    ct.c_void_p,
    wt.LPCWSTR,
    ct.c_int,
    ct.c_void_p,
    ct.POINTER(RectF),
    ct.c_void_p,
    ct.POINTER(RectF),
    ct.c_void_p,
    ct.c_void_p,
)
_gdip_draw_string = _bind(
    GDIPLUS,
    "GdipDrawString",
    ct.c_int,
    ct.c_void_p,
    wt.LPCWSTR,
    ct.c_int,
    ct.c_void_p,
    ct.POINTER(RectF),
    ct.c_void_p,
    ct.c_void_p,
)


def argb(color):
    """Convert a #RRGGBB or #AARRGGBB hex string to a 32-bit ARGB integer."""
    value = int(color[1:], 16)
    return value if len(color) == 9 else (0xFF000000 | value)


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


class _SizeInt32(ct.Structure):
    _fields_ = [("Width", ct.c_int32), ("Height", ct.c_int32)]


class _D3D11_TEXTURE2D_DESC(ct.Structure):
    _fields_ = [
        ("Width", ct.c_uint),
        ("Height", ct.c_uint),
        ("MipLevels", ct.c_uint),
        ("ArraySize", ct.c_uint),
        ("Format", ct.c_uint),
        ("SampleCount", ct.c_uint),
        ("SampleQuality", ct.c_uint),
        ("Usage", ct.c_uint),
        ("BindFlags", ct.c_uint),
        ("CPUAccessFlags", ct.c_uint),
        ("MiscFlags", ct.c_uint),
    ]


class _D3D11_BOX(ct.Structure):
    _fields_ = [
        ("left", ct.c_uint),
        ("top", ct.c_uint),
        ("front", ct.c_uint),
        ("right", ct.c_uint),
        ("bottom", ct.c_uint),
        ("back", ct.c_uint),
    ]


class _D3D11_MAPPED_SUBRESOURCE(ct.Structure):
    _fields_ = [
        ("pData", ct.c_void_p),
        ("RowPitch", ct.c_uint),
        ("DepthPitch", ct.c_uint),
    ]


class _WgcCapture:
    """Zero-stall GPU window capture via WinRT Windows.Graphics.Capture + D3D11.

    Captures only the target HWND (never our separate layered overlay, even when
    OBS capture is allowed) with border and cursor disabled. Automatically yields
    to GDI BitBlt on older Windows 10 builds where IsBorderRequired is unavailable
    or if the target window rejects capture.
    """

    _IID_DXGI_DEVICE = "54EC77FA-1377-44E6-8C32-88FD5F44C84C"
    _IID_DIRECT3D_DEVICE = "A37624AB-8D5F-4650-9D3E-9EAE3D9BC670"
    _IID_ITEM_INTEROP = "3628E81B-3CAC-4C60-B7F4-23CE0E0C3356"
    _IID_CAPTURE_ITEM = "79C3F95B-31F7-4EC2-A464-632EF5D30760"
    _IID_FRAME_POOL_STATICS2 = "589B103F-6BBC-5DF5-A991-02E28B3B66D5"
    _IID_SESSION2 = "2C39AE40-7D2E-5044-804E-8B6799D4CF9E"
    _IID_SESSION3 = "F2CDD966-22AE-5EA1-9596-3A289344C3BE"
    _IID_DXGI_ACCESS = "A9B3D012-3DF2-4EE3-B8D1-8695F457D3C1"
    _IID_TEXTURE2D = "6F15AAF2-D208-4E89-9AB4-489535D34F9C"
    _IID_CLOSABLE = "30D5A829-7FA4-4026-83BB-D75BAE4EA99E"
    _IS_X64 = sys.maxsize > 2**32

    def __init__(self):
        self.available = False
        self._initialized = False
        self._ro_inited = False
        self._combase = None
        self._d3d11 = None
        self._dev = None
        self._ctx = None
        self._winrt_dev = None
        self._interop = None
        self._pool_statics2 = None
        self._iid_item = None
        self._iid_dxgi_access = None
        self._iid_tex2d = None
        self._iid_closable = None
        self._iid_s2 = None
        self._iid_s3 = None

        self._hwnd = None
        self._item = None
        self._pool = None
        self._session = None
        self._pool_size = (0, 0)
        self._session_zoomed = None
        self._session_ext_size = (0, 0)
        self._staging = None
        self._staging_size = (0, 0)
        self._out_arr = None
        self._has_frame = False
        self._confirmed_nonblank = False
        self._blank_frames = 0
        self._last_client_key = None
        self._failed_hwnds = set()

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

    def _close_winrt(self, obj):
        if not obj or not getattr(obj, "value", obj):
            return
        try:
            closable = self._qi(obj, self._iid_closable)
            if closable:
                self._vcall(closable, 6, ct.c_long, [])
                self._release(closable)
        except Exception:
            pass

    def _qi(self, obj, iid):
        out = ct.c_void_p()
        hr = self._vcall(
            obj, 0, ct.c_long,
            [ct.POINTER(_GUID), ct.POINTER(ct.c_void_p)],
            ct.byref(iid), ct.byref(out),
        )
        return out if hr == 0 and out.value else None

    def _get_factory(self, class_name, iid_str):
        hs = ct.c_void_p()
        if self._combase.WindowsCreateString(class_name, len(class_name), ct.byref(hs)) != 0:
            return None
        out = ct.c_void_p()
        try:
            iid = _GUID.from_str(iid_str)
            hr = self._combase.RoGetActivationFactory(hs, ct.byref(iid), ct.byref(out))
            return out if hr == 0 and out.value else None
        finally:
            self._combase.WindowsDeleteString(hs)

    @classmethod
    def _pack_size(cls, width, height):
        if cls._IS_X64:
            return ct.c_uint64, ((int(height) & 0xFFFFFFFF) << 32) | (int(width) & 0xFFFFFFFF)
        return _SizeInt32, _SizeInt32(int(width), int(height))

    def _ensure_init(self):
        if self._initialized:
            return self.available
        self._initialized = True
        if sys.platform != "win32" or _dwm_get_window_attr is None:
            return False
        try:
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
            combase.RoGetActivationFactory.argtypes = [hstring, ct.POINTER(_GUID), ct.POINTER(ct.c_void_p)]
            combase.RoGetActivationFactory.restype = ct.c_long
            self._combase = combase

            hr = combase.RoInitialize(1)
            if hr in (0, 1):
                self._ro_inited = True
            elif hr != -2147417850:
                return False

            d3d11 = ct.WinDLL("d3d11.dll")
            d3d11.D3D11CreateDevice.argtypes = [
                ct.c_void_p, ct.c_int, ct.c_void_p, ct.c_uint, ct.c_void_p, ct.c_uint, ct.c_uint,
                ct.POINTER(ct.c_void_p), ct.POINTER(ct.c_uint32), ct.POINTER(ct.c_void_p),
            ]
            d3d11.D3D11CreateDevice.restype = ct.c_long
            d3d11.CreateDirect3D11DeviceFromDXGIDevice.argtypes = [ct.c_void_p, ct.POINTER(ct.c_void_p)]
            d3d11.CreateDirect3D11DeviceFromDXGIDevice.restype = ct.c_long
            self._d3d11 = d3d11

            dev = ct.c_void_p()
            ctx = ct.c_void_p()
            fl = ct.c_uint32()
            # D3D_DRIVER_TYPE_HARDWARE=1, D3D11_CREATE_DEVICE_BGRA_SUPPORT=0x20, D3D11_SDK_VERSION=7
            if d3d11.D3D11CreateDevice(None, 1, None, 0x20, None, 0, 7, ct.byref(dev), ct.byref(fl), ct.byref(ctx)) != 0:
                return False
            self._dev = dev
            self._ctx = ctx

            dxgi_dev = self._qi(dev, _GUID.from_str(self._IID_DXGI_DEVICE))
            if not dxgi_dev:
                self.close()
                return False
            insp = ct.c_void_p()
            hr = d3d11.CreateDirect3D11DeviceFromDXGIDevice(dxgi_dev, ct.byref(insp))
            self._release(dxgi_dev)
            if hr != 0 or not insp.value:
                self.close()
                return False
            winrt_dev = self._qi(insp, _GUID.from_str(self._IID_DIRECT3D_DEVICE))
            self._release(insp)
            if not winrt_dev:
                self.close()
                return False
            self._winrt_dev = winrt_dev

            self._interop = self._get_factory("Windows.Graphics.Capture.GraphicsCaptureItem", self._IID_ITEM_INTEROP)
            self._pool_statics2 = self._get_factory(
                "Windows.Graphics.Capture.Direct3D11CaptureFramePool", self._IID_FRAME_POOL_STATICS2
            )
            if not self._interop or not self._pool_statics2:
                self.close()
                return False

            self._iid_item = _GUID.from_str(self._IID_CAPTURE_ITEM)
            self._iid_dxgi_access = _GUID.from_str(self._IID_DXGI_ACCESS)
            self._iid_tex2d = _GUID.from_str(self._IID_TEXTURE2D)
            self._iid_closable = _GUID.from_str(self._IID_CLOSABLE)
            self._iid_s2 = _GUID.from_str(self._IID_SESSION2)
            self._iid_s3 = _GUID.from_str(self._IID_SESSION3)
            self.available = True
            return True
        except Exception:
            logging.debug("WGC initialization unavailable; falling back to GDI BitBlt", exc_info=True)
            self.close()
            return False

    def _release_staging(self):
        if self._staging:
            self._release(self._staging)
            self._staging = None
        self._staging_size = (0, 0)
        self._out_arr = None
        self._has_frame = False
        self._last_client_key = None

    def release_session(self):
        if self._session:
            self._close_winrt(self._session)
            self._release(self._session)
            self._session = None
        if self._pool:
            self._close_winrt(self._pool)
            self._release(self._pool)
            self._pool = None
        if self._item:
            self._release(self._item)
            self._item = None
        self._hwnd = None
        self._pool_size = (0, 0)
        self._session_zoomed = None
        self._session_ext_size = (0, 0)
        self._confirmed_nonblank = False
        self._blank_frames = 0
        self._release_staging()

    def _ensure_session(self, hwnd, zoomed=None, ext_size=(0, 0)):
        if self._hwnd == hwnd and self._session is not None and self._pool is not None:
            return True
        self.release_session()
        if hwnd in self._failed_hwnds:
            return False
        item = ct.c_void_p()
        hr = self._vcall(
            self._interop, 3, ct.c_long,
            [wt.HWND, ct.POINTER(_GUID), ct.POINTER(ct.c_void_p)],
            hwnd, ct.byref(self._iid_item), ct.byref(item),
        )
        if hr != 0 or not item.value:
            self._failed_hwnds.add(hwnd)
            return False
        sz = _SizeInt32()
        if self._vcall(item, 7, ct.c_long, [ct.POINTER(_SizeInt32)], ct.byref(sz)) != 0 or sz.Width <= 0 or sz.Height <= 0:
            self._release(item)
            return False
        size_type, size_val = self._pack_size(sz.Width, sz.Height)
        pool = ct.c_void_p()
        hr = self._vcall(
            self._pool_statics2, 6, ct.c_long,
            [ct.c_void_p, ct.c_int32, ct.c_int32, size_type, ct.POINTER(ct.c_void_p)],
            self._winrt_dev, 87, 2, size_val, ct.byref(pool),
        )
        if hr != 0 or not pool.value:
            self._release(item)
            self._failed_hwnds.add(hwnd)
            return False
        session = ct.c_void_p()
        hr = self._vcall(pool, 10, ct.c_long, [ct.c_void_p, ct.POINTER(ct.c_void_p)], item, ct.byref(session))
        if hr != 0 or not session.value:
            self._close_winrt(pool)
            self._release(pool)
            self._release(item)
            self._failed_hwnds.add(hwnd)
            return False

        # Require borderless WGC support (Win11 / Win10 21H2+) so we never draw a yellow border.
        s3 = self._qi(session, self._iid_s3)
        border_ok = bool(s3 and self._vcall(s3, 7, ct.c_long, [ct.c_ubyte], 0) == 0)
        self._release(s3)
        if not border_ok:
            self._close_winrt(session)
            self._release(session)
            self._close_winrt(pool)
            self._release(pool)
            self._release(item)
            self.available = False
            return False

        s2 = self._qi(session, self._iid_s2)
        if s2:
            self._vcall(s2, 7, ct.c_long, [ct.c_ubyte], 0)
            self._release(s2)

        if self._vcall(session, 6, ct.c_long, []) != 0:
            self._close_winrt(session)
            self._release(session)
            self._close_winrt(pool)
            self._release(pool)
            self._release(item)
            self._failed_hwnds.add(hwnd)
            return False

        self._hwnd = hwnd
        self._item = item
        self._pool = pool
        self._session = session
        self._pool_size = (sz.Width, sz.Height)
        self._session_zoomed = zoomed
        self._session_ext_size = ext_size
        return True

    def _ensure_staging(self, width, height):
        if self._staging is not None and self._staging_size == (width, height) and self._out_arr is not None:
            return True
        self._release_staging()
        # DXGI_FORMAT_B8G8R8A8_UNORM=87, D3D11_USAGE_STAGING=3, D3D11_CPU_ACCESS_READ=0x20000
        sdesc = _D3D11_TEXTURE2D_DESC(width, height, 1, 1, 87, 1, 0, 3, 0, 0x20000, 0)
        staging = ct.c_void_p()
        hr = self._vcall(
            self._dev, 5, ct.c_long,
            [ct.POINTER(_D3D11_TEXTURE2D_DESC), ct.c_void_p, ct.POINTER(ct.c_void_p)],
            ct.byref(sdesc), None, ct.byref(staging),
        )
        if hr != 0 or not staging.value:
            return False
        self._staging = staging
        self._staging_size = (width, height)
        self._out_arr = np.empty((height, width, 4), dtype=np.uint8)
        return True

    def _recreate_pool(self, width, height):
        size_type, size_val = self._pack_size(width, height)
        hr = self._vcall(
            self._pool, 6, ct.c_long,
            [ct.c_void_p, ct.c_int32, ct.c_int32, size_type],
            self._winrt_dev, 87, 2, size_val,
        )
        if hr == 0:
            self._pool_size = (width, height)
            return True
        return False

    def grab(self, hwnd, left, top, width, height):
        """Return ``(array, changed)`` for client rect of ``hwnd``, or ``(None, False)`` to fall back."""
        if not hwnd or not self._ensure_init():
            return None, False

        ext = wt.RECT()
        if _dwm_get_window_attr(hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ct.byref(ext), ct.sizeof(ext)) != 0:
            return None, False
        dx = int(left - ext.left)
        dy = int(top - ext.top)
        if dx < 0 or dy < 0:
            return None, False

        # Windows 11 WGC caches the window's maximized/restored frame border origin inside
        # GraphicsCaptureItem; merely calling FramePool.Recreate() after maximize/restore leaves
        # captured frames permanently shifted by the maximize border thickness (~2x13px at 200% DPI).
        # Recreate the WGC session cleanly whenever IsZoomed or extended window dimensions change.
        zoomed = bool(_is_zoomed(hwnd))
        ext_size = (int(ext.right - ext.left), int(ext.bottom - ext.top))
        if self._hwnd == hwnd and (zoomed != self._session_zoomed or ext_size != self._session_ext_size):
            self.release_session()

        if not self._ensure_session(hwnd, zoomed=zoomed, ext_size=ext_size):
            return None, False

        # Drain queued frames so we always read the freshest GPU frame with zero queue latency.
        latest = None
        for _ in range(8):
            nxt = ct.c_void_p()
            hr = self._vcall(self._pool, 7, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(nxt))
            if hr != 0 or not nxt.value:
                break
            if latest is not None:
                self._close_winrt(latest)
                self._release(latest)
            latest = nxt

        # Wait briefly on a brand-new session for the first DWM frame to arrive.
        if latest is None and not self._has_frame:
            for _ in range(10):
                time.sleep(0.002)
                nxt = ct.c_void_p()
                hr = self._vcall(self._pool, 7, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(nxt))
                if hr == 0 and nxt.value:
                    latest = nxt
                    break

        client_key = (hwnd, dx, dy, width, height)
        if latest is None:
            if self._has_frame and self._last_client_key == client_key and self._out_arr is not None:
                return self._out_arr, False
            return None, False

        surf = dxgi_access = tex = None
        try:
            csz = _SizeInt32()
            if self._vcall(latest, 8, ct.c_long, [ct.POINTER(_SizeInt32)], ct.byref(csz)) == 0:
                if csz.Width > 0 and csz.Height > 0 and (csz.Width, csz.Height) != self._pool_size:
                    self._recreate_pool(csz.Width, csz.Height)

            surf = ct.c_void_p()
            if self._vcall(latest, 6, ct.c_long, [ct.POINTER(ct.c_void_p)], ct.byref(surf)) != 0 or not surf.value:
                return None, False
            dxgi_access = self._qi(surf, self._iid_dxgi_access)
            if not dxgi_access:
                return None, False
            tex = ct.c_void_p()
            if self._vcall(
                dxgi_access, 3, ct.c_long,
                [ct.POINTER(_GUID), ct.POINTER(ct.c_void_p)],
                ct.byref(self._iid_tex2d), ct.byref(tex),
            ) != 0 or not tex.value:
                return None, False

            desc = _D3D11_TEXTURE2D_DESC()
            self._vcall(tex, 10, None, [ct.POINTER(_D3D11_TEXTURE2D_DESC)], ct.byref(desc))
            if desc.Width < dx + width or desc.Height < dy + height:
                return None, False
            if not self._ensure_staging(width, height):
                return None, False

            box = _D3D11_BOX(dx, dy, 0, dx + width, dy + height, 1)
            # ID3D11DeviceContext::CopySubresourceRegion = vtable 46
            self._vcall(
                self._ctx, 46, None,
                [ct.c_void_p, ct.c_uint, ct.c_uint, ct.c_uint, ct.c_uint,
                 ct.c_void_p, ct.c_uint, ct.POINTER(_D3D11_BOX)],
                self._staging, 0, 0, 0, 0, tex, 0, ct.byref(box),
            )
            mapped = _D3D11_MAPPED_SUBRESOURCE()
            # ID3D11DeviceContext::Map = 14 (D3D11_MAP_READ=1), Unmap = 15
            hr = self._vcall(
                self._ctx, 14, ct.c_long,
                [ct.c_void_p, ct.c_uint, ct.c_uint, ct.c_uint, ct.POINTER(_D3D11_MAPPED_SUBRESOURCE)],
                self._staging, 0, 1, 0, ct.byref(mapped),
            )
            if hr != 0 or not mapped.pData:
                return None, False
            try:
                row_bytes = width * 4
                if mapped.RowPitch == row_bytes:
                    ct.memmove(self._out_arr.ctypes.data, mapped.pData, row_bytes * height)
                else:
                    src = np.ctypeslib.as_array(
                        (ct.c_uint8 * (mapped.RowPitch * height)).from_address(mapped.pData)
                    ).reshape((height, mapped.RowPitch))
                    np.copyto(self._out_arr.view(np.uint8).reshape((height, row_bytes)), src[:, :row_bytes])
            finally:
                self._vcall(self._ctx, 15, None, [ct.c_void_p, ct.c_uint], self._staging, 0)

            if not self._confirmed_nonblank:
                if bool(self._out_arr[::32, ::32, :3].any()):
                    self._confirmed_nonblank = True
                else:
                    self._blank_frames += 1
                    if self._blank_frames >= 15:
                        self._failed_hwnds.add(hwnd)
                        self.release_session()
                    return None, False

            self._has_frame = True
            self._last_client_key = client_key
            return self._out_arr, True
        except Exception:
            logging.debug("WGC frame grab failed; falling back to GDI", exc_info=True)
            self.release_session()
            return None, False
        finally:
            self._release(tex)
            self._release(dxgi_access)
            self._release(surf)
            self._close_winrt(latest)
            self._release(latest)

    def close(self):
        self.release_session()
        self.available = False
        for attr in ("_pool_statics2", "_interop", "_winrt_dev", "_ctx", "_dev"):
            self._release(getattr(self, attr, None))
            setattr(self, attr, None)
        if self._ro_inited and self._combase is not None:
            try:
                self._combase.RoUninitialize()
            except Exception:
                pass
            self._ro_inited = False


class ScreenCapture:
    """Capture game client regions via zero-stall WGC (Win11) with GDI BitBlt fallback.

    Reuses a single buffer and releases capture resources whenever idle or out of focus.
    """

    def __init__(self, use_wgc=True):
        self._src_dc = None
        self._mem_dc = None
        self._slot = None  # (hbmp, old_bmp, array)
        self._size = (0, 0)
        self._wgc = _WgcCapture() if use_wgc else None
        self.frame_changed = True
        self.last_error = None

    def __enter__(self):
        self._src_dc = _get_dc(None)
        self._mem_dc = _create_compatible_dc(self._src_dc)
        return self

    def __exit__(self, *_exc):
        self.close()

    def _release_dib(self):
        slot = self._slot
        if slot:
            hbmp, old_bmp, _array = slot
            if self._mem_dc and old_bmp:
                _select_object(self._mem_dc, old_bmp)
            if hbmp:
                _delete_object(hbmp)
            self._slot = None
        self._size = (0, 0)

    def release(self):
        """Free capture buffers while idle/out-of-focus to keep RAM low."""
        self._release_dib()
        if self._wgc is not None:
            self._wgc.release_session()

    def _make_slot(self, width, height):
        bmi = BITMAPINFOHEADER(
            biSize=ct.sizeof(BITMAPINFOHEADER),
            biWidth=width,
            biHeight=-height,
            biPlanes=1,
            biBitCount=32,
            biCompression=0,
        )
        bits = ct.c_void_p()
        hbmp = _create_dib_section(self._mem_dc, ct.byref(bmi), DIB_RGB_COLORS, ct.byref(bits), None, 0)
        if not hbmp or not bits.value:
            return None
        old_bmp = _select_object(self._mem_dc, hbmp)
        buf = (ct.c_uint8 * (width * height * 4)).from_address(bits.value)
        array = np.ctypeslib.as_array(buf).reshape((height, width, 4))
        _select_object(self._mem_dc, old_bmp)
        return hbmp, old_bmp, array

    def _ensure_dib(self, width, height):
        if self._size == (width, height) and self._slot is not None:
            return True
        self._release_dib()
        slot = self._make_slot(width, height)
        if slot is None:
            return False
        self._slot = slot
        self._size = (width, height)
        return True

    def grab(self, left, top, width, height, hwnd=None):
        """Capture (left, top, width, height) into a BGRA uint8 ndarray, or None on transient failure."""
        self.last_error = None
        self.frame_changed = True
        if width <= 0 or height <= 0:
            return None
        if hwnd and self._wgc is not None:
            frame, changed = self._wgc.grab(hwnd, left, top, width, height)
            if frame is not None:
                if self._slot is not None:
                    self._release_dib()
                self.frame_changed = changed
                return frame
        if not self._src_dc or not self._mem_dc:
            return None
        if not self._ensure_dib(width, height):
            return None
        hbmp, old_bmp, array = self._slot
        _select_object(self._mem_dc, hbmp)
        # Omit CAPTUREBLT so Windows skips layered overlays and does not blink the mouse cursor.
        ok = _bit_blt(self._mem_dc, 0, 0, width, height, self._src_dc, left, top, SRCCOPY)
        if not ok:
            _release_dc(None, self._src_dc)
            self._src_dc = _get_dc(None)
            ct.set_last_error(0)
            ok = bool(self._src_dc) and _bit_blt(
                self._mem_dc, 0, 0, width, height, self._src_dc, left, top, SRCCOPY
            )
            if not ok:
                self.last_error = ct.get_last_error() or None
        _select_object(self._mem_dc, old_bmp)
        if not ok:
            return None
        _gdi_flush()
        return array

    def close(self):
        if self._wgc is not None:
            self._wgc.close()
            self._wgc = None
        self._release_dib()
        if self._mem_dc:
            _delete_dc(self._mem_dc)
            self._mem_dc = None
        if self._src_dc:
            _release_dc(None, self._src_dc)
            self._src_dc = None


def _overlay_wnd_proc(hwnd, msg, wparam, lparam):
    if msg == WM_NCHITTEST:
        return HTTRANSPARENT
    if msg == WM_ERASEBKGND:
        return 1
    if msg == WM_MOUSEACTIVATE:
        return MA_NOACTIVATE
    return _def_window_proc(hwnd, msg, wparam, lparam)


_OVERLAY_WND_PROC = WNDPROC(_overlay_wnd_proc)


class LayeredCanvas:
    """Pure Win32 WS_EX_LAYERED + UpdateLayeredWindow + GDI+ PARGB drawing surface."""

    def __init__(self):
        self._token = ct.c_void_p()
        startup = GdiplusStartupInput(1, None, False, False)
        if _gdip_startup(ct.byref(self._token), ct.byref(startup), None) != 0:
            raise RuntimeError("Failed to initialize GDI+")

        hinst = _get_module_handle(None)
        wc = WNDCLASSEXW(
            cbSize=ct.sizeof(WNDCLASSEXW),
            lpfnWndProc=_OVERLAY_WND_PROC,
            hInstance=hinst,
            lpszClassName=OVERLAY_CLASS_NAME,
        )
        if not _register_class(ct.byref(wc)):
            err = ct.get_last_error()
            if err != ERROR_CLASS_ALREADY_EXISTS:
                raise ct.WinError(err)

        self.handle = _create_window(
            OVERLAY_EX_STYLE,
            OVERLAY_CLASS_NAME,
            "",
            WS_POPUP,
            0,
            0,
            1,
            1,
            None,
            None,
            hinst,
            None,
        )
        if not self.handle:
            raise ct.WinError(ct.get_last_error())
        self.set_capture_allowed(False)

        self._screen_dc = _get_dc(None)
        self._mem_dc = _create_compatible_dc(self._screen_dc)
        self._hbmp = None
        self._old_bmp = None
        self._bitmap = None
        self._graphics = None
        self._dib_view = None
        self._surface_size = (0, 0)
        self._dirty = None
        self._prev_dirty = None
        self._presented_bounds = None
        self._full_clear_needed = True

        self._font_family = ct.c_void_p()
        if _gdip_create_font_family("Segoe UI", None, ct.byref(self._font_family)) != 0:
            _gdip_generic_sans(ct.byref(self._font_family))
        self._string_format = ct.c_void_p()
        _gdip_generic_typographic(ct.byref(self._string_format))

        self._pens = {}
        self._brushes = {}
        self._fonts = {}
        self._blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        self._layout_box = RectF(0.0, 0.0, 4096.0, 1024.0)

    def set_capture_allowed(self, allowed):
        """Allow or exclude the overlay window from screen captures."""
        affinity = WDA_NONE if allowed else WDA_EXCLUDEFROMCAPTURE
        ok = bool(_set_display_affinity(self.handle, affinity))
        if not ok:
            logging.debug("Windows screen capture affinity (%s) unavailable", affinity)
        return ok

    def _release_surface(self):
        if self._graphics:
            _gdip_delete_graphics(self._graphics)
            self._graphics = None
        if self._bitmap:
            _gdip_dispose_image(self._bitmap)
            self._bitmap = None
        if self._hbmp:
            if self._mem_dc and self._old_bmp:
                _select_object(self._mem_dc, self._old_bmp)
            _delete_object(self._hbmp)
            self._hbmp = None
            self._old_bmp = None
        self._dib_view = None
        self._surface_size = (0, 0)
        self._dirty = None
        self._prev_dirty = None
        self._presented_bounds = None
        self._full_clear_needed = True

    def ensure_surface(self, width, height):
        if self._surface_size == (width, height) and self._graphics is not None:
            return
        self._release_surface()
        bmi = BITMAPINFOHEADER(
            biSize=ct.sizeof(BITMAPINFOHEADER),
            biWidth=width,
            biHeight=-height,
            biPlanes=1,
            biBitCount=32,
            biCompression=0,
        )
        bits = ct.c_void_p()
        hbmp = _create_dib_section(self._mem_dc, ct.byref(bmi), DIB_RGB_COLORS, ct.byref(bits), None, 0)
        if not hbmp or not bits.value:
            raise ct.WinError(ct.get_last_error())
        self._hbmp = hbmp
        self._old_bmp = _select_object(self._mem_dc, hbmp)

        bitmap = ct.c_void_p()
        if _gdip_bitmap_from_scan0(width, height, width * 4, PIXEL_FORMAT_32BPP_PARGB, bits, ct.byref(bitmap)) != 0:
            raise RuntimeError("Failed to create GDI+ bitmap")
        graphics = ct.c_void_p()
        if _gdip_graphics_from_image(bitmap, ct.byref(graphics)) != 0:
            _gdip_dispose_image(bitmap)
            raise RuntimeError("Failed to create GDI+ graphics")
        _gdip_set_smoothing(graphics, SMOOTHING_ANTI_ALIAS)
        _gdip_set_text_hint(graphics, TEXT_RENDERING_ANTI_ALIAS_GRID_FIT)
        buf = (ct.c_uint8 * (width * height * 4)).from_address(bits.value)
        self._dib_view = np.ctypeslib.as_array(buf).reshape((height, width, 4))
        self._bitmap = bitmap
        self._graphics = graphics
        self._surface_size = (width, height)
        self._dirty = None
        self._prev_dirty = None
        self._presented_bounds = None
        self._full_clear_needed = True

    def _pen(self, color, width):
        key = (color, float(width))
        pen = self._pens.get(key)
        if pen is None:
            pen = ct.c_void_p()
            _gdip_create_pen(argb(color), ct.c_float(width), UNIT_PIXEL, ct.byref(pen))
            self._pens[key] = pen
        return pen

    def _brush(self, color):
        brush = self._brushes.get(color)
        if brush is None:
            brush = ct.c_void_p()
            _gdip_create_brush(argb(color), ct.byref(brush))
            self._brushes[color] = brush
        return brush

    def _font(self, size_px):
        size_px = max(6.0, float(size_px))
        font = self._fonts.get(size_px)
        if font is None:
            font = ct.c_void_p()
            _gdip_create_font(self._font_family, ct.c_float(size_px), FONT_STYLE_BOLD, UNIT_PIXEL, ct.byref(font))
            self._fonts[size_px] = font
        return font

    def _mark_dirty(self, x0, y0, x1, y1, pad=4):
        sw, sh = self._surface_size
        if sw <= 0 or sh <= 0:
            return
        lx0 = max(0, int(math.floor(min(x0, x1))) - pad)
        ly0 = max(0, int(math.floor(min(y0, y1))) - pad)
        lx1 = min(sw, int(math.ceil(max(x0, x1))) + pad)
        ly1 = min(sh, int(math.ceil(max(y0, y1))) + pad)
        if lx1 <= lx0 or ly1 <= ly0:
            return
        if self._dirty is None:
            self._dirty = [lx0, ly0, lx1, ly1]
        else:
            d = self._dirty
            if lx0 < d[0]:
                d[0] = lx0
            if ly0 < d[1]:
                d[1] = ly0
            if lx1 > d[2]:
                d[2] = lx1
            if ly1 > d[3]:
                d[3] = ly1

    @staticmethod
    def _union_rects(a, b):
        if a is None:
            return tuple(b) if b is not None else None
        if b is None:
            return tuple(a)
        return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))

    def clear(self):
        if self._graphics is None:
            return
        if self._dib_view is not None and not self._full_clear_needed:
            region = self._union_rects(self._prev_dirty, self._dirty)
            if region is not None:
                x0, y0, x1, y1 = region
                self._dib_view[y0:y1, x0:x1] = 0
        else:
            _gdip_clear(self._graphics, 0)
            self._full_clear_needed = False
        self._dirty = None

    def draw_oval(self, x0, y0, x1, y1, fill="", outline="", width=1):
        w = x1 - x0
        h = y1 - y0
        if fill:
            _gdip_fill_ellipse(self._graphics, self._brush(fill), ct.c_float(x0), ct.c_float(y0), ct.c_float(w), ct.c_float(h))
        if outline:
            _gdip_draw_ellipse(self._graphics, self._pen(outline, width), ct.c_float(x0), ct.c_float(y0), ct.c_float(w), ct.c_float(h))
        if fill or outline:
            self._mark_dirty(x0, y0, x1, y1, pad=max(4, int(math.ceil(width)) + 3))

    def draw_rect(self, x0, y0, x1, y1, fill="", outline="", width=1):
        w = x1 - x0
        h = y1 - y0
        if fill:
            _gdip_fill_rect(self._graphics, self._brush(fill), ct.c_float(x0), ct.c_float(y0), ct.c_float(w), ct.c_float(h))
        if outline:
            _gdip_draw_rect(self._graphics, self._pen(outline, width), ct.c_float(x0), ct.c_float(y0), ct.c_float(w), ct.c_float(h))
        if fill or outline:
            self._mark_dirty(x0, y0, x1, y1, pad=max(4, int(math.ceil(width)) + 3))

    def draw_polygon(self, pts, outline="", width=1, fill=""):
        count = len(pts) // 2
        if count <= 0:
            return
        arr = (PointF * count)(*(PointF(pts[i * 2], pts[i * 2 + 1]) for i in range(count)))
        if fill:
            _gdip_fill_polygon(self._graphics, self._brush(fill), arr, count, 0)
        if outline:
            _gdip_draw_polygon(self._graphics, self._pen(outline, width), arr, count)
        if fill or outline:
            xs = pts[0::2]
            ys = pts[1::2]
            self._mark_dirty(min(xs), min(ys), max(xs), max(ys), pad=max(4, int(math.ceil(width)) + 3))

    def draw_line(self, x0, y0, x1, y1, color, width=1):
        if not color:
            return
        _gdip_draw_line(
            self._graphics,
            self._pen(color, width),
            ct.c_float(x0),
            ct.c_float(y0),
            ct.c_float(x1),
            ct.c_float(y1),
        )
        self._mark_dirty(x0, y0, x1, y1, pad=max(4, int(math.ceil(width)) + 3))

    def measure_text(self, text, size_px):
        bounds = RectF()
        _gdip_measure_string(
            self._graphics, text, -1, self._font(size_px),
            ct.byref(self._layout_box), self._string_format, ct.byref(bounds), None, None,
        )
        return bounds.Width, bounds.Height

    def draw_text(self, x, y, text, fill, size_px, anchor="center"):
        font = self._font(size_px)
        tw = th = None
        if anchor != "nw":
            tw, th = self.measure_text(text, size_px)
            if anchor == "n":
                x -= tw * 0.5
            elif anchor == "w":
                y -= th * 0.5
            else:
                x -= tw * 0.5
                y -= th * 0.5
        pt = RectF(x, y, 0.0, 0.0)
        _gdip_draw_string(self._graphics, text, -1, font, ct.byref(pt), self._string_format, self._brush(fill))
        if tw is None:
            text_s = str(text)
            lines = text_s.split("\n")
            max_chars = max((len(line) for line in lines), default=1)
            tw = max(1, max_chars) * max(6.0, float(size_px)) * 1.25 + 16.0
            th = max(1, len(lines)) * max(6.0, float(size_px)) * 1.60 + 10.0
        self._mark_dirty(x, y, x + tw, y + th, pad=8)

    def present(self, left, top, width, height):
        pt_dst = wt.POINT(left, top)
        sz = SIZE(width, height)
        pt_src = wt.POINT(0, 0)
        bounds_key = (left, top, width, height)
        dirty = self._union_rects(self._prev_dirty, self._dirty)
        if (
            self._presented_bounds == bounds_key
            and dirty is not None
            and (dirty[2] - dirty[0]) * (dirty[3] - dirty[1]) < width * height * 0.85
        ):
            dirty_rect = wt.RECT(
                max(0, dirty[0]), max(0, dirty[1]),
                min(width, dirty[2]), min(height, dirty[3]),
            )
            info = UPDATELAYEREDWINDOWINFO(
                cbSize=ct.sizeof(UPDATELAYEREDWINDOWINFO),
                hdcDst=self._screen_dc,
                pptDst=ct.pointer(pt_dst),
                psize=ct.pointer(sz),
                hdcSrc=self._mem_dc,
                pptSrc=ct.pointer(pt_src),
                crKey=0,
                pblend=ct.pointer(self._blend),
                dwFlags=ULW_ALPHA,
                prcDirty=ct.pointer(dirty_rect),
            )
            if _update_layered_window_indirect(self.handle, ct.byref(info)):
                self._prev_dirty = tuple(self._dirty) if self._dirty is not None else None
                return
        ct.set_last_error(0)
        if not _update_layered_window(
            self.handle,
            self._screen_dc,
            ct.byref(pt_dst),
            ct.byref(sz),
            self._mem_dc,
            ct.byref(pt_src),
            0,
            ct.byref(self._blend),
            ULW_ALPHA,
        ):
            raise ct.WinError(ct.get_last_error())
        self._presented_bounds = bounds_key
        self._prev_dirty = tuple(self._dirty) if self._dirty is not None else None

    def show(self):
        _show_window(self.handle, SW_SHOWNA)
        _set_window_pos(self.handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE)

    def ensure_topmost(self):
        _set_window_pos(self.handle, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE)

    def hide(self):
        _show_window(self.handle, SW_HIDE)
        self._release_surface()

    def close(self):
        for pen in self._pens.values():
            _gdip_delete_pen(pen)
        self._pens.clear()
        for brush in self._brushes.values():
            _gdip_delete_brush(brush)
        self._brushes.clear()
        for font in self._fonts.values():
            _gdip_delete_font(font)
        self._fonts.clear()
        if self._string_format:
            _gdip_delete_string_format(self._string_format)
            self._string_format = None
        if self._font_family:
            _gdip_delete_font_family(self._font_family)
            self._font_family = None
        self._release_surface()
        if self._mem_dc:
            _delete_dc(self._mem_dc)
            self._mem_dc = None
        if self._screen_dc:
            _release_dc(None, self._screen_dc)
            self._screen_dc = None
        if self.handle:
            _destroy_window(self.handle)
            self.handle = None
        if self._token:
            _gdip_shutdown(self._token)
            self._token = None
