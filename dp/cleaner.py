"""
Clean-only mode — reclaim disk space **without uninstalling** the application.

Typical case: "Firefox/Discord/Teams is huge, but I want to keep it."
Uninstalling is wrong there; what is actually large is the cache.

Safety model (allow-list, never a deny-list):
  * we only ever look *inside* the app's own folders
  * we only delete a folder whose **leaf name** is a well-known cache/log/temp
    folder (``Cache``, ``GPUCache``, ``Code Cache``, ``Crashpad``, ``logs`` …)
  * anything that smells like user data (``User Data``, ``Profiles``,
    ``Local Storage``, ``IndexedDB``, ``Cookies``, ``Login Data``,
    ``Extensions``, ``settings`` …) is refused even if it were whitelisted
  * the app's root folder itself is never a target
  * every deletion still passes ``dp.guard`` and ``robust_rmtree``

So the worst possible outcome is: a cache folder is deleted and the app rebuilds
it on next launch. Settings, logins and documents are untouched.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

MAX_DEPTH = 4                    # how deep under an app folder we look
MAX_CANDIDATES = 200

# Leaf names that are *by definition* regenerable caches / logs / temp.
CACHE_DIR_NAMES = frozenset({
    "cache", "caches", "cache2", "cache_data", "cachestorage", "cache storage",
    "cachefs", "httpcache", "webcache", "mediacache", "media cache",
    "image cache", "video cache", "imgcache", "thumbnails", "document cache",
    "gpucache", "gpu cache", "gpu_cache", "shadercache", "grshadercache",
    "dawncache", "dawnwebgpucache", "code cache", "codecache",
    "scriptcache", "script cache", "cacheddata", "cacheddata_v2",
    "cached profiles", "blob_storage", "service worker", "serviceworker",
    "component_crx_cache", "extensions_crx_cache", "optimizationhints",
    "optimization hints", "crashpad", "crashes", "crashreports", "crashdumps",
    "dumps", "minidumps", "logs", "log", "tmp", "temp", ".cache",
    "swcaches", "wasm cache", "wasmcache", "pgo", "jitraises", "inetcache",
    "startup cache", "startupcache", "shader cache", "gpu cache",
})

# Anything matching these is user data or configuration — never touched, even
# if a future edit whitelists it by accident.
USER_DATA_NAMES = frozenset({
    "user data", "userdata", "profile", "profiles", "default", "local storage",
    "localstorage", "session storage", "sessionstorage", "indexeddb",
    "indexed db", "cookies", "cookies-journal", "login data", "logins",
    "web data", "history", "bookmarks", "favorites", "wallet", "keys",
    "credentials", "settings", "config", "configuration", "license",
    "licenses", "extensions", "addons", "plugins", "themes", "dictionaries",
    "documents", "desktop", "downloads", "saves", "savegames", "save games",
    "projects", "workspace", "workspaces", "databases", "sqlite", "accounts",
    "tokens", "sessions", "backups", "backup",
})

TEMP_FILE_SUFFIXES = (".tmp", ".temp", ".dmp", ".old")
LOG_FILE_SUFFIXES = (".log", ".log1", ".log2", ".etl")


@dataclass
class CacheTarget:
    path: Path
    bytes: int = 0
    files: int = 0
    kind: str = "cache"          # cache | logs | temp
    reason: str = ""

    @property
    def mb(self) -> float:
        return round(self.bytes / (1024 * 1024), 1)


@dataclass
class CacheScan:
    app_name: str
    roots: list[Path] = field(default_factory=list)
    targets: list[CacheTarget] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    @property
    def total_bytes(self) -> int:
        return sum(t.bytes for t in self.targets)

    @property
    def total_mb(self) -> float:
        return round(self.total_bytes / (1024 * 1024), 1)

    @property
    def found(self) -> bool:
        return bool(self.targets)


# ──────────────────────────────────────────────────────────────────
#  Which folders belong to the app
# ──────────────────────────────────────────────────────────────────
def app_roots(record) -> list[Path]:
    """
    Folders we are allowed to search for caches.

    Deliberately limited to the app's own install folder and its per-user data
    folders — never a shared vendor root, never a system folder.
    """
    from .safety import sanitize_component
    from .sizing import shell_folders

    roots: list[Path] = []
    if getattr(record, "install_location", ""):
        candidate = Path(str(record.install_location).strip().strip('"'))
        if candidate.is_dir():
            roots.append(candidate)

    name = sanitize_component(getattr(record, "name", "") or "")
    publisher = sanitize_component((getattr(record, "publisher", "") or "").split()[0]
                                   if getattr(record, "publisher", "") else "")
    if name:
        for base in shell_folders():
            for candidate in (base / name, base / "Programs" / name):
                if candidate.is_dir():
                    roots.append(candidate)
            if publisher:
                deeper = base / publisher / name
                if deeper.is_dir():
                    roots.append(deeper)

    # de-duplicate, keep order, never include a filesystem root
    unique: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        key = str(root).lower()
        if key in seen:
            continue
        seen.add(key)
        if root.anchor and str(root) in (root.anchor, root.anchor + os.sep):
            continue
        unique.append(root)
    return unique


# ──────────────────────────────────────────────────────────────────
#  Classification
# ──────────────────────────────────────────────────────────────────
def classify_name(name: str) -> str | None:
    """'cache' → 'cache'; 'logs' → 'logs'; 'User Data' → None (never delete)."""
    leaf = (name or "").strip().lower()
    if not leaf:
        return None
    if leaf in USER_DATA_NAMES:
        return None
    if leaf in CACHE_DIR_NAMES:
        if leaf in {"logs", "log"}:
            return "logs"
        if leaf in {"tmp", "temp"}:
            return "temp"
        return "cache"
    return None


def _dir_stats(path: Path, limit_files: int = 200_000) -> tuple[int, int]:
    """(bytes, files) — never follows symlinks, never raises."""
    total, files = 0, 0
    stack = [path]
    while stack and files < limit_files:
        current = stack.pop()
        try:
            with os.scandir(current) as iterator:
                for entry in iterator:
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        continue
        except OSError:
            continue
    return total, files


def scan_app(record) -> CacheScan:
    """
    Find every cache/log/temp folder inside the app's own folders.

    Read-only: nothing is deleted here, so it is safe to call for a preview.
    """
    result = CacheScan(app_name=getattr(record, "name", "?"))
    roots = app_roots(record)
    result.roots = roots
    if not roots:
        result.skipped.append("no app folder found on disk")
        return result

    seen: set[str] = set()
    for root in roots:
        stack: list[tuple[Path, int]] = [(root, 0)]
        while stack:
            current, depth = stack.pop()
            if depth >= MAX_DEPTH:
                continue
            try:
                with os.scandir(current) as iterator:
                    for entry in iterator:
                        try:
                            if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                                continue
                        except OSError:
                            continue
                        child = Path(entry.path)
                        kind = classify_name(entry.name)
                        if kind is None:
                            # Not a cache itself. We still *look inside* user-data
                            # containers (Chromium puts Cache/Code Cache/GPUCache
                            # under "User Data\Default"), but nothing there can be
                            # deleted unless its own leaf name is whitelisted.
                            if entry.name.lower() in USER_DATA_NAMES:
                                result.skipped.append(f"kept user data: {child}")
                            stack.append((child, depth + 1))
                            continue
                        key = str(child).lower()
                        if key in seen:
                            continue
                        seen.add(key)
                        size, files = _dir_stats(child)
                        # Keep empty caches out of the list, but never drop a
                        # real folder because its size is large.
                        if files == 0 or size == 0:
                            continue
                        result.targets.append(CacheTarget(
                            path=child, bytes=size, files=files, kind=kind,
                            reason=f"{kind} folder"))
                        if len(result.targets) >= MAX_CANDIDATES:
                            result.skipped.append("candidate limit reached")
                            return _sorted_scan(result)
            except OSError:
                continue

    return _sorted_scan(result)


def _sorted_scan(scan: CacheScan) -> CacheScan:
    scan.targets.sort(key=lambda t: -t.bytes)
    return scan


def loose_files(record) -> list[Path]:
    """Stray *.tmp / *.log / *.dmp files directly inside the app folders."""
    found: list[Path] = []
    for root in app_roots(record):
        try:
            with os.scandir(root) as iterator:
                for entry in iterator:
                    try:
                        if entry.is_symlink() or not entry.is_file(follow_symlinks=False):
                            continue
                    except OSError:
                        continue
                    low = entry.name.lower()
                    if low.endswith(TEMP_FILE_SUFFIXES) or low.endswith(LOG_FILE_SUFFIXES):
                        found.append(Path(entry.path))
        except OSError:
            continue
    return found


# ──────────────────────────────────────────────────────────────────
#  Deletion
# ──────────────────────────────────────────────────────────────────
@dataclass
class CleanResult:
    deleted: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)
    freed_bytes: int = 0
    skipped: list[str] = field(default_factory=list)

    @property
    def freed_mb(self) -> float:
        return round(self.freed_bytes / (1024 * 1024), 1)

    @property
    def ok(self) -> bool:
        return not self.failed and bool(self.deleted)


def clean_targets(targets: list[CacheTarget], emit=None, dry_run: bool = False,
                  cancel=None) -> CleanResult:
    """
    Delete the given cache folders/files.

    Each path is re-validated with the guard immediately before deletion; a
    refusal is recorded as a failure, never silently swallowed.
    """
    from .executor import robust_rmtree
    from .guard import assert_deletable

    say = emit or (lambda msg, tag="info": None)
    result = CleanResult()

    for target in targets:
        if cancel is not None and cancel():
            result.skipped.append("cancelled by user")
            break

        path = Path(target.path)
        if not path.exists():
            result.skipped.append(f"already gone: {path}")
            continue

        # Never delete something that is not a known cache folder.
        if path.is_dir() and classify_name(path.name) is None:
            result.failed.append((str(path), "not a cache folder"))
            say(f"Refused (not a cache folder): {path}", "warn")
            continue

        try:
            assert_deletable(path)
        except Exception as exc:
            # Path-level refusals (Windows, System32, drive roots) mean the
            # target simply does not exist in a deletable location.
            if not path.exists():
                result.skipped.append(f"not present: {path}")
            else:
                result.failed.append((str(path), str(exc)))
                say(f"Blocked by safety guard: {exc}", "err")
            continue

        if dry_run:
            result.deleted.append(str(path))
            result.freed_bytes += target.bytes
            continue

        try:
            if path.is_dir():
                robust_rmtree(path)
            else:
                path.unlink()
        except Exception as exc:
            result.failed.append((str(path), str(exc)))
            say(f"Could not clear {path}: {exc}", "warn")
            continue

        if path.exists():
            result.failed.append((str(path), "still present after delete"))
            say(f"{path} is still present after deletion", "warn")
        else:
            result.deleted.append(str(path))
            result.freed_bytes += target.bytes
            say(f"Cleared: {path} ({target.mb:.1f} MB)", "ok")

    return result


def clean_app(record, emit=None, dry_run: bool = False, cancel=None) -> CleanResult:
    """Convenience: scan then clean one app's caches."""
    scan = scan_app(record)
    return clean_targets(scan.targets, emit=emit, dry_run=dry_run, cancel=cancel)


def app_still_installed(record) -> bool:
    """Post-clean verification: the application must still be there."""
    from . import winapi

    if winapi.IS_WINDOWS and getattr(record, "key_path", ""):
        if winapi.registry_key_exists({"hive": record.hive,
                                       "key_path": record.key_path,
                                       "view": record.view}):
            return True
    location = getattr(record, "install_location", "")
    if location and Path(str(location).strip().strip('"')).is_dir():
        return True
    if not winapi.IS_WINDOWS:
        return True          # cannot verify without a registry; do not claim loss
    return False
