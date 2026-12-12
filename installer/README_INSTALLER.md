# Building and using the installer (Inno Setup)

Goal: **a single `.exe` installer**. Double-clicking it opens a normal wizard,
installs the app, creates Start Menu and Desktop shortcuts, and uninstalls
cleanly from Add/Remove Programs.

---

## 1. The build flow at a glance

```
devil_purge.py  +  dp/
        │  PyInstaller (installer/devil_purge.spec)
        ▼
   dist/DevilPurge.exe            console-free, single file, with the icon
        │  Inno Setup (installer/devil_purge.iss)
        ▼
installer/output/DevilPurge-Setup-2.2.4.exe   the distributable installer
```

---

## 2. Requirements

| Item | Version | Note |
|---|---|---|
| Python | 3.10+ | from python.org, tick **"Add python.exe to PATH"** |
| PyInstaller | latest | installed by the build script |
| Pillow | latest | for icons and wallpaper (installed by the script) |
| **Inno Setup** | **6.0 or newer** | https://jrsoftware.org/isdl.php |

> If the Inno Setup installer offers **"Install Inno Setup Preprocessor"**,
> leave it ticked — the script uses `#define`.

---

## 3. One-step build (easiest)

Double-click **`installer\build_installer.bat`**, or from PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File installer\build_installer.ps1
```

The script runs four steps and stops with a clear message on any failure:

1. verify Python and the interpreter
2. install `pyinstaller` and `pillow`
3. build `dist\DevilPurge.exe`
4. compile `installer\output\DevilPurge-Setup-2.2.4.exe` with `iscc`

---

## 4. Manual build (when you want control)

```powershell
# from the project root
pip install pyinstaller pillow
pyinstaller --noconfirm --clean installer\devil_purge.spec

# validate the installer script (runs on any OS)
python installer\check_iss.py

# compile the installer
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\devil_purge.iss
```

Output: `installer\output\DevilPurge-Setup-2.2.4.exe`

---

## 5. What the installer does

| Action | Detail |
|---|---|
| Files | copied to `{autopf}\Devil Purge\` (default `C:\Program Files\Devil Purge`) |
| Shortcuts | Start Menu, plus optional Desktop and Quick Launch |
| Add/Remove Programs | entry with icon and version |
| Admin | **not required to install** (`PrivilegesRequired=lowest`); the app requests UAC only when it needs it |
| Architecture | 64-bit Windows 10/11 |
| Uninstall | removes `{app}` and asks whether to keep your data (`%LOCALAPPDATA%\DevilPurge` — logs, backups, size cache) |
| Console | never opens (`console=False` in the spec, plus a pythonw-style launch) |

Because `PrivilegesRequiredOverridesAllowed=dialog` is set, the installer offers
both "install for me only" and "install for all users".

---

## 6. Where the icon appears

The same `.ico` (seven sizes) is used in four places, so the app has one
identity everywhere:

| Place | Set by |
|---|---|
| `DevilPurge.exe` file icon | PyInstaller spec (`icon=`) |
| Installer file and Add/Remove Programs | `SetupIconFile`, `UninstallDisplayIcon` |
| Start Menu / Desktop shortcuts | `[Icons]` → `IconFilename` |
| **Running app: taskbar, Alt-Tab, title bar** | `dp/ui.py` `_apply_window_icon()` |

> The last one was initially missed: install was correct but the taskbar still
> showed the Tk feather. The 16/24/32 px entries are drawn separately rather
> than downscaled, so the skull stays recognisable at small sizes.
> Preview: `assets/devil_purge.png`

To change the icon, edit `installer/make_icon.py`, run
`python installer/make_icon.py`, and update `_apply_window_icon` in `dp/ui.py`.

---

## 7. Verifying a build

```powershell
python installer\check_iss.py             # structure, GUID, paths, icon
python -m pytest tests\test_packaging.py  # packaging tests
```

`check_iss.py` catches:

- a malformed or incomplete GUID (`AppId`) — which breaks install and upgrade
- unknown `[Section]` names and missing required `[Setup]` directives
- `Source:` files that do not exist without a skip flag
- `SetupIconFile` pointing at a missing `.ico`
- unbalanced braces outside `{#Define}` placeholders
- **a mismatch between the exe name in the spec and in the iss**

---

## 8. Common problems

> Full list: [`TROUBLESHOOTING.md`](TROUBLESHOOTING.md)

| Problem | Cause | Fix |
|---|---|---|
| `iscc` not recognised | Inno Setup is not on PATH | `build_installer.bat` searches the default paths; otherwise reinstall Inno Setup |
| `Unknown Bitness value "x64compatible"` | Inno Setup older than 6.3 | the `.iss` uses `ArchitecturesAllowed=x64` — if it still fails, upgrade to 6.4+ |
| `Source file ... DevilPurge.exe does not exist` | PyInstaller was not run | use `build_installer.bat`, or run the `pyinstaller` step first |
| `Cannot find icon file` | `assets\devil_purge.ico` is missing | run `python installer\make_icon.py` |
| SmartScreen / AV warning | unsigned exe | sign the code, or tell users "More info → Run anyway"; UPX is disabled to reduce false positives |
| App opens but nothing appears | no console, so errors are invisible | read `%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log`, or run with `--console` |
| 2–4 s delay on first launch | onefile unpacking | normal; set `ONEFILE = False` in the spec for a folder build |

---

## 9. Releasing a new version

1. `dp/config.py` → `VERSION = "2.2.4"`
2. `installer/devil_purge.iss` → `#define MyAppVersion "2.2.4"`
3. rebuild

> Never change `AppId` — it is how Windows identifies the app. Changing it makes
> the old version linger as a separate application.

`tests/test_packaging.py::test_version_matches_the_app` fails if the two
version strings drift apart, so this cannot be forgotten silently.

---

## 10. File list

```
installer/
├── devil_purge.iss          Inno Setup script (main)
├── devil_purge.spec         PyInstaller spec
├── build_installer.bat      one-click build (Windows)
├── build_installer.ps1      same, in PowerShell
├── check_iss.py             validates the script before compiling (cross-platform)
├── make_icon.py             regenerates the icon set
└── assets/
    ├── devil_purge.ico      16-256 px, seven sizes
    └── devil_purge.png      for the wizard and documentation
```
