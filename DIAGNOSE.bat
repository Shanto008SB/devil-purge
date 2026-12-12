@echo off
REM ==================================================================
REM  Devil Purge - diagnose why the app does not start
REM  Double-click this file. It writes DevilPurge-diagnose.txt next to it.
REM  Nothing is installed, deleted or changed.
REM ==================================================================
setlocal enabledelayedexpansion
cd /d "%~dp0"
set "OUT=%~dp0DevilPurge-diagnose.txt"

echo Devil Purge diagnostics > "%OUT%"
echo ====================== >> "%OUT%"
echo Date: %DATE% %TIME% >> "%OUT%"
echo Folder: %CD% >> "%OUT%"
echo. >> "%OUT%"

echo --- Python --- >> "%OUT%"
where py >> "%OUT%" 2>&1
where python >> "%OUT%" 2>&1
python --version >> "%OUT%" 2>&1
echo. >> "%OUT%"

echo --- exe present? --- >> "%OUT%"
if exist "dist\DevilPurge.exe" (
    dir "dist\DevilPurge.exe" >> "%OUT%" 2>&1
) else (
    echo MISSING: dist\DevilPurge.exe >> "%OUT%"
)
echo. >> "%OUT%"

echo --- inventory diagnostics (which sources are read) --- >> "%OUT%"
if exist "dist\DevilPurge.exe" (
    "dist\DevilPurge.exe" --scan-report --console >> "%OUT%" 2>&1
) else (
    python devil_purge.py --scan-report >> "%OUT%" 2>&1
)
echo. >> "%OUT%"

echo --- log folder --- >> "%OUT%"
echo %LOCALAPPDATA%\DevilPurge\logs >> "%OUT%"
if exist "%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log" (
    echo. >> "%OUT%"
    echo --- last 60 log lines --- >> "%OUT%"
    powershell -NoProfile -Command "Get-Content -Tail 60 '%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log'" >> "%OUT%" 2>&1
) else (
    echo NO LOG YET - the app never got far enough to write one. >> "%OUT%"
)
if exist "%LOCALAPPDATA%\DevilPurge\logs\startup-error.txt" (
    echo. >> "%OUT%"
    echo --- startup-error.txt --- >> "%OUT%"
    type "%LOCALAPPDATA%\DevilPurge\logs\startup-error.txt" >> "%OUT%" 2>&1
)
echo. >> "%OUT%"

echo --- running instances --- >> "%OUT%"
tasklist /FI "IMAGENAME eq DevilPurge.exe" >> "%OUT%" 2>&1
echo. >> "%OUT%"

echo --- launching with a VISIBLE console (to capture the traceback) --- >> "%OUT%"
if exist "dist\DevilPurge.exe" (
    powershell -NoProfile -Command ^
      "$p = Start-Process -FilePath '.\dist\DevilPurge.exe' -ArgumentList '--console','--no-elevate' -PassThru -RedirectStandardOutput 'console-out.txt' -RedirectStandardError 'console-err.txt'; Start-Sleep -Seconds 15; if (-not $p.HasExited) { Write-Output ('STILL RUNNING after 15s (pid ' + $p.Id + ') - GOOD: the window opened'); Stop-Process -Id $p.Id -Force } else { Write-Output ('EXITED with code ' + $p.ExitCode) }" >> "%OUT%" 2>&1
    timeout /t 1 /nobreak >nul
    if exist console-err.txt (
        echo. >> "%OUT%"
        echo --- stderr from the console run --- >> "%OUT%"
        type console-err.txt >> "%OUT%" 2>&1
    )
    if exist console-out.txt (
        echo. >> "%OUT%"
        echo --- stdout from the console run --- >> "%OUT%"
        type console-out.txt >> "%OUT%" 2>&1
    )
)

echo. >> "%OUT%"
echo ====================== >> "%OUT%"
echo Done. Please send DevilPurge-diagnose.txt >> "%OUT%"
echo Done. Please send DevilPurge-diagnose.txt
notepad "%OUT%"
