import ctypes
import os
import sys
import time
import tkinter as tk
import traceback
from datetime import date, datetime
from tkinter import messagebox, ttk
from tkinter import font as tkfont

GUI_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(GUI_DIR)
sys.path.insert(0, os.path.join(REPO_DIR, "monitoring_system"))

from App_Log import log, send_output_to_log

# opened from the tray it runs under pythonw.exe, where stdout/stderr are None and tracebacks
# would vanish -- keep them in the shared log file instead
send_output_to_log()

import Sync
import Sync_Checks
import Update_Window
from Config import LOG_PATH
from Summary_Reader import get_range_options
from Tracker import acquire_single_instance_lock
from Work_Mode import worked_seconds_by_day

from gui_common import (COLOR_MET, COLOR_MUTED, COLOR_OVERDUE, COLOR_TEXT, COLOR_WARNING, COLOR_WORK_ON,
                        COLOR_WORK_PAUSED, clock, format_seconds, tracker_request)
from home_screen import HomeScreen
from long_term_goals_screen import LongTermGoalsScreen
from monitoring_screen import MonitoringScreen
from work_goals_screen import WorkGoalsScreen
from games_screen import GamesScreen
from sleep_screen import SleepScreen
from exercise_screen import ExerciseScreen
from photo_checks_screen import PhotoChecksScreen
from pomodoro_screen import PomodoroScreen, format_timer
from friend_reports_screen import FriendReportsScreen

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
                    the "i" button with all the rules), Sleep and Exercise (v2.0 rough drafts: the Oura ring's data,
                    Oura_Data.py / Sleep.py / Exercise.py, and adding a gym session with a photo).
The top bar also shows today's work mode time (both machines'), when the other machine last synced (two-machine
sync, monitoring_system/Sync.py: every screen shows both machines' data merged), an open update window, and, on
the far right, the work mode button: it starts work mode right away, or (while it's on) asks the tracker to open its "end work mode?"
friction window. Work mode itself runs in the tracker (monitoring_system/Work_Mode.py); this window only
talks to it over the tracker's localhost server, so the button is disabled while the tracker isn't running.
Claude checks (photos, proof images) run on a background thread so the window stays responsive.
Run via RUN_GUI.py at the repo root (or `python gui/app.py`); the tray app (computer_app/launcher.py)
opens it the same way. Only one window at a time: starting it again focuses the open one.
Files: this one is the window (top bar, switching screens, main()); each screen is its own file in gui/ --
home_screen.py (+ alarm_dialog.py), long_term_goals_screen.py, monitoring_screen.py, work_goals_screen.py,
friend_reports_screen.py, games_screen.py, photo_checks_screen.py (+ photo_check_dialog.py), sleep_screen.py,
exercise_screen.py,
pomodoro_screen.py -- and what they share (colors, formatting, widgets, the tracker's server) is gui_common.py.
'''

WINDOW_TITLE = "Activity Tracker"
GUI_LOCK_NAME = "ActivityTracker_GUI_SingleInstance"
DAY_CHECK_MS = 60_000  # how often to check whether the date rolled over while the window is open
STATUS_POLL_MS = 5_000  # how often the work mode button / today's work time ask the tracker for news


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
        self.misc_menu.add_command(label="Sleep", command=self.show_sleep)
        self.misc_menu.add_command(label="Exercise", command=self.show_exercise)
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
        self.sleep = SleepScreen(container, self)
        self.exercise = ExerciseScreen(container, self)
        for screen in (self.home, self.goals, self.monitoring, self.work_goals, self.reports, self.pomodoro, self.games,
                       self.photo_checks, self.sleep, self.exercise):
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

    def show_sleep(self):
        self.sleep.refresh()
        self._show(self.sleep)

    def show_exercise(self):
        self.exercise.refresh()
        self._show(self.exercise)

    def _check_day(self):
        """If the window stays open past midnight, refresh the screen that's showing (days, deadlines). The home
        screen is refreshed every time (today's work time, time left)."""
        if date.today() != self.today:
            self.today = date.today()
            if self.current in (self.home, self.goals, self.work_goals, self.reports, self.photo_checks, self.sleep,
                                self.exercise):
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
