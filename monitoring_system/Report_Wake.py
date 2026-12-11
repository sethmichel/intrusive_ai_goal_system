import ctypes
import threading
from datetime import datetime, time as dtime, timedelta

import Sync
import Violations
from App_Log import log
from Config import DIGEST_HOUR, REPORT_STAY_AWAKE_MAX_MINUTES, REPORT_WAKE_MINUTES_BEFORE

'''
v1.8: keeps the PC awake for the friend's report.

The PC sleeps at night. A scheduled task (`computer_app/install_startup.ps1 -WakeForReport`, "Wake the computer
to run this task") wakes it at DIGEST_HOUR:00 minus REPORT_WAKE_MINUTES_BEFORE (8:47). It stays at the sign-in
screen, but the tracker is still running in your session if it was running when the PC went to sleep (after
an overnight restart it isn't, and then nothing happens until you sign in).

Windows puts a PC that woke up on its own back to sleep after about 2 minutes without keyboard or mouse input,
so the tracker asks it to stay awake (SetThreadExecutionState with ES_SYSTEM_REQUIRED; the screen stays off)
from shortly before the wake time until the report is done, then lets go and Windows sleeps again. "Done" =
the machine that sends the report (Sync.can_judge) has judged and tried to send after DIGEST_HOUR:00, and
today's report went out or there was nothing to send. It gives up REPORT_STAY_AWAKE_MAX_MINUTES after
DIGEST_HOUR:00 even if Discord keeps failing (the report is retried whenever the PC is awake anyway). Only the
lead machine holds itself awake (Sync.is_lead); on any other machine, or outside that window, this does nothing.

Accountability.py calls tick() at the start of every run (to hold as early as possible after a wake) and again
after the report check. The tracker loop starts a run right after it notices a wake, well within Windows'
2 minutes.
'''

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
EARLY_MINUTES = 5  # holding starts this long before the wake time (the task can fire a little early or late)

_kernel32 = ctypes.windll.kernel32
_kernel32.SetThreadExecutionState.restype = ctypes.c_uint32
_kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint32]


def report_time(now):
    return datetime.combine(now.date(), dtime(DIGEST_HOUR))


def window(now):
    """(from, to) of today's stay-awake window."""
    at = report_time(now)
    return (at - timedelta(minutes=REPORT_WAKE_MINUTES_BEFORE + EARLY_MINUTES),
            at + timedelta(minutes=REPORT_STAY_AWAKE_MAX_MINUTES))


def report_done(now):
    """Today's report went out, or nothing is waiting that's due (call after the report check ran)."""
    if Violations.report_sent(Violations.slot_for(now).isoformat()):
        return True
    return not any(v["due"] is None or v["due"] <= now for v in Violations.waiting())


class _Holder:
    """Owns the execution state on one thread of its own: SetThreadExecutionState belongs to the thread that
    calls it, and the hold ends when that thread does (here: when the tracker exits)."""

    def __init__(self):
        self._cond = threading.Condition()
        self._want = False
        self._thread = None

    def set(self, want):
        with self._cond:
            if want == self._want:
                return False
            self._want = want
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="stay-awake", daemon=True)
                self._thread.start()
            self._cond.notify()
            return True

    def _run(self):
        applied = False
        while True:
            with self._cond:
                while self._want == applied:
                    self._cond.wait()
                want = self._want
            if not _kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if want else 0)):
                log("WARNING: Windows refused the keep-awake request (SetThreadExecutionState)")
            applied = want


_holder = _Holder()
_lock = threading.Lock()
_done_on = None  # the date today's report was done (no holding again that day)


def holding():
    return _holder._want


def tick(now=None, judged=False, set_state=None):
    """Hold the PC awake or let it sleep (see the top of this file). judged: this run judged and checked the
    report (Sync.can_judge was true). set_state replaces the real keep-awake call (tests): fn(bool) -> changed."""
    global _done_on
    now = now or datetime.now()
    set_state = set_state or _holder.set
    with _lock:
        start, end = window(now)
        if not start <= now < end:
            want, why = False, "the report window is over" if now >= end else ""
        elif _done_on == now.date():
            want, why = False, ""
        elif not Sync.is_lead(now):
            want, why = False, "the other machine sends the report"
        elif judged and now >= report_time(now) and report_done(now):
            _done_on = now.date()
            want, why = False, "the friend's report is done"
        else:
            want, why = True, ""
        if set_state(want):
            log("keeping the PC awake until the friend's report is done" if want
                else f"letting the PC sleep again ({why or 'outside the report window'})")
    return want
