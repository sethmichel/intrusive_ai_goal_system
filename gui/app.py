import ctypes
import json
import os
import sys
import tkinter as tk
import traceback
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from tkinter import messagebox, simpledialog, ttk
from tkinter import font as tkfont

GUI_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(GUI_DIR)
sys.path.insert(0, os.path.join(REPO_DIR, "monitoring_system"))
sys.path.insert(0, os.path.join(REPO_DIR, "goal_system"))

from App_Log import log, send_output_to_log

# opened from the tray it runs under pythonw.exe, where stdout/stderr are None and tracebacks
# would vanish -- keep them in the shared log file instead
send_output_to_log()

import Discord_Notifier
import Work_Goals
import goals
from Config import BLOCKED_CATEGORY, LOG_PATH, SERVER_HOST, SERVER_PORT
from Item_Categories import check_new_category_name, get_category_names, set_category
from Server import CONTROL_HEADER, CONTROL_HEADER_VALUE, GUI_PID_HEADER
from Summary_Reader import (DAY_ABBREVIATIONS, UNCATEGORIZED, category_kind, category_totals, format_day_label,
                            get_range_options, load_summary)
from Tracker import acquire_single_instance_lock
from Work_Mode import worked_seconds_by_day

'''
local tkinter GUI for the goal + monitoring systems (no Pi, no phone). Four screens, switched
from the top bar:
  - Goals (home):   add goals, check them off, delete typos. Done goals sink to the bottom
                    greyed out; overdue not-done goals turn red. See goal_system/goals.py for
                    when a goal moves to history.
  - Goal History:   past goals with their due date and whether they were done on time.
  - Monitoring Data: a dropdown (this week / this month / last 14 days); picking an option
                    jumps straight to a summary of apps + websites for that range, read from the
                    monitoring system's monthly summary CSVs, with per-category totals above it
                    and a search box that filters the table as you type. Clicking a row's Type
                    (or right-clicking the row) opens a category dropdown that saves the choice
                    to Categorizing_Items.json (see monitoring_system/Item_Categories.py).
  - Work Goals:     set today's / tomorrow's work goal (hours of work mode time) and see the last
                    month day by day: met, missed, or no goal set (monitoring_system/Work_Goals.py).
The top bar also shows today's work mode time and, on the far right, the work mode button: it starts
work mode right away, or (while it's on) asks the tracker to open its "end work mode?" friction window.
Work mode itself runs in the tracker (monitoring_system/Work_Mode.py); this window only talks to it
over the tracker's localhost server, so the button is disabled while the tracker isn't running.
Run via RUN_GUI.py at the repo root (or `python gui/app.py`); the tray app (computer_app/launcher.py)
opens it the same way. Only one window at a time: starting it again focuses the open one.
'''

WINDOW_TITLE = "Activity Tracker"
GUI_LOCK_NAME = "ActivityTracker_GUI_SingleInstance"
DAY_CHECK_MS = 60_000  # how often to check whether the date rolled over while the window is open
STATUS_POLL_MS = 5_000  # how often the work mode button / today's work time ask the tracker for news
TRACKER_URL = f"http://{SERVER_HOST}:{SERVER_PORT}"
WORK_LOG_DAYS = 31  # rows in the Work Goals table (plus tomorrow)
# ignore any system proxy: the tracker is always on this machine
_tracker_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

COLOR_BG = "#ffffff"
COLOR_TEXT = "#1f1f1f"
COLOR_DONE = "#a0a0a0"
COLOR_OVERDUE = "#c62828"
COLOR_OVERDUE_BG = "#fdecea"
COLOR_BLOCKED_BG = "#ffd6d6"  # monitoring rows in the blocked category (from the blocked-content file)
COLOR_ROW_BORDER = "#e6e6e6"
COLOR_MUTED = "#6b6b6b"
COLOR_MET = "#2e7d32"
COLOR_WORK_ON = "#2e7d32"
COLOR_WORK_PAUSED = "#ef6c00"
CATEGORIES_PER_ROW = 2  # monitoring screen's category-totals panel
CATEGORIZE_HINT = ("Click an item's Type (or right-click it) to change its category. "
                   "Ctrl/Shift-click or Ctrl+A to pick several first.")
TYPE_COLUMN = "#2"  # the "kind" column, as Treeview.identify_column() names it
SHIFT_OR_CONTROL = 0x0001 | 0x0004  # event.state bits


def parse_due_date(text, today):
    """Accepts 'YYYY-MM-DD', 'M/D/YYYY', 'M/D/YY', or 'M/D'. 'M/D' means the next time that
    date comes around (this year, or next year if it's already passed)."""
    text = text.strip()
    try:
        return date.fromisoformat(text)
    except ValueError:
        pass
    parts = text.replace("-", "/").split("/")
    try:
        if len(parts) == 2:
            month, day = int(parts[0]), int(parts[1])
            d = date(today.year, month, day)
            return d if d >= today else date(today.year + 1, month, day)
        if len(parts) == 3:
            month, day, year = int(parts[0]), int(parts[1]), int(parts[2])
            if year < 100:
                year += 2000
            return date(year, month, day)
    except ValueError:
        pass
    raise ValueError(f"Couldn't read due date {text!r}. Use M/D, M/D/YYYY, or YYYY-MM-DD.")


def format_due(d, today):
    """'9/13 Sun' this year, '1/5/2027 Tue' otherwise."""
    if d.year == today.year:
        return format_day_label(d)
    return f"{d.month}/{d.day}/{d.year} {DAY_ABBREVIATIONS[d.weekday()]}"


def tracker_request(path, method="GET"):
    """Ask the tracker's work mode endpoints (monitoring_system/Server.py). Returns its JSON reply, or
    None if the tracker isn't running / didn't answer."""
    request = urllib.request.Request(
        TRACKER_URL + path, method=method, data=b"" if method == "POST" else None,
        headers={CONTROL_HEADER: CONTROL_HEADER_VALUE, GUI_PID_HEADER: str(os.getpid())})
    try:
        with _tracker_opener.open(request, timeout=2) as response:
            return json.loads(response.read())
    except (urllib.error.URLError, OSError, ValueError):
        return None


def format_seconds(seconds):
    """3930 -> '1h 05m', 300 -> '5m', 20 -> '<1m', 0 -> '0m'"""
    if not seconds:
        return "0m"
    hours, remainder = divmod(int(seconds), 3600)
    minutes = remainder // 60
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m"
    return "<1m"


class ScrollableFrame(ttk.Frame):
    """A vertically scrollable area; put child widgets in self.inner. Mouse wheel scrolls it
    while the pointer is over it."""

    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, bg=COLOR_BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=COLOR_BG)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._window, width=e.width))
        self.bind_all("<MouseWheel>", self._on_mousewheel, add="+")

    def _on_mousewheel(self, event):
        # the wheel event goes to whatever widget is under the pointer (a row label, checkbox, ...),
        # so check that it's inside this frame rather than relying on <Enter>/<Leave>
        hovered = self.winfo_containing(event.x_root, event.y_root)
        if hovered is None or not str(hovered).startswith(str(self)):
            return
        # only scroll when the content is taller than the visible area
        if self.inner.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-event.delta / 120), "units")

    def clear(self):
        for child in self.inner.winfo_children():
            child.destroy()
        self.canvas.yview_moveto(0)


class HomeScreen(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self._check_vars = []  # keep IntVars alive; tkinter drops the checkbox state if they're GC'd

        ttk.Label(self, text="Goals", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))

        add_row = ttk.Frame(self)
        add_row.pack(fill="x", padx=16, pady=(0, 4))
        ttk.Label(add_row, text="New goal").grid(row=0, column=0, sticky="w")
        self.name_entry = ttk.Entry(add_row)
        self.name_entry.grid(row=0, column=1, sticky="ew", padx=(6, 12))
        ttk.Label(add_row, text="Due").grid(row=0, column=2, sticky="w")
        self.due_entry = ttk.Entry(add_row, width=12)
        self.due_entry.grid(row=0, column=3, padx=(6, 12))
        ttk.Button(add_row, text="Add", command=self._add).grid(row=0, column=4)
        add_row.columnconfigure(1, weight=1)
        for entry in (self.name_entry, self.due_entry):
            entry.bind("<Return>", lambda e: self._add())

        self.message = ttk.Label(self, text="Due date: M/D, M/D/YYYY, or YYYY-MM-DD", style="Muted.TLabel")
        self.message.pack(anchor="w", padx=16, pady=(0, 8))

        self.list = ScrollableFrame(self)
        self.list.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def _add(self):
        name = self.name_entry.get().strip()
        if not name:
            self._show_message("Type a goal name first.", error=True)
            return
        try:
            due = parse_due_date(self.due_entry.get(), self.app.today)
        except ValueError as e:
            self._show_message(str(e), error=True)
            return
        goals.add_goal(name, due)
        self.name_entry.delete(0, "end")
        self.due_entry.delete(0, "end")
        self.name_entry.focus_set()
        self._show_message(f"Added \"{name}\" (due {format_due(due, self.app.today)}).")
        self.refresh()

    def _show_message(self, text, error=False):
        self.message.configure(text=text, style="Error.TLabel" if error else "Muted.TLabel")

    def _toggle(self, goal_id, var):
        goals.set_done(goal_id, bool(var.get()), self.app.today)
        self.refresh()

    def _delete(self, goal):
        if messagebox.askyesno("Delete goal", f"Delete \"{goal['name']}\"? This can't be undone.", parent=self):
            goals.delete_goal(goal["id"])
            self.refresh()

    def refresh(self):
        today = self.app.today
        self.list.clear()
        self._check_vars = []
        active = goals.get_active_goals(today)

        if not active:
            tk.Label(self.list.inner, text="No goals yet. Add one above.", bg=COLOR_BG, fg=COLOR_MUTED,
                     font=self.app.body_font).pack(anchor="w", pady=12)
            return

        for goal in active:
            overdue = goals.is_overdue(goal, today)
            fg = COLOR_DONE if goal["done"] else COLOR_OVERDUE if overdue else COLOR_TEXT
            bg = COLOR_OVERDUE_BG if overdue else COLOR_BG

            border = tk.Frame(self.list.inner, bg=COLOR_ROW_BORDER)
            border.pack(fill="x", pady=(0, 1))
            row = tk.Frame(border, bg=bg, padx=6, pady=6)
            row.pack(fill="x")

            var = tk.IntVar(value=1 if goal["done"] else 0)
            self._check_vars.append(var)
            tk.Checkbutton(row, variable=var, bg=bg, activebackground=bg,
                           command=lambda gid=goal["id"], v=var: self._toggle(gid, v)).grid(row=0, column=0)

            tk.Label(row, text=goal["name"], bg=bg, fg=fg, font=self.app.body_font, anchor="w",
                     justify="left", wraplength=520).grid(row=0, column=1, sticky="ew", padx=(4, 12))

            due_text = format_due(goals.due_date_of(goal), today)
            if overdue:
                due_text += "  (overdue)"
            tk.Label(row, text=due_text, bg=bg, fg=fg, font=self.app.body_font).grid(row=0, column=2, padx=(0, 8))

            tk.Button(row, text="✕", relief="flat", bd=0, bg=bg, fg=COLOR_MUTED, activebackground=bg,
                      cursor="hand2", command=lambda g=goal: self._delete(g)).grid(row=0, column=3)
            row.columnconfigure(1, weight=1)


class HistoryScreen(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        ttk.Label(self, text="Goal History", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        self.summary = ttk.Label(self, style="Muted.TLabel")
        self.summary.pack(anchor="w", padx=16, pady=(0, 8))

        table = ttk.Frame(self)
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.tree = ttk.Treeview(table, columns=("name", "due", "on_time"), show="headings")
        self.tree.heading("name", text="Goal", anchor="w")
        self.tree.heading("due", text="Due date", anchor="w")
        self.tree.heading("on_time", text="Done on time?", anchor="w")
        self.tree.column("name", width=420, anchor="w")
        self.tree.column("due", width=150, anchor="w", stretch=False)
        self.tree.column("on_time", width=150, anchor="w", stretch=False)
        self.tree.tag_configure("late", foreground=COLOR_OVERDUE)
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def refresh(self):
        today = self.app.today
        self.tree.delete(*self.tree.get_children())
        history = goals.get_history_goals(today)
        on_time_count = 0
        for goal in history:
            on_time = goals.was_on_time(goal)
            on_time_count += on_time
            self.tree.insert("", "end", values=(
                goal["name"],
                format_due(goals.due_date_of(goal), today),
                "Yes" if on_time else "No (late)",
            ), tags=() if on_time else ("late",))
        if history:
            self.summary.configure(text=f"{on_time_count} of {len(history)} done on time")
        else:
            self.summary.configure(text="No past goals yet. Done goals show up here once their due date passes.")


class MonitoringScreen(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        self.heading = ttk.Label(self, text="Monitoring Data", style="Heading.TLabel")
        self.heading.pack(anchor="w", padx=16, pady=(12, 6))
        self.summary = ttk.Label(self, style="Muted.TLabel")
        self.summary.pack(anchor="w", padx=16, pady=(0, 8))

        # per-category totals, CATEGORIES_PER_ROW to a row; hidden when the range has no data
        self.category_panel = ttk.Frame(self)

        # filters the table as you type (case-insensitive, matches anywhere in the name). It only
        # filters the already-loaded entries, so it's cheap enough to rerun on every keystroke.
        # The query is kept when switching ranges.
        self.entries = []
        self.search_row = search_row = ttk.Frame(self)
        search_row.pack(fill="x", padx=16, pady=(0, 8))
        ttk.Label(search_row, text="Search:").pack(side="left")
        self.search_var = tk.StringVar()
        self.search_var.trace_add("write", lambda *_: self._fill_table())
        search_entry = ttk.Entry(search_row, textvariable=self.search_var, width=32)
        search_entry.pack(side="left", padx=(8, 8))
        search_entry.bind("<Escape>", lambda e: self.search_var.set(""))
        ttk.Button(search_row, text="Clear", command=lambda: self.search_var.set("")).pack(side="left")
        self.match_label = ttk.Label(search_row, style="CategoryTime.TLabel")
        self.match_label.pack(side="left", padx=(16, 0))

        self.categorize_message = ttk.Label(self, text=CATEGORIZE_HINT, style="Muted.TLabel")
        self.categorize_message.pack(anchor="w", padx=16, pady=(0, 6))

        self.range = None        # (label, start, end) on screen, to reload after recategorizing
        self._row_entries = {}   # tree row id -> entry
        self.category_menu = tk.Menu(self, tearoff=False)
        self._menu_choice = tk.StringVar()  # ticks the selected rows' current category in the menu

        self.table = table = ttk.Frame(self)
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.tree = ttk.Treeview(table, columns=("name", "kind", "time"), show="headings")
        self.tree.heading("name", text="App / Website", anchor="w")
        self.tree.heading("kind", text="Type ▾", anchor="w")
        self.tree.heading("time", text="Time", anchor="e")
        self.tree.column("name", width=420, anchor="w")
        self.tree.column("kind", width=140, anchor="w", stretch=False)
        self.tree.column("time", width=120, anchor="e", stretch=False)
        self.tree.tag_configure("blocked", background=COLOR_BLOCKED_BG, foreground=COLOR_OVERDUE)
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")
        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<Button-3>", self._open_category_menu)
        self.tree.bind("<Control-a>", lambda e: self.tree.selection_set(self.tree.get_children()) or "break")

    def show_range(self, label, start, end):
        today = self.app.today
        self.range = (label, start, end)
        self._show_message(CATEGORIZE_HINT)
        if start == end:
            self.heading.configure(text=f"Monitoring Data: {format_due(start, today)}")
        else:
            self.heading.configure(text=f"Monitoring Data: {label} ({format_due(start, today)} – {format_due(end, today)})")

        entries, days_with_data = load_summary(start, end)
        self.entries = entries
        self._fill_table()

        self._show_category_totals(entries)
        if entries:
            total = sum(e["seconds"] for e in entries)
            day_word = "day" if len(days_with_data) == 1 else "days"
            self.summary.configure(text=f"Total {format_seconds(total)} across {len(days_with_data)} {day_word} "
                                        f"with data. Today isn't included until it's summarized after midnight.")
        else:
            self.summary.configure(text="No summarized data for this range. Days get summarized after they end "
                                        "(at midnight, or the next time the tracker starts).")

    def _fill_table(self):
        """Show self.entries in the table, narrowed to names containing the search text."""
        query = self.search_var.get().strip().lower()
        shown = [e for e in self.entries if query in e["name"].lower()] if query else self.entries

        self.tree.delete(*self.tree.get_children())
        self._row_entries = {}
        for entry in shown:
            tags = ("blocked",) if entry["kind"] == BLOCKED_CATEGORY else ()
            row = self.tree.insert("", "end", values=(entry["name"], entry["kind"], format_seconds(entry["seconds"])),
                                   tags=tags)
            self._row_entries[row] = entry
        self.tree.yview_moveto(0)

        if not query:
            self.match_label.configure(text="")
        elif shown:
            match_word = "match" if len(shown) == 1 else "matches"
            self.match_label.configure(
                text=f"{len(shown)} {match_word} · {format_seconds(sum(e['seconds'] for e in shown))}")
        else:
            self.match_label.configure(text="No matches")

    def _show_message(self, text, error=False):
        self.categorize_message.configure(text=text, style="Error.TLabel" if error else "Muted.TLabel")

    def _on_click(self, event):
        """A plain click on a Type cell opens the category menu; anything else (and Shift/Ctrl-clicks,
        which build up a multi-row selection) falls through to the Treeview's normal selecting."""
        if (self.tree.identify_region(event.x, event.y) != "cell"
                or self.tree.identify_column(event.x) != TYPE_COLUMN
                or event.state & SHIFT_OR_CONTROL):
            return None
        return self._open_category_menu(event)

    def _open_category_menu(self, event):
        """Pop up the category choices for the clicked row -- or for every selected row, if the
        clicked one is part of a multi-row selection."""
        row = self.tree.identify_row(event.y)
        if not row:
            return None
        self.tree.focus_set()
        if row not in self.tree.selection():
            self.tree.selection_set(row)
        self.tree.focus(row)

        selected = [self._row_entries[r] for r in self.tree.selection() if r in self._row_entries]
        targets = [e for e in selected if e["kind"] != BLOCKED_CATEGORY]
        if not targets:
            self._show_message("Blocked content can't be recategorized here; it's set in the blocked-content "
                               "file outside the repo.", error=True)
            return "break"

        categories = get_category_names()
        kinds = {e["kind"] for e in targets}
        current = next((c for c in categories if kinds == {category_kind(c)}), "")
        if kinds <= {"App", "Website"}:
            current = UNCATEGORIZED
        self._menu_choice.set(current)

        menu = self.category_menu
        menu.delete(0, "end")
        item_word = "item" if len(targets) == 1 else "items"
        menu.add_command(label=f"Category for {len(targets)} {item_word}:", state="disabled")
        for category in categories + [UNCATEGORIZED]:
            if category == UNCATEGORIZED:
                menu.add_separator()
            menu.add_radiobutton(label=category, value=category, variable=self._menu_choice,
                                 command=lambda c=category: self._apply_category(targets, c))
        menu.add_command(label="New category…", command=lambda: self._new_category(targets))
        menu.tk_popup(event.x_root, event.y_root)
        return "break"

    def _new_category(self, targets):
        name = simpledialog.askstring("New category", "Name for the new category:", parent=self)
        if name is None:
            return
        try:
            name = check_new_category_name(name)
        except ValueError as e:
            self._show_message(str(e), error=True)
            return
        # typing an existing category's name (in any case) just uses that one
        existing = {c.lower(): c for c in get_category_names()}
        self._apply_category(targets, existing.get(name.lower(), name))

    def _apply_category(self, targets, category):
        """Write targets' raw names into `category` (UNCATEGORIZED removes them from every
        category), then reload the table where it was scrolled to."""
        if category == UNCATEGORIZED:
            targets = [e for e in targets if e["kind"] not in ("App", "Website")]
        else:
            targets = [e for e in targets if e["kind"] != category_kind(category)]
        if not targets:
            self._show_message(f"Already in {category}.")
            return

        raw_names = [name for e in targets for name in e["raw_names"]]
        _, skipped_blocked = set_category(raw_names, None if category == UNCATEGORIZED else category)

        scrolled_to = self.tree.yview()[0]
        self.show_range(*self.range)
        self.tree.yview_moveto(scrolled_to)

        moved = len(raw_names) - skipped_blocked
        item_word = "item" if moved == 1 else "items"
        message = f"Moved {moved} {item_word} to {category} (saved to Categorizing_Items.json)."
        if skipped_blocked:
            message += f" Skipped {skipped_blocked} that match blocked content."
        self._show_message(message)

    def _show_category_totals(self, entries):
        for child in self.category_panel.winfo_children():
            child.destroy()
        if not entries:
            self.category_panel.pack_forget()
            return
        for i, (category, seconds) in enumerate(category_totals(entries)):
            row, pair = divmod(i, CATEGORIES_PER_ROW)
            if category == BLOCKED_CATEGORY:
                name_style, time_style = "CategoryBlocked.TLabel", "CategoryBlockedTime.TLabel"
            else:
                name_style, time_style = "TLabel", "CategoryTime.TLabel"
            ttk.Label(self.category_panel, text=f"{category}:", style=name_style).grid(
                row=row, column=pair * 2, sticky="w", padx=(0 if pair == 0 else 32, 8), pady=1)
            ttk.Label(self.category_panel, text=format_seconds(seconds), style=time_style).grid(
                row=row, column=pair * 2 + 1, sticky="w", pady=1)
        self.category_panel.pack(anchor="w", padx=16, pady=(0, 10), before=self.search_row)


class WorkGoalsScreen(ttk.Frame):
    """Set today's / tomorrow's work goal, and the last month of results, one row per day."""

    RESULT_LABELS = {
        Work_Goals.MET: "Met",
        Work_Goals.MISSED: "Missed",
        Work_Goals.NO_GOAL: "No goal set",
        Work_Goals.IN_PROGRESS: "In progress",
        Work_Goals.UPCOMING: "Upcoming",
        Work_Goals.NOT_TRACKED: "Before tracking started",
    }

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        ttk.Label(self, text="Work Goals", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        ttk.Label(self, text=Work_Goals.rules_text(), style="Muted.TLabel", wraplength=800,
                  justify="left").pack(anchor="w", padx=16, pady=(0, 10))

        form = ttk.Frame(self)
        form.pack(fill="x", padx=16, pady=(0, 4))
        self.rows = {}
        for i, which in enumerate(("today", "tomorrow")):
            title = ttk.Label(form, style="CategoryTime.TLabel")
            title.grid(row=i, column=0, sticky="w", pady=3)
            state = ttk.Label(form)
            state.grid(row=i, column=1, sticky="w", padx=(10, 16))
            entry = ttk.Entry(form, width=8)
            entry.grid(row=i, column=2, padx=(0, 6))
            button = ttk.Button(form, command=lambda w=which: self._set(w))
            button.grid(row=i, column=3)
            entry.bind("<Return>", lambda e, w=which: self._set(w))
            self.rows[which] = (title, state, entry, button)
        ttk.Label(form, text="hours, e.g. 3, 2.5 or 2:30", style="Muted.TLabel").grid(
            row=0, column=4, rowspan=2, sticky="w", padx=(12, 0))

        self.message = ttk.Label(self, style="Muted.TLabel")
        self.message.pack(anchor="w", padx=16, pady=(4, 2))
        self.summary = ttk.Label(self, style="CategoryTime.TLabel")
        self.summary.pack(anchor="w", padx=16, pady=(0, 2))
        self.alert_note = ttk.Label(self, style="Muted.TLabel")
        self.alert_note.pack(anchor="w", padx=16, pady=(0, 8))

        table = ttk.Frame(self)
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        self.tree = ttk.Treeview(table, columns=("day", "goal", "worked", "result"), show="headings")
        for column, text, width, anchor in (("day", "Date", 160, "w"), ("goal", "Goal", 110, "e"),
                                            ("worked", "Work mode time", 140, "e"), ("result", "Result", 200, "w")):
            self.tree.heading(column, text=text, anchor=anchor)
            self.tree.column(column, width=width, anchor=anchor, stretch=column == "result")
        self.tree.tag_configure("good", foreground=COLOR_MET)
        self.tree.tag_configure("bad", foreground=COLOR_OVERDUE, background=COLOR_OVERDUE_BG)
        self.tree.tag_configure("muted", foreground=COLOR_MUTED)
        scrollbar = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _day_label(self, d):
        return f"{d:%a} {d.month}/{d.day}"

    def _show_message(self, text, error=False):
        self.message.configure(text=text, style="Error.TLabel" if error else "Muted.TLabel")

    def _set(self, which):
        now = datetime.now()
        day = now.date() if which == "today" else now.date() + timedelta(days=1)
        _, _, entry, _ = self.rows[which]
        try:
            hours = Work_Goals.parse_hours(entry.get())
            if which == "today" and not messagebox.askyesno(
                    "Set today's work goal",
                    f"Set today's work goal to {Work_Goals.format_hm(hours * 3600)}?\n\n"
                    "Today's goal can't be changed once it's set.", parent=self):
                return
            Work_Goals.set_goal(day, hours, now)
        except ValueError as e:
            self._show_message(str(e), error=True)
            return
        entry.delete(0, "end")
        self._show_message(f"{which.capitalize()}'s goal is set to {Work_Goals.format_hm(hours * 3600)}.")
        self.refresh(keep_message=True)

    def refresh(self, keep_message=False):
        now = datetime.now()
        today = now.date()
        tomorrow = today + timedelta(days=1)
        goal_by_day = Work_Goals.load_goals()
        worked = worked_seconds_by_day()
        if self.app.tracker_status is not None:
            worked[today] = self.app.tracker_status.get("today_seconds", 0)  # includes the stretch still running
        start = Work_Goals.tracking_start()
        if not keep_message:
            self._show_message("")

        for which, day in (("today", today), ("tomorrow", tomorrow)):
            title, state, entry, button = self.rows[which]
            title.configure(text=f"{which.capitalize()} ({self._day_label(day)}):")
            goal = goal_by_day.get(day)
            allowed, reason = Work_Goals.can_set_goal(day, now)
            if goal is None:
                state.configure(text="no goal set yet" if allowed else f"no goal set. {reason}",
                                style="TLabel" if allowed else "Error.TLabel")
            else:
                extra = f", {format_seconds(worked.get(day, 0))} done so far" if which == "today" else ""
                state.configure(text=f"goal {Work_Goals.format_hm(goal)}{extra}", style="TLabel")
            button.configure(text="Change" if goal is not None else "Set")
            for widget in (entry, button):
                widget.configure(state="normal" if allowed else "disabled")

        self.tree.delete(*self.tree.get_children())
        days = [tomorrow] + [today - timedelta(days=i) for i in range(WORK_LOG_DAYS)]
        for d in days:
            result = Work_Goals.day_result(d, goal_by_day, worked, today, start)
            if d == tomorrow and d not in goal_by_day:
                continue
            goal = goal_by_day.get(d)
            tag = ("good",) if result == Work_Goals.MET else ("bad",) if result in Work_Goals.BAD_RESULTS else \
                ("muted",) if result in (Work_Goals.NOT_TRACKED, Work_Goals.UPCOMING) else ()
            self.tree.insert("", "end", values=(
                self._day_label(d) if d.year == today.year else f"{d.month}/{d.day}/{d.year}",
                Work_Goals.format_hm(goal) if goal is not None else "—",
                format_seconds(worked.get(d, 0)) if d <= today else "",
                self.RESULT_LABELS.get(result, result),
            ), tags=tag)

        yesterday = today - timedelta(days=1)
        if start is None:
            self.summary.configure(text="Friend alerts start once the tracker has run (from its next full day).")
        elif start > yesterday:
            self.summary.configure(text=f"Friend alerts count days from {self._day_label(start)} on.")
        else:
            bad = Work_Goals.bad_days_in_window(yesterday, goal_by_day, worked, today, start)
            limit = Work_Goals.BAD_DAYS_BEFORE_ALERT
            note = ("one more messages your friend" if len(bad) == limit - 1 else
                    "each new one messages your friend" if len(bad) >= limit else f"{limit} messages your friend")
            self.summary.configure(text=f"Bad days in the last {Work_Goals.BAD_DAY_WINDOW_DAYS} finished days: "
                                        f"{len(bad)} ({note})")
        notes = [] if Discord_Notifier.is_configured() else [
            "Friend alerts aren't set up yet (the Discord info file is missing or incomplete), so none are sent."]
        alert = Work_Goals.last_alert()
        try:
            alert_on, alert_about = date.fromisoformat(alert["on"]), date.fromisoformat(alert["about"])
        except (TypeError, KeyError, ValueError):
            alert_on = None
        if alert_on is not None:
            notes.append(f"Last friend alert: {self._day_label(alert_on)}, about {self._day_label(alert_about)} "
                         f"({'sent' if alert.get('sent') else 'not sent, see activity_tracker.log'}).")
        self.alert_note.configure(text=" ".join(notes))


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(WINDOW_TITLE)
        self.geometry("1050x680")
        self.minsize(870, 440)
        self.today = date.today()
        self.tracker_status = None  # last /work_mode/status reply, None while the tracker isn't answering

        self._setup_styles()

        top_bar = ttk.Frame(self, padding=(12, 10))
        top_bar.pack(fill="x")
        ttk.Button(top_bar, text="Goals", command=self.show_home).pack(side="left")
        ttk.Button(top_bar, text="Goal History", command=self.show_history).pack(side="left", padx=(8, 0))

        # clicking opens the dropdown; picking an option goes straight to that summary
        self.monitoring_menu = tk.Menu(self, tearoff=False, postcommand=self._build_monitoring_menu)
        ttk.Menubutton(top_bar, text="Monitoring Data", menu=self.monitoring_menu,
                       direction="below").pack(side="left", padx=(8, 0))
        ttk.Button(top_bar, text="Work Goals", command=self.show_work_goals).pack(side="left", padx=(8, 0))
        self.work_time_label = ttk.Label(top_bar, style="CategoryTime.TLabel")
        self.work_time_label.pack(side="left", padx=(16, 0))
        # far right; a tk.Button (not ttk) so its color can show the state
        self.work_button = tk.Button(top_bar, font=(self.body_font.actual("family"), 11, "bold"), padx=12,
                                     relief="groove", cursor="hand2", command=self._on_work_button)
        self.work_button.pack(side="right")
        self._button_default_bg = self.work_button.cget("bg")
        ttk.Separator(self, orient="horizontal").pack(fill="x")

        container = ttk.Frame(self)
        container.pack(fill="both", expand=True)
        container.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)
        self.home = HomeScreen(container, self)
        self.history = HistoryScreen(container, self)
        self.monitoring = MonitoringScreen(container, self)
        self.work_goals = WorkGoalsScreen(container, self)
        for screen in (self.home, self.history, self.monitoring, self.work_goals):
            screen.grid(row=0, column=0, sticky="nsew")

        self.current = None
        self._poll_status()
        self.show_home()
        self.after(DAY_CHECK_MS, self._check_day)

    # ── work mode (runs in the tracker; this only asks it) ──

    def _poll_status(self):
        self._apply_status(tracker_request("/work_mode/status"))
        self.after(STATUS_POLL_MS, self._poll_status)

    def _apply_status(self, status):
        self.tracker_status = status
        if status is None:
            today = worked_seconds_by_day().get(date.today(), 0)
            self.work_time_label.configure(text=f"Today's work mode time: {format_seconds(today)}")
            self.work_button.configure(text="Work mode (tracker not running)", state="disabled",
                                       bg=self._button_default_bg, fg=COLOR_TEXT)
            return
        learning = "" if status.get("enforce") else "  (learning mode)"
        self.work_time_label.configure(
            text=f"Today's work mode time: {format_seconds(status.get('today_seconds', 0))}{learning}")
        if status.get("starting"):
            self.work_button.configure(text="Checking the camera…", state="disabled",
                                       bg=self._button_default_bg, fg=COLOR_TEXT)
        elif not status.get("active"):
            self.work_button.configure(text="Start Work Mode", state="normal", bg=self._button_default_bg,
                                       fg=COLOR_TEXT)
        elif status.get("paused") or status.get("camera_problem"):
            word = "paused" if status.get("paused") else "camera problem"
            self.work_button.configure(text=f"Work mode {word} · End…", state="normal", bg=COLOR_WORK_PAUSED,
                                       fg="white", activebackground=COLOR_WORK_PAUSED)
        else:
            self.work_button.configure(text="Work mode ON · End…", state="normal", bg=COLOR_WORK_ON, fg="white",
                                       activebackground=COLOR_WORK_ON)

    def _on_work_button(self):
        status = self.tracker_status
        if status is None:
            return
        if status.get("active"):
            # the friction window is the tracker's: let it take the foreground from this window
            if status.get("tracker_pid"):
                ctypes.windll.user32.AllowSetForegroundWindow(int(status["tracker_pid"]))
            reply = tracker_request("/work_mode/stop", "POST")
        else:
            reply = tracker_request("/work_mode/start", "POST")
        if reply is None:
            messagebox.showerror(WINDOW_TITLE, "The tracker didn't answer. Is it running?", parent=self)
        elif not reply.get("ok") and reply.get("message"):
            messagebox.showinfo(WINDOW_TITLE, reply["message"], parent=self)
        self._apply_status(reply)

    def _setup_styles(self):
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            tkfont.nametofont(name).configure(size=11)
        self.body_font = tkfont.nametofont("TkDefaultFont")
        style = ttk.Style(self)
        style.configure("Heading.TLabel", font=(self.body_font.actual("family"), 16, "bold"))
        style.configure("Muted.TLabel", foreground=COLOR_MUTED)
        style.configure("Error.TLabel", foreground=COLOR_OVERDUE)
        bold = (self.body_font.actual("family"), 11, "bold")
        style.configure("CategoryTime.TLabel", font=bold)
        style.configure("CategoryBlocked.TLabel", foreground=COLOR_OVERDUE)
        style.configure("CategoryBlockedTime.TLabel", font=bold, foreground=COLOR_OVERDUE)
        style.configure("Treeview", rowheight=28)
        style.configure("Treeview.Heading", font=(self.body_font.actual("family"), 11, "bold"))

    def _build_monitoring_menu(self):
        # rebuilt every time it opens so the date list stays current if the window is left open
        self.monitoring_menu.delete(0, "end")
        for i, (label, start, end) in enumerate(get_range_options(self.today)):
            if i == 2:
                self.monitoring_menu.add_separator()
            self.monitoring_menu.add_command(
                label=label, command=lambda l=label, s=start, e=end: self.show_monitoring(l, s, e))

    def _show(self, screen):
        self.current = screen
        screen.tkraise()

    def show_home(self):
        self.home.refresh()
        self._show(self.home)

    def show_history(self):
        self.history.refresh()
        self._show(self.history)

    def show_monitoring(self, label, start, end):
        self.monitoring.show_range(label, start, end)
        self._show(self.monitoring)

    def show_work_goals(self):
        self.work_goals.refresh()
        self._show(self.work_goals)

    def _check_day(self):
        """If the window stays open past midnight, re-sort goals (turn overdue ones red,
        move finished ones to history)."""
        if date.today() != self.today:
            self.today = date.today()
            if self.current in (self.home, self.history, self.work_goals):
                self.current.refresh()
        self.after(DAY_CHECK_MS, self._check_day)

    def report_callback_exception(self, exc_type, exc_value, exc_tb):
        """A button/menu handler raised. Tk's default just prints it (which goes nowhere under
        pythonw), so the click would silently do nothing -- show it instead. The window stays up."""
        log_error("error in a GUI action", exc_type, exc_value, exc_tb)
        messagebox.showerror(WINDOW_TITLE, f"Something went wrong:\n\n{exc_value}\n\nDetails are in {LOG_PATH}",
                             parent=self)


def log_error(what, exc_type, exc_value, exc_tb):
    log(f"{what}\n{''.join(traceback.format_exception(exc_type, exc_value, exc_tb))}")


def focus_existing_window():
    """Bring the already-open GUI window to the front (restoring it if minimized)."""
    user32 = ctypes.windll.user32
    hwnd = user32.FindWindowW("TkTopLevel", WINDOW_TITLE)
    if not hwnd:
        return  # the other instance is still starting up; its window will appear on its own
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)


def main():
    lock = acquire_single_instance_lock(GUI_LOCK_NAME)  # held until this process exits
    if lock is None:
        focus_existing_window()
        return
    try:
        App().mainloop()
    except Exception:
        log_error("GUI crashed", *sys.exc_info())
        ctypes.windll.user32.MessageBoxW(
            None,
            f"The {WINDOW_TITLE} window crashed and closed.\n\n{sys.exc_info()[1]}\n\n"
            f"Monitoring is not affected. Details are in:\n{LOG_PATH}",
            WINDOW_TITLE,
            0x10 | 0x10000 | 0x40000,  # MB_ICONERROR | MB_SETFOREGROUND | MB_TOPMOST
        )


if __name__ == "__main__":
    main()
