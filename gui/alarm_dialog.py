import tkinter as tk
from datetime import datetime, timedelta
from tkinter import messagebox, ttk

import Alarm
import Alarm_Times
import Photo_Checks
from Work_Goals import day_label

from gui_common import COLOR_BG, clock

'''
The Home screen's Alarm window: turn the wake-up alarm on / off, link it to a photo check, set
tomorrow's alarm time (monitoring_system/Alarm.py).
'''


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
