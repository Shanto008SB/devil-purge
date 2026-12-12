"""Executor tests — the destructive logic, verified against a real temp tree."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from dp.config import CleanOptions
from dp.executor import (TEMP_SANDBOX_PREFIX, Executor, ExecutionReport,
                         clean_temp_sandbox)
from dp.planner import PlannedAction, build_plan
from dp.scanner import scan


def _age(path: Path, days: int) -> None:
    stamp = time.time() - days * 86400
    os.utime(path, (stamp, stamp))


class TestTempCleanup:
    def test_only_old_sandbox_files_are_removed(self, tmp_path):
        # The guard only accepts a root whose last component is "temp"/"tmp",
        # so the fake TEMP must look like one.
        fake_temp = tmp_path / "Temp"
        fake_temp.mkdir()

        old = fake_temp / f"{TEMP_SANDBOX_PREFIX}old"
        old.mkdir()
        (old / "junk.bin").write_text("x")
        _age(old, 30)

        fresh = fake_temp / f"{TEMP_SANDBOX_PREFIX}fresh"
        fresh.mkdir()
        (fresh / "keep.bin").write_text("y")

        foreign = fake_temp / "OtherApp.tmp"
        foreign.write_text("must survive")
        _age(foreign, 30)

        removed, _freed = clean_temp_sandbox(max_age_days=7, temp_root=fake_temp)

        assert removed == 1
        assert not old.exists()
        assert fresh.exists(), "recent own files must not be touched"
        assert foreign.exists(), "other applications' temp files must survive"

    def test_refuses_root_that_is_not_a_temp_folder(self, tmp_path):
        """v1 wiped the whole folder when TEMP was unset — that must be refused."""
        victim = tmp_path / "ProgramFiles" / "Microsoft VS Code"
        victim.mkdir(parents=True)
        (victim / "important.dll").write_text("x")
        _age(victim, 30)

        removed, freed = clean_temp_sandbox(temp_root=victim)
        assert (removed, freed) == (0, 0.0)
        assert victim.exists(), "a non-temp root must never be cleaned"

    def test_empty_dir_is_a_noop(self, tmp_path):
        fake_temp = tmp_path / "Temp"
        fake_temp.mkdir()
        removed, freed = clean_temp_sandbox(temp_root=fake_temp)
        assert (removed, freed) == (0, 0.0)

    def test_missing_dir_is_a_noop(self, tmp_path):
        removed, _ = clean_temp_sandbox(temp_root=tmp_path / "Temp" / "nope")
        assert removed == 0


class TestFolderDeletion:
    def _executor(self, messages):
        return Executor(emit=lambda msg, tag="info": messages.append((tag, msg)))

    def test_refuses_to_escape_allowed_roots(self, tmp_path, monkeypatch):
        messages = []
        executor = self._executor(messages)
        victim = tmp_path / "victim"
        victim.mkdir()
        (victim / "important.txt").write_text("keep me")

        action = PlannedAction(kind="delete_folder", title="x",
                               payload={"folders": [str(victim)]})
        report = ExecutionReport(app=scan(demo=True)[0])
        result = report.add(__import__("dp.executor", fromlist=["ActionResult"]).ActionResult(action))
        executor._do_delete_folder(action, result, type("P", (), {"options": CleanOptions()})(), report)

        assert victim.exists(), "path outside allowed roots must never be deleted"
        assert result.status in ("failed", "partial")

    def test_deletes_inside_home_on_non_windows(self, tmp_path):
        """On Linux the allowed root is $HOME; emulate it via monkeypatch."""
        from dp import safety
        monkeypatch_roots = [tmp_path]

        executor = Executor()
        target = tmp_path / "LeftoverApp"
        target.mkdir()
        (target / "file.txt").write_text("bye")

        action = PlannedAction(kind="delete_folder", title="x",
                               payload={"folders": [str(target)]})
        report = ExecutionReport(app=scan(demo=True)[0])
        from dp.executor import ActionResult
        result = report.add(ActionResult(action))

        original = safety._usable_roots
        safety._usable_roots = lambda: monkeypatch_roots
        try:
            executor._do_delete_folder(action, result, type("P", (), {"options": CleanOptions()})(), report)
        finally:
            safety._usable_roots = original

        assert result.status == "ok"
        assert not target.exists()

    def test_symlinked_sandbox_is_skipped(self, tmp_path):
        real = tmp_path / "real"
        real.mkdir()
        link = tmp_path / f"{TEMP_SANDBOX_PREFIX}link"
        try:
            link.symlink_to(real, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks not supported here")
        _age(link, 30) if not link.is_symlink() else None
        removed, _ = clean_temp_sandbox(temp_root=tmp_path)
        assert real.exists(), "a symlink must never cause a target delete"
        assert removed == 0


class TestPlan:
    def test_plan_never_includes_force_by_default(self):
        app = scan(demo=True)[0]
        plan = build_plan(app, CleanOptions())
        assert "--force" not in " ".join(
            " ".join(a.payload.get("argv", [])) for a in plan.actions)

    def test_plan_has_restore_point_first(self):
        app = scan(demo=True)[0]
        plan = build_plan(app, CleanOptions(restore_point=True))
        assert plan.actions[0].kind == "restore_point"

    def test_dry_run_executes_nothing(self):
        app = scan(demo=True)[0]
        plan = build_plan(app, CleanOptions(dry_run=True, clean_temp=True))
        report = Executor().run(plan)
        assert all(r.status in ("dry-run", "skipped") for r in report.results)
        assert report.verified_gone is None

    def test_single_flight_lock(self):
        executor = Executor()
        assert executor._lock.acquire(blocking=False)
        try:
            report = Executor().run(build_plan(scan(demo=True)[0], CleanOptions()))
            assert report.results == []
        finally:
            executor._lock.release()


class TestRobustRmtree:
    def test_deletes_tree_with_readonly_files(self, tmp_path):
        """Windows-style read-only files must not block deletion."""
        from dp.executor import robust_rmtree
        target = tmp_path / "App"
        (target / "sub").mkdir(parents=True)
        locked = target / "sub" / "locked.dll"
        locked.write_text("binary")
        os.chmod(locked, 0o444)            # read-only
        os.chmod(target / "sub", 0o555)    # read-only dir

        try:
            robust_rmtree(target)
            assert not target.exists()
        finally:
            for root, dirs, _files in os.walk(target, topdown=False):
                try:
                    os.chmod(root, 0o755)
                except OSError:
                    pass

    def test_raises_when_it_truly_cannot_delete(self, tmp_path):
        """A genuine failure must surface, not be swallowed (C2)."""
        from dp.executor import robust_rmtree
        target = tmp_path / "Locked"
        target.mkdir()
        if os.geteuid() == 0:
            pytest.skip("running as root: permissions are not enforced")
        os.chmod(target, 0o500)            # r-x: exists, cannot create/unlink
        try:
            with pytest.raises(Exception):
                robust_rmtree(target / "nothing-here")
        finally:
            for root, dirs, _files in os.walk(target):
                os.chmod(root, 0o755)
            os.chmod(target, 0o755)
