"""
Preview / confirmation dialog — the user always sees exactly what will be
deleted before a single file is touched (H4 "no preview" fix).
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .config import PALETTE
from .planner import Plan
from .widgets import PillButton

DANGER_COLOR = {"low": PALETTE["success"], "medium": PALETTE["warning"],
                "high": PALETTE["danger"]}


class PlanPreviewDialog(tk.Toplevel):
    def __init__(self, parent: tk.Misc, plan: Plan, execute: bool = True):
        super().__init__(parent)
        self.plan = plan
        self._execute_requested = execute
        self.approved = False

        self.title("Purge plan — review before continuing")
        self.configure(bg=PALETTE["bg"])
        self.geometry("760x560")
        self.minsize(640, 440)
        self.transient(parent)
        self.grab_set()

        self._build()
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.bind("<Escape>", lambda _e: self._cancel())
        self.update_idletasks()
        self._centre(parent)

    def _centre(self, parent):
        try:
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            w, h = self.winfo_width(), self.winfo_height()
            self.geometry(f"+{px + (pw - w) // 2}+{py + (ph - h) // 2}")
        except tk.TclError:
            pass

    def _build(self):
        palette = PALETTE
        header = tk.Frame(self, bg=palette["surface"], height=54)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text="PURGE PLAN PREVIEW", font=("Consolas", 13, "bold"),
                 fg=palette["accent"], bg=palette["surface"]).pack(side="left", padx=16, pady=14)
        tk.Label(header, text="nothing is changed until you confirm",
                 font=("Consolas", 9), fg=palette["muted"],
                 bg=palette["surface"]).pack(side="left", pady=18)

        body = tk.Frame(self, bg=palette["bg"])
        body.pack(fill="both", expand=True, padx=14, pady=10)

        # App summary
        summary = tk.Frame(body, bg=palette["card"],
                           highlightbackground=palette["border"], highlightthickness=1)
        summary.pack(fill="x", pady=(0, 8))
        app = self.plan.app
        tk.Label(summary, text=app.name, font=("Consolas", 12, "bold"),
                 fg=palette["accent"], bg=palette["card"], anchor="w",
                 wraplength=680, justify="left").pack(fill="x", padx=12, pady=(8, 0))
        risk_colour = {"safe": palette["success"], "warn": palette["warning"],
                       "block": palette["danger"]}.get(app.risk, palette["muted"])
        details = [f"version {app.version or '—'}   •   {app.display_publisher}"]
        if app.size_mb:
            details.append(f"~{app.size_mb:.0f} MB")
        details.append(f"risk: {app.risk.upper()}")
        if self.plan.options.dry_run:
            details.append("DRY RUN")
        tk.Label(summary, text="   •   ".join(details), font=("Consolas", 9),
                 fg=risk_colour, bg=palette["card"], anchor="w").pack(fill="x", padx=12)
        tk.Label(summary, text="options: " + ", ".join(self.plan.options.summary()),
                 font=("Consolas", 8), fg=palette["muted"], bg=palette["card"],
                 anchor="w", wraplength=680, justify="left").pack(fill="x", padx=12, pady=(0, 8))

        # Steps
        tk.Label(body, text="STEPS", font=("Consolas", 8, "bold"),
                 fg=palette["muted"], bg=palette["bg"]).pack(anchor="w")
        steps_frame = tk.Frame(body, bg=palette["log_bg"],
                               highlightbackground=palette["border"], highlightthickness=1)
        steps_frame.pack(fill="both", expand=True)
        text = tk.Text(steps_frame, bg=palette["log_bg"], fg=palette["text"],
                       font=("Consolas", 9), relief="flat", bd=8, wrap="word",
                       height=12, state="normal")
        scroll = ttk.Scrollbar(steps_frame, command=text.yview)
        text.configure(yscrollcommand=scroll.set)
        text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        for tag, colour in (("hi", palette["danger"]), ("med", palette["warning"]),
                            ("low", palette["success"]), ("skip", palette["muted"]),
                            ("title", palette["accent"])):
            text.tag_config(tag, foreground=colour)
        text.tag_config("title", font=("Consolas", 9, "bold"))

        for action in self.plan.actions:
            if action.skipped:
                text.insert("end", f"–  {action.title}\n", "skip")
                text.insert("end", f"     skipped: {action.skipped_reason}\n", "skip")
                continue
            tag = {"high": "hi", "medium": "med", "low": "low"}.get(action.danger, "low")
            text.insert("end", f"•  {action.title}\n", tag)
            if action.detail:
                text.insert("end", f"     {action.detail}\n", "skip")
        if self.plan.warnings:
            text.insert("end", "\nNotes\n", "title")
            for warning in self.plan.warnings:
                text.insert("end", f"!  {warning}\n", "med")
        text.insert("end", "\nSafety checks\n", "title")
        text.insert("end", "🛡 Windows · System32 · drivers · Desktop/Documents · "
                          "AppData · temp · Common Files → always refused\n", "low")
        text.configure(state="disabled")

        # Buttons
        footer = tk.Frame(self, bg=palette["bg"])
        footer.pack(fill="x", padx=14, pady=(0, 12))
        if self._execute_requested:
            confirm_text = ("CONFIRM DRY RUN" if self.plan.options.dry_run
                            else "⚡  CONFIRM PURGE")
        else:
            confirm_text = "CLOSE"
        PillButton(footer, confirm_text, self._confirm,
                   palette["danger"], fg="#ffffff").pack(side="right", ipady=8, ipadx=14)
        PillButton(footer, "Cancel", self._cancel, palette["card"],
                   fg=palette["muted"]).pack(side="right", padx=8, ipady=8, ipadx=14)
        if not self._execute_requested:
            tk.Label(footer, text="preview only — no changes will be made",
                     font=("Consolas", 8), fg=palette["muted"],
                     bg=palette["bg"]).pack(side="left", pady=10)

    def _confirm(self):
        self.approved = bool(self._execute_requested)
        self.destroy()

    def _cancel(self):
        self.approved = False
        self.destroy()
