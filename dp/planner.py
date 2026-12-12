"""
Planner — turns an AppRecord + CleanOptions into an explicit, reviewable list of
PlannedActions *before* anything is touched (fixes H4 "no preview").

Every action carries:
  * a human title for the preview dialog
  * a danger level for colour coding
  * skip reasons when a step is not applicable
"""
from __future__ import annotations

import logging
import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from . import winapi
from .config import AppRecord, CleanOptions
from .safety import (is_probably_same_app, looks_like_trusted_uninstaller,
                     sanitize_component, validate_target)

log = logging.getLogger("devilpurge.planner")


@dataclass
class PlannedAction:
    kind: str                    # restore_point | winget_uninstall | run_uninstaller |
                                 # kill_processes | delete_folder | delete_registry |
                                 # delete_startup | delete_task | delete_service | clean_temp
    title: str
    detail: str = ""
    danger: str = "low"          # low | medium | high
    critical: bool = True        # does failure mean "purge incomplete"?
    payload: dict = field(default_factory=dict)
    skipped_reason: str = ""

    @property
    def skipped(self) -> bool:
        return bool(self.skipped_reason)

    def line(self) -> str:
        icon = {"low": "·", "medium": "!", "high": "▲"}.get(self.danger, "·")
        text = f"[{icon}] {self.title}"
        if self.detail:
            text += f"\n      {self.detail}"
        if self.skipped_reason:
            text += f"\n      (skipped: {self.skipped_reason})"
        return text


@dataclass
class Plan:
    app: AppRecord
    options: CleanOptions
    actions: list[PlannedAction] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def active_actions(self) -> list[PlannedAction]:
        return [a for a in self.actions if not a.skipped]

    @property
    def estimated_mb(self) -> float:
        return self.app.size_mb

    def text(self) -> str:
        lines = [f"Target : {self.app.name} {self.app.version}".rstrip(),
                 f"Risk   : {self.app.risk.upper()}"]
        for reason in self.app.risk_reasons:
            lines.append(f"         • {reason}")
        lines.append("")
        for action in self.actions:
            lines.append(action.line())
        if self.warnings:
            lines.append("")
            lines.extend(f"! {w}" for w in self.warnings)
        return "\n".join(lines)


# ──────────────────────────────────────────────────────────────────
#  Folder discovery
# ──────────────────────────────────────────────────────────────────
FOLDER_SUFFIX_SKIP = ("uninstall", "installer", "update", "setup")
MAX_FOLDER_CANDIDATES = 4


def discover_folders(app: AppRecord) -> tuple[list[Path], list[str]]:
    """
    Find leftover folders that plausibly belong to ``app``.

    Returns ``(safe_folders, notes)``. Every candidate goes through
    ``validate_target`` so nothing outside an allowed root can ever appear here
    (C3).
    """
    found: list[Path] = []
    notes: list[str] = []

    candidates: list[tuple[Path, str]] = []

    # 1) The registry-provided install location (most reliable).
    if app.install_location:
        raw = app.install_location.strip().strip('"')
        if raw:
            candidates.append((Path(raw).parent, Path(raw).name))

    # 2) Conventional folders named after the app / publisher.
    roots: list[Path] = []
    for env_var in ("PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA"):
        resolved = winapi.windows_path(env_var)
        if resolved is not None:
            roots.append(resolved)
    roots.extend(winapi.user_shell_folders())
    if not roots:   # non-Windows demo/testing
        roots = [Path.home()]

    for root in roots:
        # Only the *app* name is a candidate at the top level. A bare publisher
        # folder ("Program Files\VideoLAN") is never proposed — it may hold
        # other products from the same vendor.
        name = sanitize_component(app.name)
        if name:
            candidates.append((root, name))
        # Publisher folder containing the app name, e.g. Program Files\VideoLAN\VLC
        if app.publisher:
            pub = sanitize_component(app.publisher.split()[0])
            if pub:
                candidates.append((root / pub, sanitize_component(app.name)))

    seen: set[str] = set()
    for root, name in candidates:
        if len(found) >= MAX_FOLDER_CANDIDATES:
            notes.append("candidate limit reached — review the list above")
            break
        if not name:
            continue
        target, reason = validate_target(root, name)
        if target is None:
            if reason and "unsafe" not in reason:
                notes.append(f"refused {root / name}: {reason}")
            continue
        key = str(target).lower()
        if key in seen:
            continue
        seen.add(key)
        if not target.is_dir():
            continue
        ok, why = is_probably_same_app(target.name, app.name, app.publisher)
        if not ok:
            notes.append(f"ignored look-alike folder {target.name}: {why}")
            continue
        if any(word in target.name.lower() for word in FOLDER_SUFFIX_SKIP):
            notes.append(f"ignored installer folder {target}")
            continue
        found.append(target)

    return found, notes


# ──────────────────────────────────────────────────────────────────
#  Uninstall command selection
# ──────────────────────────────────────────────────────────────────
def build_uninstall_command(app: AppRecord) -> tuple[list[str] | None, str]:
    """
    Prefer the vendor's own uninstaller (registry UninstallString) because
    winget cannot handle every ARP entry, and NEVER pass winget --force unless
    the user explicitly asked for it (H1 / safety).
    """
    # Microsoft Store / MSIX packages have no uninstaller binary at all:
    # they are removed through PowerShell, and the package folder must never
    # be deleted by hand (Windows keeps a signed, shared store for it).
    if getattr(app, "source", "") == "store" and app.package_full_name:
        return (["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "Remove-AppxPackage -Package "
                 + "'" + app.package_full_name.replace("'", "''") + "'"],
                "Microsoft Store package")

    raw = (app.quiet_uninstall_string or app.uninstall_string or "").strip()
    if raw:
        try:
            argv = shlex.split(raw, posix=False)
        except ValueError:
            argv = raw.split()
        argv = [a.strip('"') for a in argv if a.strip()]
        if argv and looks_like_trusted_uninstaller(argv[0]):
            return argv, "vendor uninstaller"
        if argv:
            return argv, "registry entry (entrypoint unusual — review)"
        return None, "registry entry is empty"

    if app.winget_id:
        return (["winget", "uninstall", "--id", app.winget_id, "--exact",
                 "--accept-source-agreements", "--accept-package-agreements",
                 "--disable-interactivity"], "winget")
    return None, "no uninstall command found in the registry and no winget id"


# ──────────────────────────────────────────────────────────────────
#  Plan builder
# ──────────────────────────────────────────────────────────────────
def build_plan(app: AppRecord, options: CleanOptions) -> Plan:
    plan = Plan(app=app, options=options)

    # Windows inbox packages (frameworks, coders, shell components) are part of
    # the OS: removing them breaks other apps, so the plan is empty on purpose.
    from .scanner import is_system_store_app
    if is_system_store_app(app):
        plan.actions.append(PlannedAction(
            kind="skip_note",
            title="Windows system package — nothing will be removed",
            detail=("This package ships with Windows (framework, codec or shell "
                    "component). Other apps depend on it. Cache cleaning is "
                    "still available if the app has any."),
            danger="low", critical=False,
            skipped_reason="Windows inbox package",
        ))
        return plan

    if options.restore_point:
        plan.actions.append(PlannedAction(
            kind="restore_point",
            title="Create a System Restore point",
            detail="Checkpoint-Computer … MODIFY_SETTINGS",
            danger="low", critical=False,
        ))

    # ── Uninstall ────────────────────────────────────────────────
    if options.uninstall:
        argv, why = build_uninstall_command(app)
        if argv:
            if "Remove-AppxPackage" in " ".join(argv):
                title = "Remove-AppxPackage (Microsoft Store app)"
                why = "store package"
            elif argv[0].lower().endswith((".exe", ".msi")):
                title = "Run vendor uninstaller"
            else:
                title = "winget uninstall"
            if argv[0].lower() == "msiexec.exe":
                title = "msiexec /X (MSI uninstall)"
            plan.actions.append(PlannedAction(
                kind=("winget_uninstall" if title == "winget uninstall"
                      else "run_uninstaller"),
                title=(title if why in ("store package",) else f"{title} ({why})"),
                detail=" ".join(argv)[:200],
                danger="medium",
                payload={"argv": argv},
            ))
        else:
            plan.actions.append(PlannedAction(
                kind="run_uninstaller", title="Uninstall", payload={},
                skipped_reason=why,
            ))

    is_store = getattr(app, "source", "") == "store"
    if is_store:
        # Windows manages the package store; deleting files or registry keys
        # behind its back is what broke Windows in the first version.
        plan.actions.append(PlannedAction(
            kind="skip_note",
            title="Store package: only Remove-AppxPackage is used",
            detail=("Microsoft Store apps are removed by Windows itself. "
                    "Devil Purge will not delete package folders or registry "
                    "keys for them."),
            danger="low", critical=False, skipped_reason="Windows-managed package",
        ))
        return plan

    # ── Processes ────────────────────────────────────────────────
    if options.kill_processes:
        folder = app.install_location or ""
        procs = winapi.processes_under(folder) if folder else []
        if procs:
            listing = ", ".join(f"{Path(exe).name} (pid {pid})" for pid, exe in procs[:6])
            plan.actions.append(PlannedAction(
                kind="kill_processes",
                title=f"Terminate {len(procs)} running process(es) from the install folder",
                detail=listing,
                danger="medium",
                payload={"pids": [pid for pid, _ in procs]},
            ))
        else:
            plan.actions.append(PlannedAction(
                kind="kill_processes", title="Terminate running processes",
                skipped_reason="no executable inside the install folder is running"
                if folder else "install location unknown",
            ))

    # ── Folders ──────────────────────────────────────────────────
    if options.delete_folders:
        folders, notes = discover_folders(app)
        plan.warnings.extend(notes)
        if folders:
            from .guard import check_delete_target
            safe_folders = []
            for folder in folders:
                verdict = check_delete_target(folder)
                if verdict.allowed:
                    safe_folders.append(folder)
                else:
                    plan.warnings.append(
                        f"Guard blocked a candidate folder ({verdict.reason}): {folder}")
            folders = safe_folders
        if folders:
            total = sum(_folder_size_mb(f) for f in folders)
            plan.actions.append(PlannedAction(
                kind="delete_folder",
                title=f"Delete {len(folders)} leftover folder(s) — approx {total:.0f} MB",
                detail=", ".join(str(f) for f in folders),
                danger="high",
                payload={"folders": [str(f) for f in folders]},
            ))
        else:
            plan.actions.append(PlannedAction(
                kind="delete_folder", title="Delete leftover folders",
                skipped_reason="no matching leftovers found",
            ))
    else:
        plan.warnings.append(
            "Folder deletion is OFF — leftovers were only reported, not removed.")

    # ── Registry ─────────────────────────────────────────────────
    if options.clean_registry:
        if app.key_path:
            plan.actions.append(PlannedAction(
                kind="delete_registry",
                title="Delete the Add/Remove Programs key (with .reg backup)",
                detail=f"{'HKLM' if _is_hklm(app) else 'HKCU'}…\\{app.key_path.rsplit(chr(92), 1)[-1]}",
                danger="high",
                payload={"hive_name": "HKLM" if _is_hklm(app) else "HKCU",
                         "key_path": app.key_path},
            ))
        else:
            plan.actions.append(PlannedAction(
                kind="delete_registry", title="Delete the Add/Remove Programs key",
                skipped_reason="no registry key recorded for this app",
            ))

    # ── Startup / tasks / services ───────────────────────────────
    if options.clean_startup:
        entries = winapi.find_startup_entries(app.name, app.install_location)
        if entries:
            plan.actions.append(PlannedAction(
                kind="delete_startup",
                title=f"Remove {len(entries)} startup entr{'y' if len(entries) == 1 else 'ies'}",
                detail=", ".join(f"{e['hive_name']}\\…\\Run: {e['value']}" for e in entries),
                danger="medium", payload={"entries": entries},
            ))
        else:
            plan.actions.append(PlannedAction(
                kind="delete_startup", title="Remove startup entries",
                skipped_reason="none reference this app",
            ))

    if options.clean_tasks:
        tasks = winapi.list_tasks_matching(app.name)
        if tasks:
            plan.actions.append(PlannedAction(
                kind="delete_task",
                title=f"Delete {len(tasks)} scheduled task(s)",
                detail=", ".join(tasks[:8]), danger="high",
                payload={"tasks": tasks},
            ))
        else:
            plan.actions.append(PlannedAction(
                kind="delete_task", title="Delete scheduled tasks",
                skipped_reason="no task name matches",
            ))

    if options.clean_services:
        services = winapi.list_services_matching(app.name)
        if services:
            plan.actions.append(PlannedAction(
                kind="delete_service",
                title=f"Delete {len(services)} service(s)",
                detail=", ".join(services[:8]), danger="high",
                payload={"services": services},
            ))
        else:
            plan.actions.append(PlannedAction(
                kind="delete_service", title="Delete services",
                skipped_reason="no service name matches",
            ))

    # ── Temp ─────────────────────────────────────────────────────
    if options.clean_temp:
        plan.actions.append(PlannedAction(
            kind="clean_temp",
            title=f"Clear temp files older than {_temp_age()} days (own sandbox only)",
            detail="%TEMP%\\DevilPurge_* — other applications' temp data is left alone",
            danger="medium", critical=False,
        ))

    return plan


def _is_hklm(app: AppRecord) -> bool:
    try:
        from . import winapi as w
        return bool(w.IS_WINDOWS and w.winreg and app.hive == w.winreg.HKEY_LOCAL_MACHINE)
    except Exception:
        return False


def _temp_age() -> int:
    from .config import TEMP_MAX_AGE_DAYS
    return TEMP_MAX_AGE_DAYS


def _folder_size_mb(folder: Path) -> float:
    total = 0
    try:
        for root, _dirs, files in os.walk(folder):
            for name in files:
                try:
                    total += (Path(root) / name).stat().st_size
                except OSError:
                    continue
    except OSError:
        return 0.0
    return total / (1024 * 1024)
