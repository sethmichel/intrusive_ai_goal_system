import tkinter as tk
from datetime import date, datetime
from tkinter import messagebox, ttk

import Oura_Data
import Sleep
from Config import IS_LAPTOP
from Work_Goals import day_label

from gui_common import COLOR_BG, COLOR_TEXT, clock, format_seconds, make_table, run_in_background, when_label

'''
Misc > Sleep (v2.0 rough draft, to see what data there is): every night the Oura ring has, and everything about the
selected one (monitoring_system/Sleep.py). Also OuraBar, the import line the Exercise screen shows too.
SECRET: everything that comes from Oura, on the level of API keys (CLAUDE.md, "Secrets"). Never put a real value, or a
fact read from the data, in code, comments, docs, tests, logs, commit messages or chat. Counts and field names are fine.
This screen shows it at runtime only.
'''


class OuraBar(ttk.Frame):
    """When the Oura data last came in, a problem if there is one, and "Import now" (the PC only)."""

    def __init__(self, parent, on_imported):
        super().__init__(parent)
        self.on_imported = on_imported
        self.button = ttk.Button(self, text="Import now", command=self._import)
        if not IS_LAPTOP:
            self.button.pack(side="left", padx=(0, 12))
        self.label = ttk.Label(self, wraplength=1000, justify="left")
        self.label.pack(side="left")

    def refresh(self):
        status = Oura_Data.status()
        updated = status["updated_at"]
        text = (f"Last import from Oura: {when_label(updated, date.today())}." if updated else
                "Nothing imported from Oura yet.")
        if IS_LAPTOP:
            text += " The PC imports it."
        self.label.configure(text=f"{text} {status['problem'] or ''}".strip(),
                             style="Error.TLabel" if status["problem"] else "Muted.TLabel")

    def _import(self):
        self.button.configure(state="disabled")
        self.label.configure(text="Asking Oura…", style="Muted.TLabel")
        run_in_background(self, Oura_Data.import_now, self._imported)

    def _imported(self, problem, error):
        self.button.configure(state="normal")
        self.on_imported()
        if error is not None:
            messagebox.showerror("Oura", f"Something went wrong: {type(error).__name__}: {error}", parent=self)


def show(value, unit=""):
    return "–" if value is None else f"{round(value, 1):g}{unit}" if isinstance(value, float) else f"{value}{unit}"


def duration(seconds):
    return "–" if seconds is None else format_seconds(seconds)


def words(name):
    return str(name).replace("_", " ")


class SleepScreen(ttk.Frame):
    COLUMNS = [("day", "Woke up", 100, "w", False), ("score", "Score", 60, "e", False),
               ("bed", "In bed", 90, "e", False), ("up", "Up", 90, "e", False),
               ("asleep", "Asleep", 80, "e", False), ("efficiency", "Efficiency", 90, "e", False),
               ("deep", "Deep", 75, "e", False), ("rem", "REM", 75, "e", False), ("light", "Light", 75, "e", False),
               ("awake", "Awake", 75, "e", False), ("latency", "To fall asleep", 110, "e", False),
               ("hr", "Lowest HR", 90, "e", False), ("hrv", "HRV", 60, "e", False),
               ("readiness", "Readiness", 90, "e", False), ("note", "", 200, "w", True)]

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.nights = {}
        ttk.Label(self, text="Sleep", style="Heading.TLabel").pack(anchor="w", padx=16, pady=(12, 6))
        ttk.Label(self, text=Sleep.rules_text(), style="Muted.TLabel", wraplength=1100, justify="left").pack(
            anchor="w", padx=16, pady=(0, 8))
        self.bar = OuraBar(self, self.refresh)
        self.bar.pack(anchor="w", padx=16, pady=(0, 8))
        table, self.tree = make_table(self, self.COLUMNS)
        table.pack(fill="both", expand=True, padx=16)
        self.tree.bind("<<TreeviewSelect>>", lambda e: self._show_details())
        self.details = tk.Text(self, height=13, wrap="word", relief="flat", bg=COLOR_BG, fg=COLOR_TEXT, padx=8, pady=8,
                               font=("Segoe UI", 10), state="disabled")
        self.details.pack(fill="x", padx=16, pady=(8, 16))

    def refresh(self):
        self.bar.refresh()
        selected = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        self.nights = {}
        for n in Sleep.nights(datetime.now().date()):
            row = n["day"].isoformat()
            self.nights[row] = n
            s, score = n["sleep"], (n["score"] or {}).get("score")
            if s is None:
                note = ("Not here yet (sync Oura's app)" if n["missing"] == Sleep.NOT_YET else
                        "No data (ring not worn?)" if n["missing"] else "Only a short sleep")
                values, tag = [day_label(n["day"]), show(score), *[""] * 12, note], ("muted",)
            else:
                start, end = n["bed"], Oura_Data.moment(s.get("bedtime_end"))
                values = [day_label(n["day"]), show(score), clock(start) if start else "–", clock(end) if end else "–",
                          duration(s.get("total_sleep_duration")), show(s.get("efficiency"), "%"),
                          duration(s.get("deep_sleep_duration")), duration(s.get("rem_sleep_duration")),
                          duration(s.get("light_sleep_duration")), duration(s.get("awake_time")),
                          duration(s.get("latency")), show(s.get("lowest_heart_rate")), show(s.get("average_hrv")),
                          show((n["readiness"] or {}).get("score")),
                          f"+ {len(n['naps'])} nap{'s' if len(n['naps']) != 1 else ''}" if n["naps"] else ""]
                tag = ("bad",) if n["late"] else ()
            self.tree.insert("", "end", iid=row, values=values, tags=tag)
        rows = [r for r in selected if r in self.nights] or [r for r, n in self.nights.items() if n["sleep"]][:1]
        if rows:
            self.tree.selection_set(rows[0])
        self._show_details()

    def _show_details(self):
        selected = self.tree.selection()
        night = self.nights.get(selected[0]) if selected else None
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", "\n".join(self._detail_lines(night)) if night else "")
        self.details.configure(state="disabled")

    def _detail_lines(self, n):
        def ratings(record):
            parts = (record or {}).get("contributors") or {}
            return ", ".join(f"{words(k)} {show(v)}" for k, v in parts.items()) or "–"

        s, r = n["sleep"], n["readiness"] or {}
        lines = [f"Sleep score made up of (1-100): {ratings(n['score'])}",
                 f"Readiness made up of (1-100): {ratings(r)}; temperature {show(r.get('temperature_deviation'))} °C "
                 f"from normal"]
        if s:
            lines += [f"Time in bed {duration(s.get('time_in_bed'))}, restless periods {show(s.get('restless_periods'))}, "
                      f"average heart rate {show(s.get('average_heart_rate'))}, breaths per minute "
                      f"{show(s.get('average_breath'))}, blood oxygen {show(n['spo2'], '%')}",
                      f"Ring battery low: {'yes' if s.get('low_battery_alert') else 'no'}"]
        for nap in n["naps"]:
            start = Oura_Data.moment(nap.get("bedtime_start"))
            lines.append(f"Nap {clock(start) if start else ''}: {duration(nap.get('total_sleep_duration'))}")
        advice = Sleep.suggestion()
        if advice:
            text = f"{words(advice.get('status'))}" + (
                f", {words(advice['recommendation'])}" if advice.get("recommendation") else "")
            lines.append(f"Oura's latest bedtime advice ({advice['day']}): {text}")
        return lines
