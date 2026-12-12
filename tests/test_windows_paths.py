"""
Windows code-path tests without Windows.

We install a fake ``winreg`` module and flip ``winapi.IS_WINDOWS`` so the *real*
registry-reading and deletion code runs against an in-memory hive. This is the
closest we can get to "will it work on my PC?" from a Linux sandbox.
"""
from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from dp import winapi


# ──────────────────────────────────────────────────────────────────
#  Fake winreg
# ──────────────────────────────────────────────────────────────────
class FakeKey:
    def __init__(self, data: dict, path: str):
        self.data = data
        self.path = path

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeWinReg(SimpleNamespace):
    HKEY_LOCAL_MACHINE = 0x80000002
    HKEY_CURRENT_USER = 0x80000001
    KEY_READ = 0x20019
    KEY_SET_VALUE = 0x0002
    KEY_WOW64_64KEY = 0x0100
    KEY_WOW64_32KEY = 0x0200

    def __init__(self, tree: dict[tuple[int, str], dict[str, dict]]):
        super().__init__()
        self._tree = tree                     # (hive, path) -> {subkey: {value: data}}
        self.deleted: list[tuple[int, str]] = []
        self.deleted_values: list[tuple[int, str, str]] = []

    def OpenKey(self, parent, path, reserved=0, access=0):
        """Mirrors winreg: opens full paths, including nested "A\\B\\C" paths."""
        path = str(path)
        if isinstance(parent, FakeKey):
            key, base = parent, parent.path
        else:
            key, base = None, ""

        if key is not None:
            # multi-level walk (e.g. "...\\Uninstall\\7-Zip")
            head, *rest = path.split("\\")
            if head not in key.data or not isinstance(key.data[head], dict):
                raise FileNotFoundError(f"subkey not found: {base}\\{path}")
            node = key.data[head]
            for part in rest:
                if part not in node or not isinstance(node[part], dict):
                    raise FileNotFoundError(f"subkey not found: {base}\\{path}")
                node = node[part]
            return FakeKey(node, f"{base}\\{path}")

        for (hive, tree_path), data in self._tree.items():
            if hive != parent:
                continue
            if path == tree_path:
                return FakeKey(data, tree_path)
            if path.startswith(tree_path + "\\"):
                node = data
                for part in path[len(tree_path) + 1:].split("\\"):
                    if part not in node or not isinstance(node[part], dict):
                        break
                    node = node[part]
                else:
                    return FakeKey(node, path)
        raise FileNotFoundError(f"reg path not found: {parent} {path}")

    def QueryInfoKey(self, key):
        subkeys = len(key.data)
        values = sum(len(v) for v in key.data.values())
        return subkeys, values, 0

    def EnumKey(self, key, index):
        names = list(key.data)
        if index >= len(names):
            raise OSError("no more data")
        return names[index]

    def EnumValue(self, key, index):
        # only used for the root-level value lists in this fake
        pairs = list(key.data.items())
        if index >= len(pairs):
            raise OSError("no more data")
        name, value = pairs[index]
        return name, value, 1

    def QueryValueEx(self, key, name):
        if name not in key.data:
            raise FileNotFoundError(name)
        return key.data[name], 1

    def DeleteValue(self, key, name):
        if name not in key.data:
            raise FileNotFoundError(name)
        del key.data[name]
        self.deleted_values.append((key.path, name))

    def DeleteKey(self, hive, path):
        self.deleted.append((hive, path))

    def DeleteKeyEx(self, hive, path, flag=0):
        self.deleted.append((hive, path))


UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
UNINSTALL32 = r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"
RUN = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Run"


def _realistic_tree() -> dict:
    hklm = FakeWinReg.HKEY_LOCAL_MACHINE
    hkcu = FakeWinReg.HKEY_CURRENT_USER
    return {
        (hklm, UNINSTALL): {
            "7-Zip": {
                "DisplayName": "7-Zip",
                "DisplayVersion": "24.08",
                "Publisher": "Igor Pavlov",
                "InstallLocation": r"C:\Program Files\7-Zip",
                "UninstallString": r'"C:\Program Files\7-Zip\Uninstall.exe"',
                "EstimatedSize": 5120,
            },
            "NVIDIA": {
                "DisplayName": "NVIDIA Graphics Driver 560.94",
                "Publisher": "NVIDIA Corporation",
                "UninstallString": r'"C:\NVIDIA\setup.exe" -u',
            },
            "Hidden": {"DisplayName": "System Helper"},
            "NoName": {"DisplayVersion": "1.0"},          # must be skipped
        },
        (hklm, UNINSTALL32): {},
        (hkcu, UNINSTALL): {
            "Firefox": {
                "DisplayName": "Firefox",
                "DisplayVersion": "128.0",
                "Publisher": "Mozilla",
                "InstallLocation": r"C:\Program Files\Mozilla Firefox",
                "UninstallString": r'"C:\Program Files\Mozilla Firefox\uninstall\helper.exe"',
            },
        },
        (hkcu, RUN): {
            "OneDrive": r'"C:\Users\me\AppData\Local\Microsoft\OneDrive\OneDrive.exe" /background',
            "Firefox": r'"C:\Program Files\Mozilla Firefox\firefox.exe"',
        },
    }


@pytest.fixture
def fake_windows(monkeypatch):
    fake = FakeWinReg(_realistic_tree())
    monkeypatch.setattr(winapi, "IS_WINDOWS", True, raising=False)
    monkeypatch.setattr(winapi, "winreg", fake, raising=False)
    monkeypatch.setattr(winapi, "run_cmd",
                        lambda *a, **k: (0, "", ""), raising=False)
    return fake


# ──────────────────────────────────────────────────────────────────
#  Inventory
# ──────────────────────────────────────────────────────────────────
class TestRegistryInventory:
    def test_reads_realistic_hive(self, fake_windows):
        apps = winapi.list_installed_apps()
        names = {a["name"] for a in apps}
        assert {"7-Zip", "Firefox", "NVIDIA Graphics Driver 560.94",
                "System Helper"} == names
        assert "NoName" not in str(apps), "entries without DisplayName are skipped"

    def test_carries_metadata_needed_for_safe_delete(self, fake_windows):
        apps = {a["name"]: a for a in winapi.list_installed_apps()}
        seven = apps["7-Zip"]
        assert seven["install_location"] == r"C:\Program Files\7-Zip"
        assert seven["key_path"] == f"{UNINSTALL}\\7-Zip"
        assert seven["estimated_size_kb"] == 5120
        assert seven["hive"] == winapi.winreg.HKEY_LOCAL_MACHINE
        assert seven["source"] == "registry"

    def test_hkcu_entries_are_included(self, fake_windows):
        apps = {a["name"]: a for a in winapi.list_installed_apps()}
        assert apps["Firefox"]["hive"] == winapi.winreg.HKEY_CURRENT_USER

    def test_missing_branch_does_not_crash(self, fake_windows):
        # 32-bit branch exists but is empty; a *missing* one must also be fine
        del fake_windows._tree[(winapi.winreg.HKEY_CURRENT_USER, UNINSTALL)]
        apps = winapi.list_installed_apps()          # must not raise
        assert any(a["name"] == "7-Zip" for a in apps)

    def test_empty_windows_returns_empty_list(self, monkeypatch):
        monkeypatch.setattr(winapi, "IS_WINDOWS", False, raising=False)
        assert winapi.list_installed_apps() == []


class TestRegistryKeyExists:
    def test_detects_present_key(self, fake_windows):
        entry = {"hive": winapi.winreg.HKEY_LOCAL_MACHINE,
                 "key_path": f"{UNINSTALL}\\7-Zip", "view": 0x0100}
        assert winapi.registry_key_exists(entry) is True

    def test_detects_absent_key(self, fake_windows):
        entry = {"hive": winapi.winreg.HKEY_LOCAL_MACHINE,
                 "key_path": f"{UNINSTALL}\\DoesNotExist", "view": 0x0100}
        assert winapi.registry_key_exists(entry) is False


class TestStartupEntries:
    def test_finds_run_values_for_the_app(self, fake_windows):
        hits = winapi.find_startup_entries("Firefox")
        assert len(hits) == 1
        assert hits[0]["value"] == "Firefox"
        assert hits[0]["hive_name"] == "HKCU"

    def test_ignores_unrelated_entries(self, fake_windows):
        hits = winapi.find_startup_entries("Firefox")
        assert all("OneDrive" not in h["value"] for h in hits)

    def test_matches_by_install_folder(self, fake_windows):
        hits = winapi.find_startup_entries("Totally different name",
                                          r"C:\Program Files\Mozilla Firefox")
        assert [h["value"] for h in hits] == ["Firefox"]

    def test_delete_value_calls_through(self, fake_windows):
        ok, msg = winapi.delete_registry_value(
            winapi.winreg.HKEY_CURRENT_USER, RUN, "Firefox")
        assert ok, msg
        assert (RUN, "Firefox") in fake_windows.deleted_values


class TestRegistryDelete:
    def test_reg_delete_success_is_trusted(self, fake_windows, monkeypatch):
        monkeypatch.setattr(winapi, "run_cmd", lambda *a, **k: (0, "", ""))
        ok, msg = winapi.delete_registry_key("HKLM", f"{UNINSTALL}\\7-Zip")
        assert ok and "deleted" in msg

    def test_missing_key_counts_as_success(self, fake_windows, monkeypatch):
        monkeypatch.setattr(winapi, "run_cmd",
                            lambda *a, **k: (1, "", "ERROR: Unable to find specified registry key"))
        ok, msg = winapi.delete_registry_key("HKLM", "SOFTWARE\\Nope")
        assert ok, "already-absent keys must not be reported as failures"

    def test_access_denied_is_a_real_failure(self, fake_windows, monkeypatch):
        monkeypatch.setattr(winapi, "run_cmd",
                            lambda *a, **k: (1, "", "ERROR: Access is denied."))
        ok, msg = winapi.delete_registry_key("HKLM", "SOFTWARE\\Locked")
        assert not ok and "denied" in msg.lower()


# ──────────────────────────────────────────────────────────────────
#  winget integration
# ──────────────────────────────────────────────────────────────────
class TestWinget:
    def test_force_is_placed_before_agreements(self):
        argv = winapi.build_winget_uninstall_argv("Mozilla.Firefox", force=True)
        assert argv[:6] == ["winget", "uninstall", "--id", "Mozilla.Firefox",
                            "--exact", "--force"]
        assert "--accept-package-agreements" in argv
        assert argv.index("--force") < argv.index("--accept-source-agreements")

    def test_no_force_by_default(self):
        argv = winapi.build_winget_uninstall_argv("X.Y")
        assert "--force" not in argv

    def test_still_installed_detection(self, monkeypatch):
        monkeypatch.setattr(winapi, "IS_WINDOWS", True, raising=False)
        monkeypatch.setattr(winapi, "run_cmd",
                            lambda *a, **k: (0, "Name  Id\nFirefox  Mozilla.Firefox", ""))
        assert winapi.winget_still_installed("Mozilla.Firefox") is True
        monkeypatch.setattr(winapi, "run_cmd", lambda *a, **k: (0, "No installed package", ""))
        assert winapi.winget_still_installed("Mozilla.Firefox") is False

    def test_missing_winget_does_not_raise(self, monkeypatch):
        monkeypatch.setattr(winapi, "IS_WINDOWS", True, raising=False)
        monkeypatch.setattr(winapi, "run_cmd", lambda *a, **k: (127, "", "not found"))
        assert winapi.winget_available() is False
        assert winapi.winget_list_ids() == {}
        assert winapi.winget_still_installed("x") is False


class TestRunCmd:
    def test_timeout_is_reported_not_raised(self, monkeypatch):
        import subprocess
        def boom(*a, **k):
            raise subprocess.TimeoutExpired(cmd="x", timeout=1)
        monkeypatch.setattr(subprocess, "run", boom)
        code, out, err = winapi.run_cmd(["winget", "list"])
        assert code == 124 and "timed out" in err

    def test_missing_program_is_reported(self, monkeypatch):
        import subprocess
        def boom(*a, **k):
            raise FileNotFoundError
        monkeypatch.setattr(subprocess, "run", boom)
        code, _out, err = winapi.run_cmd(["nope"])
        assert code == 127 and "not found" in err

    def test_kwargs_are_platform_safe(self):
        kwargs = winapi._subprocess_kwargs()
        if not winapi.IS_WINDOWS:
            assert kwargs == {}, "STARTUPINFO must not be used off-Windows"


# ──────────────────────────────────────────────────────────────────
#  Path helpers that previously broke on real Windows
# ──────────────────────────────────────────────────────────────────
class TestProgramFilesResolution:
    def test_x86_folder_is_resolved_from_w6432(self, monkeypatch):
        monkeypatch.setenv("ProgramW6432", r"C:\Program Files")
        resolved = winapi.windows_path("PROGRAMFILES(X86)")
        assert resolved is not None
        assert "Program Files (x86)" in str(resolved)

    def test_falls_back_when_env_is_missing(self, monkeypatch):
        for var in ("ProgramW6432", "PROGRAMFILES", "ProgramFiles"):
            monkeypatch.delenv(var, raising=False)
        resolved = winapi.windows_path("PROGRAMFILES")
        assert resolved is not None
        assert "Program Files" in str(resolved)

    def test_unknown_name_returns_none(self):
        assert winapi.windows_path("NOT_A_FOLDER") is None

    def test_user_shell_folders_always_two_entries(self, monkeypatch):
        monkeypatch.delenv("APPDATA", raising=False)
        monkeypatch.delenv("LOCALAPPDATA", raising=False)
        folders = winapi.user_shell_folders()
        assert len(folders) == 2
        assert all(isinstance(f, Path) for f in folders)


# ──────────────────────────────────────────────────────────────────
#  Extra process/output parsing
# ──────────────────────────────────────────────────────────────────
class TestOutputParsing:
    def test_first_meaningful_line_skips_headers(self):
        text = "Name    Id\n----    --\nFirefox Mozilla.Firefox\n"
        assert winapi.first_meaningful_line(text) == "Firefox Mozilla.Firefox"

    def test_empty_output_gives_empty_string(self):
        assert winapi.first_meaningful_line("") == ""

    def test_processes_under_requires_existing_folder(self, tmp_path):
        # On Linux this must simply return [] without raising.
        assert winapi.processes_under(str(tmp_path)) == []
        assert winapi.processes_under("") == []


# ──────────────────────────────────────────────────────────────────
#  Console-less launch (the "no terminal window" requirement)
# ──────────────────────────────────────────────────────────────────
class TestNoConsoleLaunch:
    def test_pythonw_preferred_over_python(self, monkeypatch, tmp_path):
        fake_dir = tmp_path / "Python312"
        fake_dir.mkdir()
        python_exe = fake_dir / "python.exe"
        pythonw_exe = fake_dir / "pythonw.exe"
        for exe in (python_exe, pythonw_exe):
            exe.write_text("")
        monkeypatch.setattr(winapi.sys, "executable", str(python_exe))
        assert winapi.pythonw_executable().endswith("pythonw.exe")

    def test_pythonw_kept_if_already_running(self, monkeypatch, tmp_path):
        pythonw_exe = tmp_path / "pythonw.exe"
        pythonw_exe.write_text("")
        monkeypatch.setattr(winapi.sys, "executable", str(pythonw_exe))
        assert winapi.pythonw_executable().endswith("pythonw.exe")

    def test_falls_back_when_pythonw_missing(self, monkeypatch, tmp_path):
        python_exe = tmp_path / "python.exe"
        python_exe.write_text("")
        monkeypatch.setattr(winapi.sys, "executable", str(python_exe))
        # must not raise, and must point at something that exists
        assert winapi.pythonw_executable() == str(python_exe)

    def test_elevated_child_uses_pythonw_and_absolute_path(self, monkeypatch, tmp_path):
        captured = {}

        def fake_run_elevated(exe, params, cwd=None):
            captured.update(exe=exe, params=params, cwd=cwd)
            return 33                     # > 32 == success

        pythonw_exe = tmp_path / "pythonw.exe"
        pythonw_exe.write_text("")
        script = tmp_path / "devil_purge.py"
        script.write_text("# stub")

        monkeypatch.setattr(winapi, "IS_WINDOWS", True, raising=False)
        monkeypatch.setattr(winapi, "run_elevated", fake_run_elevated, raising=False)
        monkeypatch.setattr(winapi, "pythonw_executable", lambda: str(pythonw_exe))
        monkeypatch.setattr(winapi.sys, "frozen", False, raising=False)
        monkeypatch.setattr(winapi.sys, "argv", [str(script), "--demo"])
        monkeypatch.setattr(winapi, "_is_frozen", lambda: False)

        ok, message = winapi.relaunch_self_elevated()
        assert ok, message
        assert captured["exe"].endswith("pythonw.exe"), "child must not own a console"
        assert str(script) in captured["params"]
        assert captured["cwd"] == str(tmp_path), "working directory must be explicit"

    def test_declined_uac_is_reported_not_raised(self, monkeypatch):
        monkeypatch.setattr(winapi, "IS_WINDOWS", True, raising=False)
        monkeypatch.setattr(winapi, "_is_frozen", lambda: False)
        monkeypatch.setattr(winapi, "run_elevated", lambda *a, **k: 5, raising=False)
        ok, message = winapi.relaunch_self_elevated()
        assert not ok and "declined" in message.lower()
