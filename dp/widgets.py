"""Small reusable Tk widgets and theme helpers (keeps ui.py readable)."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .config import PALETTE


class Tooltip:
    """Minimal hover tooltip — no external dependency."""

    def __init__(self, widget: tk.Widget, text: str):
        self._widget = widget
        self._text = text
        self._tip: tk.Toplevel | None = None
        widget.bind("<Enter>", self._show, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    WRAP = 300          # px of text width before wrapping
    PAD = 10

    def _show(self, _event=None):
        if self._tip or not self._text:
            return
        try:
            self._tip = tk.Toplevel(self._widget)
            self._tip.wm_overrideredirect(True)
            label = tk.Label(
                self._tip, text=self._text, justify="left",
                bg=PALETTE["card"], fg=PALETTE["text"],
                font=("Consolas", 9), relief="solid", bd=1,
                padx=8, pady=5, wraplength=self.WRAP,
            )
            label.pack()
            self._tip.update_idletasks()

            # Place it fully on screen: below the widget if there is room,
            # otherwise above it, and never past the right edge. A tooltip
            # spilling off-window (or over the panel) is what made the app
            # look broken in the earlier build.
            tip_w = self._tip.winfo_reqwidth()
            tip_h = self._tip.winfo_reqheight()
            screen_w = self._tip.winfo_screenwidth()
            screen_h = self._tip.winfo_screenheight()

            x = self._widget.winfo_rootx() + self._widget.winfo_width() - tip_w
            y = self._widget.winfo_rooty() + self._widget.winfo_height() + 6
            if y + tip_h > screen_h - 8:
                y = self._widget.winfo_rooty() - tip_h - 6
            x = max(8, min(x, screen_w - tip_w - 8))
            y = max(8, y)
            self._tip.wm_geometry(f"+{int(x)}+{int(y)}")
        except tk.TclError:
            self._hide()

    def _hide(self, _event=None):
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None


class PillButton(tk.Button):
    """Flat button with hover colours — used for the action panel."""

    def __init__(self, parent, text: str, command, hover_bg: str,
                 base_bg: str | None = None, fg: str = "#ffffff", **kwargs):
        self._base = base_bg or PALETTE["surface"]
        self._hover = hover_bg
        super().__init__(
            parent, text=text, command=command,
            font=kwargs.pop("font", ("Consolas", 10, "bold")),
            fg=fg, bg=self._base,
            activebackground=hover_bg, activeforeground=fg,
            relief="flat", bd=0, cursor="hand2",
            disabledforeground=PALETTE["muted"],
            **kwargs,
        )
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")

    def _on_enter(self, _e=None):
        if str(self["state"]) != "disabled":
            self.configure(bg=self._hover)

    def _on_leave(self, _e=None):
        self.configure(bg=self._base)


class RiskBadge(tk.Label):
    """Coloured SAFE / CAUTION / PROTECTED chip."""

    STYLES = {
        "safe": (PALETTE["success"], "SAFE"),
        "warn": (PALETTE["warning"], "CAUTION"),
        "block": (PALETTE["danger"], "PROTECTED"),
    }

    def __init__(self, parent, level: str = "safe", **kwargs):
        colour, text = self.STYLES.get(level, self.STYLES["safe"])
        super().__init__(parent, text=f" {text} ", font=("Consolas", 8, "bold"),
                         fg=PALETTE["bg"], bg=colour, **kwargs)

    def set_level(self, level: str):
        colour, text = self.STYLES.get(level, self.STYLES["safe"])
        self.configure(text=f" {text} ", bg=colour)


def style_treeview(root: tk.Misc, row_font: tuple | None = None) -> None:
    """Dark Treeview styling, defined once (M: duplicate style block removed)."""
    style = ttk.Style(root)
    font_tuple = row_font or ("Consolas", 10)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure("TFrame", background=PALETTE["bg"])
    style.configure("Card.TFrame", background=PALETTE["card"])
    style.configure("Vertical.TScrollbar",
                    background=PALETTE["surface"], troughcolor=PALETTE["bg"],
                    arrowcolor=PALETTE["muted"], borderwidth=0)
    style.configure("Accent.Horizontal.TProgressbar",
                    troughcolor=PALETTE["surface"], background=PALETTE["accent"],
                    borderwidth=0, thickness=6)
    style.configure("Custom.Treeview",
                    background=PALETTE["card"], fieldbackground=PALETTE["card"],
                    foreground=PALETTE["text"], rowheight=26,
                    font=font_tuple, borderwidth=0)
    style.configure("Custom.Treeview.Heading",
                    background=PALETTE["surface"], foreground=PALETTE["muted"],
                    font=(font_tuple[0], 9, "bold"), relief="flat")
    style.map("Custom.Treeview",
              background=[("selected", PALETTE["accent"])],
              foreground=[("selected", "#ffffff")])
    # Risk tinting on row tags
    style.configure("Dark.TCheckbutton",
                    background=PALETTE["card"], foreground=PALETTE["text"],
                    font=("Consolas", 9))


class SplashScreen(tk.Toplevel):
    """Themed splash; calls on_done when finished."""

    def __init__(self, parent: tk.Tk, on_done=None, wallpaper=None):
        super().__init__(parent)
        from .config import FADE_DELAY, FADE_STEP, PROGRESS_STEPS, SPLASH_H, SPLASH_W

        self._on_done = on_done
        self._steps = PROGRESS_STEPS
        self._fade_step, self._fade_delay = FADE_STEP, FADE_DELAY
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        try:
            self.attributes("-alpha", 0.0)
        except tk.TclError:
            pass

        w, h = SPLASH_W, SPLASH_H
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")
        self.configure(bg=PALETTE["bg"])
        try:
            self._build(w, h, wallpaper)
        except Exception:
            # A broken wallpaper/Pillow install must not leave the main window
            # hidden forever: degrade to a plain splash.
            import logging
            logging.getLogger("devilpurge.splash").exception("splash build failed")
            if self._on_done:
                self.after(50, self._on_done)
            self.after(50, self.destroy)
            return
        self._fade_in()

    def _build(self, w: int, h: int, wallpaper):
        canvas = tk.Canvas(self, width=w, height=h, bd=0,
                           highlightthickness=0, bg=PALETTE["bg"])
        canvas.place(x=0, y=0)
        self._canvas = canvas
        self._bg_photo = None

        if wallpaper is not None:
            try:
                from PIL import Image, ImageTk
                img = Image.open(wallpaper).resize((w, h), Image.LANCZOS)
                overlay = Image.new("RGBA", (w, h), (0, 0, 0, 160))
                img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
                self._bg_photo = ImageTk.PhotoImage(img)
                canvas.create_image(0, 0, anchor="nw", image=self._bg_photo)
            except Exception:
                pass

        canvas.create_rectangle(0, 0, w, 4, fill=PALETTE["accent"], outline="")
        canvas.create_text(w // 2, 80, text="💀",
                           font=("Segoe UI Emoji", 46, "bold") if _has_emoji_font(self)
                           else ("Consolas", 40, "bold"),
                           fill=PALETTE["accent"])
        canvas.create_text(w // 2, 150, text="DEVIL PURGE",
                           font=("Consolas", 30, "bold"), fill=PALETTE["accent"])
        canvas.create_text(w // 2, 182,
                           text="Advanced Deep Uninstaller  •  Guardian_X Pro",
                           font=("Consolas", 11), fill=PALETTE["muted"])
        canvas.create_line(60, 205, w - 60, 205, fill=PALETTE["border"])

        self._status = canvas.create_text(w // 2, 228, text="Initialising…",
                                          font=("Consolas", 10), fill=PALETTE["teal"])
        canvas.create_rectangle(60, 250, w - 60, 268, fill=PALETTE["surface"],
                                outline=PALETTE["border"])
        self._bar = canvas.create_rectangle(62, 252, 62, 266,
                                            fill=PALETTE["accent"], outline="")
        self._bar_x0, self._bar_max = 62, w - 124
        canvas.create_text(w // 2, h - 28,
                           text="Safety-first edition  •  preview → backup → verify",
                           font=("Consolas", 9), fill=PALETTE["muted"])

    def _fade_in(self, alpha: float = 0.0):
        alpha = min(alpha + self._fade_step, 1.0)
        try:
            self.attributes("-alpha", alpha)
        except tk.TclError:
            alpha = 1.0
        if alpha < 1.0:
            self.after(self._fade_delay, self._fade_in, alpha)
        else:
            self._run_step(0)

    def _run_step(self, index: int):
        if index >= len(self._steps):
            self.after(350, self._fade_out)
            return
        pct, message = self._steps[index]
        self._canvas.itemconfig(self._status, text=message)
        x1 = self._bar_x0 + int(self._bar_max * pct / 100)
        self._canvas.coords(self._bar, self._bar_x0, 252, x1, 266)
        delay = 320 if index < len(self._steps) - 1 else 500
        self.after(delay, self._run_step, index + 1)

    def _fade_out(self, alpha: float = 1.0):
        alpha = max(alpha - self._fade_step, 0.0)
        try:
            self.attributes("-alpha", alpha)
        except tk.TclError:
            alpha = 0.0
        if alpha > 0:
            self.after(25, self._fade_out, alpha)
        else:
            self.destroy()
            if self._on_done:
                self._on_done()


def _has_emoji_font(widget: tk.Misc) -> bool:
    try:
        from tkinter import font as tkfont
        families = set(tkfont.families(widget))
        return "Segoe UI Emoji" in families
    except Exception:
        return False
