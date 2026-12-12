# Build errors — what can go wrong and how to fix it

If `build_installer.bat` stops at any step, find the **last few lines** of the
error message below.

---

## 1. `SyntaxError: invalid syntax` in `installer\devil_purge.spec`

**Cause:** the spec file is Python source; a syntax error stops PyInstaller
before it starts.
**Fix:** use the current `installer\devil_purge.spec`. The test
`tests/test_packaging.py::TestSpecCompiles` guards this now.

If the same kind of error mentions **strange characters** (`ΓÇª`, `GÇö`) in a
`.iss` or `.bat` file, its line endings or encoding are damaged. Copy the file
again from the repository.

---

## 2. `Parameter "Flags" includes an unknown flag` (Inno Setup)

**Cause:** flags from `[Files]` / `[Run]` were used in `[Icons]`.
`[Icons]` does **not** accept `shellexec`, `skipifsourcedoesntexist` or
`isreadme`.

| Section | Valid flags |
|---|---|
| `[Files]` | `ignoreversion`, `skipifsourcedoesntexist`, `isreadme`, `recursesubdirs`, … |
| `[Icons]` | `createonlyiffileexists`, `runminimized`, `foldershortcut`, `preventpinning` |
| `[Run]` | `nowait`, `postinstall`, `skipifsilent`, `unchecked`, `shellexec`, … |

**Fix:** run `python installer\check_iss.py`. It catches this **before**
compiling and names the section and the invalid flag.

---

## 3. `'python' is not recognized as an internal or external command`

Python is not on PATH (or only the `py` launcher is installed).

- The build script already tries `py -3` first, so this usually resolves itself.
- Otherwise reinstall Python and tick **"Add python.exe to PATH"**.

---

## 4. `ERROR: Could not find a version that satisfies the requirement pyinstaller`

Network or proxy problem, or the Python version is too old.

```powershell
python -m pip install --upgrade pip
python -m pip install pyinstaller pillow
```

---

## 5. `ModuleNotFoundError: No module named 'PIL'`

Pillow is not installed: `python -m pip install pillow`

---

## 6. `ERROR: Inno Setup 6 not found`

Install it from https://jrsoftware.org/isdl.php and keep
**"Install Inno Setup Preprocessor"** ticked during setup.

---

## 7. `Unknown Bitness value` / `Unknown ArchitecturesAllowed value`

The installed Inno Setup is older than 6.3. The `.iss` uses `x64`, which 6.0+
understands — if it still fails, upgrade to Inno Setup 6.4 or newer.

---

## 8. `Source file "...\dist\DevilPurge.exe" does not exist`

The PyInstaller step failed. Read the error above it. To build only the exe:

```powershell
python -m PyInstaller --noconfirm --clean installer\devil_purge.spec
```

---

## 9. `Cannot find icon file "assets\devil_purge.ico"`

The icon is missing or the path is wrong. Copy the whole `installer\assets\`
folder from the repository, or regenerate it:

```powershell
python installer\make_icon.py
```

---

## 10. `iscc` succeeded but `output\` is empty

`OutputDir=output` in `[Setup]` is relative to `installer\`. Look in
`installer\output\`, not `dist\`.

---

## 11. SmartScreen or antivirus blocked the installer

Expected: the exe is unsigned. Choose **More info → Run anyway**. If you have a
code-signing certificate, sign it with `SignTool`.

---

## 12. The app does not open — start here

Double-click **`DIAGNOSE.bat`** in the repository folder. It writes
`DevilPurge-diagnose.txt` (whether the exe exists, the last 60 log lines, the
exit code of a console launch). Send that file and the problem becomes visible.

Since 2.1.7 a failed start is no longer silent: a **dialog** appears and
`%LOCALAPPDATA%\DevilPurge\logs\startup-error.txt` is written.

---

## 13. Log says "re-launched with administrator rights" and then nothing

This meant the elevated copy died on start-up while the first copy had already
closed — no window and no error.

**Fixed in 2.1.7:** the app no longer asks for elevation at start-up, so it
always opens. When admin rights are needed, click the **○ LIMITED** badge in the
top right and the app restarts elevated. To force it from the CLI, use
`DevilPurge.exe --elevate`.

---

## 14. The build succeeded but the app does not open (nothing happens)

There is no console, so errors are invisible. Run it like this:

```powershell
python devil_purge.py --console
```

or read `%LOCALAPPDATA%\DevilPurge\logs\devilpurge.log`.

---

## 15. `PermissionError: [WinError 5]` during the build

`dist\` or `build\` is locked by a running `DevilPurge.exe`. End it in Task
Manager, or delete the `build` and `dist` folders and run the build again.

---

## Check before building

```powershell
python installer\check_iss.py              # the .iss script
python -m pytest tests\test_packaging.py   # packaging tests
```

If both pass, the build will almost certainly succeed.
