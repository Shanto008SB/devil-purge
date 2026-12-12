# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec — builds the windowed executable that the Inno Setup
installer ships.

    pyinstaller --noconfirm --clean installer/devil_purge.spec

Notes
-----
* ``console=False``  → the .exe never allocates a console window (pythonw-like).
* ``onefile``        → single self-contained exe (first start ~2-4 s unpack).
  Set ONEFILE = False for a folder build (faster start, needed if you prefer
  Inno to install many small files).
* tkinter is *not* excluded: the GUI needs it. Keep the default excludes.
"""
import sys
from pathlib import Path

project_root = Path(SPECPATH).resolve().parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

ONEFILE = True
APP_NAME = "DevilPurge"
ICON_PATH = str(project_root / "installer" / "assets" / "devil_purge.ico")

# ── bundled data ──────────────────────────────────────────────────────
# The icon MUST land in an "assets" folder: dp.config.icon_path() looks for
# assets/devil_purge.ico inside the bundle (sys._MEIPASS).
datas = [(str(project_root / "installer" / "assets" / "devil_purge.ico"),
          "assets")]

# The splash wallpaper is optional — ship it only if the file is present.
_wallpaper = project_root / "Wallpaper.png"
if _wallpaper.is_file():
    datas.append((str(_wallpaper), "."))

a = Analysis(
    [str(project_root / "devil_purge.py")],
    pathex=[str(project_root)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "PIL.Image",
        "PIL.ImageTk",
        "PIL.ImageDraw",
        "PIL.ImageFilter",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[
        # keep the exe lean: none of these are used by a Tk app
        "matplotlib", "numpy", "pandas", "scipy", "pytest",
        "IPython", "notebook", "setuptools", "pip", "wheel",
        "pygame", "PIL.ImageQt", "PyQt5", "PySide2", "PyQt6", "PySide6",
        "tkinter.test", "test", "unittest", "pydoc_data",
    ],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,               # UPX + AV false positives: keep it off
        upx_exclude=[],
        runtime_tmpdir=None,
        console=False,           # ← no terminal window, ever
        disable_windowed_traceback=False,
        argv_emulation=False,
        target_arch=None,
        codesign_identity=None,
        entitlements_file=None,
        icon=ICON_PATH,
        uac_admin=False,         # elevation is requested at runtime via UAC
        version=None,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=APP_NAME,
        debug=False,
        strip=False,
        upx=False,
        console=False,
        icon=ICON_PATH,
        uac_admin=False,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        upx_exclude=[],
        name=APP_NAME,
    )
