from datetime import date, datetime
from tkinter import ttk

import Discord_Notifier
import Update_Window
import Violations
import Work_Goals
from Config import REPORT_STARTUP_WAIT_SECONDS, UPDATE_WINDOW_HISTORY_IN_REPORT
from Work_Goals import day_label

from gui_common import REPORT_ROWS, clock, make_table, parse_iso, when_label

'''
The Friend Reports screen: every violation (waiting, sent or excused), the last report, and recent
update windows (monitoring_system/Violations.py).
'''


class FriendReportsScreen(ttk.Frame):
    """Everything that goes in the friend's report: waiting, sent, or excused, plus the last report."""

    SECTION_LABELS = {
        Violations.WORK: "Work",
        Violations.PHOTO_CHECK: "Photo check",
        Violations.ALARM: "Wake-up alarm",
        Violations.BEDTIME: "Bedtime",
        Violations.SLEEP_MISSING: "Missing sleep data",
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
