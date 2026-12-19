import tkinter as tk
from datetime import datetime
from tkinter import filedialog, messagebox, ttk

import Photo_Checks
from Config import LOG_PATH
from Work_Goals import day_label

from gui_common import (COLOR_INFO_BG, COLOR_INFO_FG, JPEG_TYPES, REPORT_ROWS, make_table, parse_iso, run_in_background,
                        show_text_window, when_label)
from photo_check_dialog import CheckDialog

'''
Misc > Photo Checks: every check with its period, sending a photo, and the "i" rules window
(monitoring_system/Photo_Checks.py). Adding / editing a check is photo_check_dialog.py.
'''


def show_photo_result(parent, result, error, what="Photo"):
    """The popup after a photo was sent (Photo_Checks.submit_photo's (status, message), or the error it raised)."""
    if error is not None:
        messagebox.showerror(what, f"Something went wrong: {type(error).__name__}: {error}\n\nDetails are in "
                                   f"{LOG_PATH}", parent=parent)
        return
    status, message = result
    if status == Photo_Checks.APPROVED:
        messagebox.showinfo(f"{what} approved", message, parent=parent)
    elif status == Photo_Checks.PENDING:
        messagebox.showinfo(f"{what} saved", message, parent=parent)
    elif status == Photo_Checks.REJECTED:
        messagebox.showwarning(f"{what} not accepted", message, parent=parent)
    else:
        messagebox.showerror(f"{what} not sent", message, parent=parent)


class PhotoChecksScreen(ttk.Frame):
    """Misc > Photo Checks (v1.8, Photo_Checks.py): every check with its current period and buttons to send a photo,
    edit or delete it; "Add check…"; the light blue "i" button with all the rules; the recent photos and Claude's
    answers. Check names are shown here at runtime only."""

    INTRO = ("Things you have to prove on a schedule with a photo Claude checks. A period that ends without enough "
             "approved photos goes in your friend's 9 AM report (by the check's number, or its name if you tick "
             "\"Show name in report\"). Click \"i\" for all the rules.")

    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        header = ttk.Frame(self)
        header.pack(fill="x", padx=16, pady=(12, 6))
        ttk.Label(header, text="Photo Checks", style="Heading.TLabel").pack(side="left")
        tk.Button(header, text="i", width=3, bg=COLOR_INFO_BG, fg=COLOR_INFO_FG, activebackground=COLOR_INFO_BG,
                  relief="flat", cursor="hand2", font=("Georgia", 12, "bold italic"),
                  command=self._show_rules).pack(side="right")
        ttk.Label(self, text=self.INTRO, style="Muted.TLabel", wraplength=1100, justify="left").pack(
            anchor="w", padx=16, pady=(0, 8))
        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=16, pady=(0, 6))
        ttk.Button(bar, text="Add check…", command=self._add).pack(side="left")
        self.message = ttk.Label(bar, style="Muted.TLabel", wraplength=900, justify="left")
        self.message.pack(side="left", padx=(16, 0))
        self.rows = ttk.Frame(self)
        self.rows.pack(fill="x", padx=16, pady=(4, 10))
        ttk.Label(self, text="Recent photos", style="CategoryTime.TLabel").pack(anchor="w", padx=16, pady=(6, 4))
        table, self.tree = make_table(self, [("sent", "Sent", 150, "w", False), ("check", "Check", 230, "w", False),
                                             ("taken", "Taken", 150, "w", False),
                                             ("result", "Result", 150, "w", False),
                                             ("reason", "Claude's answer", 520, "w", True)])
        table.pack(fill="both", expand=True, padx=16, pady=(0, 16))

    def _show_message(self, text, error=False):
        self.message.configure(text=text, style="Error.TLabel" if error else "Muted.TLabel")

    def _show_rules(self):
        show_text_window(self, "Photo check rules", Photo_Checks.rules_text(), formatted=True)

    def refresh(self, keep_message=False):
        now = datetime.now()
        today = now.date()
        if not keep_message:
            self._show_message("")
        for child in self.rows.winfo_children():
            child.destroy()
        self.reveal_vars = []  # keeps the checkboxes' variables alive
        checks = Photo_Checks.load_checks()
        subs = Photo_Checks.submissions()
        if not checks:
            ttk.Label(self.rows, text="No photo checks yet. \"Add check…\" makes one.", style="Muted.TLabel").grid(
                row=0, column=0, sticky="w")
        else:
            for col, title in enumerate(("#", "Check", "Schedule", "Status", "This period", "Report")):
                ttk.Label(self.rows, text=title, style="CategoryTime.TLabel").grid(
                    row=0, column=col, sticky="w", padx=(0, 18), pady=(0, 4))
        for row, check in enumerate(checks, start=1):
            st = Photo_Checks.status(check, now, subs)
            if Photo_Checks.in_beta(check, now):
                state, state_style = f"Beta until {when_label(check['beta_until'], today)}", "Warning.TLabel"
            else:
                allowed_at = Photo_Checks.deletable_from(check)
                state = "Active" + (f" (can be deleted from {day_label(allowed_at.date())})"
                                    if allowed_at > now else "")
                state_style = "TLabel"
            if Photo_Checks.in_free_edit(check, now):
                state += f"; free to edit until {when_label(Photo_Checks.free_edit_until(check), today)}"
            need = Photo_Checks.describe_need(check, st, now)
            if st["done"]:
                period_style = "Good.TLabel"
            elif not st["needed"]:
                period_style = "Muted.TLabel"
            elif st["alarm"] and now < st["alarm"][0]:
                period_style = "TLabel"  # its photo can't be taken yet
            elif not st["possible"] or (st["act_by"] - now).total_seconds() <= 6 * 3600:
                period_style = "Error.TLabel"
            elif (st["act_by"] - now).total_seconds() <= 24 * 3600:
                period_style = "Warning.TLabel"
            else:
                period_style = "TLabel"
            got = f"{len(st['approved'])} of {st['required']} approved"
            values = (check["label"], check["name"], f"{Photo_Checks.describe_schedule(check['schedule'])}, due "
                                                     f"{Photo_Checks.describe_due(check, now)}")
            for col, text in enumerate(values):
                ttk.Label(self.rows, text=text, wraplength=(0, 220, 230)[col], justify="left").grid(
                    row=row, column=col, sticky="w", padx=(0, 18), pady=3)
            ttk.Label(self.rows, text=state, style=state_style, wraplength=170, justify="left").grid(
                row=row, column=3, sticky="w", padx=(0, 18))
            ttk.Label(self.rows, text=f"{got}: {need}", style=period_style, wraplength=360, justify="left").grid(
                row=row, column=4, sticky="w", padx=(0, 18))
            reveal = tk.BooleanVar(value=check["reveal_name"])
            self.reveal_vars.append(reveal)
            ttk.Checkbutton(self.rows, text="Show name in report", variable=reveal,
                            command=lambda c=check, v=reveal: self._toggle_reveal(c, v)).grid(
                row=row, column=5, sticky="w", padx=(0, 18))
            buttons = ttk.Frame(self.rows)
            buttons.grid(row=row, column=6, sticky="e")
            send = ttk.Button(buttons, text="Send photo…", command=lambda c=check: self._send(c))
            send.pack(side="left")
            if st["done"]:
                send.configure(state="disabled")
            ttk.Button(buttons, text="Edit…", command=lambda c=check: self._edit(c)).pack(side="left", padx=(6, 0))
            # never greyed out: when it can't be deleted yet, clicking says why
            ttk.Button(buttons, text="Delete…", command=lambda c=check: self._delete(c)).pack(side="left", padx=(6, 0))
        self.rows.columnconfigure(4, weight=1)

        names = {c["id"]: f"{c['label']} {c['name']}" for c in Photo_Checks.load_checks(include_deleted=True)}
        self.tree.delete(*self.tree.get_children())
        for s in reversed(subs[-REPORT_ROWS:]):
            sent, taken = parse_iso(s.get("submitted_at")), parse_iso(s.get("taken_at"))
            result = s.get("status")
            if result == Photo_Checks.APPROVED:
                text, tag = f"Approved ({s.get('confidence')}%)", ("good",)
            elif result == Photo_Checks.PENDING:
                text, tag = "Waiting for Claude", ("muted",)
            else:
                text, tag = (f"Not accepted ({s.get('confidence')}%)" if s.get("confidence") is not None
                             else "Not accepted"), ("bad",)
            self.tree.insert("", "end", values=(
                when_label(sent, today) if sent else "", names.get(s.get("check"), "(deleted check)"),
                when_label(taken, today) if taken else "", text, s.get("reason", "")), tags=tag)

    def _send(self, check):
        path = filedialog.askopenfilename(parent=self, title=f"Photo for {check['name']}", filetypes=JPEG_TYPES)
        if not path:
            return
        self._show_message(f"Checking the photo for {check['name']} with Claude… (a few seconds)")
        run_in_background(self, lambda: Photo_Checks.submit_photo(check["id"], path), self._sent)

    def _sent(self, result, error):
        self.refresh()
        show_photo_result(self, result, error)

    def _toggle_reveal(self, check, var):
        reveal = bool(var.get())
        try:
            Photo_Checks.set_reveal_name(check["id"], reveal)
        except (ValueError, OSError) as e:
            messagebox.showerror("Photo check", str(e), parent=self)
            self.refresh()
            return
        self._show_message(f"Your friend's report now calls photo check {check['label']} "
                           + (f"\"{check['name']}\"." if reveal else "by its number and not by its name."))
        self.refresh(keep_message=True)

    def _add(self):
        CheckDialog(self)

    def _edit(self, check):
        CheckDialog(self, check)

    def _delete(self, check):
        now = datetime.now()
        allowed, reason = Photo_Checks.can_delete(check, now)
        if not allowed:
            messagebox.showerror("Delete photo check", reason, parent=self)
            return
        if not messagebox.askyesno(
                "Delete photo check",
                f"Delete photo check {check['label']} ({check['name']})?\n\nDeleting a check goes in your friend's "
                f"report{' (even in beta)' if Photo_Checks.in_beta(check, now) else ''}. Its name is remembered: "
                f"making a check with this name again goes in the report too.", icon="warning", parent=self):
            return
        try:
            Photo_Checks.delete_check(check["id"], now)
        except ValueError as e:
            messagebox.showerror("Delete photo check", str(e), parent=self)
            return
        self._show_message(f"Photo check {check['label']} was deleted.")
        self.refresh(keep_message=True)
