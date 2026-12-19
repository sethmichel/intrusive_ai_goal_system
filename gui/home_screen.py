import tkinter as tk
from datetime import datetime, timedelta
from tkinter import ttk

from App_Log import log
import Alarm
import Alarm_Times
import Home_Checklist
import Photo_Checks
from Config import LOG_PATH
from Work_Goals import day_label
from Work_Mode import worked_seconds_by_day

from gui_common import (COLOR_BG, COLOR_MET, COLOR_MUTED, COLOR_OVERDUE, COLOR_TEXT, COLOR_WARNING, ScrollableFrame,
                        clock)
from alarm_dialog import AlarmDialog

'''
The Home screen (v1.8, opens first): what the rules still want this week and next
(monitoring_system/Home_Checklist.py), plus the Alarm button (alarm_dialog.py).
'''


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
