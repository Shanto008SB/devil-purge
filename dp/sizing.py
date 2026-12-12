"""
Real disk-usage measurement for installed applications.

The registry's ``EstimatedSize`` value is missing for a large share of apps
(portable installs, MSIX, many vendor installers), so we measure the folders
ourselves:

  * the install folder (from the registry ``InstallLocation``)
  * the per-user leftovers that really consume space
    (``%LOCALAPPDATA%\\<app>``, ``%APPDATA%\\<app>``, ``%LOCALAPPDATA%\\Programs\\<app>``)

Everything here is OS-agnostic, side-effect free and therefore unit-testable.
Measurement never follows symlinks/junctions (Windows junctions are extremely
common in ``%LOCALAPPDATA%`` and would make sizes explode or loop forever).
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path

CACHE_FILENAME = "sizes.json"
CACHE_TTL_SECONDS = 7 * 24 * 3600        # re-measure after a week
DEFAULT_TIME_BUDGET = 6.0                # seconds per folder before we give up
SKIP_DIR_NAMES = {"$recycle.bin", "system volume information"}


# ──────────────────────────────────────────────────────────────────
#  Formatting
# ──────────────────────────────────────────────────────────────────
def human_size(num_bytes: float | int | None) -> str:
    """1834 → '1.8 KB', 1234567 → '1.2 MB', 0/None → '—'."""
    if num_bytes is None:
        return "—"
    value = float(num_bytes)
    if value <= 0:
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} B"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


# ──────────────────────────────────────────────────────────────────
#  Measuring
# ──────────────────────────────────────────────────────────────────
@dataclass
class SizeResult:
    path: str
    bytes: int = 0
    files: int = 0
    dirs: int = 0
    skipped: int = 0                 # entries we could not read (permissions)
    truncated: bool = False          # time budget hit → size is a lower bound
    measured_at: float = field(default_factory=time.time)

    @property
    def ok(self) -> bool:
        return self.bytes > 0 and not self.truncated

    def to_dict(self) -> dict:
        return {"bytes": self.bytes, "files": self.files, "dirs": self.dirs,
                "skipped": self.skipped, "truncated": self.truncated,
                "measured_at": self.measured_at}

    @classmethod
    def from_dict(cls, path: str, data: dict) -> "SizeResult":
        return cls(path=path, bytes=int(data.get("bytes", 0)),
                   files=int(data.get("files", 0)), dirs=int(data.get("dirs", 0)),
                   skipped=int(data.get("skipped", 0)),
                   truncated=bool(data.get("truncated", False)),
                   measured_at=float(data.get("measured_at", 0)))


def _is_link(entry: os.DirEntry) -> bool:
    """Symlink or Windows junction/reparse point — never descend, never count."""
    try:
        if entry.is_symlink():
            return True
        # Windows junctions report is_dir() == True but have a reparse tag.
        if os.name == "nt":
            st = entry.stat(follow_symlinks=False)
            return bool(getattr(st, "st_file_attributes", 0) & 0x400)  # REPARSE_POINT
    except OSError:
        return True
    return False


def dir_size(path: str | Path, time_budget: float | None = DEFAULT_TIME_BUDGET,
             cancel=None) -> SizeResult:
    """
    Total size of ``path`` in bytes.

    ``time_budget`` stops runaway scans of enormous trees; the result then says
    ``truncated=True`` so the UI can show "≥" instead of an exact number.
    ``cancel`` is an optional callable returning True to abort early.
    """
    root = Path(path)
    result = SizeResult(path=str(root))
    if not str(path) or not root.is_dir():
        return result

    deadline = time.monotonic() + time_budget if time_budget else None
    stack: list[Path] = [root]
    visited = 0

    # One cancellation probe up-front: even a folder with a handful of entries
    # honours it (previously only large trees did).
    if cancel is not None and cancel():
        result.truncated = True
        return result

    while stack:
        if cancel is not None and cancel():
            result.truncated = True
            return result
        if deadline is not None and time.monotonic() > deadline:
            result.truncated = True
            return result
        visited += 1

        current = stack.pop()
        try:
            with os.scandir(current) as iterator:
                for entry in iterator:
                    if _is_link(entry):
                        result.skipped += 1
                        continue
                    if cancel is not None and result.files % 200 == 0 and \
                            result.files and cancel():
                        result.truncated = True
                        return result
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if entry.name.lower() in SKIP_DIR_NAMES:
                                result.skipped += 1
                                continue
                            result.dirs += 1
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            result.bytes += entry.stat(follow_symlinks=False).st_size
                            result.files += 1
                    except (OSError, PermissionError):
                        result.skipped += 1
        except (OSError, PermissionError):
            result.skipped += 1

    return result


# ──────────────────────────────────────────────────────────────────
#  Where to measure
# ──────────────────────────────────────────────────────────────────
def shell_folders() -> list[Path]:
    """
    Indirection so tests (and future platforms) can override the lookup.

    Resolved lazily on every call — earlier versions imported the function once,
    which made the value impossible to patch and hid bugs.
    """
    try:
        from .winapi import user_shell_folders
        folders = user_shell_folders()
    except Exception:
        folders = []
    return [Path(f) for f in folders if f]


def leftover_folders(name: str, publisher: str = "") -> list[Path]:
    """Per-user data folders that belong to the app (best effort, safe names)."""
    from .safety import sanitize_component

    app = sanitize_component(name)
    if not app:
        return []
    folders = shell_folders()
    roaming = folders[0] if len(folders) > 0 else None
    local = folders[1] if len(folders) > 1 else None
    candidates: list[Path | None] = []
    if local:
        candidates += [local / app, local / "Programs" / app]
    if roaming:
        candidates.append(roaming / app)
    if publisher:
        pub = sanitize_component(publisher.split()[0])
        if pub and local:
            candidates.insert(0, local / pub / app)
    seen: set[str] = set()
    found: list[Path] = []
    for candidate in candidates:
        if candidate is None:
            continue
        key = str(candidate).lower()
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_dir():
            found.append(candidate)
    return found


def measure_app(record, time_budget: float = DEFAULT_TIME_BUDGET,
                cancel=None) -> SizeResult:
    """
    Measure one AppRecord: install folder + per-user leftovers.

    Returns a SizeResult whose ``path`` lists every measured folder, so the UI
    can show *why* the number is what it is.
    """
    total = SizeResult(path="")
    parts: list[str] = []

    targets: list[Path] = []
    if record.install_location:
        targets.append(Path(record.install_location.strip().strip('"')))
    targets.extend(leftover_folders(record.name, record.publisher))

    seen: set[str] = set()
    for target in targets:
        key = str(target).lower()
        if key in seen:
            continue
        seen.add(key)
        if not target.is_dir():
            continue
        part = dir_size(target, time_budget=time_budget, cancel=cancel)
        total.bytes += part.bytes
        total.files += part.files
        total.dirs += part.dirs
        total.skipped += part.skipped
        total.truncated = total.truncated or part.truncated
        parts.append(str(target))

    total.path = " | ".join(parts)
    return total


# ──────────────────────────────────────────────────────────────────
#  Cache (so the second launch is instant)
# ──────────────────────────────────────────────────────────────────
class SizeCache:
    """Tiny JSON cache in the user data folder: path → measured size."""

    def __init__(self, path: Path | None = None):
        if path is None:
            from .config import user_data_dir
            path = user_data_dir() / CACHE_FILENAME
        self.path = Path(path)
        self._data: dict[str, dict] = {}
        self.load()

    # ── persistence ──────────────────────────────────────────────
    def load(self) -> None:
        try:
            if self.path.exists():
                self._data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            self._data = {}

    def save(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass

    # ── api ──────────────────────────────────────────────────────
    @staticmethod
    def _key(folder: str) -> str:
        return str(folder).replace("/", "\\").lower()

    def get(self, folder: str) -> SizeResult | None:
        entry = self._data.get(self._key(folder))
        if not entry:
            return None
        result = SizeResult.from_dict(folder, entry)
        age = time.time() - result.measured_at
        if age > CACHE_TTL_SECONDS:
            return None
        return result

    def put(self, folder: str, result: SizeResult) -> None:
        self._data[self._key(folder)] = result.to_dict()

    def invalidate(self, folder: str) -> None:
        self._data.pop(self._key(folder), None)

    def __len__(self) -> int:
        return len(self._data)


def apply_measurement(record, result: SizeResult, source: str = "measured") -> None:
    """Copy a SizeResult onto an AppRecord (shared by UI and CLI)."""
    record.measured_bytes = int(result.bytes)
    record.measured_at = float(result.measured_at)
    record.size_truncated = bool(result.truncated)
    record.measured_paths = result.path
    if result.bytes:
        record.size_source = source


def human_record_size(record) -> str:
    """'1.2 GB' (measured) / '~1.2 GB' (registry estimate) / '—'."""
    if getattr(record, "measured_bytes", 0):
        prefix = "≥" if getattr(record, "size_truncated", False) else ""
        return prefix + human_size(record.measured_bytes)
    if record.estimated_size_kb:
        return "~" + human_size(record.estimated_size_kb * 1024)
    return "—"
