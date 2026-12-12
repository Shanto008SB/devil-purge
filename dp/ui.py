"""
Main window: search, list, detail panel, options, activity log, status bar.

Structural fixes vs v1:
  * one class, but every panel is a method with no hidden global state
  * selection identity is tied to the record object (M4: no dir() hacks)
  * preview → confirm → execute → verify → report flow (H4 / H3)
  * buttons lock while a purge is running (H5)
  * admin state is explicit and dangerous steps are disabled without it (M7)
"""
from __future__ import annotations

import logging
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from . import cleaner, scanner, sizereport, winapi
from .config import (APP_NAME, APP_USER_MODEL_ID, BACKUP_DIR, EDITION,
                     LOG_DIR, MAX_LOG_LINES, PALETTE, RISK_COLOR, VERSION,
                     CleanOptions, icon_path)
from .i18n import detect_language, set_language, tr
from .sizing import SizeCache, human_record_size, human_size
from .executor import Executor, ExecutionReport
from .planner import build_plan
from .widgets import (PillButton, RiskBadge, SplashScreen, Tooltip,
                      style_treeview)

log = logging.getLogger("devilpurge.ui")

COLUMNS = ("sn", "risk", "name", "publisher", "version", "source", "size")


def risk_text(record) -> str:
    """Risk column text — Windows inbox packages say so instead of "WARN"."""
    from .scanner import is_system_store_app
    if is_system_store_app(record):
        return "SYSTEM"
    return (record.risk or "safe").upper()


def source_label(record) -> str:
    """Where this entry came from — registry, Microsoft Store or winget."""
    source = (getattr(record, "source", "") or "registry").lower()
    return {"store": "Store", "winget": "winget", "registry": "Registry"}.get(
        source, source.title())


def ui_font(size: int = 10, weight: str = "normal") -> tuple:
    """
    The one font used across the window.

    English-only UI, so a monospaced font is fine and keeps the columns of the
    activity log and the risk badges aligned.
    """
    return ("Consolas", size, weight)


class DevilPurgeUI(tk.Tk):
    def _apply_dark_frame(self) -> None:
        """
        Blend the native title bar into the dark theme.

        The window uses Windows' own frame (minimise / maximise / close), so a
        light-mode Windows paints it white on top of a near-black app. Ask DWM
        for the dark variant instead of removing the frame.
        """
        try:
            self.update_idletasks()
            handle = int(self.winfo_id())
        except (tk.TclError, ValueError):
            return
        if winapi.force_dark_frame(handle):
            log.debug("dark title bar applied")
            # Force a frame repaint so the change is visible immediately.
            # Windows only repaints the caption when the window is resized or
            # hidden/shown again. Nudge it once so the dark frame appears
            # without the user having to minimise the window.
            def _repaint():
                try:
                    self.update_idletasks()
                    self.wm_attributes("-alpha", 0.0)
                    self.wm_attributes("-alpha", 1.0)
                except tk.TclError:
                    pass
            self.after(120, _repaint)
        else:
            log.debug("dark title bar not supported on this build")

    def _apply_window_icon(self) -> None:
        """
        Put OUR icon on the window — title bar, taskbar, Alt-Tab.

        tkinter defaults to the Tk feather, so an installed app would look
        anonymous in the taskbar while its shortcut and Add/Remove Programs
        entry show the devil emblem. Order matters: window icon first (works
        on every platform), then the Windows-only process identity.
        """
        winapi.set_app_user_model_id(APP_USER_MODEL_ID)
        icon = icon_path()
        if icon is None:
            log.debug("no icon file bundled — keeping the toolkit default")
            return
        try:
            # A multi-size .ico is understood natively by Tk on Windows.
            self.iconbitmap(default=str(icon))
        except tk.TclError:
            pass
        try:
            # PNG fallback (also what X11/Linux builds use).
            from PIL import Image, ImageTk
            image = Image.open(icon)
            image.load()
            self._icon_photo = ImageTk.PhotoImage(image)
            self.iconphoto(True, self._icon_photo)
        except Exception:
            pass
        # Make native dialogs (messagebox/askyesno) inherit it too.
        try:
            self.update_idletasks()
            winapi.set_default_window_icon(icon)
        except Exception:
            pass

    def __init__(self, demo: bool = False, lang: str | None = None,
                 admin_hint: bool = False):
        """:param admin_hint: the user asked for elevation but it was declined —
        say so once instead of silently running in limited mode."""
        super().__init__()
        self.withdraw()
        self._admin_hint = admin_hint
        set_language(lang or detect_language())
        self.title(f"{APP_NAME}  •  {EDITION}  v{VERSION}")
        self.geometry("1280x800")
        self.minsize(1180, 660)
        self.configure(bg=PALETTE["bg"])
        self._apply_window_icon()

        self._demo = demo
        self._apps = []
        self._visible = []
        self._selected = None
        self._running = False
        self._sort_col: str | None = None
        self._sort_desc = False
        self._clean_opts = CleanOptions()
        self._executor: Executor | None = None
        self._worker: threading.Thread | None = None
        self._admin = winapi.is_admin()
        self._size_cache = SizeCache()
        self._measuring = False
        self._size_cancel = threading.Event()

        style_treeview(self, ui_font(10))
        self._build_ui()
        from .config import WALLPAPER
        SplashScreen(self, on_done=self._after_splash,
                     wallpaper=WALLPAPER if WALLPAPER.exists() else None)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ──────────────────────────────────────────────────────────────
    #  Layout
    # ──────────────────────────────────────────────────────────────
    def _build_ui(self):
        self._build_header()
        tk.Frame(self, bg=PALETTE["accent"], height=2).pack(fill="x")
        body = tk.Frame(self, bg=PALETTE["bg"])
        body.pack(fill="both", expand=True, padx=14, pady=10)

        left = tk.Frame(body, bg=PALETTE["bg"])
        # side="right" FIRST for the fixed panel, so a narrow window shrinks the
        # tree instead of cutting the buttons/panel off (that clipped area is
        # what the user saw as a blank/white strip on the right).
        left.pack(side="left", fill="both", expand=True)
        self._build_search(left)
        self._build_tree(left)

        tk.Frame(body, bg=PALETTE["border"], width=1).pack(side="left", fill="y", padx=8)

        right = tk.Frame(body, bg=PALETTE["bg"], width=396)
        right.pack(side="right", fill="y")
        right.pack_propagate(False)
        right.pack_propagate(False)
        self._build_detail(right)
        self._build_options(right)
        self._build_actions(right)
        self._build_log(right)

        self._build_statusbar()

    def _build_header(self):
        header = tk.Frame(self, bg=PALETTE["surface"], height=58)
        self._header = header
        header.pack(fill="x")
        header.pack_propagate(False)
        self._title_lbl = tk.Label(header, text="💀  DEVIL PURGE",
                                   font=ui_font(17, "bold"),
                                   fg=PALETTE["accent"], bg=PALETTE["surface"])
        self._title_lbl.pack(side="left", padx=(18, 10), pady=12)
        tk.Label(header, text=EDITION, font=("Consolas", 10),
                 fg=PALETTE["muted"], bg=PALETTE["surface"]).pack(side="left", pady=20)

        admin_text = (tr("admin_badge") if self._admin
                      else tr("limited_badge"))
        admin_colour = PALETTE["success"] if self._admin else PALETTE["warning"]
        self._guard_badge = tk.Label(
            header, text=tr("guard_badge"), font=("Consolas", 9, "bold"),
            fg=PALETTE["bg"], bg=PALETTE["success"])
        self._guard_badge.pack(side="left", padx=(18, 0), pady=19)
        Tooltip(self._guard_badge,
                "Kill-switch active. Windows, System32, drivers, Desktop/Documents, "
                "AppData, temp, Common Files and registry branches outside "
                "Add/Remove Programs are refused — even if a plan asks for them.")

        # Live step indicator. A restore point can take a minute, during which
        # the Activity Log shows nothing new and the app "looks stuck". This
        # label always says which step is running, and Cancel can stop the run
        # even while a child process is still working.
        self._step_var = tk.StringVar(value="")
        self._step_lbl = tk.Label(header, textvariable=self._step_var,
                                  font=("Consolas", 9), fg=PALETTE["teal"],
                                  bg=PALETTE["surface"])
        self._cancel_btn = PillButton(header, "✕ Cancel", self._cancel_purge,
                                      "#4a1a1a", fg="#ff6b6b",
                                      font=("Consolas", 9, "bold"))

        self._admin_badge = tk.Label(header, text=admin_text,
                                     font=("Consolas", 9, "bold"), fg=admin_colour,
                                     bg=("#3a2f12" if not self._admin
                                         else PALETTE["surface"]))
        self._admin_badge.pack(side="right", padx=(0, 18))
        # Order on screen (right to left): badge, current step, Cancel button.
        self._step_lbl.pack(side="right", padx=(0, 16), before=self._admin_badge)
        if not self._admin:
            # Without this the user had no way to gain admin rights from the
            # UI at all: the badge was decoration and full purge was
            # unreachable. Clicking it re-launches the app elevated.
            self._admin_badge.configure(cursor="hand2")
            self._admin_badge.bind("<Button-1>", lambda _e: self._safe_elevate())
            self._admin_badge.bind("<Enter>", lambda _e: self._admin_badge.configure(
                fg=PALETTE["warning"], bg=PALETTE["surface"]))
            self._admin_badge.bind("<Leave>", lambda _e: self._admin_badge.configure(
                fg=PALETTE["warning"], bg="#3a2f12"))
        Tooltip(self._admin_badge,
                "Administrator: full cleanup available."
                if self._admin else
                "Running without elevation: HKLM entries, services and driver keys "
                "are read-only.\n\nClick this badge to restart with administrator "
                "rights (or close the app and use 'Run as administrator').")

        self._demo_badge = tk.Label(header, text=tr("demo_badge"),
                                    font=("Consolas", 8, "bold"),
                                    fg=PALETTE["bg"], bg=PALETTE["teal"])

    def _build_search(self, parent):
        bar = tk.Frame(parent, bg=PALETTE["bg"])
        bar.pack(fill="x", pady=(0, 8))

        # Right-hand controls are packed FIRST so the entry cannot grow over them.
        self._refresh_btn = PillButton(bar, "⟳  Refresh", self._start_scan,
                                       PALETTE["card"], fg=PALETTE["teal"],
                                       font=("Consolas", 9, "bold"))
        self._refresh_btn.pack(side="right", ipady=6, ipadx=10)

        self._size_btn = PillButton(bar, "⚖ Sizes", self._start_measure,
                                    PALETTE["card"], fg=PALETTE["teal"],
                                    font=("Consolas", 9, "bold"))
        self._size_btn.pack(side="right", ipady=6, ipadx=10, padx=(0, 8))
        Tooltip(self._size_btn,
                "Measure how much disk space each application really uses "
                "(install folder + per-user leftovers). Cached for 7 days.")

        self._safe_only = tk.BooleanVar(value=False)
        tk.Checkbutton(
            bar, text=tr("safe_only"), variable=self._safe_only,
            command=self._refresh_table, font=("Consolas", 9),
            fg=PALETTE["muted"], bg=PALETTE["bg"], selectcolor=PALETTE["surface"],
            activebackground=PALETTE["bg"], activeforeground=PALETTE["teal"],
            bd=0, highlightthickness=0,
        ).pack(side="right", padx=(0, 14))

        tk.Label(bar, text="🔍", font=("Consolas", 11), fg=PALETTE["muted"],
                 bg=PALETTE["bg"]).pack(side="left")

        self._hide_system = tk.BooleanVar(value=True)
        tk.Checkbutton(
            bar, text="hide Windows packages", variable=self._hide_system,
            command=self._refresh_table,
            font=("Consolas", 9), fg=PALETTE["muted"], bg=PALETTE["bg"],
            selectcolor=PALETTE["surface"], activebackground=PALETTE["bg"],
            activeforeground=PALETTE["teal"], bd=0, highlightthickness=0,
        ).pack(side="right", padx=(0, 14))

        self._search_var = tk.StringVar()
        self._search_var.trace_add("write", lambda *_: self._refresh_table())
        tk.Entry(bar, textvariable=self._search_var, font=("Consolas", 11),
                 bg=PALETTE["surface"], fg=PALETTE["text"],
                 insertbackground=PALETTE["accent"], relief="flat", bd=0,
                 highlightthickness=1, highlightbackground=PALETTE["border"],
                 highlightcolor=PALETTE["accent"],
                 ).pack(side="left", fill="x", expand=True, ipady=7, padx=(8, 6))

    def _build_tree(self, parent):
        frame = tk.Frame(parent, bg=PALETTE["card"],
                         highlightbackground=PALETTE["border"], highlightthickness=1)
        frame.pack(fill="both", expand=True)

        self._tree = ttk.Treeview(frame, columns=COLUMNS, show="headings",
                                  selectmode="browse", style="Custom.Treeview")
        headings = {
            "sn": ("#", 44, "center"),
            "risk": ("Risk", 84, "w"),
            "name": (tr("col_name"), 206, "w"),
            "publisher": (tr("col_publisher"), 172, "w"),
            "version": (tr("col_version"), 92, "w"),
            "source": (tr("col_source"), 86, "center"),
            "size": (tr("col_size"), 96, "e"),
        }
        for col, (text, width, anchor) in headings.items():
            self._tree.heading(col, text=text,
                               command=lambda c=col: self._sort_by(c))
            self._tree.column(col, width=width, minwidth=40, anchor=anchor)

        # Risk-coloured *background* tints only; text colour stays theme-driven so
        # a selected row is always readable (tag foreground would win over the
        # selected-state style map).
        self._tree.tag_configure("block", background="#241318")
        self._tree.tag_configure("warn", background="#241d14")

        scroll = ttk.Scrollbar(frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=scroll.set)
        self._tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self._tree.bind("<<TreeviewSelect>>", self._on_select)
        self._tree.bind("<Double-1>", lambda _e: self._open_preview())

        self._stats = tk.Label(parent, text="Apps: –", font=("Consolas", 9),
                               fg=PALETTE["muted"], bg=PALETTE["bg"], anchor="w")
        self._stats.pack(fill="x", pady=(4, 0))

    def _section_label(self, parent, key: str, **pack_kwargs) -> tk.Label:
        label = tk.Label(parent, text=tr(key).upper(), font=ui_font(8, "bold"),
                         fg=PALETTE["muted"], bg=PALETTE.get("bg"), anchor="w")
        label._dp_i18n_key = key
        label.pack(**pack_kwargs)
        return label

    def _build_detail(self, parent):
        frame = tk.Frame(parent, bg=PALETTE["card"],
                         highlightbackground=PALETTE["border"], highlightthickness=1)
        frame.pack(fill="x", pady=(0, 8))

        top = tk.Frame(frame, bg=PALETTE["card"])
        top.pack(fill="x", padx=12, pady=(8, 0))
        selected_lbl = tk.Label(top, text=tr("selected_title").upper(),
                                font=ui_font(8, "bold"), fg=PALETTE["muted"],
                                bg=PALETTE["card"])
        selected_lbl._dp_i18n_key = "selected_title"
        selected_lbl.pack(side="left")
        self._risk_badge = RiskBadge(top, "safe")
        self._risk_badge.pack(side="right")

        self._detail_name = tk.Label(frame, text="—", font=ui_font(12, "bold"),
                                     fg=PALETTE["accent"], bg=PALETTE["card"],
                                     anchor="w", wraplength=360, justify="left")
        self._detail_name.pack(fill="x", padx=12, pady=(4, 0))

        self._detail_meta = tk.Label(frame, text="Select an application",
                                     font=ui_font(9), fg=PALETTE["muted"],
                                     bg=PALETTE["card"], anchor="w", justify="left",
                                     wraplength=360)
        self._detail_meta.pack(fill="x", padx=12)

        self._detail_why = tk.Label(frame, text="", font=("Consolas", 9),
                                    fg=PALETTE["warning"], bg=PALETTE["card"],
                                    anchor="w", justify="left", wraplength=340)
        self._detail_why.pack(fill="x", padx=12, pady=(2, 8))

    def _build_options(self, parent):
        frame = tk.Frame(parent, bg=PALETTE["card"],
                         highlightbackground=PALETTE["border"], highlightthickness=1)
        frame.pack(fill="x", pady=(0, 8))
        options_lbl = tk.Label(frame, text=tr("options_title").upper(),
                               font=ui_font(8, "bold"), fg=PALETTE["muted"],
                               bg=PALETTE["card"])
        options_lbl._dp_i18n_key = "options_title"
        options_lbl.pack(anchor="w", padx=12, pady=(8, 2))

        grid = tk.Frame(frame, bg=PALETTE["card"])
        grid.pack(fill="x", padx=12, pady=(0, 8))

        self._opt_vars: dict[str, tk.BooleanVar] = {}
        self._opt_widgets: dict[str, tk.Checkbutton] = {}
        # (key, short label, tooltip, is_advanced)
        entries = [
            ("restore_point", "Restore pt.", "Creates a System Restore checkpoint "
             "before any change — your undo button.", False),
            ("delete_folders", "Folders", "Removes install folders that provably "
             "belong to this app. Off = report only.", False),
            ("clean_registry", "Registry", "Backs the key up to .reg, then recursively "
             "deletes the Add/Remove Programs entry.", False),
            ("clean_startup", "Startup", "Run/RunOnce values that point at this app.",
             False),
            ("clean_temp", "Temp", "Only %TEMP%\\DevilPurge_* files older than 7 "
             "days — never other apps' temp data.", False),
            ("force", "--force ⚠", "Skips the vendor's own safety checks. Leave off "
             "unless you know why.", True),
            ("clean_tasks", "Tasks ⚠", "Deletes scheduled tasks whose name matches "
             "the app.", True),
            ("clean_services", "Services ⚠", "Deletes matching services. Power-user "
             "only — can destabilise drivers.", True),
            ("dry_run", "Dry run", "Runs the whole flow and reports what would happen "
             "without touching anything.", False),
        ]
        grid.columnconfigure(0, weight=1, uniform="opt")
        grid.columnconfigure(1, weight=1, uniform="opt")
        for index, (key, label, tip, advanced) in enumerate(entries):
            var = tk.BooleanVar(value=getattr(self._clean_opts, key))
            self._opt_vars[key] = var
            chk = tk.Checkbutton(
                grid, text=label, variable=var, font=("Consolas", 8),
                fg=PALETTE["warning"] if advanced else PALETTE["text"],
                bg=PALETTE["card"], selectcolor=PALETTE["surface"],
                activebackground=PALETTE["card"], activeforeground=PALETTE["teal"],
                bd=0, highlightthickness=0, anchor="w", padx=0,
                command=lambda k=key: self._on_option_toggle(k),
            )
            chk.grid(row=index // 2, column=index % 2, sticky="w", padx=(0, 4), pady=0)
            self._opt_widgets[key] = chk
            Tooltip(chk, tip)

    def _build_actions(self, parent):
        frame = tk.Frame(parent, bg=PALETTE["bg"])
        frame.pack(fill="x", pady=(0, 8))
        self._action_buttons: list[tk.Button] = []

        specs = [
            (tr("btn_cache"), PALETTE["teal"], self._open_cache_clean),
            (tr("btn_uninstall"), PALETTE["accent"], self._open_preview),
            (tr("btn_preview"), PALETTE["teal"],
             lambda: self._open_preview(execute=False)),
            (tr("btn_backup"), PALETTE["muted"], self._show_backups),
        ]
        for text, colour, command in specs:
            button = PillButton(frame, text, command, colour, font=ui_font(10, "bold"))
            button.pack(fill="x", pady=2, ipady=8)
            self._action_buttons.append(button)

    def _build_log(self, parent):
        self._section_label(parent, "log_title", fill="x", pady=(0, 3))

        frame = tk.Frame(parent, bg=PALETTE["log_bg"],
                         highlightbackground=PALETTE["border"], highlightthickness=1)
        frame.pack(fill="both", expand=True)
        self._log = tk.Text(frame, font=ui_font(9), bg=PALETTE["log_bg"],
                            fg=PALETTE["text"], insertbackground=PALETTE["accent"],
                            relief="flat", bd=6, wrap="word", state="disabled")
        scroll = ttk.Scrollbar(frame, command=self._log.yview)
        self._log.configure(yscrollcommand=scroll.set)
        self._log.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        for tag, colour in (("ok", PALETTE["success"]), ("warn", PALETTE["warning"]),
                            ("err", PALETTE["danger"]), ("info", PALETTE["teal"]),
                            ("muted", PALETTE["muted"])):
            self._log.tag_config(tag, foreground=colour)
        self._log.tag_config("heading", foreground=PALETTE["accent"],
                             font=("Consolas", 9, "bold"))

    def _build_statusbar(self):
        bar = tk.Frame(self, bg=PALETTE["surface"], height=28)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)
        self._status_var = tk.StringVar(value="Ready")
        tk.Label(bar, textvariable=self._status_var, font=("Consolas", 9),
                 fg=PALETTE["muted"], bg=PALETTE["surface"]).pack(side="left", padx=12)
        self._progress = ttk.Progressbar(bar, style="Accent.Horizontal.TProgressbar",
                                         mode="determinate", maximum=100, length=160)
        self._progress.pack(side="right", padx=12, pady=9)
        PillButton(bar, "log", lambda: winapi.open_path(LOG_DIR), PALETTE["card"],
                   fg=PALETTE["muted"], font=("Consolas", 8)
                   ).pack(side="right", ipady=3, ipadx=8, pady=4)
        PillButton(bar, "backups", lambda: self._show_backups(), PALETTE["card"],
                   fg=PALETTE["muted"], font=("Consolas", 8)
                   ).pack(side="right", ipady=3, ipadx=8, pady=4)

    # ──────────────────────────────────────────────────────────────
    #  Lifecycle
    # ──────────────────────────────────────────────────────────────
    def _after_splash(self):
        self.deiconify()
        self.lift()
        self.focus_force()
        self._apply_dark_frame()
        if self._demo:
            self._demo_badge.pack(side="right", padx=(0, 10))
        self._log_write("Safety-first: every purge is previewed and backed up.", "muted")
        self._log_write("Kill-switch ON: protected system paths are refused.", "ok")
        self._apply_admin_policy()
        # No automatic UAC prompt: a surprise dialog at startup (and a second
        # one when the badge was clicked) is exactly what made "get admin" feel
        # broken. Elevation happens only when the user clicks the badge.
        self._start_scan()

    def _apply_admin_policy(self):
        """Dangerous options are disabled (not silently ignored) without admin."""
        if self._admin:
            return
        self._log_write(
            "Running in LIMITED mode (no administrator rights). "
            "Uninstalling apps, cleaning caches and reading the inventory all "
            "work. Only machine-wide registry keys, Windows services and "
            "Program Files folders are locked. Click the LIMITED badge at the "
            "top right to restart with admin rights.", "warn")
        for key in ("clean_services", "clean_tasks"):
            var = self._opt_vars.get(key)
            if var is not None:
                var.set(False)
                setattr(self._clean_opts, key, False)
            widget = self._opt_widgets.get(key)
            if widget is not None:
                # Disable the checkbox itself: unchecking alone would let the
                # user re-tick a step that cannot work without elevation.
                widget.configure(state="disabled", fg=PALETTE["muted"],
                                 text=widget.cget("text"))
                Tooltip(widget,
                        "Needs administrator rights — restart the app with "
                        "'Run as administrator' to enable this.")

    def _notify_elevation_declined(self):
        """Tell the user once, instead of letting them wonder why steps fail."""
        if not self._admin_hint or self._admin:
            return
        self._log_write(
            "Started without administrator rights (UAC was declined or not "
            "available). HKLM entries, services and Program Files folders are "
            "read-only — click the LIMITED badge to retry.", "warn")

    def _safe_elevate(self):
        """
        Click handler that can never fail silently.

        The badge used to call _offer_elevation() directly: if anything inside
        raised (or the elevated child died on start-up) Tk swallowed the
        exception and the button simply "did nothing". Every path now writes a
        line to the activity log, so the user always sees what happened.
        """
        self._log_write("Get admin clicked — asking for administrator rights…",
                        "heading")
        self._status_var.set("Requesting administrator rights…")
        try:
            self._offer_elevation()
        except Exception as exc:
            log.exception("elevation request failed")
            self._log_write(f"Get admin failed: {exc}", "err")
            messagebox.showerror(
                "Could not request administrator rights",
                f"Unexpected error:\n{exc}\n\n"
                "You can still elevate manually:\n"
                f"{self._manual_elevation_hint()}")
        finally:
            self._status_var.set(f"{len(self._apps)} applications")

    def _offer_elevation(self):
        if self._demo:
            messagebox.showinfo(
                "Demo mode",
                "Demo mode never touches the system, so administrator rights "
                "are not needed here.")
            return
        if not winapi.IS_WINDOWS:
            messagebox.showinfo("Administrator rights",
                                "Elevation is only available on Windows.")
            return
        answer = messagebox.askyesno(
            "Administrator rights",
            "Devil Purge is currently running in LIMITED mode.\n\n"
            "Everything below already works without admin:\n"
            "  ✔ list installed apps and their disk usage\n"
            "  ✔ run each app's own uninstaller\n"
            "  ✔ clean caches, logs and temp folders\n"
            "  ✔ back up and restore registry keys\n\n"
            "Administrator rights are only needed for:\n"
            "  • machine-wide (HKLM) uninstall entries\n"
            "  • Windows services / scheduled tasks\n"
            "  • folders inside Program Files\n\n"
            "Restart with administrator rights now?\n"
            "(The app closes and reopens; nothing is uninstalled.)"
        )
        if not answer:
            return
        if winapi.is_admin():
            messagebox.showinfo(
                "Already an administrator",
                "Devil Purge is already running with administrator rights.")
            return

        # Free the single-instance mutex first: the elevated child must be able
        # to take it, otherwise it exits immediately with "already running".
        self._log_write("Relaunching with administrator rights…", "ok")
        winapi.release_single_instance()

        ok, message = winapi.relaunch_self_elevated()
        if ok:
            log.info("user requested elevation; handing over to a new instance")
            # Prove the handover in the log before this window closes; if the
            # elevated copy fails to appear the user still has a record.
            self._log_write(f"Elevation started ({message}). This window will "
                            "close and a new window should open as ADMIN.", "ok")
            self._status_var.set("Elevated window opening…")
            self.update_idletasks()
            # Stop the indeterminate progress bar first: it schedules itself
            # with after(), and a pending callback on a destroyed widget makes
            # Tk print a traceback to stderr while the window closes.
            try:
                self._progress.stop()
            except tk.TclError:
                pass
            self.destroy()
        else:
            # Handover failed: take the lock back so this window keeps working
            # and a second copy cannot start behind our back.
            winapi.restore_single_instance()
            self._log_write(f"Elevation did not start: {message}", "err")
            # Give the user a way forward instead of "it does nothing".
            manual = (self._manual_elevation_hint())
            messagebox.showwarning(
                "Elevation did not start",
                f"{message}\n\n"
                "You can still elevate manually:\n"
                f"{manual}\n\n"
                "Close Devil Purge, then use the method above. Everything except "
                "machine-wide registry keys, services and Program Files folders "
                "already works in limited mode.")

    @staticmethod
    def _manual_elevation_hint() -> str:
        """Concrete instructions for the build the user is actually running."""
        if getattr(sys, "frozen", False):
            exe = Path(sys.executable)
            return (f"  • Right-click {exe.name} -> 'Run as administrator'\n"
                    f"  • or Start Menu -> Devil Purge -> right-click -> "
                    f"'Run as administrator'")
        return ("  • Open a terminal and run:  python \""
                f"{Path(sys.argv[0]).name}\" --elevate")

    def _cancel_purge(self):
        """
        Stop the current run.

        The executor can only stop between steps, so a long restore point or a
        vendor uninstaller would otherwise lock the UI with no way out. This
        marks the run cancelled, tells the user the current step must finish,
        and re-enables the window when the run really ends.
        """
        if not self._running:
            return
        if self._executor is not None:
            self._executor.cancel()
        self._step_var.set("Cancelling after this step…")
        self._log_write(
            "Cancel requested. The step that is running now (for example a "
            "restore point) has to finish first; remaining steps will be "
            "skipped.", "warn")
        if self._worker is not None and not self._worker.is_alive():
            self._set_busy(False, "Cancelled")

    def _on_close(self):
        if self._running:
            if not messagebox.askyesno("Purge running",
                                       "A purge is still running. Stop it and exit?"):
                return
            if self._executor:
                self._executor.cancel()
        self.destroy()

    # ──────────────────────────────────────────────────────────────
    #  Logging / status helpers
    # ──────────────────────────────────────────────────────────────
    def _log_write(self, message: str, tag: str = "info"):
        import time
        self._log.configure(state="normal")
        self._log.insert("end", f"[{time.strftime('%H:%M:%S')}] {message}\n", tag)
        lines = int(self._log.index("end-1c").split(".")[0])
        if lines > MAX_LOG_LINES:
            self._log.delete("1.0", f"{lines - MAX_LOG_LINES}.0")
        self._log.see("end")
        self._log.configure(state="disabled")
        log.log(logging.ERROR if tag == "err" else
                logging.WARNING if tag == "warn" else logging.INFO, message)

    def _emit(self, message: str, tag: str = "info"):
        """Thread-safe log writer for worker threads."""
        self.after(0, self._log_write, message, tag)
        # Mirror the current step in the header so a slow action (a restore
        # point, a vendor uninstaller) never looks like a frozen window.
        if tag == "info" and message.startswith("Step "):
            self.after(0, self._step_var.set, message.split("›")[-1].strip())

    def _show_step(self, text: str) -> None:
        """Public hook for the executor's step callback (thread-safe)."""
        self.after(0, self._step_var.set, text)

    def _set_status(self, text: str):
        self.after(0, self._status_var.set, text)

    def _set_progress(self, pct: int):
        self.after(0, self._progress.configure, {"value": max(0, min(100, pct))})

    def _set_busy(self, busy: bool, label: str = ""):
        self._running = busy
        # The Cancel button only exists while something is running.
        try:
            if busy:
                self._cancel_btn.pack(side="right", padx=(0, 10), pady=16,
                                      before=self._step_lbl)
            else:
                self._cancel_btn.pack_forget()
                self._step_var.set("")
        except tk.TclError:
            pass
        state = "disabled" if busy else "normal"
        for button in self._action_buttons:
            button.configure(state=state)
        self._refresh_btn.configure(state=state)
        if not self._measuring:
            self._size_btn.configure(state=state)
        if label:
            self._set_status(label)

    # ──────────────────────────────────────────────────────────────
    #  Scanning
    # ──────────────────────────────────────────────────────────────
    def _start_scan(self):
        if self._running:
            return
        self._log_write("Scanning installed applications…", "heading")
        self._set_busy(True, "Scanning…")
        self._progress.configure(mode="indeterminate")
        self._progress.start(12)
        threading.Thread(target=self._scan_worker, daemon=True).start()

    def _scan_worker(self):
        try:
            apps = scanner.scan(demo=self._demo)
        except Exception as exc:
            log.exception("scan failed")
            self._emit(f"Scan failed: {exc}", "err")
            self.after(0, self._finish_scan, [])
            return
        self.after(0, self._finish_scan, apps)

    def _finish_scan(self, apps):
        self._apps = apps
        self._selected = None
        self._progress.stop()
        self._progress.configure(mode="determinate", value=0)
        self._set_busy(False, f"{len(apps)} applications")
        if not self._admin:
            self._status_var.set(
                f"{len(apps)} applications  •  LIMITED mode (click the badge to "
                "get admin rights)")
        self._refresh_table()
        counts = scanner.count_by_risk(apps)
        self._log_write(
            f"Scan complete — {len(apps)} apps "
            f"({counts['safe']} safe, {counts['warn']} caution, {counts['block']} protected).",
            "ok")
        self._notify_elevation_declined()

    # ──────────────────────────────────────────────────────────────
    #  Disk usage measurement
    # ──────────────────────────────────────────────────────────────
    def _start_measure(self):
        if self._measuring or not self._apps:
            return
        self._measuring = True
        self._size_cancel.clear()
        self._size_btn.configure(state="disabled", text="⚖ measuring…")
        self._progress.configure(mode="indeterminate")
        self._progress.start(12)
        self._set_status("Measuring disk usage…")
        self._log_write("Measuring disk usage for every application "
                        "(cached for 7 days)…", "heading")
        threading.Thread(target=self._measure_worker, daemon=True).start()

    def _measure_worker(self):
        try:
            measured = scanner.measure_records(
                self._apps, cache=self._size_cache,
                emit=self._emit, cancel=self._size_cancel.is_set)
            self.after(0, self._measure_done, measured)
        except Exception as exc:
            log.exception("measurement failed")
            self._emit(f"Measurement failed: {exc}", "err")
            self.after(0, self._measure_failed)

    def _measure_done(self, measured):
        self._measuring = False
        self._size_btn.configure(state="normal", text="⚖ Sizes")
        self._progress.stop()
        self._progress.configure(mode="determinate", value=0)
        self._refresh_table()
        total = sum(r.size_bytes for r in self._apps)
        self._log_write(f"Measured {measured} app(s) — total {human_size(total)}.", "ok")
        self._set_status(f"{human_size(total)} tracked across {len(self._apps)} apps")
        self._show_size_summary()

    def _measure_failed(self):
        self._measuring = False
        self._size_btn.configure(state="normal", text="⚖ Sizes")
        self._progress.stop()
        self._progress.configure(mode="determinate", value=0)

    def _show_size_summary(self):
        from .report import SizeSummaryDialog
        SizeSummaryDialog(self, self._apps, on_export=self._export_sizes)

    def _export_sizes(self, fmt: str):
        from tkinter import filedialog
        ext = ".csv" if fmt == "csv" else ".json"
        path = filedialog.asksaveasfilename(
            title="Save disk usage report",
            defaultextension=ext,
            initialfile=f"devil_purge_sizes{ext}",
            filetypes=[("CSV", "*.csv")] if fmt == "csv" else [("JSON", "*.json")])
        if not path:
            return
        rows = sizereport.build_rows(self._apps)
        if fmt == "csv":
            saved = sizereport.export_csv(rows, Path(path))
        else:
            saved = sizereport.export_json(
                rows, Path(path),
                {"total_bytes": sum(r.size_bytes for r in self._apps)})
        self._log_write(f"Size report exported: {saved}", "ok")
        messagebox.showinfo("Report saved", f"Saved to:\n{saved}")

    # ──────────────────────────────────────────────────────────────
    #  Table
    # ──────────────────────────────────────────────────────────────
    def _refresh_table(self):
        records = scanner.filter_records(self._apps, self._search_var.get(),
                                         self._safe_only.get())
        if self._hide_system.get():
            records = [r for r in records if not scanner.is_system_store_app(r)]
        if self._sort_col:
            records = self._apply_sort(records)
        self._visible = records
        self._tree.delete(*self._tree.get_children())
        for index, record in enumerate(records):
            size = human_record_size(record)
            self._tree.insert(
                "", "end", iid=str(index),
                values=(index + 1, risk_text(record), record.name,
                        record.display_publisher, record.version or "—",
                        source_label(record), size),
                tags=(record.risk,),
            )
        self._refresh_stats(records)

    def _refresh_stats(self, records=None):
        records = self._visible if records is None else records
        total = sum(r.size_bytes for r in records)
        real = sum(1 for r in records if r.has_real_size)
        measured_note = f"{real} {tr('status_measured')}" if real \
            else tr("status_estimates")
        self._stats.configure(
            text=f"{tr('status_showing')} {len(records)} / {len(self._apps)}   •   "
                 f"{tr('status_total')} {human_size(total)}   •   {measured_note}   •   "
                 f"{tr('status_hint')}")

    def _apply_sort(self, records):
        key_funcs = {
            "sn": lambda r: r.name.lower(),
            "risk": lambda r: r.risk,
            "name": lambda r: r.name.lower(),
            "publisher": lambda r: r.publisher.lower(),
            "version": lambda r: _version_key(r.version),
            "size": lambda r: r.size_bytes,
        }
        return sorted(records, key=key_funcs.get(self._sort_col, key_funcs["name"]),
                      reverse=self._sort_desc)

    def _sort_by(self, column: str):
        if self._sort_col == column:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_col, self._sort_desc = column, False
        self._refresh_table()

    def _current_record(self):
        selection = self._tree.selection()
        if not selection:
            return None
        try:
            return self._visible[int(selection[0])]
        except (ValueError, IndexError):
            return None

    def _on_select(self, _event=None):
        record = self._current_record()
        self._selected = record
        if record is None:
            return
        self._detail_name.configure(text=f"{record.name}")
        meta = [f"version {record.version or '—'}"
                + (f"   •   {record.size_mb:.0f} MB" if record.size_mb else "")]
        meta.append(record.display_publisher)
        if record.winget_id:
            meta.append(f"winget: {record.winget_id}")
        if record.install_location:
            location = record.install_location
            if len(location) > 46:               # long WindowsApp paths
                location = "…" + location[-44:]
            meta.append(location)
        if record.has_real_size:
            meta.append(f"measured: {human_record_size(record)}"
                        + (" (partial — time budget)" if record.size_truncated else ""))
            if record.measured_paths:
                meta.append("incl. " + record.measured_paths.replace(" | ", ", "))
        elif not record.size_bytes:
            meta.append("size unknown — press ⚖ Sizes to measure")
        self._detail_meta.configure(text="\n".join(meta))
        self._risk_badge.set_level(record.risk)
        if record.risk_reasons:
            self._detail_why.configure(
                text="⚠ " + "\n⚠ ".join(record.risk_reasons),
                fg=RISK_COLOR.get(record.risk, PALETTE["warning"]))
        else:
            self._detail_why.configure(text="")

    # ──────────────────────────────────────────────────────────────
    #  Options
    # ──────────────────────────────────────────────────────────────
    def _on_option_toggle(self, key: str):
        setattr(self._clean_opts, key, bool(self._opt_vars[key].get()))
        if key == "force" and self._clean_opts.force:
            self._log_write("winget --force enabled — vendor safety checks will be skipped.",
                            "warn")
        if key == "clean_services" and self._clean_opts.clean_services:
            self._log_write("Service deletion enabled — advanced users only.", "warn")

    def _sync_options(self):
        for key, var in self._opt_vars.items():
            setattr(self._clean_opts, key, bool(var.get()))

    # ──────────────────────────────────────────────────────────────
    #  Preview → execute
    # ──────────────────────────────────────────────────────────────
    def _open_preview(self, execute: bool = True):
        if self._running:
            messagebox.showinfo("Busy", "A purge is already running.")
            return
        record = self._current_record() or self._selected
        if record is None:
            messagebox.showwarning("No selection", "Please select an application first.")
            return

        self._sync_options()
        if record.risk == "block":
            messagebox.showerror(
                "Protected component",
                f"'{record.name}' is an operating-system component, a driver or a "
                "runtime.\n\nDevil Purge refuses to remove it:\n\n• "
                + "\n• ".join(record.risk_reasons or ["safety policy"]))
            return
        if record.risk == "warn":
            if not messagebox.askyesno(
                    "Caution",
                    f"'{record.name}' is a shared / vendor component.\n\n• "
                    + "\n• ".join(record.risk_reasons)
                    + "\n\nContinue anyway?"):
                return

        self._set_status("Building plan…")
        plan = build_plan(record, self._clean_opts)
        from .preview import PlanPreviewDialog
        dialog = PlanPreviewDialog(self, plan, execute)
        self.wait_window(dialog)
        if dialog.approved:
            self._execute(plan)

    def _execute(self, plan):
        self._set_busy(True, f"Purging {plan.app.name}…")
        self._log_write(f"═══ {plan.app.name} ═══", "heading")
        self._executor = Executor(emit=self._emit, progress=self._set_progress)
        self._worker = threading.Thread(target=self._run_executor,
                                        args=(plan,), daemon=True)
        self._worker.start()

    def _run_executor(self, plan):
        try:
            report = self._executor.run(plan)
        except Exception as exc:
            log.exception("executor crashed")
            self._emit(f"Purge crashed: {exc}", "err")
            self.after(0, self._set_busy, False, "Failed")
            return
        self.after(0, self._show_report, report)

    def _show_report(self, report: ExecutionReport):
        self._set_busy(False, report.headline())
        for line in report.summary_lines():
            tag = "ok" if line.startswith("✔") else \
                  "err" if line.startswith("✖") else \
                  "warn" if line.startswith("◑") else "muted"
            self._log_write(line, tag)

        from .report import ReportDialog
        dialog = ReportDialog(self, report)
        self.wait_window(dialog)
        self._start_scan()

    def dry_run_default(self):
        """Called from the CLI when --dry-run is passed."""
        if "dry_run" in self._opt_vars:
            self._opt_vars["dry_run"].set(True)
            self._clean_opts.dry_run = True
        self._log_write("Dry-run mode armed from the command line.", "warn")

    # ──────────────────────────────────────────────────────────────
    #  Clean-only (cache / data) — the app stays installed
    # ──────────────────────────────────────────────────────────────
    def _open_cache_clean(self, only_app: bool = True, dry_run: bool = False):
        if self._running:
            messagebox.showinfo("Busy", "Another operation is already running.")
            return
        record = self._current_record() or None
        if only_app and record is None:
            messagebox.showwarning("No selection",
                                   "Select an application first (or use "
                                   "\"cache report\" for every app).")
            return

        self._sync_options()
        self._set_busy(True, "Looking for cache folders…")
        self._progress.configure(mode="indeterminate")
        self._progress.start(12)
        threading.Thread(target=self._cache_scan_worker,
                         args=(record, dry_run), daemon=True).start()

    def _cache_scan_worker(self, record, dry_run):
        try:
            if record is not None:
                scans = [cleaner.scan_app(record)]
            else:
                scans = [cleaner.scan_app(app) for app in self._apps]
        except Exception as exc:
            log.exception("cache scan failed")
            self._emit(f"Cache scan failed: {exc}", "err")
            self.after(0, self._cache_scan_done, [], dry_run)
            return
        self.after(0, self._cache_scan_done, scans, dry_run)

    def _cache_scan_done(self, scans, dry_run):
        self._progress.stop()
        self._progress.configure(mode="determinate", value=0)

        usable = [s for s in scans if s.found]
        total = sum(s.total_bytes for s in usable)
        if not usable:
            self._set_busy(False, "No cache folders found")
            messagebox.showinfo(
                "Nothing to clean",
                "No cache folders were found for the selected app.\n\n"
                "Devil Purge only removes well-known cache/log/temp folders — "
                "settings, logins and documents are never touched.")
            return

        self._set_busy(False, f"{human_size(total)} of caches found")
        from .report import CacheCleanDialog
        dialog = CacheCleanDialog(self, usable, dry_run=dry_run)
        self.wait_window(dialog)

        if not dialog.approved:
            self._log_write("Cache clean cancelled.", "muted")
            return

        targets = dialog.selected_targets()
        if not targets:
            return
        self._set_busy(True, "Clearing caches…")
        threading.Thread(target=self._cache_clean_worker,
                         args=(targets, scans, dry_run), daemon=True).start()

    def _cache_clean_worker(self, targets, scans, dry_run):
        try:
            result = cleaner.clean_targets(targets, emit=self._emit,
                                          dry_run=dry_run,
                                          cancel=lambda: False)
        except Exception as exc:
            log.exception("cache clean failed")
            self._emit(f"Cache clean failed: {exc}", "err")
            self.after(0, self._set_busy, False, "Failed")
            return
        self.after(0, self._cache_clean_done, result, scans, dry_run)

    def _cache_clean_done(self, result, scans, dry_run):
        from .sizing import human_size
        if dry_run:
            self._log_write(f"DRY RUN — would free {human_size(result.freed_bytes)} "
                           f"from {len(result.deleted)} folder(s).", "warn")
            self._set_busy(False, f"dry run: {human_size(result.freed_bytes)}")
            self._size_cache.save()
            messagebox.showinfo(
                "Dry run complete",
                f"Would free {human_size(result.freed_bytes)} by deleting "
                f"{len(result.deleted)} cache folder(s).\n\nNothing was changed.")
            return

        # Verify the applications are still installed — clean mode must never
        # be able to remove an app.
        survivors = [s.app_name for s in scans
                     if not cleaner.app_still_installed(self._record_for(s.app_name))
                     and winapi.IS_WINDOWS]
        self._set_busy(False, f"{human_size(result.freed_bytes)} freed")
        self._log_write(f"Cache clean: {len(result.deleted)} folder(s), "
                        f"{human_size(result.freed_bytes)} freed.", "ok")
        for path, reason in result.failed:
            self._log_write(f"  not cleared: {path} — {reason}", "warn")
        if survivors:
            self._log_write("WARNING: could not verify these apps are still "
                            f"installed: {', '.join(survivors)}", "err")

        if not result.deleted:
            messagebox.showwarning(
                "Nothing cleared",
                "No cache folder could be cleared.\n\n"
                + (f"{len(result.failed)} folder(s) failed:\n" +
                   "\n".join(f"• {path}: {reason}" for path, reason in result.failed[:5])
                   if result.failed else "All targets were skipped."))
            self._set_status("Nothing cleared")
            return

        text = (f"Freed {human_size(result.freed_bytes)} by clearing "
                f"{len(result.deleted)} folder(s).\n\n"
                "The application(s) are still installed and will rebuild their "
                "caches on the next launch.")
        if result.failed:
            text += (f"\n\n{len(result.failed)} folder(s) could not be cleared "
                     "(in use or access denied).")
        messagebox.showinfo("Cache cleaned", text)
        self._refresh_table()

    def _record_for(self, app_name: str):
        return next((a for a in self._apps if a.name == app_name), None)

    # ──────────────────────────────────────────────────────────────
    #  Backups
    # ──────────────────────────────────────────────────────────────
    def _show_backups(self):
        from .report import BackupDialog
        BackupDialog(self, BACKUP_DIR)


def _version_key(version: str):
    parts = []
    for chunk in (version or "0").replace("-", ".").split("."):
        parts.append((0, int(chunk)) if chunk.isdigit() else (1, 0))
    return parts
