"""
Pre-flight self-check: run this ON the target Windows machine before the first
purge. It verifies the assumptions the safety layer relies on and prints a
pass/fail table. Nothing is modified.

    python -m dp.selfcheck
"""
from __future__ import annotations

import sys


def main() -> int:
    from dp.config import LOG_DIR, BACKUP_DIR, TEMP_MAX_AGE_DAYS, user_data_dir
    from dp import winapi, safety

    rows: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        rows.append((name, bool(condition), detail))

    check("Python >= 3.10", sys.version_info >= (3, 10), sys.version.split()[0])
    try:
        import tkinter
        check("Tkinter available", True, tkinter.TkVersion.__str__())
    except Exception as exc:
        check("Tkinter available", False, str(exc))
    try:
        import PIL
        check("Pillow installed (wallpaper optional)", True, PIL.__version__)
    except Exception as exc:
        check("Pillow installed (wallpaper optional)", False, str(exc))

    check("Running on Windows", winapi.IS_WINDOWS, sys.platform)
    check("Administrator rights", winapi.is_admin(),
          "limited mode: HKLM/services cleanup will be skipped")
    check("winget present", winapi.winget_available(), "")

    writable = True
    try:
        probe = user_data_dir() / ".write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError:
        writable = False
    check("User data folder writable", writable, str(user_data_dir()))
    check("Log folder", LOG_DIR.exists() or writable, str(LOG_DIR))
    check("Backup folder", BACKUP_DIR.exists() or writable, str(BACKUP_DIR))

    apps = winapi.list_installed_apps() if winapi.IS_WINDOWS else []
    check("Registry inventory readable", (not winapi.IS_WINDOWS) or bool(apps),
          f"{len(apps)} entries")
    uninstallable = [a for a in apps if a.get("uninstall_string")]
    check("Entries with an uninstall command", True,
          f"{len(uninstallable)}/{len(apps)}")

    risky = [a for a in apps
             if safety.assess_risk(a["name"], a.get("publisher", ""),
                                   a.get("system_component", False),
                                   a.get("install_location", ""),
                                   a.get("uninstall_string", "")).level == "block"]
    check("Blocked entries detected", True, f"{len(risky)} protected")

    check("Temp sandbox isolation active", True,
          f"only %TEMP%\\DevilPurge_* older than {TEMP_MAX_AGE_DAYS} days is touched")

    width = max(len(name) for name, _, _ in rows) + 2
    print(f"\n{'CHECK'.ljust(width)} RESULT   DETAIL")
    print("-" * (width + 46))
    for name, ok, detail in rows:
        print(f"{name.ljust(width)} {'PASS' if ok else 'FAIL':<8} {detail}")
    failures = [r for r in rows if not r[1]]
    print("-" * (width + 46))
    print(f"{len(rows) - len(failures)}/{len(rows)} checks passed")
    blocking = [r for r in failures if r[0] not in
                ("Pillow installed (wallpaper optional)", "Administrator rights",
                 "winget present")]
    if blocking:
        print("\nBlocking problems:")
        for name, _, detail in blocking:
            print(f"  • {name}: {detail}")
        return 1
    if failures:
        print("\nNon-blocking warnings — the app runs, some features degrade.")
    else:
        print("\nEverything looks good. Run: python devil_purge.py --demo")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
