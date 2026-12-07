import threading
import time
import traceback
from datetime import datetime

import AI_Addition
import Library
import Long_Term_Goals
import Sync
import Sync_Checks
import Treadmill
import Update_Window
import Violations
import Work_Goals
from App_Log import log
from Config import DRIVE_WARNING_REPEAT_SECONDS, SUBGOAL_REMINDER_SECONDS, SYNC_STATUS_SECONDS, VISION_RETRY_SECONDS
from Gui_Launcher import open_gui
from Push_Notifier import notify
from Work_Goals import day_label, hour_label

'''
the tracker's side of v1.6's accountability rules, run from Computer_Tracker.py:
  - poll(now), every poll (3s): picks up `UPDATE_WINDOW.py` requests (Update_Window.handle_request).
  - run(), at start, after midnight and every ACCOUNTABILITY_CHECK_SECONDS, on a background thread (a slow
    network never stalls the tracker loop; a run still going makes the next call a no-op):
      1. announces update windows that ended
      2. judges finished days and deadlines: Work_Goals.judge, Library.judge, Long_Term_Goals.judge (each
         violation goes to Violations.record: phone push + a popup here)
      3. the library photo request / reminder popups (with a "Choose photo" button) and the "set your next
         subgoal" reminder (every SUBGOAL_REMINDER_SECONDS while none is set)
      4. re-asks Claude about library photos it couldn't check yet
      5. sends the friend's report when it's due (Violations.send_due_report)
Two machines (Sync.py): every run also writes this machine's status.json (at most every SYNC_STATUS_SECONDS)
and, that often, looks at the other machine (Sync_Checks.check: "synced late" / "went silent", with popups for
the warnings). Steps 2 and 5 run only on the lead machine, after the startup wait (Sync.can_judge); the popups,
photo retries (each machine its own photos), kill detection and update windows run on every machine.
Popups go through Tracker_UI. A popup key shown once isn't shown again this run (a restart shows a still-open
request again, which is fine).
'''

PHOTO_TYPES = [("Photos", "*.heic *.heif *.jpg *.jpeg *.png *.webp"), ("All files", "*.*")]


def _clock(moment):
    return hour_label(moment.hour, moment.minute)


class Accountability:
    def __init__(self, ui, work_mode):
        self.ui = ui
        self.work = work_mode
        self._running = threading.Lock()
        self._popup_lock = threading.Lock()
        self._violation_texts = []      # violations recorded since the last popup
        self._shown = set()             # popup keys already shown this run
        self._last_subgoal_reminder = None
        self._last_retry = 0.0
        self._last_sync_check = None
        self._judging = None  # whether this machine judged last time (logged when it changes)
        self._last_drive_warning = None
        Violations.set_listener(self._on_violation)

    # ── popups ──

    def _on_violation(self, text):
        with self._popup_lock:
            self._violation_texts.append(text)

    def flush_popups(self):
        """One popup for every violation recorded since the last one (several can come at once)."""
        with self._popup_lock:
            texts, self._violation_texts = self._violation_texts, []
        if texts:
            self.ui.call(self.ui.show_message, "Recorded for your friend's report", "\n\n".join(texts))

    # ── every poll ──

    def poll(self, now):
        try:
            message = Update_Window.handle_request(now, self.work.is_active)
        except Exception:
            log(f"update window request failed:\n{traceback.format_exc()}")
            return
        if message:
            self.ui.call(self.ui.show_message, *message)
            self.flush_popups()

    # ── every minute ──

    def run(self):
        if self._running.acquire(blocking=False):
            threading.Thread(target=self._work, name="accountability", daemon=True).start()

    def _work(self):
        try:
            now = datetime.now()
            Sync.write_status(now)
            for end in Update_Window.take_ended(now):
                self.ui.call(self.ui.show_message, "Update window over",
                             f"The update window ended at {_clock(end)}. From now on the tracker has to keep running.")
            judging = Sync.can_judge(now)
            self._log_judging(judging, now)
            if judging:
                for judge in (Work_Goals.judge, Library.judge, Long_Term_Goals.judge):
                    try:
                        judge(now)
                    except Exception:
                        log(f"WARNING: {judge.__module__}.judge failed:\n{traceback.format_exc()}")
            self.flush_popups()
            self._library_popups(now)
            self._subgoal_reminder(now)
            if time.monotonic() - self._last_retry >= VISION_RETRY_SECONDS / 2:
                self._last_retry = time.monotonic()
                for status, message in Library.retry_pending(now):
                    self.ui.call(self.ui.show_message, "Library photo", message)
                try:
                    for status, message in Treadmill.retry_pending(now):
                        self.ui.call(self.ui.show_message, "Treadmill photo", message)
                except Exception:
                    log(f"WARNING: treadmill photo retry failed:\n{traceback.format_exc()}")
            self._sync_checks(now)
            self._drive_check(now)
            if judging:
                try:  # Claude's addition: ask you on Discord before 9 AM, read your yes/no (AI_Addition.py)
                    AI_Addition.tick(now, lambda: Violations.preview_report(now), Violations.report_sent)
                except Exception:
                    log(f"WARNING: Claude's addition check failed:\n{traceback.format_exc()}")
                Violations.send_due_report(now)
        except Exception:
            log(f"WARNING: accountability check failed:\n{traceback.format_exc()}")
        finally:
            self._running.release()

    # ── two machines ──

    def _log_judging(self, judging, now):
        if judging == self._judging:
            return
        self._judging = judging
        if judging:
            log("sync: this machine judges the rules and sends the friend's report" if Sync.peers() else
                "accountability: judging the rules and sending the friend's report")
        elif not Sync.settled(now):
            log("sync: waiting for the other machine's newest files before judging (startup wait)")
        else:
            log("sync: the PC is running, so it judges the rules and sends the friend's report")

    def _drive_check(self, now):
        """Sync on but Google Drive for desktop not running: nothing syncs (work time is still saved here and goes
        up once Drive is back). A popup + phone push, at most every DRIVE_WARNING_REPEAT_SECONDS. Never the friend.
        (Drive *paused* can't be seen from outside; that gap stays.)"""
        if not Sync.enabled() or not Sync.settled(now) or Sync.drive_running():
            self._last_drive_warning = None
            return
        if (self._last_drive_warning is not None
                and time.monotonic() - self._last_drive_warning < DRIVE_WARNING_REPEAT_SECONDS):
            return
        self._last_drive_warning = time.monotonic()
        text = ("Google Drive for desktop isn't running on this computer, so its activity tracker data (work time, "
                "goals, library photos, violations) isn't syncing with your other computer. Start Google Drive. "
                "Nothing is lost: it syncs once Drive is back.")
        log("sync: Google Drive for desktop isn't running; warned")
        notify(text)
        self.ui.call(self.ui.show_message, "Google Drive isn't running", text)

    def _sync_checks(self, now):
        """Every SYNC_STATUS_SECONDS: is the other machine syncing / checking in?"""
        if not Sync.peers():
            return
        if self._last_sync_check is not None and time.monotonic() - self._last_sync_check < SYNC_STATUS_SECONDS:
            return
        self._last_sync_check = time.monotonic()
        try:
            for text in Sync_Checks.check(now):
                self.ui.call(self.ui.show_message, "Your other computer", text)
        except Exception:
            log(f"WARNING: sync check failed:\n{traceback.format_exc()}")
        self.flush_popups()

    # ── library ──

    def _library_popups(self, now):
        plan = Library.today_plan(now)
        kind = Library.reminder_due(now, plan)
        if kind is None:
            return
        key = f"library-{now.date().isoformat()}-{kind}"
        if key in self._shown:
            return
        self._shown.add(key)
        self._shown.add(f"library-{now.date().isoformat()}-request")  # the reminder replaces the request
        deadline = plan["deadline"]
        if kind == "request":
            text = (f"Today is a library day: send a photo taken at the library today by {_clock(deadline)}. "
                    f"The outside sign with its name, or the shelves inside. Copy it from your phone to this PC "
                    f"first (HEIC is fine). No approved photo by then goes in your friend's report.")
        else:
            minutes = max(1, int((deadline - now).total_seconds() // 60))
            text = (f"Reminder: today's library photo is due at {_clock(deadline)} ({minutes} minutes left). "
                    f"No approved photo by then goes in your friend's report.")
        self.ui.call(self.ui.show_choice, "library", "Library photo", text,
                     [("Choose photo…", self.choose_library_photo), ("Later", None)])

    def choose_library_photo(self):
        """On the Tk thread (a popup button): pick a photo, then check it in the background."""
        self.ui.ask_open_file("Library photo taken today", PHOTO_TYPES, self._submit_library_photo)

    def _submit_library_photo(self, path):
        def work():
            try:
                status, message = Library.submit_photo(path)
            except Exception as e:
                log(f"library photo submit failed:\n{traceback.format_exc()}")
                status, message = "error", f"Something went wrong: {type(e).__name__}: {e}"
            self.ui.call(self.ui.close_choice, "library-checking")
            if status in (Library.REJECTED, "error"):
                self.ui.call(self.ui.show_choice, "library", "Library photo", message,
                             [("Choose another photo…", self.choose_library_photo), ("Close", None)])
            else:
                self.ui.call(self.ui.show_message, "Library photo", message)
        self.ui.call(self.ui.show_choice, "library-checking", "Library photo",
                     "Checking the photo with Claude… (a few seconds)", [("OK", None)])
        threading.Thread(target=work, name="library-photo", daemon=True).start()

    # ── long-term goal ──

    def _subgoal_reminder(self, now):
        goal = Long_Term_Goals.load_goal()
        deadline = Long_Term_Goals.next_subgoal_deadline(goal, Violations.tracking_start())
        if deadline is None:
            return
        if (self._last_subgoal_reminder is not None
                and time.monotonic() - self._last_subgoal_reminder < SUBGOAL_REMINDER_SECONDS):
            return
        self._last_subgoal_reminder = time.monotonic()
        when = f"{_clock(deadline)} {day_label(deadline.date())}"
        if deadline > now:
            text = (f"Set the next subgoal for {Long_Term_Goals.GOAL_LABEL} by {when} (Long-Term Goals screen). "
                    f"If it isn't set by then, it goes in your friend's report.")
        else:
            text = (f"The next subgoal for {Long_Term_Goals.GOAL_LABEL} was due to be set by {when}. Every day "
                    f"without one goes in your friend's report.")
        self.ui.call(self.ui.show_choice, "subgoal", "Next subgoal", text,
                     [("Open Activity Tracker", open_gui), ("Later", None)])
