from datetime import datetime, timedelta
from tkinter import filedialog, messagebox, ttk

import Claude_Vision
import Long_Term_Goals
import Violations
from Config import LOG_PATH, NEXT_SUBGOAL_HOURS, SUBGOAL_MAX_DAYS
from Work_Goals import day_label

from gui_common import IMAGE_TYPES, make_table, run_in_background, when_label

'''
The Long-Term Goals screen: long-term goal 1 and its subgoals (monitoring_system/Long_Term_Goals.py).
'''


class LongTermGoalsScreen(ttk.Frame):
    """Long-term goal 1: the current subgoal (and proof for it), setting the next one, the done ones."""

    RULES = (f"One subgoal at a time. Each is due by 11:59 PM on its due date, at most {SUBGOAL_MAX_DAYS} days after "
             f"the day it's set, and can't be changed once set. It's done when an image "
             f"proving it passes Claude's check. Every day it's overdue, and every {NEXT_SUBGOAL_HOURS} "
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
            ttk.Label(self.body, text="an image that proves it's done (a screenshot is fine); Claude checks it",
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
