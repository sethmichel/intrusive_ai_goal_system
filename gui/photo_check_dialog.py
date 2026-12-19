import os
import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

import Claude_Vision
import Photo_Checks
import Photos
from Config import PHOTO_CHECK_MAX_EVERY, PHOTO_CHECK_PROMPT_MAX_CHARS, PHOTO_CHECK_PROMPT_MIN_CHARS

from gui_common import COLOR_BG, JPEG_TYPES, run_in_background, show_text_window, when_label

'''
The add / edit window for a photo check: name, schedule, due time, prompt and example photos,
with Claude reviewing the prompt and examples (monitoring_system/Photo_Checks.py).
'''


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
