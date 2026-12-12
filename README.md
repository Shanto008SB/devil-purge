# Devil Purge Pro v2.2.4

![Devil Purge](docs_screenshot.png)

**A safety-first Windows app uninstaller.** It lists every installed program
(registry entries *and* Microsoft Store / MSIX packages), measures how much
disk space each one really uses, cleans caches without uninstalling anything,
and refuses to touch anything that belongs to Windows.

![tests](https://github.com/Shanto008SB/devil-purge/actions/workflows/tests.yml/badge.svg)

---

## Why this exists

Most uninstallers either miss half your applications or delete too much.
Devil Purge was built around three rules:

1. **Never damage Windows.** A guard layer refuses `C:\Windows`, `System32`,
   `WinSxS`, drive roots, `Program Files` itself, Desktop, Documents and every
   registry branch outside Add/Remove Programs — even if a plan asks for them.
2. **Never lie about success.** Every step is verified by looking at the effect,
   not by trusting an exit code.
3. **Never lose user data.** Caches and logs are removed; `profiles`,
   `Cookies`, `Login Data`, `bookmarks`, `Documents` and settings are not.

## What it does

| Feature | Detail |
|---|---|
| Complete inventory | HKLM + HKCU, native and WOW6432Node views, plus Microsoft Store / MSIX packages that have no Add/Remove Programs entry |
| Real disk usage | Walks the install folder and per-user leftovers, with a per-folder time budget and a 7-day cache |
| Uninstall | Prefers the vendor uninstaller, falls back to `winget`, verifies the ARP entry is really gone |
| Clean without uninstalling | Removes regenerable caches only; the app stays installed and working |
| Microsoft Store apps | Removed with `Remove-AppxPackage` — never by deleting `WindowsApps` folders |
| Safety | Preview plan, restore point, registry backup, verification report, single-flight lock |
| Works without admin | Runs in LIMITED mode; one click on the badge relaunches elevated |

## Requirements

- Windows 10 or 11
- Python 3.10+ (only when running from source)
- Optional: Inno Setup 6 for building the installer, Pillow for the wallpaper

## Quick start

```bash
pip install pillow             # optional, only for the wallpaper
python -m dp.selfcheck         # pre-flight check (run this first on Windows)
python devil_purge.py --demo   # explore the UI without touching anything
python devil_purge.py          # normal use
```

CLI flags: `--demo`, `--dry-run`, `--no-elevate`, `--elevate`, `--verbose`,
`--version`, `--scan-report`, `--size-report`, `--clean-cache`,
`--clean-cache-all`, `--no-console`, `--console`, `--install-shortcut`

### No console window

- Double-click or shortcut launches `pythonw.exe` — there is no console at all
- The elevated child process also runs under `pythonw.exe`
- `winget`, `reg`, `taskkill` and `powershell` all run with `CREATE_NO_WINDOW`

## Building the installer

With Inno Setup installed, double-click **`installer\build_installer.bat`**:

```
dist\DevilPurge.exe                         portable, console-free
installer\output\DevilPurge-Setup-2.2.4.exe  the installer
```

The icon set (`installer/assets/devil_purge.ico`, 16–256 px, each size drawn
separately) is used for the exe, the installer, shortcuts, the taskbar and
native dialogs, so the app has one identity everywhere.

The installer provides a wizard, Start Menu and Desktop shortcuts, an
Add/Remove Programs entry, a correct uninstaller that asks whether to keep user
data, and **does not require admin rights to install**.

See [`installer/README_INSTALLER.md`](installer/README_INSTALLER.md) for the
build steps and [`installer/TROUBLESHOOTING.md`](installer/TROUBLESHOOTING.md)
when something fails. For Windows setup details see
[`WINDOWS_SETUP.md`](WINDOWS_SETUP.md).

## Cleaning caches without uninstalling

Sometimes an app does not need to go — its cache folder has just grown huge.
**Clean cache only** does exactly that and leaves the app installed.

**GUI:** press **CLEAN CACHE ONLY (keep the app)** — it lists every candidate
folder with its size, lets you tick individual folders, and reports
"Freed X MB — app still installed, caches rebuild on next launch".

**Terminal:**

```powershell
python devil_purge.py --clean-cache firefox             # show what is there (dry run)
python devil_purge.py --clean-cache firefox --apply     # ask, then delete
python devil_purge.py --clean-cache-all --apply         # every app's caches
```

### What is deleted, what never is

| Deleted (regenerable) | **Never deleted** |
|---|---|
| `Cache`, `cache2`, `GPUCache`, `Code Cache`, `startupCache`, `ShaderCache` | `User Data`, `profiles`, `Local Storage`, `IndexedDB` |
| `Crashpad`, `crashreports`, `dumps`, `minidumps` | `Cookies`, `Login Data`, `Web Data`, `bookmarks` |
| `logs`, `tmp`, `temp`, `.cache`, `service worker`, `blob_storage` | `settings`, `config`, `extensions`, `keys`, `tokens` |
| | `Documents`, `saves`, `workspace`, `backups` |

Every folder is validated by `dp.guard` before `robust_rmtree` touches it. The
app's own install folder and its parents are never targets. Nothing is deleted
without `--apply`, and after deleting, the app is re-checked to confirm it is
still installed.

## Measuring disk usage

**In the GUI:** press **Sizes**. Each app's install folder and its
`%LOCALAPPDATA%` / `%APPDATA%` leftovers are measured, then the table shows a
**Disk usage** column (`~` = registry estimate, `≥` = partial scan) plus the
total and how many apps were really measured. **Export CSV / JSON** is
available from the summary dialog.

**From the terminal:**

```powershell
python devil_purge.py --size-report                 # print a table
python devil_purge.py --size-report --csv sizes.csv # also write CSV
python devil_purge.py --size-report --json sizes.json --no-cache
```

Symlinks and junctions are never followed (a Windows junction loop would
inflate the size), each folder has a 6-second budget so the UI never freezes,
unreadable files are counted as skipped rather than crashing, and results are
cached for 7 days in `%LOCALAPPDATA%\DevilPurge\sizes.json`.

## Safety model

| Layer | What it prevents |
|---|---|
| Kill-switch (`dp/guard.py`) | Protected paths, registry branches and services are refused even if the plan asks for them |
| Path validation (`dp/safety.py`) | Path traversal, drive roots, Windows folders, look-alike folders |
| Risk engine | System components, drivers and runtimes are marked SYSTEM and cannot be uninstalled |
| Plan preview | Nothing runs before you have seen every step |
| Restore point + registry backup | An undo path for anything that changes |
| Verification | Every step is checked by its effect, then the whole run is re-verified |
| Single-flight lock | Two purges cannot run at the same time |

## Interface language

The UI, logs and every string inside the app are **English only**.

## Project layout

```
devil_purge.py            entry point (GUI + CLI)
dp/
  config.py               constants, CleanOptions, AppRecord
  logging_setup.py        rotating log + exception hooks
  winapi.py               all Windows/ctypes/winreg code, non-Windows-safe
  guard.py                kill-switch: protected path/registry/service refusals
  safety.py               path validation, risk engine, folder matching
  scanner.py              registry inventory + Microsoft Store/MSIX + demo data
  cleaner.py              cache-only clean (allow-list, user data protected)
  sizing.py               real disk usage + 7-day cache
  sizereport.py           size table, CSV/JSON export
  planner.py              Plan / PlannedAction, preview before touching anything
  executor.py             5-step engine, verification, single-flight lock
  selfcheck.py            pre-flight checks on the target machine
  ui.py                   main window
  preview.py              confirm-before-delete dialog
  report.py               verification report + backup browser (undo)
  i18n.py                 UI strings
  widgets.py              theme, tooltip, splash, risk badge
tests/                    379 tests
installer/                Inno Setup + PyInstaller + icon tooling
.github/workflows/        CI: tests on Python 3.11–3.13
DIAGNOSE.bat              collects a support report on a problem PC
WINDOWS_SETUP.md          install / build instructions
docs_screenshot.png       screenshot of the running app
LICENSE                   MIT
```

## Tests

```
$ python -m pytest
379 passed
```

- `tests/test_cleaner.py` proves caches are removed while `profiles/`,
  `Cookies`, `Local Storage`, `prefs.js` and `config.json` survive, for both
  Chromium and Electron layouts
- `tests/test_guard.py` rebuilds the VS Code incident: 27 dangerous paths
  (Windows, System32, Desktop, AppData, temp, Common Files, drive roots) are
  refused, 8 real app folders are allowed
- `tests/test_windows_paths.py` drives the Windows code paths through a fake
  `winreg`: ARP reading, HKLM/HKCU, Run keys, `.reg` deletion outcomes, winget
  argv, `PROGRAMFILES(X86)` resolution, timeouts
- `tests/test_store_and_scan.py` covers MSIX enumeration, system-package
  protection, elevation handover and the UI wiring

CI runs the whole suite on every push to `main`.

## Known limitations

1. **Not yet exercised on a live Windows machine by CI.** The test suite runs on
   Linux with fake registry and subprocess layers. `winreg`, `Checkpoint-Computer`,
   `taskkill` and `reg export` paths are verified by review, mocks and manual
   runs — not by automated Windows tests.
2. `winget` JSON schemas differ between builds. There is a fallback, but an old
   `winget` may lose the `Id` mapping; the vendor uninstaller is then used,
   which is the safer path anyway.
3. Requesting UAC elevation from an unsigned Python script can be flagged by
   antivirus heuristics. Build with PyInstaller and sign the exe for distribution.
4. `EstimatedSize` is missing for many apps, so the size shown before measuring
   is an approximation.

## Recommended first run

`--demo`, then `--dry-run`, then one real application (for example 7-Zip) on a
VM. Only after that, normal use.

## License

MIT — see [LICENSE](LICENSE).
