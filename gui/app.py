import ctypes
import json
import os
import sys
import threading
import time
import tkinter as tk
import traceback
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont

GUI_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(GUI_DIR)
sys.path.insert(0, os.path.join(REPO_DIR, "monitoring_system"))

from App_Log import log, send_output_to_log

# opened from the tray it runs under pythonw.exe, where stdout/stderr are None and tracebacks
# would vanish -- keep them in the shared log file instead
send_output_to_log()

import Claude_Vision
import Discord_Notifier
import Games
import Library
import Long_Term_Goals
import Sync
import Sync_Checks
import Treadmill
import Update_Window
import Violations
import Work_Goals
from Config import (BLOCKED_CATEGORY, FREE_PASS_COOLDOWN_WEEKS, LIBRARY_VISITS_PER_WEEK, LOG_PATH,
                    LONG_WORK_DAY_HOURS, NEXT_SUBGOAL_HOURS, POMODORO_MAX_SECONDS, POMODORO_PRESET_MINUTES,
                    SERVER_HOST, SERVER_PORT, SUBGOAL_MAX_DAYS, UPDATE_WINDOW_HISTORY_IN_REPORT)
from Item_Categories import check_new_category_name, get_category_names, set_category
from Server import CONTROL_HEADER, CONTROL_HEADER_VALUE, GUI_PID_HEADER
from Summary_Reader import (DAY_ABBREVIATIONS, UNCATEGORIZED, category_kind, category_totals, format_day_label,
                            get_range_options, load_summary)
from Tracker import acquire_single_instance_lock
from Work_Goals import day_label, hour_label
from Work_Mode import worked_seconds_by_day

'''
local tkinter GUI for the accountability + monitoring systems (no Pi, no phone). Four screens, switched
from the top bar:
  - Long-Term Goals (home): long-term goal 1 and its subgoals -- set the next subgoal, send the image that
                    proves the current one is done (checked by Claude), and the done ones
                    (monitoring_system/Long_Term_Goals.py). Names come from the goals secrets file and
                    are only ever shown here, at runtime.
  - Monitoring Data: a dropdown (this week / this month / last 14 days); picking an option
                    jumps straight to a summary of apps + websites for that range, read from the
                    monitoring system's monthly summary CSVs, with per-category totals above it
                    and a search box that filters the table as you type. Clicking a row's Type
                    (or right-clicking the row) opens a category dropdown that saves the choice
                    to Categorizing_Items.json (see monitoring_system/Item_Categories.py).
  - Work Goals:     set today's / tomorrow's work goal (hours of work mode time) and library days, send a
                    library photo, use the free pass, the 5-hour-day status, and the last month day by day
                    (monitoring_system/Work_Goals.py, Library.py).
  - Friend Reports: every violation (waiting for the 9 AM report, sent, or excused) and the last report
                    (monitoring_system/Violations.py), plus recent update windows.
The top bar also shows today's work mode time (both machines'), when the other machine last synced (two-machine
sync, monitoring_system/Sync.py: every screen shows both machines' data merged), an open update window, and, on
the far right, the work mode button: it starts work mode right away, or (while it's on) asks the tracker to open its "end work mode?"
friction window. Work mode itself runs in the tracker (monitoring_system/Work_Mode.py); this window only
talks to it over the tracker's localhost server, so the button is disabled while the tracker isn't running.
Claude checks (photos, proof images) run on a background thread so the window stays responsive.
Run via RUN_GUI.py at the repo root (or `python gui/app.py`); the tray app (computer_app/launcher.py)
opens it the same way. Only one window at a time: starting it again focuses the open one.
'''

WINDOW_TITLE = "Activity Tracker"
GUI_LOCK_NAME = "ActivityTracker_GUI_SingleInstance"
DAY_CHECK_MS = 60_000  # how often to check whether the date rolled over while the window is open
STATUS_POLL_MS = 5_000  # how often the work mode button / today's work time ask the tracker for news
TRACKER_URL = f"http://{SERVER_HOST}:{SERVER_PORT}"
WORK_LOG_DAYS = 31  # rows in the Work Goals table (plus tomorrow)
REPORT_ROWS = 200  # rows in the Friend Reports table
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
COLOR_WARNING = "#ef6c00"
COLOR_WEEK_BG = "#eef1f5"  # the Work Goals table's row above each week
CATEGORIES_PER_ROW = 2  # monitoring screen's category-totals panel
CATEGORIZE_HINT = ("Click an item's Type (or right-click it) to change its category. "
                   "Ctrl/Shift-click or Ctrl+A to pick several first.")
TYPE_COLUMN = "#2"  # the "kind" column, as Treeview.identify_column() names it
SHIFT_OR_CONTROL = 0x0001 | 0x0004  # event.state bits
IMAGE_TYPES = [("Images", "*.heic *.heif *.jpg *.jpeg *.png *.webp"), ("All files", "*.*")]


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


def format_due(d, today):
    """'9/13 Sun' this year, '1/5/2027 Tue' otherwise."""
    if d.year == today.year:
        return format_day_label(d)
    return f"{d.month}/{d.day}/{d.year} {DAY_ABBREVIATIONS[d.weekday()]}"


def clock(moment):
    return hour_label(moment.hour, moment.minute)


def when_label(moment, today):
    """'3:05 PM' today, 'Wed 12/3 3:05 PM' otherwise."""
    return clock(moment) if moment.date() == today else f"{day_label(moment.date())} {clock(moment)}"


def ago(seconds):
    """'just now', '12 min ago', '3 h ago', '2 days ago'"""
    seconds = max(0, int(seconds))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 48 * 3600:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} days ago"


def sync_status(now):
    """(text, warning?) for the top bar: when the other machine last synced, or that sync is off."""
    if not Sync.enabled():
        return "Sync off", False
    others = Sync.peers()
    if not others:
        return "Sync on · no other computer yet", False
    parts, warning = [], False
    for device in others:
        name = Sync.label(device)
        name = name[0].upper() + name[1:]
        last = Sync.last_alive(device)
        if last is None:
            parts.append(f"{name} hasn't synced yet")
            continue
        silent_days = Sync_Checks.silent_warning_level(device, now)
        if silent_days is not None:
            warning = True
            parts.append(f"{name} last synced {silent_days} days ago: turn it on")
        else:
            parts.append(f"{name} last synced {ago((now - last).total_seconds())}")
    return " · ".join(parts), warning


def parse_iso(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def run_in_background(widget, fn, on_done):
    """Run fn() on a thread (a Claude check takes seconds) and call on_done(result, error) back on the Tk
    thread. Unexpected errors are logged with their traceback."""
    outcome = {}

    def work():
        try:
            outcome["result"] = fn()
        except Exception as e:
            outcome["error"] = e
            if not isinstance(e, (ValueError, Claude_Vision.VisionError)):
                log(f"error in a background GUI action\n{traceback.format_exc()}")

    thread = threading.Thread(target=work, name="gui-background", daemon=True)
    thread.start()

    def check():
        if thread.is_alive():
            widget.after(200, check)
        else:
            on_done(outcome.get("result"), outcome.get("error"))
    widget.after(200, check)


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


def make_table(parent, columns):
    """A Treeview with a scrollbar; columns = [(id, heading, width, anchor, stretch)]."""
    frame = ttk.Frame(parent)
    tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings")
    for column, text, width, anchor, stretch in columns:
        tree.heading(column, text=text, anchor=anchor)
        tree.column(column, width=width, anchor=anchor, stretch=stretch)
    tree.tag_configure("good", foreground=COLOR_MET)
    tree.tag_configure("bad", foreground=COLOR_OVERDUE, background=COLOR_OVERDUE_BG)
    tree.tag_configure("muted", foreground=COLOR_MUTED)
    tree.tag_configure("week", background=COLOR_WEEK_BG, font=("Segoe UI", 10, "bold"))
    tree.tag_configure("weekbad", background=COLOR_WEEK_BG, foreground=COLOR_OVERDUE, font=("Segoe UI", 10, "bold"))
    scrollbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scrollbar.set)
    tree.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")
    return frame, tree


class LongTermGoalsScreen(ttk.Frame):
    """Long-term goal 1: the current subgoal (and proof for it), setting the next one, the done ones."""

    RULES = (f"One subgoal at a time. Each is due by 11:59 PM on its due date, at most {SUBGOAL_MAX_DAYS} days after "
             f"the day it's set, and can't be changed once set. It's done when an image proving it "
             f"passes Claude's check. Every day it's overdue, and every {NEXT_SUBGOAL_HOURS} "
             f"hours after one is done without the next one set, goes in your friend's 9 AM report.")

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.busy = False
        ttk.Label(self, text="Long-Term Goals", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        ttk.Label(self, text=self.RULES, style="Muted.TLabel", wraplength=900, justify="left").pack(
            anchor="w", padx=16, pady=(0, 10))
        self.body = ttk.Frame(self)
        self.body.pack(fill="x", padx=16)
        self.message = ttk.Label(self, style="Muted.TLabel", wraplength=900, justify="left")
        self.message.pack(anchor="w", padx=16, pady=(6, 4))
        ttk.Label(self, text="Done subgoals", style="CategoryTime.TLabel").pack(anchor="w", padx=16, pady=(6, 4))
        table, self.tree = make_table(self, [("number", "#", 50, "e", False), ("name", "Subgoal", 380, "w", True),
                                             ("set", "Set", 120, "w", False), ("due", "Due", 120, "w", False),
                                             ("done", "Done", 170, "w", False)])
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def _show_message(self, text, error=False):
        self.message.configure(text=text, style="Error.TLabel" if error else "Muted.TLabel")

    def refresh(self):
        now = datetime.now()
        today = now.date()
        for child in self.body.winfo_children():
            child.destroy()
        goal = Long_Term_Goals.load_goal()

        if goal is None:
            ttk.Label(self.body, text="Long-term goal 1 doesn't have a name yet.").grid(row=0, column=0, columnspan=3,
                                                                                         sticky="w", pady=(0, 6))
            ttk.Label(self.body, text="Name").grid(row=1, column=0, sticky="w")
            self.goal_entry = ttk.Entry(self.body, width=50)
            self.goal_entry.grid(row=1, column=1, padx=(6, 10), sticky="w")
            self.goal_entry.bind("<Return>", lambda e: self._create_goal())
            ttk.Button(self.body, text="Create", command=self._create_goal).grid(row=1, column=2)
            self._fill_done(None, today)
            return

        ttk.Label(self.body, text=f"Long-term goal 1: {goal['name']}", style="CategoryTime.TLabel",
                  wraplength=900).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 8))
        current = goal["current"]
        if goal["completed"]:
            ttk.Label(self.body, text="Marked completed. No more subgoals are asked for.", style="Good.TLabel").grid(
                row=1, column=0, columnspan=4, sticky="w")
        elif current is not None:
            due = current["due_date"]
            days_left = (due - today).days
            if days_left > 1:
                state, style = f"{days_left} days left", "TLabel"
            elif days_left == 1:
                state, style = "due tomorrow", "TLabel"
            elif days_left == 0:
                state, style = "due today (by 11:59 PM)", "Warning.TLabel"
            else:
                state, style = (f"{-days_left} day{'s' if days_left != -1 else ''} overdue: every day until it's done "
                                f"goes in your friend's report"), "Error.TLabel"
            ttk.Label(self.body, text=f"Current subgoal {current['number']}: {current['name']}", wraplength=900).grid(
                row=1, column=0, columnspan=4, sticky="w")
            ttk.Label(self.body, text=f"Set {day_label(current['start_date'])} · due {day_label(due)} · {state}",
                      style=style).grid(row=2, column=0, columnspan=4, sticky="w", pady=(2, 8))
            self.proof_button = ttk.Button(self.body, text="Send proof it's done…", command=self._send_proof,
                                           state="disabled" if self.busy else "normal")
            self.proof_button.grid(row=3, column=0, sticky="w")
            ttk.Label(self.body, text="an image that proves it's done (a screenshot is fine)",
                      style="Muted.TLabel").grid(row=3, column=1, columnspan=3, sticky="w", padx=(10, 0))
        else:
            deadline = Long_Term_Goals.next_subgoal_deadline(goal, Violations.tracking_start())
            if deadline is None:
                note, style = "Set the next subgoal.", "TLabel"
            elif deadline > now:
                note, style = (f"Set the next subgoal by {when_label(deadline, today)}, or it goes in your friend's "
                               f"report."), "Warning.TLabel"
            else:
                note, style = (f"The next subgoal was due to be set by {when_label(deadline, today)}. Every "
                               f"{NEXT_SUBGOAL_HOURS} hours without one goes in your friend's report."), "Error.TLabel"
            ttk.Label(self.body, text=note, style=style, wraplength=900).grid(row=1, column=0, columnspan=6,
                                                                              sticky="w", pady=(0, 6))
            ttk.Label(self.body, text=f"Subgoal {len(goal['done']) + 1}").grid(row=2, column=0, sticky="w")
            self.subgoal_entry = ttk.Entry(self.body, width=44)
            self.subgoal_entry.grid(row=2, column=1, padx=(6, 12), sticky="w")
            ttk.Label(self.body, text="Due").grid(row=2, column=2, sticky="w")
            self.due_choices = [today + timedelta(days=i) for i in range(SUBGOAL_MAX_DAYS + 1)]
            self.due_box = ttk.Combobox(self.body, state="readonly", width=12,
                                        values=[day_label(d) for d in self.due_choices])
            self.due_box.grid(row=2, column=3, padx=(6, 12))
            ttk.Button(self.body, text="Set subgoal", command=self._set_subgoal).grid(row=2, column=4)
            self.subgoal_entry.bind("<Return>", lambda e: self._set_subgoal())
        self._fill_done(goal, today)

    def _fill_done(self, goal, today):
        self.tree.delete(*self.tree.get_children())
        for subgoal in reversed(goal["done"] if goal else []):
            done_at = subgoal["completed_at"]
            late = (done_at.date() - subgoal["due_date"]).days
            done_text = when_label(done_at, today) + (f" ({late}d late)" if late > 0 else "")
            self.tree.insert("", "end", values=(subgoal["number"], subgoal["name"], day_label(subgoal["start_date"]),
                                                day_label(subgoal["due_date"]), done_text),
                             tags=("bad",) if late > 0 else ())

    def _create_goal(self):
        name = self.goal_entry.get().strip()
        try:
            if name and not messagebox.askyesno("Long-term goal 1", f"Name long-term goal 1:\n\n{name}\n\nIt can't "
                                                                    f"be renamed here afterwards.", parent=self):
                return
            Long_Term_Goals.create_goal(name)
        except ValueError as e:
            messagebox.showerror("Long-term goal 1", str(e), parent=self)
            return
        self._show_message("")
        self.refresh()

    def _set_subgoal(self):
        name = self.subgoal_entry.get().strip()
        index = self.due_box.current()
        if not name:
            messagebox.showerror("Set subgoal", "Type the subgoal's name.", parent=self)
            return
        if index < 0:
            messagebox.showerror("Set subgoal", "Pick its due date.", parent=self)
            return
        due = self.due_choices[index]
        if not messagebox.askyesno("Set subgoal", f"Set this subgoal, due {day_label(due)} at 11:59 PM?\n\n{name}\n\n"
                                                  f"It can't be changed once it's set.", parent=self):
            return
        try:
            Long_Term_Goals.set_subgoal(name, due)
        except ValueError as e:
            messagebox.showerror("Set subgoal", str(e), parent=self)
            return
        self._show_message(f"Subgoal set, due {day_label(due)}.")
        self.refresh()

    def _send_proof(self):
        path = filedialog.askopenfilename(parent=self, title="Image proving the subgoal is done",
                                          filetypes=IMAGE_TYPES)
        if not path:
            return
        self.busy = True
        self.proof_button.configure(state="disabled")
        self._show_message("Checking the image with Claude… (a few seconds)")
        run_in_background(self, lambda: Long_Term_Goals.submit_proof(path), self._proof_checked)

    def _proof_checked(self, result, error):
        self.busy = False
        self._show_message("")
        self.refresh()
        if error is not None:
            text = str(error) if isinstance(error, (ValueError, Claude_Vision.VisionError)) else \
                f"Something went wrong: {type(error).__name__}: {error}\n\nDetails are in {LOG_PATH}"
            messagebox.showerror("Proof not checked", text, parent=self)
            return
        approved, message = result
        if approved:
            messagebox.showinfo("Subgoal done", message, parent=self)
        else:
            messagebox.showwarning("Proof not accepted", f"{message}\n\nThe subgoal isn't done yet. You can send "
                                                         f"another image.", parent=self)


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
    """Today's / tomorrow's work goal and library day, the library photo, the free pass, the 5-hour-day
    status, and the last month of results, one row per day."""

    RESULT_LABELS = {
        Work_Goals.MET: "Met",
        Work_Goals.MISSED: "Missed",
        Work_Goals.NO_GOAL: "No goal set",
        Work_Goals.FREE_PASS: "Free pass",
        Work_Goals.IN_PROGRESS: "In progress",
        Work_Goals.UPCOMING: "Upcoming",
        Work_Goals.NOT_TRACKED: "Before tracking started",
    }
    LIBRARY_RULES = (f"Library: a library day needs a photo taken at the library that day, sent by 4 hours after it's "
                     f"asked for (9:30 AM, or when today is made a library day if later; today can be made one until "
                     f"3 PM, and that can't be undone). Every week (Sunday to Saturday) needs "
                     f"{LIBRARY_VISITS_PER_WEEK} approved library photo{'s' if LIBRARY_VISITS_PER_WEEK != 1 else ''} "
                     f"(any day counts). Copy the photo from your phone to this PC first; HEIC is fine.")

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        ttk.Label(self, text="Work Goals", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        ttk.Label(self, text=Work_Goals.rules_text() + "\n" + self.LIBRARY_RULES, style="Muted.TLabel",
                  wraplength=980, justify="left").pack(anchor="w", padx=16, pady=(0, 10))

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
            library_var = tk.BooleanVar(value=False)
            library = ttk.Checkbutton(form, text="Library day", variable=library_var,
                                      command=lambda w=which: self._toggle_library(w))
            library.grid(row=i, column=4, padx=(16, 0))
            self.rows[which] = (title, state, entry, button, library, library_var)
        ttk.Label(form, text="hours, e.g. 3, 4.5 or 3:30", style="Muted.TLabel").grid(
            row=0, column=5, rowspan=2, sticky="w", padx=(16, 0))

        status = ttk.Frame(self)
        status.pack(fill="x", padx=16, pady=(8, 0))
        self.library_state = ttk.Label(status, wraplength=760, justify="left")
        self.library_state.grid(row=0, column=0, sticky="w", pady=2)
        self.photo_button = ttk.Button(status, text="Send library photo…", command=self._send_library_photo)
        self.photo_button.grid(row=0, column=1, sticky="e", padx=(12, 0))
        self.long_day_state = ttk.Label(status, wraplength=760, justify="left")
        self.long_day_state.grid(row=1, column=0, sticky="w", pady=2)
        self.pass_state = ttk.Label(status, wraplength=760, justify="left")
        self.pass_state.grid(row=2, column=0, sticky="w", pady=2)
        self.pass_button = ttk.Button(status, text="Use today's free pass…", command=self._use_free_pass)
        self.pass_button.grid(row=2, column=1, sticky="e", padx=(12, 0))
        status.columnconfigure(0, weight=1)

        self.message = ttk.Label(self, style="Muted.TLabel", wraplength=980, justify="left")
        self.message.pack(anchor="w", padx=16, pady=(4, 6))

        table, self.tree = make_table(self, [("day", "Date", 130, "w", False), ("goal", "Goal", 90, "e", False),
                                             ("worked", "Work mode time", 130, "e", False),
                                             ("result", "Result", 180, "w", False),
                                             ("library", "Library", 220, "w", True)])
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def _show_message(self, text, error=False):
        self.message.configure(text=text, style="Error.TLabel" if error else "Muted.TLabel")

    def _set(self, which):
        now = datetime.now()
        day = now.date() if which == "today" else now.date() + timedelta(days=1)
        entry = self.rows[which][2]
        try:
            hours = Work_Goals.parse_hours(entry.get())
            if which == "today" and not messagebox.askyesno(
                    "Set today's work goal",
                    f"Set today's work goal to {Work_Goals.format_hm(hours * 3600)}?\n\n"
                    "Today's goal can't be changed once it's set.", parent=self):
                return
            Work_Goals.set_goal(day, hours, now)
        except ValueError as e:
            # a popup, not just the line of red text under the free pass (easy to miss)
            self._show_message("")
            messagebox.showerror(f"Set {which}'s work goal", f"{e}\n\nThe goal wasn't set.", parent=self)
            return
        entry.delete(0, "end")
        self._show_message(f"{which.capitalize()}'s goal is set to {Work_Goals.format_hm(hours * 3600)}.")
        self.refresh(keep_message=True)

    def _toggle_library(self, which):
        now = datetime.now()
        day = now.date() if which == "today" else now.date() + timedelta(days=1)
        var = self.rows[which][5]
        on = bool(var.get())
        _, deadline = Library.schedule(day, now if which == "today" else None)
        if on and which == "today" and not messagebox.askyesno(
                "Library day", f"Make today a library day?\n\nA photo taken at the library today has to be sent by "
                               f"{clock(deadline)}. This can't be undone.", parent=self):
            var.set(False)
            return
        try:
            Work_Goals.set_library_day(day, on, now)
        except ValueError as e:
            var.set(not on)
            messagebox.showerror("Library day", str(e), parent=self)
            return
        if on:
            self._show_message(f"{which.capitalize()} is a library day: the photo is due by {clock(deadline)}.")
        else:
            self._show_message(f"{which.capitalize()} isn't a library day anymore.")
        self.refresh(keep_message=True)

    def _send_library_photo(self):
        path = filedialog.askopenfilename(parent=self, title="Library photo taken today", filetypes=IMAGE_TYPES)
        if not path:
            return
        self.photo_button.configure(state="disabled")
        self._show_message("Checking the photo with Claude… (a few seconds)")
        run_in_background(self, lambda: Library.submit_photo(path), self._photo_checked)

    def _photo_checked(self, result, error):
        self.photo_button.configure(state="normal")
        self._show_message("")
        self.refresh(keep_message=True)
        if error is not None:
            messagebox.showerror("Library photo", f"Something went wrong: {type(error).__name__}: {error}\n\n"
                                                  f"Details are in {LOG_PATH}", parent=self)
            return
        status, message = result
        if status == Library.APPROVED:
            messagebox.showinfo("Library photo approved", message, parent=self)
        elif status == Library.PENDING:
            messagebox.showinfo("Library photo saved", message, parent=self)
        elif status == Library.REJECTED:
            messagebox.showwarning("Library photo not accepted", message, parent=self)
        else:
            messagebox.showerror("Library photo not sent", message, parent=self)

    def _use_free_pass(self):
        today = date.today()
        if not messagebox.askyesno(
                "Free pass", f"Use the free pass for today ({day_label(today)})?\n\nToday's work goal and library day "
                             f"won't count against you. It isn't a {LONG_WORK_DAY_HOURS}-hour day or a library visit, "
                             f"and the next one is available {day_label(Work_Goals.free_pass_available_again(today))}.",
                parent=self):
            return
        try:
            Work_Goals.use_free_pass()
        except ValueError as e:
            messagebox.showerror("Free pass", str(e), parent=self)
            return
        self._show_message("Free pass used for today.")
        self.refresh(keep_message=True)

    def _library_cell(self, d, library_days, subs, approved, now):
        """(text, missed?) for the Library column."""
        if d in library_days:
            _, deadline = Library.schedule(d, library_days[d])
            status = Library.day_status(d, deadline, subs)
            if status["approved_at"] is not None:
                return "Library day: approved", False
            if status["pending"]:
                return "Library day: waiting for Claude", False
            if deadline > now:
                return f"Library day: due {clock(deadline)}", False
            return "Library day: no photo", True
        if d in approved:
            return "Visit (photo approved)", False
        return "", False

    def refresh(self, keep_message=False):
        now = datetime.now()
        today = now.date()
        tomorrow = today + timedelta(days=1)
        goal_by_day = Work_Goals.load_goals()
        library_days = Work_Goals.library_days()
        passes = Work_Goals.free_pass_days()
        worked = worked_seconds_by_day()
        if self.app.tracker_status is not None:
            worked[today] = self.app.tracker_status.get("today_seconds", 0)  # includes the stretch still running
        start = Violations.tracking_start()
        if not keep_message:
            self._show_message("")

        for which, day in (("today", today), ("tomorrow", tomorrow)):
            title, state, entry, button, library, library_var = self.rows[which]
            title.configure(text=f"{which.capitalize()} ({day_label(day)}):")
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
            is_library = day in library_days
            library_var.set(is_library)
            can_toggle, _ = Work_Goals.can_set_library(day, not is_library, now)
            library.configure(state="normal" if can_toggle else "disabled")

        self._show_library_state(now, start)
        self._show_long_day_state(today, worked, start)
        self._show_pass_state(today, passes)

        subs = Library.submissions()
        approved = Library.approved_days()
        self.tree.delete(*self.tree.get_children())
        shown_week = None
        for d in [tomorrow] + [today - timedelta(days=i) for i in range(WORK_LOG_DAYS)]:
            if d == tomorrow and d not in goal_by_day and d not in library_days:
                continue
            if Work_Goals.week_start(d) != shown_week:
                shown_week = Work_Goals.week_start(d)
                self._insert_week_row(shown_week, worked, approved, start, today)
            result = Work_Goals.day_result(d, goal_by_day, worked, today, start, passes)
            library_text, library_missed = self._library_cell(d, library_days, subs, approved, now)
            goal = goal_by_day.get(d)
            bad = result in Work_Goals.BAD_RESULTS or (
                library_missed and result not in (Work_Goals.FREE_PASS, Work_Goals.NOT_TRACKED))
            tag = ("bad",) if bad else ("good",) if result in (Work_Goals.MET, Work_Goals.FREE_PASS) else \
                ("muted",) if result in (Work_Goals.NOT_TRACKED, Work_Goals.UPCOMING) else ()
            self.tree.insert("", "end", values=(
                day_label(d) if d.year == today.year else f"{d.month}/{d.day}/{d.year}",
                Work_Goals.format_hm(goal) if goal is not None else "—",
                format_seconds(worked.get(d, 0)) if d <= today else "",
                self.RESULT_LABELS.get(result, result),
                library_text,
            ), tags=tag)

    def _insert_week_row(self, first, worked, approved, start, today):
        """A header row above each week (Sun-Sat): its 5-hour day and library visits."""
        days = [first + timedelta(days=i) for i in range(7)]
        long_day = next((d for d in days if d <= today and Work_Goals.is_long_day(d, worked)), None)
        visits = sum(1 for d in days if d in approved)
        over = days[-1] < today
        if not Work_Goals.week_is_judged(first, start):
            five, library, tag = "Not judged", "(the week started before tracking)", ("week",)
        else:
            five = (f"{LONG_WORK_DAY_HOURS}h day: {day_label(long_day)}" if long_day else
                    f"No {LONG_WORK_DAY_HOURS}h day" + ("" if over else " yet"))
            library = f"Library visits: {visits} of {LIBRARY_VISITS_PER_WEEK}"
            failed = over and (long_day is None or visits < LIBRARY_VISITS_PER_WEEK)
            tag = ("weekbad",) if failed else ("week",)
        self.tree.insert("", "end", values=(f"Week of {day_label(first)}", "", "", five, library), tags=tag)

    def _show_library_state(self, now, start):
        plan = Library.today_plan(now)
        style = "TLabel"
        if plan is None:
            text = "Today isn't a library day."
        elif plan["approved_at"] is not None:
            text, style = f"Today is a library day: photo approved ({clock(plan['approved_at'])}).", "Good.TLabel"
        elif plan["pending"]:
            text = "Today is a library day: your photo is saved and waiting for Claude (the tracker keeps retrying)."
        elif now < plan["deadline"]:
            minutes = int((plan["deadline"] - now).total_seconds() // 60)
            left = f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes}m"
            text, style = (f"Today is a library day: send a photo taken at the library today by "
                           f"{clock(plan['deadline'])} ({left} left)."), "Warning.TLabel"
        else:
            text, style = (f"Today was a library day, and no photo was approved by {clock(plan['deadline'])}."), \
                "Error.TLabel"
        visits, first, last = Library.visits_this_week(now.date())
        text += f" Library visits this week ({day_label(first)} - {day_label(last)}): {visits} of {LIBRARY_VISITS_PER_WEEK}."
        if visits < LIBRARY_VISITS_PER_WEEK and Work_Goals.week_is_judged(first, start):
            days_left = (last - now.date()).days
            if days_left == 0:
                text += " Without one today, this week goes in your friend's report."
            else:
                text += f" Needed by {day_label(last)} ({days_left + 1} days left, today included)."
            if style in ("TLabel", "Good.TLabel") and days_left <= 1:
                style = "Warning.TLabel"
        self.library_state.configure(text=text, style=style)

    def _show_long_day_state(self, today, worked, start):
        week = Work_Goals.long_day_week_status(today, worked, start)
        hours = LONG_WORK_DAY_HOURS
        span = f"{day_label(week['first'])} - {day_label(week['last'])}"
        style = "TLabel"
        if week["long_day"] is not None:
            when = "today" if week["long_day"] == today else day_label(week["long_day"])
            text, style = f"This week's {hours}-hour day ({span}): done {when}.", "Good.TLabel"
        elif not week["judged"]:
            text = (f"This week ({span}) started before tracking did, so it isn't judged. Weekly rules count from "
                    f"the first full week.")
        else:
            days_left = (week["last"] - today).days
            if days_left == 0:
                text, style = (f"No {hours}-hour day this week ({span}) yet: today is the last chance, or this week "
                               f"goes in your friend's report."), "Error.TLabel"
            else:
                text = (f"No {hours}-hour day this week ({span}) yet: needed by {day_label(week['last'])} "
                        f"({days_left + 1} days left, today included).")
                if days_left <= 1:
                    style = "Warning.TLabel"
        self.long_day_state.configure(text=text, style=style)

    def _show_pass_state(self, today, passes):
        available, next_day, last = Work_Goals.free_pass_status(today)
        if today in passes:
            text, style = ("Free pass used today: today's work goal and library day don't count against you. "
                           f"The next one is available {day_label(next_day)}."), "Good.TLabel"
        elif available:
            used = f", last used {day_label(last)}" if last else ""
            text, style = (f"Free pass: available (one every {FREE_PASS_COOLDOWN_WEEKS} weeks{used})."), \
                "TLabel"
        else:
            text, style = f"Free pass: used {day_label(last)}; available again {day_label(next_day)}.", "Muted.TLabel"
        self.pass_state.configure(text=text, style=style)
        self.pass_button.configure(state="normal" if available else "disabled")


class GamesScreen(ttk.Frame):
    """Misc > Games Data: game time today and this week (both computers), against the limits (Games.py)."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        ttk.Label(self, text="Games Data", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        tk.Label(self, text=f"Games are blocked until {Games.allowed_from_label()} every day.", bg=COLOR_BG,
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


class TreadmillScreen(ttk.Frame):
    """Misc > Treadmill: the treadmill trial (Treadmill.py): its on/off switch, this week, the photo button, and
    the last 8 weeks."""

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        ttk.Label(self, text="Treadmill", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        ttk.Label(self, text=Treadmill.rules_text(), style="Muted.TLabel", wraplength=1100, justify="left").pack(
            anchor="w", padx=16, pady=(0, 10))
        row = ttk.Frame(self)
        row.pack(fill="x", padx=16, pady=(0, 6))
        self.enabled_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text="Treadmill trial on (both computers)", variable=self.enabled_var,
                        command=self._toggle).pack(side="left")
        self.photo_button = ttk.Button(row, text="Send treadmill photo…", command=self._send_photo)
        self.photo_button.pack(side="right")
        self.state = ttk.Label(self, wraplength=1100, justify="left")
        self.state.pack(anchor="w", padx=16, pady=(4, 10))
        table, self.tree = make_table(self, [("week", "Week", 220, "w", False),
                                             ("result", "Result", 160, "w", False),
                                             ("minutes", "Best reading", 120, "e", False),
                                             ("photos", "Photos sent", 110, "e", False)])
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def refresh(self):
        on = Treadmill.enabled()
        self.enabled_var.set(on)
        self.photo_button.configure(state="normal" if on else "disabled")
        today = date.today()
        weeks = Treadmill.history(today)
        this = weeks[0]
        if not on:
            text, style = "The treadmill trial is off. Switch it on to send photos.", "Muted.TLabel"
        elif this["approved"]:
            text, style = (f"This week ({Work_Goals.week_label(this['first'])}) is done: "
                           f"{this['approved'].get('minutes')} minutes.", "Good.TLabel")
        elif this["pending"]:
            text, style = "This week's photo is waiting for Claude (it's retried automatically).", "Muted.TLabel"
        else:
            left = (this["last"] - today).days
            text = (f"This week ({Work_Goals.week_label(this['first'])}): no approved treadmill photo yet. "
                    f"{left} day{'s' if left != 1 else ''} left after today.")
            style = "Warning.TLabel"
        self.state.configure(text=text, style=style)
        self.tree.delete(*self.tree.get_children())
        for w in weeks:
            if w["approved"]:
                result, minutes = "Done", f"{w['approved'].get('minutes')} min"
            elif w["pending"]:
                result, minutes = "Waiting for Claude", ""
            else:
                result = "In progress" if w is this else ("Not done" if w["count"] else "No photo")
                minutes = ""
            self.tree.insert("", "end", values=(Work_Goals.week_label(w["first"]), result, minutes, w["count"]))

    def _toggle(self):
        on = bool(self.enabled_var.get())
        Treadmill.set_enabled(on)
        self.refresh()

    def _send_photo(self):
        path = filedialog.askopenfilename(parent=self, title="Treadmill photo taken this week", filetypes=IMAGE_TYPES)
        if not path:
            return
        self.photo_button.configure(state="disabled")
        self.state.configure(text="Reading the treadmill photo with Claude… (a few seconds)", style="Muted.TLabel")
        run_in_background(self, lambda: Treadmill.submit_photo(path), self._checked)

    def _checked(self, result, error):
        self.refresh()
        if error is not None:
            messagebox.showerror("Treadmill photo", f"Something went wrong: {type(error).__name__}: {error}\n\n"
                                                    f"Details are in {LOG_PATH}", parent=self)
            return
        status, message = result
        if status == Treadmill.APPROVED:
            messagebox.showinfo("Treadmill photo approved", message, parent=self)
        elif status == Treadmill.PENDING:
            messagebox.showinfo("Treadmill photo saved", message, parent=self)
        elif status == Treadmill.REJECTED:
            messagebox.showwarning("Treadmill photo not accepted", message, parent=self)
        else:
            messagebox.showerror("Treadmill photo not sent", message, parent=self)


class PomodoroScreen(ttk.Frame):
    """The pomodoro timer (monitoring_system/Pomodoro.py). It runs in the tracker: this screen only starts,
    pauses, resumes and cancels it, and counts down between the tracker's status replies."""

    EXPLANATION = ("A countdown timer that rings when it's done. It keeps running with this window closed. In work "
                   "mode it pauses when work mode pauses (and the idle time work mode didn't count is put back on "
                   "it), resumes when you resume work mode, and pauses if work mode ends.")

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        ttk.Label(self, text="Pomodoro", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        ttk.Label(self, text=self.EXPLANATION, style="Muted.TLabel", wraplength=900, justify="left").pack(
            anchor="w", padx=16, pady=(0, 12))
        self.clock = tk.Label(self, text="--:--", bg=COLOR_BG, fg=COLOR_TEXT, font=("Segoe UI", 64, "bold"))
        self.clock.pack(anchor="w", padx=16)
        self.state = ttk.Label(self, wraplength=900, justify="left")
        self.state.pack(anchor="w", padx=16, pady=(0, 10))

        controls = ttk.Frame(self)
        controls.pack(anchor="w", padx=16, pady=(0, 12))
        self.pause_button = ttk.Button(controls, text="Pause", command=self._pause_or_resume)
        self.pause_button.pack(side="left")
        self.cancel_button = ttk.Button(controls, text="Cancel timer", command=self._cancel)
        self.cancel_button.pack(side="left", padx=(8, 0))

        ttk.Label(self, text="Start a timer", style="CategoryTime.TLabel").pack(anchor="w", padx=16, pady=(6, 4))
        presets = ttk.Frame(self)
        presets.pack(anchor="w", padx=16)
        for minutes in POMODORO_PRESET_MINUTES:
            ttk.Button(presets, text=f"{minutes} min", width=10,
                       command=lambda m=minutes: self._start(m * 60)).pack(side="left", padx=(0, 8))
        custom = ttk.Frame(self)
        custom.pack(anchor="w", padx=16, pady=(10, 0))
        ttk.Label(custom, text="Custom:").pack(side="left")
        self.hours = ttk.Spinbox(custom, from_=0, to=POMODORO_MAX_SECONDS // 3600, width=4)
        self.hours.set("0")
        self.hours.pack(side="left", padx=(8, 4))
        ttk.Label(custom, text="h").pack(side="left")
        self.minutes = ttk.Spinbox(custom, from_=0, to=59, width=4)
        self.minutes.set("25")
        self.minutes.pack(side="left", padx=(12, 4))
        ttk.Label(custom, text="min").pack(side="left")
        ttk.Button(custom, text="Start", command=self._start_custom).pack(side="left", padx=(12, 0))
        self.message = ttk.Label(self, style="Muted.TLabel", wraplength=900, justify="left")
        self.message.pack(anchor="w", padx=16, pady=(10, 0))

    def refresh(self):
        self.update_view()

    def update_view(self):
        """Called every second by the App (and after every status reply)."""
        timer = self.app.pomodoro_now()
        if self.app.tracker_status is None:
            self.clock.configure(text="--:--", fg=COLOR_MUTED)
            self.state.configure(text="The tracker isn't running, so the timer can't be used.", style="Error.TLabel")
            self.pause_button.configure(state="disabled")
            self.cancel_button.configure(state="disabled")
            return
        if not timer.get("active"):
            self.clock.configure(text="--:--", fg=COLOR_MUTED)
            self.state.configure(text="No timer running.", style="Muted.TLabel")
            self.pause_button.configure(text="Pause", state="disabled")
            self.cancel_button.configure(state="disabled")
            return
        self.clock.configure(text=format_timer(timer["remaining"]),
                             fg=COLOR_TEXT if timer["running"] else COLOR_WORK_PAUSED)
        length = format_timer(timer["duration"])
        if timer["running"]:
            text, style = f"Running ({length} timer).", "TLabel"
        else:
            by = timer.get("paused_by")
            why = {"work mode": " because work mode paused (it resumes when you resume work mode)",
                   "work mode ended": " because work mode ended"}.get(by, "")
            text, style = f"PAUSED{why}. Press Resume to keep going ({length} timer).", "Warning.TLabel"
        if timer.get("added_back"):
            text += f" {format_seconds(timer['added_back'])} of time away from the desk was put back on it."
        self.state.configure(text=text, style=style)
        self.pause_button.configure(text="Pause" if timer["running"] else "Resume", state="normal")
        self.cancel_button.configure(state="normal")

    def _request(self, path):
        reply = tracker_request(path, "POST")
        if reply is None:
            messagebox.showerror("Pomodoro", "The tracker didn't answer. Is it running?", parent=self)
            return
        if not reply.get("ok") and reply.get("message"):
            self.message.configure(text=reply["message"], style="Error.TLabel")
        else:
            self.message.configure(text="", style="Muted.TLabel")
        self.app._apply_status(reply)

    def _start(self, seconds):
        timer = self.app.pomodoro_now()
        if timer.get("active") and not messagebox.askyesno(
                "Pomodoro", f"Replace the timer that's running ({format_timer(timer['remaining'])} left)?",
                parent=self):
            return
        self._request(f"/pomodoro/start?seconds={int(seconds)}")

    def _start_custom(self):
        try:
            hours, minutes = int(self.hours.get() or 0), int(self.minutes.get() or 0)
        except ValueError:
            messagebox.showerror("Pomodoro", "Type whole hours and minutes, like 1 h 15 min.", parent=self)
            return
        if hours < 0 or not 0 <= minutes <= 59 or hours * 60 + minutes < 1:
            messagebox.showerror("Pomodoro", "Pick at least 1 minute (minutes 0-59).", parent=self)
            return
        self._start(hours * 3600 + minutes * 60)

    def _pause_or_resume(self):
        timer = self.app.pomodoro_now()
        self._request("/pomodoro/pause" if timer.get("running") else "/pomodoro/resume")

    def _cancel(self):
        if messagebox.askyesno("Pomodoro", "Cancel the timer?", parent=self):
            self._request("/pomodoro/cancel")


def format_timer(seconds):
    """1500 -> '25:00', 3725 -> '1:02:05' (rounded up, so it shows 0:00 only when done)"""
    seconds = max(0, int(seconds + 0.999))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


class FriendReportsScreen(ttk.Frame):
    """Everything that goes in the friend's report: waiting, sent, or excused, plus the last report."""

    SECTION_LABELS = {
        Violations.WORK: "Work",
        Violations.LIBRARY: "Library",
        Violations.GOAL: "Long-term goal",
        Violations.APP_CLOSED: "Tracker closed",
        Violations.UPDATE_WINDOW: "Update window",
        Violations.SYNC_LATE: "Synced late",
        Violations.WENT_SILENT: "Computer silent",
    }
    EXPLANATION = ("Each of these is pushed to your phone when it's recorded. Everything waiting goes to your friend "
                   "in one Discord message at 9 AM (or the first time the tracker runs after that), and that message "
                   "is pushed to your phone too. A work goal or library day on a free-pass day is excused.")

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        ttk.Label(self, text="Friend Reports", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        ttk.Label(self, text=self.EXPLANATION, style="Muted.TLabel", wraplength=980, justify="left").pack(
            anchor="w", padx=16, pady=(0, 10))
        self.status = ttk.Label(self, style="CategoryTime.TLabel")
        self.status.pack(anchor="w", padx=16, pady=(0, 2))
        self.note = ttk.Label(self, wraplength=980, justify="left")
        self.note.pack(anchor="w", padx=16, pady=(0, 8))
        table, self.tree = make_table(self, [("when", "When", 150, "w", False), ("kind", "Kind", 130, "w", False),
                                             ("what", "What your friend sees", 480, "w", True),
                                             ("status", "Status", 190, "w", False)])
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def refresh(self):
        now = datetime.now()
        today = now.date()
        passes = Work_Goals.free_pass_days()
        waiting = Violations.waiting()
        dues = [v["due"] for v in waiting if v["due"] is not None]
        if not waiting:
            self.status.configure(text="Nothing is waiting for your friend's report.", style="Good.TLabel")
        else:
            first = min(dues) if dues else now
            when = "goes out at the tracker's next check" if first <= now else f"goes out {when_label(first, today)}"
            self.status.configure(text=f"{len(waiting)} waiting for your friend's report (the next one {when}).",
                                  style="Error.TLabel")

        notes = []
        if not Discord_Notifier.is_configured():
            notes.append("Discord isn't set up (the Discord info file is missing or incomplete), so reports can't "
                         "be sent.")
        _, entry = Violations.last_report()
        if entry:
            sent = parse_iso(entry.get("sent_at"))
            if sent:
                count = len(entry.get("keys") or [])
                notes.append(f"Last report: sent {when_label(sent, today)} ({count} item{'s' if count != 1 else ''}).")
            else:
                notes.append(f"Last report: not sent yet ({entry.get('why') or 'see activity_tracker.log'}); the "
                             f"tracker keeps retrying.")
        current = Update_Window.open_window(now)
        if current:
            notes.append(f"An update window is open until {clock(current['end'])}.")
        windows = Update_Window.windows()[-UPDATE_WINDOW_HISTORY_IN_REPORT:]
        if windows:
            notes.append("Recent update windows: " + ", ".join(
                f"{day_label(w['start'].date())} {clock(w['start'])}" for w in reversed(windows)) + ".")
        self.note.configure(text="\n".join(notes))

        self.tree.delete(*self.tree.get_children())
        for v in Violations.recent(REPORT_ROWS):
            occurred = parse_iso(v.get("occurred_at"))
            status = v.get("status")
            try:
                day = date.fromisoformat(v.get("day"))
            except (TypeError, ValueError):
                day = None
            if status == Violations.SENT:
                sent = parse_iso(v.get("sent_at"))
                text, tag = (f"Sent {when_label(sent, today)}" if sent else "Sent"), ()
            elif status == Violations.EXCUSED:
                text, tag = "Excused (free pass)", ("muted",)
            elif status == Violations.WITHDRAWN:
                text, tag = "Withdrawn (newer data)", ("muted",)
            elif v.get("excusable_by_pass") and day in passes:
                text, tag = "Excused by the free pass", ("muted",)
            else:
                due = parse_iso(v.get("due_at"))
                text = "Waiting: next report" if due is None or due <= now else f"Waiting: {when_label(due, today)}"
                tag = ("bad",)
            self.tree.insert("", "end", values=(
                when_label(occurred, today) if occurred else "",
                self.SECTION_LABELS.get(v.get("section"), v.get("section")),
                v.get("text", ""),
                text,
            ), tags=tag)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(WINDOW_TITLE)
        self.geometry("1400x780")
        self.minsize(1150, 460)
        self.today = date.today()
        self.tracker_status = None  # last /work_mode/status reply, None while the tracker isn't answering
        self._pomodoro = ({}, time.monotonic())  # the timer's status from that reply, and when it came

        self._setup_styles()

        top_bar = ttk.Frame(self, padding=(12, 10))
        top_bar.pack(fill="x")
        # far right, packed first so the labels on the left can never squeeze it out; a tk.Button (not ttk)
        # so its color can show the state
        self.work_button = tk.Button(top_bar, font=(self.body_font.actual("family"), 11, "bold"), padx=12,
                                     relief="groove", cursor="hand2", command=self._on_work_button)
        self.work_button.pack(side="right")
        self._button_default_bg = self.work_button.cget("bg")
        ttk.Button(top_bar, text="Long-Term Goals", command=self.show_goals).pack(side="left")

        # clicking opens the dropdown; picking an option goes straight to that summary
        self.monitoring_menu = tk.Menu(self, tearoff=False, postcommand=self._build_monitoring_menu)
        ttk.Menubutton(top_bar, text="Monitoring Data", menu=self.monitoring_menu,
                       direction="below").pack(side="left", padx=(8, 0))
        ttk.Button(top_bar, text="Work Goals", command=self.show_work_goals).pack(side="left", padx=(8, 0))
        ttk.Button(top_bar, text="Friend Reports", command=self.show_reports).pack(side="left", padx=(8, 0))
        self.misc_menu = tk.Menu(self, tearoff=False)
        self.misc_menu.add_command(label="Games Data", command=self.show_games)
        self.misc_menu.add_command(label="Treadmill", command=self.show_treadmill)
        ttk.Menubutton(top_bar, text="Misc", menu=self.misc_menu, direction="below").pack(side="left", padx=(8, 0))
        # a tk.Button so its color can show the timer's state (orange with "!" while paused, on every screen)
        self.pomodoro_button = tk.Button(top_bar, text="Pomodoro", relief="groove", padx=8, cursor="hand2",
                                         command=self.show_pomodoro)
        self.pomodoro_button.pack(side="left", padx=(8, 0))
        self.work_time_label = ttk.Label(top_bar, style="CategoryTime.TLabel")
        self.work_time_label.pack(side="left", padx=(16, 0))
        self.sync_label = ttk.Label(top_bar, style="Muted.TLabel")
        self.sync_label.pack(side="left", padx=(16, 0))
        self.top_bar = top_bar
        # shown under the top bar only while an update window is open
        self.update_banner = tk.Label(self, bg=COLOR_WARNING, fg="white", anchor="w", padx=14, pady=4,
                                      font=(self.body_font.actual("family"), 11, "bold"))
        ttk.Separator(self, orient="horizontal").pack(fill="x")

        container = ttk.Frame(self)
        container.pack(fill="both", expand=True)
        container.rowconfigure(0, weight=1)
        container.columnconfigure(0, weight=1)
        self.goals = LongTermGoalsScreen(container, self)
        self.monitoring = MonitoringScreen(container, self)
        self.work_goals = WorkGoalsScreen(container, self)
        self.reports = FriendReportsScreen(container, self)
        self.pomodoro = PomodoroScreen(container, self)
        self.games = GamesScreen(container, self)
        self.treadmill = TreadmillScreen(container, self)
        for screen in (self.goals, self.monitoring, self.work_goals, self.reports, self.pomodoro, self.games,
                       self.treadmill):
            screen.grid(row=0, column=0, sticky="nsew")

        self.current = None
        self._pomodoro_default_bg = self.pomodoro_button.cget("bg")
        self._poll_status()
        self._tick_pomodoro()
        self.show_goals()
        self.after(DAY_CHECK_MS, self._check_day)

    # ── work mode (runs in the tracker; this only asks it) ──

    def _poll_status(self):
        self._apply_status(tracker_request("/work_mode/status"))
        text, warning = sync_status(datetime.now())
        self.sync_label.configure(text=text, style="Warning.TLabel" if warning else "Muted.TLabel")
        current = Update_Window.open_window()
        if current:
            self.update_banner.configure(text=f"Update window open until {clock(current['end'])}: the tracker may be "
                                              f"closed and restarted until then.")
            self.update_banner.pack(fill="x", after=self.top_bar)
        else:
            self.update_banner.pack_forget()
        self.after(STATUS_POLL_MS, self._poll_status)

    # ── pomodoro timer (runs in the tracker) ──

    def pomodoro_now(self):
        """The timer's status, counted down locally since the tracker's last reply."""
        timer, at = self._pomodoro
        timer = dict(timer)
        if timer.get("active") and timer.get("running"):
            timer["remaining"] = max(0.0, timer.get("remaining", 0) - (time.monotonic() - at))
        return timer

    def _tick_pomodoro(self):
        timer = self.pomodoro_now()
        if not timer.get("active"):
            self.pomodoro_button.configure(text="Pomodoro", bg=self._pomodoro_default_bg, fg=COLOR_TEXT)
        elif timer.get("running"):
            self.pomodoro_button.configure(text=f"Pomodoro {format_timer(timer['remaining'])}", bg=COLOR_WORK_ON,
                                           fg="white", activebackground=COLOR_WORK_ON)
        else:
            self.pomodoro_button.configure(text=f"! Pomodoro PAUSED {format_timer(timer['remaining'])}",
                                           bg=COLOR_WORK_PAUSED, fg="white", activebackground=COLOR_WORK_PAUSED)
        if self.current is self.pomodoro:
            self.pomodoro.update_view()
        self.after(1000, self._tick_pomodoro)

    def _apply_status(self, status):
        self.tracker_status = status
        self._pomodoro = ((status or {}).get("pomodoro") or {}, time.monotonic())
        if status is None:
            today = worked_seconds_by_day().get(date.today(), 0)
            self.work_time_label.configure(text=f"Today's work mode time: {format_seconds(today)}")
            self.work_button.configure(text="Work mode (tracker not running)", state="disabled",
                                       bg=self._button_default_bg, fg=COLOR_TEXT)
            return
        learning = "" if status.get("enforce") else " (learning)"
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
        style.configure("Warning.TLabel", foreground=COLOR_WARNING)
        style.configure("Good.TLabel", foreground=COLOR_MET)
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

    def show_goals(self):
        self.goals.refresh()
        self._show(self.goals)

    def show_monitoring(self, label, start, end):
        self.monitoring.show_range(label, start, end)
        self._show(self.monitoring)

    def show_work_goals(self):
        self.work_goals.refresh()
        self._show(self.work_goals)

    def show_reports(self):
        self.reports.refresh()
        self._show(self.reports)

    def show_pomodoro(self):
        self.pomodoro.refresh()
        self._show(self.pomodoro)

    def show_games(self):
        self.games.refresh()
        self._show(self.games)

    def show_treadmill(self):
        self.treadmill.refresh()
        self._show(self.treadmill)

    def _check_day(self):
        """If the window stays open past midnight, refresh the screen that's showing (days, deadlines)."""
        if date.today() != self.today:
            self.today = date.today()
            if self.current in (self.goals, self.work_goals, self.reports):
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
        Sync.migrate()  # normally the tracker did this already; never write synced files before it
    except Exception:
        log_error("sync: copying the local data into the sync folder failed", *sys.exc_info())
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
