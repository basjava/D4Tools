@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem When double-clicked, keep the console open so errors are readable.
set "PAUSE_AT_END=0"
echo %CMDCMDLINE% | findstr /i /c:" /c " >nul && set "PAUSE_AT_END=1"

set "PROJECT=%cd%"
set "PYTHON=%PROJECT%\.venv\Scripts\python.exe"
set "SRC=%PROJECT%\src"
set "ENTRY=%SRC%\overlay.py"
set "DIST=%PROJECT%\dist"
set "EXE=%DIST%\D4Tools.exe"
set "ICON=%PROJECT%\assets\logo.ico"
set "ASSETS=%PROJECT%\assets"
set "BUILD_REQ=%PROJECT%\requirements-build.txt"

echo === [1/3] Updating latest code ===
if not exist "%PROJECT%\.git\" (
    echo WARNING: Not a git repository, skip pull.
) else (
    git pull
    if errorlevel 1 (
        echo WARNING: git pull failed. Continue packaging the current local code.
        echo Tip: check network/SSL, or commit/stash local changes first.
    )
)

echo.
echo === [2/3] Checking build environment ===
if not exist "%PYTHON%" (
    echo ERROR: Missing venv Python: %PYTHON%
    echo Create .venv and install requirements first.
    goto :fail
)
if not exist "%ENTRY%" (
    echo ERROR: Missing entry script: %ENTRY%
    goto :fail
)
if not exist "%BUILD_REQ%" (
    echo ERROR: Missing %BUILD_REQ%
    goto :fail
)

"%PYTHON%" -m pip install -r "%BUILD_REQ%"
if errorlevel 1 (
    echo ERROR: Failed to install requirements-build.txt
    goto :fail
)

"%PYTHON%" -m PyInstaller --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: PyInstaller is not available in .venv after install.
    goto :fail
)

echo.
echo === [3/3] Packaging D4Tools.exe ===
if exist "%DIST%\" (
    rmdir /s /q "%DIST%"
)
if exist "%DIST%\" (
    echo ERROR: Could not clean dist folder: %DIST%
    echo Tip: close D4Tools.exe if it is running, then retry.
    goto :fail
)
mkdir "%DIST%"
if errorlevel 1 (
    echo ERROR: Could not create dist folder: %DIST%
    goto :fail
)

if exist "%ICON%" goto :build_with_icon
if exist "%ASSETS%\" goto :build_with_assets_only
goto :build_plain

:build_with_icon
if exist "%ASSETS%\" goto :build_with_icon_and_assets
"%PYTHON%" -m PyInstaller --noconfirm --noupx --onefile --windowed --name D4Tools --paths "%SRC%" --distpath "%DIST%" --icon "%ICON%" --collect-all webview --hidden-import clr "%ENTRY%"
goto :after_build

:build_with_icon_and_assets
"%PYTHON%" -m PyInstaller --noconfirm --noupx --onefile --windowed --name D4Tools --paths "%SRC%" --distpath "%DIST%" --icon "%ICON%" --add-data "%ASSETS%;assets" --collect-all webview --hidden-import clr "%ENTRY%"
goto :after_build

:build_with_assets_only
"%PYTHON%" -m PyInstaller --noconfirm --noupx --onefile --windowed --name D4Tools --paths "%SRC%" --distpath "%DIST%" --add-data "%ASSETS%;assets" --collect-all webview --hidden-import clr "%ENTRY%"
goto :after_build

:build_plain
"%PYTHON%" -m PyInstaller --noconfirm --noupx --onefile --windowed --name D4Tools --paths "%SRC%" --distpath "%DIST%" --collect-all webview --hidden-import clr "%ENTRY%"
goto :after_build

:after_build
if errorlevel 1 (
    echo ERROR: PyInstaller failed to build D4Tools.exe.
    goto :fail
)
if not exist "%EXE%" (
    echo ERROR: Build finished but EXE was not found: %EXE%
    goto :fail
)

echo.
echo Build OK: %EXE%
for %%I in ("%EXE%") do echo Size: %%~zI bytes
if "%PAUSE_AT_END%"=="1" pause
exit /b 0

:fail
echo.
echo Build FAILED.
if "%PAUSE_AT_END%"=="1" pause
exit /b 1
