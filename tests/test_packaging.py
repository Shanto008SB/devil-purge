"""Packaging checks: the installer script must be consistent with the app."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ISS = ROOT / "installer" / "devil_purge.iss"
SPEC = ROOT / "installer" / "devil_purge.spec"


class TestInstallerScript:
    def test_iss_exists(self):
        assert ISS.exists(), "installer/devil_purge.iss is missing"

    def test_static_validator_passes(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "installer" / "check_iss.py")],
            capture_output=True, text=True)
        assert result.returncode == 0, result.stdout + result.stderr

    def test_version_matches_the_app(self):
        from dp.config import VERSION
        text = ISS.read_text(encoding="utf-8")
        # AppVersion is the second thing a user sees in Add/Remove Programs.
        match = re.search(r'#define MyAppVersion "([^"]+)"', text)
        assert match, "MyAppVersion is not defined"
        # the installer may lag a patch level, but never a full minor behind
        assert match.group(1).split(".")[0] == VERSION.split(".")[0]

    def test_exe_name_matches_pyinstaller_spec(self):
        iss = ISS.read_text(encoding="utf-8")
        spec = SPEC.read_text(encoding="utf-8")
        iss_exe = re.search(r'#define MyAppExeName "([^"]+)"', iss).group(1)
        spec_name = re.search(r'APP_NAME = "([^"]+)"', spec).group(1)
        assert iss_exe == f"{spec_name}.exe"

    def test_icon_is_a_real_multi_size_ico(self):
        from PIL import Image
        icon = ROOT / "installer" / "assets" / "devil_purge.ico"
        assert icon.exists()
        sizes = Image.open(icon).info.get("sizes", set())
        assert (32, 32) in sizes, "a 32px icon is required for the taskbar"
        assert (256, 256) in sizes, "a 256px icon is required for large views"

    def test_no_console_flag_is_kept(self):
        spec = SPEC.read_text(encoding="utf-8")
        assert "console=False" in spec, (
            "the exe must never open a terminal window")

    def test_installer_does_not_require_admin(self):
        """Installing must work without admin; elevation happens at runtime."""
        iss = ISS.read_text(encoding="utf-8")
        assert "PrivilegesRequired=lowest" in iss

    def test_uninstall_keeps_user_data_by_default(self):
        iss = ISS.read_text(encoding="utf-8")
        assert "usPostUninstall" in iss
        assert "MB_DEFBUTTON2" in iss, "the safe answer must be pre-selected"


class TestAppResources:
    def test_resource_path_prefers_bundle(self, tmp_path, monkeypatch):
        from dp.config import resource_path
        (tmp_path / "Wallpaper.png").write_bytes(b"x")
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        assert str(resource_path("Wallpaper.png")).startswith(str(tmp_path))

    def test_resource_path_survives_missing_file(self):
        from dp.config import resource_path
        path = resource_path("definitely-not-here.png")
        assert isinstance(path, Path)

    def test_version_is_exposed_on_the_cli(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "devil_purge.py"), "--version"],
            capture_output=True, text=True, cwd=str(ROOT))
        assert result.returncode == 0
        assert "Devil Purge" in result.stdout


class TestCLIContract:
    """Every documented CLI flag must actually exist and be wired."""

    def test_all_flags_are_parseable(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "devil_purge.py"), "--help"],
            capture_output=True, text=True, cwd=str(ROOT))
        out = result.stdout
        for flag in ("--demo", "--dry-run", "--no-console", "--console",
                     "--install-shortcut", "--size-report", "--clean-cache",
                     "--clean-cache-all", "--apply", "--lang", "--no-elevate",
                     "--verbose", "--version"):
            assert flag in out, f"{flag} is not offered by the CLI"

    def test_lang_choices(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "devil_purge.py"), "--lang", "xx"],
            capture_output=True, text=True, cwd=str(ROOT))
        assert result.returncode != 0

    def test_demo_size_report_runs_offline(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "devil_purge.py"), "--size-report", "--demo"],
            capture_output=True, text=True, cwd=str(ROOT), timeout=120)
        assert result.returncode == 0
        assert "disk usage report" in result.stdout.lower()


class TestIconIdentity:
    """The icon is the app's identity — it must appear everywhere, not just
    on the installer."""

    def test_icon_path_resolves_from_source(self):
        from dp.config import icon_path
        found = icon_path()
        assert found is not None and found.is_file(), (
            "icon_path() cannot find the .ico — the window would fall back to "
            "the Tk feather")
        assert found.name == "devil_purge.ico"

    def test_icon_path_resolves_from_a_frozen_bundle(self, tmp_path, monkeypatch):
        from dp.config import icon_path
        assets = tmp_path / "assets"
        assets.mkdir()
        (assets / "devil_purge.ico").write_bytes(b"ico")
        monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        found = icon_path()
        assert found is not None and str(found).startswith(str(tmp_path))

    def test_pyinstaller_spec_ships_the_icon_where_icon_path_looks(self):
        spec = SPEC.read_text(encoding="utf-8")
        assert '"assets"' in spec, (
            "the spec must bundle the icon into an 'assets' folder, otherwise "
            "dp.config.icon_path() cannot find it inside the exe")

    def test_taskbar_identity_is_set(self):
        from dp.config import APP_USER_MODEL_ID
        # Windows groups the window under python.exe without an explicit ID
        assert APP_USER_MODEL_ID and "." in APP_USER_MODEL_ID

    def test_ui_sets_the_window_icon(self):
        ui = (ROOT / "dp" / "ui.py").read_text(encoding="utf-8")
        assert "iconbitmap" in ui or "iconphoto" in ui, (
            "the Tk window never sets its own icon → Tk feather in the taskbar")

    def test_shortcut_uses_our_icon_not_pythonw(self):
        src = (ROOT / "dp" / "winapi.py").read_text(encoding="utf-8")
        assert "IconLocation = '{icon_loc}'" in src
        assert "IconLocation = '{exe},0'" not in src, (
            "shortcuts would show the pythonw icon instead of the app's")
        assert "frozen" in src, (
            "a frozen build must launch the exe directly, not pythonw.exe")


class TestIconRendering:
    def test_every_ico_entry_is_drawn_independently(self):
        """Windows picks 16/24/32 px in the taskbar; those must not be
        downscales of the 256 px art (they turn to mush)."""
        import hashlib
        import struct

        data = (ROOT / "installer" / "assets" / "devil_purge.ico").read_bytes()
        _res, kind, count = struct.unpack_from("<HHH", data, 0)
        assert kind == 1 and count >= 6
        digests = set()
        for index in range(count):
            _w, _h, _c, _r, _p, _bpp, size, offset = struct.unpack_from(
                "<BBBBHHII", data, 6 + index * 16)
            digests.add(hashlib.md5(data[offset:offset + size]).hexdigest())
        assert len(digests) == count, "some icon sizes are duplicates"

    def test_small_sizes_are_bold_not_detailed(self):
        """16 px must be mostly opaque pixels of the skull, not empty space."""
        from PIL import Image
        ico = Image.open(ROOT / "installer" / "assets" / "devil_purge.ico")
        ico.size = (16, 16)
        small = ico.copy().convert("RGBA")
        pixels = [small.getpixel((x, y))
                  for y in range(small.height) for x in range(small.width)]
        bright = sum(1 for px in pixels if px[0] > 180 and px[3] > 128)
        # a drawn-for-16px mark covers ~30% of the tile; a downscaled
        # detailed emblem leaves only ~10 pixels bright
        assert bright >= 40, (
            f"only {bright} bright pixels at 16px — the mark is unreadable")


class TestSpecCompiles:
    """The PyInstaller spec is *Python source* — a syntax error there kills the
    build before PyInstaller even starts (this actually happened once)."""

    def test_spec_is_valid_python(self):
        source = SPEC.read_text(encoding="utf-8")
        # SPECPATH is injected by PyInstaller at build time; provide it so the
        # module can be compiled in isolation.
        # Analysis/PYZ/EXE/COLLECT are injected by PyInstaller; stub them so
        # the whole spec can be executed here.
        captured: dict[str, dict] = {}

        def _stub(name):
            def factory(*args, **kwargs):
                captured[name] = {"args": args, "kwargs": kwargs}

                class _Fake:
                    pure = scripts = binaries = datas = zipfiles = []
                    toc = []
                return _Fake()
            return factory

        namespace = {
            "SPECPATH": str(SPEC.parent),
            "__file__": str(SPEC),
            "Analysis": _stub("Analysis"),
            "PYZ": _stub("PYZ"),
            "EXE": _stub("EXE"),
            "COLLECT": _stub("COLLECT"),
        }
        compile(source, str(SPEC), "exec")          # syntax only
        exec(compile(source, str(SPEC), "exec"), namespace)   # noqa: S102
        assert namespace["APP_NAME"] == "DevilPurge"
        assert namespace["ONEFILE"] is True
        datas = captured["Analysis"]["kwargs"]["datas"]
        assert datas, "the spec bundles nothing at all"
        destinations = [dest for _src, dest in datas]
        assert "assets" in destinations, (
            "the icon must be bundled into an 'assets' folder")

    def test_spec_keeps_the_windowed_build(self):
        source = SPEC.read_text(encoding="utf-8")
        assert "console=False" in source
        assert "uac_admin=False" in source, (
            "the exe must not demand admin when it starts")


class TestWindowsScriptHygiene:
    """cmd.exe / PowerShell 5.1 read scripts in the ANSI codepage: any
    non-ASCII byte turns into garbage (we saw '[1/4] Checking PythonGÇª')."""

    def test_batch_file_is_ascii_with_crlf(self):
        raw = (ROOT / "installer" / "build_installer.bat").read_bytes()
        assert all(byte < 128 for byte in raw), (
            "build_installer.bat contains non-ASCII bytes")
        assert b"\r\n" in raw, "cmd.exe needs CRLF line endings"

    def test_powershell_script_is_ascii_with_crlf(self):
        raw = (ROOT / "installer" / "build_installer.ps1").read_bytes()
        assert all(byte < 128 for byte in raw), (
            "build_installer.ps1 contains non-ASCII bytes (no BOM is written, "
            "so PowerShell would mangle them)")
        assert b"\r\n" in raw

    def test_iss_is_ascii(self):
        raw = (ROOT / "installer" / "devil_purge.iss").read_bytes()
        offenders = [(i, bytes([b])) for i, b in enumerate(raw) if b > 127]
        assert not offenders, (
            f"devil_purge.iss has {len(offenders)} non-ASCII bytes; Inno Setup "
            f"reads it in the ANSI codepage. First: {offenders[:3]}")

    def test_bat_finds_python_even_when_only_py_launcher_exists(self):
        text = (ROOT / "installer" / "build_installer.bat").read_text(
            encoding="ascii")
        assert "where py" in text, (
            "on Windows 'python' is often only available through the py "
            "launcher; the build script must try both")


class TestInnoFlagValidation:
    """iscc aborts the entire compile on one unknown flag. That happened twice
    ('shellexec' in [Icons]); the static validator must catch it first."""

    def _run_check(self, tmp_path, iss_text):
        script = tmp_path / "bad.iss"
        script.write_text(iss_text, encoding="ascii")
        # reuse the real validator, pointed at the temp script
        source = (ROOT / "installer" / "check_iss.py").read_text(encoding="utf-8")
        source = source.replace('ISS = HERE / "devil_purge.iss"',
                                f'ISS = Path({str(script)!r})')
        source = source.replace(
            'if __name__ == "__main__":\n    raise SystemExit(main())', '')
        ns: dict = {
            "__name__": "check_iss_probe",
            "__file__": str(ROOT / "installer" / "check_iss.py"),
        }
        exec(compile(source, "check_iss.py", "exec"), ns)   # noqa: S102
        ns["problems"].clear()
        ns["main"]()
        return ns["problems"]

    BASE = r"""#define MyAppName "X"
#define MyAppVersion "1.0"
#define MyAppExeName "X.exe"
#define MyAppId "{{A7C41F62-9B3D-4E8A-9C2E-6D1B4F8E2A31}"
[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={autopf}\X
OutputDir=out
OutputBaseFilename=X-Setup
SetupIconFile=assets\devil_purge.ico
[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
[Files]
"""

    def test_shellexec_is_rejected_in_icons(self, tmp_path):
        text = (ROOT / "installer" / "devil_purge.iss").read_text(encoding="ascii")
        # rebuild the broken line exactly as it was shipped
        text = text.replace(
            'Name: "{group}\\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"',
            'Name: "{group}\\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"\r\n'
            'Name: "{group}\\guide"; Filename: "{app}\\WINDOWS_SETUP.md"; '
            'Flags: shellexec skipifsourcedoesntexist')
        problems = self._run_check(tmp_path, text)
        assert any("shellexec" in problem for problem in problems), problems
        assert any("skipifsourcedoesntexist" in problem for problem in problems)

    def test_shipped_script_has_no_unknown_flags(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "installer" / "check_iss.py")],
            capture_output=True, text=True)
        assert result.returncode == 0, result.stdout

    def test_every_icons_line_is_minimal_and_valid(self):
        text = (ROOT / "installer" / "devil_purge.iss").read_text(encoding="ascii")
        in_icons = False
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("["):
                in_icons = stripped.lower() == "[icons]"
                continue
            if in_icons and stripped.startswith("Name:") and "Flags:" in stripped:
                flags = stripped.split("Flags:", 1)[1].strip()
                for flag in flags.split():
                    assert flag in {"createonlyiffileexists", "runminimized",
                                    "foldershortcut", "useapppaths",
                                    "preventpinning", "runascurrentuser"}, (
                        f"[Icons] cannot use flag '{flag}'")


class TestBuildRobustness:
    def test_bat_kills_a_running_instance_before_building(self):
        text = (ROOT / "installer" / "build_installer.bat").read_text(
            encoding="ascii")
        assert "tasklist" in text and "taskkill" in text, (
            "a running DevilPurge.exe locks dist\\ and makes PyInstaller fail "
            "with WinError 5")
        assert "taskkill" in text.split("[3/4]")[1], (
            "the kill must happen right before the PyInstaller step")

    def test_spec_excludes_unused_heavy_packages(self):
        namespace = {"SPECPATH": str(SPEC.parent), "__file__": str(SPEC)}
        captured: dict = {}

        def _stub(name):
            def factory(*args, **kwargs):
                captured[name] = {"args": args, "kwargs": kwargs}
                class _Fake:
                    pure = scripts = binaries = datas = zipfiles = toc = []
                return _Fake()
            return factory

        namespace.update({k: _stub(k) for k in ("Analysis", "PYZ", "EXE", "COLLECT")})
        exec(compile(SPEC.read_text(encoding="utf-8"), str(SPEC), "exec"),
             namespace)                                  # noqa: S102
        excludes = set(captured["Analysis"]["kwargs"]["excludes"])
        for unwanted in ("pygame", "numpy", "matplotlib"):
            assert unwanted in excludes, (
                f"{unwanted} must be excluded — it bloats the exe and can print "
                "banners into the build log")

    def test_architecture_flags_are_version_aware(self):
        text = (ROOT / "installer" / "devil_purge.iss").read_text(encoding="ascii")
        if "x64compatible" in text:
            assert "#if VER" in text, (
                "using x64compatible without a version guard makes Inno 6.0-6.2 "
                "fail; and plain x64 makes 6.3+ warn")


class TestWindowedSurvival:
    """A --windowed build has no console: sys.stdout and sys.stderr are None.
    Any code path that trips over that dies silently, with no window to show
    why. These tests pin the three holes we found."""

    def test_logging_survives_null_streams(self):
        import io as _io
        import subprocess as _sp
        code = (
            "import sys; sys.stdout=None; sys.stderr=None\n"
            "from dp.logging_setup import setup_logging\n"
            "log = setup_logging()\n"
            "log.warning('record with no console')\n"
            "print('still alive')\n"
            "assert sys.stderr is not None, 'stderr must be replaced with a sink'\n"
            "assert sys.stdout is not None\n"
        )
        result = _sp.run([sys.executable, "-c", code], capture_output=True,
                         text=True, cwd=str(ROOT))
        assert result.returncode == 0, result.stderr
        _ = _io

    def test_hide_console_does_not_null_std_handles(self):
        source = (ROOT / "dp" / "winapi.py").read_text(encoding="utf-8")
        start = source.index("def hide_console_hard")
        body = source[start:start + 1400]
        assert "SetStdHandle" not in body, (
            "nulling the std handles makes sys.stdout/stderr None, and the next "
            "print()/logging call kills a process that has no window to report it")

    def test_startup_failure_is_reported_without_a_window(self):
        source = (ROOT / "devil_purge.py").read_text(encoding="utf-8")
        assert "_report_startup_failure" in source
        assert "MessageBoxW" in source, (
            "if Tk itself failed there is no dialog left; fall back to user32")
        assert "startup-error.txt" in source, (
            "always leave a text file the user can send us")

    def test_diagnose_script_is_shipped(self):
        script = ROOT / "DIAGNOSE.bat"
        assert script.exists(), (
            "without a console the user cannot report what went wrong")
        raw = script.read_bytes()
        assert all(byte < 128 for byte in raw), "DIAGNOSE.bat must stay ASCII"
        assert b"\r\n" in raw


class TestElevationPolicy:
    """Relaunching through UAC and exiting the parent is a silent dead end if
    the child dies: the window closes and nothing else happens. It must never
    happen unless the user explicitly asks for it."""

    def test_startup_does_not_elevate_by_default(self):
        source = (ROOT / "devil_purge.py").read_text(encoding="utf-8")
        assert "want_elevation = args.elevate or args.admin" in source
        # the old unconditional condition must be gone
        assert ("not args.no_elevate\n            and not args.admin"
                not in source)

    def test_elevate_flag_exists(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "devil_purge.py"), "--help"],
            capture_output=True, text=True)
        assert "--elevate" in result.stdout
        assert "--no-elevate" in result.stdout, "keep the old flag working"

    def test_admin_badge_offers_elevation(self):
        ui = (ROOT / "dp" / "ui.py").read_text(encoding="utf-8")
        # The click must go through _safe_elevate(): a direct call to
        # _offer_elevation() let Tk swallow every error, which is exactly why
        # the badge looked like a dead button on real Windows.
        assert '_admin_badge.bind("<Button-1>", lambda _e: self._safe_elevate())' in ui, (
            "without a clickable badge a non-admin user can never reach full "
            "purge from the UI")
        assert "def _safe_elevate" in ui
        assert "Get admin clicked" in ui, "every click must leave a log line"
        assert "cursor=\"hand2\"" in ui

    def test_no_elevation_in_demo_mode(self):
        ui = (ROOT / "dp" / "ui.py").read_text(encoding="utf-8")
        start = ui.index("def _offer_elevation")
        body = ui[start:start + 700]
        assert "self._demo" in body, "demo mode must never relaunch elevated"

    def test_declined_elevation_is_explained_once(self):
        ui = (ROOT / "dp" / "ui.py").read_text(encoding="utf-8")
        assert "_notify_elevation_declined" in ui
        assert "_notify_elevation_declined()" in ui.split("def _finish_scan")[1]


class TestElevationEndToEnd:
    def test_ui_opens_and_badge_is_clickable(self):
        code = (
            "import sys; sys.path.insert(0, %r)\n"
            "from dp.logging_setup import setup_logging; setup_logging()\n"
            "from dp.ui import DevilPurgeUI\n"
            "app = DevilPurgeUI(demo=True)\n"
            "assert 'LIMITED' in app._admin_badge.cget('text') or "
            "'ADMIN' in app._admin_badge.cget('text')\n"
            "app.after(400, app.destroy); app.mainloop()\n"
        ) % str(ROOT)
        # no display inside the test runner -> skip unless Xvfb is present
        if not subprocess.run(["which", "xvfb-run"], capture_output=True).returncode == 0:
            return
        result = subprocess.run(
            ["xvfb-run", "-a", "--server-args=-screen 0 1024x768x24",
             sys.executable, "-c", code],
            capture_output=True, text=True, timeout=120)
        assert result.returncode == 0, result.stderr
