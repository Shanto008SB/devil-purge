"""
Windows platform wrapper — every ctypes / winreg detail lives here so the rest
of the app imports nothing OS-specific. On non-Windows every function degrades
gracefully (returns empty / False) which keeps the project importable and lets
the unit tests run anywhere.
"""
from __future__ import annotations

import csv
import io
import os
import re
import subprocess
import sys
from pathlib import Path

import logging

log = logging.getLogger("devilpurge.winapi")

from .config import RESTORE_POINT_TIMEOUT, SHELL_TIMEOUT, VERIFY_TIMEOUT, WINGET_LIST_TIMEOUT

IS_WINDOWS = sys.platform.startswith("win")

# Set by the entry point when the user declined UAC, so the UI does not ask twice.
ELEVATION_DECLINED = False

# `import winreg` only exists on Windows. The try/except keeps this module
# importable everywhere (tests, Linux dev) — the old version crashed on the
# `import winreg` line before the fallback could ever run.
try:  # pragma: no cover - platform branch
    import ctypes
except ImportError:  # pragma: no cover
    ctypes = None        # type: ignore[assignment]

try:  # pragma: no cover - platform branch
    import winreg
except ImportError:  # pragma: no cover
    winreg = None        # type: ignore[assignment]


def windows_path(name: str) -> Path | None:
    """Resolve a well-known Windows folder even when the env var is unset.

    `%PROGRAMFILES(X86)%` is NOT a valid environment-variable name (parentheses),
    so `os.environ.get` always misses it. Derive it from WOW64 redirection the
    way Windows itself does.
    """
    if name == "PROGRAMFILES(X86)":
        env = os.environ.get("ProgramW6432") or os.environ.get("PROGRAMFILES")
        base = Path(env) if env else Path(r"C:\Program Files")
        return base.parent / "Program Files (x86)"
    value = os.environ.get(name) or os.environ.get(name.title())
    if value:
        return Path(value)
    defaults = {
        "PROGRAMFILES": r"C:\Program Files",
        "PROGRAMDATA": r"C:\ProgramData",
    }
    return Path(defaults[name]) if name in defaults else None


def user_shell_folders() -> list[Path]:
    """%APPDATA% / %LOCALAPPDATA% with a sane fallback off-Windows."""
    out: list[Path] = []
    for name in ("APPDATA", "LOCALAPPDATA"):
        value = os.environ.get(name)
        out.append(Path(value) if value else Path.home() / "AppData" / (
            "Roaming" if name == "APPDATA" else "Local"))
    return out

# Registry roots we scan for "Programs and Features" entries.
ARP_PATHS = (
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "HKLM"),
    (r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", "HKLM"),
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "HKCU"),
    # Per-user (non-admin) installs: VS Code "user setup", Brave, Zoom, Teams(1:1),
    # Discord, OneDrive and most Electron apps live here. Without these branches
    # the inventory silently misses them on an un-elevated scan.
    (r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", "HKCU"),
)

# MSIX / Microsoft Store packages, via the Windows PowerShell Appx module.
# Registry ARP has no entry for these at all.
APPX_SCRIPT = (
    "$ErrorActionPreference='SilentlyContinue';"
    "Get-AppxPackage | ForEach-Object {"
    " $n=$_;"
    " $mf=$null;"
    " try { $mf=(Get-AppxPackageManifest -Package $n.PackageFullName).Package } catch {}"
    " $shown='';"
    " try {"
    "   $shown=$mf.Properties.DisplayName;"
    "   if ($shown -like '@*' -or $shown -like 'ms-resource:*' -or"
    "       [string]::IsNullOrWhiteSpace($shown)) {"
    "     $shown=$n.Name }"
    " } catch { $shown=$n.Name }"
    " [pscustomobject]@{"
    "  Name=$n.Name; PackageFullName=$n.PackageFullName;"
    "  DisplayName=$shown; Version=$n.Version;"
    "  Publisher=$n.PublisherDisplayName;"
    "  InstallLocation=$n.InstallLocation;"
    "  SignatureKind=$n.SignatureKind;"
    "  IsFramework=$n.IsFramework;"
    "  NonRemovable=($null -ne $mf -and $mf.Properties.NonRemovable -eq 'true');"
    " } } | ConvertTo-Json -Compress -Depth 3"
)

# Shown in the UI when the machine-wide (all-users) package list is unreadable.
APPX_ADMIN_NOTE = (
    "Without administrator rights only YOUR OWN Store packages can be listed. "
    "Windows hides the all-users list from a normal process."
)

REG_VIEWS = ((0x0100, "64"), (0x0200, "32"))   # KEY_WOW64_64KEY / KEY_WOW64_32KEY


# ──────────────────────────────────────────────────────────────────
#  Small helpers
# ──────────────────────────────────────────────────────────────────
def _subprocess_kwargs() -> dict:
    """Platform-safe kwargs (STARTUPINFO does not exist off-Windows)."""
    kwargs: dict = {}
    if not IS_WINDOWS:
        return kwargs
    kwargs["creationflags"] = 0x08000000          # CREATE_NO_WINDOW
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    kwargs["startupinfo"] = startupinfo
    return kwargs


def run_cmd(args: list[str], timeout: int = SHELL_TIMEOUT,
            cwd: str | None = None) -> tuple[int, str, str]:
    """Run a command without a console window and with a hard timeout."""
    kwargs: dict = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "cwd": cwd,
    }
    kwargs.update(_subprocess_kwargs())
    try:
        proc = subprocess.run(args, **kwargs)
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except FileNotFoundError:
        return 127, "", f"program not found: {args[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"timed out after {timeout}s: {' '.join(args[:3])}…"
    except OSError as exc:
        return 1, "", f"OS error: {exc}"


def first_meaningful_line(text: str, limit: int = 200) -> str:
    """winget/reg output is noisy — surface the first line worth reading."""
    for raw in (text or "").splitlines():
        line = raw.strip().strip("-—│|").strip()
        if not line:
            continue
        if line.lower().startswith(("name ", "id ", "version ", "---")):
            continue
        return line[:limit]
    return ""


def winget_available() -> bool:
    code, _, _ = run_cmd(["winget", "--version"], timeout=30)
    return code == 0


# ──────────────────────────────────────────────────────────────────
#  Inventory (M1: no fragile column parsing — registry first, winget as hint)
# ──────────────────────────────────────────────────────────────────
def _reg_str(key, name: str) -> str:  # pragma: no cover - needs registry
    try:
        value, _ = winreg.QueryValueEx(key, name)
        return "" if value is None else str(value)
    except OSError:
        return ""


def _reg_int(key, name: str) -> int:  # pragma: no cover - needs registry
    try:
        value, _ = winreg.QueryValueEx(key, name)
        return int(value)
    except (OSError, ValueError, TypeError):
        return 0


def _hive_const(hive_name: str):  # pragma: no cover - needs registry
    return winreg.HKEY_LOCAL_MACHINE if hive_name == "HKLM" else winreg.HKEY_CURRENT_USER


def list_installed_apps() -> list[dict]:
    """
    Read every ARP (Add/Remove Programs) entry. Unlike 'winget list' text
    scraping this works on localised Windows and older winget builds, and it
    gives us the metadata needed for safe deletion.
    """
    if not IS_WINDOWS:  # pragma: no cover - platform branch
        return []

    collected: list[dict] = []
    for rel_path, hive_name in ARP_PATHS:  # pragma: no cover - needs registry
        for view_flag, _view_name in REG_VIEWS:
            try:
                with winreg.OpenKey(_hive_const(hive_name), rel_path, 0,
                                    winreg.KEY_READ | view_flag) as root:
                    sub_count = winreg.QueryInfoKey(root)[0]
                    for i in range(sub_count):
                        try:
                            sub_name = winreg.EnumKey(root, i)
                            with winreg.OpenKey(root, sub_name) as key:
                                name = (_reg_str(key, "DisplayName") or
                                        _reg_str(key, "QuietDisplayName")).strip()
                                if not name:
                                    continue
                                collected.append({
                                    "name": name,
                                    "version": _reg_str(key, "DisplayVersion"),
                                    "publisher": _reg_str(key, "Publisher"),
                                    "install_location": _reg_str(key, "InstallLocation"),
                                    "uninstall_string": _reg_str(key, "UninstallString"),
                                    "quiet_uninstall_string": _reg_str(key, "QuietUninstallString"),
                                    "system_component": _reg_int(key, "SystemComponent") == 1,
                                    "windows_installer": bool(_reg_int(key, "WindowsInstaller")),
                                    "estimated_size_kb": _reg_int(key, "EstimatedSize"),
                                    "key_path": f"{rel_path}\\{sub_name}",
                                    "hive": _hive_const(hive_name),
                                    "view": view_flag,
                                    "source": "registry",
                                })
                        except OSError:
                            continue
            except OSError:
                continue

    unique: dict[tuple[str, str], dict] = {}
    for entry in collected:  # pragma: no cover - needs registry
        unique.setdefault((entry["name"].lower(), entry["version"].lower()), entry)

    for entry in list_store_apps():
        unique.setdefault((entry["name"].lower(), entry["version"].lower()), entry)

    return sorted(unique.values(), key=lambda a: a["name"].lower())


def registry_branch_counts() -> dict[str, int]:
    """
    How many ARP entries each registry branch contributed.

    Used by ``--scan-report``: if a branch returns 0 while the machine clearly
    has apps there, the cause is a permission or a mis-detected 32/64-bit view,
    not "the app has nothing installed".
    """
    if not IS_WINDOWS:  # pragma: no cover - platform branch
        return {}
    counts: dict[str, int] = {}
    for rel_path, hive_name in ARP_PATHS:  # pragma: no cover - needs registry
        label = f"{hive_name} " + ("WOW6432" if "WOW6432Node" in rel_path else "native")
        total = 0
        for view_flag, view_name in REG_VIEWS:
            try:
                with winreg.OpenKey(_hive_const(hive_name), rel_path, 0,
                                    winreg.KEY_READ | view_flag) as root:
                    total += winreg.QueryInfoKey(root)[0]
            except OSError:
                continue
        counts[f"{label} ({view_name}-view)"] = total
    return counts


def list_store_apps(timeout: int = 45) -> list[dict]:
    """
    Microsoft Store / MSIX packages (Teams, WhatsApp, Spotify, Paint, …).

    These have no Add/Remove Programs registry key, so a registry-only scan
    shows an incomplete machine. Removal goes through PowerShell
    (Remove-AppxPackage); the planner knows that and never tries a path delete.

    Never raises: a locked-down PowerShell policy must not break the inventory.
    """
    if not IS_WINDOWS:  # pragma: no cover - platform branch
        return []
    try:  # pragma: no cover - needs PowerShell
        code, out, _err = run_cmd(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             APPX_SCRIPT],
            timeout=timeout,
        )
        if code != 0 or not out.strip():
            return []
        import json
        payload = json.loads(out)
    except Exception as exc:  # pragma: no cover
        log.debug("Appx enumeration failed: %s", exc)
        return []

    if isinstance(payload, dict):
        payload = [payload]

    apps: list[dict] = []
    for item in payload:
        name = str(item.get("DisplayName") or item.get("Name") or "").strip()
        if not name:
            continue
        package_name = str(item.get("Name") or "")
        signature = str(item.get("SignatureKind") or "").lower()

        # Windows inbox packages: no real display name, publisher "CN=Microsoft
        # Windows", framework/System signature, or explicitly non-removable.
        # Many show up as a bare GUID (e.g. 1527c705-839a-4832-9118-…).
        looks_system = (
            signature in ("system", "windows")
            or bool(item.get("IsFramework"))
            or bool(item.get("NonRemovable"))
            or package_name.startswith("Microsoft.Windows.")
            or str(item.get("Publisher") or "").startswith(("CN=Microsoft Windows", "CN=Microsoft Corporation"))
            or len(name) >= 28 and name.count("-") >= 4 and " " not in name
        )
        if looks_system:
            name = name if not looks_system else (name or package_name)

        # "Microsoft.ApplicationCompatibilityEnhancements_1.2511.9.0_x64__8wekyb3d8bbwe"
        # -> "Microsoft ApplicationCompatibilityEnhancements"  (metadata noise)
        if "_" in name and name.count("_") >= 2:
            name = name.split("_")[0].replace(".", " ").strip()

        is_system = looks_system
        apps.append({
            "name": name,
            "version": str(item.get("Version") or ""),
            "publisher": str(item.get("Publisher") or ""),
            "install_location": str(item.get("InstallLocation") or ""),
            "uninstall_string": "",
            "quiet_uninstall_string": "",
            "system_component": is_system,
            "windows_installer": False,
            "estimated_size_kb": 0,
            "key_path": "",
            "hive": 0,
            "view": 0,
            "source": "store",
            "package_full_name": str(item.get("PackageFullName") or ""),
        })
    return apps


def winget_list_ids() -> dict[str, str]:
    """
    Best-effort mapping of lower-cased display name -> winget Id, using JSON
    output so column alignment can never break parsing (M1).
    """
    if not IS_WINDOWS:  # pragma: no cover - platform branch
        return {}
    code, out, _ = run_cmd(
        ["winget", "list", "--accept-source-agreements",
         "--disable-interactivity", "--output", "json"],
        timeout=WINGET_LIST_TIMEOUT,
    )
    if code != 0 or not out.strip():
        return {}

    mapping: dict[str, str] = {}
    try:  # pragma: no cover - depends on winget build
        import json
        payload = json.loads(out)
        rows = payload.get("Data") or payload.get("data") or []
        for row in rows:
            name = (row.get("Name") or row.get("name") or "").strip().lower()
            wid = (row.get("Id") or row.get("id") or "").strip()
            if name and wid:
                mapping.setdefault(name, wid)
        return mapping
    except Exception:
        pass

    # Fallback: CSV-ish text output (some winget builds ignore --output json).
    for row in csv.reader(io.StringIO(out)):  # pragma: no cover
        if len(row) >= 2:
            name, wid = row[0].strip().lower(), row[1].strip()
            if name and wid and not name.startswith("name"):
                mapping.setdefault(name, wid)
    return mapping


def build_winget_uninstall_argv(winget_id: str, force: bool = False,
                                exact: bool = True) -> list[str]:
    """Deterministic winget uninstall command line (unit-testable)."""
    argv = ["winget", "uninstall", "--id", winget_id]
    if exact:
        argv.append("--exact")
    if force:
        argv.append("--force")
    argv += ["--accept-source-agreements", "--accept-package-agreements",
             "--disable-interactivity"]
    return argv


def winget_still_installed(winget_id: str) -> bool:
    """H3: verify an uninstall actually happened."""
    if not IS_WINDOWS or not winget_id:  # pragma: no cover - platform branch
        return False
    code, out, _ = run_cmd(
        ["winget", "list", "--id", winget_id, "--exact",
         "--accept-source-agreements", "--disable-interactivity"],
        timeout=VERIFY_TIMEOUT,
    )
    if code != 0:
        return False
    return winget_id.lower() in out.lower()


def registry_key_exists(entry: dict) -> bool:
    if not IS_WINDOWS or not entry.get("key_path"):  # pragma: no cover
        return False
    try:  # pragma: no cover - needs registry
        with winreg.OpenKey(entry["hive"], entry["key_path"], 0,
                            winreg.KEY_READ | int(entry.get("view", 0))):
            return True
    except OSError:
        return False


# ──────────────────────────────────────────────────────────────────
#  Processes (H2: kill by executable path, never by display name)
# ──────────────────────────────────────────────────────────────────
def processes_under(folder: str) -> list[tuple[int, str]]:
    """
    Return (pid, exe_path) for processes whose image lives inside ``folder``.
    Uses a CIM query through PowerShell so no extra dependency is required.
    """
    if not IS_WINDOWS or not folder or not os.path.isdir(folder):  # pragma: no cover
        return []
    folder_norm = os.path.normcase(os.path.normpath(folder))
    script = ("Get-CimInstance Win32_Process | "
              "Select-Object ProcessId,ExecutablePath | "
              "ConvertTo-Csv -NoTypeInformation")
    code, out, _ = run_cmd(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        timeout=60,
    )
    if code != 0:  # pragma: no cover
        return []

    found: list[tuple[int, str]] = []
    for row in csv.reader(io.StringIO(out)):  # pragma: no cover
        if len(row) < 2 or row[0].strip('"').lower() == "processid":
            continue
        pid_raw, exe = row[0].strip('"'), row[1].strip('"')
        if not exe or not pid_raw.isdigit():
            continue
        exe_norm = os.path.normcase(os.path.normpath(exe))
        if exe_norm == folder_norm or exe_norm.startswith(folder_norm + os.sep):
            found.append((int(pid_raw), exe))
    return found


def kill_pid(pid: int) -> tuple[bool, str]:
    code, out, err = run_cmd(["taskkill", "/F", "/T", "/PID", str(pid)], timeout=30)
    return code == 0, first_meaningful_line(out or err, 120)


def list_tasks_matching(app_name: str) -> list[str]:
    """Scheduled tasks whose name references the app."""
    if not IS_WINDOWS:  # pragma: no cover
        return []
    code, out, _ = run_cmd(["schtasks", "/Query", "/FO", "CSV", "/NH"], timeout=90)
    if code != 0:  # pragma: no cover
        return []
    needle = re.sub(r"[^a-z0-9]", "", (app_name or "").lower())
    if len(needle) < 4:
        return []
    hits: list[str] = []
    for row in csv.reader(io.StringIO(out)):  # pragma: no cover
        if not row:
            continue
        task_name = row[0].strip('"')
        if needle in re.sub(r"[^a-z0-9]", "", task_name.lower()):
            hits.append(task_name)
    return hits


def list_services_matching(app_name: str) -> list[str]:
    if not IS_WINDOWS:  # pragma: no cover
        return []
    code, out, _ = run_cmd(["sc", "query", "type=", "service", "state=", "all"], timeout=90)
    if code != 0:  # pragma: no cover
        return []
    needle = (app_name or "").lower()
    if len(needle) < 4:
        return []
    matched: list[str] = []
    pending = ""
    for line in out.splitlines():  # pragma: no cover
        if line.startswith("SERVICE_NAME:"):
            pending = line.split(":", 1)[1].strip()
        elif "DISPLAY_NAME:" in line and pending:
            display = line.split(":", 1)[1].strip()
            if needle in display.lower() or needle in pending.lower():
                matched.append(pending)
            pending = ""
    return matched


# ──────────────────────────────────────────────────────────────────
#  Startup entries
# ──────────────────────────────────────────────────────────────────
RUN_KEYS = (
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "HKLM"),
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run", "HKCU"),
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce", "HKLM"),
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce", "HKCU"),
)


def find_startup_entries(app_name: str, install_location: str = "") -> list[dict]:
    """Values under the Run keys that point at this app."""
    if not IS_WINDOWS:  # pragma: no cover
        return []
    needle = (app_name or "").lower()
    folder = (install_location or "").lower()
    hits: list[dict] = []
    for rel_path, hive_name in RUN_KEYS:  # pragma: no cover
        try:
            with winreg.OpenKey(_hive_const(hive_name), rel_path, 0, winreg.KEY_READ) as key:
                count = winreg.QueryInfoKey(key)[1]
                for i in range(count):
                    try:
                        value_name, value_data, _ = winreg.EnumValue(key, i)
                    except OSError:
                        continue
                    data = str(value_data or "")
                    if (needle and needle in value_name.lower()) or \
                       (folder and folder in data.lower()):
                        hits.append({
                            "hive": _hive_const(hive_name),
                            "hive_name": hive_name,
                            "path": rel_path,
                            "value": value_name,
                            "data": data,
                        })
        except OSError:
            continue
    return hits


def delete_registry_value(hive, rel_path: str, value_name: str) -> tuple[bool, str]:
    if not IS_WINDOWS:  # pragma: no cover
        return False, "not on Windows"
    try:  # pragma: no cover - needs registry
        with winreg.OpenKey(hive, rel_path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, value_name)
        return True, f"deleted value {value_name}"
    except OSError as exc:
        return False, str(exc)


# ──────────────────────────────────────────────────────────────────
#  Registry backup / recursive delete (C4)
# ──────────────────────────────────────────────────────────────────
def delete_key_ex(hive, rel_path: str, view_flag: int) -> tuple[bool, str]:
    """Direct API delete (kept for completeness; reg.exe is preferred)."""
    if not IS_WINDOWS:  # pragma: no cover
        return False, "not on Windows"
    try:  # pragma: no cover - needs registry
        flag = winreg.KEY_WOW64_64KEY if view_flag == 0x0100 else winreg.KEY_WOW64_32KEY
        winreg.DeleteKeyEx(hive, rel_path, flag)
        return True, "deleted via DeleteKeyEx"
    except OSError as exc:
        return False, str(exc)


def backup_registry_key(hive_name: str, rel_path: str, dest_folder: Path) -> Path | None:
    """Export a key to a .reg file before touching it (undo path)."""
    if not IS_WINDOWS:  # pragma: no cover
        return None
    dest_folder.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", rel_path)[-80:]
    out_file = dest_folder / f"{hive_name}_{safe}.reg"
    code, _, _ = run_cmd(["reg", "export", f"{hive_name}\\{rel_path}", str(out_file), "/y"],
                         timeout=60)
    return out_file if code == 0 and out_file.exists() else None


def delete_registry_key(hive_name: str, rel_path: str) -> tuple[bool, str]:
    """
    ``winreg.DeleteKey`` only removes *empty* keys (C4) — use reg.exe /f which
    deletes recursively and reports a real error code.
    """
    if not IS_WINDOWS:  # pragma: no cover
        return False, "not on Windows"
    code, out, err = run_cmd(["reg", "delete", f"{hive_name}\\{rel_path}", "/f"], timeout=60)
    if code == 0:
        return True, "key deleted"
    message = first_meaningful_line(err or out, 160) or f"exit code {code}"
    lowered = message.lower()
    if "unable to find" in lowered or "could not be found" in lowered:
        return True, "key already absent"
    return False, message


def enable_restore_point() -> tuple[bool, str]:
    """Make sure System Restore is usable (off by default on some PCs)."""
    if not IS_WINDOWS:  # pragma: no cover
        return False, "not on Windows"
    code, out, err = run_cmd(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "Enable-ComputerRestore -Drive $env:SystemDrive"],
        timeout=RESTORE_POINT_TIMEOUT,
    )
    return code == 0, first_meaningful_line(out or err, 200)


def create_restore_point(description: str) -> tuple[bool, str]:
    """
    H4: checkpoint before destructive work.

    Two things make this slow or useless in practice and both are reported:
      * System Restore may be disabled — enabling it itself takes a moment.
      * Windows silently refuses more than one checkpoint per 24 hours
        (SystemRestorePointCreationFrequency). The refusal arrives as an error
        after the full PowerShell start-up cost, which looked like a hang.
    """
    if not IS_WINDOWS:  # pragma: no cover
        return False, "not on Windows"
    safe_desc = re.sub(r"[^A-Za-z0-9 ._-]", "", description)[:60].strip() or "DevilPurge"
    ok_enable, enable_msg = enable_restore_point()
    if not ok_enable and enable_msg:
        log.info("Enable-ComputerRestore: %s", enable_msg)
    script = f'Checkpoint-Computer -Description "{safe_desc}" -RestorePointType MODIFY_SETTINGS'
    code, out, err = run_cmd(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
        timeout=RESTORE_POINT_TIMEOUT,
    )
    if code == 0:
        return True, f"Restore point created: {safe_desc}"
    detail = first_meaningful_line(err or out, 200)
    lowered = (detail or "").lower()
    if "frequency" in lowered or "24 hour" in lowered or "4294770688" in lowered:
        return False, ("Windows allows only one restore point per 24 hours, so "
                       "this one was skipped. Nothing was lost — the purge "
                       "continues with the registry backup.")
    if "disabled" in lowered or "system restore" in lowered:
        return False, ("System Restore is disabled on this PC, so no checkpoint "
                       "could be made. The purge continues with the registry "
                       "backup.")
    if code == 124:
        return False, ("Creating the restore point timed out after "
                       f"{RESTORE_POINT_TIMEOUT}s. It may still finish in the "
                       "background; the purge continues.")
    return False, detail or "Checkpoint-Computer failed"


# ──────────────────────────────────────────────────────────────────
#  Elevation (M6) and shell execution
# ──────────────────────────────────────────────────────────────────
def enable_dpi_awareness() -> None:
    """
    Without this, Tk is bitmap-stretched on 125–200% scaled laptops and the UI
    looks blurry. Must run BEFORE tkinter creates its first window.
    """
    if not IS_WINDOWS:  # pragma: no cover
        return
    try:  # pragma: no cover - Windows only
        ctypes.windll.shcore.SetProcessDpiAwareness(1)   # PROCESS_SYSTEM_DPI_AWARE
        return
    except Exception:
        pass
    try:  # pragma: no cover - older Windows
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


def long_path_supported() -> bool:
    """Windows 10+ with LongPathsEnabled, or a modern build."""
    if not IS_WINDOWS:  # pragma: no cover
        return False
    try:  # pragma: no cover - needs registry
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\FileSystem") as key:
            value, _ = winreg.QueryValueEx(key, "LongPathsEnabled")
            return int(value) == 1
    except Exception:
        return False


_instances: list = []
_single_instance_name = "DevilPurge_GuardianX"


def release_single_instance() -> None:
    """
    Drop our machine-wide mutex so the elevated child can acquire it.

    Without this, the child starts while our handle still owns the mutex, sees
    "already running", shows a warning and exits -- and the parent has already
    closed. The user clicks "get admin" and simply loses the window.
    """
    while _instances:  # pragma: no cover - Windows only
        handle = _instances.pop()
        try:
            ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass


def restore_single_instance() -> None:
    """
    Re-acquire the mutex after a failed elevation.

    release_single_instance() drops it before handing over, so a declined or
    broken UAC leaves this window alive but holding nothing: the next "get
    admin" click would then die with "already running", and closing the window
    would let a second copy start. Give the lock back when the handover fails.
    """
    if not IS_WINDOWS or _instances:  # pragma: no cover - Windows only
        return
    try:  # pragma: no cover
        handle = ctypes.windll.kernel32.CreateMutexW(
            None, False, _single_instance_name)
        if handle:
            _instances.append(handle)
    except Exception:
        pass


def acquire_single_instance(name: str = "DevilPurge_GuardianX") -> bool:
    """
    Stop two copies from purging at the same time. The mutex handle is kept in a
    module-level list so the kernel object lives for the whole process.
    Returns False when another instance already owns it.
    """
    if not IS_WINDOWS:  # pragma: no cover
        return True
    global _single_instance_name
    _single_instance_name = name
    try:  # pragma: no cover - Windows only
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, name)
        ERROR_ALREADY_EXISTS = 183
        if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
            return False
        _instances.append(handle)
        return True
    except Exception:
        return True          # never block startup because of this


def run_elevated(exe: str, params: str | None = None, cwd: str | None = None) -> int:
    """Launch a command through UAC; returns the ShellExecute result code."""
    if not IS_WINDOWS:  # pragma: no cover
        return 0
    if params is None:  # pragma: no cover
        params = " ".join(f'"{a}"' if " " in a else a for a in sys.argv[1:])
    try:  # pragma: no cover
        return int(ctypes.windll.shell32.ShellExecuteW(
            None, "runas", exe, params, cwd, 1))
    except Exception:
        return 0


def pythonw_executable() -> str:
    """
    The console-less interpreter that sits next to python.exe.

    Launching ``python python_script.py`` always allocates a black console
    window; ``pythonw.exe`` never does. If pythonw is missing we fall back to
    python.exe and hide the window ourselves.
    """
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe":
        return str(exe)
    candidate = exe.with_name("pythonw.exe")
    if candidate.exists():
        return str(candidate)
    if exe.name.lower().startswith("python"):
        alt = exe.with_name("pythonw" + exe.suffix)
        if alt.exists():
            return str(alt)
    return str(exe)          # frozen .exe or no pythonw available


def _is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def relaunch_self_elevated() -> tuple[bool, str]:
    """
    Re-launch this exact command line as admin, keeping every argument.

    Two real-world traps handled here:
      * ``sys.argv[0]`` may be relative ("devil_purge.py"). After elevation the
        working directory becomes System32, so the script would "disappear".
        -> we always pass an absolute script path and an explicit cwd.
      * ``pythonw.exe`` has no console; the child must inherit nothing weird.
    """
    if not IS_WINDOWS:  # pragma: no cover
        return False, "not on Windows"

    # argv[0] is NOT a reliable source:
    #   * frozen exe  -> sys.executable is the real program, argv[0] may be bare
    #   * script      -> argv[0] may be relative ("devil_purge.py")
    # Either way the elevated child starts in System32, so anything relative
    # disappears. Use absolute paths only.
    if _is_frozen():
        script = os.path.abspath(sys.executable)
        exe = script
        # Do NOT pass argv[0] back in: for a frozen build it duplicates the exe
        # path and argparse rejects it as an unknown argument, so the elevated
        # child died instantly and "get admin" looked like a dead button.
        argv = [a for a in sys.argv[1:]
                if os.path.normcase(os.path.abspath(a)) != os.path.normcase(script)]
        note = "frozen exe"
    else:
        script = os.path.abspath(sys.argv[0])
        exe = pythonw_executable()        # ← no console window for the child
        argv = [script] + list(sys.argv[1:])
        note = Path(exe).name
    # The elevated child must not ask for elevation again. Append exactly once:
    # a duplicate flag makes argparse fail, and the child then dies silently.
    if "--admin" not in argv and "--elevate" not in argv:
        argv.append("--admin")
    params = " ".join(f'"{a}"' if (" " in a or not a) else a for a in argv)
    workdir = os.path.dirname(script) or None

    ret = run_elevated(exe, params, workdir)
    if ret > 32:
        return True, f"elevation accepted ({note})"
    if ret == 5:
        return False, "UAC prompt was declined — running with limited rights"
    return False, f"could not elevate (ShellExecute returned {ret})"


def is_admin() -> bool:
    if not IS_WINDOWS:  # pragma: no cover
        return False
    try:  # pragma: no cover
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def hide_console() -> None:
    """
    Hide the console window immediately (SW_HIDE), if this process owns one.

    This is the safety net for when the app is started with ``python.exe``
    instead of ``pythonw.exe``: the window may flash for a few milliseconds,
    then disappears for the rest of the session.
    """
    if not IS_WINDOWS:  # pragma: no cover
        return
    try:  # pragma: no cover - Windows only
        kernel32, user32 = ctypes.windll.kernel32, ctypes.windll.user32
        hwnd = kernel32.GetConsoleWindow()
        if hwnd:
            user32.ShowWindow(hwnd, 0)          # SW_HIDE
            return
        # Windowed mode (pythonw / --windowed exe): nothing to hide, but if a
        # console was inherited from a parent terminal, detach from it so no
        # output ever lands there.
        if kernel32.GetConsoleCP() and not _owns_console():
            kernel32.FreeConsole()
    except Exception:
        pass


def _owns_console() -> bool:
    try:  # pragma: no cover
        return bool(ctypes.windll.kernel32.GetConsoleWindow())
    except Exception:
        return False


def hide_console_hard() -> None:
    """
    Guarantee no visible console window.

    We hide the window only. We deliberately DO NOT null the std handles:
    with no console at all, ``sys.stdout``/``sys.stderr`` become ``None``, and
    the next ``print()`` or ``logging`` call raises ``AttributeError`` in a
    process that has no window to show the error in -- the app "just does not
    start". Hiding the window is enough: our subprocesses all use
    CREATE_NO_WINDOW, so nothing can flash.
    """
    if not IS_WINDOWS:  # pragma: no cover
        return
    try:  # pragma: no cover - Windows only
        kernel32 = ctypes.windll.kernel32
        hwnd = kernel32.GetConsoleWindow()
        if hwnd:
            ctypes.windll.user32.ShowWindow(hwnd, 0)
    except Exception:
        pass


def set_app_user_model_id(app_id: str) -> bool:
    """
    Give the process its own Taskbar identity.

    Without this Windows groups a Python-hosted window under python.exe and
    shows the python icon in the taskbar; with it the window gets its own
    button and the icon we set on the Tk window is used.
    """
    if not IS_WINDOWS:  # pragma: no cover
        return False
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            ctypes.c_wchar_p(app_id))
        return True
    except Exception:  # pragma: no cover - never fatal
        return False


def apply_dark_titlebar(hwnd: int) -> bool:
    """
    Paint the native window frame dark, so a black app does not sit under a
    white title bar (the default when Windows is in light mode).

    THE important detail: Tk's ``winfo_id()`` returns the handle of the *child*
    window Tk draws into, not the wrapper window that owns the caption and the
    minimise/close buttons. ``DwmSetWindowAttribute`` therefore has to be sent
    to the top-level parent — sending it to Tk's own handle returns success but
    changes nothing, which is why the frame stayed white no matter what we set.

    Walks the parent chain, tries both the documented attribute 20 and the
    pre-20H1 number 19. Best effort: any failure keeps the system frame.
    """
    if not IS_WINDOWS or not hwnd:  # pragma: no cover - Windows only
        return False
    try:  # pragma: no cover
        import ctypes
        from ctypes import wintypes
        dwm = ctypes.windll.dwmapi
        user32 = ctypes.windll.user32
        user32.GetParent.argtypes = [wintypes.HWND]
        user32.GetParent.restype = wintypes.HWND

        # Collect the handle chain: Tk child -> wrapper -> (possibly) owner.
        handles: list[int] = []
        current = wintypes.HWND(hwnd)
        for _ in range(6):
            if not current:
                break
            current = user32.GetParent(current)
            if not current or int(current) in handles:
                break
            handles.append(int(current))
        handles.append(hwnd)          # last resort: the raw handle we were given

        value = ctypes.c_int(1)
        applied = False
        for handle in handles:
            for attribute in (20, 19):
                result = dwm.DwmSetWindowAttribute(
                    ctypes.c_void_p(handle), ctypes.c_uint(attribute),
                    ctypes.byref(value), ctypes.sizeof(value))
                if result == 0:
                    applied = True
        return applied
    except Exception:  # pragma: no cover
        return False


def force_dark_frame(hwnd: int) -> bool:
    """
    Second, independent way to kill a white title bar.

    ``apply_dark_titlebar`` is best-effort DWM and does nothing on builds where
    the attribute is rejected (older Win10, or when DWM composition is off).
    In that case we paint the non-client area ourselves: ask DWM to extend the
    frame into the client area and attach the dark immersive-mode attribute on
    the *frame* too. This is what makes the caption follow the app colour
    instead of staying system-white.

    Returns True when at least one call succeeded; always safe to call.
    """
    if not IS_WINDOWS or not hwnd:  # pragma: no cover - Windows only
        return False
    if apply_dark_titlebar(hwnd):     # pragma: no cover
        return True
    try:  # pragma: no cover
        import ctypes
        from ctypes import wintypes
        dwm = ctypes.windll.dwmapi
        user32 = ctypes.windll.user32

        # Keep the resize border but let DWM draw the caption dark.
        margins = (ctypes.c_int * 4)(0, 0, 0, 0)
        for attribute in (2, 1):      # DWMWA_NCRENDERING_POLICY, then EXTENDED
            dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd),
                                      ctypes.c_uint(attribute),
                                      ctypes.byref(margins),
                                      ctypes.sizeof(margins))
            break

        # Repaint the frame so the caption is redrawn with the new setting.
        SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER = 0x0001, 0x0002, 0x0004
        SWP_FRAMECHANGED, SWP_NOACTIVATE = 0x0020, 0x0010
        user32.SetWindowPos(wintypes.HWND(hwnd), None, 0, 0, 0, 0,
                            SWP_NOSIZE | SWP_NOMOVE | SWP_NOZORDER |
                            SWP_FRAMECHANGED | SWP_NOACTIVATE)
        return True
    except Exception:  # pragma: no cover
        return False


def set_default_window_icon(icon: str | Path) -> bool:
    """
    Affect *all* windows of the process, including tkinter messageboxes.

    Tk's messagebox is a native dialog; unless the process default icon is set
    it shows the generic Tk feather. ``LoadImage``+``WM_SETICON`` on the
    hidden root is what makes "OK/Cancel" dialogs look like our app.
    """
    if not IS_WINDOWS:  # pragma: no cover
        return False
    try:
        import ctypes
        from ctypes import wintypes

        IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x10, 0x40
        ICON_SMALL, ICON_BIG = 0, 1
        WM_SETICON = 0x0080

        user32 = ctypes.windll.user32
        hwnd = user32.GetActiveWindow() or user32.GetForegroundWindow()
        if not hwnd:
            return False
        for size_flag, which in ((LR_DEFAULTSIZE, ICON_BIG), (0, ICON_SMALL)):
            handle = user32.LoadImageW(None, str(icon), IMAGE_ICON, 0, 0,
                                       LR_LOADFROMFILE | size_flag)
            if handle:
                user32.SendMessageW(wintypes.HWND(hwnd), WM_SETICON,
                                    wintypes.WPARAM(which),
                                    wintypes.LPARAM(handle))
        return True
    except Exception:  # pragma: no cover - cosmetic only
        return False


def create_desktop_shortcut(script: Path, name: str = "Devil Purge"
                            ) -> tuple[bool, str]:
    """
    Create a Desktop shortcut that starts the GUI through pythonw.exe.

    pythonw has no console at all, so double-clicking the shortcut can never
    flash a terminal window — even before our own hide_console() runs.
    """
    if not IS_WINDOWS:  # pragma: no cover
        return False, "not on Windows"
    desktop = Path(os.environ.get("USERPROFILE", Path.home())) / "Desktop"
    if not desktop.is_dir():
        desktop = Path(os.environ.get("OneDrive", desktop)) / "Desktop"
    link = desktop / f"{name}.lnk"

    # In a PyInstaller build the "script" *is* the exe: it must be launched
    # directly (pythonw.exe would not exist on a machine without Python),
    # and the exe already carries our icon.
    frozen = getattr(sys, "frozen", False)
    if frozen:
        exe = str(Path(sys.executable))
        args = ""
        workdir = str(Path(sys.executable).parent)
        from .config import icon_path
        found = icon_path()
        icon_loc = f"{found},0" if found else f"{exe},0"
    else:
        exe = pythonw_executable()
        args = f'"{script}" --no-console'
        workdir = str(script.parent)
        from .config import icon_path
        found = icon_path()
        icon_loc = f"{found},0" if found else f"{exe},0"
    script_ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut('{link}'); "
        f"$sc.TargetPath = '{exe}'; "
        f"$sc.Arguments = '{args}'; "
        f"$sc.WorkingDirectory = '{workdir}'; "
        f"$sc.IconLocation = '{icon_loc}'; "
        f"$sc.Description = 'Devil Purge - guarded deep uninstaller'; "
        "$sc.Save()"
    )
    code, _out, err = run_cmd(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", script_ps],
        timeout=60,
    )
    if code == 0 and link.exists():
        return True, str(link)
    return False, first_meaningful_line(err, 160) or "shortcut creation failed"


def open_path(path: str | Path) -> None:
    target = str(path)
    if IS_WINDOWS:  # pragma: no cover
        run_cmd(["explorer", target], timeout=20)
    else:  # pragma: no cover
        run_cmd(["xdg-open", target], timeout=20)
