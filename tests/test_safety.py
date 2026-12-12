"""Unit tests for the safety layer (runs on any OS)."""
from __future__ import annotations

from pathlib import Path

import pytest

from dp.safety import (assess_risk, is_probably_same_app,
                       looks_like_trusted_uninstaller, sanitize_component,
                       validate_target)


class TestSanitize:
    @pytest.mark.parametrize("raw,expected", [
        ("../../Windows", "Windows"),
        ("..\\..\\System32", "System32"),
        ("Foo: Bar", "Foo Bar"),
        ('bad<>name|?*', "badname"),
        ("  spaced  ", "spaced"),
        ("", ""),
        ("...", ""),
        ("..", ""),
    ])
    def test_sanitize(self, raw, expected):
        assert sanitize_component(raw) == expected

    def test_traversal_cannot_survive(self):
        assert ".." not in sanitize_component("a/../../b")
        assert "/" not in sanitize_component("a/b")


class TestValidateTarget:
    def test_inside_root_is_allowed(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        target, reason = validate_target(root, "leaf", allowed_roots=[tmp_path])
        assert target == root / "leaf"
        assert reason == ""

    def test_root_itself_is_refused(self, tmp_path):
        target, reason = validate_target(tmp_path, ".", allowed_roots=[tmp_path])
        assert target is None

    def test_escape_attempt_is_refused(self, tmp_path):
        root = tmp_path / "root"
        root.mkdir()
        target, reason = validate_target(root, "../outside", allowed_roots=[tmp_path])
        # sanitised to "outside" which stays inside the root — but must never escape
        assert target is None or root.resolve() in target.parents
        assert target is None or str(root) in str(target)

    def test_absolute_path_does_not_escape(self, tmp_path):
        target, _ = validate_target(tmp_path, "/etc/passwd", allowed_roots=[tmp_path])
        assert target is None or str(tmp_path) in str(target)

    def test_outside_allowed_roots_is_refused(self):
        target, reason = validate_target(Path("/definitely/not/allowed"), "x")
        assert target is None
        assert "allowed" in reason or "protected" in reason


class TestRisk:
    def test_plain_app_is_safe(self):
        result = assess_risk("7-Zip", "Igor Pavlov",
                             uninstall_string=r"C:\Program Files\7-Zip\Uninstall.exe")
        assert result.level == "safe"
        assert result.reasons == []

    @pytest.mark.parametrize("name,publisher", [
        ("NVIDIA Graphics Driver 560.94", "NVIDIA Corporation"),
        ("Realtek Audio Driver", "Realtek Semiconductor"),
        ("Intel(R) Chipset Device Software", "Intel Corporation"),
        ("Microsoft Visual C++ 2015-2022 Redistributable (x64)", "Microsoft Corporation"),
        ("Microsoft .NET Runtime 8.0", "Microsoft Corporation"),
    ])
    def test_drivers_and_runtimes_are_blocked(self, name, publisher):
        result = assess_risk(name, publisher, uninstall_string="x.exe")
        assert result.level == "block", result.reasons
        assert result.reasons

    def test_system_component_flag_blocks(self):
        result = assess_risk("Something", "Acme", system_component=True,
                             uninstall_string="x.exe")
        assert result.level == "block"

    def test_os_vendor_consumer_app_warns(self):
        result = assess_risk("Microsoft Teams", "Microsoft Corporation",
                             uninstall_string="x.exe")
        assert result.level in ("warn", "block")   # never silently "safe"

    def test_missing_uninstaller_never_safe(self):
        result = assess_risk("Mystery Tool", "Someone")
        assert result.level != "safe"


class TestUninstallerTrust:
    @pytest.mark.parametrize("cmd", [
        r'"C:\Program Files\7-Zip\Uninstall.exe"',
        r"C:\Program Files\App\unins000.exe",
        "MsiExec.exe /X{1234}",
        '"C:\\Program Files\\VLC\\uninstall.exe" --quiet',
    ])
    def test_trusted(self, cmd):
        assert looks_like_trusted_uninstaller(cmd)

    def test_untrusted(self):
        assert not looks_like_trusted_uninstaller("")
        assert not looks_like_trusted_uninstaller("rundll32.exe something")


class TestFolderMatching:
    def test_exact_match(self):
        ok, _ = is_probably_same_app("7-Zip", "7-Zip", "Igor Pavlov")
        assert ok

    def test_prefix_match(self):
        ok, _ = is_probably_same_app("VideoLAN", "VLC media player", "VideoLAN")
        assert ok

    def test_lookalike_rejected(self):
        ok, why = is_probably_same_app("Microsoft", "Firefox", "Mozilla")
        assert not ok
        assert why

    def test_short_name_rejected(self):
        ok, _ = is_probably_same_app("ab", "ab", "")
        assert not ok
