$ErrorActionPreference = 'Stop'

$project = (Resolve-Path -LiteralPath $PSScriptRoot).ProviderPath
$python = Join-Path $project '.venv\Scripts\python.exe'
$dist = Join-Path $project 'dist'
$exe = Join-Path $dist 'D4Tools.exe'
$icon = Join-Path $project 'assets\logo.ico'
$assets = Join-Path $project 'assets'

& $python -m PyInstaller --version
if ($LASTEXITCODE -ne 0) {
    throw 'Install requirements-build.txt in .venv before building.'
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
    foreach ($entry in Get-ChildItem -LiteralPath $dist -Force) {
        if ((Split-Path -LiteralPath $entry.FullName) -ne $resolvedDist) {
            throw "Build cleanup entry is outside dist: $($entry.FullName)"
        }
        Remove-Item -LiteralPath $entry.FullName -Force -Recurse
    }
}

Push-Location -LiteralPath $project
try {
    $pyInstallerArgs = @('--noconfirm', '--noupx', '--onefile', '--windowed', '--name', 'D4Tools', '--distpath', $dist)
    if (Test-Path -LiteralPath $icon) {
        $pyInstallerArgs += @('--icon', $icon)
    }
    if (Test-Path -LiteralPath $assets) {
        $pyInstallerArgs += @('--add-data', "${assets};assets")
    }
    $pyInstallerArgs += 'overlay.py'
    & $python -m PyInstaller @pyInstallerArgs
    if ($LASTEXITCODE -ne 0) {
        throw 'PyInstaller failed to build D4Tools.exe.'
    }
    Get-Item -LiteralPath $exe
}
finally {
    Pop-Location
}
