"""
Minimal translation layer.

The safety rules and the log never change language (they must stay auditable),
but the visible labels of the window do. Bangla UI text is written as real
Unicode (no \\u escapes) so it stays readable in the source.
"""
from __future__ import annotations


LANG_EN = "en"

# Only one language ships. Kept as a tuple so --lang still validates.
LANGUAGES = (LANG_EN,)

STRING_TABLE: dict[str, dict[str, str]] = {
    LANG_EN: {
        "app_title": "Devil Purge  •  Guardian_X Pro",
        "search_hint": "Search apps…",
        "safe_only": "safe only",
        "refresh": "⟳  Refresh",
        "sizes": "⚖ Sizes",
        "status_ready": "Ready",
        "btn_cache": "🧹  CLEAN CACHE ONLY (keep the app)",
        "btn_uninstall": "🗑  UNINSTALL + DEEP CLEAN",
        "btn_preview": "📄  PREVIEW PLAN ONLY",
        "btn_backup": "🕘  RESTORE FROM BACKUP",
        "col_name": "Application",
        "col_publisher": "Publisher",
        "col_version": "Version",
        "col_size": "Disk usage",
        "col_source": "Source",
        "log_title": "ACTIVITY LOG",
        "options_title": "CLEAN OPTIONS",
        "selected_title": "SELECTED APP",
                "admin_badge": "● ADMIN",
        "limited_badge": "○ LIMITED · get admin",
        "guard_badge": "🛡 GUARD ON",
        "demo_badge": " DEMO DATA ",
        "status_apps": "apps",
        "status_showing": "showing",
        "status_total": "total",
        "status_measured": "measured",
        "status_estimates": "estimates only",
        "status_hint": "double-click a row for its plan",
    },
}

_current = LANG_EN


def detect_language(explicit: str | None = None) -> str:
    """Kept for API compatibility — the UI is English-only now."""
    return LANG_EN


def set_language(code: str) -> str:
    """Only English is available; anything else is ignored."""
    global _current
    _current = LANG_EN
    return _current


def current_language() -> str:
    return _current


def tr(key: str, default: str | None = None) -> str:
    """Translate ``key`` for the active language, falling back to English."""
    table = STRING_TABLE.get(_current, STRING_TABLE[LANG_EN])
    if key in table:
        return table[key]
    return default if default is not None else STRING_TABLE[LANG_EN].get(key, key)
