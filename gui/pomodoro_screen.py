import tkinter as tk
from tkinter import messagebox, ttk

from Config import POMODORO_MAX_SECONDS, POMODORO_PRESET_MINUTES

from gui_common import COLOR_BG, COLOR_MUTED, COLOR_TEXT, COLOR_WORK_PAUSED, format_seconds, tracker_request

'''
The Pomodoro screen: the timer runs in the tracker (monitoring_system/Pomodoro.py); this only asks it
over the local server.
'''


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
