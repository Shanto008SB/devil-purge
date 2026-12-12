"""
Kill-switch guard — the last line of defence before anything is deleted.

Written specifically because the v1 build let a **VS Code uninstall destroy
unrelated Windows components**. The root causes were:

  1. The temp "cleanup" wrote to ``%TEMP%`` *and* to whatever
     ``Path(os.environ.get("APPDATA", ""))`` resolved to — an empty env var
     yields ``Path("")`` == the current working directory, so the whole app
     folder (or worse) was treated as an app data folder.
  2. Deletion targets were built from **display names** (``VS Code``) with no
     allow-list, so a mangled path could walk upwards into
     ``C:\\Program Files`` or ``C:\\``.
  3. Nothing validated the final, resolved, canonical path against the folders
     Windows itself lives in.

This module answers exactly one question — **"is this fully-resolved path safe
to delete?"** — and answers it pessimistically. Uncertainty means NO.
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# ── 1. Components that must never appear anywhere in a deletable path ──
FORBIDDEN_ANYWHERE = frozenset({
    # Windows / system
    "windows", "winnt", "system32", "syswow64", "sysnative", "winsxs",
    "servicing", "assembly", "driverstore", "drivers", "fonts", "inf",
    "systemprofile", "boot", "recovery", "perflogs", "system volume information",
    "$recycle.bin", "windowsapps", "windows defender", "config.msi",
    # User personal data — never a "leftover"
    "desktop", "documents", "downloads", "pictures", "videos", "music",
    "favorites", "contacts", "links", "saved games", "searches", "onedrive",
    # Temp & caches: shared by every process on the machine
    "temp", "tmp", "npm-cache", "yarn-cache", "pnpm-store", "node_modules",
    ".git", ".vscode",
    # Containers that hold several products / several profiles: never the
    # target of a deletion (their *cache* children still are).
    "profiles", "local storage", "indexeddb", "session storage",
    "wallet", "credentials",
    # Vendor roots shared by many products ("microsoft"/"intel" are handled by
    # ROOT_ONLY instead: %LOCALAPPDATA%\Microsoft\Edge\… is a real app tree)
    "nvidia corporation", "advanced micro devices", "realtek",
    "common files", "dotnet", "microsoft.net", "package cache",
    # Shell / profile defaults ("default" is final-component-only: Chromium
    # legitimately nests caches under "User Data\Default\Cache")
    "public", "all users", "default user",
})

# ── 2. Components that may be a *parent* but never the deletion target ──
#     e.g. C:\Program Files\7-Zip      → fine
#          C:\Program Files            → refused
ROOT_ONLY = frozenset({
    "program files", "program files (x86)", "program files (arm)",
    "programdata", "users", "appdata", "roaming", "local", "locallow",
    "programs", "packages", "default",
    # multi-product containers: e.g. %LOCALAPPDATA%\Google holds Chrome,
    # Chrome Beta, Drive… Only a real product folder inside may be touched.
    "google", "microsoft", "mozilla", "adobe", "apple", "nvidia",
    "nvidia corporation", "intel", "advanced micro devices", "realtek",
    "user data", "userdata", "extensions",
})

# ── 3. Absolute roots that can never be deleted ──────────────────────
PROTECTED_EXACT = frozenset({
    "c:", "c:\\", "c:\\users", "c:\\windows", "c:\\program files",
    "c:\\program files (x86)", "c:\\programdata", "c:\\users\\public",
    "c:\\windows\\system32", "c:\\windows\\syswow64", "d:\\", "e:\\",
})

SYSTEM_ROOTS = (
    "c:\\windows", "c:\\program files", "c:\\program files (x86)",
    "c:\\programdata", "c:\\users",
)

WINDOWS_ABS = re.compile(r"^[A-Za-z]:[\\/]")
MIN_DEPTH = 3          # C:\A\B → depth 3 counts only real segments
MIN_NAME_LEN = 3       # "ab" is not an app folder


@dataclass
class Verdict:
    allowed: bool
    reason: str = ""
    path: str = ""

    def __bool__(self) -> bool:
        return self.allowed

    def __str__(self) -> str:
        return (f"{'ALLOW ' if self.allowed else 'REFUSE'} {self.path} — {self.reason}")


class GuardRefusal(RuntimeError):
    """Raised when a deletion is blocked. Never caught silently."""


# ──────────────────────────────────────────────────────────────────
#  Normalisation
# ──────────────────────────────────────────────────────────────────
def is_windows_absolute(raw: str) -> bool:
    return bool(WINDOWS_ABS.match(raw or ""))


def _norm(path: str | Path) -> str:
    """Canonical, case-folded, backslash-normalised comparison key."""
    raw = str(path or "").strip().strip('"')
    if not raw:
        return ""
    if is_windows_absolute(raw):
        # Windows path evaluated off-Windows (tests): normalise textually.
        text = raw.replace("/", "\\")
        text = re.sub(r"\\{2,}", r"\\", text)
        parts: list[str] = []
        for part in text.split("\\"):
            if part in ("", "."):
                continue
            if part == "..":
                if parts:
                    parts.pop()
                continue
            parts.append(part)
        drive, rest = parts[0], parts[1:]
        return (drive + "\\" + "\\".join(rest)).lower().rstrip("\\")

    try:
        resolved = Path(raw).expanduser()
        resolved = resolved.resolve() if resolved.exists() else Path(os.path.abspath(raw))
    except (OSError, RuntimeError):
        resolved = Path(os.path.abspath(raw))
    return str(resolved).replace("/", "\\").lower().rstrip("\\")


def _parts(text: str) -> list[str]:
    return [p for p in text.split("\\") if p]


def _depth(text: str) -> int:
    return len(_parts(text))


def home_folders() -> set[str]:
    """User profile and env-provided roots, normalised (empty values skipped)."""
    found: set[str] = set()
    for value in (os.environ.get("USERPROFILE"), str(Path.home()),
                  os.environ.get("APPDATA"), os.environ.get("LOCALAPPDATA"),
                  os.environ.get("TEMP"), os.environ.get("TMP"),
                  os.environ.get("PROGRAMDATA"), os.environ.get("PROGRAMFILES"),
                  os.environ.get("ProgramW6432"), os.environ.get("SystemRoot")):
        if value and str(value).strip():
            found.add(_norm(value))
    return found


# ──────────────────────────────────────────────────────────────────
#  The gate
# ──────────────────────────────────────────────────────────────────
def check_delete_target(target: str | Path) -> Verdict:
    raw = str(target or "").strip().strip('"')
    if not raw:
        return Verdict(False, "empty path", raw)

    windows_abs = is_windows_absolute(raw)
    if not windows_abs and not os.path.isabs(raw):
        return Verdict(False, "not an absolute path", raw)

    text = _norm(raw)
    if not text:
        return Verdict(False, "could not normalise path", raw)

    if text in PROTECTED_EXACT:
        return Verdict(False, "drive or system root", text)

    parts = _parts(text)
    depth = len(parts)
    if depth < MIN_DEPTH:
        return Verdict(False, f"too close to the drive root (depth {depth} < "
                              f"{MIN_DEPTH})", text)

    final = parts[-1]
    if len(final) < MIN_NAME_LEN:
        return Verdict(False, "folder name too short to be an app folder", text)

    # Final component can never be a shared/OS container.
    if final in FORBIDDEN_ANYWHERE or final in ROOT_ONLY:
        return Verdict(False, f"refusing to delete '{final}' itself", text)

    # No forbidden component anywhere in the path (Windows, Desktop, temp …).
    for part in parts[1:]:                    # skip the drive letter
        if part in FORBIDDEN_ANYWHERE:
            return Verdict(False, f"path contains protected component '{part}'", text)

    for root in home_folders():
        if text == root:
            return Verdict(False, "equals a user/system root", text)

    for system_root in SYSTEM_ROOTS:
        if text == system_root:
            return Verdict(False, "system root", text)
        if text.startswith(system_root + "\\"):
            remainder = text[len(system_root) + 1:]
            if "\\" not in remainder:
                # C:\Program Files\Something — a direct child: require that it
                # is not a shared vendor folder (already checked above) and give
                # the caller a chance to confirm it is a real app folder.
                return Verdict(True, "direct child of a system root (app folder)",
                               text)

    if "\\..\\" in text or text.endswith("\\.."):
        return Verdict(False, "unresolved relative component", text)

    return Verdict(True, "ok", text)


def check_within(root: str | Path, target: str | Path) -> Verdict:
    """Target must live strictly inside root, and pass the global gate."""
    root_n, target_n = _norm(root), _norm(target)
    if not root_n or not target_n:
        return Verdict(False, "empty path", target_n)
    if target_n == root_n:
        return Verdict(False, "target equals its own root", target_n)
    if not target_n.startswith(root_n + "\\"):
        return Verdict(False, "escapes the intended root", target_n)
    return check_delete_target(target_n)


def check_temp_root(temp_dir: str | Path | None = None) -> Verdict:
    """
    Temp folders may only be cleaned when the root really *is* a temp folder.

    This is the guard against the v1 disaster: tempfile.gettempdir() silently
    falls back to the current working directory when TEMP/TMP are unset, so
    "clean temp" could wipe the program folder.
    """
    raw = str(temp_dir) if temp_dir else _os_tempdir()
    text = _norm(raw)
    if not text:
        return Verdict(False, "no temp directory", "")

    final = _parts(text)[-1] if _parts(text) else ""
    if final not in {"temp", "tmp"}:
        return Verdict(False, f"'{final}' is not a temp folder - refusing to clean it",
                       text)
    if text in home_folders():
        return Verdict(False, "temp root equals a user folder", text)

    here = _norm(Path.cwd())
    if text == here or text.startswith(here + "\\") and final not in {"temp", "tmp"}:
        return Verdict(False, "temp root is inside the app folder", text)
    return Verdict(True, "ok", text)


def _os_tempdir() -> str:
    """tempfile.gettempdir(), but never the CWD and never the app folder."""
    import tempfile
    candidate = ""
    try:
        candidate = tempfile.gettempdir() or ""
    except Exception:
        candidate = ""
    if not candidate:
        candidate = os.environ.get("TEMP") or os.environ.get("TMP") or ""
    if not candidate:
        candidate = r"C:\Windows\Temp" if sys.platform.startswith("win") else "/tmp"
    return candidate


# ──────────────────────────────────────────────────────────────────
#  Helpers
# ──────────────────────────────────────────────────────────────────
def is_protected_path(target: str | Path) -> bool:
    return not check_delete_target(target).allowed


def explain_refusal(target: str | Path) -> str:
    verdict = check_delete_target(target)
    return "" if verdict.allowed else f"{verdict.path}: {verdict.reason}"


def assert_deletable(target: str | Path) -> Path:
    """Return the path or raise ``GuardRefusal`` — used right before rmtree."""
    verdict = check_delete_target(target)
    if not verdict.allowed:
        raise GuardRefusal(f"{verdict.path or target}: {verdict.reason}")
    return Path(str(target))


# ──────────────────────────────────────────────────────────────────
#  Registry guard
# ──────────────────────────────────────────────────────────────────
# We only ever delete Add/Remove Programs entries. Anything else is refused.
ALLOWED_REG_PREFIXES = (
    r"software\microsoft\windows\currentversion\uninstall",
    r"software\wow6432node\microsoft\windows\currentversion\uninstall",
)

FORBIDDEN_REG_PREFIXES = (
    r"system\\", r"software\\classes", r"software\microsoft\windows\currentversion\run",
    r"software\\microsoft\\windows\\currentversion\\explorer",
    r"software\\microsoft\\windows nt", r"software\\policies",
    r"software\\microsoft\\windows defender",
    r"software\\wow6432node\\microsoft\\windows\\currentversion\\run",
)

# ARP entries that must survive because Windows depends on them.
PROTECTED_UNINSTALL_MARKERS = (
    "microsoft visual c++", "windows sdk", "windows driver package",
    ".net framework", "microsoft .net", "update for", "microsoft edge update",
    "microsoft visual studio installer", "windows subsystem for linux",
)


def check_registry_delete(hive_name: str, key_path: str,
                          display_name: str = "") -> Verdict:
    """
    Registry deletions are far more dangerous than file deletions: one wrong
    key can break Windows Update or the shell. Only ARP (Uninstall) branches are
    allowed, and only for entries that are not part of the OS stack.
    """
    path = (key_path or "").replace("/", "\\").strip("\\").lower()
    if not path:
        return Verdict(False, "empty registry path", key_path)

    if hive_name.upper() not in ("HKLM", "HKCU"):
        return Verdict(False, f"unexpected hive {hive_name}", key_path)

    for forbidden in FORBIDDEN_REG_PREFIXES:
        if path.startswith(forbidden.replace("\\\\", "\\")):
            return Verdict(False, f"protected registry branch ({forbidden})", key_path)

    if not any(path.startswith(prefix) for prefix in ALLOWED_REG_PREFIXES):
        return Verdict(False, "not an Add/Remove Programs entry", key_path)

    # The final component is the app key; it must not be the Uninstall root itself
    # and must look like a real app id/name.
    final = path.split("\\")[-1]
    if final in {"uninstall", "currentversion", "windows"}:
        return Verdict(False, "refusing to delete the Uninstall root itself", key_path)

    name = (display_name or "").lower()
    for marker in PROTECTED_UNINSTALL_MARKERS:
        if marker in name:
            return Verdict(False, f"OS stack entry ({marker})", key_path)

    return Verdict(True, "ok", key_path)


def check_service_delete(service_name: str) -> Verdict:
    """Windows' own services must never be touched (driver breakage risk)."""
    name = (service_name or "").strip().lower()
    if not name:
        return Verdict(False, "empty service name", service_name)

    protected = {
        "windefend", "wscsvc", "wuauserv", "bits", "cryptsvc", "trustedinstaller",
        "msiserver", "rpcss", "dcomlaunch", "lsm", "plugplay", "power", "profSvc",
        "samss", "schedule", "seclogon", "securityhealthservice", "sense",
        "sharedaccess", "shellhwdetection", "systemeventsbroker", "themes",
        "userdata", "user manager", "uxsms", "w32time", "wdiservicehost", "winmgmt",
        "wlanSvc", "wpnservice", "wudfSvc", "eventlog", "dhcp", "dnscache",
        "lanmanworkstation", "lanmanserver", "iphlpsvc", "nsi", "audioSrv",
        "audiosrv", "bfe", "coremessaging", "diagtrack", "dps", "gpsvc", "wuauserv",
    }
    if name in {p.lower() for p in protected}:
        return Verdict(False, f"'{name}' is a Windows service", service_name)
    if name.startswith(("win", "wsc", "wudf", "microsoft")) and len(name) <= 12:
        return Verdict(False, "name looks like an OS service", service_name)
    return Verdict(True, "ok", service_name)
