# Running Devil Purge on Windows (step by step)

Following this guide avoids about 90% of the "why is it not working" cases.

---

## 1. What you need

| Item | Requirement |
|---|---|
| Windows | Windows 10 (1903+) or Windows 11 |
| Python | **3.10 or newer** (3.12 / 3.13 preferred) |
| Tkinter | ships with Python from python.org |
| Pillow | optional — only for the wallpaper |
| winget | present on Windows 11; on Windows 10 install **App Installer** from the Store |
| Rights | Administrator for HKLM, services and Program Files cleanup |
| Disk | a System Restore point may be created (~300 MB, at most once per 24 h) |

---

## 2. No console window (the default)

The app runs without a console:

| Situation | What happens |
|---|---|
| Double-click / Desktop shortcut | runs under `pythonw.exe` — **no console** |
| Child process after UAC elevation | re-launched under `pythonw.exe` — **no console** |
| `winget` / `reg` / `taskkill` / `powershell` | run with `CREATE_NO_WINDOW` — not even a flicker |
| Typing a command in cmd yourself | your own terminal stays; no new window opens |

To be certain, run this once — it creates a Desktop shortcut that uses
`pythonw.exe` directly:

```powershell
python devil_purge.py --install-shortcut
```

> Because there is no console, error messages are never printed anywhere. They
> are written to `%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log`, and a fatal
> problem opens its own error dialog.
> For debugging: `python devil_purge.py --console`

---

## 3. The kill-switch: Windows files cannot be deleted

The original v1 deleted parts of Windows during a VS Code uninstall. It had
three causes, all now closed:

| v1 bug | Why it was dangerous | Now |
|---|---|---|
| It emptied **all** of `%TEMP%`, and when `TEMP` was unset `tempfile.gettempdir()` fell back to the **current working directory** | the installed app's folder or Program Files could be wiped | `check_temp_root()` — if the root is not named `temp`/`tmp`, nothing is deleted |
| `Path(os.environ.get("APPDATA", ""))` — empty meant `Path("")`, the **current directory** | the whole program folder became a target | safe fallback when the variable is empty; the planner never proposes the CWD (covered by a test) |
| it built a path from the display name (`Microsoft VS Code`) and ran `rmtree` with **no allow-list** | `C:\Program Files` and even `C:\Windows` were reachable | `dp/guard.py` validates the resolved path before every delete |

**Never deleted (blocked at four layers):**

- `C:\Windows`, `System32`, `SysWOW64`, `WinSxS`, `drivers`, `Fonts`, `Windows\Temp`
- `C:\Program Files`, `Program Files (x86)`, `ProgramData`, `C:\Users`
- `Desktop`, `Documents`, `Downloads`, `Pictures`, `OneDrive`, `AppData\Roaming`, `AppData\Local`, `Temp`
- `Common Files`, `Microsoft`, `NVIDIA Corporation`, `Intel`, `Package Cache`, `node_modules`, `.git`
- registry: `SYSTEM\*`, `Classes`, `Run/RunOnce`, `Windows NT`, `Policies`, Defender — and **any** key outside Add/Remove Programs
- services: `WinDefend`, `wuauserv`, `RpcSs`, `EventLog`, `BFD`, `Dnscache`, `AudioSrv` and other Windows services
- `.NET`, `Visual C++`, Windows SDK / driver packages — "OS stack" entries

**How it works (three layers, each one a backstop for the others):**

```
planner  →  validate_target()      (allowed roots + guard)
         →  assert_deletable()     (immediately before each rmtree, raises)
         →  executor               (a guard failure is reported as a failed step)
```

Even a deliberately broken plan that asks for `C:\Windows\System32` is logged as
**BLOCKED** and the file survives — proven by
`tests/test_guard.py::TestVSCodeIncidentReplay`.

The header always shows a **GUARD ON** badge, and the preview dialog repeats the
safety line.

---

## 4. Install Python

1. Download **Windows installer (64-bit)** from
   https://www.python.org/downloads/windows/
2. On the first screen tick:
   - **Add python.exe to PATH**
   - **Install launcher for all users**
3. **Customize installation** → Optional Features → make sure
   **tcl/tk and IDLE** is ticked (that is Tkinter)
4. Verify in PowerShell:

```powershell
python --version          # must be 3.10 or newer
python -c "import tkinter, sys; print('tk ok', sys.version)"
```

> Do not use the Microsoft Store build of Python — it runs sandboxed and breaks
> elevation and registry access.

---

## 5. Where to put the files

Put the `devil_purge_pro` folder somewhere **you can write to**, and avoid spaces:

```
C:\Tools\devil_purge_pro\              good
C:\Users\me\Desktop\devil_purge_pro\   good
C:\Program Files\...\                  avoid (UAC + read-only)
```

> If you place `Wallpaper.png` next to `devil_purge.py` the splash screen shows it;
> otherwise the splash stays black. Either way is fine.

---

## 6. Pre-flight check

```powershell
cd C:\Tools\devil_purge_pro
python -m dp.selfcheck
```

It prints a list of checks. Fix anything listed under **blocking problems** first.

| Message | Meaning | Fix |
|---|---|---|
| `Running on Windows: FAIL` | you are on Linux/macOS | run it on Windows |
| `winget present: FAIL` | winget is missing | Store → "App Installer" |
| `Administrator rights: FAIL` | not elevated | see step 7 |
| `Tkinter available: FAIL` | Python without Tk | reinstall from python.org with tcl/tk ticked |
| `Pillow ... FAIL` | Pillow missing | `pip install pillow` (not blocking) |

---

## 7. Run it in this order

### Step 1 — Demo (nothing changes)

```powershell
python devil_purge.py --demo
```

Walk through the UI, the list, the preview and the report. No file or registry
entry is touched.

### Step 2 — Dry run (real list, zero changes)

```powershell
python devil_purge.py --dry-run
```

Shows your real installed applications and builds a plan, but changes nothing.
Check that your target app shows **SAFE** and that drivers show **PROTECTED**.

### Step 3 — Run as administrator

```powershell
# open PowerShell as administrator
cd C:\Tools\devil_purge_pro
python devil_purge.py
```

> If a UAC prompt appears, choose **Yes**. Choosing "No" still lets the app run,
> but in limited mode: HKLM entries, services and Program Files cleanup are
> skipped, and the report says so explicitly.

### Step 4 — First real test: a small, harmless app

Pick something like **7-Zip** or **VLC** (nothing you need), then:

- Restore point: on
- Leftover folders: on
- Registry: on
- Services / Tasks: off for the first run
- `--force`: never on the first run

Press **PREVIEW PLAN ONLY**, read every step, then **UNINSTALL + DEEP CLEAN**.
A **VERIFIED** result at the end means the whole chain works.

---

## 8. Measuring disk usage

```powershell
python devil_purge.py --size-report
python devil_purge.py --size-report --csv C:\Users\me\Desktop\sizes.csv
```

In the GUI: press **Sizes**. Every app's folders are measured (1–2 minutes the
first time, then instant from cache), and the summary dialog shows the total.

> A `~` prefix means the number is the registry estimate because the folder
> could not be found (MSIX/WindowsApps, for example). `≥` means the scan hit its
> time budget.

---

## 9. Cleaning caches without uninstalling

```powershell
# 1) see what is there (nothing is deleted)
python devil_purge.py --clean-cache discord

# 2) apply it
python devil_purge.py --clean-cache discord --apply
```

In the GUI: **CLEAN CACHE ONLY (keep the app)** → review the folder list → tick →
**CLEAR CACHES**.

Deleted: `Cache`, `GPUCache`, `Code Cache`, `Crashpad`, `logs`, `tmp` …
Never deleted: `User Data`, `profiles`, `Local Storage`, `Cookies`,
`Login Data`, `settings`, `config`, `Documents` … (allow-list based)

Close the app first when you can. Files that are in use stay locked and are
reported as "could not be cleared".

---

## 10. Common problems

| Symptom | Cause | Fix |
|---|---|---|
| A cmd window flashes and disappears on double-click | an exception occurred while the console was hidden | check `%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log` |
| `python` is not recognised | not on PATH | use `py -3 devil_purge.py`, or reinstall Python with PATH ticked |
| The UI looks blurry | DPI scaling | already handled (`SetProcessDpiAwareness`); otherwise set Display → Scale to 100% |
| `UnicodeEncodeError` | console code page | every subprocess uses `encoding="utf-8", errors="replace"`; if it persists run `chcp 65001` |
| Nothing happens on double-click | no console, so no message is visible | read the log, or run `python devil_purge.py --console` |
| A console still flashes once | double-click used `python.exe` | run `--install-shortcut` and use the Desktop shortcut (pythonw) |
| "already running" | a previous instance is still open | Task Manager → end `python.exe` / `pythonw.exe` |
| "can't open file" after elevation | relative path | fixed: an absolute script path and an explicit cwd are passed |
| `PermissionError` while deleting a folder | read-only files | fixed: the read-only bit is cleared and the delete retried (`robust_rmtree`) |
| Windows Defender blocks the app | an unsigned script asks for UAC | for development only: `Add-MpPreference -ExclusionPath "C:\Tools\devil_purge_pro"`; for distribution build an exe and sign it |
| The app list is empty | the ARP registry could not be read | run as administrator, then `python -m dp.selfcheck` |

---

## 11. Four safety rules

1. **Never use `--force` on the first run.** It bypasses the vendor's own safety
   prompts.
2. **Anything marked PROTECTED is never uninstalled** — that is by design
   (drivers, runtimes, OS components).
3. For anything large, make your own restore point as well:
   ```powershell
   Checkpoint-Computer -Description "before devil purge" -RestorePointType MODIFY_SETTINGS
   ```
4. Registry keys are backed up to `%LOCALAPPDATA%\DevilPurge\backups\` before
   deletion — double-click a `.reg` file there to restore it.

---

## 12. The easy path: use the ready-made installer

If you only want to use the app, double-click
`installer\output\DevilPurge-Setup-2.2.4.exe` → Install → done.

To build the installer yourself, double-click
**`installer\build_installer.bat`** — see
[`installer/README_INSTALLER.md`](installer/README_INSTALLER.md).

---

## 13. Building a standalone exe with PyInstaller

```powershell
pip install pyinstaller pillow
pyinstaller --noconfirm --clean installer\devil_purge.spec
```

- The spec sets `console=False`, so the log file is the only diagnostic
  (`%LOCALAPPDATA%\DevilPurge\logs`)
- Sign the executable before distributing it, or SmartScreen and antivirus
  products will warn
- A onefile build takes 2–4 seconds on first launch while it unpacks — normal

---

## 14. Summary

```powershell
# once: a console-free Desktop shortcut
python devil_purge.py --install-shortcut

# verify
python -m dp.selfcheck

# look around safely
python devil_purge.py --demo
python devil_purge.py --dry-run

# real run (in an administrator PowerShell)
python devil_purge.py
```

If you get stuck, send the log file — every step, every subprocess call and the
reason for every failure is recorded in it.
