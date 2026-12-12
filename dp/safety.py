"""
Safety layer — pure, testable, OS-independent.

Includes:
  C3  path validation (no traversal, resolved inside an allowed root)
  H1  risk assessment that replaces the old fragile substring "PROTECTED" set
  filename sanitising for anything that came from an untrusted source
"""
from __future__ import annotations

import ntpath
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from .config import USER_DELETE_ROOTS

# ── Publishing rules (H1) ────────────────────────────────────────────
# These publishers ARE the operating system; their components must never go.
SYSTEM_PUBLISHERS = (
    "microsoft corporation",
    "microsoft windows",
)

# A bare vendor name is NOT a reason to block: "NVIDIA GeForce Experience",
# "Intel Driver & Support Assistant" and "AMD Ryzen Master" are ordinary apps.
# These words only block when the *component* itself is a driver/runtime.
DRIVER_KEYWORDS = (
    "driver", "display adapter", "chipset", "killer network",
    "bluetooth", "touchpad", "synaptics", "elan", "wacom",
    "directx", "visual c++", ".net runtime", "dotnet", "vcredist",
    "runtime library", "framework", "kernel", "firmware", "bios",
)

# Vendor names that update drivers: only a *hint* for the WARN level.
VENDOR_KEYWORDS = (
    "nvidia", "realtek", "intel", "amd", "advanced micro devices",
    "broadcom", "qualcomm", "asmedia", "renesas",
)

# Even when Microsoft published it, an ordinary desktop application is fine to
# remove -- Teams, Office, OneDrive and VS Code are not part of Windows.
# NOTE: no "edge" here! "Microsoft Edge WebView2 Runtime" must stay blocked,
# and plain Edge has no uninstall entry anyway.
EVERYDAY_MS_APPS = (
    "teams", "office", "onedrive", "visual studio code", "vs code",
    "windows terminal", "powershell", "skype", "xbox",
)

# Words that mean "this is a driver/update utility, not a regular app".
UTILITY_WORDS = ("driver", "drivers", "assistant", "update", "updater",
                 "support assistant", "control center", "control panel")

# Critical Windows features we refuse to touch even if the publisher is odd.
SYSTEM_NAME_KEYWORDS = (
    "windows defender", "security center", "antimalware", "host process",
    "system32", "winsxs", "windows shell", "windows update",
    "microsoft edge webview2 runtime", "windows sdk", "windows driver package",
)

# Components that are risky but sometimes legitimately removed by power users.
WARN_KEYWORDS = (
    "microsoft", "windows", "edge", "visual studio", "sdks", "service",
    "server", "redistributable", "update for",
)

INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass
class RiskResult:
    level: str                      # safe | warn | block
    reasons: list[str]

    @property
    def label(self) -> str:
        return {
            "safe": "✔  Safe to remove",
            "warn": "⚠  Caution — advanced app",
            "block": "⛔  PROTECTED — cannot remove",
        }[self.level]


def sanitize_component(name: str) -> str:
    """
    Turn an untrusted display name into a single safe path component (C3).

    ``"../../Windows"`` -> ``"..Windows"``, ``"Foo: Bar"`` -> ``"Foo Bar"``.
    Returns "" when nothing usable is left.
    """
    cleaned = INVALID_FILENAME_CHARS.sub("", name or "").replace("..", "").strip()
    cleaned = cleaned.strip(". ").strip()
    if cleaned in {"", ".", ".."}:
        return ""
    return cleaned[:120]


def _usable_roots() -> list[Path]:
    roots: list[Path] = []
    for raw in _static_roots():
        try:
            roots.append(Path(raw).expanduser().resolve(strict=False))
        except (OSError, RuntimeError):
            continue
    for env_var in USER_DELETE_ROOTS:
        value = os.environ.get(env_var)
        if not value:
            continue
        try:
            roots.append(Path(value).resolve(strict=False))
        except (OSError, RuntimeError):
            continue
    if not any(sys.platform.startswith("win") for _ in (0,)):
        # Non-Windows (demo / unit tests): home is the only "system" root.
        try:
            roots = [Path.home().resolve(strict=False)]
        except (OSError, RuntimeError):
            roots = []
    # de-duplicate, keep order
    seen, unique = set(), []
    for r in roots:
        key = str(r).lower()
        if key not in seen:
            seen.add(key)
            unique.append(r)
    return unique


def _static_roots() -> list[str]:
    """Windows system roots, resolved leniently (env var first, then default)."""
    from . import winapi
    roots = []
    for name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA"):
        resolved = winapi.windows_path(name)
        if resolved is not None:
            roots.append(str(resolved))
    return roots or list(__import__("dp.config", fromlist=["ALLOWED_DELETE_ROOTS"]
                                    ).ALLOWED_DELETE_ROOTS)


def validate_target(root: Path, candidate: str,
                    allowed_roots: list[Path] | None = None
                    ) -> tuple[Path | None, str]:
    """
    Resolve ``root / candidate`` and prove it stays inside ``root`` (and inside
    an allowed root at all). Returns ``(path, "")`` on success or
    ``(None, reason)`` when the operation must be refused.
    """
    safe_name = sanitize_component(candidate)
    if not safe_name:
        return None, f"unsafe/empty folder name: {candidate!r}"

    try:
        root_res = Path(root).resolve(strict=False)
        target = (root_res / safe_name).resolve(strict=False)
    except (OSError, RuntimeError) as exc:
        return None, f"cannot resolve path: {exc}"

    try:
        target.relative_to(root_res)
    except ValueError:
        return None, f"path escapes its root: {target}"

    allowed = list(allowed_roots) if allowed_roots is not None else _usable_roots()
    if allowed and not any(_is_inside(target, r) for r in allowed):
        return None, f"outside allowed delete roots: {target}"

    # Final gate (dp.guard): Windows/System32/Desktop/temp/roots/depth checks.
    from .guard import check_delete_target
    verdict = check_delete_target(target)
    if not verdict.allowed:
        return None, verdict.reason

    # Never touch a drive root, and never a path that is itself an allowed root.
    if target.parent == target or any(_same_path(target, r) for r in allowed):
        return None, f"refusing to delete a protected root: {target}"

    return target, ""


def _is_inside(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _same_path(a: Path, b: Path) -> bool:
    return str(a).lower().rstrip("\\/") == str(b).lower().rstrip("\\/")


def path_contains_protected(target: Path) -> str:
    """Extra belt-and-braces check on the resolved path components."""
    parts = {p.lower() for p in target.parts}
    for guarded in ("windows", "system32", "winsxs", "syswow64"):
        if guarded in parts:
            return guarded
    return ""


def is_admin_sid() -> bool:
    """True on Windows when the process token is elevated."""
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


# ── Risk assessment (H1) ─────────────────────────────────────────────
def _word_match(needle: str, haystack: str) -> bool:
    """Whole-word/phrase match, so 'intel' never matches 'orbit downloader'."""
    return re.search(r"(?<![a-z0-9])" + re.escape(needle.strip()) + r"(?![a-z0-9])",
                     haystack) is not None


def assess_risk(
    name: str,
    publisher: str = "",
    system_component: bool = False,
    install_location: str = "",
    uninstall_string: str = "",
) -> RiskResult:
    """
    Decide whether an app may be removed.

    Three levels, each with a clear meaning in the UI:

    * ``block`` — Windows itself: OS components, drivers, runtimes that other
      programs depend on. Devil Purge will not remove these. They are listed
      so the user can see them, and can still be *cleaned* (cache only).
    * ``warn``  — removable, but a power-user decision (vendors, shared
      components, Microsoft desktop apps).
    * ``safe``  — ordinary third-party applications.
    """
    haystack = " ".join([name or "", publisher or "", install_location or ""]).lower()
    name_l = (name or "").lower()
    reasons: list[str] = []

    if system_component:
        reasons.append("marked as a system component in the registry")

    if any(_word_match(k, haystack) for k in SYSTEM_NAME_KEYWORDS):
        reasons.append("name matches a critical Windows feature")

    if any(_word_match(k, haystack) for k in DRIVER_KEYWORDS):
        reasons.append("the component itself is a driver / runtime / framework")
    elif (any(_word_match(k, haystack) for k in VENDOR_KEYWORDS)
          and any(_word_match(w, name_l) for w in UTILITY_WORDS)):
        # "Intel Driver & Support Assistant" updates chipset/bluetooth drivers:
        # removing it leaves the machine unable to receive driver updates.
        reasons.append("hardware driver-update utility")

    # Microsoft-published: only a hard block when it really is a driver/runtime
    # or marked as a system component. Teams/Office/VS Code fall through to warn.
    publisher_is_ms = any(p in (publisher or "").lower() for p in SYSTEM_PUBLISHERS)
    everyday_ms = any(k in name_l for k in EVERYDAY_MS_APPS)
    if publisher_is_ms and not everyday_ms:
        if any(k in name_l for k in ("driver", "runtime", "redistributable",
                                     "framework", "sdk", "service pack")):
            reasons.append("Microsoft-published system runtime/driver")

    if not (uninstall_string or "").strip() and not install_location:
        reasons.append("registry entry has no uninstall command")

    hard = (
        system_component
        or any("critical Windows feature" in r
               or "the component itself is a driver" in r
               or "system runtime/driver" in r
               or "system component" in r for r in reasons)
    )
    if hard:
        return RiskResult("block", reasons)

    # ── warn level ────────────────────────────────────────────────
    if reasons:                       # e.g. no uninstall command -> caution
        return RiskResult("warn", reasons)
    if publisher_is_ms:
        return RiskResult("warn", ["published by Microsoft — remove only if you "
                                   "do not use this app"])
    if any(_word_match(k, haystack) for k in VENDOR_KEYWORDS):
        return RiskResult("warn", ["hardware-vendor app — check what depends on it"])
    if any(_word_match(k, haystack) for k in WARN_KEYWORDS):
        return RiskResult("warn", ["name/publisher suggests a shared component"])

    return RiskResult("safe", [])


def looks_like_trusted_uninstaller(uninstall_string: str) -> bool:
    """Guard against deleting folders for entries whose uninstaller is bogus."""
    from .config import TRUSTED_UNINSTALLERS
    s = (uninstall_string or "").strip().strip('"').lower()
    if not s:
        return False
    exe = ntpath.basename(s.split('"')[0].split(" /")[0].split(" -")[0]).strip()
    return any(token in exe for token in TRUSTED_UNINSTALLERS) or exe.endswith(".exe")


def is_probably_same_app(folder_name: str, app_name: str, publisher: str) -> tuple[bool, str]:
    """
    Only delete a leftover folder when its name plausibly belongs to the app.
    Prevents 'Chrome' from matching 'Chrome Remote Desktop Helper' style misses
    in the other direction (deleting something unrelated).
    """
    def norm(text: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", (text or "").lower())

    folder_raw = (folder_name or "").strip().lower()
    folder = norm(folder_raw)
    if len(folder) < 3:
        return False, "folder name too short to match safely"

    name_norm = norm(app_name)
    pub_norm = norm(publisher)
    tokens = [t for t in re.split(r"[^a-z0-9]+", (app_name or "").lower()) if len(t) > 3]
    pub_tokens = [t for t in re.split(r"[^a-z0-9]+", (publisher or "").lower()) if len(t) > 3]

    if name_norm and folder == name_norm:
        return True, "exact normalised match"
    if pub_norm and folder == pub_norm:
        return True, "publisher match"

    candidates = [name_norm] + tokens + pub_tokens
    for token in candidates:
        if token and token == folder:
            return True, "name token match"
    for token in candidates:
        if len(token) >= 4 and (folder.startswith(token) or
                                (len(folder) >= 4 and token.startswith(folder))):
            return True, f"partial match on '{token}'"

    return False, "name does not match the selected app"
