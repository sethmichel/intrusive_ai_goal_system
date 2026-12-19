from datetime import date, datetime, timedelta
from tkinter import messagebox, ttk

import Violations
import Work_Goals
from Config import FREE_PASS_COOLDOWN_WEEKS, LONG_WORK_DAY_HOURS
from Work_Goals import day_label
from Work_Mode import worked_seconds_by_day

from gui_common import format_seconds, make_table

'''
The Work Goals screen: today's / tomorrow's work goal, the free pass, the 5-hour day, and the last
month day by day (monitoring_system/Work_Goals.py).
'''

WORK_LOG_DAYS = 31  # rows in the Work Goals table (plus tomorrow)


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
