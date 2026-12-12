<#
  Devil Purge - PowerShell build script (same steps as build_installer.bat)

  Usage:
      powershell -ExecutionPolicy Bypass -File installer\build_installer.ps1

  ASCII-only on purpose: Windows PowerShell 5.1 reads a BOM-less script in the
  ANSI codepage, so non-ASCII characters would be mangled.
#>
$ErrorActionPreference = "Stop"
Set-Location (Join-Path $PSScriptRoot "..")

Write-Host "[1/4] Checking Python..." -ForegroundColor Cyan
$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) { throw "Python not found in PATH. Install from python.org and tick 'Add python.exe to PATH'." }
$ver = python -c "import sys;print('.'.join(map(str,sys.version_info[:3])))"
if ([version]$ver -lt [version]"3.10") { throw "Python 3.10+ required (found $ver)." }
Write-Host "      Python $ver"

Write-Host "[2/4] Installing build dependencies..." -ForegroundColor Cyan
python -m pip install --quiet --upgrade pyinstaller pillow
if ($LASTEXITCODE -ne 0) { throw "pip install failed - check your internet connection." }

Write-Host "[3/4] Building DevilPurge.exe..." -ForegroundColor Cyan
python -m PyInstaller --noconfirm --clean installer\devil_purge.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller failed - see the messages above." }
if (-not (Test-Path "dist\DevilPurge.exe")) { throw "dist\DevilPurge.exe was not produced." }

Write-Host "[4/4] Compiling installer..." -ForegroundColor Cyan
$candidates = @(
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
    "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
)
$iscc = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) {
    $cmd = Get-Command iscc -ErrorAction SilentlyContinue
    if ($cmd) { $iscc = $cmd.Source }
}
if (-not $iscc) { throw "Inno Setup 6 not found. Install from https://jrsoftware.org/isdl.php" }

& $iscc "installer\devil_purge.iss"
if ($LASTEXITCODE -ne 0) { throw "Inno Setup compilation failed." }

Write-Host ""
Write-Host "DONE" -ForegroundColor Green
Write-Host "  Installer : installer\output\DevilPurge-Setup-2.2.4.exe"
Write-Host "  Portable  : dist\DevilPurge.exe"
