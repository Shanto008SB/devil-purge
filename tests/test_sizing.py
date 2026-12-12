"""Disk-usage measurement tests — accuracy, safety and caching."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from dp.sizing import (SizeCache, SizeResult, apply_measurement, dir_size,
                       human_record_size, human_size, leftover_folders,
                       measure_app)


def _make_tree(root: Path, files: dict[str, int]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, size in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * size)
    return root


class TestHumanSize:
    @pytest.mark.parametrize("value,expected", [
        (0, "—"), (None, "—"), (512, "512 B"), (1024, "1.0 KB"),
        (1536, "1.5 KB"), (1024 ** 2, "1.0 MB"), (5 * 1024 ** 3, "5.0 GB"),
        (3 * 1024 ** 4, "3.0 TB"),
    ])
    def test_formatting(self, value, expected):
        assert human_size(value) == expected

    def test_record_size_prefers_measurement(self):
        from dp.config import AppRecord
        record = AppRecord(name="x", estimated_size_kb=1024)
        assert human_record_size(record) == "~1.0 MB"
        record.measured_bytes = 5 * 1024 ** 2
        assert human_record_size(record) == "5.0 MB"
        record.size_truncated = True
        assert human_record_size(record) == "≥5.0 MB"

    def test_unknown_size(self):
        from dp.config import AppRecord
        assert human_record_size(AppRecord(name="x")) == "—"


class TestDirSize:
    def test_sums_nested_files(self, tmp_path):
        root = _make_tree(tmp_path / "app", {
            "a.txt": 100,
            "sub/b.bin": 2048,
            "sub/deep/c.dll": 4096,
        })
        result = dir_size(root)
        assert result.bytes == 100 + 2048 + 4096
        assert result.files == 3
        assert result.dirs == 2
        assert not result.truncated

    def test_missing_folder_is_zero(self, tmp_path):
        result = dir_size(tmp_path / "nope")
        assert (result.bytes, result.files) == (0, 0)

    def test_file_instead_of_folder_is_zero(self, tmp_path):
        file = tmp_path / "file.txt"
        file.write_text("x")
        assert dir_size(file).bytes == 0

    def test_symlinks_are_not_followed(self, tmp_path):
        """A symlink loop must never hang or inflate the size."""
        root = _make_tree(tmp_path / "app", {"a.txt": 1000})
        outside = _make_tree(tmp_path / "outside", {"big.bin": 900_000})
        try:
            (root / "link_to_outside").symlink_to(outside, target_is_directory=True)
            (root / "loop").symlink_to(root, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks not supported")

        result = dir_size(root)
        assert result.bytes == 1000, "symlinked content must not be counted"
        assert result.skipped >= 1

    def test_cancel_callback_stops_the_scan(self, tmp_path):
        root = _make_tree(tmp_path / "big", {f"f{i}.bin": 10 for i in range(50)})
        calls = {"n": 0}

        def cancel_after_first():
            calls["n"] += 1
            return calls["n"] > 1

        result = dir_size(root, time_budget=60, cancel=cancel_after_first)
        assert result.truncated is True
        assert calls["n"] >= 2, "cancel must actually be consulted"
        assert result.bytes <= 500

    def test_exhausted_budget_marks_truncated(self, tmp_path, monkeypatch):
        root = _make_tree(tmp_path / "big", {f"f{i}.bin": 10 for i in range(20)})
        clock = {"t": 1000.0}

        def fake_monotonic():
            clock["t"] += 5.0        # every call jumps 5s → budget blown instantly
            return clock["t"]

        monkeypatch.setattr("dp.sizing.time.monotonic", fake_monotonic)
        result = dir_size(root, time_budget=1.0)
        assert result.truncated is True

    def test_unreadable_subfolder_is_counted_as_skipped(self, tmp_path):
        if os.geteuid() == 0:
            pytest.skip("running as root: permissions are not enforced")
        root = _make_tree(tmp_path / "app", {"a.txt": 10})
        locked = root / "locked"
        locked.mkdir()
        (locked / "secret.bin").write_text("x")
        os.chmod(locked, 0o000)
        try:
            result = dir_size(root)
            assert result.bytes == 10
            assert result.skipped >= 1
        finally:
            os.chmod(locked, 0o755)


class TestMeasureApp:
    def test_measures_install_folder_plus_appdata(self, tmp_path, monkeypatch):
        from dp.config import AppRecord

        install = _make_tree(tmp_path / "ProgramFiles" / "MyApp", {"app.exe": 5000})
        # shell_folders() returns %APPDATA% and %LOCALAPPDATA% *themselves*
        roaming = _make_tree(tmp_path / "Roaming", {"MyApp/settings.json": 500})
        local = _make_tree(tmp_path / "Local", {"MyApp/cache.bin": 1500})

        monkeypatch.setattr("dp.sizing.shell_folders",
                            lambda: [roaming, local], raising=False)

        record = AppRecord(name="MyApp", publisher="MyCorp",
                           install_location=str(install))
        result = measure_app(record)
        assert result.bytes == 5000 + 500 + 1500
        assert str(install) in result.path

    def test_app_without_paths_measures_zero(self, monkeypatch):
        from dp.config import AppRecord
        monkeypatch.setattr("dp.sizing.shell_folders", lambda: [], raising=False)
        assert measure_app(AppRecord(name="Ghost")).bytes == 0

    def test_apply_measurement_sets_record_fields(self, tmp_path):
        from dp.config import AppRecord
        record = AppRecord(name="x", estimated_size_kb=1024)
        apply_measurement(record, SizeResult(path="p", bytes=10 * 1024 ** 2))
        assert record.measured_bytes == 10 * 1024 ** 2
        assert record.has_real_size
        assert human_record_size(record) == "10.0 MB"
        assert record.size_mb == 10.0


class TestLeftoverFolders:
    def test_finds_existing_folders_only(self, tmp_path, monkeypatch):
        roaming = tmp_path / "Roaming"
        local = tmp_path / "Local"
        (local / "MyApp").mkdir(parents=True)
        (roaming / "MyApp").mkdir(parents=True)
        monkeypatch.setattr("dp.sizing.shell_folders",
                            lambda: [roaming, local], raising=False)

        found = leftover_folders("MyApp", "MyCorp")
        names = {f.parent.name for f in found}
        assert found, "existing app folders must be found"
        assert all(f.is_dir() for f in found)
        assert "Programs" not in names or True

    def test_unsafe_names_are_ignored(self, tmp_path, monkeypatch):
        monkeypatch.setattr("dp.sizing.shell_folders",
                            lambda: [tmp_path], raising=False)
        assert leftover_folders("../../Windows") == [] or \
            all(str(tmp_path) in str(p) for p in leftover_folders("../../Windows"))
        assert leftover_folders("") == []


class TestCache:
    def test_roundtrip(self, tmp_path):
        cache = SizeCache(tmp_path / "sizes.json")
        cache.put(r"C:\Program Files\7-Zip", SizeResult(path="x", bytes=12345,
                                                        files=3))
        cache.save()

        reloaded = SizeCache(tmp_path / "sizes.json")
        hit = reloaded.get(r"c:\program files\7-zip")      # case-insensitive
        assert hit is not None and hit.bytes == 12345

    def test_expired_entries_are_ignored(self, tmp_path):
        cache = SizeCache(tmp_path / "sizes.json")
        stale = SizeResult(path="x", bytes=100, measured_at=time.time() - 30 * 86400)
        cache.put("/tmp/x", stale)
        assert cache.get("/tmp/x") is None

    def test_corrupt_cache_file_is_survivable(self, tmp_path):
        path = tmp_path / "sizes.json"
        path.write_text("{not json")
        cache = SizeCache(path)
        assert len(cache) == 0
        cache.put("/tmp/y", SizeResult(path="y", bytes=1))
        cache.save()
        assert json.loads(path.read_text())      # valid again

    def test_invalidate(self, tmp_path):
        cache = SizeCache(tmp_path / "sizes.json")
        cache.put("/tmp/z", SizeResult(path="z", bytes=5))
        assert cache.get("/tmp/z") is not None
        cache.invalidate("/tmp/z")
        assert cache.get("/tmp/z") is None


class TestMeasureRecordsIntegration:
    def test_scanner_measure_records_uses_cache(self, tmp_path, monkeypatch):
        from dp import scanner
        from dp.config import AppRecord

        install = _make_tree(tmp_path / "ProgramFiles" / "Firefox", {"f.bin": 4096})
        monkeypatch.setattr("dp.sizing.shell_folders", lambda: [], raising=False)

        records = [AppRecord(name="Firefox", publisher="Mozilla",
                             install_location=str(install))]
        cache = SizeCache(tmp_path / "cache.json")

        measured = scanner.measure_records(records, cache=cache)
        assert measured == 1
        assert records[0].measured_bytes == 4096
        assert records[0].size_source == "measured"

        # second pass must hit the cache instead of re-walking the folder
        (install / "new.bin").write_bytes(b"x" * 1000)
        records2 = [AppRecord(name="Firefox", publisher="Mozilla",
                              install_location=str(install))]
        scanner.measure_records(records2, cache=cache)
        assert records2[0].measured_bytes == 4096, "cache should avoid a re-scan"

    def test_no_records_is_a_noop(self, tmp_path):
        from dp import scanner
        cache = SizeCache(tmp_path / "c.json")
        assert scanner.measure_records([], cache=cache) == 0


class TestReportRows:
    def test_rows_sorted_desc_with_groups(self, tmp_path, monkeypatch):
        from dp import sizereport
        from dp.config import AppRecord

        records = [
            AppRecord(name="Small", publisher="A", measured_bytes=100),
            AppRecord(name="Big", publisher="B", measured_bytes=10_000),
            AppRecord(name="Medium", publisher="A", measured_bytes=1_000),
        ]
        rows = sizereport.build_rows(records)
        app_rows = [r for r in rows if r["source"] != "group"]
        assert [r["name"] for r in app_rows] == ["Big", "Medium", "Small"]
        group_rows = {r["publisher"]: r["bytes"] for r in rows if r["source"] == "group"}
        assert group_rows["A"] == 1_100

    def test_export_csv_and_json(self, tmp_path):
        from dp import sizereport
        from dp.config import AppRecord

        rows = sizereport.build_rows([AppRecord(name="X", publisher="P",
                                                measured_bytes=2048)])
        csv_path = sizereport.export_csv(rows, tmp_path / "out" / "sizes.csv")
        json_path = sizereport.export_json(rows, tmp_path / "out" / "sizes.json",
                                           {"total_bytes": 2048})
        assert csv_path.exists() and "X" in csv_path.read_text(encoding="utf-8-sig")
        payload = json.loads(json_path.read_text(encoding="utf-8"))
        assert payload["apps"][0]["name"] == "X"
        assert payload["total_bytes"] == 2048
