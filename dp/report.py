"""Post-purge verification report + backup browser (undo path)."""
from __future__ import annotations

import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .config import PALETTE
from .executor import ExecutionReport
from . import winapi
from .widgets import PillButton

STATUS_COLOR = {
    "ok": PALETTE["success"], "partial": PALETTE["warning"],
    "failed": PALETTE["danger"], "skipped": PALETTE["muted"],
    "dry-run": PALETTE["teal"],
}


class ReportDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, report: ExecutionReport):
        super().__init__(parent)
        self.report = report
        self.title("Purge result")
        self.configure(bg=PALETTE["bg"])
        self.geometry("780x540")
        self.minsize(620, 420)
        self.transient(parent)
        self.grab_set()
        self._build()
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self._centre(parent)

    def _centre(self, parent):
        try:
            self.update_idletasks()
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = self.winfo_width(), self.winfo_height()
            self.geometry(f"+{max(px + (pw - w) // 2, 0)}+{max(py + (ph - h) // 2, 0)}")
        except tk.TclError:
            pass

    def _build(self):
        report = self.report
        header = tk.Frame(self, bg=PALETTE["surface"], height=60)
        header.pack(fill="x")
        header.pack_propagate(False)

        nothing_done = not report.results or report.counts("ok") == 0
        if report.verified_gone is False:
            title, colour = "PURGE INCOMPLETE", PALETTE["danger"]
        elif report.failures:
            title, colour = "PARTIAL CLEANUP", PALETTE["warning"]
        elif report.verified_gone:
            title, colour = "PURGE VERIFIED", PALETTE["success"]
        elif nothing_done:
            title, colour = "NOTHING DONE", PALETTE["warning"]
        else:
            title, colour = "PURGE FINISHED", PALETTE["teal"]

        tk.Label(header, text=title, font=("Consolas", 14, "bold"),
                 fg=colour, bg=PALETTE["surface"]).pack(side="left", padx=16, pady=(10, 0))
        subtitle = f"{report.app.name}  •  {report.seconds}s"
        if report.size_before:
            subtitle += f"  •  {report.freed_text}"
        tk.Label(header, text=subtitle, font=("Consolas", 9), fg=PALETTE["muted"],
                 bg=PALETTE["surface"]).pack(side="left", padx=10, pady=(16, 0))

        body = tk.Frame(self, bg=PALETTE["bg"])
        body.pack(fill="both", expand=True, padx=14, pady=10)

        frame = tk.Frame(body, bg=PALETTE["log_bg"],
                         highlightbackground=PALETTE["border"], highlightthickness=1)
        frame.pack(fill="both", expand=True)
        text = tk.Text(frame, bg=PALETTE["log_bg"], fg=PALETTE["text"],
                       font=("Consolas", 9), relief="flat", bd=8, wrap="word")
        scroll = ttk.Scrollbar(frame, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        icons = {"ok": "✔", "partial": "◑", "failed": "✖",
                 "skipped": "–", "dry-run": "≡"}
        for result in report.results:
            colour = STATUS_COLOR.get(result.status, PALETTE["muted"])
            tag = f"st_{result.status}"
            text.tag_config(tag, foreground=colour,
                            font=("Consolas", 9, "bold"))
            text.insert("end", f"{icons.get(result.status, '·')} {result.action.title}\n", tag)
            for message in result.messages:
                text.insert("end", f"    {message}\n", "msg")
        text.tag_config("msg", foreground=PALETTE["muted"])

        text.insert("end", "\nVerification\n", "head")
        text.tag_config("head", foreground=PALETTE["accent"],
                        font=("Consolas", 9, "bold"))
        if report.verified_gone is None:
            text.insert("end", "    no verification data (dry run or unsupported)\n", "msg")
        elif report.verified_gone:
            text.insert("end", "    ✔ the application is no longer installed\n", "msg")
        else:
            text.insert("end", "    ✖ the application is still present — see the steps "
                               "above for the reason\n", "msg")
        if report.backup_folder:
            text.insert("end", f"\nBackups: {report.backup_folder}\n", "msg")
            text.insert("end", "    registry keys were exported here and can be restored "
                               "by double-clicking the .reg file\n", "msg")
        text.configure(state="disabled")

        footer = tk.Frame(self, bg=PALETTE["bg"])
        footer.pack(fill="x", padx=14, pady=(0, 12))
        PillButton(footer, "Close", self.destroy, PALETTE["accent"],
                   fg="#ffffff").pack(side="right", ipady=8, ipadx=16)
        if report.backup_folder:
            PillButton(footer, "Open backup folder",
                       lambda: winapi.open_path(report.backup_folder),
                       PALETTE["card"], fg=PALETTE["teal"]).pack(side="right", padx=8,
                                                                ipady=8, ipadx=12)
        PillButton(footer, "Copy summary", self._copy, PALETTE["card"],
                   fg=PALETTE["muted"]).pack(side="left", ipady=8, ipadx=12)

    def _copy(self):
        lines = [self.report.headline(), ""] + self.report.summary_lines()
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))


class BackupDialog(tk.Toplevel):
    """Browse the .reg backups created before registry deletions."""

    def __init__(self, parent: tk.Misc, backup_dir: Path):
        super().__init__(parent)
        self.title("Backups — restore point for registry edits")
        self.configure(bg=PALETTE["bg"])
        self.geometry("680x440")
        self.transient(parent)
        self.grab_set()
        self._build(backup_dir)

    def _build(self, backup_dir: Path):
        header = tk.Frame(self, bg=PALETTE["surface"], height=52)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text="BACKUPS", font=("Consolas", 13, "bold"),
                 fg=PALETTE["teal"], bg=PALETTE["surface"]).pack(side="left",
                                                                 padx=16, pady=13)
        tk.Label(header, text=str(backup_dir), font=("Consolas", 8),
                 fg=PALETTE["muted"], bg=PALETTE["surface"]).pack(side="left", pady=18)

        frame = tk.Frame(self, bg=PALETTE["card"],
                         highlightbackground=PALETTE["border"], highlightthickness=1)
        frame.pack(fill="both", expand=True, padx=14, pady=10)

        self._tree = ttk.Treeview(frame, columns=("folder", "files", "when"),
                                  show="headings", style="Custom.Treeview")
        for col, text, width in (("folder", "Backup", 320), ("files", "Files", 80),
                                 ("when", "Created", 160)):
            self._tree.heading(col, text=text)
            self._tree.column(col, width=width, anchor="w")
        scroll = ttk.Scrollbar(frame, command=self._tree.yview)
        self._tree.configure(yscrollcommand=scroll.set)
        self._tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        if backup_dir.is_dir():
            for folder in sorted(backup_dir.iterdir(), reverse=True):
                if not folder.is_dir():
                    continue
                files = [p.name for p in folder.iterdir() if p.suffix == ".reg"]
                stamp = time.strftime("%Y-%m-%d %H:%M",
                                      time.localtime(folder.stat().st_mtime))
                self._tree.insert("", "end", iid=str(folder),
                                  values=(folder.name, len(files), stamp))
        else:
            self._tree.insert("", "end", values=("no backups yet", "0", ""))

        footer = tk.Frame(self, bg=PALETTE["bg"])
        footer.pack(fill="x", padx=14, pady=(0, 12))
        PillButton(footer, "Close", self.destroy, PALETTE["card"],
                   fg=PALETTE["muted"]).pack(side="right", ipady=8, ipadx=16)
        PillButton(footer, "Open this folder", self._open_selected, PALETTE["teal"],
                   fg="#ffffff").pack(side="right", padx=8, ipady=8, ipadx=12)
        tk.Label(footer, text="double-click a .reg file in Explorer to restore it",
                 font=("Consolas", 8), fg=PALETTE["muted"],
                 bg=PALETTE["bg"]).pack(side="left", pady=10)

    def _open_selected(self):
        selection = self._tree.selection()
        if selection:
            winapi.open_path(selection[0])


class SizeSummaryDialog(tk.Toplevel):
    """
    "Which app takes how much space?" — ranked list, publisher groups, totals
    and CSV/JSON export.
    """

    def __init__(self, parent: tk.Misc, records, on_export=None):
        super().__init__(parent)
        self.records = records
        self.on_export = on_export
        self.title("Disk usage — every application")
        self.configure(bg=PALETTE["bg"])
        self.geometry("760x600")
        self.minsize(620, 460)
        self.transient(parent)
        self.grab_set()
        self._build()
        self._centre(parent)

    def _centre(self, parent):
        try:
            self.update_idletasks()
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = self.winfo_width(), self.winfo_height()
            self.geometry(f"+{max(px + (pw - w) // 2, 0)}+{max(py + (ph - h) // 2, 0)}")
        except tk.TclError:
            pass

    def _build(self):
        from .sizereport import other_consumers
        from .sizing import human_record_size, human_size

        total = sum(r.size_bytes for r in self.records)
        header = tk.Frame(self, bg=PALETTE["surface"], height=58)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text="DISK USAGE", font=("Consolas", 13, "bold"),
                 fg=PALETTE["teal"], bg=PALETTE["surface"]).pack(side="left",
                                                                 padx=16, pady=12)
        tk.Label(header, text=f"{human_size(total)} across {len(self.records)} apps",
                 font=("Consolas", 10), fg=PALETTE["accent"],
                 bg=PALETTE["surface"]).pack(side="left", pady=16)
        measured = sum(1 for r in self.records if r.has_real_size)
        tk.Label(header, text=f"{measured} measured", font=("Consolas", 9),
                 fg=PALETTE["muted"], bg=PALETTE["surface"]).pack(side="right",
                                                                 padx=16, pady=18)

        body = tk.Frame(self, bg=PALETTE["bg"])
        body.pack(fill="both", expand=True, padx=14, pady=10)

        # ── ranked apps ──
        frame = tk.Frame(body, bg=PALETTE["card"],
                         highlightbackground=PALETTE["border"], highlightthickness=1)
        frame.pack(fill="both", expand=True)
        tree = ttk.Treeview(frame, columns=("rank", "name", "publisher", "size", "share"),
                            show="headings", style="Custom.Treeview")
        for col, text, width, anchor in (("rank", "#", 40, "center"),
                                         ("name", "Application", 300, "w"),
                                         ("publisher", "Publisher", 170, "w"),
                                         ("size", "Size", 90, "e"),
                                         ("share", "Share", 80, "e")):
            tree.heading(col, text=text)
            tree.column(col, width=width, anchor=anchor)
        scroll = ttk.Scrollbar(frame, command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        for index, record in enumerate(sorted(self.records, key=lambda r: -r.size_bytes),
                                       start=1):
            share = (record.size_bytes / total * 100) if total else 0
            tree.insert("", "end", values=(index, record.name,
                                           record.display_publisher,
                                           human_record_size(record),
                                           f"{share:.1f}%"),
                        tags=(("block" if record.risk == "block" else ""),))

        # ── summary strip ──
        strip = tk.Frame(body, bg=PALETTE["surface"])
        strip.pack(fill="x", pady=(8, 0))
        groups: dict[str, int] = {}
        for record in self.records:
            groups[record.publisher or "Unknown"] = \
                groups.get(record.publisher or "Unknown", 0) + record.size_bytes
        top = sorted(groups.items(), key=lambda kv: -kv[1])[:3]
        top_text = "   •   ".join(f"{name}: {human_size(size)}" for name, size in top)
        tk.Label(strip, text="Biggest publishers — " + (top_text or "—"),
                 font=("Consolas", 8), fg=PALETTE["muted"], bg=PALETTE["surface"],
                 anchor="w").pack(fill="x", padx=10, pady=(6, 2))

        others = other_consumers()
        other_text = "   •   ".join(f"{label}: {human_size(size)}" for label, size in others)
        tk.Label(strip, text="Devil Purge's own usage — " + other_text,
                 font=("Consolas", 8), fg=PALETTE["muted"], bg=PALETTE["surface"],
                 anchor="w").pack(fill="x", padx=10, pady=(0, 6))

        # ── footer ──
        footer = tk.Frame(self, bg=PALETTE["bg"])
        footer.pack(fill="x", padx=14, pady=(0, 12))
        PillButton(footer, "Close", self.destroy, PALETTE["card"],
                   fg=PALETTE["muted"]).pack(side="right", ipady=8, ipadx=16)
        if self.on_export:
            PillButton(footer, "Export CSV", lambda: self.on_export("csv"),
                       PALETTE["teal"], fg="#ffffff").pack(side="right", padx=8,
                                                           ipady=8, ipadx=12)
            PillButton(footer, "Export JSON", lambda: self.on_export("json"),
                       PALETTE["card"], fg=PALETTE["teal"]).pack(side="right", padx=8,
                                                                 ipady=8, ipadx=12)
        PillButton(footer, "Copy list", self._copy, PALETTE["card"],
                   fg=PALETTE["muted"]).pack(side="left", ipady=8, ipadx=12)
        tk.Label(footer, text="'~' = registry estimate, '≥' = partial scan",
                 font=("Consolas", 8), fg=PALETTE["muted"],
                 bg=PALETTE["bg"]).pack(side="left", padx=10, pady=10)

    def _copy(self):
        from .sizing import human_record_size, human_size
        lines = [f"Devil Purge — disk usage "
                 f"({human_size(sum(r.size_bytes for r in self.records))} total)"]
        for record in sorted(self.records, key=lambda r: -r.size_bytes):
            lines.append(f"{human_record_size(record):>10}  {record.name}")
        self.clipboard_clear()
        self.clipboard_append("\n".join(lines))


class CacheCleanDialog(tk.Toplevel):
    """
    Review dialog for "clean caches, keep the app".

    Every row is a *known* cache/log/temp folder; user data is never listed.
    Rows can be individually unticked, so nothing is deleted by surprise.
    """

    def __init__(self, parent: tk.Misc, scans, dry_run: bool = False):
        super().__init__(parent)
        self.scans = scans
        self.dry_run = dry_run
        self.approved = False
        self._vars: dict[str, tk.BooleanVar] = {}
        self._targets: dict[str, object] = {}

        self.title("Clean cache only — the app stays installed")
        self.configure(bg=PALETTE["bg"])
        self.geometry("820x600")
        self.minsize(680, 460)
        self.transient(parent)
        self.grab_set()
        self._build()
        self._centre(parent)

    def _centre(self, parent):
        try:
            self.update_idletasks()
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = self.winfo_width(), self.winfo_height()
            self.geometry(f"+{max(px + (pw - w) // 2, 0)}+{max(py + (ph - h) // 2, 0)}")
        except tk.TclError:
            pass

    # ── build ────────────────────────────────────────────────────
    def _build(self):
        from .sizing import human_size

        total = sum(s.total_bytes for s in self.scans)
        header = tk.Frame(self, bg=PALETTE["surface"], height=58)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text="CACHE CLEAN", font=("Consolas", 13, "bold"),
                 fg=PALETTE["teal"], bg=PALETTE["surface"]).pack(side="left",
                                                                 padx=16, pady=12)
        tk.Label(header, text=f"{human_size(total)} of regenerable data",
                 font=("Consolas", 10), fg=PALETTE["accent"],
                 bg=PALETTE["surface"]).pack(side="left", pady=16)
        tk.Label(header, text="app stays installed", font=("Consolas", 9),
                 fg=PALETTE["success"], bg=PALETTE["surface"]).pack(side="right",
                                                                   padx=16, pady=18)

        body = tk.Frame(self, bg=PALETTE["bg"])
        body.pack(fill="both", expand=True, padx=14, pady=10)

        tk.Label(body, text="Tick the folders to clear (caches rebuild themselves; "
                            "settings, logins and documents are never listed)",
                 font=("Consolas", 8), fg=PALETTE["muted"], bg=PALETTE["bg"],
                 anchor="w", justify="left", wraplength=770).pack(fill="x", pady=(0, 6))

        frame = tk.Frame(body, bg=PALETTE["card"],
                         highlightbackground=PALETTE["border"], highlightthickness=1)
        frame.pack(fill="both", expand=True)

        canvas = tk.Canvas(frame, bg=PALETTE["card"], highlightthickness=0, bd=0)
        scroll = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
        inner = tk.Frame(canvas, bg=PALETTE["card"])
        inner.bind("<Configure>",
                   lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        canvas.bind_all("<MouseWheel>",
                        lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))

        kind_colour = {"cache": PALETTE["teal"], "logs": PALETTE["warning"],
                       "temp": PALETTE["muted"]}
        for scan in self.scans:
            tk.Label(inner, text=f"{scan.app_name}  —  {human_size(scan.total_bytes)}",
                     font=("Consolas", 9, "bold"), fg=PALETTE["accent"],
                     bg=PALETTE["card"], anchor="w").pack(fill="x", padx=10, pady=(8, 2))
            for target in scan.targets:
                row = tk.Frame(inner, bg=PALETTE["card"])
                row.pack(fill="x", padx=18, pady=1)
                var = tk.BooleanVar(value=True)
                key = str(target.path)
                self._vars[key] = var
                self._targets[key] = target
                tk.Checkbutton(
                    row, variable=var, bg=PALETTE["card"],
                    selectcolor=PALETTE["accent"], activebackground=PALETTE["card"],
                    activeforeground=PALETTE["card"], fg=PALETTE["text"],
                    bd=0, highlightthickness=0,
                    command=self._update_summary).pack(side="left")
                tk.Label(row, text=f"{human_size(target.bytes):>9}", font=("Consolas", 9),
                         fg=kind_colour.get(target.kind, PALETTE["text"]),
                         bg=PALETTE["card"], width=11, anchor="e").pack(side="left")
                tk.Label(row, text=f"[{target.kind}]", font=("Consolas", 8),
                         fg=kind_colour.get(target.kind, PALETTE["muted"]),
                         bg=PALETTE["card"], width=8, anchor="w").pack(side="left")
                tk.Label(row, text=str(target.path), font=("Consolas", 8),
                         fg=PALETTE["muted"], bg=PALETTE["card"], anchor="w"
                         ).pack(side="left", fill="x", expand=True)
            for note in scan.skipped[:3]:
                tk.Label(inner, text=f"  kept: {note}", font=("Consolas", 8),
                         fg=PALETTE["success"], bg=PALETTE["card"], anchor="w"
                         ).pack(fill="x", padx=18)

        # ── footer ──
        footer = tk.Frame(self, bg=PALETTE["bg"])
        footer.pack(fill="x", padx=14, pady=(0, 12))

        self._summary = tk.Label(footer, text="", font=("Consolas", 9),
                                 fg=PALETTE["muted"], bg=PALETTE["bg"])
        self._summary.pack(side="left", pady=10)
        self._update_summary()

        label = "DRY RUN (see what would happen)" if self.dry_run else "🧹  CLEAR CACHES"
        PillButton(footer, label, self._confirm, PALETTE["teal"], fg="#ffffff"
                   ).pack(side="right", ipady=8, ipadx=14)
        PillButton(footer, "Cancel", self._cancel, PALETTE["card"],
                   fg=PALETTE["muted"]).pack(side="right", padx=8, ipady=8, ipadx=14)
        PillButton(footer, "All", lambda: self._set_all(True), PALETTE["card"],
                   fg=PALETTE["text"]).pack(side="right", padx=(0, 6), ipady=8, ipadx=10)
        PillButton(footer, "None", lambda: self._set_all(False), PALETTE["card"],
                   fg=PALETTE["muted"]).pack(side="right", padx=(0, 6), ipady=8, ipadx=10)

    # ── helpers ──────────────────────────────────────────────────
    def _set_all(self, value: bool):
        for var in self._vars.values():
            var.set(value)
        self._update_summary()

    def _update_summary(self):
        from .sizing import human_size
        total = sum(t.bytes for key, t in self._targets.items()
                    if self._vars[key].get())
        count = sum(1 for v in self._vars.values() if v.get())
        self._summary.configure(text=f"selected: {count} folder(s) — {human_size(total)}")

    def selected_targets(self):
        return [t for key, t in self._targets.items() if self._vars[key].get()]

    def _confirm(self):
        self.approved = True
        self.destroy()

    def _cancel(self):
        self.approved = False
        self.destroy()
