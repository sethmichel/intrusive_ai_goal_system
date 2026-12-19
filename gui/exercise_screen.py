from datetime import datetime
from tkinter import filedialog, simpledialog, ttk

import Exercise
import Oura_Data
from Config import GYM_MAX_MINUTES, WORKOUT_MIN_MINUTES
from Work_Goals import day_label

from gui_common import JPEG_TYPES, clock, make_table, run_in_background, when_label
from photo_checks_screen import show_photo_result
from sleep_screen import OuraBar, duration, show

'''
Misc > Exercise (v2.0 rough draft, to see what data there is): every workout (the Oura ring's, and gym sessions proven
with a photo) and Oura's daily activity (monitoring_system/Exercise.py).
SECRET: everything that comes from Oura, on the level of API keys (CLAUDE.md, "Secrets"). Never put a real value, or a
fact read from the data, in code, comments, docs, tests, logs, commit messages or chat. Counts and field names are fine.
This screen shows it at runtime only.
'''

METERS_PER_MILE = 1609.344


class ExerciseScreen(ttk.Frame):
    INTRO = (f"A workout is at least {WORKOUT_MIN_MINUTES} minutes. Workouts come from the Oura ring. For the gym, where the ring is off, add a session with one photo of "
             "the gym (the original JPEG from your phone, inside or outside) and the minutes; Claude checks the photo. "
             "Workouts typed into Oura's app by hand are listed but don't count. There are no rules about exercise yet.")

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        ttk.Label(self, text="Exercise", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        ttk.Label(self, text=self.INTRO, style="Muted.TLabel", wraplength=1100, justify="left").pack(
            anchor="w", padx=16, pady=(0, 8))
        self.bar = OuraBar(self, self.refresh)
        self.bar.pack(anchor="w", padx=16, pady=(0, 8))
        row = ttk.Frame(self)
        row.pack(anchor="w", padx=16, pady=(0, 8))
        self.add_button = ttk.Button(row, text="Add gym session…", command=self._add_gym)
        self.add_button.pack(side="left")
        self.message = ttk.Label(row, style="Muted.TLabel")
        self.message.pack(side="left", padx=(12, 0))
        table, self.workouts = make_table(self, [
            ("when", "When", 240, "w", False), ("activity", "Workout", 170, "w", False),
            ("minutes", "Minutes", 80, "e", False), ("intensity", "Intensity", 90, "w", False),
            ("calories", "Calories", 80, "e", False), ("distance", "Distance", 80, "e", False),
            ("source", "Where it's from", 240, "w", False), ("counts", "Counts", 70, "w", False),
            ("note", "Note", 300, "w", True)])
        table.pack(fill="both", expand=True, padx=16)
        ttk.Label(self, text="Every day", style="CategoryTime.TLabel").pack(anchor="w", padx=16, pady=(12, 4))
        table, self.days = make_table(self, [
            ("day", "Day (4 AM to 4 AM)", 170, "w", False), ("score", "Score", 70, "e", False),
            ("steps", "Steps", 80, "e", False), ("active", "Active calories", 120, "e", False),
            ("total", "All calories", 110, "e", False), ("high", "High activity", 110, "e", False),
            ("medium", "Medium", 90, "e", False), ("low", "Low", 90, "e", False),
            ("sedentary", "Sitting", 90, "e", False), ("off", "Ring off", 90, "e", False)])
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def refresh(self):
        self.bar.refresh()
        today = datetime.now().date()
        self.workouts.delete(*self.workouts.get_children())
        for w in Exercise.workouts():
            when = when_label(w["start"], today) + (f" – {clock(w['end'])}" if w["end"] else "")
            miles = "" if w["distance"] is None else f"{w['distance'] / METERS_PER_MILE:.1f} mi"
            calories = "" if w["calories"] is None else f"{w['calories']:.0f}"
            self.workouts.insert("", "end", values=(
                when, w["activity"], show(w["minutes"]), w["intensity"] or "", calories, miles, w["source"],
                "Yes" if w["counts"] else "No", w["note"]), tags=() if w["counts"] else ("muted",))
        self.days.delete(*self.days.get_children())
        for r in Exercise.activity_days():
            day = Oura_Data.day_of(r)
            self.days.insert("", "end", values=(
                day_label(day) if day else r["day"], show(r.get("score")), show(r.get("steps")),
                show(r.get("active_calories")), show(r.get("total_calories")), duration(r.get("high_activity_time")),
                duration(r.get("medium_activity_time")), duration(r.get("low_activity_time")),
                duration(r.get("sedentary_time")), duration(r.get("non_wear_time"))))

    def _add_gym(self):
        minutes = simpledialog.askinteger("Gym session", "How many minutes did you work out?", parent=self,
                                          minvalue=WORKOUT_MIN_MINUTES, maxvalue=GYM_MAX_MINUTES)
        if minutes is None:
            return
        path = filedialog.askopenfilename(parent=self, title="Photo of the gym", filetypes=JPEG_TYPES)
        if not path:
            return
        self.add_button.configure(state="disabled")
        self.message.configure(text="Checking the photo with Claude… (a few seconds)")
        run_in_background(self, lambda: Exercise.submit_gym_photo(path, minutes), self._sent)

    def _sent(self, result, error):
        self.add_button.configure(state="normal")
        self.message.configure(text="")
        self.refresh()
        show_photo_result(self, result, error)
