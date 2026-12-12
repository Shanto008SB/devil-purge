#!/usr/bin/env python3
"""
╔══════════════════════════════════════════════════════════════════╗
║   DEVIL PURGE  —  Guarded Deep Uninstaller                       ║
║   Guardian_X Edition  •  v2.1 (safety-first, installer-ready)    ║
╠══════════════════════════════════════════════════════════════════╣
║   What changed vs v1                                             ║
║     • Inventory from the ARP registry (works on any language)     ║
║     • Every purge is PREVIEWED, then backed up, then VERIFIED     ║
║     • No more whole-%TEMP% wipe, no false "success" reports       ║
║     • Drivers / runtimes / OS components are blocked, not guessed ║
╠══════════════════════════════════════════════════════════════════╣
║   Requirements : Python 3.10+   (pip install pillow)             ║
║   Run          : python devil_purge.py                           ║
║                  python devil_purge.py --demo     (no changes)   ║
║                  python devil_purge.py --verbose                 ║
║   Admin rights are required for HKLM / service level cleanup —    ║
║   without them those steps are skipped and reported as such.      ║
╚══════════════════════════════════════════════════════════════════╝
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

MIN_PYTHON = (3, 10)


def _version() -> str:
    """Version string — read from the single source (dp.config.VERSION)."""
    from dp.config import VERSION
    return VERSION


def _check_python() -> None:
    if sys.version_info < MIN_PYTHON:
        sys.exit(f"Devil Purge needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]}+ "
                 f"(running {sys.version.split()[0]}).")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="devil_purge",
        description="Devil Purge — guarded deep uninstaller (preview, backup, verify).",
    )
    parser.add_argument("--demo", action="store_true",
                        help="use built-in sample data; nothing on disk is touched")
    parser.add_argument("--elevate", action="store_true",
                        help="ask for administrator rights at startup "
                             "(default: start normally, elevate on demand)")
    parser.add_argument("--no-elevate", action="store_true",
                        help="(kept for compatibility) same as the default: "
                             "never ask at startup")
    parser.add_argument("--admin", action="store_true",
                        help="internal: this process was already elevated by us")
    parser.add_argument("--dry-run", action="store_true",
                        help="start with dry-run turned on")
    parser.add_argument("--verbose", action="store_true", help="debug logging")
    parser.add_argument("--no-console", action="store_true",
                        help="never show a terminal window (auto-on for double-click)")
    parser.add_argument("--console", action="store_true",
                        help="force a visible terminal for troubleshooting")
    parser.add_argument("--install-shortcut", action="store_true",
                        help="create a Desktop shortcut (pythonw = no console)")
    parser.add_argument("--scan-report", action="store_true",
                        help="diagnose the inventory: which install sources were "
                             "read, how many apps each one produced, then exit")
    parser.add_argument("--size-report", action="store_true",
                        help="measure disk usage of every app, print a table, then exit")
    parser.add_argument("--csv", metavar="FILE",
                        help="with --size-report: also write a CSV file")
    parser.add_argument("--json", metavar="FILE",
                        help="with --size-report: also write a JSON file")
    parser.add_argument("--no-cache", action="store_true",
                        help="with --size-report: ignore cached measurements")
    parser.add_argument("--clean-cache", metavar="APP",
                        help="clear caches/logs of APP only, keeping it installed")
    parser.add_argument("--clean-cache-all", action="store_true",
                        help="report cache sizes for every app (add --yes to clean)")
    parser.add_argument("--apply", action="store_true",
                        help="with --clean-cache/--clean-cache-all: actually delete "
                             "(default is a dry run)")
    parser.add_argument("--yes", action="store_true",
                        help="do not ask for confirmation")
    parser.add_argument("--lang", choices=["en"],
                        help="interface language (English only; kept for "
                             "script compatibility)")
    parser.add_argument("--version", action="version",
                        version=f"Devil Purge {_version()}")
    return parser.parse_args(argv)


def _launched_from_terminal() -> bool:
    """True when stdout is a real console (user typed `python devil_purge.py`)."""
    try:
        return bool(sys.stdout) and sys.stdout.isatty()
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    _check_python()
    args = _parse_args(argv)

    from dp.logging_setup import setup_logging
    log = setup_logging(verbose=args.verbose)

    from dp import winapi
    from dp.config import APP_NAME

    # DPI awareness must be set before Tk creates any window (else blurry UI).
    winapi.enable_dpi_awareness()

    if args.scan_report:
        return _scan_report(args)

    if args.size_report:
        return _size_report(args)

    if args.clean_cache or args.clean_cache_all:
        return _clean_cache(args)

    if args.install_shortcut:
        script = Path(sys.argv[0]).resolve()
        ok, detail = winapi.create_desktop_shortcut(script)
        log.info("shortcut: %s (%s)", detail, ok)
        print(("Desktop shortcut created: " if ok else "Could not create shortcut: ")
              + detail)
        return 0 if ok else 1

    # ── Console policy ────────────────────────────────────────────
    # Goal: no terminal window is ever visible unless the user asked for one.
    silent = args.no_console or (not args.console and not _launched_from_terminal())
    if args.console:
        silent = False
    if not args.demo and silent:
        # Double-click / shortcut / scheduled: there must be no window at all.
        winapi.hide_console_hard()
    # If we were started from an existing terminal (tty), we deliberately do
    # NOT hide it: GetConsoleWindow() would hide the *user's own* terminal
    # window. Our subprocesses use CREATE_NO_WINDOW, so nothing flashes either.

    # One purge at a time, machine-wide: a second copy would fight over the same
    # folders and registry keys.
    if winapi.IS_WINDOWS and not args.demo:
        if not winapi.acquire_single_instance():
            log.warning("another Devil Purge instance is already running")
            if sys.stderr:
                print("Devil Purge is already running.")
            try:
                from tkinter import messagebox
                messagebox.showwarning("Devil Purge",
                                      "Devil Purge is already running.\n"
                                      "Close the other window first.")
            except Exception:
                pass
            return 0

    # ── Elevation policy ──────────────────────────────────────────
    # We do NOT elevate at startup by default.
    #
    # Relaunching ourselves through UAC and then exiting the parent proved to
    # be a silent dead end: if the elevated child died for any reason, the user
    # saw the first window close and then nothing at all -- no error, no log
    # line from the child. So the app always starts in the current security
    # context, and the header badge lets the user request admin rights later
    # (close-then-relaunch with a clear message).
    want_elevation = args.elevate or args.admin
    if (want_elevation and winapi.IS_WINDOWS and not args.demo
            and not args.admin and not winapi.is_admin()):
        sys.argv.append("--admin")          # the elevated child must not re-prompt
        if silent:
            sys.argv.append("--no-console")
        # The child is started by relaunch_self_elevated(), which already adds
        # --admin; adding it here as well made argparse exit on a duplicate
        # flag, so the elevated window never appeared. Deduplicate first.
        sys.argv = list(dict.fromkeys(sys.argv))
        ok, message = winapi.relaunch_self_elevated()
        if ok:
            log.info("re-launched with administrator rights (parent exiting)")
            return 0
        log.warning("continuing without elevation: %s", message)
        winapi.ELEVATION_DECLINED = True

    try:
        import importlib
        importlib.import_module("tkinter")   # availability probe
    except ImportError:
        message = ("Tkinter is not available. Use the official python.org installer "
                   "with 'tcl/tk and IDLE' checked.")
        log.error(message)
        _notify_error(message)
        return 2

    from dp.ui import DevilPurgeUI

    try:
        app = DevilPurgeUI(demo=args.demo, lang=args.lang,
                       admin_hint=want_elevation)
    except Exception as exc:
        # Something failed *before* a window existed: a windowed build shows
        # nothing at all in that case, so surface it twice (log + dialog).
        log.exception("could not create the main window")
        _report_startup_failure(exc)
        return 3
    if args.dry_run:
        app.dry_run_default()
    log.info("%s UI ready (demo=%s, admin=%s)", APP_NAME, args.demo, winapi.is_admin())
    try:
        app.mainloop()
    except KeyboardInterrupt:
        log.info("interrupted by user")
    except Exception as exc:                     # last-resort: never vanish silently
        log.exception("fatal UI error")
        _notify_error(f"Devil Purge stopped unexpectedly:\n{exc}")
        return 1
    return 0


def _scan_report(args) -> int:
    """
    "Some of my apps are missing" is a support question, not a bug report.

    This prints every install source the scanner knows about, how many entries
    each one produced, and a friendly verdict for the likely culprits
    (per-user installs, Store packages, winget, antivirus-protected vendors).
    """
    from dp import scanner, winapi

    print("Devil Purge — inventory diagnostics")
    print("=" * 78)
    print(f"platform : {sys.platform}")
    print(f"admin    : {winapi.is_admin() if winapi.IS_WINDOWS else 'n/a (not Windows)'}")
    print(f"source   : {'demo data' if args.demo else 'this machine'}")
    print()

    print("Registry branches (Add/Remove Programs):")
    if not winapi.IS_WINDOWS:
        print("  (skipped — this is not a Windows machine)")
    elif args.demo:
        print("  (skipped — demo data does not read the registry)")
    else:
        branches = winapi.registry_branch_counts()
        if not branches:
            print("  (none readable — this is the problem)")
        for name, count in branches.items():
            flag = "" if count else "   <-- empty: permission or 32/64-bit view"
            print(f"  {name:<34} {count:>4} entries{flag}")
    print()

    apps = scanner.scan(demo=args.demo)
    counts = scanner.source_counts(apps)
    print(f"Total apps found: {len(apps)}")
    for source in ("registry", "store", "winget"):
        print(f"  from {source:<9}: {counts.get(source, 0)}")
    print()

    if apps:
        print("First 15 entries:")
        for app in apps[:15]:
            origin = (getattr(app, "source", "") or "registry").title()
            print(f"  [{origin:<8}] {app.name[:44]:<46} {getattr(app, 'version', '') or ''}")
        print()

    print("Where apps can hide (what this build reads):")
    print("  ✔ HKLM native + WOW6432Node (machine-wide installs)")
    print("  ✔ HKCU native + WOW6432Node (per-user installs: VS Code, Brave, Zoom…)")
    print("  ✔ Microsoft Store / MSIX packages (Get-AppxPackage)")
    print()
    print("Still not listed on purpose:")
    print("  • portable apps (no installer, no registry entry at all)")
    print("  • Windows optional features and OS components")
    print("  • kernel drivers without an Add/Remove Programs entry")
    print()
    print("If a specific app is missing, note its name and run this command as")
    print("administrator once — per-machine keys are unreadable without it.")
    return 0


def _size_report(args) -> int:
    """CLI: measure every app and print/export a disk-usage table."""
    from dp import scanner, sizereport
    from dp.sizing import SizeCache, human_size

    apps = scanner.scan(demo=args.demo)
    if not apps:
        print("No installed applications were found (are you on Windows, "
              "and did you run as administrator?)")
        return 1

    cache = SizeCache()
    if args.no_cache and cache.path.exists():
        cache.path.unlink(missing_ok=True)
        cache = SizeCache()

    print(f"Measuring {len(apps)} applications… (first run can take a minute)")
    scanner.measure_records(apps, cache=cache,
                            emit=lambda msg, tag="muted": print("  " + msg,
                                                                end="\r", flush=True))
    print(" " * 60, end="\r")

    total = sum(r.size_bytes for r in apps)
    rows = sizereport.build_rows(apps)
    sizereport.print_table(rows, total)
    for label, size in sizereport.other_consumers():
        print(f"  Devil Purge — {label}: {human_size(size)}")

    if args.csv:
        print("CSV written:", sizereport.export_csv(rows, __import__("pathlib").Path(args.csv)))
    if args.json:
        from pathlib import Path as _P
        print("JSON written:", sizereport.export_json(
            rows, _P(args.json), {"total_bytes": total, "app_count": len(apps)}))
    return 0


def _clean_cache(args) -> int:
    """CLI: clear caches/logs of one app (or all) without uninstalling."""
    from dp import cleaner, scanner
    from dp.sizing import human_size

    apps = scanner.scan(demo=args.demo)
    if not apps:
        print("No applications found.")
        return 1

    if args.clean_cache:
        needle = args.clean_cache.strip().lower()
        matches = [a for a in apps
                   if needle in a.name.lower() or needle == a.winget_id.lower()]
        if not matches:
            print(f"No installed app matches {args.clean_cache!r}. "
                  "Try: python devil_purge.py --size-report")
            return 1
        if len(matches) > 1:
            print("Several apps match, please be more specific:")
            for app in matches[:10]:
                print(f"  • {app.name}")
            return 1
        records = matches
    else:
        records = apps

    scans = [cleaner.scan_app(app) for app in records]
    usable = [s for s in scans if s.found]

    if not usable:
        print("No cache folders found — nothing to clean.")
        return 0

    total = sum(s.total_bytes for s in usable)
    print(f"\nCache folders found ({human_size(total)}):")
    for scan in usable:
        print(f"\n  {scan.app_name} — {human_size(scan.total_bytes)}")
        for target in scan.targets:
            print(f"    [{target.kind:5}] {target.mb:>8.1f} MB  {target.path}")
        for note in scan.skipped[:3]:
            print(f"    kept: {note}")

    if not args.apply:
        print("\nDRY RUN — nothing was deleted. Re-run with --apply to clear these.")
        return 0

    if not args.yes:
        answer = input("\nDelete these cache folders? The app remains installed. "
                       "[y/N] ").strip().lower()
        if answer not in ("y", "yes"):
            print("Cancelled.")
            return 0

    results = []
    for scan in usable:
        print(f"\nClearing {scan.app_name}…")
        results.append(cleaner.clean_targets(
            scan.targets, emit=lambda msg, tag="info": print(f"  {msg}")))

    freed = sum(r.freed_bytes for r in results)
    deleted = sum(len(r.deleted) for r in results)
    failed = sum(len(r.failed) for r in results)
    print(f"\nDone — {deleted} folder(s) cleared, {human_size(freed)} freed"
          + (f", {failed} could not be cleared (in use)." if failed else "."))

    for scan in usable:
        record = next((a for a in records if a.name == scan.app_name), None)
        if record and not cleaner.app_still_installed(record):
            print(f"WARNING: {scan.app_name} could not be verified as still installed.")
    return 0


def _report_startup_failure(exc: BaseException) -> None:
    """
    Explain a failed start even when no window ever appeared.

    Order matters: try a Tk dialog, then a MessageBox straight from user32
    (works even if Tk itself is broken), and always leave a text file next to
    the log so the user can send it to us.
    """
    from dp.config import LOG_DIR

    detail = f"{type(exc).__name__}: {exc}"
    log_path = LOG_DIR / "devilpurge.log"

    # 1. plain-text crash note the user can copy
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / "startup-error.txt").write_text(
            "Devil Purge could not start.\n\n"
            f"{detail}\n\nFull log: {log_path}\n",
            encoding="utf-8")
    except OSError:
        pass

    message = ("Devil Purge could not start.\n\n"
               f"{detail}\n\nDetails were written to:\n{log_path}")

    # 2. Tk dialog
    try:
        from tkinter import messagebox
        messagebox.showerror("Devil Purge — startup failed", message)
        return
    except Exception:
        pass

    # 3. last resort: a native message box, no Tk, no console needed
    try:
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, message, "Devil Purge — startup failed", 0x10)
    except Exception:
        pass


def _notify_error(message: str) -> None:
    """Show a dialog when there is no console to print to."""
    from dp.config import LOG_DIR
    try:
        from tkinter import messagebox
        messagebox.showerror("Devil Purge",
                             f"{message}\n\nDetails: {LOG_DIR / 'devilpurge.log'}")
    except Exception:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
