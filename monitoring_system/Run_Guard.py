import faulthandler
import os
import threading
import time
import uuid
from collections import namedtuple
from datetime import datetime

import Event_Log
import Update_Window
import Violations
from App_Log import log
from Config import (ACCOUNTABILITY_DIR, BOOT_EVENT_MARGIN_SECONDS, HEARTBEAT_SECONDS, KILL_GRACE_SECONDS,
                    STARTUP_GRACE_SECONDS)
from Json_Files import read_json, write_json
from Push_Notifier import notify

'''
kill detection: the tracker stopping outside an update window is a violation (it goes in the friend's next
report), unless it crashed or the PC went down with it.

Every run of the tracker keeps a record (data/accountability/run_state.json): its process id, when it
started, and "last alive", rewritten every HEARTBEAT_SECONDS by a background thread. A crash writes
"ended: crash" (launcher.fatal_crash / Computer_Tracker.main), Ctrl+C in a terminal run writes "ended: clean".
Ending the process in Task Manager writes nothing -- that silence is the signal.

At the next start, judge_previous() decides what happened to the last run. "died" is its last sign of life:
  1. it crashed: a crash record, the fault log (faulthandler, for crashes Python can't catch) written around
     when it died, or Windows' own Application Error / Application Hang event for its process id
     -> forgiven, just logged.
  2. it died inside an update window (Update_Window.py) and was running again before the window ended
     -> fine. Otherwise the window's end counts as "died" for the checks below.
  3. Windows' event log (Event_Log.py, no admin needed) says what the PC did after that:
     - a shutdown / sign-out came within KILL_GRACE_SECONDS: the PC went down and took the tracker with it
       -> forgiven. Later than that: the PC was on without the tracker until then -> violation.
     - no shutdown, but a boot (power cut, blue screen): any event in the logs between "died" + the grace
       and the boot means the PC was still on without the tracker -> violation; none -> forgiven.
       (Killing it, playing for hours, then cutting the power doesn't hide: the logs keep going meanwhile.)
     - neither: the PC never went down, so the tracker was ended while the PC kept running -> violation,
       however quickly it was restarted.
     When the PC went down, the tracker still has to be back soon after the next sign-in: signed in for more
     than STARTUP_GRACE_SECONDS before it started -> violation (it starts at sign-in by itself).
     If the event log can't be read, nothing is recorded and the phone gets a push saying so.

Files (data/accountability/, gitignored): run_state.json, faults.log (faulthandler output).
'''

STATE_PATH = os.path.join(ACCOUNTABILITY_DIR, "run_state.json")
FAULTS_PATH = os.path.join(ACCOUNTABILITY_DIR, "faults.log")

FIRST_RUN = "first run"
CRASH = "crash"
PC_DOWN = "pc went down"
UPDATE_WINDOW = "update window"
VIOLATION = "violation"
UNKNOWN = "unknown"
CLEAN = "clean"

Verdict = namedtuple("Verdict", "kind detail occurred_at")  # occurred_at: local datetime, for violations

_lock = threading.Lock()
_run = None            # this process's run record, once start() has run
_fault_file = None     # kept open for faulthandler


def _clock(epoch):
    moment = datetime.fromtimestamp(epoch)
    return f"{moment:%a} {moment.month}/{moment.day} {moment.hour % 12 or 12}:{moment.minute:02d} " \
           f"{'AM' if moment.hour < 12 else 'PM'}"


def _short_clock(epoch, same_day_as):
    a, b = datetime.fromtimestamp(epoch), datetime.fromtimestamp(same_day_as)
    if a.date() == b.date():
        return f"{a.hour % 12 or 12}:{a.minute:02d} {'AM' if a.hour < 12 else 'PM'}"
    return _clock(epoch)


def _fault_log_touched_near(died):
    """Whether faulthandler wrote to the fault log around when the last run died."""
    try:
        modified = os.path.getmtime(FAULTS_PATH)
    except OSError:
        return False
    return died - 120 <= modified <= died + HEARTBEAT_SECONDS + 120


def _pc_went_down(events, went_down, restart, detail):
    """The PC went down at `went_down` (forgiven), unless it was then signed in to for a while without the
    tracker running."""
    logon = events.first_logon(went_down, restart)
    if logon is not None and restart - logon > STARTUP_GRACE_SECONDS:
        return Verdict(VIOLATION, f"{_clock(logon)}: I signed in to the PC, but the activity tracker didn't run until "
                                  f"{_short_clock(restart, logon)}", datetime.fromtimestamp(logon))
    return Verdict(PC_DOWN, detail, None)


def judge_previous(prev, restart, events=Event_Log, windows=Update_Window):
    """What happened to the last run (see the top of this file). `prev` is its record, `restart` (epoch)
    when this run started. `events`/`windows` are replaceable for tests."""
    if not isinstance(prev, dict) or not prev.get("started_at"):
        return Verdict(FIRST_RUN, "no earlier run recorded", None)
    pid = int(prev.get("pid") or 0)
    ended = prev.get("ended")
    died = float(prev.get("ended_at") or prev.get("last_alive") or prev["started_at"])
    if ended == CRASH:
        return Verdict(CRASH, f"crashed at {_clock(died)}: {prev.get('ended_detail', '')}".strip(), None)

    try:
        if ended != CLEAN:
            if _fault_log_touched_near(died):
                return Verdict(CRASH, f"Python fatal error around {_clock(died)} (see faults.log)", None)
            if pid and events.crashed(pid, died - 120, restart):
                return Verdict(CRASH, f"Windows logged a crash/hang of the tracker around {_clock(died)}", None)

        window = windows.covering(datetime.fromtimestamp(died))
        covered_until = window["end"].timestamp() if window else died
        if window and restart <= covered_until + KILL_GRACE_SECONDS:
            return Verdict(UPDATE_WINDOW, f"stopped at {_clock(died)} during an update window", None)
        start_of_gap = covered_until + KILL_GRACE_SECONDS
        what = ("the activity tracker stayed off after my update window ended" if window else
                "the activity tracker was closed (it didn't crash, and no update window was open)")
        occurred = datetime.fromtimestamp(covered_until)

        session_end = events.first_session_end(died - 60, restart)
        boot = events.first_boot(died, restart)
        if session_end is not None and (boot is None or session_end <= boot):
            if session_end <= start_of_gap:
                return _pc_went_down(events, session_end, restart, f"stopped at {_clock(died)}; the PC shut down / "
                                                                   f"signed out at {_short_clock(session_end, died)}")
            return Verdict(VIOLATION, f"{_clock(covered_until)}: {what}, and the PC kept running without it until "
                                      f"it shut down / signed out at {_short_clock(session_end, covered_until)}",
                           occurred)
        if boot is not None:
            activity = events.first_activity(start_of_gap, boot - BOOT_EVENT_MARGIN_SECONDS)
            if activity is None:
                return _pc_went_down(events, boot, restart, f"stopped at {_clock(died)}; the PC lost power or "
                                                            f"crashed (it booted at {_short_clock(boot, died)} with "
                                                            f"no activity logged in between)")
            return Verdict(VIOLATION, f"{_clock(covered_until)}: {what}, and the PC was still on without it (Windows "
                                      f"logged activity at {_short_clock(activity, covered_until)}) before it lost "
                                      f"power", occurred)
        if window:
            activity = events.first_activity(start_of_gap, restart - 30)
            if activity is None:
                return Verdict(UPDATE_WINDOW, f"stopped at {_clock(died)} during an update window; the PC wasn't "
                                              f"in use before the restart", None)
            return Verdict(VIOLATION, f"{_clock(covered_until)}: {what}, while the PC was on (Windows logged "
                                      f"activity at {_short_clock(activity, covered_until)}); it was back at "
                                      f"{_short_clock(restart, covered_until)}", occurred)
        return Verdict(VIOLATION, f"{_clock(died)}: {what} while the PC stayed on. It was off until "
                                  f"{_short_clock(restart, died)}", occurred)
    except Event_Log.EventLogError as e:
        return Verdict(UNKNOWN, f"stopped at {_clock(died)}; couldn't read the Windows event log to check why "
                                f"({e})", None)


def _write(record):
    try:
        write_json(STATE_PATH, record)
    except OSError as e:
        log(f"WARNING: couldn't write the run record: {e}")


def start():
    """Called once by the tracker right after it takes its single-instance lock: judges how the previous run
    ended (recording a violation if it has to), starts this run's record, the heartbeat and the fault log.
    Returns the Verdict."""
    global _run, _fault_file
    restart = time.time()
    prev = read_json(STATE_PATH, {})
    verdict = judge_previous(prev, restart)
    log(f"previous run: {verdict.kind} ({verdict.detail})")
    if verdict.kind == VIOLATION:
        Violations.record(Violations.APP_CLOSED, f"app-closed-{prev.get('run_id', prev.get('started_at'))}",
                          verdict.detail, verdict.occurred_at)
    elif verdict.kind == UNKNOWN:
        notify(f"The activity tracker restarted but couldn't check how it stopped: {verdict.detail}")

    os.makedirs(ACCOUNTABILITY_DIR, exist_ok=True)
    try:
        # nothing else ever writes this file, so its modified time says when the last fatal error happened
        _fault_file = open(FAULTS_PATH, "a", encoding="utf-8")
        faulthandler.enable(file=_fault_file, all_threads=True)
    except OSError as e:
        log(f"WARNING: no fault log: {e}")
    with _lock:
        _run = {"run_id": uuid.uuid4().hex, "pid": os.getpid(), "started_at": restart, "last_alive": restart,
                "ended": None, "ended_at": None, "ended_detail": None}
        _write(_run)
    threading.Thread(target=_heartbeat, name="run-heartbeat", daemon=True).start()
    return verdict


def _heartbeat():
    while True:
        time.sleep(HEARTBEAT_SECONDS)
        with _lock:
            if _run is None or _run.get("ended"):
                return
            _run["last_alive"] = time.time()
            _write(_run)


def record_exit(kind, detail=""):
    """Mark this run as ended: kind CRASH (forgiven at the next start) or CLEAN (Ctrl+C in a terminal run,
    judged like any other stop). A no-op in a process that never started a run (e.g. a second tracker that
    found the lock taken)."""
    with _lock:
        if _run is None or _run.get("ended"):
            return
        _run.update(ended=kind, ended_at=time.time(), ended_detail=str(detail)[:300])
        _write(_run)
    if _fault_file is not None and kind == CLEAN:
        faulthandler.disable()
