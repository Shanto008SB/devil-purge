"""
Devil Purge Pro — configuration, theme and constants.

Nothing OS-specific lives here, so this module imports on any platform.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

APP_NAME = "Devil Purge"
EDITION = "Guardian_X Pro"
VERSION = "2.2.4"

# ── Filesystem locations ──────────────────────────────────────────────
SCRIPT_DIR = Path(__file__).resolve().parent.parent


def resource_path(name: str) -> Path:
    """
    Locate a bundled resource both when running from source and from a
    PyInstaller bundle (``sys._MEIPASS`` / ``sys.executable`` folder).
    """
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / name)
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).parent / name)
    candidates.append(SCRIPT_DIR / name)
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[-1]


WALLPAPER = resource_path("Wallpaper.png")

# ── Branding assets (icon is bundled by PyInstaller into assets/) ──────
ICON_NAME = "devil_purge.ico"


def icon_path() -> Path | None:
    """
    Find the window/shortcut icon.

    * frozen build  → <bundle>/assets/devil_purge.ico
    * source run    → <project>/installer/assets/devil_purge.ico
    * None          → no icon shipped (the app still works, Tk draws its own)
    """
    for candidate in (
        resource_path(f"assets/{ICON_NAME}"),
        resource_path(ICON_NAME),
        SCRIPT_DIR / "installer" / "assets" / ICON_NAME,
    ):
        try:
            if Path(candidate).is_file():
                return Path(candidate)
        except OSError:
            continue
    return None


# The running .exe itself carries the icon on Windows (Explorer/Taskbar) —
# embedders of the Taskbar thumbbar read the *window* icon, which we set from
# this file, and the AppUserModelID groups it with the exe.
APP_USER_MODEL_ID = "GuardianX.DevilPurge.2"


def user_data_dir() -> Path:
    """Per-user writable folder for logs / backups / config (Windows-aware)."""
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Local"
    else:
        root = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
    folder = root / "DevilPurge"
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return folder


LOG_DIR = user_data_dir() / "logs"
BACKUP_DIR = user_data_dir() / "backups"

# ── Tunables (no more magic numbers scattered around) ─────────────────
TEMP_MAX_AGE_DAYS = 7                 # Disk Cleanup style: only old files
WINGET_LIST_TIMEOUT = 120
WINGET_UNINSTALL_TIMEOUT = 600
UNINSTALLER_TIMEOUT = 600
VERIFY_TIMEOUT = 90
PROCESS_KILL_TIMEOUT = 60
RESTORE_POINT_TIMEOUT = 300
SHELL_TIMEOUT = 300
LOG_TAIL_CHARS = 400                  # how much subprocess output we echo
MAX_LOG_LINES = 5000                  # GUI log buffer cap
SPLASH_W, SPLASH_H = 620, 380
FADE_STEP, FADE_DELAY = 0.07, 30
PROGRESS_STEPS = [
    (10, "Checking admin privileges…"),
    (30, "Indexing installed applications…"),
    (55, "Reading uninstall registry keys…"),
    (75, "Cross-checking winget database…"),
    (90, "Arming the clean engine…"),
    (100, "Launching Devil Purge ✓"),
]
PREVIEW_ON_SECONDS = 400

# Root folders we are ever willing to delete *inside*.
ALLOWED_DELETE_ROOTS = (
    r"C:\Program Files",
    r"C:\Program Files (x86)",
    r"C:\ProgramData",
)
USER_DELETE_ROOTS = ("APPDATA", "LOCALAPPDATA")   # resolved from env at runtime

# Executables we accept as a legitimate registry UninstallString entrypoint.
TRUSTED_UNINSTALLERS = (
    "msiexec.exe",
    "unins000.exe",
    "uninst.exe",
    "uninstall.exe",
    "unwise.exe",
    "setup.exe",
    "_unins_",
    "uninstall_",
)

PALETTE = {
    "bg": "#0d0d0f",
    "surface": "#13131a",
    "card": "#1a1a26",
    "border": "#2a2a40",
    "accent": "#e63946",
    "accent2": "#ff6b6b",
    "teal": "#00b4d8",
    "text": "#e8e8f0",
    "muted": "#6b6b8a",
    "success": "#2dc653",
    "warning": "#f4a261",
    "danger": "#e63946",
    "log_bg": "#09090e",
}

RISK_COLOR = {
    "safe": PALETTE["success"],
    "warn": PALETTE["warning"],
    "block": PALETTE["danger"],
}

RISK_ORDER = {"safe": 0, "warn": 1, "block": 2}


@dataclass
class CleanOptions:
    """What the user asked us to touch. Defaults are the safe ones."""

    uninstall: bool = True
    kill_processes: bool = True
    delete_folders: bool = True
    clean_registry: bool = True
    clean_temp: bool = True
    clean_startup: bool = True
    clean_tasks: bool = False          # advanced / opt-in
    clean_services: bool = False       # advanced / opt-in
    restore_point: bool = True
    force: bool = False                # winget --force (off by default!)
    dry_run: bool = False
    allow_warn_risk: bool = False      # user explicitly accepted warnings
    keep_backup: bool = True           # .reg backup of deleted keys

    def summary(self) -> list[str]:
        flags = []
        if self.restore_point:
            flags.append("restore-point")
        if self.uninstall:
            flags.append("uninstall" + (" (force)" if self.force else ""))
        if self.kill_processes:
            flags.append("processes")
        if self.delete_folders:
            flags.append("folders")
        if self.clean_registry:
            flags.append("registry")
        if self.clean_startup:
            flags.append("startup")
        if self.clean_tasks:
            flags.append("tasks")
        if self.clean_services:
            flags.append("services")
        if self.clean_temp:
            flags.append("temp")
        return flags


@dataclass
class AppRecord:
    """One installed application, assembled from registry + winget data."""

    name: str
    version: str = ""
    publisher: str = ""
    install_location: str = ""
    uninstall_string: str = ""
    quiet_uninstall_string: str = ""
    key_path: str = ""                 # ARP registry path (relative to hive)
    hive: int = 0
    view: int = 0                      # KEY_WOW64_* flag used to open it
    system_component: bool = False
    windows_installer: bool = False
    estimated_size_kb: int = 0
    source: str = "registry"          # registry | store | winget
    package_full_name: str = ""       # MSIX identity (Store apps only)
    winget_id: str = ""
    risk: str = "safe"
    risk_reasons: list[str] = field(default_factory=list)
    measured_bytes: int = 0            # real disk usage (folders walked)
    measured_at: float = 0.0
    measured_paths: str = ""           # what was measured, for transparency
    size_truncated: bool = False       # time budget hit → lower bound
    size_source: str = "registry"      # registry | measured

    @property
    def display_publisher(self) -> str:
        return self.publisher or "—"

    @property
    def uid(self) -> str:
        return f"{self.hive}:{self.view}:{self.key_path}" if self.key_path else self.name

    @property
    def size_mb(self) -> float:
        """Best known size in MB (measured wins over the registry estimate)."""
        if self.measured_bytes:
            return round(self.measured_bytes / (1024 * 1024), 1)
        if self.estimated_size_kb:
            return round(self.estimated_size_kb / 1024, 1)
        return 0.0

    @property
    def size_bytes(self) -> int:
        if self.measured_bytes:
            return self.measured_bytes
        return int(self.estimated_size_kb or 0) * 1024

    @property
    def has_real_size(self) -> bool:
        return bool(self.measured_bytes)


