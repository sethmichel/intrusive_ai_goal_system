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

import Alarm
import Alarm_Times
import Claude_Vision
import Discord_Notifier
import Games
import Home_Checklist
import Long_Term_Goals
import Photo_Checks
import Photos
import Sync
import Sync_Checks
import Update_Window
import Violations
import Work_Goals
import YouTube
from Config import (BLOCKED_CATEGORY, FREE_PASS_COOLDOWN_WEEKS, LOG_PATH, LONG_WORK_DAY_HOURS, NEXT_SUBGOAL_HOURS,
                    PHOTO_CHECK_MAX_EVERY, PHOTO_CHECK_PROMPT_MAX_CHARS, PHOTO_CHECK_PROMPT_MIN_CHARS,
                    POMODORO_MAX_SECONDS, POMODORO_PRESET_MINUTES, SERVER_HOST, SERVER_PORT, SUBGOAL_MAX_DAYS,
                    REPORT_STARTUP_WAIT_SECONDS, UPDATE_WINDOW_HISTORY_IN_REPORT)
from Item_Categories import check_new_category_name, get_category_names, set_category
from Server import CONTROL_HEADER, CONTROL_HEADER_VALUE, GUI_PID_HEADER
from Summary_Reader import (DAY_ABBREVIATIONS, UNCATEGORIZED, category_kind, category_totals, format_day_label,
                            get_range_options, load_summary)
from Tracker import acquire_single_instance_lock
from Work_Goals import day_label, hour_label
from Work_Mode import worked_seconds_by_day

'''
local tkinter GUI for the accountability + monitoring systems (no Pi, no phone). Screens, switched from the
top bar:
  - Home (v1.8, opens first): a checklist of what the rules still want this week and next (Sun-Sat) -- today's
                    work goal, the 5-hour day, photo check periods, long-term goal 1's subgoal -- then what's done
                    and what was missed (monitoring_system/Home_Checklist.py, the same checks as the friend's report).
                    Nothing can be ticked off by hand; clicking a line opens the screen where it's done. Its
                    Alarm button turns the wake-up alarm on / off, links it to a photo check and sets tomorrow's
                    alarm time, the only place it can be set (AlarmDialog, Alarm.py).
  - Long-Term Goals: long-term goal 1 and its subgoals -- set the next subgoal, check the current one off as
                    done (or send an image that proves it, checked by Claude), and the done ones
                    (monitoring_system/Long_Term_Goals.py). Names come from the goals secrets file and
                    are only ever shown here, at runtime.
  - Monitoring Data: a dropdown (this week / this month / last 14 days); picking an option
                    jumps straight to a summary of apps + websites for that range, read from the
                    monitoring system's monthly summary CSVs, with per-category totals above it
                    and a search box that filters the table as you type. Clicking a row's Type
                    (or right-clicking the row) opens a category dropdown that saves the choice
                    to Categorizing_Items.json (see monitoring_system/Item_Categories.py).
  - Work Goals:     set today's / tomorrow's work goal (hours of work mode time), use the free pass, the
                    5-hour-day status, and the last month day by day (monitoring_system/Work_Goals.py).
  - Friend Reports: every violation (waiting for the 9 AM report, sent, or excused) and the last report
                    (monitoring_system/Violations.py), plus recent update windows.
  - Misc menu:      Games Data (Games.py, and v1.8's morning YouTube time, YouTube.py), Photo Checks (v1.8, Photo_Checks.py: every check with its period, send
                    a photo, add / edit / delete a check with Claude reviewing its prompt and example photos, and
                    the "i" button with all the rules).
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
IMAGE_TYPES = Photos.FILE_TYPES
JPEG_TYPES = Photos.JPEG_FILE_TYPES
COLOR_INFO_BG = "#b3e5fc"  # the light blue "i" button
COLOR_INFO_FG = "#01579b"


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


class HomeScreen(ttk.Frame):
    """The home screen (v1.8): what the rules still want this week and next (Sun-Sat), then what's already done,
    from Home_Checklist.py (the same checks as the friend's report). Nothing here can be ticked off by hand;
    clicking a line opens the screen where it's done."""

    INTRO = ("Everything the rules still want from you this week and next, worked out the same way as your friend's "
             "9 AM report. Nothing here can be checked off by hand: it's done when the proof is in. Click a line to "
             "go where it's done.")
    GROUP_TITLES = {Home_Checklist.THIS_WEEK: "This week", Home_Checklist.NEXT_WEEK: "Next week",
                    Home_Checklist.LATER: "Later"}
    URGENCY_COLORS = {Home_Checklist.SOON: COLOR_WARNING, Home_Checklist.LATE: COLOR_OVERDUE}

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        header = ttk.Frame(self)
        header.pack(fill="x", padx=16, pady=(12, 6))
        ttk.Label(header, text="Home", style="Heading.TLabel").pack(side="left")
        self.alarm_button = ttk.Button(header, command=lambda: AlarmDialog(self))
        self.alarm_button.pack(side="right")
        ttk.Label(self, text=self.INTRO, style="Muted.TLabel", wraplength=1100, justify="left").pack(
            anchor="w", padx=16, pady=(0, 8))
        self.area = ScrollableFrame(self)
        self.area.pack(fill="both", expand=True, padx=16, pady=(0, 16))
        family = app.body_font.actual("family")
        self.fonts = {"title": (family, 14, "bold"), "group": (family, 12, "bold"), "row": (family, 11)}

    def _go(self, kind):
        {Home_Checklist.WORK_GOAL: self.app.show_work_goals, Home_Checklist.LONG_DAY: self.app.show_work_goals,
         Home_Checklist.PHOTO_CHECK: self.app.show_photo_checks, Home_Checklist.SUBGOAL: self.app.show_goals}[kind]()

    def _label(self, text, font, fg=COLOR_TEXT, pady=(0, 0), padx=0, kind=None):
        label = tk.Label(self.area.inner, text=text, font=font, fg=fg, bg=COLOR_BG, anchor="w", justify="left",
                         wraplength=820)
        label.grid(row=self.row, column=0, sticky="w", padx=padx, pady=pady)
        if kind is not None:
            label.configure(cursor="hand2")
            label.bind("<Button-1>", lambda e, k=kind: self._go(k))
        self.row += 1
        return label

    def _due_label(self, item, now):
        """The to-do's deadline at the right end of its line, colored by how close it is."""
        if item["due"] is None or item["state"] != Home_Checklist.TODO:
            return
        when = Photo_Checks.when_text(item["due"], now.date())  # midnight shows as 11:59 PM the day before
        tk.Label(self.area.inner, text=f"was due {when}" if item["due"] <= now else f"by {when}",
                 font=self.fonts["row"], fg=self.URGENCY_COLORS.get(item["urgency"], COLOR_MUTED), bg=COLOR_BG,
                 anchor="e").grid(row=self.row - 1, column=1, sticky="e", padx=(24, 0))

    def _refresh_alarm(self, now):
        try:
            alarm = Alarm_Times.load()
            upcoming = Alarm.next_window(alarm, now)
        except Exception as e:
            log(f"home screen: couldn't read the alarm: {type(e).__name__}: {e}")
            alarm, upcoming = None, None
        if upcoming is not None:
            day = "today" if upcoming[0] == now.date() else "tomorrow"
            text = f"Alarm: {clock(upcoming[1])} {day}"
        else:
            text = "Alarm: off" if alarm is not None else "Alarm"
        self.alarm_button.configure(text=text)

    def refresh(self, keep_scroll=False):
        now = datetime.now()
        today = now.date()
        self._refresh_alarm(now)
        worked = worked_seconds_by_day()
        if self.app.tracker_status is not None:
            worked[today] = self.app.tracker_status.get("today_seconds", 0)  # includes the stretch still running
        try:
            items = Home_Checklist.build(now, worked)
        except Exception as e:  # one broken data file mustn't take the whole window down with it
            log(f"home screen: couldn't build the checklist: {type(e).__name__}: {e}")
            items, error = [], f"Couldn't build the checklist ({type(e).__name__}: {e}). Details are in {LOG_PATH}"
        else:
            error = None
        if keep_scroll:
            for child in self.area.inner.winfo_children():
                child.destroy()
        else:
            self.area.clear()
        self.area.inner.columnconfigure(1, weight=1)
        self.row = 0
        if error:
            self._label(error, self.fonts["row"], COLOR_OVERDUE)
            return

        todo = [i for i in items if i["state"] in (Home_Checklist.TODO, Home_Checklist.UPCOMING)]
        finished = [i for i in items if i["state"] in (Home_Checklist.DONE, Home_Checklist.MISSED)]
        first, last = Home_Checklist.window(today)
        spans = {Home_Checklist.THIS_WEEK: (first, first + timedelta(days=6)),
                 Home_Checklist.NEXT_WEEK: (first + timedelta(days=7), last)}
        self._label("To do", self.fonts["title"], pady=(4, 2))
        if not any(i["state"] == Home_Checklist.TODO for i in todo):
            self._label("Nothing left to do right now.", self.fonts["row"], COLOR_MET, padx=12)
        for group in Home_Checklist.GROUPS:
            rows = [i for i in todo if i["group"] == group]
            if not rows:
                continue
            span = f" ({day_label(spans[group][0])} - {day_label(spans[group][1])})" if group in spans else ""
            self._label(self.GROUP_TITLES[group] + span, self.fonts["group"], pady=(10, 2), padx=12)
            for item in rows:
                upcoming = item["state"] == Home_Checklist.UPCOMING
                fg = COLOR_MUTED if upcoming else self.URGENCY_COLORS.get(item["urgency"], COLOR_TEXT)
                self._label(("○  " if not upcoming else "·  ") + item["text"], self.fonts["row"], fg, pady=2,
                            padx=24, kind=item["kind"])
                self._due_label(item, now)

        self._label("Done", self.fonts["title"], COLOR_MET, pady=(18, 2))
        if not finished:
            self._label("Nothing done yet this week.", self.fonts["row"], COLOR_MUTED, padx=12)
        for group in Home_Checklist.GROUPS:
            rows = [i for i in finished if i["group"] == group]
            if not rows:
                continue
            self._label(self.GROUP_TITLES[group], self.fonts["group"], COLOR_MET, pady=(10, 2), padx=12)
            for item in rows:
                if item["state"] == Home_Checklist.DONE:
                    self._label("✓  " + item["text"], self.fonts["row"], COLOR_MET, pady=2, padx=24,
                                kind=item["kind"])
                else:
                    self._label("✗  " + item["text"], self.fonts["row"], COLOR_OVERDUE, pady=2, padx=24,
                                kind=item["kind"])


class AlarmDialog(tk.Toplevel):
    """The wake-up alarm (v1.8, Alarm.py): off = pick the check to link and tomorrow's alarm, and turn it on; on = set
    tomorrow's alarm time (only here, never through the bot; "Use again" takes today's), link another check, or turn
    it off (a violation, and only a month after it was turned on)."""

    def __init__(self, home):
        super().__init__(home)
        self.home = home
        self.alarm = Alarm_Times.load()
        now = datetime.now()
        self.title("Wake-up alarm")
        self.transient(home.winfo_toplevel())
        self.configure(bg=COLOR_BG)
        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)
        on = self.alarm.check is not None
        upcoming = Alarm.next_window(self.alarm, now)
        if upcoming is not None:
            state = (f"{'On' if on else 'Off from tomorrow on'}. Next alarm: {day_label(upcoming[0])} "
                     f"{clock(upcoming[1])}, photo by {clock(upcoming[2])}.")
        else:
            state = "On." if on else "Off."
        ttk.Label(body, text=state, style="CategoryTime.TLabel").pack(anchor="w")
        ttk.Label(body, text=Alarm.rules_text(), style="Muted.TLabel", wraplength=620, justify="left").pack(
            anchor="w", pady=(8, 10))

        ttk.Label(body, text="Linked photo check (pick one):", style="CategoryTime.TLabel").pack(anchor="w")
        self.check_var = tk.StringVar(value=self.alarm.check or "")
        checks = Photo_Checks.load_checks()
        for check in checks:
            problem = Alarm.problem_with(check)
            ttk.Radiobutton(body, text=f"{check['label']} {check['name']}" + (f"  ({problem})" if problem else ""),
                            variable=self.check_var, value=check["id"],
                            state="disabled" if problem else "normal").pack(anchor="w", padx=(8, 0), pady=1)
        if not any(not Alarm.problem_with(c) for c in checks):
            ttk.Label(body, text="You need a photo check that's due every day first (Misc > Photo Checks).",
                      style="Error.TLabel").pack(anchor="w", padx=(8, 0))

        self.time_var = tk.StringVar()
        tomorrow = now.date() + timedelta(days=1)
        row = ttk.Frame(body)
        row.pack(anchor="w", pady=(10, 0))
        ttk.Label(row, text=f"Tomorrow's alarm ({day_label(tomorrow)}):").pack(side="left")
        entry = ttk.Entry(row, textvariable=self.time_var, width=10)
        entry.pack(side="left", padx=6)
        entry.bind("<Return>", lambda e: self._save() if on else self._turn_on())
        window = self.alarm.window_on(tomorrow) if on else None
        if window is None:
            hint = "like 7:30 AM"
        elif self.alarm.answered(tomorrow):
            hint = f"like 7:30 AM (set to {clock(window[0])})"
        else:
            hint = f"like 7:30 AM (not set yet: {clock(window[0])} if you don't)"
        ttk.Label(row, text=hint, style="Muted.TLabel").pack(side="left")
        last = Alarm.last_time(self.alarm, now)
        if last is not None:
            row = ttk.Frame(body)
            row.pack(anchor="w", pady=(6, 0))
            ttk.Label(row, text=f"Today's alarm: {Alarm_Times.describe(last)}").pack(side="left")
            ttk.Button(row, text="Use again", command=lambda: self._use_again(last, on)).pack(side="left", padx=6)
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(16, 0))
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side="left")
        ttk.Button(buttons, text="Save" if on else "Turn on", command=self._save if on else self._turn_on).pack(
            side="right")
        if on:  # never greyed out: when it can't be turned off yet, clicking says why
            ttk.Button(buttons, text="Turn off…", command=self._turn_off).pack(side="right", padx=(0, 8))
        self.grab_set()

    def _do(self, action):
        try:
            action()
        except (ValueError, OSError) as e:
            messagebox.showerror(self.title(), str(e), parent=self)
            return
        self.destroy()
        self.home.refresh()

    def _picked(self):
        check = Photo_Checks.find_check(self.check_var.get())
        if check is None:
            messagebox.showerror(self.title(), "Pick the photo check to link first.", parent=self)
        return check

    def _wipes(self, check):
        if check["due_time"] is None:
            return ""
        return (f" Its own due time ({Photo_Checks.describe_due_time(check['due_time'])}) is wiped (that isn't a "
                f"violation).")

    def _turn_on(self):
        check = self._picked()
        if check is None:
            return
        try:
            value = Alarm_Times.describe(Alarm_Times.parse_time(self.time_var.get()))
        except ValueError as e:
            messagebox.showerror(self.title(), f"Tomorrow's alarm: {e}", parent=self)
            return
        if messagebox.askyesno(
                self.title(), f"Turn the alarm on with photo check {check['label']} ({check['name']})?\n\nThe first "
                              f"alarm is tomorrow at {value}.{self._wipes(check)} You can't turn it off for a month, and "
                              f"turning it off after that goes in your friend's report.\n\n{Alarm.reminder_note()}",
                parent=self):
            self._do(lambda: Alarm.turn_on(check["id"], self.time_var.get()))

    def _use_again(self, value, on):
        """The same as typing today's alarm time in: set right away when the alarm is on, else just filled in."""
        self.time_var.set(Alarm_Times.describe(value))
        if on and self._set_time():
            self.destroy()
            self.home.refresh()

    def _set_time(self):
        """Set tomorrow's alarm from the time box. Returns whether it was set."""
        try:
            day, value = Alarm.set_alarm_time(self.time_var.get())
        except (ValueError, OSError) as e:
            messagebox.showerror(self.title(), f"Tomorrow's alarm: {e}", parent=self)
            return False
        self.time_var.set("")
        messagebox.showinfo(self.title(), f"Your alarm on {day_label(day)} is {Alarm_Times.describe(value)}.\n\n"
                                          f"{Alarm.reminder_note()}", parent=self)
        return True

    def _save(self):
        """The alarm is on: set tomorrow's time if one was typed in, and link the picked check if it changed."""
        check = self._picked()
        if check is None:
            return
        if self.time_var.get().strip():
            if not self._set_time():
                return
        if check["id"] != self.alarm.check and messagebox.askyesno(
                self.title(), f"Link the alarm to photo check {check['label']} ({check['name']}) from tomorrow on?"
                              f"{self._wipes(check)} The check linked now goes back to being due at midnight.",
                parent=self):
            try:
                Alarm.move_to(check["id"])
            except (ValueError, OSError) as e:
                messagebox.showerror(self.title(), str(e), parent=self)
                return
        self.destroy()
        self.home.refresh()

    def _turn_off(self):
        allowed, reason = Alarm.can_turn_off(self.alarm, datetime.now())
        if not allowed:
            messagebox.showerror(self.title(), reason, parent=self)
            return
        if messagebox.askyesno(self.title(), "Turn the wake-up alarm off from tomorrow on?\n\nThis goes in your friend's "
                                             "report.", icon="warning", parent=self):
            self._do(Alarm.turn_off)


class LongTermGoalsScreen(ttk.Frame):
    """Long-term goal 1: the current subgoal (and proof for it), setting the next one, the done ones."""

    RULES = (f"One subgoal at a time. Each is due by 11:59 PM on its due date, at most {SUBGOAL_MAX_DAYS} days after "
             f"the day it's set, and can't be changed once set. It's done when you check it "
             f"off, or when an image proving it passes Claude's check. Every day it's overdue, and every {NEXT_SUBGOAL_HOURS} "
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
            self.proof_button.grid(row=4, column=0, sticky="w")
            ttk.Label(self.body, text="optional: an image that proves it's done (a screenshot is fine)",
                      style="Muted.TLabel").grid(row=4, column=1, columnspan=3, sticky="w", padx=(10, 0))
            self.done_var = tk.BooleanVar(self, value=False)
            self.done_check = ttk.Checkbutton(self.body, text="It's done", variable=self.done_var,
                                              command=lambda: self._check_off(current),
                                              state="disabled" if self.busy else "normal")
            self.done_check.grid(row=3, column=0, columnspan=4, sticky="w", pady=(0, 8))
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

    def _check_off(self, current):
        if not messagebox.askyesno("Subgoal done", f"Mark subgoal {current['number']} as done?\n\n{current['name']}\n\n"
                                                   f"It can't be undone. The next subgoal has to be set within "
                                                   f"{NEXT_SUBGOAL_HOURS} hours.", parent=self):
            self.done_var.set(False)
            return
        try:
            message = Long_Term_Goals.check_off(current["number"])
        except ValueError as e:
            self.refresh()
            messagebox.showerror("Subgoal done", str(e), parent=self)
            return
        self._show_message("")
        self.refresh()
        messagebox.showinfo("Subgoal done", message, parent=self)

    def _send_proof(self):
        path = filedialog.askopenfilename(parent=self, title="Image proving the subgoal is done",
                                          filetypes=IMAGE_TYPES)
        if not path:
            return
        self.busy = True
        self.proof_button.configure(state="disabled")
        self.done_check.configure(state="disabled")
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
    """Today's / tomorrow's work goal, the free pass, the 5-hour-day status, and the last month of results, one
    row per day."""

    RESULT_LABELS = {
        Work_Goals.MET: "Met",
        Work_Goals.MISSED: "Missed",
        Work_Goals.NO_GOAL: "No goal set",
        Work_Goals.FREE_PASS: "Free pass",
        Work_Goals.IN_PROGRESS: "In progress",
        Work_Goals.UPCOMING: "Upcoming",
        Work_Goals.NOT_TRACKED: "Before tracking started",
    }
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app

        ttk.Label(self, text="Work Goals", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        ttk.Label(self, text=Work_Goals.rules_text(), style="Muted.TLabel",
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
            self.rows[which] = (title, state, entry, button)
        ttk.Label(form, text="hours, e.g. 3, 4.5 or 3:30", style="Muted.TLabel").grid(
            row=0, column=4, rowspan=2, sticky="w", padx=(16, 0))

        status = ttk.Frame(self)
        status.pack(fill="x", padx=16, pady=(8, 0))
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
                                             ("result", "Result", 180, "w", True)])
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

    def _use_free_pass(self):
        today = date.today()
        if not messagebox.askyesno(
                "Free pass", f"Use the free pass for today ({day_label(today)})?\n\nToday's work goal won't count "
                             f"against you. It isn't a {LONG_WORK_DAY_HOURS}-hour day, it doesn't excuse photo checks, "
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

    def refresh(self, keep_message=False):
        now = datetime.now()
        today = now.date()
        tomorrow = today + timedelta(days=1)
        goal_by_day = Work_Goals.load_goals()
        passes = Work_Goals.free_pass_days()
        worked = worked_seconds_by_day()
        if self.app.tracker_status is not None:
            worked[today] = self.app.tracker_status.get("today_seconds", 0)  # includes the stretch still running
        start = Violations.tracking_start()
        if not keep_message:
            self._show_message("")

        for which, day in (("today", today), ("tomorrow", tomorrow)):
            title, state, entry, button = self.rows[which]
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

        self._show_long_day_state(today, worked, start)
        self._show_pass_state(today, passes)

        self.tree.delete(*self.tree.get_children())
        shown_week = None
        for d in [tomorrow] + [today - timedelta(days=i) for i in range(WORK_LOG_DAYS)]:
            if d == tomorrow and d not in goal_by_day:
                continue
            if Work_Goals.week_start(d) != shown_week:
                shown_week = Work_Goals.week_start(d)
                self._insert_week_row(shown_week, worked, start, today)
            result = Work_Goals.day_result(d, goal_by_day, worked, today, start, passes)
            goal = goal_by_day.get(d)
            bad = result in Work_Goals.BAD_RESULTS
            tag = ("bad",) if bad else ("good",) if result in (Work_Goals.MET, Work_Goals.FREE_PASS) else \
                ("muted",) if result in (Work_Goals.NOT_TRACKED, Work_Goals.UPCOMING) else ()
            self.tree.insert("", "end", values=(
                day_label(d) if d.year == today.year else f"{d.month}/{d.day}/{d.year}",
                Work_Goals.format_hm(goal) if goal is not None else "—",
                format_seconds(worked.get(d, 0)) if d <= today else "",
                self.RESULT_LABELS.get(result, result),
            ), tags=tag)

    def _insert_week_row(self, first, worked, start, today):
        """A header row above each week (Sun-Sat): its 5-hour day."""
        days = [first + timedelta(days=i) for i in range(7)]
        long_day = next((d for d in days if d <= today and Work_Goals.is_long_day(d, worked)), None)
        over = days[-1] < today
        if not Work_Goals.week_is_judged(first, start):
            five, tag = "Not judged (the week started before tracking)", ("week",)
        else:
            five = (f"{LONG_WORK_DAY_HOURS}h day: {day_label(long_day)}" if long_day else
                    f"No {LONG_WORK_DAY_HOURS}h day" + ("" if over else " yet"))
            tag = ("weekbad",) if over and long_day is None else ("week",)
        self.tree.insert("", "end", values=(f"Week of {day_label(first)}", "", "", five), tags=tag)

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
            text, style = ("Free pass used today: today's work goal doesn't count against you. "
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
    """Misc > Games Data: game time today and this week (both computers), against the limits (Games.py), and
    (v1.8) today's YouTube time before the freedom cutoff (YouTube.py)."""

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

        ttk.Label(self, text=f"YouTube before {YouTube.cutoff_label()}", style="Heading.TLabel").pack(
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
            f"  (blocked until {YouTube.cutoff_label()})" if y["blocked"] else
            "" if y["limited"] else f"  (it's after {YouTube.cutoff_label()}: no limit until tomorrow morning)"))


def show_text_window(parent, title, text, width=100, height=34, formatted=False):
    """A read-only window with long text (rules, examples) and a Close button. `formatted`: the first line of every
    block (blocks are split by blank lines) is a bold heading, and lines starting with "- " become bullet points."""
    win = tk.Toplevel(parent)
    win.title(title)
    win.transient(parent.winfo_toplevel())
    frame = ttk.Frame(win, padding=12)
    frame.pack(fill="both", expand=True)
    box = tk.Text(frame, wrap="word", width=width, height=height, relief="flat", bg=COLOR_BG, fg=COLOR_TEXT,
                  padx=8, pady=8, font=("Segoe UI", 10))
    scrollbar = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=scrollbar.set)
    if formatted:
        box.tag_configure("heading", font=("Segoe UI", 11, "bold"), spacing1=4, spacing3=2)
        box.tag_configure("bullet", lmargin1=8, lmargin2=24, spacing1=1)
        for block in text.split("\n\n"):
            lines = block.split("\n")
            if box.index("end-1c") != "1.0":
                box.insert("end", "\n\n")
            if len(lines) > 1:
                box.insert("end", lines[0], "heading")
                lines = lines[1:]
                box.insert("end", "\n")
            for i, line in enumerate(lines):
                if line.startswith("- "):
                    box.insert("end", "•  " + line[2:], "bullet")
                else:
                    box.insert("end", line)
                if i < len(lines) - 1:
                    box.insert("end", "\n")
    else:
        box.insert("1.0", text)
    box.configure(state="disabled")
    box.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")
    ttk.Button(win, text="Close", command=win.destroy).pack(anchor="e", padx=12, pady=(0, 12))
    win.focus_set()
    return win


def show_photo_result(parent, result, error, what="Photo"):
    """The popup after a photo was sent (Photo_Checks.submit_photo's (status, message), or the error it raised)."""
    if error is not None:
        messagebox.showerror(what, f"Something went wrong: {type(error).__name__}: {error}\n\nDetails are in "
                                   f"{LOG_PATH}", parent=parent)
        return
    status, message = result
    if status == Photo_Checks.APPROVED:
        messagebox.showinfo(f"{what} approved", message, parent=parent)
    elif status == Photo_Checks.PENDING:
        messagebox.showinfo(f"{what} saved", message, parent=parent)
    elif status == Photo_Checks.REJECTED:
        messagebox.showwarning(f"{what} not accepted", message, parent=parent)
    else:
        messagebox.showerror(f"{what} not sent", message, parent=parent)


class PhotoChecksScreen(ttk.Frame):
    """Misc > Photo Checks (v1.8, Photo_Checks.py): every check with its current period and buttons to send a photo,
    edit or delete it; "Add check…"; the light blue "i" button with all the rules; the recent photos and Claude's
    answers. Check names are shown here at runtime only."""

    INTRO = ("Things you have to prove on a schedule with a photo Claude checks. A period that ends without enough "
             "approved photos goes in your friend's 9 AM report (by the check's number, or its name if you tick "
             "\"Show name in report\"). Click \"i\" for all the rules.")

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        header = ttk.Frame(self)
        header.pack(fill="x", padx=16, pady=(12, 6))
        ttk.Label(header, text="Photo Checks", style="Heading.TLabel").pack(side="left")
        tk.Button(header, text="i", width=3, bg=COLOR_INFO_BG, fg=COLOR_INFO_FG, activebackground=COLOR_INFO_BG,
                  relief="flat", cursor="hand2", font=("Georgia", 12, "bold italic"),
                  command=self._show_rules).pack(side="right")
        ttk.Label(self, text=self.INTRO, style="Muted.TLabel", wraplength=1100, justify="left").pack(
            anchor="w", padx=16, pady=(0, 8))
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=16, pady=(0, 6))
        ttk.Button(bar, text="Add check…", command=self._add).pack(side="left")
        self.message = ttk.Label(bar, style="Muted.TLabel", wraplength=900, justify="left")
        self.message.pack(side="left", padx=(16, 0))
        self.rows = ttk.Frame(self)
        self.rows.pack(fill="x", padx=16, pady=(4, 10))
        ttk.Label(self, text="Recent photos", style="CategoryTime.TLabel").pack(anchor="w", padx=16, pady=(6, 4))
        table, self.tree = make_table(self, [("sent", "Sent", 150, "w", False), ("check", "Check", 230, "w", False),
                                             ("taken", "Taken", 150, "w", False),
                                             ("result", "Result", 150, "w", False),
                                             ("reason", "Claude's answer", 520, "w", True)])
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def _show_message(self, text, error=False):
        self.message.configure(text=text, style="Error.TLabel" if error else "Muted.TLabel")

    def _show_rules(self):
        show_text_window(self, "Photo check rules", Photo_Checks.rules_text(), formatted=True)

    def refresh(self, keep_message=False):
        now = datetime.now()
        today = now.date()
        if not keep_message:
            self._show_message("")
        for child in self.rows.winfo_children():
            child.destroy()
        self.reveal_vars = []  # keeps the checkboxes' variables alive
        checks = Photo_Checks.load_checks()
        subs = Photo_Checks.submissions()
        if not checks:
            ttk.Label(self.rows, text="No photo checks yet. \"Add check…\" makes one.", style="Muted.TLabel").grid(
                row=0, column=0, sticky="w")
        else:
            for col, title in enumerate(("#", "Check", "Schedule", "Status", "This period", "Report")):
                ttk.Label(self.rows, text=title, style="CategoryTime.TLabel").grid(
                    row=0, column=col, sticky="w", padx=(0, 18), pady=(0, 4))
        for row, check in enumerate(checks, start=1):
            st = Photo_Checks.status(check, now, subs)
            if Photo_Checks.in_beta(check, now):
                state, state_style = f"Beta until {when_label(check['beta_until'], today)}", "Warning.TLabel"
            else:
                allowed_at = Photo_Checks.deletable_from(check)
                state = "Active" + (f" (can be deleted from {day_label(allowed_at.date())})"
                                    if allowed_at > now else "")
                state_style = "TLabel"
            if Photo_Checks.in_free_edit(check, now):
                state += f"; free to edit until {when_label(Photo_Checks.free_edit_until(check), today)}"
            need = Photo_Checks.describe_need(check, st, now)
            if st["done"]:
                period_style = "Good.TLabel"
            elif not st["needed"]:
                period_style = "Muted.TLabel"
            elif st["alarm"] and now < st["alarm"][0]:
                period_style = "TLabel"  # its photo can't be taken yet
            elif not st["possible"] or (st["act_by"] - now).total_seconds() <= 6 * 3600:
                period_style = "Error.TLabel"
            elif (st["act_by"] - now).total_seconds() <= 24 * 3600:
                period_style = "Warning.TLabel"
            else:
                period_style = "TLabel"
            got = f"{len(st['approved'])} of {st['required']} approved"
            values = (check["label"], check["name"], f"{Photo_Checks.describe_schedule(check['schedule'])}, due "
                                                     f"{Photo_Checks.describe_due(check, now)}")
            for col, text in enumerate(values):
                ttk.Label(self.rows, text=text, wraplength=(0, 220, 230)[col], justify="left").grid(
                    row=row, column=col, sticky="w", padx=(0, 18), pady=3)
            ttk.Label(self.rows, text=state, style=state_style, wraplength=170, justify="left").grid(
                row=row, column=3, sticky="w", padx=(0, 18))
            ttk.Label(self.rows, text=f"{got}: {need}", style=period_style, wraplength=360, justify="left").grid(
                row=row, column=4, sticky="w", padx=(0, 18))
            reveal = tk.BooleanVar(value=check["reveal_name"])
            self.reveal_vars.append(reveal)
            ttk.Checkbutton(self.rows, text="Show name in report", variable=reveal,
                            command=lambda c=check, v=reveal: self._toggle_reveal(c, v)).grid(
                row=row, column=5, sticky="w", padx=(0, 18))
            buttons = ttk.Frame(self.rows)
            buttons.grid(row=row, column=6, sticky="e")
            send = ttk.Button(buttons, text="Send photo…", command=lambda c=check: self._send(c))
            send.pack(side="left")
            if st["done"]:
                send.configure(state="disabled")
            ttk.Button(buttons, text="Edit…", command=lambda c=check: self._edit(c)).pack(side="left", padx=(6, 0))
            # never greyed out: when it can't be deleted yet, clicking says why
            ttk.Button(buttons, text="Delete…", command=lambda c=check: self._delete(c)).pack(side="left", padx=(6, 0))
        self.rows.columnconfigure(4, weight=1)

        names = {c["id"]: f"{c['label']} {c['name']}" for c in Photo_Checks.load_checks(include_deleted=True)}
        self.tree.delete(*self.tree.get_children())
        for s in reversed(subs[-REPORT_ROWS:]):
            sent, taken = parse_iso(s.get("submitted_at")), parse_iso(s.get("taken_at"))
            result = s.get("status")
            if result == Photo_Checks.APPROVED:
                text, tag = f"Approved ({s.get('confidence')}%)", ("good",)
            elif result == Photo_Checks.PENDING:
                text, tag = "Waiting for Claude", ("muted",)
            else:
                text, tag = (f"Not accepted ({s.get('confidence')}%)" if s.get("confidence") is not None
                             else "Not accepted"), ("bad",)
            self.tree.insert("", "end", values=(
                when_label(sent, today) if sent else "", names.get(s.get("check"), "(deleted check)"),
                when_label(taken, today) if taken else "", text, s.get("reason", "")), tags=tag)

    def _send(self, check):
        path = filedialog.askopenfilename(parent=self, title=f"Photo for {check['name']}", filetypes=JPEG_TYPES)
        if not path:
            return
        self._show_message(f"Checking the photo for {check['name']} with Claude… (a few seconds)")
        run_in_background(self, lambda: Photo_Checks.submit_photo(check["id"], path), self._sent)

    def _sent(self, result, error):
        self.refresh()
        show_photo_result(self, result, error)

    def _toggle_reveal(self, check, var):
        reveal = bool(var.get())
        try:
            Photo_Checks.set_reveal_name(check["id"], reveal)
        except (ValueError, OSError) as e:
            messagebox.showerror("Photo check", str(e), parent=self)
            self.refresh()
            return
        self._show_message(f"Your friend's report now calls photo check {check['label']} "
                           + (f"\"{check['name']}\"." if reveal else "by its number and not by its name."))
        self.refresh(keep_message=True)

    def _add(self):
        CheckDialog(self)

    def _edit(self, check):
        CheckDialog(self, check)

    def _delete(self, check):
        now = datetime.now()
        allowed, reason = Photo_Checks.can_delete(check, now)
        if not allowed:
            messagebox.showerror("Delete photo check", reason, parent=self)
            return
        if not messagebox.askyesno(
                "Delete photo check",
                f"Delete photo check {check['label']} ({check['name']})?\n\nDeleting a check goes in your friend's "
                f"report{' (even in beta)' if Photo_Checks.in_beta(check, now) else ''}. Its name is remembered: "
                f"making a check with this name again goes in the report too.", icon="warning", parent=self):
            return
        try:
            Photo_Checks.delete_check(check["id"], now)
        except ValueError as e:
            messagebox.showerror("Delete photo check", str(e), parent=self)
            return
        self._show_message(f"Photo check {check['label']} was deleted.")
        self.refresh(keep_message=True)


class CheckDialog(tk.Toplevel):
    """Add a photo check, or edit one (`check`): 1) name, schedule, beta; 2) the good and bad example photos;
    3) the prompt. Then "Test your prompt" (Claude reviews it), "Test your example photos" (the good one has to pass
    and the bad one fail with the prompt), and only then "Submit" / "Save". Editing only the schedule saves
    straight away."""

    PROMPT_TIPS = (f"{PHOTO_CHECK_PROMPT_MIN_CHARS}-{PHOTO_CHECK_PROMPT_MAX_CHARS} characters. Say exactly what the "
                   "photo has to show to pass and what makes it fail, with specifics (treadmill example: how to read "
                   "its display and how many minutes it has to show). If the photo is of a building or place, say "
                   "whether the inside, the outside or either counts, and what each looks like (the outside may "
                   "show its name on a sign; the inside has no sign but is clearly that kind of place). Don't say "
                   "how often it's due: the schedule above handles that. Don't make it absurdly easy to pass.")
    UNIT_NAMES = {"days": Photo_Checks.DAY, "weeks": Photo_Checks.WEEK, "months": Photo_Checks.MONTH}
    EVERY_DAY = "every day"

    def __init__(self, screen, check=None):
        super().__init__(screen)
        self.screen = screen
        self.check = check
        self.prompt_ok = False  # Claude approved the prompt as it is now
        self.photos_ok = False  # ...and the example photos with it
        self.paths = {Photo_Checks.GOOD: None, Photo_Checks.BAD: None}  # newly chosen files
        self.busy = False
        self.title("Add a photo check" if check is None else f"Edit photo check {check['label']}")
        self.transient(screen.winfo_toplevel())
        self.configure(bg=COLOR_BG)
        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)
        body.columnconfigure(1, weight=1)
        r = 0
        # the check's first hours: anything can be changed for free, the name and beta too
        self.free = check is not None and Photo_Checks.in_free_edit(check, datetime.now())
        if check is not None:
            if self.free:
                until = Photo_Checks.free_edit_until(check)
                banner, banner_style = (f"Free to change anything until {when_label(until, datetime.now().date())} "
                                        f"(the first {Photo_Checks.PHOTO_CHECK_FREE_EDIT_HOURS} hours after it was "
                                        f"made), in beta or not.", "Good.TLabel")
            else:
                banner, banner_style = "Edits may result in violations in your friend's report.", "Error.TLabel"
            ttk.Label(body, text=banner, style=banner_style).grid(row=r, column=0, columnspan=3, sticky="w",
                                                                   pady=(0, 8))
            r += 1

        def section(text):
            nonlocal r
            ttk.Label(body, text=text, style="CategoryTime.TLabel").grid(row=r, column=0, columnspan=3, sticky="w",
                                                                        pady=(10 if r else 0, 4))
            r += 1

        def note(text):
            nonlocal r
            ttk.Label(body, text=text, style="Muted.TLabel", wraplength=780, justify="left").grid(
                row=r, column=0, columnspan=3, sticky="w", pady=(0, 4))
            r += 1

        section("1. The check")
        ttk.Label(body, text="Name:").grid(row=r, column=0, sticky="w", pady=2)
        if check is None or self.free:
            self.name_var = tk.StringVar(value=check["name"] if check else "")
            name = ttk.Entry(body, textvariable=self.name_var, width=50)
            name.grid(row=r, column=1, sticky="w")
            if check is None:
                name.focus_set()
            self.name_var.trace_add("write", lambda *_: self._invalidate(prompt=True))
        else:
            self.name_var = tk.StringVar(value=check["name"])
            ttk.Label(body, text=f"{check['name']}  (names can't be changed after the first "
                                 f"{Photo_Checks.PHOTO_CHECK_FREE_EDIT_HOURS} hours)").grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Label(body, text="Due:").grid(row=r, column=0, sticky="w", pady=2)
        due = ttk.Frame(body)
        due.grid(row=r, column=1, sticky="w")
        schedule = check["schedule"] if check else {"unit": Photo_Checks.WEEK, "every": 1, "times": 1,
                                                    "every_day": False}
        ttk.Label(due, text="every").pack(side="left")
        self.every_var = tk.StringVar(value=str(schedule["every"]))
        self.every_box = ttk.Combobox(due, textvariable=self.every_var, width=4, state="readonly")
        self.every_box.pack(side="left", padx=4)
        unit_name = next(k for k, v in self.UNIT_NAMES.items() if v == schedule["unit"])
        self.unit_var = tk.StringVar(value=unit_name)
        unit_box = ttk.Combobox(due, textvariable=self.unit_var, values=list(self.UNIT_NAMES), width=8,
                                state="readonly")
        unit_box.pack(side="left")
        ttk.Label(due, text=",  photos needed in each period:").pack(side="left", padx=(8, 4))
        self.times_var = tk.StringVar(value=self.EVERY_DAY if schedule["every_day"] and schedule["unit"] ==
                                      Photo_Checks.MONTH else str(schedule["times"]))
        self.times_box = ttk.Combobox(due, textvariable=self.times_var, width=10, state="readonly")
        self.times_box.pack(side="left")
        ttk.Label(due, text="(each on a different day)", style="Muted.TLabel").pack(side="left", padx=(6, 0))
        unit_box.bind("<<ComboboxSelected>>", lambda e: self._update_choices())
        self.every_box.bind("<<ComboboxSelected>>", lambda e: self._update_choices())
        self.times_box.bind("<<ComboboxSelected>>", lambda e: self._refresh_state())
        r += 1
        self.schedule_text = ttk.Label(body, style="Muted.TLabel")
        self.schedule_text.grid(row=r, column=1, sticky="w")
        r += 1
        ttk.Label(body, text="Due time:").grid(row=r, column=0, sticky="w", pady=2)
        due_row = ttk.Frame(body)
        due_row.grid(row=r, column=1, sticky="w")
        current_due = check["due_time"] if check else None
        self.due_var = tk.StringVar(value="" if current_due is None else Photo_Checks.describe_due_time(current_due))
        due_entry = ttk.Entry(due_row, textvariable=self.due_var, width=10)
        due_entry.pack(side="left")
        ttk.Label(due_row, text="optional, like 4:00 PM: the time on the period's last day the last photo is due. "
                                "Empty = midnight (the end of that day).", style="Muted.TLabel").pack(
            side="left", padx=(6, 0))
        self.due_var.trace_add("write", lambda *_: self._refresh_state())
        r += 1
        self.due_text = ttk.Label(body, style="Muted.TLabel")
        self.due_text.grid(row=r, column=1, sticky="w")
        r += 1
        self.locked = check is not None and Photo_Checks.is_alarm_check(check, datetime.now())
        if self.locked:
            for box in (self.every_box, unit_box, self.times_box, due_entry):
                box.configure(state="disabled")
            note("Linked to your wake-up alarm: its schedule and due time can't be changed (Home > Alarm links another "
                 "check).")
        if check is None or self.free:
            self.beta_var = tk.BooleanVar(value=True if check is None else check["beta"])
            beta_text = (f"Start in beta ({Photo_Checks.PHOTO_CHECK_BETA_DAYS} days: missing it isn't reported and "
                         f"changes are free; deleting it is still a violation)" if check is None else
                         f"In beta ({Photo_Checks.PHOTO_CHECK_BETA_DAYS} days from when it was made: missing it isn't "
                         f"reported; turned off, beta ends right away)")
            ttk.Checkbutton(body, text=beta_text, variable=self.beta_var).grid(row=r, column=0, columnspan=3,
                                                                               sticky="w", pady=2)
            r += 1
        if check is not None:
            now = datetime.now()
            if self.free:
                note("A new schedule starts today (the period it cuts short isn't judged); a new due time applies from "
                     "the next period on. A new name needs the prompt and example photos tested again.")
            elif Photo_Checks.edit_costs(check, now):
                note("Out of beta: changing the schedule, the due time or the prompt goes in your friend's report (one "
                     "item each). A new schedule starts today; the period it cuts short isn't judged. A new due time "
                     "applies from the next period on.")
            else:
                note(f"In beta until {when_label(check['beta_until'], now.date())}: changes are free (a new due time "
                     f"still applies from the next period on).")
        self.reveal_var = tk.BooleanVar(value=bool(check and check["reveal_name"]))
        ttk.Checkbutton(body, text="Show name in report (your friend's report says this check's name instead of its "
                                   "number; free to change any time)",
                        variable=self.reveal_var).grid(row=r, column=0, columnspan=3, sticky="w", pady=2)
        r += 1
        note("A check only works if Claude can answer yes or no about one photo: \"is this clearly a library?\", "
             "\"does the treadmill's display show at least 20 minutes?\".")

        section("2. Example photos (JPEG only)")
        note("Claude has to pass the good one and fail the bad one with your prompt. Make the bad one a near miss "
             "(close to passing, but it shouldn't), not something absurd. They're saved in the shared folder and "
             "can never be sent as proof.")
        self.photo_labels = {}
        for which, title in ((Photo_Checks.GOOD, "Good photo (should pass):"),
                             (Photo_Checks.BAD, "Bad photo (should fail):")):
            ttk.Label(body, text=title).grid(row=r, column=0, sticky="w", pady=2)
            label = ttk.Label(body, style="Muted.TLabel")
            label.grid(row=r, column=1, sticky="w")
            ttk.Button(body, text="Choose…" if check is None else "Replace…",
                       command=lambda w=which: self._choose_photo(w)).grid(row=r, column=2, sticky="e")
            self.photo_labels[which] = label
            r += 1

        section("3. The prompt: what Claude looks for")
        tips = ttk.Frame(body)
        tips.grid(row=r, column=0, columnspan=3, sticky="we")
        tips.columnconfigure(0, weight=1)
        ttk.Label(tips, text=self.PROMPT_TIPS, style="Muted.TLabel", wraplength=640, justify="left").grid(
            row=0, column=0, sticky="w")
        ttk.Button(tips, text="See examples", command=self._show_examples).grid(row=0, column=1, sticky="ne",
                                                                                 padx=(12, 0))
        r += 1
        self.prompt = tk.Text(body, wrap="word", width=96, height=11, font=("Segoe UI", 10), relief="solid",
                              borderwidth=1, padx=6, pady=6)
        self.prompt.grid(row=r, column=0, columnspan=3, sticky="we", pady=(6, 2))
        if check is not None:
            self.prompt.insert("1.0", check["prompt"])
        self.prompt.edit_modified(False)
        self.prompt.bind("<<Modified>>", self._on_prompt_modified)
        r += 1
        self.counter = ttk.Label(body, style="Muted.TLabel")
        self.counter.grid(row=r, column=0, columnspan=3, sticky="w")
        r += 1

        self.status = ttk.Label(body, wraplength=780, justify="left")
        self.status.grid(row=r, column=0, columnspan=3, sticky="w", pady=(10, 4))
        r += 1
        buttons = ttk.Frame(body)
        buttons.grid(row=r, column=0, columnspan=3, sticky="we", pady=(6, 0))
        ttk.Button(buttons, text="Cancel", command=self.destroy).pack(side="left")
        self.action = ttk.Button(buttons, command=self._on_action)
        self.action.pack(side="right")

        self._update_choices()
        self._show_photos()
        self._refresh_state()
        self.grab_set()

    # ── state ──

    def _schedule(self):
        """The schedule picked (a dict for Photo_Checks), or raises ValueError."""
        unit = self.UNIT_NAMES[self.unit_var.get()]
        times = self.times_var.get()
        every_day = times == self.EVERY_DAY
        return Photo_Checks.make_schedule(unit, self.every_var.get(), 0 if every_day else times, every_day)

    def _due_time(self):
        """The due time typed ("HH:MM" or None for midnight), or raises ValueError."""
        return Photo_Checks.parse_due_time(self.due_var.get())

    def _update_choices(self):
        unit = self.UNIT_NAMES[self.unit_var.get()]
        everies = [str(n) for n in range(1, PHOTO_CHECK_MAX_EVERY[unit] + 1)]
        self.every_box.configure(values=everies)
        if self.every_var.get() not in everies:
            self.every_var.set("1")
        most = Photo_Checks.max_times(unit, int(self.every_var.get()))
        times = [str(n) for n in range(1, most + 1)] + ([self.EVERY_DAY] if unit == Photo_Checks.MONTH else [])
        self.times_box.configure(values=times)
        if self.times_var.get() not in times:
            self.times_var.set("1")
        self._refresh_state()

    def _prompt_text(self):
        return self.prompt.get("1.0", "end").strip()

    def _on_prompt_modified(self, event=None):
        if self.prompt.edit_modified():
            self.prompt.edit_modified(False)
            self._invalidate(prompt=True)

    def _invalidate(self, prompt=False, photos=False):
        if prompt:
            self.prompt_ok = False
        if prompt or photos:
            self.photos_ok = False
        self._set_status("")
        self._refresh_state()

    def _prompt_changed(self):
        return self.check is None or self._prompt_text() != self.check["prompt"].strip()

    def _photos_changed(self):
        return self.check is None or any(self.paths.values())

    def _name_changed(self):
        """A check renamed in its first hours (Claude sees the name, so the prompt and photos are tested again)."""
        return self.check is not None and self.name_var.get().strip() != self.check["name"]

    def _beta_changed(self):
        return self.check is not None and self.free and bool(self.beta_var.get()) != self.check["beta"]

    def _stage(self):
        """"prompt" (test it with Claude), "photos" (test the example photos), or "save"."""
        review = self._prompt_changed() or self._name_changed()
        if review and not self.prompt_ok:
            return "prompt"
        if (review or self._photos_changed()) and not self.photos_ok:
            return "photos"
        return "save"

    def _refresh_state(self):
        n = len(self._prompt_text())
        ok = PHOTO_CHECK_PROMPT_MIN_CHARS <= n <= PHOTO_CHECK_PROMPT_MAX_CHARS
        self.counter.configure(text=f"{n} characters (needs {PHOTO_CHECK_PROMPT_MIN_CHARS}-"
                                    f"{PHOTO_CHECK_PROMPT_MAX_CHARS})", style="Muted.TLabel" if ok else "Error.TLabel")
        try:
            self.schedule_text.configure(text=Photo_Checks.describe_schedule(self._schedule()), style="Muted.TLabel")
        except (ValueError, KeyError) as e:
            self.schedule_text.configure(text=str(e), style="Error.TLabel")
        try:
            due = self._due_time()
            self.due_text.configure(text=f"Due at {Photo_Checks.describe_due_time(due)} on each period's last day"
                                         + (" (the end of the day)" if due is None else ""), style="Muted.TLabel")
        except ValueError as e:
            self.due_text.configure(text=str(e), style="Error.TLabel")
        if self.locked:
            self.due_text.configure(text=f"Due {Photo_Checks.describe_due(self.check, datetime.now())}",
                                    style="Muted.TLabel")
        stage = self._stage()
        label = {"prompt": "Test your prompt", "photos": "Test your example photos",
                 "save": "Submit" if self.check is None else "Save"}[stage]
        self.action.configure(text=label, state="disabled" if self.busy else "normal")

    def _set_status(self, text, style="TLabel"):
        self.status.configure(text=text, style=style)

    def _show_photos(self):
        for which, label in self.photo_labels.items():
            path = self.paths[which]
            if path:
                label.configure(text=os.path.basename(path), style="TLabel")
            elif self.check is not None and self.check[which]:
                exists = os.path.isfile(Photo_Checks.sample_path(self.check[which]) or "")
                label.configure(text=f"current: {self.check[which]['file']}"
                                     + ("" if exists else " (not on this computer yet)"), style="Muted.TLabel")
            else:
                label.configure(text="not chosen yet", style="Muted.TLabel")

    def _choose_photo(self, which):
        path = filedialog.askopenfilename(parent=self, title="Good example photo" if which == Photo_Checks.GOOD
                                          else "Bad example photo", filetypes=JPEG_TYPES)
        if not path:
            return
        try:
            Photo_Checks.check_sample(path)
        except Photos.PhotoError as e:
            messagebox.showerror("Example photo", str(e), parent=self)
            return
        self.paths[which] = path
        self._show_photos()
        self._invalidate(photos=True)

    def _photo_path(self, which):
        if self.paths[which]:
            return self.paths[which]
        if self.check is not None and self.check[which]:
            return Photo_Checks.sample_path(self.check[which])
        return None

    def _show_examples(self):
        text = "\n\n\n".join(f"{title}\n{'-' * len(title)}\n{body}" for title, body in Photo_Checks.EXAMPLE_PROMPTS)
        show_text_window(self, "Example prompts", "Two prompts that work. Copy what fits; yours has to fit your "
                                                  "own check.\n\n\n" + text, height=30)

    # ── the button: test the prompt, then the photos, then save ──

    def _on_action(self):
        if self.busy:
            return
        try:
            schedule = self._schedule()
            due_time = self._due_time()
        except (ValueError, KeyError) as e:
            messagebox.showerror(self.title(), str(e), parent=self)
            return
        name = self.name_var.get().strip()
        if self.check is None or self._name_changed():
            problem, _ = Photo_Checks.name_status(name, renaming=self.check)
            if problem:
                messagebox.showerror(self.title(), problem, parent=self)
                return
        prompt = self._prompt_text()
        stage = self._stage()
        if stage in ("prompt", "photos") and self._prompt_changed():
            problem = Photo_Checks.prompt_problem(prompt)
            if problem:
                messagebox.showerror(self.title(), problem, parent=self)
                return
        if stage == "prompt":
            self._run("Claude is reviewing your prompt… (a few seconds)",
                      lambda: Claude_Vision.review_prompt(name, prompt), self._prompt_reviewed)
        elif stage == "photos":
            good, bad = self._photo_path(Photo_Checks.GOOD), self._photo_path(Photo_Checks.BAD)
            if not good or not bad:
                messagebox.showerror(self.title(), "Choose both example photos first.", parent=self)
                return
            for path in (good, bad):
                if not os.path.isfile(path):
                    messagebox.showerror(self.title(), f"{os.path.basename(path)} isn't on this computer (yet). "
                                                       f"Replace it, or wait for Google Drive.", parent=self)
                    return
            self._run("Claude is checking both example photos with your prompt… (up to a minute)",
                      lambda: (Claude_Vision.check_photo(good, name, prompt),
                               Claude_Vision.check_photo(bad, name, prompt)), self._photos_tested)
        else:
            self._save(name, schedule, prompt, due_time)

    def _run(self, text, fn, on_done):
        self.busy = True
        self._set_status(text, "Muted.TLabel")
        self._refresh_state()

        def done(result, error):
            if not self.winfo_exists():
                return
            self.busy = False
            on_done(result, error)
            self._refresh_state()
        run_in_background(self, fn, done)

    def _prompt_reviewed(self, verdict, error):
        if error is not None:
            self._set_status(f"Claude couldn't review it: {error}", "Error.TLabel")
            return
        if verdict.approved:
            self.prompt_ok = True
            self._set_status(f"Prompt approved: {verdict.reason}\nNext: test your example photos with it.",
                             "Good.TLabel")
        else:
            self._set_status(f"Prompt not accepted: {verdict.reason}", "Error.TLabel")

    def _photos_tested(self, verdicts, error):
        if error is not None:
            self._set_status(f"Claude couldn't check the photos: {error}", "Error.TLabel")
            return
        good, bad = verdicts
        lines = [f"Good photo: {'passed' if good.approved else 'FAILED (it has to pass)'} "
                 f"({good.fields.get('confidence')}% sure). {good.reason}",
                 f"Bad photo: {'failed' if not bad.approved else 'PASSED (it has to fail)'} "
                 f"({bad.fields.get('confidence')}% sure). {bad.reason}"]
        if good.approved and not bad.approved:
            self.photos_ok = True
            lines.append("Both work. " + ("Submit to make the check." if self.check is None else "Save the changes."))
            self._set_status("\n".join(lines), "Good.TLabel")
        else:
            lines.append("Change the prompt or the photos and test again.")
            self._set_status("\n".join(lines), "Error.TLabel")

    def _save(self, name, schedule, prompt, due_time):
        now = datetime.now()
        try:
            if self.check is None:
                _, readded = Photo_Checks.name_status(name)
                warning = (f"\n\nA check with this name was deleted before (photo check {readded['label']}): making "
                           f"it again goes in your friend's report." if readded else "")
                beta = bool(self.beta_var.get())
                first, last = Photo_Checks.first_period(schedule, due_time, now)
                if not messagebox.askyesno(
                        "Add photo check",
                        f"Make the check \"{name}\" ({Photo_Checks.describe_schedule(schedule)}, due "
                        f"{Photo_Checks.describe_due_time(due_time)})?\n\nIt starts now: "
                        f"its first period is {Photo_Checks.period_label(first, last)}. "
                        + (f"It's in beta for {Photo_Checks.PHOTO_CHECK_BETA_DAYS} days." if beta else
                           "It isn't in beta: missing it goes in your friend's report from the first period.")
                        + warning, parent=self):
                    return
                Photo_Checks.create_check(name, schedule, beta, prompt, self.paths[Photo_Checks.GOOD],
                                          self.paths[Photo_Checks.BAD], now, reveal_name=bool(self.reveal_var.get()),
                                          due_time=due_time)
                message = f"Photo check \"{name}\" was made."
            else:
                costly = []
                if schedule != self.check["schedule"]:
                    costly.append("the schedule")
                if due_time != self.check["due_time"]:
                    costly.append("the due time")
                if self._prompt_changed():
                    costly.append("the prompt")
                reveal = bool(self.reveal_var.get())
                reveal_changed = reveal != self.check["reveal_name"]
                renamed, beta_changed = self._name_changed(), self._beta_changed()
                if not (costly or self._photos_changed() or reveal_changed or renamed or beta_changed):
                    messagebox.showinfo(self.title(), "Nothing was changed.", parent=self)
                    return
                reported = costly if Photo_Checks.edit_costs(self.check, now) else []
                text = (f"Changing {' and '.join(reported)} goes in your friend's report "
                        f"({len(reported)} item{'s' if len(reported) != 1 else ''})." if reported else
                        "This is free (its first hours, in beta, or only the example photos or showing the name "
                        "changed).")
                if beta_changed and not self.beta_var.get():
                    text += "\n\nBeta ends now: from now on a missed period goes in your friend's report."
                if not messagebox.askyesno(self.title(), f"Save the changes to photo check {self.check['label']}?"
                                                         f"\n\n{text}", parent=self):
                    return
                Photo_Checks.edit_check(self.check["id"], schedule=schedule,
                                        prompt=prompt if self._prompt_changed() else None,
                                        good_path=self.paths[Photo_Checks.GOOD], bad_path=self.paths[Photo_Checks.BAD],
                                        now=now, reveal_name=reveal, due_time=due_time,
                                        name=name if renamed else None,
                                        beta=bool(self.beta_var.get()) if beta_changed else None)
                message = f"Photo check {self.check['label']} was changed."
        except (ValueError, Photos.PhotoError, OSError) as e:
            messagebox.showerror(self.title(), str(e), parent=self)
            return
        self.destroy()
        self.screen._show_message(message)
        self.screen.refresh(keep_message=True)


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
        Violations.PHOTO_CHECK: "Photo check",
        Violations.ALARM: "Wake-up alarm",
        Violations.LIBRARY: "Library",
        Violations.GOAL: "Long-term goal",
        Violations.APP_CLOSED: "Tracker closed",
        Violations.UPDATE_WINDOW: "Update window",
        Violations.SYNC_LATE: "Synced late",
        Violations.WENT_SILENT: "Computer silent",
    }
    EXPLANATION = ("Each of these is pushed to your phone when it's recorded. Everything waiting goes to your friend "
                   "in one Discord message at 9 AM (or the first time the tracker runs after that), and that message "
                   "is pushed to your phone too. A work goal on a free-pass day is excused.")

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
            when = (f"is due now and goes out within a few minutes: the tracker sends it once it has run "
                    f"{REPORT_STARTUP_WAIT_SECONDS // 60} minutes since starting or waking up"
                    if first <= now else f"goes out {when_label(first, today)}")
            self.status.configure(text=f"{len(waiting)} waiting for your friend's report (the next one {when}).",
                                  style="Error.TLabel")

        notes = []
        problem = Discord_Notifier.friend_problem()
        if problem:
            notes.append(f"Reports can't be sent: {problem}.")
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
                text = "Due: sending in a few min" if due is None or due <= now else f"Waiting: {when_label(due, today)}"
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
        ttk.Button(top_bar, text="Home", command=self.show_home).pack(side="left")
        ttk.Button(top_bar, text="Long-Term Goals", command=self.show_goals).pack(side="left", padx=(8, 0))

        # clicking opens the dropdown; picking an option goes straight to that summary
        self.monitoring_menu = tk.Menu(self, tearoff=False, postcommand=self._build_monitoring_menu)
        ttk.Menubutton(top_bar, text="Monitoring Data", menu=self.monitoring_menu,
                       direction="below").pack(side="left", padx=(8, 0))
        ttk.Button(top_bar, text="Work Goals", command=self.show_work_goals).pack(side="left", padx=(8, 0))
        ttk.Button(top_bar, text="Friend Reports", command=self.show_reports).pack(side="left", padx=(8, 0))
        self.misc_menu = tk.Menu(self, tearoff=False)
        self.misc_menu.add_command(label="Games Data", command=self.show_games)
        self.misc_menu.add_command(label="Photo Checks", command=self.show_photo_checks)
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
        self.home = HomeScreen(container, self)
        self.goals = LongTermGoalsScreen(container, self)
        self.monitoring = MonitoringScreen(container, self)
        self.work_goals = WorkGoalsScreen(container, self)
        self.reports = FriendReportsScreen(container, self)
        self.pomodoro = PomodoroScreen(container, self)
        self.games = GamesScreen(container, self)
        self.photo_checks = PhotoChecksScreen(container, self)
        for screen in (self.home, self.goals, self.monitoring, self.work_goals, self.reports, self.pomodoro, self.games,
                       self.photo_checks):
            screen.grid(row=0, column=0, sticky="nsew")

        self.current = None
        self._pomodoro_default_bg = self.pomodoro_button.cget("bg")
        self._poll_status()
        self._tick_pomodoro()
        self.show_home()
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

    def show_home(self):
        self.home.refresh()
        self._show(self.home)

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

    def show_photo_checks(self):
        self.photo_checks.refresh()
        self._show(self.photo_checks)

    def _check_day(self):
        """If the window stays open past midnight, refresh the screen that's showing (days, deadlines). The home
        screen is refreshed every time (today's work time, time left)."""
        if date.today() != self.today:
            self.today = date.today()
            if self.current in (self.home, self.goals, self.work_goals, self.reports, self.photo_checks):
                self.current.refresh()
        elif self.current is self.home:
            self.home.refresh(keep_scroll=True)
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
