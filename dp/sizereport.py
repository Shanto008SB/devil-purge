"""
Disk-usage report: which app occupies how much space, plus the usual
"hidden" consumers (temp sandbox, backups) — printed to the console and/or
exported as CSV / JSON.

    python devil_purge.py --size-report
    python devil_purge.py --size-report --csv sizes.csv
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path

from .config import AppRecord
from .sizing import human_record_size, human_size


def _group(records: list[AppRecord]) -> list[tuple[str, int, list[AppRecord]]]:
    buckets: dict[str, list[AppRecord]] = {}
    for record in records:
        publisher = (record.publisher or "Unknown publisher").strip()
        buckets.setdefault(publisher, []).append(record)
    out = []
    for publisher, items in buckets.items():
        total = sum(r.size_bytes for r in items)
        out.append((publisher, total, sorted(items, key=lambda r: -r.size_bytes)))
    out.sort(key=lambda item: -item[1])
    return out


def build_rows(records: list[AppRecord], include_groups: bool = True) -> list[dict]:
    rows: list[dict] = []
    for index, record in enumerate(sorted(records, key=lambda r: -r.size_bytes), start=1):
        rows.append({
            "rank": index,
            "name": record.name,
            "version": record.version,
            "publisher": record.publisher,
            "size": human_record_size(record),
            "bytes": record.size_bytes,
            "measured": record.has_real_size,
            "source": record.size_source,
            "risk": record.risk,
            "install_location": record.install_location,
        })
    if include_groups:
        for publisher, total, items in _group(records):
            rows.append({
                "rank": "",
                "name": f"[group] {publisher} ({len(items)} app"
                        f"{'' if len(items) == 1 else 's'})",
                "version": "",
                "publisher": publisher,
                "size": human_size(total),
                "bytes": total,
                "measured": any(i.has_real_size for i in items),
                "source": "group",
                "risk": "",
                "install_location": "",
            })
    return rows


def print_table(rows: list[dict], total_bytes: int, stream=None) -> None:
    import sys
    out = stream or sys.stdout

    apps = [r for r in rows if r["source"] != "group"]
    groups = [r for r in rows if r["source"] == "group"]

    def width(key, header, limit):
        longest = max((len(str(r[key])) for r in rows), default=0) if rows else 0
        return min(limit, max(len(header), longest))

    w_rank = max(1, len(str(len(apps))))
    w_name = width("name", "APPLICATION", 46)
    w_pub = width("publisher", "PUBLISHER", 26)
    w_size = max(len("SIZE"), width("size", "SIZE", 10))

    rule = "-" * (w_rank + 2 + w_name + 2 + w_pub + 2 + w_size)

    out.write(f"\nDEVIL PURGE — disk usage report ({time.strftime('%Y-%m-%d %H:%M')})\n")
    out.write("=" * len(rule) + "\n")
    out.write(f"{'#':>{w_rank}}  {'APPLICATION':<{w_name}}  "
              f"{'PUBLISHER':<{w_pub}}  {'SIZE':>{w_size}}\n")
    out.write(rule + "\n")

    for row in apps:
        name, publisher = str(row["name"]), str(row["publisher"])
        if len(name) > w_name:
            name = name[: w_name - 1] + "…"
        if len(publisher) > w_pub:
            publisher = publisher[: w_pub - 1] + "…"
        out.write(f"{row['rank']:>{w_rank}}  {name:<{w_name}}  "
                  f"{publisher:<{w_pub}}  {row['size']:>{w_size}}\n")

    if groups:
        out.write(rule + "\n")
        out.write("BY PUBLISHER\n")
        out.write(rule + "\n")
        for row in groups:
            name = str(row["name"]).replace("[group] ", "")
            if len(name) > w_name + w_pub + 2:
                name = name[: w_name + w_pub + 1] + "…"
            out.write(f"{'':>{w_rank}}  {name:<{w_name + w_pub + 2}}  "
                      f"{row['size']:>{w_size}}\n")

    out.write("=" * len(rule) + "\n")
    out.write(f"TOTAL: {human_size(total_bytes)}\n")
    out.write("'~' = registry estimate, '≥' = scan truncated by the time budget.\n\n")


def export_csv(rows: list[dict], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    return path


def export_json(rows: list[dict], path: Path, extra: dict | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"generated": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "apps": rows, **(extra or {})}
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def other_consumers() -> list[tuple[str, int]]:
    """Temp sandbox + backups + logs — the space Devil Purge itself uses."""
    import tempfile
    from .config import BACKUP_DIR, LOG_DIR

    items: list[tuple[str, int]] = []
    total = 0
    sandbox = Path(tempfile.gettempdir())
    try:
        for entry in sandbox.glob("DevilPurge_*"):
            for child in entry.rglob("*"):
                if child.is_file():
                    try:
                        total += child.stat().st_size
                    except OSError:
                        pass
        items.append(("Devil Purge temp sandbox", total))
    except OSError:
        pass

    for label, folder in (("Registry backups", BACKUP_DIR), ("Logs", LOG_DIR)):
        size = 0
        if folder.is_dir():
            for child in folder.rglob("*"):
                if child.is_file():
                    try:
                        size += child.stat().st_size
                    except OSError:
                        pass
        items.append((label, size))
    return items
