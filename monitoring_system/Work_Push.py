import math
import os
import threading
import time
from datetime import datetime, time as dtime, timedelta

import Event_Log
import Sync
import Work_Goals
from App_Log import log
from Config import (
    DATA_DIR,
    MORNING_FROM_HOUR,
    WORK_PUSH_AFTER_MINUTES,
    WORK_PUSH_EVERY_MINUTES,
    WORK_PUSH_REPEAT_SECONDS,
    WORK_PUSH_SESSION_MINUTES,
    WORK_PUSH_SKIP_LOGIN_MINUTES,
    WORK_PUSH_STUCK_AFTER_MINUTES,
)
from Free_Time import clock, cutoff
from Gui_Launcher import open_gui
from Json_Files import locked, read_json, write_json
from Tracker import is_locked, seconds_since_last_input
from Work_Mode import session_seconds_since

'''
pushing you to enter work mode in the morning (v1.8 step j). Not a violation: nothing here is reported.

The clock starts at the day's first login: the first time Windows is unlocked or signed in to from
MORNING_FROM_HOUR (4 AM, so being up past midnight doesn't count) on either machine; the earlier one wins. From then:
  WORK_PUSH_AFTER_MINUTES (60)         a popup every WORK_PUSH_EVERY_MINUTES (10) counting down to the next line
  WORK_PUSH_STUCK_AFTER_MINUTES (120)  a window in the corner of the screen that can't be closed or minimized; it's
                                       put back on top (or made again) every WORK_PUSH_REPEAT_SECONDS
until one work mode session has WORK_PUSH_SESSION_MINUTES (30) counted minutes. Pauses aren't counted time, and
sessions aren't added together: quitting early starts the 30 minutes over. While work mode is on (paused too: it has
its own window) nothing is shown. Until it's done, the "End work mode?" window says how much is left (stop_note).

Nothing at all from the day's freedom cutoff (Free_Time.cutoff) on, on a day whose first login is within
WORK_PUSH_SKIP_LOGIN_MINUTES of it, or on a free pass day. So never on a Saturday, whose cutoff is 5 AM.

The times come from the clock, so a PC that slept through the popups goes straight to the corner window.

The first login: noticed by the tracker's loop (unlocked + someone touched the keyboard or mouse), then looked up in
Windows' event log, which also has it when the tracker started later than the login. Each machine writes its own to
first_logins.json ({"<day>": "<iso time>"}, the last LOGIN_DAYS_KEPT days) in its sync folder, or data/ with sync off.

The 30 minutes are read from the work mode time log, every machine's. A stretch is only written there when it ends,
so the moment a running session reaches 30 minutes it's written out (WorkMode.checkpoint): the other machine then
stops too, and a restart doesn't forget it.
'''

LOCAL_LOGINS_PATH = os.path.join(DATA_DIR, "work_mode", "first_logins.json")
LOGINS_PATH = Sync.own_path(Sync.FIRST_LOGINS, LOCAL_LOGINS_PATH)
LOGIN_DAYS_KEPT = 30
TOUCHED_WITHIN_SECONDS = 30  # input this recent = someone is at the computer (it can also be unlocked all night)
REFRESH_SECONDS = 15  # how often the synced files (logins, free passes, the time log) are looked at
SESSION_SECONDS = WORK_PUSH_SESSION_MINUTES * 60
POPUP_KEY = "work-push"
TITLE = "Time for work mode"


def morning_start(day):
    return datetime.combine(day, dtime(MORNING_FROM_HOUR))


def _login_in(data, day):
    """The login on `day` in one machine's file, or None (missing or not a time that can be right)."""
    try:
        login = datetime.fromisoformat(data.get(day.isoformat()) or "")
        return login if morning_start(day) <= login < morning_start(day) + timedelta(days=1) else None
    except (AttributeError, TypeError, ValueError):
        return None


def first_login(day):
    """The first login on `day` on any machine, or None."""
    logins = [_login_in(data, day) for _, data in Sync.read_all(Sync.FIRST_LOGINS, LOCAL_LOGINS_PATH, {})]
    return min((login for login in logins if login is not None), default=None)


def record_login(login):
    with locked(LOGINS_PATH):
        data = read_json(LOGINS_PATH, {})
        oldest = (login.date() - timedelta(days=LOGIN_DAYS_KEPT)).isoformat()
        data = {day: value for day, value in data.items() if day >= oldest}
        data[login.date().isoformat()] = login.isoformat(timespec="seconds")
        write_json(LOGINS_PATH, data)


def login_from_log(now):
    """This machine's first unlock or sign-in this morning according to Windows' event log, or None."""
    try:
        epoch = Event_Log.first_unlock(morning_start(now.date()).timestamp(), now.timestamp())
    except Event_Log.EventLogError as e:
        log(f"WARNING: work push: couldn't look up the first login: {e}")
        return None
    return datetime.fromtimestamp(epoch) if epoch is not None else None


def _minutes(seconds):
    n = max(1, math.ceil(seconds / 60))
    return f"{n} minute{'s' if n != 1 else ''}"


class WorkPush:
    """tick(now) every poll from the tracker loop; stop_note() from whichever thread opens the friction window."""

    def __init__(self, ui, work, locked_fn=is_locked, idle_fn=seconds_since_last_input, login_fn=login_from_log,
                 open_gui_fn=open_gui):
        self.ui = ui
        self.work = work
        self._is_locked, self._idle, self._login_from_log = locked_fn, idle_fn, login_fn
        self._open_gui = open_gui_fn
        self._lock = threading.RLock()
        self._last_error = None
        self._popup_open = False
        self._window_shown_at = None  # when the corner window was last put on top; None = not up
        self._new_day(None)

    def _new_day(self, day):
        self._day = day
        self._own_login = None  # this machine's
        self._login = None      # any machine's
        self._free_pass = False
        self._done = False      # one session reached SESSION_SECONDS
        self._best = 0.0        # the longest session so far
        self._refreshed_at = None
        self._was_active = False
        self._slot = None       # the last popup shown (0 = the first one)

    # ── what's known about this morning ──

    @staticmethod
    def _is_morning(now):
        return morning_start(now.date()) <= now < cutoff(now.date())

    def _notice_login(self, now):
        if self._own_login is not None or self._is_locked() or self._idle() > TOUCHED_WITHIN_SECONDS:
            return
        self._own_login = _login_in(read_json(LOGINS_PATH, {}), now.date())
        if self._own_login is not None:
            return
        self._own_login = self._login_from_log(now) or now
        self._refreshed_at = None
        log(f"work push: first login on this machine today at {clock(self._own_login)}")
        try:
            record_login(self._own_login)
        except OSError as e:
            log(f"WARNING: couldn't save today's first login ({type(e).__name__})")

    def _refresh(self, now):
        self._refreshed_at = now
        if self._done:
            return
        self._login = min((t for t in (first_login(now.date()), self._own_login) if t is not None), default=None)
        self._free_pass = now.date() in Work_Goals.free_pass_days()
        live = self.work.live_stretch(now)
        sessions = session_seconds_since(morning_start(now.date()), live)
        self._best = max(sessions.values(), default=0.0)
        if self._best >= SESSION_SECONDS - 1:  # the log rounds each stretch
            self._done = True
            log(f"work push: {WORK_PUSH_SESSION_MINUTES} minutes of work mode in one session done for today")
            if live is not None:
                self.work.checkpoint(now)

    def _applies(self, now):
        return (self._login is not None and not self._done and not self._free_pass and self._is_morning(now)
                and cutoff(now.date()) - self._login > timedelta(minutes=WORK_PUSH_SKIP_LOGIN_MINUTES))

    # ── every poll ──

    def tick(self, now):
        try:
            with self._lock:
                self._tick(now)
        except Exception as e:  # a bug here must never stop the tracker loop
            if self._last_error is None or time.monotonic() - self._last_error >= 600:
                self._last_error = time.monotonic()
                log(f"WARNING: work push check failed: {type(e).__name__}: {e}")

    def _tick(self, now):
        if now.date() != self._day:
            self._new_day(now.date())
        if not self._is_morning(now):
            self._hide()
            return
        self._notice_login(now)
        active = self.work.is_active()
        if (active != self._was_active or self._refreshed_at is None
                or not 0 <= (now - self._refreshed_at).total_seconds() < REFRESH_SECONDS):
            self._was_active = active
            self._refresh(now)
        if active or not self._applies(now):
            self._hide()
            return
        waited = (now - self._login).total_seconds() / 60
        if waited < WORK_PUSH_AFTER_MINUTES or self._is_locked():
            return
        if waited >= WORK_PUSH_STUCK_AFTER_MINUTES:
            self._show_window(now)
        else:
            self._show_popup(now, int((waited - WORK_PUSH_AFTER_MINUTES) // WORK_PUSH_EVERY_MINUTES))

    def _so_far(self):
        text = (f"You logged in at {clock(self._login)} and haven't done {WORK_PUSH_SESSION_MINUTES} minutes of work "
                f"mode yet.")
        if self._best >= 60:
            text += (f" Your longest session today is {int(self._best // 60)} min; it has to be "
                     f"{WORK_PUSH_SESSION_MINUTES} in one session.")
        return text

    def _show_popup(self, now, slot):
        if slot == self._slot:
            return
        self._slot = slot
        stuck_at = self._login + timedelta(minutes=WORK_PUSH_STUCK_AFTER_MINUTES)
        if stuck_at < cutoff(now.date()):
            then = (f"Enter work mode in the next {_minutes((stuck_at - now).total_seconds())}. At {clock(stuck_at)} "
                    f"this moves to the corner of your screen and stays there until you do.")
        else:
            then = f"Enter work mode now. This comes back every {WORK_PUSH_EVERY_MINUTES} minutes."
        log(f"work push: popup {slot + 1} shown")
        self._popup_open = True
        self.ui.call(self.ui.show_choice, POPUP_KEY, TITLE, f"{self._so_far()}\n\n{then}",
                     [("Open the app", self._open_gui), ("Not now", None)])

    def _show_window(self, now):
        if self._window_shown_at is not None:
            if 0 <= (now - self._window_shown_at).total_seconds() < WORK_PUSH_REPEAT_SECONDS:
                return
        else:
            log("work push: the corner window is up")
            self._close_popup()
        self._window_shown_at = now
        self.ui.call(self.ui.show_work_push, TITLE,
                     f"{self._so_far()}\n\nThis stays here until you enter work mode. Quit before "
                     f"{WORK_PUSH_SESSION_MINUTES} minutes and it comes back.", self._open_gui)

    def _close_popup(self):
        if self._popup_open:
            self._popup_open = False
            self.ui.call(self.ui.close_choice, POPUP_KEY)

    def _hide(self):
        self._close_popup()
        if self._window_shown_at is not None:
            self._window_shown_at = None
            self.ui.call(self.ui.close_work_push)

    # ── the friction window ──

    def stop_note(self, now=None):
        """What the "End work mode?" window adds while this morning's session isn't done, or None."""
        now = now or datetime.now()
        with self._lock:
            if now.date() != self._day:
                return None
            self._refresh(now)
            session = self.work.current_session()
            if session is None or not self._applies(now):
                return None
            counted = session_seconds_since(morning_start(now.date()), self.work.live_stretch(now))
            left = SESSION_SECONDS - counted.get((Sync.DEVICE, session), 0.0)
            starts = self._login + timedelta(minutes=WORK_PUSH_AFTER_MINUTES)
            when = f"start at {clock(starts)}" if now < starts else "come right back"
            return (f"This session needs {_minutes(left)} more to count as this morning's "
                    f"{WORK_PUSH_SESSION_MINUTES} minutes of work mode. If you end it now, the "
                    f"{WORK_PUSH_SESSION_MINUTES} minutes start over and the reminders {when}.")
