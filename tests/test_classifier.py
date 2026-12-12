"""Risk classification: what may be removed and what never may.

These cases came from a real question -- "can I uninstall the protected ones?"
-- and the first implementation over-blocked ordinary applications such as
Microsoft Teams and NVIDIA GeForce Experience.
"""
from __future__ import annotations

import pytest

from dp.safety import assess_risk

SOFTWARE = [
    # (name, publisher, install_location)
    ("Microsoft Teams", "Microsoft Corporation", r"C:\Users\me\AppData\Local\Microsoft\Teams"),
    ("Microsoft Office", "Microsoft Corporation", r"C:\Program Files\Microsoft Office"),
    ("Microsoft OneDrive", "Microsoft Corporation", r"C:\Program Files\OneDrive"),
    ("Visual Studio Code", "Microsoft Corporation", r"C:\Program Files\Microsoft VS Code"),
    ("Windows Terminal", "Microsoft Corporation", r"C:\Program Files\WindowsApps\Terminal"),
    ("NVIDIA GeForce Experience", "NVIDIA Corporation", r"C:\Program Files\NVIDIA"),
    ("AMD Ryzen Master", "Advanced Micro Devices", r"C:\Program Files\AMD"),
    ("Realtek Audio Console", "Realtek Semiconductor", r"C:\Program Files\Realtek"),
]

PROTECTED = [
    ("Microsoft Visual C++ 2015-2022 Redistributable (x64)", "Microsoft Corporation", True,
     r"C:\Program Files\Microsoft Visual Studio"),
    ("NVIDIA Graphics Driver 560.94", "NVIDIA Corporation", False,
     r"C:\Program Files\NVIDIA Corporation"),
    ("Windows Driver Package - Intel", "Intel", False, r"C:\Windows\System32"),
    ("Microsoft .NET Runtime", "Microsoft Corporation", False, r"C:\Program Files\dotnet"),
    ("Windows Defender", "Microsoft Corporation", False, r"C:\Program Files\Windows Defender"),
    ("Microsoft Edge WebView2 Runtime", "Microsoft Corporation", False,
     r"C:\Program Files (x86)\EdgeWebView"),
]

ORDINARY = [
    ("7-Zip", "Igor Pavlov", r"C:\Program Files\7-Zip"),
    ("Discord", "Discord Inc.", r"C:\Users\me\AppData\Local\Discord"),
    ("Steam", "Valve Corporation", r"C:\Program Files (x86)\Steam"),
    ("Google Chrome", "Google LLC", r"C:\Program Files\Google\Chrome"),
    ("Orbit Downloader", "Orbit", r"C:\Program Files\Orbit"),
]


class TestProtectedStayProtected:
    @pytest.mark.parametrize("name,publisher,syscomp,location", PROTECTED)
    def test_cannot_be_removed(self, name, publisher, syscomp, location):
        result = assess_risk(name, publisher, syscomp, location, "uninstall.exe")
        assert result.level == "block", f"{name} must stay protected"
        assert result.reasons


class TestRealSoftwareIsRemovable:
    @pytest.mark.parametrize("name,publisher,location", SOFTWARE)
    def test_not_blocked(self, name, publisher, location):
        result = assess_risk(name, publisher, False, location, "uninstall.exe")
        assert result.level != "block", (
            f"{name} is an ordinary app; blocking it makes Devil Purge useless")
        assert result.level == "warn", "vendor/Microsoft apps still deserve a caution"

    @pytest.mark.parametrize("name,publisher,location", ORDINARY)
    def test_plain_apps_are_safe(self, name, publisher, location):
        result = assess_risk(name, publisher, False, location, "uninstall.exe")
        assert result.level == "safe", f"{name} should be SAFE, got {result.level}"


class TestVendorNamesDoNotLeak:
    """A bare vendor name in the *publisher* must not mark the app as a driver."""

    def test_intel_vendor_alone_is_not_a_driver(self):
        result = assess_risk("Intel Extreme Tuning Utility", "Intel",
                             False, r"C:\Program Files\Intel", "u.exe")
        assert result.level == "warn"

    def test_driver_update_utility_is_blocked(self):
        result = assess_risk("Intel Driver & Support Assistant", "Intel",
                             False, r"C:\Program Files\Intel", "u.exe")
        assert result.level == "block"
        assert "driver" in result.reasons[0]

    def test_word_boundaries(self):
        # "intel" must not match inside "Orbit" / "Satellite"
        result = assess_risk("Satellite Toolbar", "Orbit", False,
                             r"C:\Program Files\Satellite", "u.exe")
        assert result.level == "safe"

    def test_edge_webview2_is_not_an_everyday_app(self):
        result = assess_risk("Microsoft Edge WebView2 Runtime",
                             "Microsoft Corporation", False,
                             r"C:\Program Files (x86)\EdgeWebView", "u.exe")
        assert result.level == "block", (
            "hundreds of apps embed WebView2; removing it breaks them")
