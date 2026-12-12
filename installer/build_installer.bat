@echo off
REM ==================================================================
REM  Devil Purge - one-click build:  exe  ->  installer
REM
REM  Tip: build from a LOCAL folder (e.g. D:\dev\...) if you can. OneDrive
REM  keeps a handle on dist\ and can make PyInstaller fail with WinError 5.
REM  Needs: Python 3.10+, Inno Setup 6 (iscc.exe in PATH or default path)
REM
REM  Keep this file ASCII-only with CRLF line endings: cmd.exe reads it in
REM  the OEM codepage, and any non-ASCII byte turns into garbage there.
REM ==================================================================
setlocal enabledelayedexpansion
cd /d "%~dp0.."

set "PYTHON="
where py >nul 2>&1 && set "PYTHON=py -3"
if not defined PYTHON (
    where python >nul 2>&1 && set "PYTHON=python"
)
if not defined PYTHON (
    echo   ERROR: Python not found in PATH.
    echo          Install from https://python.org and tick
    echo          "Add python.exe to PATH", then reopen this window.
    pause & exit /b 1
)

echo [1/4] Checking Python...
%PYTHON% -c "import sys; sys.exit(0 if sys.version_info>=(3,10) else 1)"
if errorlevel 1 (
    echo   ERROR: Python 3.10 or newer is required.
    %PYTHON% --version
    pause & exit /b 1
)
%PYTHON% --version

echo [2/4] Installing build dependencies...
%PYTHON% -m pip install --quiet --upgrade pyinstaller pillow
if errorlevel 1 (
    echo   ERROR: pip install failed. Check your internet connection.
    pause & exit /b 1
)

echo [3/4] Building DevilPurge.exe with PyInstaller...
REM A running DevilPurge.exe locks dist\ and makes PyInstaller fail (WinError 5).
tasklist /FI "IMAGENAME eq DevilPurge.exe" 2>nul | find /I "DevilPurge.exe" >nul
if not errorlevel 1 (
    echo   WARNING: DevilPurge.exe is running - closing it first...
    taskkill /IM DevilPurge.exe /F >nul 2>&1
    timeout /t 2 /nobreak >nul
)
%PYTHON% -m PyInstaller --noconfirm --clean installer\devil_purge.spec
if errorlevel 1 (
    echo.
    echo   ERROR: PyInstaller failed.
    echo          Read dist\build logs or the messages above.
    pause & exit /b 1
)
if not exist "dist\DevilPurge.exe" (
    echo   ERROR: dist\DevilPurge.exe was not produced.
    pause & exit /b 1
)

echo [4/4] Compiling the installer with Inno Setup...
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "!ISCC!" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist "!ISCC!" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "!ISCC!" (
    where iscc >nul 2>&1 && set "ISCC=iscc"
)
if not exist "!ISCC!" (
    echo   ERROR: Inno Setup 6 not found.
    echo          Install it from https://jrsoftware.org/isdl.php
    echo          then tick "Install Inno Setup Preprocessor".
    pause & exit /b 1
)
"!ISCC!" installer\devil_purge.iss
if errorlevel 1 (
    echo   ERROR: Inno Setup compilation failed - see the messages above.
    pause & exit /b 1
)

echo.
echo ==============================================================
echo   DONE
echo   Installer : installer\output\DevilPurge-Setup-2.2.4.exe
echo   Portable  : dist\DevilPurge.exe   (runs without installing)
echo ==============================================================
pause
