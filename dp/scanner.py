"""
Scanner — builds the AppRecord inventory and enriches it with winget IDs and
risk verdicts. Also provides a cross-platform demo inventory so the UI can be
exercised (and tested) on a machine without Windows.
"""
from __future__ import annotations

import logging
from pathlib import Path

from . import winapi
from .config import AppRecord
from .safety import assess_risk

log = logging.getLogger("devilpurge.scanner")


DEMO_APPS: list[dict] = [
    {"name": "Firefox", "version": "128.0", "publisher": "Mozilla",
     "install_location": r"C:\Program Files\Mozilla Firefox",
     "uninstall_string": r'"C:\Program Files\Mozilla Firefox\uninstall\helper.exe"',
     "estimated_size_kb": 245_760},
    {"name": "VLC media player", "version": "3.0.21", "publisher": "VideoLAN",
     "install_location": r"C:\Program Files\VideoLAN\VLC",
     "uninstall_string": r'"C:\Program Files\VideoLAN\VLC\uninstall.exe"',
     "estimated_size_kb": 143_360},
    {"name": "7-Zip", "version": "24.08", "publisher": "Igor Pavlov",
     "install_location": r"C:\Program Files\7-Zip",
     "uninstall_string": r'"C:\Program Files\7-Zip\Uninstall.exe"',
     "estimated_size_kb": 5_120},
    {"name": "Discord", "version": "1.0.9177", "publisher": "Discord Inc.",
     "install_location": r"C:\Users\user\AppData\Local\Discord",
     "uninstall_string": r'"C:\Users\user\AppData\Local\Discord\Update.exe" --uninstall',
     "estimated_size_kb": 320_000},
    {"name": "WhatsApp", "version": "2.2434.1.0", "publisher": "WhatsApp Inc.",
     "install_location": r"C:\Program Files\WindowsApps\5319275A.WhatsApp",
     "uninstall_string": "", "source": "store",
     "package_full_name": "5319275A.WhatsApp_2.2434.1.0_x64__cv1g1gvanyjgm",
     "estimated_size_kb": 486_400},
    {"name": "Microsoft Teams", "version": "24193.1805", "publisher": "Microsoft Corporation",
     "install_location": r"C:\Program Files\WindowsApps\MSTeams",
     "uninstall_string": "", "estimated_size_kb": 512_000},
    {"name": "NVIDIA Graphics Driver 560.94", "version": "560.94",
     "publisher": "NVIDIA Corporation",
     "install_location": r"C:\Program Files\NVIDIA Corporation",
     "uninstall_string": r'"C:\Program Files\NVIDIA Corporation\Installer2\setup.exe" -uninstall',
     "estimated_size_kb": 1_048_576},
    {"name": "Microsoft Visual C++ 2015-2022 Redistributable (x64)",
     "version": "14.40.33810", "publisher": "Microsoft Corporation",
     "install_location": "", "uninstall_string": "MsiExec.exe /X{9034200B-1D0C-4E2B-9F7A-1C2D3E4F5A6B}",
     "windows_installer": True, "estimated_size_kb": 81_920},
    {"name": "Realtek Audio Driver", "version": "6.0.9675.1", "publisher": "Realtek Semiconductor",
     "install_location": r"C:\Program Files\Realtek\Audio",
     "uninstall_string": r'"C:\Program Files\Realtek\Audio\Setup.exe" -u',
     "estimated_size_kb": 40_960},
]


def scan(demo: bool = False) -> list[AppRecord]:
    """Return the full inventory, ranked by risk then name."""
    raw_entries = DEMO_APPS if demo else winapi.list_installed_apps()
    winget_map = {} if demo else _safe_winget_ids()

    records: list[AppRecord] = []
    for entry in raw_entries:
        record = AppRecord(
            name=entry.get("name", "").strip(),
            version=entry.get("version", "") or "",
            publisher=entry.get("publisher", "") or "",
            install_location=entry.get("install_location", "") or "",
            uninstall_string=entry.get("uninstall_string", "") or "",
            quiet_uninstall_string=entry.get("quiet_uninstall_string", "") or "",
            key_path=entry.get("key_path", "") or "",
            hive=int(entry.get("hive", 0) or 0),
            view=int(entry.get("view", 0) or 0),
            system_component=bool(entry.get("system_component")),
            windows_installer=bool(entry.get("windows_installer")),
            estimated_size_kb=int(entry.get("estimated_size_kb", 0) or 0),
            source=entry.get("source", "registry"),
            package_full_name=entry.get("package_full_name", "") or "",
        )
        if not record.name:
            continue
        # Store packages: drop the "..._1.2.3.0_x64__8wekyb3d8bbwe" noise and
        # the "Microsoft." publisher prefix so the table stays readable.
        if record.source == "store":
            record.name = _pretty_store_name(record.name)
            if record.publisher.upper().startswith("CN="):
                record.publisher = record.publisher.split("=", 1)[1].split(",")[0]
        record.winget_id = winget_map.get(record.name.lower(), "")

        risk = assess_risk(
            name=record.name,
            publisher=record.publisher,
            system_component=record.system_component,
            install_location=record.install_location,
            uninstall_string=record.uninstall_string or record.quiet_uninstall_string,
        )
        record.risk, record.risk_reasons = risk.level, risk.reasons
        records.append(record)

    records.sort(key=_rank)
    log.info("scan complete: %d app(s) (demo=%s)", len(records), demo)
    return records


def _rank(record: AppRecord) -> tuple:
    from .config import RISK_ORDER
    return (RISK_ORDER.get(record.risk, 0), record.name.lower())


def _safe_winget_ids() -> dict[str, str]:
    try:
        return winapi.winget_list_ids()
    except Exception as exc:      # winget missing / broken is not fatal
        log.warning("winget lookup failed: %s", exc)
        return {}


def filter_records(records: list[AppRecord], query: str,
                   only_safe: bool = False) -> list[AppRecord]:
    q = (query or "").strip().lower()
    out = []
    for record in records:
        if only_safe and record.risk != "safe":
            continue
        if not q:
            out.append(record)
            continue
        haystack = " ".join([record.name, record.publisher, record.winget_id,
                             record.install_location]).lower()
        if q in haystack:
            out.append(record)
    return out


def measure_records(records: list[AppRecord], cache=None, emit=None,
                    time_budget: float | None = None, cancel=None) -> int:
    """
    Measure real folder sizes for ``records`` (cache-aware).

    Returns the number of apps measured (cache hits included). Safe to call from
    a worker thread: it only touches the filesystem and the cache object.
    """
    from .sizing import DEFAULT_TIME_BUDGET, SizeCache, dir_size

    own_cache = cache is None
    # NOT `cache or SizeCache()`: SizeCache defines __len__, so an *empty* cache
    # is falsy and would be silently replaced by a fresh one on every call —
    # the cache would never be written or reused.
    cache = cache if cache is not None else SizeCache()
    budget = DEFAULT_TIME_BUDGET if time_budget is None else time_budget
    measured = 0

    for index, record in enumerate(records, start=1):
        if cancel is not None and cancel():
            break
        if record.measured_bytes:
            measured += 1
            continue

        targets: list[Path] = []
        if record.install_location:
            targets.append(Path(record.install_location.strip().strip('"')))
        from .sizing import leftover_folders
        targets.extend(leftover_folders(record.name, record.publisher))

        total_bytes = 0
        truncated = False
        used_paths: list[str] = []
        seen: set[str] = set()

        for target in targets:
            key = str(target).lower()
            if key in seen:
                continue
            seen.add(key)
            if not target.is_dir():
                continue
            cached = cache.get(str(target))
            if cached is not None:
                part = cached
            else:
                part = dir_size(target, time_budget=budget, cancel=cancel)
                cache.put(str(target), part)
            total_bytes += part.bytes
            truncated = truncated or part.truncated
            used_paths.append(str(target))

        record.measured_bytes = total_bytes
        if used_paths:
            record.measured_paths = " | ".join(used_paths)
            record.size_source = "measured"
        record.size_truncated = truncated
        if total_bytes:
            measured += 1
        if emit and (index % 5 == 0 or index == len(records)):
            emit(f"Measuring disk usage… {index}/{len(records)}", "muted")

    if own_cache:
        cache.save()
    return measured


def _pretty_store_name(raw: str) -> str:
    """
    Turn a package identity into something a human can read.

    "Microsoft.ApplicationCompatibilityEnhancements_1.2511.9.0_x64__8wekyb3d8bbwe"
        -> "Application Compatibility Enhancements"
    "1527c705-839a-4832-9118-54d4bd6a0c36"
        -> "Package 1527c705 (Windows system package)"
    """
    import re as _re

    text = (raw or "").strip()
    if not text:
        return text

    # Unresolved manifest resource string, e.g. "ms-resource:App Name".
    # Windows does not resolve these through PowerShell, so showing them raw
    # looks like a bug. "Clipchamp/App Name" -> "Clipchamp", else a clean label.
    if text.lower().startswith("ms-resource:"):
        tail = text.split(":", 1)[1].split("/")[0].strip()
        if not tail or tail.lower() in ("app name", "appname", "application name"):
            return "Store package (name unavailable)"
        return tail

    # bare package identity with version suffix
    if "_" in text and text.count("_") >= 2:
        text = text.split("_")[0]

    if _re.fullmatch(r"[0-9a-fA-F-]{28,}", text) and text.count("-") >= 4:
        return f"Package {text[:8]} (Windows system package)"

    # Microsoft.Foo.Bar -> "Foo Bar"
    if text.lower().startswith("microsoft."):
        text = text.split(".", 1)[1]

    # CamelCase -> spaced words, but never inside an all-caps token
    # ("WhatsApp" must stay "WhatsApp", "WindowsCalculator" splits).
    # split before an uppercase letter that starts a new word:
    # "WindowsCalculator" -> "Windows Calculator", "WhatsApp" -> "Whats App"
    # is unavoidable without a dictionary, so known brand spellings are kept.
    keep = ("WhatsApp", "YouTube", "iPhone", "OneDrive", "OneNote",
            "PowerPoint", "SharePoint", "LinkedIn", "DevOps", "PlayStation")
    placeholders = {word: f"\x00{i}\x00" for i, word in enumerate(keep)}
    for word, token in placeholders.items():
        text = text.replace(word, token)
    text = _re.sub(r"(?<=[a-z])(?=[A-Z])", " ", text)
    for word, token in placeholders.items():
        text = text.replace(token, word)
    text = text.replace(".", " ").replace("_", " ")
    return _re.sub(r"\s+", " ", text).strip()


def is_system_store_app(record: AppRecord) -> bool:
    """Windows inbox packages: listed for completeness, never removable."""
    if getattr(record, "source", "") != "store":
        return False
    if record.system_component:
        return True
    name = (record.name or "").lower()
    # Only real infrastructure. Everyday Store apps published by Microsoft
    # (Calculator, Photos, Paint, Terminal…) are perfectly removable.
    return any(token in name for token in (
        "windows system package", "vclibs", "net native", "ui.xaml",
        "appruntime", "hostruntime", "windowsappruntime", "directx",
        "aifabric", "compatabilityenhancements", "compatibilityenhancements",
        "heifimage", "hevcvideo", "av1video", "vp9video", "webpimage",
        "avcencoder", "av1encoder", "rawimage", "webmedia", "codec",
        "shellcomponent", "credential dialog host", "accountscontrol",
        "heif", "hevc",
    ))


def source_counts(records: list[AppRecord]) -> dict[str, int]:
    """How many rows came from each install source (registry / store / winget)."""
    counts: dict[str, int] = {}
    for record in records:
        key = (getattr(record, "source", "") or "registry").lower()
        counts[key] = counts.get(key, 0) + 1
    return counts


def count_by_risk(records: list[AppRecord]) -> dict[str, int]:
    counts = {"safe": 0, "warn": 0, "block": 0}
    for record in records:
        counts[record.risk] = counts.get(record.risk, 0) + 1
    return counts
