import threading
import time
import traceback
from datetime import datetime, time as dtime, timedelta

import AI_Addition
import Alarm
import Discord_Inbox
import Discord_Notifier
import Long_Term_Goals
import Oura_Data
import Photo_Checks
import Photos
import Report_Wake
import Sleep
import Sync
import Sync_Checks
import Update_Window
import Violations
import Work_Goals
from App_Log import log
from Config import (DIGEST_HOUR, DRIVE_UP_BEFORE_REPORT_SECONDS, DRIVE_WARNING_REPEAT_SECONDS,
                    REPORT_PROBLEM_WARNING_MINUTES_BEFORE, REPORT_SYNC_SECONDS,
                    SUBGOAL_REMINDER_SECONDS, SYNC_STATUS_SECONDS, VISION_RETRY_SECONDS)
from Gui_Launcher import open_gui
from Push_Notifier import notify
from Work_Goals import day_label, hour_label

'''
the tracker's side of v1.6's accountability rules, run from Computer_Tracker.py:
  - poll(now), every poll (3s): picks up `UPDATE_WINDOW.py` requests (Update_Window.handle_request).
  - run(), at start, after midnight and every ACCOUNTABILITY_CHECK_SECONDS, on a background thread (a slow
    network never stalls the tracker loop; a run still going makes the next call a no-op):
      1. announces update windows that ended
      (then the wake-up alarm, Alarm.py: reads your Discord messages and reminds you of / asks for tomorrow's alarm, before judging)
      (and the Oura ring's newest data, Oura_Data.tick, the PC only: it's judged right after)
      2. judges finished days and deadlines: Work_Goals.judge, Photo_Checks.judge, Long_Term_Goals.judge, Sleep.judge (each
         violation goes to Violations.record: phone push + a popup here); a missed photo check period in beta
         is only a popup
      3. photo check reminders (Photo_Checks.reminders: a popup with "Choose photo…" at every
         PHOTO_CHECK_REMINDER_HOURS mark before the next photo is due, pushed to the phone too by the judging
         machine) and the "set your next subgoal" reminder (every SUBGOAL_REMINDER_SECONDS while none is set)
      4. re-asks Claude about photos it couldn't check yet (this machine's), and once an hour deletes example
         photos no check uses anymore (Photo_Checks.cleanup)
      5. sends the friend's report when it's due (Violations.send_due_report); shortly before, warns you (popup +
         phone push) if it can't be sent because the friend's Discord id or the bot token is missing. With sync on
         it waits until Google Drive has been running for a minute (Sync.drive_ready), and a popup stays up while
         it's sent and a minute after (_send_report), so the other machine doesn't send it again
      6. keeps the PC awake around the report time until the report is done (Report_Wake.tick, also at the start
         of every run: a PC that woke itself up for the report goes back to sleep after ~2 minutes otherwise)
Two machines (Sync.py): every run also writes this machine's status.json (at most every SYNC_STATUS_SECONDS)
and, that often, looks at the other machine (Sync_Checks.check: "synced late" / "went silent", with popups for
the warnings). Steps 2 and 5 run only on the lead machine, after the startup wait (Sync.can_judge); the popups,
photo retries (each machine its own photos), kill detection and update windows run on every machine.
Popups go through Tracker_UI. A popup key shown once isn't shown again this run (a restart shows a still-open
request again, which is fine).
'''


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
        self._waiting_for_drive = False  # whether the report is held back for Google Drive (logged once)
        self._last_cleanup = None
        self.alarm = Alarm.AlarmBot()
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

    def on_resume(self, now):
        """The PC was asleep until now (Computer_Tracker.py): if it woke up for the wake-up alarm, keep it awake."""
        try:
            self.alarm.on_resume(now)
        except Exception:
            log(f"WARNING: wake-up alarm after a wake failed:\n{traceback.format_exc()}")

    def run(self):
        if self._running.acquire(blocking=False):
            threading.Thread(target=self._work, name="accountability", daemon=True).start()

    def _work(self):
        try:
            now = datetime.now()
            self._report_wake(now, judged=False)  # first: a PC that just woke up on its own sleeps again in ~2 min
            Sync.write_status(now)
            for end in Update_Window.take_ended(now):
                self.ui.call(self.ui.show_message, "Update window over",
                             f"The update window ended at {_clock(end)}. From now on the tracker has to keep running.")
            try:  # your Discord messages (the morning's photo) before anything is judged
                self.alarm.tick(now)
            except Exception:
                log(f"WARNING: wake-up alarm check failed:\n{traceback.format_exc()}")
            try:  # last night's sleep too
                Oura_Data.tick(now)
            except Exception:
                log(f"WARNING: the Oura import failed:\n{traceback.format_exc()}")
            judging = Sync.can_judge(now)
            self._log_judging(judging, now)
            beta_misses = []
            if judging:
                for judge in (Work_Goals.judge, Photo_Checks.judge, Alarm.judge, Long_Term_Goals.judge, Sleep.judge):
                    try:
                        found = judge(now)
                        if judge is Photo_Checks.judge:
                            beta_misses = found or []
                    except Exception:
                        log(f"WARNING: {judge.__module__}.judge failed:\n{traceback.format_exc()}")
                try:  # the bot asks you to sync the ring if last night isn't there
                    Sleep.remind(now)
                except Exception:
                    log(f"WARNING: the sleep data reminder failed:\n{traceback.format_exc()}")
            self.flush_popups()
            self._beta_miss_popups(now, beta_misses)
            try:
                self._photo_check_popups(now, judging)
            except Exception:
                log(f"WARNING: photo check reminders failed:\n{traceback.format_exc()}")
            self._subgoal_reminder(now)
            if time.monotonic() - self._last_retry >= VISION_RETRY_SECONDS / 2:
                self._last_retry = time.monotonic()
                try:
                    for status, message in Photo_Checks.retry_pending(now, tell_discord=Discord_Inbox.say):
                        self.ui.call(self.ui.show_message, "Photo check", message)
                except Exception:
                    log(f"WARNING: photo check retry failed:\n{traceback.format_exc()}")
            if self._last_cleanup is None or time.monotonic() - self._last_cleanup >= 3600:
                self._last_cleanup = time.monotonic()
                try:
                    Photo_Checks.cleanup(now)
                except Exception:
                    log(f"WARNING: photo check cleanup failed:\n{traceback.format_exc()}")
            self._sync_checks(now)
            self._drive_check(now)
            drive_ready = Sync.drive_ready(now)  # every run: it counts how long Drive has been up
            if judging:
                self._report_problem_check(now)
                try:  # Claude's addition: ask you on Discord before 9 AM, read your yes/no (AI_Addition.py)
                    AI_Addition.tick(now, lambda: Violations.preview_report(now), Violations.report_sent)
                except Exception:
                    log(f"WARNING: Claude's addition check failed:\n{traceback.format_exc()}")
                self._send_report(now, drive_ready)
            self._report_wake(now, judged=judging)
            self.alarm.back_to_sleep(datetime.now())  # last: the PC may be asleep after this line
        except Exception:
            log(f"WARNING: accountability check failed:\n{traceback.format_exc()}")
        finally:
            self._running.release()

    def _send_report(self, now, drive_ready):
        if not drive_ready:
            if not self._waiting_for_drive:
                self._waiting_for_drive = True
                log(f"the friend's report isn't sent before Google Drive has been running for "
                    f"{DRIVE_UP_BEFORE_REPORT_SECONDS} seconds")
            return
        self._waiting_for_drive = False
        popup = self._report_progress if Sync.enabled() else None  # sync off: no other machine to send it again
        try:
            Violations.send_due_report(now, on_progress=popup)
        except Exception:
            self.ui.call(self.ui.close_report_sending)  # it can't be closed by hand
            raise

    def _report_progress(self, stage):
        if stage == Violations.SENDING:
            self.ui.call(self.ui.show_report_sending)
        elif stage == Violations.SENT_OUT:
            self.ui.call(self.ui.report_sent, REPORT_SYNC_SECONDS)
        else:
            self.ui.call(self.ui.close_report_sending)

    def _report_wake(self, now, judged):
        try:  # keep the PC awake (it may have woken itself up) until the friend's report is done (Report_Wake.py)
            Report_Wake.tick(now, judged)
        except Exception:
            log(f"WARNING: keep-awake check failed:\n{traceback.format_exc()}")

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
                "goals, photo checks, violations) isn't syncing with your other computer. Start Google Drive. "
                "Nothing is lost: it syncs once Drive is back. Your friend's report isn't sent from here until then either.")
        log("sync: Google Drive for desktop isn't running; warned")
        notify(text)
        self.ui.call(self.ui.show_message, "Google Drive isn't running", text)

    def _report_problem_check(self, now):
        """From REPORT_PROBLEM_WARNING_MINUTES_BEFORE the report on: if there's one to send but the Discord info file
        has no friend id (or token), say so while there's still time to fix it. Once a day."""
        report_at = datetime.combine(now.date(), dtime(DIGEST_HOUR))
        key = f"report-problem-{now.date()}"
        if (key in self._shown
                or not report_at - timedelta(minutes=REPORT_PROBLEM_WARNING_MINUTES_BEFORE) <= now < report_at):
            return
        try:
            problem = Discord_Notifier.friend_problem()
            if not problem or Violations.preview_report(now) is None:
                return
        except Exception:
            log(f"WARNING: checking whether the report can be sent failed:\n{traceback.format_exc()}")
            return
        self._shown.add(key)
        text = (f"Your friend's {hour_label(DIGEST_HOUR)} report can't be sent: {problem}. Put it in before then. "
                f"Until it's there, the report waits and keeps being retried.")
        log(f"WARNING: the friend's report can't be sent: {problem}; warned")
        notify(text, 1)
        self.ui.call(self.ui.show_message, "Your friend's report can't be sent", text)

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

    # ── photo checks ──

    def _photo_check_popups(self, now, judging):
        """A reminder popup (and, from the judging machine, a phone push without the check's name) each time a
        check's period reaches a PHOTO_CHECK_REMINDER_HOURS mark before its next photo is due (2 hours before, and the
        day before when there's more than a day to take it); one popup when a period can't be met anymore."""
        for check, st, level in Photo_Checks.reminders(now):
            key = f"photo-check-{check['id']}-{st['first']}-{st['needed']}-{level}"
            if key in self._shown:
                continue
            self._shown.add(key)
            outcome = (Photo_Checks.free_miss_reason(st["alarm"]) if st["beta"] else
                       "Missing it goes in your friend's report.")
            label = f"photo check {check['label']}"
            if level is None:
                text = (f"{check['name']} ({label}) {Photo_Checks.describe_need(check, st, now)}. The period ends "
                        f"{Photo_Checks.when_text(st['deadline'], now.date())}. {outcome}")
                push = f"Photo check {check['label']} can't be met this period anymore."
            else:
                left = st["act_by"] - now
                minutes = max(1, int(left.total_seconds() // 60))
                left_text = f"{minutes // 60}h {minutes % 60:02d}m" if minutes >= 60 else f"{minutes} minutes"
                text = (f"{check['name']} ({label}) {Photo_Checks.describe_need(check, st, now)} "
                        f"({left_text} left). {outcome}")
                push = (f"Photo check {check['label']}: {st['needed']} more photo{'s' if st['needed'] != 1 else ''} "
                        f"needed, the next one within {left_text}.")
            if judging and not st["beta"]:
                notify(push)
            self.ui.call(self.ui.show_choice, f"photo-check-{check['id']}", "Photo check", text,
                         [("Choose photo…", lambda cid=check["id"], name=check["name"]: self.choose_check_photo(cid, name)),
                          ("Later", None)])

    def _beta_miss_popups(self, now, misses):
        for check, first, last in misses:
            if (now - Photo_Checks.deadline(check, first, last)).total_seconds() > 86400:
                continue  # old news (a restart judges everything again)
            key = f"photo-check-beta-miss-{check['id']}-{first}"
            if key in self._shown:
                continue
            self._shown.add(key)
            alarm = Photo_Checks.alarm_window(check, first, last) is not None
            self.ui.call(self.ui.show_message, "Wake-up alarm missed" if alarm else "Photo check missed (beta)",
                         f"{check['name']} (photo check {check['label']}) wasn't done for "
                         f"{Photo_Checks.period_label(first, last)}. {Photo_Checks.free_miss_reason(alarm)} "
                         f"{'From then on it will be.' if alarm else 'After beta it will.'}")

    def choose_check_photo(self, check_id, name):
        """On the Tk thread (a popup button): pick a photo, then check it in the background."""
        self.ui.ask_open_file(f"Photo for {name}", Photos.JPEG_FILE_TYPES,
                              lambda path: self._submit_check_photo(check_id, name, path))

    def _submit_check_photo(self, check_id, name, path):
        key = f"photo-check-{check_id}"

        def work():
            try:
                status, message = Photo_Checks.submit_photo(check_id, path)
            except Exception as e:
                log(f"photo check submit failed:\n{traceback.format_exc()}")
                status, message = "error", f"Something went wrong: {type(e).__name__}: {e}"
            self.ui.call(self.ui.close_choice, f"{key}-checking")
            if status in (Photo_Checks.REJECTED, "error"):
                self.ui.call(self.ui.show_choice, key, "Photo check", message,
                             [("Choose another photo…", lambda: self.choose_check_photo(check_id, name)),
                              ("Close", None)])
            else:
                self.ui.call(self.ui.show_message, "Photo check", message)
        self.ui.call(self.ui.show_choice, f"{key}-checking", "Photo check",
                     "Checking the photo with Claude… (a few seconds)", [("OK", None)])
        threading.Thread(target=work, name="photo-check", daemon=True).start()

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
