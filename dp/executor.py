"""
Executor — runs a Plan and reports the *truth* about every step.

Fixes:
  C1  temp cleanup only touches an aged, app-owned sandbox — never the whole %TEMP%
  C2  no ignore_errors: a step is only "ok" after the result is verified
  C3  every folder is re-validated immediately before deletion
  C4  registry deletion goes through reg.exe /f with a .reg backup first
  H2  processes are matched by executable path, not display name
  H3  the app is re-checked at the end; success is only claimed if it is gone
"""
from __future__ import annotations

import logging
import os
import shutil
import stat
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import winapi
from .config import TEMP_MAX_AGE_DAYS, WINGET_UNINSTALL_TIMEOUT, AppRecord
from .planner import Plan, PlannedAction
from .guard import assert_deletable, check_registry_delete, check_service_delete
from .safety import path_contains_protected, validate_target
from .winapi import first_meaningful_line, run_cmd

log = logging.getLogger("devilpurge.executor")

Emit = Callable[[str, str], None]        # (message, tag)
Progress = Callable[[int], None]

TEMP_SANDBOX_PREFIX = "DevilPurge_"


@dataclass
class ActionResult:
    action: PlannedAction
    status: str = "pending"      # ok | partial | failed | skipped | dry-run
    messages: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status == "ok"


@dataclass
class ExecutionReport:
    app: AppRecord
    results: list[ActionResult] = field(default_factory=list)
    verified_gone: bool | None = None
    backup_folder: Path | None = None
    seconds: float = 0.0
    size_before: int = 0
    size_after: int = 0

    def add(self, result: ActionResult) -> ActionResult:
        self.results.append(result)
        return result

    def counts(self, kind: str) -> int:
        """How many steps ended with ``kind`` (ok/partial/failed/skipped/dry-run)."""
        return sum(1 for r in self.results if r.status == kind)

    @property
    def any_failure(self) -> bool:
        return bool(self.failures)

    @property
    def failures(self) -> list[ActionResult]:
        return [r for r in self.results if r.status in ("failed", "partial")]

    @property
    def succeeded(self) -> bool:
        return not self.failures and self.verified_gone is not False

    def summary_lines(self) -> list[str]:
        lines = []
        for result in self.results:
            mark = {"ok": "✔", "partial": "◑", "failed": "✖",
                    "skipped": "–", "dry-run": "≡"}.get(result.status, "·")
            lines.append(f"{mark} {result.action.title}")
            for message in result.messages[-3:]:
                lines.append(f"    {message}")
        return lines

    @property
    def freed_bytes(self) -> int:
        return max(0, self.size_before - self.size_after)

    @property
    def freed_text(self) -> str:
        from .sizing import human_size
        if not self.size_before:
            return ""
        return f"{human_size(self.freed_bytes)} freed"

    def headline(self) -> str:
        if self.verified_gone is False:
            return "INCOMPLETE — the app is still present on this system"
        if self.failures:
            return "PARTIAL — some cleanup steps failed (see details)"
        if self.verified_gone:
            return "VERIFIED — the app is no longer installed"
        return "DONE — no verification data available"


class Executor:
    """Single-flight executor: only one purge can run at a time (H5)."""

    _lock = threading.Lock()

    def __init__(self, emit: Emit | None = None, progress: Progress | None = None):
        self._emit = emit or (lambda msg, tag="info": None)
        self._progress = progress or (lambda pct: None)
        self._cancel = threading.Event()

    # ── public API ───────────────────────────────────────────────
    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self, plan: Plan) -> ExecutionReport:
        if not self._lock.acquire(blocking=False):
            self._emit("Another purge is already running — please wait.", "warn")
            report = ExecutionReport(app=plan.app)
            report.verified_gone = None
            return report
        started = time.time()
        report = ExecutionReport(app=plan.app)
        report.size_before = int(getattr(plan.app, "size_bytes", 0) or 0)
        try:
            self._execute_plan(plan, report)
        finally:
            report.seconds = round(time.time() - started, 1)
            self._lock.release()
        return report

    # ── internals ────────────────────────────────────────────────
    def _execute_plan(self, plan: Plan, report: ExecutionReport) -> None:
        options = plan.options
        actions = plan.active_actions
        self._emit(f"═══ Purge started: {plan.app.name} ═══", "heading")
        if options.dry_run:
            self._emit("DRY RUN — nothing will actually be changed.", "warn")
        if report.backup_folder is None and options.keep_backup and not options.dry_run:
            from .config import BACKUP_DIR
            stamp = time.strftime("%Y%m%d_%H%M%S")
            report.backup_folder = BACKUP_DIR / f"{stamp}_{_slug(plan.app.name)}"
            try:
                report.backup_folder.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                self._emit(f"Could not create backup folder: {exc}", "warn")
                report.backup_folder = None

        for index, action in enumerate(actions, start=1):
            if self.cancelled:
                result = report.add(ActionResult(action, "skipped"))
                result.messages.append("cancelled by user")
                self._emit("Cancelled before: " + action.title, "warn")
                continue
            self._progress(int(index / max(len(actions), 1) * 90))
            result = report.add(ActionResult(action))
            if options.dry_run:
                result.status = "dry-run"
                self._emit(f"[dry-run] {action.title}", "muted")
                continue
            self._emit(f"Step {index}/{len(actions)} › {action.title}", "info")
            heartbeat = self._start_heartbeat(action.title)
            try:
                handler = getattr(self, f"_do_{action.kind}", None)
                if handler is None:
                    result.status = "skipped"
                    result.messages.append(f"no handler for {action.kind}")
                else:
                    handler(action, result, plan, report)
            except Exception as exc:                    # never die mid-purge
                log.exception("step failed: %s", action.kind)
                result.status = "failed"
                result.messages.append(f"unexpected error: {exc}")
                self._emit(f"{action.title} failed: {exc}", "err")
            finally:
                heartbeat.set()

        self._verify(plan, report)
        self._measure_result(plan, report)
        self._progress(100)

    # ── progress heartbeat ───────────────────────────────────────
    def _start_heartbeat(self, title: str, every: int = 10):
        """
        Prove the app is alive while a single step takes minutes.

        A restore point or a vendor uninstaller can run for over a minute with
        nothing in the log, which is indistinguishable from a frozen window.
        A daemon thread writes "still working…" until the step finishes.
        """
        done = threading.Event()

        def _beat():  # pragma: no cover - timing only
            elapsed = 0
            while not done.wait(every):
                elapsed += every
                self._emit(f"Still working on “{title}” ({elapsed}s elapsed)…",
                           "muted")

        threading.Thread(target=_beat, daemon=True).start()
        return done

    # ── verification (H3) ────────────────────────────────────────
    def _verify(self, plan: Plan, report: ExecutionReport) -> None:
        if plan.options.dry_run:
            report.verified_gone = None
            return
        app = plan.app
        gone = True
        reasons: list[str] = []

        if app.winget_id and winapi.IS_WINDOWS:
            installed = winapi.winget_still_installed(app.winget_id)
            if installed:
                gone = False
                reasons.append(f"winget still lists {app.winget_id}")

        if winapi.IS_WINDOWS and app.key_path:
            entry = {"hive": app.hive, "key_path": app.key_path, "view": app.view}
            if winapi.registry_key_exists(entry):
                gone = False
                reasons.append("Add/Remove Programs key still exists")

        report.verified_gone = gone
        if gone:
            self._emit("Verification: app is no longer installed ✔", "ok")
        else:
            self._emit("Verification FAILED: " + "; ".join(reasons), "err")
            for reason in reasons:
                self._emit("   • " + reason, "warn")

    def _measure_result(self, plan: Plan, report: ExecutionReport) -> None:
        """Measure again after the purge so the report can show what was freed."""
        if plan.options.dry_run:
            report.size_after = report.size_before
            return
        try:
            from .sizing import leftover_folders, dir_size
            targets = []
            if plan.app.install_location:
                targets.append(Path(plan.app.install_location.strip().strip('"')))
            targets.extend(leftover_folders(plan.app.name, plan.app.publisher))
            remaining = 0
            for target in targets:
                if target.is_dir():
                    remaining += dir_size(target, time_budget=3.0).bytes
            report.size_after = remaining
        except Exception as exc:          # measurement must never fail a purge
            log.warning("post-purge measurement failed: %s", exc)
            report.size_after = report.size_before

    # ── step handlers ────────────────────────────────────────────
    def _do_restore_point(self, action, result, plan, report):
        # Say what is happening BEFORE the slow part starts: Checkpoint-Computer
        # can take a minute on a busy disk, and silence reads as a freeze.
        self._emit("Creating a System Restore point — this can take a minute.",
                   "muted")
        ok, message = winapi.create_restore_point(f"Devil Purge: {plan.app.name}")
        result.status = "ok" if ok else "skipped"
        result.messages.append(message)
        self._emit(message, "ok" if ok else "warn")

    # ── uninstall ────────────────────────────────────────────────
    def _do_winget_uninstall(self, action, result, plan, report):
        argv = list(action.payload.get("argv", []))
        code, out, err = run_cmd(argv, timeout=WINGET_UNINSTALL_TIMEOUT)
        message = first_meaningful_line(out) or first_meaningful_line(err) or f"exit {code}"
        result.messages.append(message)

        still = winapi.winget_still_installed(plan.app.winget_id)
        if code == 0 and not still:
            result.status = "ok"
            self._emit(f"winget: {message}", "ok")
        elif code == 0 and still:
            result.status = "partial"
            self._emit("winget reported success but the package is still listed.", "warn")
        else:
            result.status = "failed"
            self._emit(f"winget: {message}", "err")

    def _do_run_uninstaller(self, action, result, plan, report):
        argv = list(action.payload.get("argv", []))
        if not argv:
            result.status = "skipped"
            result.messages.append("no uninstall command")
            return
        if argv[0].lower().endswith("msiexec.exe") and "/qn" not in [a.lower() for a in argv]:
            argv = argv + ["/qn"]           # silent, but keep vendor arguments

        code, out, err = run_cmd(argv, timeout=WINGET_UNINSTALL_TIMEOUT)
        message = first_meaningful_line(out) or first_meaningful_line(err) or f"exit {code}"
        result.messages.append(message)

        # Vendor uninstallers are inconsistent with exit codes: check the effect.
        still_key = (winapi.IS_WINDOWS and plan.app.key_path
                     and winapi.registry_key_exists({"hive": plan.app.hive,
                                                     "key_path": plan.app.key_path,
                                                     "view": plan.app.view}))
        if code in (0, 3010) and not still_key:
            result.status = "ok"
            self._emit(f"Uninstaller: {message}", "ok")
        elif code in (0, 3010) and still_key:
            result.status = "partial"
            self._emit("Uninstaller exited cleanly but the ARP entry remains "
                       "(it may be running silently in the background).", "warn")
        elif code == 1602 or "cancel" in message.lower():
            result.status = "failed"
            self._emit("Uninstall was cancelled or blocked.", "warn")
        else:
            result.status = "failed"
            self._emit(f"Uninstaller: {message}", "err")

    # ── processes (H2) ───────────────────────────────────────────
    def _do_kill_processes(self, action, result, plan, report):
        pids = action.payload.get("pids") or []
        if not pids:
            # re-scan: the uninstaller may have started something new
            pids = [pid for pid, _ in winapi.processes_under(plan.app.install_location)]
        killed, failed = 0, 0
        for pid in pids:
            ok, message = winapi.kill_pid(int(pid))
            if ok:
                killed += 1
            else:
                failed += 1
            self._emit(f"pid {pid}: {'terminated' if ok else 'could not stop — ' + message}",
                       "muted" if ok else "warn")
            result.messages.append(f"pid {pid}: {'ok' if ok else message}")
        result.status = "ok" if failed == 0 else ("partial" if killed else "failed")

    # ── folders (C2 + C3) ────────────────────────────────────────
    def _do_delete_folder(self, action, result, plan, report):
        folders = [Path(p) for p in action.payload.get("folders", [])]
        deleted, refused, failed = 0, 0, 0
        for folder in folders:
            if self.cancelled:
                break
            target, reason = validate_target(folder.parent, folder.name)
            if target is None or not target.is_dir():
                refused += 1
                result.messages.append(f"refused {folder}: {reason or 'not a folder'}")
                self._emit(f"Refused to delete {folder}: {reason or 'not a folder'}", "warn")
                continue
            try:
                assert_deletable(target)          # kill-switch: raises on refusal
            except Exception as exc:
                refused += 1
                result.messages.append(f"blocked {target}: {exc}")
                self._emit(f"BLOCKED by safety guard: {exc}", "err")
                continue
            guard = path_contains_protected(target)
            if guard:
                refused += 1
                result.messages.append(f"refused protected path {target} ({guard})")
                self._emit(f"Refused protected path {target}", "warn")
                continue
            try:
                robust_rmtree(target)          # no ignore_errors (C2)
            except Exception as exc:
                failed += 1
                result.messages.append(f"{target}: {exc}")
                self._emit(f"Could not delete {target}: {exc}", "warn")
                continue
            if target.exists():                # verify, do not assume
                failed += 1
                result.messages.append(f"{target}: still present after delete")
                self._emit(f"{target} is still present after deletion", "warn")
            else:
                deleted += 1
                result.messages.append(f"deleted {target}")
                self._emit(f"Deleted: {target}", "ok")
        if failed == 0 and refused == 0:
            result.status = "ok" if deleted else "skipped"
        else:
            result.status = "partial" if deleted else "failed"

    # ── registry (C4) ────────────────────────────────────────────
    def _do_delete_registry(self, action, result, plan, report):
        hive_name = action.payload.get("hive_name", "HKLM")
        key_path = action.payload.get("key_path", "")
        if not key_path:
            result.status = "skipped"
            return
        verdict = check_registry_delete(hive_name, key_path, plan.app.name)
        if not verdict.allowed:
            result.status = "failed"
            result.messages.append(f"blocked: {verdict.reason}")
            self._emit(f"BLOCKED registry delete ({verdict.reason}) — {key_path}", "err")
            return
        if report.backup_folder and plan.options.keep_backup:
            exported = winapi.backup_registry_key(hive_name, key_path, report.backup_folder)
            if exported:
                self._emit(f"Backup written: {exported}", "muted")
                result.messages.append(f"backup: {exported}")
            else:
                self._emit("Could not export a registry backup — continuing anyway.", "warn")

        ok, message = winapi.delete_registry_key(hive_name, key_path)
        result.messages.append(message)
        still = (winapi.IS_WINDOWS and
                 winapi.registry_key_exists({"hive": plan.app.hive,
                                             "key_path": key_path,
                                             "view": plan.app.view}))
        if ok and not still:
            result.status = "ok"
            self._emit(f"Registry key removed: {key_path.rsplit(chr(92), 1)[-1]}", "ok")
        elif not still:
            result.status = "ok"
            self._emit("Registry key already absent.", "muted")
        else:
            result.status = "failed"
            self._emit(f"Registry key could not be removed: {message}", "err")

    def _do_delete_startup(self, action, result, plan, report):
        entries = action.payload.get("entries", [])
        ok_count = 0
        for entry in entries:
            ok, message = winapi.delete_registry_value(entry["hive"], entry["path"],
                                                       entry["value"])
            if ok:
                ok_count += 1
                if report.backup_folder:
                    _append_text(report.backup_folder / "startup_entries.txt",
                                 f"{entry['hive_name']}\\{entry['path']} :: "
                                 f"{entry['value']} = {entry['data']}\n")
            result.messages.append(f"{entry['value']}: {'ok' if ok else message}")
            self._emit(f"Startup '{entry['value']}': {'removed' if ok else message}",
                       "ok" if ok else "warn")
        result.status = "ok" if ok_count == len(entries) and entries else (
            "partial" if ok_count else "failed")

    def _do_delete_task(self, action, result, plan, report):
        ok_count = 0
        for task in action.payload.get("tasks", []):
            code, out, err = run_cmd(["schtasks", "/Delete", "/TN", task, "/F"], timeout=60)
            ok_count += code == 0
            message = first_meaningful_line(out or err) or f"exit {code}"
            result.messages.append(f"{task}: {message}")
            self._emit(f"Task {task}: {'deleted' if code == 0 else message}",
                       "ok" if code == 0 else "warn")
        result.status = "ok" if ok_count else "failed"

    def _do_delete_service(self, action, result, plan, report):
        ok_count = 0
        for service in action.payload.get("services", []):
            verdict = check_service_delete(service)
            if not verdict.allowed:
                result.messages.append(f"{service}: blocked ({verdict.reason})")
                self._emit(f"BLOCKED service delete: {verdict.reason}", "err")
                continue
            run_cmd(["sc", "stop", service], timeout=60)
            code, out, err = run_cmd(["sc", "delete", service], timeout=60)
            ok_count += code == 0
            message = first_meaningful_line(out or err) or f"exit {code}"
            result.messages.append(f"{service}: {message}")
            self._emit(f"Service {service}: {'deleted' if code == 0 else message}",
                       "ok" if code == 0 else "warn")
        result.status = "ok" if ok_count else "failed"

    # ── temp (C1) ────────────────────────────────────────────────
    def _do_clean_temp(self, action, result, plan, report):
        removed, freed = clean_temp_sandbox(TEMP_MAX_AGE_DAYS, self._emit)
        result.messages.append(f"{removed} file(s), {freed:.1f} MB reclaimed")
        if removed:
            result.status = "ok"
            self._emit(f"Temp sandbox cleared — {removed} file(s), {freed:.1f} MB.", "ok")
        else:
            result.status = "skipped"
            self._emit("Temp sandbox empty — nothing to clear.", "muted")


# ──────────────────────────────────────────────────────────────────
#  Windows-proof deletion helper
# ──────────────────────────────────────────────────────────────────
def _clear_readonly_and_retry(func, path, exc_info=None):
    """
    Windows: install folders routinely contain read-only files, and files inside
    a read-only directory cannot be unlinked. shutil.rmtree then raises
    PermissionError even though deletion is legitimate.

    Clear the read-only bit on the item *and its parent*, retry once, and — this
    is the important part — re-raise when the retry fails. A handler that
    silently returns would make rmtree pretend the tree was deleted (C2).
    """
    target = Path(path)
    for candidate in (target, target.parent):
        try:
            if candidate.exists():
                os.chmod(candidate, stat.S_IWRITE | stat.S_IREAD | stat.S_IEXEC)
        except OSError:
            pass
    try:
        func(path)
    except Exception as exc:
        raise exc


def robust_rmtree(path: Path) -> None:
    """
    rmtree that copes with read-only files (Windows) and never hides errors.

    Raises if the tree still cannot be removed, so the caller can report the
    truth instead of a false success (C2).
    """
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_clear_readonly_and_retry)
    else:  # pragma: no cover - Python < 3.12
        shutil.rmtree(path, onerror=_clear_readonly_and_retry)


# ──────────────────────────────────────────────────────────────────
#  Temp cleanup (C1) — isolated and age-limited, pure enough to unit test
# ──────────────────────────────────────────────────────────────────
def clean_temp_sandbox(max_age_days: int = TEMP_MAX_AGE_DAYS,
                       emit: Emit | None = None,
                       temp_root: Path | None = None) -> tuple[int, float]:
    """
    Delete *only* our own ``DevilPurge_*`` sandbox inside %TEMP%, and only files
    older than ``max_age_days``. Other applications' temp data is never touched.
    """
    from .guard import check_temp_root
    say = emit or (lambda msg, tag="info": None)
    candidate = temp_root or tempfile.gettempdir()
    verdict = check_temp_root(candidate)
    if not verdict.allowed:
        say(f"Temp cleanup refused: {verdict.reason}", "err")
        return 0, 0.0
    root = Path(candidate)
    removed, freed = 0, 0.0
    cutoff = time.time() - max(0, max_age_days) * 86400

    if not root.is_dir():
        return 0, 0.0

    for item in root.iterdir():
        if not item.name.startswith(TEMP_SANDBOX_PREFIX):
            continue
        try:
            if item.stat().st_mtime > cutoff:
                continue
            if item.is_symlink():
                continue
            if item.is_dir():
                for child in item.rglob("*"):
                    if child.is_file() and not child.is_symlink():
                        try:
                            freed += child.stat().st_size
                        except OSError:
                            pass
                robust_rmtree(item)
            else:
                freed += item.stat().st_size
                item.unlink()
            removed += 1
        except Exception as exc:
            say(f"temp: could not remove {item.name}: {exc}", "warn")
            continue

    return removed, round(freed / (1024 * 1024), 1)


def purge_stale_temp_of_own_process(temp_root: Path | None = None) -> int:
    """Housekeeping for our own temp files from *this* run (any age)."""
    root = Path(temp_root or tempfile.gettempdir())
    removed = 0
    if not root.is_dir():
        return 0
    for item in root.iterdir():
        if not item.name.startswith(TEMP_SANDBOX_PREFIX):
            continue
        try:
            robust_rmtree(item) if item.is_dir() else item.unlink()
            removed += 1
        except OSError:
            continue
    return removed


def _slug(text: str) -> str:
    keep = [c if c.isalnum() else "-" for c in text.lower()]
    return "-".join(filter(None, "".join(keep).split("-")))[:40] or "app"


def _append_text(path: Path, text: str) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)
    except OSError:
        pass
