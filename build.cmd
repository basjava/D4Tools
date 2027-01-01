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
set "SPEC=%PROJECT%\D4Tools.spec"
set "DESKTOP="
for /f "usebackq delims=" %%D in (`powershell -NoProfile -Command "[Environment]::GetFolderPath('Desktop')" 2^>nul`) do set "DESKTOP=%%D"
if not defined DESKTOP set "DESKTOP=%USERPROFILE%\Desktop"
set "DIST=%DESKTOP%"
set "EXE=%DIST%\D4Tools.exe"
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
echo === [3/3] Packaging D4Tools.exe to Desktop ===
if not exist "%DIST%\" (
    mkdir "%DIST%"
    if errorlevel 1 (
        echo ERROR: Could not create output folder: %DIST%
        goto :fail
    )
)
if exist "%EXE%" (
    del /f /q "%EXE%" >nul 2>&1
)
if exist "%EXE%" (
    echo ERROR: Could not remove existing EXE: %EXE%
    echo Tip: close D4Tools.exe if it is running, then retry.
    goto :fail
)

if not exist "%SPEC%" (
    echo ERROR: Missing PyInstaller spec: %SPEC%
    goto :fail
)
"%PYTHON%" -m PyInstaller --noconfirm --distpath "%DIST%" "%SPEC%"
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
