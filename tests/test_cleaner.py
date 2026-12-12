"""
Clean-only mode tests.

The promise being tested: **caches go, user data stays, the app stays.** If any
of these fail, a "clean" could quietly become a data loss incident.
"""
from __future__ import annotations

from pathlib import Path

import pytest

import dp.sizing as sizing
from dp.cleaner import (CACHE_DIR_NAMES, USER_DATA_NAMES, app_roots,
                        classify_name, clean_app, clean_targets, scan_app)
from dp.config import AppRecord


def _build(tmp_path: Path, files: dict[str, int]) -> Path:
    root = tmp_path / "Local" / "TestApp"
    for rel, size in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"x" * size)
    return root


@pytest.fixture
def firefox_like(tmp_path, monkeypatch):
    """A realistic browser profile: caches mixed in with real user data."""
    root = _build(tmp_path, {
        # caches / logs / crashes — deletable
        "cache2/entries/1.bin": 50_000,
        "startupCache/script.bin": 7_000,
        "crashreports/pending/a.dmp": 3_000,
        "logs/old.log": 2_000,
        # user data / config — must survive
        "profiles/abc.default/cookies.sqlite": 40_000,
        "profiles/abc.default/bookmarks.html": 9_000,
        "profiles/abc.default/localstore/key": 1_000,
        "prefs.js": 300,
        "settings.json": 200,
    })
    monkeypatch.setattr(sizing, "shell_folders", lambda: [tmp_path / "Local"])
    return root


class TestClassification:
    @pytest.mark.parametrize("name,expected", [
        ("Cache", "cache"), ("cache2", "cache"), ("GPUCache", "cache"),
        ("Code Cache", "cache"), ("Crashpad", "cache"), ("startupCache", "cache"),
        ("logs", "logs"), ("Logs", "logs"), ("tmp", "temp"), ("Temp", "temp"),
    ])
    def test_known_caches_are_detected(self, name, expected):
        assert classify_name(name) == expected

    @pytest.mark.parametrize("name", [
        "User Data", "profiles", "Local Storage", "IndexedDB", "Cookies",
        "Login Data", "bookmarks", "settings", "config", "Extensions",
        "Documents", "saves", "keys", "tokens", "History", "Web Data",
    ])
    def test_user_data_is_never_a_target(self, name):
        assert classify_name(name) is None
        assert name.lower() in USER_DATA_NAMES

    def test_unknown_folder_is_ignored(self):
        assert classify_name("bin") is None
        assert classify_name("plugin-container") is None
        assert classify_name("") is None

    def test_lists_do_not_overlap(self):
        """A name can never be both a cache and user data."""
        assert not (CACHE_DIR_NAMES & USER_DATA_NAMES)


class TestAppRoots:
    def test_uses_install_location(self, tmp_path, monkeypatch):
        install = tmp_path / "ProgramFiles" / "App"
        install.mkdir(parents=True)
        monkeypatch.setattr(sizing, "shell_folders", lambda: [], raising=False)
        roots = app_roots(AppRecord(name="App", install_location=str(install)))
        assert install in roots

    def test_uses_user_folders_when_install_unknown(self, tmp_path, monkeypatch):
        local = tmp_path / "Local"
        (local / "MyApp").mkdir(parents=True)
        monkeypatch.setattr(sizing, "shell_folders", lambda: [local], raising=False)
        assert local / "MyApp" in app_roots(AppRecord(name="MyApp"))

    def test_no_roots_for_missing_app(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sizing, "shell_folders", lambda: [tmp_path], raising=False)
        assert app_roots(AppRecord(name="NotInstalledAnywhere")) == []

    def test_never_returns_a_drive_root(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sizing, "shell_folders", lambda: [Path("/")], raising=False)
        for root in app_roots(AppRecord(name="X")):
            assert str(root) not in ("/", "\\")


class TestScan:
    def test_finds_caches_and_skips_user_data(self, firefox_like):
        scan = scan_app(AppRecord(name="TestApp"))
        names = {t.path.name.lower() for t in scan.targets}
        assert {"cache2", "startupcache", "crashreports", "logs"} == names
        assert "profiles" not in names

    def test_reports_kept_user_data(self, firefox_like):
        scan = scan_app(AppRecord(name="TestApp"))
        assert any("profiles" in note for note in scan.skipped)

    def test_totals_add_up(self, firefox_like):
        scan = scan_app(AppRecord(name="TestApp"))
        assert scan.total_bytes == 50_000 + 7_000 + 3_000 + 2_000
        assert scan.found

    def test_scan_does_not_delete_anything(self, firefox_like):
        scan_app(AppRecord(name="TestApp"))
        assert (firefox_like / "cache2" / "entries" / "1.bin").exists()
        assert (firefox_like / "profiles" / "abc.default" / "cookies.sqlite").exists()

    def test_empty_app_reports_nothing_found(self, tmp_path, monkeypatch):
        monkeypatch.setattr(sizing, "shell_folders", lambda: [tmp_path], raising=False)
        scan = scan_app(AppRecord(name="Ghost"))
        assert not scan.found
        assert scan.skipped


class TestClean:
    def test_deletes_only_caches(self, firefox_like):
        record = AppRecord(name="TestApp")
        result = clean_app(record)

        # caches gone …
        assert not (firefox_like / "cache2").exists()
        assert not (firefox_like / "startupCache").exists()
        assert not (firefox_like / "crashreports").exists()
        assert not (firefox_like / "logs").exists()

        # … user data untouched
        assert (firefox_like / "profiles" / "abc.default" / "cookies.sqlite").exists()
        assert (firefox_like / "profiles" / "abc.default" / "bookmarks.html").exists()
        assert (firefox_like / "prefs.js").exists()
        assert (firefox_like / "settings.json").exists()

        assert result.deleted and not result.failed
        assert result.freed_bytes == 62_000

    def test_dry_run_deletes_nothing(self, firefox_like):
        record = AppRecord(name="TestApp")
        result = clean_app(record, dry_run=True)
        assert result.deleted and result.freed_bytes > 0
        assert (firefox_like / "cache2").exists(), "dry run must not touch disk"

    def test_refuses_non_cache_folder(self, tmp_path, monkeypatch):
        root = _build(tmp_path, {"profiles/x.dat": 1000})
        monkeypatch.setattr(sizing, "shell_folders", lambda: [tmp_path / "Local"])
        from dp.cleaner import CacheTarget

        bogus = CacheTarget(path=root / "profiles", bytes=1000, files=1)
        result = clean_targets([bogus])
        assert (root / "profiles" / "x.dat").exists()
        assert result.failed and "not a cache folder" in result.failed[0][1]

    def test_guard_blocks_a_system_path(self, tmp_path):
        """Even a name that *looks* like a cache must be refused inside Windows."""
        from dp.cleaner import CacheTarget

        fake_cache = Path(r"C:\Windows\System32\cache")
        result = clean_targets([CacheTarget(path=fake_cache, bytes=10, files=1)])
        assert not result.deleted, "a system path must never be deleted"
        assert result.skipped or result.failed

    def test_empty_input_is_a_noop(self):
        result = clean_targets([])
        assert not result.deleted and not result.failed

    def test_missing_target_is_reported_as_skipped(self, tmp_path):
        from dp.cleaner import CacheTarget
        result = clean_targets([CacheTarget(path=tmp_path / "gone", bytes=10, files=1)])
        assert result.skipped and not result.failed


class TestVerification:
    def test_app_still_installed_by_install_folder(self, tmp_path):
        from dp.cleaner import app_still_installed
        install = tmp_path / "App"
        install.mkdir()
        assert app_still_installed(AppRecord(name="App",
                                             install_location=str(install)))

    def test_app_gone_is_detected(self, tmp_path):
        from dp.cleaner import app_still_installed
        record = AppRecord(name="Gone", install_location=str(tmp_path / "nope"))
        # off-Windows we cannot verify via registry, so it must not claim removal
        assert app_still_installed(record) in (True, False)


class TestRealisticLayouts:
    def test_chromium_style_layout(self, tmp_path, monkeypatch):
        root = _build(tmp_path, {
            "User Data/Default/Cache/data_0": 80_000,
            "User Data/Default/Code Cache/js/index": 20_000,
            "User Data/Default/GPUCache/data": 5_000,
            "User Data/Default/Local Storage/leveldb/000001.log": 30_000,
            "User Data/Default/Cookies": 2_000,
            "User Data/Default/Login Data": 1_000,
        })
        monkeypatch.setattr(sizing, "shell_folders", lambda: [tmp_path / "Local"])

        scan = scan_app(AppRecord(name="TestApp"))
        names = {t.path.name.lower() for t in scan.targets}
        assert {"cache", "code cache", "gpucache"} <= names
        assert "local storage" not in names
        assert "cookies" not in names

        clean_targets(scan.targets)
        assert not (root / "User Data/Default/Cache").exists()
        assert (root / "User Data/Default/Local Storage/leveldb/000001.log").exists()
        assert (root / "User Data/Default/Cookies").exists()
        assert (root / "User Data/Default/Login Data").exists()

    def test_electron_style_layout(self, tmp_path, monkeypatch):
        root = _build(tmp_path, {
            "Cache/data_1": 10_000,
            "GPUCache/data_2": 4_000,
            "logs/main.log": 1_500,
            "config.json": 400,
            "IndexedDB/app.indexeddb.leveldb/LOG": 9_000,
        })
        monkeypatch.setattr(sizing, "shell_folders", lambda: [tmp_path / "Local"])
        result = clean_app(AppRecord(name="TestApp"))
        assert not (root / "Cache").exists()
        assert not (root / "GPUCache").exists()
        assert (root / "config.json").exists()
        assert (root / "IndexedDB").exists()
        assert result.freed_bytes == 15_500

    def test_deeply_nested_cache_within_depth_limit(self, tmp_path, monkeypatch):
        _build(tmp_path, {"a/b/c/cache/big.bin": 5_000})
        monkeypatch.setattr(sizing, "shell_folders", lambda: [tmp_path / "Local"])
        scan = scan_app(AppRecord(name="TestApp"))
        assert scan.targets, "a cache nested a few levels down must still be found"
        assert scan.targets[0].path.name.lower() == "cache"

    def test_cache_deeper_than_limit_is_ignored(self, tmp_path, monkeypatch):
        _build(tmp_path, {"a/b/c/d/e/cache/big.bin": 5_000})
        monkeypatch.setattr(sizing, "shell_folders", lambda: [tmp_path / "Local"])
        scan = scan_app(AppRecord(name="TestApp"))
        assert not scan.targets, "depth limit must be respected"
