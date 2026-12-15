$ErrorActionPreference = 'Stop'

$project = (Resolve-Path -LiteralPath $PSScriptRoot).ProviderPath
$python = Join-Path $project '.venv\Scripts\python.exe'
$src = Join-Path $project 'src'
$entry = Join-Path $src 'overlay.py'
$dist = Join-Path $project 'dist'
$exe = Join-Path $dist 'D4Tools.exe'
$icon = Join-Path $project 'assets\logo.ico'
$assets = Join-Path $project 'assets'

if (-not (Test-Path -LiteralPath $python)) {
    throw "Missing venv Python: $python. Create .venv and install requirements-build.txt first."
}

& $python -m PyInstaller --version
if ($LASTEXITCODE -ne 0) {
    throw 'Install requirements-build.txt in .venv before building.'
}

# Fail fast if UI/runtime packages are missing from the build venv.
& $python -c @"
import importlib
for name in ('customtkinter', 'darkdetect', 'packaging', 'cv2', 'numpy', 'mss', 'webview'):
    importlib.import_module(name)
print('build preflight ok')
"@
if ($LASTEXITCODE -ne 0) {
    throw 'Build venv is missing runtime packages. Run: .\.venv\Scripts\python.exe -m pip install -r requirements-build.txt'
}

# Resolve via a UTF-8 file so non-ASCII venv paths (common on Chinese Windows) do not
# get mangled by console stdout encoding between Python and PowerShell.
$ctkPathFile = Join-Path ([System.IO.Path]::GetTempPath()) ("d4tools-ctk-path-" + [guid]::NewGuid().ToString('N') + ".txt")
try {
    & $python -c @"
import customtkinter, pathlib
path = pathlib.Path(customtkinter.__file__).resolve().parent
pathlib.Path(r'''$ctkPathFile''').write_text(str(path), encoding='utf-8')
"@
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $ctkPathFile)) {
        throw 'Could not locate the customtkinter package directory.'
    }
    $ctkRoot = (Get-Content -LiteralPath $ctkPathFile -Encoding utf8 -Raw).Trim()
} finally {
    if (Test-Path -LiteralPath $ctkPathFile) {
        Remove-Item -LiteralPath $ctkPathFile -Force
    }
}
if ([string]::IsNullOrWhiteSpace($ctkRoot) -or -not (Test-Path -LiteralPath $ctkRoot)) {
    throw "customtkinter package path is missing or invalid: $ctkRoot"
}

if (Test-Path -LiteralPath $dist) {
    $directory = Get-Item -LiteralPath $dist -Force
    $resolvedDist = (Resolve-Path -LiteralPath $dist).ProviderPath
    if (-not $directory.PSIsContainer -or $resolvedDist -ne $dist -or
        ($directory.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw "Expected a regular dist folder inside the project: $dist"
    }

    $links = Get-ChildItem -LiteralPath $dist -Force -Recurse -Attributes ReparsePoint
    if ($links) {
        throw "Remove symbolic links or junctions from $dist before building."
    }
    foreach ($item in Get-ChildItem -LiteralPath $dist -Force) {
        if ((Split-Path -LiteralPath $item.FullName) -ne $resolvedDist) {
            throw "Build cleanup entry is outside dist: $($item.FullName)"
        }
        Remove-Item -LiteralPath $item.FullName -Force -Recurse
    }
}

Push-Location -LiteralPath $project
try {
    $pyInstallerArgs = @('--noconfirm', '--noupx', '--onefile', '--windowed', '--name', 'D4Tools', '--paths', $src, '--distpath', $dist)
    if (Test-Path -LiteralPath $icon) {
        $pyInstallerArgs += @('--icon', $icon)
    }
    if (Test-Path -LiteralPath $assets) {
        $pyInstallerArgs += @('--add-data', "${assets};assets")
    }
    # Explicit package tree + collect-all: CustomTkinter themes/assets are easy to miss in onefile builds.
    $pyInstallerArgs += @(
        '--add-data', "${ctkRoot};customtkinter",
        '--collect-all', 'customtkinter',
        '--collect-all', 'darkdetect',
        '--collect-all', 'webview',
        '--hidden-import', 'customtkinter',
        '--hidden-import', 'darkdetect',
        '--hidden-import', 'packaging',
        '--hidden-import', 'packaging.version',
        '--hidden-import', 'clr'
    )
    $pyInstallerArgs += $entry
    & $python -m PyInstaller @pyInstallerArgs
    if ($LASTEXITCODE -ne 0) {
        throw 'PyInstaller failed to build D4Tools.exe.'
    }
    Get-Item -LiteralPath $exe
}
finally {
    Pop-Location
}
