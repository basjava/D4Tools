# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for D4Tools.exe (Windows x64).

Strips build-time/test modules, non-Windows pywebview backends, unused OpenCV
FFmpeg video DLLs (~11 MB compressed), README-only assets, and Tcl timezone
tables (609 files) while keeping every runtime feature intact.
"""
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).resolve()
SRC = ROOT / "src"
ASSETS = ROOT / "assets"
ICON = ASSETS / "logo.ico"

# Bundle only runtime assets used by D4Tools.exe (exclude README-only logo.png & README.md).
app_datas = []
if ASSETS.is_dir():
    for file_path in sorted(ASSETS.rglob("*")):
        if not file_path.is_file():
            continue
        rel = file_path.relative_to(ASSETS).as_posix()
        if rel in {"logo.png", "offline-maps/README.md"}:
            continue
        dest = str((Path("assets") / file_path.relative_to(ASSETS)).parent)
        app_datas.append((str(file_path), dest))

# Collect Windows x64 pywebview interop assemblies and JS helpers without pulling
# in webview.__pyinstaller (which drags in PyInstaller, setuptools, pefile, yaml).
wv_datas = [
    item for item in (
        collect_data_files("webview", subdir="lib")
        + collect_data_files("webview", subdir="js")
    )
    if not any(
        skip in item[0].replace("\\", "/").lower()
        for skip in ("pywebview-android.jar", "/win-arm64/", "/win-x86/", "webbrowserinterop.x86.dll")
    )
]
wv_binaries = [
    item for item in collect_dynamic_libs("webview")
    if not any(
        skip in item[0].replace("\\", "/").lower()
        for skip in ("/win-arm64/", "/win-x86/", "webbrowserinterop.x86.dll")
    )
]

# Collect only the required MaaFramework Win32/CPU recognition DLLs (drop ~46 MB
# of unused DirectML/dxcompiler/ADB/iOS/Gamepad/Agent binaries to stay lean).
_MAA_REQUIRED_DLLS = {
    "maaframework.dll",
    "maatoolkit.dll",
    "maautils.dll",
    "maacontrolunit.dll",
    "maacustomcontrolunit.dll",
    "maawin32controlunit.dll",
    "opencv_world4_maa.dll",
    "fastdeploy_ppocr_maa.dll",
    "onnxruntime_maa.dll",
    "webgpu_dawn_maa.dll",
}
maa_binaries = []
try:
    for item in collect_dynamic_libs("maa"):
        dll_name = Path(item[0]).name.lower()
        if dll_name in _MAA_REQUIRED_DLLS:
            maa_binaries.append(item)
except Exception:
    pass

EXCLUDES = [
    # Build / packaging / test tooling accidentally pulled by webview.__pyinstaller or stdlib
    "webview.__pyinstaller",
    "PyInstaller",
    "setuptools",
    "pkg_resources",
    "pefile",
    "altgraph",
    "yaml",
    "_yaml",
    "pydoc",
    "pydoc_data",
    "doctest",
    "unittest",
    "pytest",
    "_pytest",
    "pip",
    "ensurepip",
    "venv",
    "lib2to3",
    "tkinter.test",
    # Unused numpy subpackages
    "numpy.testing",
    "numpy.f2py",
    "numpy.distutils",
    "numpy.doc",
    # Non-Windows pywebview platforms
    "webview.platforms.android",
    "webview.platforms.cocoa",
    "webview.platforms.gtk",
    "webview.platforms.qt",
    "webview.platforms.cef",
    # Unused optional packages that may exist in local dev venvs
    "PIL",
    "onnxruntime",
    "rapidocr_onnxruntime",
    "mss",
    "MaaAgentBinary",
    "maa.agent",
    "maa.agent_client",
]

a = Analysis(
    [str(SRC / "overlay.py")],
    pathex=[str(SRC)],
    binaries=wv_binaries + maa_binaries,
    datas=app_datas + wv_datas,
    hiddenimports=[
        "clr",
        "strenum",
        "maa",
        "maa.controller",
        "maa.pipeline",
        "maa.resource",
        "maa.tasker",
        "maa.toolkit",
        "webview.util",
        "webview.platforms.winforms",
        "webview.platforms.edgechromium",
        "webview.platforms.mshtml",
        "webview.platforms.win32",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
    optimize=0,
)


def _drop_binary(entry):
    name = entry[0].replace("\\", "/").lower()
    src = entry[1].replace("\\", "/").lower()
    # D4Tools never uses cv2.VideoCapture / VideoWriter; ffmpeg DLL is ~11 MB compressed.
    if "opencv_videoio_ffmpeg" in name or "opencv_videoio_ffmpeg" in src:
        return True
    if any(skip in name or skip in src for skip in (
        "/win-arm64/", "/win-x86/", "webbrowserinterop.x86.dll",
        "directml.dll", "dxcompiler.dll", "dxil.dll",
        "maaadbcontrolunit.dll", "maaioscontrolunit.dll", "maagamepadcontrolunit.dll",
        "maaagentclient.dll", "maaagentserver.dll", "maarecordcontrolunit.dll",
        "maareplaycontrolunit.dll", "vigemclient.dll", "xdb_client.dll", "maaplugindemo.dll",
    )):
        return True
    return False


def _drop_data(entry):
    name = entry[0].replace("\\", "/").lower()
    # Tcl tzdata (609 files, ~282 KB) and Tk demo logo images (~53 KB) are never used.
    # Keep _tcl_data/encoding/* and ttk/msgs intact for Chinese Windows UI support.
    if name.startswith(("_tcl_data/tzdata/", "_tk_data/images/", "_tk_data/demos/")):
        return True
    if any(skip in name for skip in ("pywebview-android.jar", "/win-arm64/", "/win-x86/", "webbrowserinterop.x86.dll")):
        return True
    return False


a.binaries = [item for item in a.binaries if not _drop_binary(item)]
a.datas = [item for item in a.datas if not _drop_data(item)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="D4Tools",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(ICON)] if ICON.is_file() else None,
)
