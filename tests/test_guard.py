"""
Guard tests — written against the real incident:

    "When I let Devil Purge (v1) uninstall VS Code, it deleted many important
     Windows components."

Every case below is a disaster the old code could reach. All of them must now
be blocked, at three separate layers (validate_target → assert_deletable →
executor).
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from dp.guard import (GuardRefusal, assert_deletable, check_delete_target,
                      check_registry_delete, check_service_delete,
                      check_temp_root, check_within, explain_refusal,
                      is_protected_path)

# ── Paths the old build could have destroyed ─────────────────────────
MUST_REFUSE = [
    r"C:\Windows",
    r"C:\Windows\System32",
    r"C:\Windows\System32\drivers",
    r"C:\Windows\Temp",
    r"C:\Windows\WinSxS",
    r"C:\Program Files",
    r"C:\Program Files (x86)",
    r"C:\ProgramData",
    r"C:\Users",
    r"C:\Users\me",
    r"C:\Users\me\Desktop",
    r"C:\Users\me\Documents",
    r"C:\Users\me\Downloads",
    r"C:\Users\me\AppData",
    r"C:\Users\me\AppData\Roaming",
    r"C:\Users\me\AppData\Local",
    r"C:\Users\me\AppData\Local\Temp",
    r"C:\Program Files\Microsoft",
    r"C:\Program Files\Common Files",
    r"C:\Program Files\NVIDIA Corporation",
    r"C:\ProgramData\Package Cache",
    r"C:\ProgramData\Microsoft",
    "C:\\", "C:", "D:\\",   # raw strings cannot end in a backslash
    r"..\Windows", r"C\Program Files7-Zip", r"",
]

# Real application folders that MUST still be deletable (no over-blocking).
MUST_ALLOW = [
    r"C:\Program Files\Microsoft VS Code",
    r"C:\Users\me\AppData\Local\Programs\Microsoft VS Code",
    r"C:\Program Files\7-Zip",
    r"C:\Program Files\Mozilla Firefox",
    r"C:\Program Files (x86)\Steam",
    r"C:\ProgramData\SomeVendor\SomeApp",
    r"C:\Users\me\AppData\Local\Discord",
    r"D:\Games\Steam",
]


class TestDeleteTargetGuard:
    @pytest.mark.parametrize("path", MUST_REFUSE)
    def test_refuses_dangerous_paths(self, path):
        verdict = check_delete_target(path)
        assert not verdict.allowed, f"{path} should be refused"
        assert verdict.reason, "a refusal must always explain itself"

    @pytest.mark.parametrize("path", MUST_ALLOW)
    def test_allows_real_app_folders(self, path):
        verdict = check_delete_target(path)
        assert verdict.allowed, f"{path} should be allowed ({verdict.reason})"

    def test_explain_refusal_is_human_readable(self):
        message = explain_refusal(r"C:\Windows\System32")
        assert "windows" in message.lower() or "protected" in message.lower()

    def test_assert_deletable_raises(self):
        with pytest.raises(GuardRefusal):
            assert_deletable(r"C:\Windows\System32")
        assert assert_deletable(r"C:\Program Files\7-Zip")


class TestWithinGuard:
    def test_child_inside_root_is_allowed(self):
        assert check_within(r"C:\Program Files", r"C:\Program Files\7-Zip").allowed

    def test_equal_paths_are_refused(self):
        assert not check_within(r"C:\Program Files", r"C:\Program Files").allowed

    def test_escape_is_refused(self):
        assert not check_within(r"C:\Program Files\Vendor",
                                r"C:\Program Files\Other").allowed
        assert not check_within(r"C:\Program Files\Vendor",
                                r"C:\Windows\System32").allowed


class TestRegistryGuard:
    @pytest.mark.parametrize("hive,path", [
        (r"HKLM", r"SYSTEM\CurrentControlSet\Services\Tcpip"),
        (r"HKLM", r"SOFTWARE\Microsoft\Windows NT\CurrentVersion"),
        (r"HKLM", r"SOFTWARE\Classes\exefile\shell\open"),
        (r"HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run"),
        (r"HKLM", r"SOFTWARE\Policies\Microsoft\Windows"),
        (r"HKLM", r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (r"HKLM", r"SOFTWARE\Microsoft\Windows Defender"),
    ])
    def test_refuses_system_branches(self, hive, path):
        assert not check_registry_delete(hive, path).allowed

    def test_allows_a_real_app_uninstall_key(self):
        verdict = check_registry_delete(
            "HKLM",
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Microsoft VS Code")
        assert verdict.allowed, verdict.reason

    def test_allows_wow6432node_app_key(self):
        verdict = check_registry_delete(
            "HKLM",
            r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\7-Zip")
        assert verdict.allowed

    def test_refuses_os_stack_entries_by_display_name(self):
        verdict = check_registry_delete(
            "HKLM",
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\{ABC}",
            display_name="Microsoft Visual C++ 2015-2022 Redistributable (x64)")
        assert not verdict.allowed

    def test_rejects_unknown_hive(self):
        assert not check_registry_delete("HKCR", r"SOFTWARE\x").allowed


class TestServiceGuard:
    @pytest.mark.parametrize("name", [
        "WinDefend", "wuauserv", "RpcSs", "Schedule", "EventLog", "Dnscache",
        "AudioSrv", "Winmgmt", "TrustedInstaller", "msiserver", "BFE",
    ])
    def test_refuses_windows_services(self, name):
        assert not check_service_delete(name).allowed

    @pytest.mark.parametrize("name", ["DiscordUpdate", "MozillaMaintenance",
                                      "SteamClientService", "VLCUpdater"])
    def test_allows_third_party_services(self, name):
        assert check_service_delete(name).allowed

    def test_refuses_empty(self):
        assert not check_service_delete("").allowed


class TestTempRootGuard:
    def test_real_temp_roots_pass(self):
        assert check_temp_root("/tmp").allowed
        assert check_temp_root(r"C:\Users\me\AppData\Local\Temp").allowed

    def test_app_folder_is_refused(self):
        """The exact v1 failure mode: TEMP unset → gettempdir() → CWD."""
        assert not check_temp_root(os.getcwd()).allowed
        assert not check_temp_root(r"C:\Program Files\Microsoft VS Code").allowed

    def test_user_profile_is_refused(self):
        assert not check_temp_root(str(Path.home())).allowed

    def test_windows_dir_is_refused(self):
        assert not check_temp_root(r"C:\Windows").allowed


class TestVSCodeIncidentReplay:
    """
    The v1 code did: Path(appdata) / display_name / rmtree(..., ignore_errors)
    with display_name = "Microsoft VS Code". Replay every step and prove the new
    stack cannot delete anything outside the app's own folder.
    """

    def test_folder_derived_from_display_name_is_blocked(self):
        # v1 built "C:\Program Files\Microsoft VS Code" AND, worse, tried to
        # rmtree the parent when the name contained path separators.
        for candidate in (r"C:\Program Files\Microsoft VS Code\..",
                          r"C:\Program Files\Microsoft VS Code\..\..",
                          r"C:\Program Files\Microsoft VS Code\\..\\Windows"):
            assert is_protected_path(candidate) or \
                not check_delete_target(candidate).allowed

    def test_empty_env_var_does_not_become_cwd(self, monkeypatch):
        """
        v1: Path(os.environ.get("APPDATA", "")) == Path("") == the CWD, so a
        "clean app data" pass could delete the folder the program ran from.
        The roots must always be absolute, real folders.
        """
        monkeypatch.setenv("APPDATA", "")
        monkeypatch.setenv("LOCALAPPDATA", "")
        from dp import winapi

        folders = winapi.user_shell_folders()
        assert len(folders) == 2
        for folder in folders:
            assert str(folder) not in ("", "."), "empty env var must not mean CWD"
            assert folder.is_absolute(), f"{folder} must be absolute"
        assert Path("") not in folders

    def test_planner_never_proposes_the_working_directory(self, monkeypatch, tmp_path):
        """Even with a broken environment the planner must not target the CWD."""
        from dp import planner, winapi
        from dp.scanner import scan

        monkeypatch.setattr(winapi, "windows_path", lambda name: None, raising=False)
        monkeypatch.setattr(winapi, "user_shell_folders",
                            lambda: [Path(".")], raising=False)
        monkeypatch.setattr(winapi, "find_startup_entries",
                            lambda *a, **k: [], raising=False)
        monkeypatch.setattr(winapi, "processes_under", lambda *a, **k: [], raising=False)

        app = scan(demo=True)[0]
        folders, _notes = planner.discover_folders(app)
        cwd = Path(os.getcwd()).resolve()
        for folder in folders:
            assert folder.resolve() != cwd
            assert cwd not in folder.resolve().parents or folder.resolve().parent != cwd

    def test_executor_blocks_windows_path_even_if_planner_is_wrong(self, tmp_path,
                                                                  monkeypatch):
        """Defence in depth: the executor itself must refuse, not just the planner."""
        from dp.config import CleanOptions
        from dp.executor import ActionResult, Executor, ExecutionReport
        from dp.planner import PlannedAction
        from dp.scanner import scan

        messages = []
        executor = Executor(emit=lambda msg, tag="info": messages.append(msg))

        victim_dir = tmp_path / "Windows" / "System32"
        victim_dir.mkdir(parents=True)
        (victim_dir / "kernel32.dll").write_text("do not delete me")

        action = PlannedAction(kind="delete_folder", title="malicious plan",
                               payload={"folders": [str(victim_dir),
                                                    r"C:\Windows\System32"]})
        report = ExecutionReport(app=scan(demo=True)[0])
        result = report.add(ActionResult(action))

        monkeypatch.setattr("dp.safety._usable_roots", lambda: [tmp_path])
        executor._do_delete_folder(
            action, result,
            type("P", (), {"options": CleanOptions()})(), report)

        assert victim_dir.exists(), "the executor must refuse a system path"
        assert (victim_dir / "kernel32.dll").exists()
        assert result.status in ("failed", "partial")
        assert any("BLOCKED" in m or "Refused" in m for m in messages)

    def test_temp_clean_would_not_touch_a_code_install(self, tmp_path):
        """"Clear temp" must not reach into an install folder."""
        from dp.executor import clean_temp_sandbox

        install = tmp_path / "Programs" / "Microsoft VS Code"
        install.mkdir(parents=True)
        (install / "Code.exe").write_text("x")

        emitted = []
        removed, freed = clean_temp_sandbox(
            temp_root=install, emit=lambda m, t="info": emitted.append(m))

        assert (removed, freed) == (0, 0.0)
        assert (install / "Code.exe").exists()
        assert any("refused" in m.lower() for m in emitted)


class TestGuardRegressionText:
    """The guard must stay strict, but not absurd (regression from clean-mode)."""

    @pytest.mark.parametrize("path", [
        r"C:\Users\me\AppData\Local\Google\Chrome\User Data\Default\Cache",
        r"C:\Users\me\AppData\Local\Microsoft\Edge\User Data\Default\Code Cache",
    ])
    def test_chromium_cache_paths_are_deletable(self, path):
        verdict = check_delete_target(path)
        assert verdict.allowed, verdict.reason

    @pytest.mark.parametrize("path", [
        r"C:\Users\me\AppData\Local\Google\Chrome\User Data\Default",
        r"C:\Users\me\AppData\Local\Google\Chrome\User Data",
        r"C:\Users\me\AppData\Local\Google",
    ])
    def test_profile_containers_are_still_protected(self, path):
        assert not check_delete_target(path).allowed
