"""Inventory completeness and Microsoft Store handling.

Reported by the user: "VS Code / Brave / Store apps are not listed". The scan
was registry-only, so per-user installs (HKCU 32-bit) and MSIX packages were
invisible, and the machine looked emptier than it is.
"""
from __future__ import annotations

import json
import subprocess
import os
import sys

import pytest
from pathlib import Path



from dp import winapi
from dp.config import AppRecord, CleanOptions
from dp.planner import build_plan, build_uninstall_command

ROOT_PATH = Path(__file__).resolve().parent.parent


class _FakeWinRegNoop:
    HKEY_LOCAL_MACHINE = 0x80000002
    HKEY_CURRENT_USER = 0x80000001
    KEY_READ = 0x20019

    def OpenKey(self, *a, **k):
        raise FileNotFoundError


class TestHKCUBranches:
    def test_32bit_per_user_branch_is_scanned(self):
        paths = [p for p, hive in winapi.ARP_PATHS if hive == "HKCU"]
        assert any("WOW6432Node" in p for p in paths), (
            "VS Code user-setup, Brave and many Electron apps register under "
            "HKCU\\...\\WOW6432Node\\...\\Uninstall")

    def test_both_hives_and_views_are_covered(self):
        hives = {hive for _p, hive in winapi.ARP_PATHS}
        assert hives == {"HKLM", "HKCU"}
        assert len(winapi.REG_VIEWS) == 2


class TestStoreEnumeration:
    def test_parses_appx_json(self, monkeypatch):
        payload = [{
            "Name": "WhatsApp", "PackageFullName": "5319.WhatsApp_2.0_x64__abc",
            "DisplayName": "WhatsApp", "Version": "2.0.1.0",
            "Publisher": "WhatsApp Inc.", "InstallLocation": r"C:\Program Files\WindowsApps\WA",
            "SignatureKind": "Store",
        }, {
            "Name": "Microsoft.Windows.ShellExperienceHost",
            "PackageFullName": "MS.Shell_1.0_x64__abc",
            "Version": "1.0", "Publisher": "Microsoft Corporation",
            "SignatureKind": "System",
        }]
        monkeypatch.setattr(winapi, "IS_WINDOWS", True, raising=False)
        monkeypatch.setattr(winapi, "run_cmd",
                            lambda *a, **k: (0, json.dumps(payload), ""),
                            raising=False)
        apps = winapi.list_store_apps()
        assert [a["name"] for a in apps] == ["WhatsApp", "Microsoft.Windows.ShellExperienceHost"]
        whatsapp = apps[0]
        assert whatsapp["source"] == "store"
        assert whatsapp["package_full_name"].startswith("5319.")
        assert whatsapp["system_component"] is False
        assert apps[1]["system_component"] is True, (
            "system-signed MSIX packages must be protected")

    def test_powershell_failure_is_not_fatal(self, monkeypatch):
        monkeypatch.setattr(winapi, "IS_WINDOWS", True, raising=False)
        monkeypatch.setattr(winapi, "run_cmd",
                            lambda *a, **k: (1, "", "Access denied"),
                            raising=False)
        assert winapi.list_store_apps() == []

    def test_broken_json_is_not_fatal(self, monkeypatch):
        monkeypatch.setattr(winapi, "IS_WINDOWS", True, raising=False)
        monkeypatch.setattr(winapi, "run_cmd",
                            lambda *a, **k: (0, "not json", ""), raising=False)
        assert winapi.list_store_apps() == []

    def test_off_windows_returns_empty(self, monkeypatch):
        monkeypatch.setattr(winapi, "IS_WINDOWS", False, raising=False)
        assert winapi.list_store_apps() == []


class TestStoreUninstallPath:
    def _store_app(self, name="WhatsApp"):
        return AppRecord(name=name, publisher="WhatsApp Inc.", source="store",
                         package_full_name=f"{name}_2.0_x64__abc")

    def test_uses_remove_appxpackage(self):
        argv, why = build_uninstall_command(self._store_app())
        assert argv[:4] == ["powershell", "-NoProfile", "-NonInteractive", "-Command"]
        assert "Remove-AppxPackage" in argv[-1]
        assert self._store_app().package_full_name in argv[-1]

    def test_never_deletes_store_folders_or_registry(self):
        plan = build_plan(self._store_app(), CleanOptions())
        kinds = {action.kind for action in plan.actions}
        assert "run_uninstaller" in kinds
        for forbidden in ("delete_folder", "delete_registry", "clean_temp",
                          "delete_startup", "kill_processes"):
            assert forbidden not in kinds, (
                f"{forbidden} must never run for a Windows-managed package")

    def test_package_name_with_quote_is_escaped(self):
        app = AppRecord(name="Odd", source="store",
                        package_full_name="Bad'Name_1.0_x64__abc")
        argv, _ = build_uninstall_command(app)
        assert "Bad''Name" in argv[-1], "single quotes must be doubled for PowerShell"


class TestEnglishOnly:
    """The user asked for a fully English UI: no Bangla anywhere on screen."""

    BANGLA = range(0x0980, 0x0A00)      # Bengali block

    def _bangla_chars(self, path):
        text = (ROOT_PATH / path).read_text(encoding="utf-8")
        return [c for c in text if ord(c) in self.BANGLA]

    def test_ui_has_no_bangla(self):
        assert not self._bangla_chars("dp/ui.py")

    def test_i18n_table_has_no_bangla(self):
        assert not self._bangla_chars("dp/i18n.py")

    def test_other_ui_modules_have_no_bangla(self):
        for module in ("dp/widgets.py", "dp/report.py", "dp/preview.py",
                       "dp/scanner.py", "dp/sizing.py", "devil_purge.py"):
            assert not self._bangla_chars(module), f"{module} still contains Bangla"

    def test_language_switch_is_gone(self):
        ui = (ROOT_PATH / "dp/ui.py").read_text(encoding="utf-8")
        assert "_toggle_language" not in ui
        assert "_lang_btn" not in ui
        assert "Nirmala" not in ui

    def test_cli_rejects_bangla(self):
        result = subprocess.run(
            [sys.executable, str(ROOT_PATH / "devil_purge.py"),
             "--lang", "bn"],
            capture_output=True, text=True)
        assert result.returncode != 0

    def test_font_is_monospace_everywhere(self):
        from dp.ui import ui_font
        assert ui_font(10)[0] == "Consolas"


class TestInventoryVisibility:
    """Every install source must reach the inventory, and the UI must say where
    each row came from so the user can trust the list."""

    def test_store_entries_are_merged_into_the_scan(self, monkeypatch):
        """Registry + Appx must appear in one inventory, with the right source."""
        from dp import scanner

        class _Reg:
            HKEY_LOCAL_MACHINE = 1
            HKEY_CURRENT_USER = 2
            KEY_READ = 0

            def QueryInfoKey(self, key):
                return (1, 0, 0)

            def EnumKey(self, key, i):
                return "7-Zip"

            class _Key:
                data = {"DisplayName": "7-Zip", "Publisher": "Igor Pavlov",
                        "UninstallString": r'"C:\7-Zip\Uninstall.exe"',
                        "InstallLocation": r"C:\Program Files\7-Zip"}

                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

            def OpenKey(self, hive, path, *rest):
                if "Uninstall" in path or path.endswith("7-Zip"):
                    return _Reg._Key()
                raise FileNotFoundError(path)

            def QueryValueEx(self, key, name):
                return key.data.get(name, ""), 1

        payload = [{"Name": "WhatsApp", "PackageFullName": "5319.WhatsApp_x64__abc",
                    "DisplayName": "WhatsApp", "Version": "2.0.1.0",
                    "Publisher": "WhatsApp Inc.", "SignatureKind": "Store"}]

        monkeypatch.setattr(winapi, "IS_WINDOWS", True, raising=False)
        monkeypatch.setattr(winapi, "winreg", _Reg(), raising=False)
        monkeypatch.setattr(winapi, "run_cmd",
                            lambda *a, **k: (0, json.dumps(payload), ""),
                            raising=False)
        monkeypatch.setattr(scanner, "_safe_winget_ids", lambda: {})
        apps = scanner.scan()
        names = {a.name for a in apps}
        assert {"7-Zip", "WhatsApp"} <= names
        whatsapp = next(a for a in apps if a.name == "WhatsApp")
        assert whatsapp.source == "store"
        assert whatsapp.package_full_name

    def test_source_column_exists_in_the_ui(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert '"source"' in ui, (
            "without a Source column the user cannot tell a Store app from a "
            "registry app")
        assert "col_source" in (ROOT_PATH / "dp" / "i18n.py").read_text(encoding="utf-8")


class TestLimitedModeIsExplained:
    """The user asked "why does it say LIMITED inside the app?" -- a badge that
    looks like an error but is really an invitation to get admin rights."""

    def test_badge_says_it_can_be_clicked(self):
        from dp.i18n import tr
        assert "get admin" in tr("limited_badge").lower()

    def test_log_explains_what_still_works(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert "Running in LIMITED mode" in ui
        assert "Uninstalling apps, cleaning caches" in ui

    def test_elevation_dialog_lists_what_works_without_admin(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        start = ui.index("def _offer_elevation")
        body = ui[start:start + 1400]
        assert "already works without admin" in body
        assert "only needed for" in body

    def test_badge_hover_highlight_exists(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert '"<Enter>"' in ui and '"<Leave>"' in ui, (
            "a clickable badge must react to hover, otherwise it reads as a label")

    def test_status_bar_repeats_the_hint(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert "LIMITED mode (click the badge" in ui


class TestElevationHandover:
    """Clicking "get admin" must actually hand over to an elevated process.

    Two real traps, both fixed here:
      1. the single-instance mutex was still held, so the child saw
         "already running" and quit -- and the parent had already closed;
      2. the old language-refresh code still touched a removed widget.
    """

    def test_mutex_is_released_before_relaunch(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        start = ui.index("def _offer_elevation")
        body = ui[start:start + 2200]
        release_at = body.index("release_single_instance")
        relaunch_at = body.index("relaunch_self_elevated")
        assert release_at < relaunch_at, (
            "the elevated child cannot start while we still own the mutex")

    def test_release_function_exists_and_is_safe(self):
        from dp import winapi
        winapi.release_single_instance()      # must not raise off-Windows
        assert hasattr(winapi, "release_single_instance")

    def test_dead_language_refresh_is_gone(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert "_apply_language" not in ui
        assert "_retitle_widgets" not in ui

    def test_elevation_does_nothing_in_demo_mode(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        body = ui[ui.index("def _offer_elevation"):][:900]
        assert "if self._demo:" in body


class TestScanDiagnostics:
    """"Which apps will I actually see?" must be answerable without guessing."""

    def test_scan_report_flag_runs(self):
        result = subprocess.run(
            [sys.executable, str(ROOT_PATH / "devil_purge.py"),
             "--scan-report", "--demo"],
            capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, result.stderr
        out = result.stdout
        for expected in ("Registry branches", "Total apps found",
                         "from registry", "from store", "portable apps"):
            assert expected in out, f"scan report is missing: {expected}"

    def test_source_counts_helper(self):
        from dp.config import AppRecord
        from dp.scanner import source_counts
        records = [AppRecord(name="A", source="registry"),
                   AppRecord(name="B", source="store"),
                   AppRecord(name="C", source="store")]
        assert source_counts(records) == {"registry": 1, "store": 2}

    def test_registry_branch_counts_is_safe_off_windows(self):
        from dp import winapi
        assert isinstance(winapi.registry_branch_counts(), dict)

    def test_report_documents_what_is_not_listed(self):
        result = subprocess.run(
            [sys.executable, str(ROOT_PATH / "devil_purge.py"),
             "--scan-report", "--demo"], capture_output=True, text=True)
        assert "Still not listed on purpose" in result.stdout
        assert "administrator" in result.stdout.lower(), (
            "the report must tell the user that per-machine keys need admin")

    def test_store_entries_reach_the_ui_table(self):
        """A Store package must show the Store label, not Registry."""
        from dp.config import AppRecord
        from dp.ui import source_label
        assert source_label(AppRecord(name="X", source="store")) == "Store"
        assert source_label(AppRecord(name="X", source="registry")) == "Registry"


class TestDarkFrame:
    """The native title bar must match the dark theme (it is white by default
    on a light-mode Windows, which looked broken above a black window)."""

    def test_dark_titlebar_helper_exists_and_is_safe(self):
        from dp import winapi
        assert callable(winapi.apply_dark_titlebar)
        # off-Windows it must simply return False, never raise
        assert winapi.apply_dark_titlebar(0) is False
        assert winapi.force_dark_frame(0) is False
        assert callable(getattr(winapi, "restore_single_instance", None))

    def test_ui_applies_it_after_the_window_shows(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert "force_dark_frame" in ui
        after = ui[ui.index("def _after_splash"):][:400]
        assert "_apply_dark_frame()" in after, (
            "the frame must be styled when the window becomes visible")

    def test_status_bar_text_fits(self):
        from dp.i18n import tr
        assert len(tr("status_hint")) <= 32, "the footer line was being clipped"


class TestStoreNoise:
    """The screenshot showed ~100 rows like "1527c705-839a-…" and
    "Microsoft.AIFabric.CBS_1.6.955.100_x64__8wekyb3d8bbwe", all marked WARN.
    That is Windows infrastructure, not software the user installed."""

    def test_guid_only_package_gets_a_readable_label(self):
        from dp.scanner import _pretty_store_name
        label = _pretty_store_name("1527c705-839a-4832-9118-54d4bd6a0c36")
        assert "system package" in label.lower()
        assert label.count("-") < 4, "the raw GUID must not stay in the table"

    def test_package_identity_is_stripped(self):
        from dp.scanner import _pretty_store_name
        assert _pretty_store_name(
            "Microsoft.ApplicationCompatibilityEnhancements_1.2511.9.0_x64__8wekyb3d8bbwe"
        ) == "Application Compatibility Enhancements"
        assert _pretty_store_name("Microsoft.WindowsCalculator_11.2210_x64__a") \
            == "Windows Calculator"

    def test_brand_spelling_survives(self):
        from dp.scanner import _pretty_store_name
        assert _pretty_store_name("WhatsApp_2.0_x64__a") == "WhatsApp"

    @pytest.mark.parametrize("name", [
        "Package 1527c705 (Windows system package)", "AIFabric CBS",
        "VCLibs Desktop Framework", "HEVC Video Extension",
        "Microsoft AccountsControl", "Credential Dialog Host",
    ])
    def test_infrastructure_is_protected(self, name):
        from dp.config import AppRecord
        from dp.scanner import is_system_store_app
        assert is_system_store_app(AppRecord(name=name, source="store"))

    @pytest.mark.parametrize("name", [
        "Windows Calculator", "Photos", "Paint", "Terminal", "WhatsApp",
        "Spotify", "Instagram",
    ])
    def test_normal_store_apps_are_removable(self, name):
        from dp.config import AppRecord
        from dp.scanner import is_system_store_app
        assert not is_system_store_app(AppRecord(name=name, source="store"))

    def test_plan_for_infrastructure_is_empty(self):
        from dp.config import AppRecord
        from dp.planner import build_plan
        plan = build_plan(AppRecord(name="VCLibs Desktop Framework",
                                    source="store",
                                    package_full_name="VCLibs_1_x64__a"),
                          CleanOptions())
        assert [a.kind for a in plan.actions] == ["skip_note"]

    def test_hide_windows_packages_defaults_to_on(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert 'self._hide_system = tk.BooleanVar(value=True)' in ui
        assert "hide Windows packages" in ui

    def test_risk_column_says_system(self):
        from dp.config import AppRecord
        from dp.ui import risk_text
        assert risk_text(AppRecord(name="VCLibs Desktop Framework",
                                   source="store", risk="warn")) == "SYSTEM"
        assert risk_text(AppRecord(name="WhatsApp", source="store",
                                   risk="warn")) == "WARN"


class TestNoSurpriseUac:
    """Startup must never raise a UAC prompt behind the user's back: it fired
    600 ms after launch *and* again when the badge was clicked, which is why
    "get admin" looked broken."""

    def test_no_automatic_elevation_prompt(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert "self.after(600, self._offer_elevation)" not in ui

    def test_badge_is_visually_a_button(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert "#3a2f12" in ui, "the LIMITED badge needs a filled background"

    def test_manual_hint_matches_the_build(self):
        from dp.ui import DevilPurgeUI
        hint = DevilPurgeUI._manual_elevation_hint()
        assert "Run as administrator" in hint or "--elevate" in hint

    def test_tooltip_is_clamped_to_the_screen(self):
        widgets = (ROOT_PATH / "dp" / "widgets.py").read_text(encoding="utf-8")
        assert "winfo_screenwidth" in widgets and "winfo_screenheight" in widgets
        assert "min(x, screen_w - tip_w" in widgets, (
            "a tooltip spilling off-screen looked like a broken window")


class TestElevationActuallyStarts:
    """The frozen-exe argument bug: the elevated child exited instantly because
    argv[0] (the exe path) was passed back as a positional argument, so argparse
    rejected it. Clicking "get admin" closed nothing and showed nothing."""

    def _capture(self, monkeypatch, frozen: bool):
        from dp import winapi
        seen = {}

        def fake_run(exe, params=None, cwd=None):
            seen.update(exe=exe, params=params, cwd=cwd)
            return 42                     # > 32 == accepted

        monkeypatch.setattr(winapi, "IS_WINDOWS", True)
        monkeypatch.setattr(winapi, "_is_frozen", lambda: frozen)
        monkeypatch.setattr(winapi, "run_elevated", fake_run)
        return winapi, seen

    def test_frozen_exe_never_passes_its_own_path_as_an_argument(self, monkeypatch):
        winapi, seen = self._capture(monkeypatch, frozen=True)
        monkeypatch.setattr(winapi.sys, "executable", r"C:\Apps\DevilPurge.exe")
        monkeypatch.setattr(winapi.sys, "argv",
                            [r"C:\Apps\DevilPurge.exe", r"C:\Apps\DevilPurge.exe"])
        ok, msg = winapi.relaunch_self_elevated()
        assert ok, msg
        # os.path.abspath is POSIX here, so compare the file name only.
        assert seen["exe"].endswith("DevilPurge.exe"), seen["exe"]
        assert "DevilPurge.exe" not in seen["params"], (
            f"the exe path must not be repeated as an argument: {seen['params']}")
        assert "--admin" in seen["params"]

    def test_script_mode_passes_absolute_script_and_admin_flag(self, monkeypatch):
        winapi, seen = self._capture(monkeypatch, frozen=False)
        monkeypatch.setattr(winapi.sys, "argv", ["devil_purge.py", "--demo"])
        monkeypatch.setattr(winapi, "pythonw_executable", lambda: "pythonw.exe")
        ok, _ = winapi.relaunch_self_elevated()
        assert ok
        assert argv_has(seen["params"], "--demo")
        assert argv_has(seen["params"], "--admin"), "the child must not re-prompt"
        first = seen["params"].split('"')[1] if seen["params"].startswith('"') \
            else seen["params"].split()[0]
        assert os.path.isabs(first), f"script path must be absolute: {first}"

    def test_declined_uac_is_reported_not_swallowed(self, monkeypatch):
        from dp import winapi
        monkeypatch.setattr(winapi, "IS_WINDOWS", True)
        monkeypatch.setattr(winapi, "_is_frozen", lambda: True)
        monkeypatch.setattr(winapi.sys, "executable", r"C:\Apps\DevilPurge.exe")
        monkeypatch.setattr(winapi.sys, "argv", [r"C:\Apps\DevilPurge.exe"])
        monkeypatch.setattr(winapi, "run_elevated", lambda *a, **k: 5)
        ok, msg = winapi.relaunch_self_elevated()
        assert not ok and "declined" in msg.lower()

    def test_failed_handover_restores_the_single_instance_lock(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        body = ui[ui.index("def _offer_elevation"):]
        body = body[:body.index("def _manual_elevation_hint")]
        assert "restore_single_instance" in body, (
            "without this a declined UAC leaves the window holding no mutex")


class TestClickIsNeverSilent:
    def test_badge_click_writes_to_the_activity_log(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        body = ui[ui.index("def _safe_elevate"):]
        body = body[:body.index("def _offer_elevation")]
        assert "_log_write" in body
        assert "showerror" in body, "an unexpected failure must be visible"


class TestSearchBarSpacing:
    """The search field, the check boxes and the buttons were glued together
    with no padding, so the bar looked broken above the table."""

    def test_controls_have_gaps_between_them(self):
        ui = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        bar = ui[ui.index("def _build_search"):]
        bar = bar[:bar.index("def _build_tree")]
        assert bar.count("padx=(0, 14)") == 2, "both check boxes need a gap"
        assert "ipady=6, ipadx=10" in bar, "buttons must be taller than the entry"
        assert "ipady=7" in bar

def argv_has(params: str, flag: str) -> bool:
    """Tiny stand-in for a shell split, enough to assert on a flag."""
    return flag in params.split()


class TestStoreNamesAreReadable:
    """Rows literally titled "ms-resource:App Name" looked like a bug (item 46)."""

    def test_unresolved_resource_strings_are_not_shown_raw(self):
        from dp.scanner import _pretty_store_name
        assert _pretty_store_name("ms-resource:App Name") == \
            "Store package (name unavailable)"
        assert _pretty_store_name("ms-resource:Clipchamp/App Name") == "Clipchamp"
        assert "ms-resource" not in _pretty_store_name("ms-resource:App Name")

    def test_powershell_falls_back_to_identity_for_resource_names(self):
        from dp import winapi
        assert "$shown -like 'ms-resource:*'" in winapi.APPX_SCRIPT, (
            "PowerShell must not hand an unresolved resource string to Python")

    def test_normal_names_still_pretty(self):
        from dp.scanner import _pretty_store_name
        assert _pretty_store_name("Microsoft.WindowsCalculator_11_x64__8weky") == \
            "Windows Calculator"


class TestNoTkMethodShadowing:
    """`self._options = CleanOptions()` shadowed tkinter.Misc._options().

    Tk calls self._options(...) internally for wm_attributes, config,
    focus_force and more. Replacing it with a dataclass made the first such
    call raise "'CleanOptions' object is not callable" — which killed the
    "get admin" click handler before it could do anything.
    """

    def test_no_attribute_shadows_a_tkinter_method(self):
        import re
        import tkinter
        source = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        reserved = {n for n in dir(tkinter.Misc) if not n.startswith("__")}
        assigned = set(re.findall(r"self\.(_?[A-Za-z_]\w*)\s*=", source))
        clash = sorted(assigned & reserved)
        assert not clash, f"these overwrite tkinter internals: {clash}"

    def test_options_live_in_a_safely_named_attribute(self):
        source = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert "self._clean_opts = CleanOptions()" in source
        assert "self._options = CleanOptions()" not in source

    def test_the_window_can_still_use_tk_internals(self):
        # A GUI smoke check: if the shadowed name comes back, this raises.
        import os
        import subprocess
        script = (
            "import sys, time; sys.path.insert(0, %r)\n"
            "import dp.ui as ui\n"
            "app = ui.DevilPurgeUI(demo=True)\n"
            "for _ in range(60):\n"
            "    app.update(); time.sleep(0.03)\n"
            "app.focus_force()\n"          # uses Misc internals
            "app.wm_attributes('-alpha', 1.0)\n"
            "print('ok')\n"
        ) % str(ROOT_PATH)
        env = dict(os.environ, DISPLAY=os.environ.get("DISPLAY", ":99"))
        result = subprocess.run([sys.executable, "-c", script],
                                capture_output=True, text=True, timeout=90, env=env)
        if "no display" in (result.stderr or "").lower() or result.returncode == 1 \
                and "display" in (result.stderr or "").lower():
            return            # headless CI without xvfb
        assert "ok" in result.stdout, result.stderr[-800:]


class TestNoMoreLooksStuck:
    """The screenshot showed "Step 1/5 › Create a System Restore point" and
    then nothing for a long time. A long single step must never look frozen."""

    def test_executor_announces_the_slow_step_before_starting_it(self):
        source = (ROOT_PATH / "dp" / "executor.py").read_text(encoding="utf-8")
        body = source[source.index("def _do_restore_point"):][:600]
        assert "can take a minute" in body
        assert body.index("_emit(") < body.index("create_restore_point("), (
            "the message must appear before the slow call, not after it")

    def test_a_heartbeat_proves_the_app_is_alive(self):
        source = (ROOT_PATH / "dp" / "executor.py").read_text(encoding="utf-8")
        assert "def _start_heartbeat" in source
        assert "Still working on" in source
        assert "heartbeat.set()" in source, "the beat must stop with the step"

    def test_the_header_shows_the_running_step_and_can_cancel(self):
        source = (ROOT_PATH / "dp" / "ui.py").read_text(encoding="utf-8")
        assert "_step_var" in source and "Step " in source
        assert "def _cancel_purge" in source
        assert "The step that is running now" in source, (
            "cancel must explain that the current step has to finish")

    def test_restore_point_limits_are_explained(self):
        source = (ROOT_PATH / "dp" / "winapi.py").read_text(encoding="utf-8")
        assert "one restore point per 24 hours" in source
        assert "System Restore is disabled" in source
        assert "timed out after" in source


class TestRepositoryIsEnglishOnly:
    """The whole repository must be English — code, comments, documentation.

    The application UI was already English-only; the documentation and this
    guard cover the repository itself, so no Bengali text can slip back in.
    """

    BENGALI = range(0x0980, 0x0A00)
    TEXT_SUFFIXES = {".py", ".md", ".bat", ".ps1", ".iss", ".ini", ".spec",
                     ".yml", ".yaml", ".txt", ".json"}

    def _offenders(self):
        bad = {}
        for path in ROOT_PATH.rglob("*"):
            if not path.is_file() or ".git" in path.parts:
                continue
            if path.suffix.lower() not in self.TEXT_SUFFIXES:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            hits = sum(1 for ch in text if ord(ch) in self.BENGALI)
            if hits:
                bad[str(path.relative_to(ROOT_PATH))] = hits
        return bad

    def test_no_bengali_text_anywhere_in_the_repository(self):
        offenders = self._offenders()
        assert not offenders, f"Bengali characters found in: {offenders}"

    def test_readme_is_written_in_english(self):
        readme = (ROOT_PATH / "README.md").read_text(encoding="utf-8")
        assert not any(ord(ch) in self.BENGALI for ch in readme)
        assert len(readme.splitlines()) > 100, "the README must stay substantial"

    def test_documents_exist_and_are_english(self):
        for name in ("README.md", "WINDOWS_SETUP.md",
                     "installer/README_INSTALLER.md",
                     "installer/TROUBLESHOOTING.md"):
            path = ROOT_PATH / name
            assert path.exists(), f"{name} is missing"
            text = path.read_text(encoding="utf-8")
            assert not any(ord(ch) in self.BENGALI for ch in text), name
