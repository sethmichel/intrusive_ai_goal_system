import tkinter as tk
from datetime import datetime
from tkinter import ttk

import Games
import Work_Goals
import YouTube
from Free_Time import cutoff_rule
from Work_Goals import day_label

from gui_common import COLOR_BG, COLOR_OVERDUE, COLOR_TEXT, COLOR_WARNING, format_seconds

'''
Misc > Games Data: video game time against its limits (monitoring_system/Games.py) and the morning
YouTube time (YouTube.py).
'''


class GamesScreen(ttk.Frame):
    """Misc > Games Data: game time today and this week (both computers), against the limits (Games.py), and
    (v1.8) today's YouTube time before the freedom cutoff (YouTube.py)."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        ttk.Label(self, text="Games Data", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        tk.Label(self, text=Games.blocked_hours_text(), bg=COLOR_BG,
                 fg=COLOR_WARNING, font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16, pady=(0, 4))
        ttk.Label(self, text=Games.rules_text(), style="Muted.TLabel", wraplength=1100, justify="left").pack(
            anchor="w", padx=16, pady=(0, 16))
        grid = ttk.Frame(self)
        grid.pack(anchor="w", padx=16)
        self.values = {}
        for row, (key, title) in enumerate((("today", "Today"), ("week", "This week"))):
            ttk.Label(grid, text=title, style="CategoryTime.TLabel").grid(row=row, column=0, sticky="w", pady=6)
            value = tk.Label(grid, bg=COLOR_BG, fg=COLOR_TEXT, font=("Segoe UI", 28, "bold"))
            value.grid(row=row, column=1, sticky="w", padx=(24, 16))
            detail = ttk.Label(grid, style="Muted.TLabel")
            detail.grid(row=row, column=2, sticky="w")
            self.values[key] = (value, detail)
        self.blocked = ttk.Label(self, style="Warning.TLabel", wraplength=1100, justify="left")
        self.blocked.pack(anchor="w", padx=16, pady=(16, 0))
        ttk.Label(self, text="Both computers' game time, updated about once a minute while a game is open.",
                  style="Muted.TLabel").pack(anchor="w", padx=16, pady=(8, 0))

        ttk.Label(self, text=f"YouTube before {cutoff_rule()}", style="Heading.TLabel").pack(
            anchor="w", padx=16, pady=(28, 6))
        ttk.Label(self, text=YouTube.rules_text(), style="Muted.TLabel", wraplength=1100, justify="left").pack(
            anchor="w", padx=16, pady=(0, 10))
        row = ttk.Frame(self)
        row.pack(anchor="w", padx=16)
        ttk.Label(row, text="Today", style="CategoryTime.TLabel").pack(side="left")
        self.youtube_value = tk.Label(row, bg=COLOR_BG, fg=COLOR_TEXT, font=("Segoe UI", 28, "bold"))
        self.youtube_value.pack(side="left", padx=(24, 16))
        self.youtube_detail = ttk.Label(row, style="Muted.TLabel")
        self.youtube_detail.pack(side="left")

    def refresh(self):
        now = datetime.now()
        s = Games.status(now)
        first = Work_Goals.week_start(now.date())
        for key, limit, extra in (("today", s["daily_limit"], day_label(now.date())),
                                  ("week", s["weekly_limit"], Work_Goals.week_label(first))):
            value, detail = self.values[key]
            over = s[key] >= limit
            value.configure(text=format_seconds(s[key]), fg=COLOR_OVERDUE if over else COLOR_TEXT)
            detail.configure(text=f"of {format_seconds(limit)}  ({extra})")
        self.blocked.configure(text=f"Games are blocked right now: {s['blocked'][0]}." if s["blocked"] else "")
        y = YouTube.status(now)
        self.youtube_value.configure(text=format_seconds(y["used"]),
                                     fg=COLOR_OVERDUE if y["blocked"] else COLOR_TEXT)
        self.youtube_detail.configure(text=f"of {format_seconds(y['limit'])}" + (
            f"  (blocked until {YouTube.cutoff_label(now)})" if y["blocked"] else
            "" if y["limited"] else f"  (it's after {YouTube.cutoff_label(now)}: no limit until tomorrow morning)"))
