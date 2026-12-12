"""Logging setup: rotating file log + global exception hooks (fix H6)."""
from __future__ import annotations

import io
import logging
import logging.handlers
import sys
import traceback

from .config import APP_NAME, LOG_DIR

_LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)-18s | %(message)s"


def setup_logging(verbose: bool = False) -> logging.Logger:
    """Configure root logger once; safe to call multiple times."""
    root = logging.getLogger()
    if getattr(root, "_devil_purge_configured", False):
        return logging.getLogger("devilpurge")

    root.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter(_LOG_FORMAT)

    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(
            LOG_DIR / "devilpurge.log", maxBytes=1_000_000, backupCount=3,
            encoding="utf-8",
        )
        fh.setFormatter(fmt)
        root.addHandler(fh)
    except OSError:
        pass  # read-only location: file logging is best-effort

    # pythonw.exe / PyInstaller --windowed leaves sys.stderr as None; a
    # StreamHandler(None) would crash on the first log record.
    if sys.stderr is not None:
        ch = logging.StreamHandler(sys.stderr)
        ch.setFormatter(fmt)
        ch.setLevel(logging.DEBUG if verbose else logging.WARNING)
        root.addHandler(ch)

    _ensure_std_streams()
    _install_excepthooks()
    root._devil_purge_configured = True  # type: ignore[attr-defined]
    log = logging.getLogger("devilpurge")
    log.info("%s starting (python %s)", APP_NAME, sys.version.split()[0])
    return log


def _ensure_std_streams() -> None:
    """
    A windowed build (PyInstaller ``--windowed`` / pythonw) has
    ``sys.stdout is None`` and ``sys.stderr is None``.

    ``print()`` survives that, but ``logging.StreamHandler()`` with no
    arguments swallows the ``None`` at construction time and then raises on
    every record. Give both streams a harmless sink so no code path can die
    just because there is no console.
    """
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            setattr(sys, name, io.StringIO())


def _install_excepthooks() -> None:
    """Log unhandled exceptions instead of vanishing into a hidden console."""
    logger = logging.getLogger("devilpurge.crash")

    def _hook(exc_type, exc, tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        logger.critical("Unhandled exception:\n%s",
                        "".join(traceback.format_exception(exc_type, exc, tb)))
        try:  # try to tell the user, if Tk is alive
            from tkinter import messagebox
            messagebox.showerror(
                "Devil Purge — Unexpected error",
                f"{exc_type.__name__}: {exc}\n\n"
                f"Details were written to:\n{LOG_DIR / 'devilpurge.log'}",
            )
        except Exception:
            pass

    def _thread_hook(args):
        logger.critical(
            "Unhandled exception in thread %s:\n%s", args.thread,
            "".join(traceback.format_exception(args.exc_type, args.exc_value,
                                               args.exc_traceback)),
        )

    sys.excepthook = _hook
    try:
        import threading
        threading.excepthook = _thread_hook
    except Exception:
        pass
