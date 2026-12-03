import os
import sys
import time
import uuid
from datetime import datetime, timedelta

from Config import (
    ACCOUNTABILITY_DIR,
    UPDATE_WINDOW_HISTORY_IN_REPORT,
    UPDATE_WINDOW_HOURS,
    UPDATE_WINDOW_TELLS_FRIEND,
)
from Json_Files import locked, read_json, write_json

'''
update window: UPDATE_WINDOW_HOURS (2h) in which the tracker may be closed and restarted freely -- for
deploying code changes and fixing bugs. Outside one, the tracker stopping is a violation (Run_Guard.py).

Opened from a terminal, never from the GUI:   python UPDATE_WINDOW.py start   (repo root)
That writes a request file; the running tracker picks it up within a few seconds (handle_request(), every
poll) and opens the window, or refuses: not while work mode is on, not while one is already open. The tracker
has to be running for that, so a window can never be opened after the fact to cover a kill.
  - Opening one goes in the friend's next report (UPDATE_WINDOW_TELLS_FRIEND), listing the last
    UPDATE_WINDOW_HISTORY_IN_REPORT windows before it, with a note that they should be rare.
  - Work mode can still be started during a window (and keeps counting); everything else keeps running too.
  - `python UPDATE_WINDOW.py end` closes it early; `status` shows it.
  - With the lockdown restart task, the watchdog doesn't restart the tracker while a window is open
    (computer_app/launcher.py), so a rebuild of ActivityTracker.exe isn't fought.
  - The tracker stopping inside a window is fine as long as it's running again (or the PC is off) by the
    time the window ends.

Files (data/accountability/, gitignored):
  update_windows.json        {"windows": [{"start", "end", "ended_early_at", "announced_end"}]}
  update_window_request.json {"id", "action": "start" | "end", "requested_at"}  (written by the command)
  update_window_result.json  {"id", "ok", "message"}                            (the tracker's answer)
'''

WINDOWS_PATH = os.path.join(ACCOUNTABILITY_DIR, "update_windows.json")
REQUEST_PATH = os.path.join(ACCOUNTABILITY_DIR, "update_window_request.json")
RESULT_PATH = os.path.join(ACCOUNTABILITY_DIR, "update_window_result.json")
REQUEST_MAX_AGE_SECONDS = 120
CLI_WAIT_SECONDS = 20


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def _clock(moment):
    return f"{moment.hour % 12 or 12}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def _day(moment):
    return f"{moment:%a} {moment.month}/{moment.day}"


def windows():
    """Every window, oldest first: {"start", "end" (when it actually ended or ends), "planned_end", ...}."""
    result = []
    for w in read_json(WINDOWS_PATH, {}).get("windows", []):
        start, planned = _parse(w.get("start")), _parse(w.get("end"))
        if start is None or planned is None:
            continue
        early = _parse(w.get("ended_early_at"))
        result.append(dict(w, start=start, planned_end=planned, end=min(early, planned) if early else planned))
    return result


def open_window(now=None):
    now = now or datetime.now()
    return next((w for w in windows() if w["start"] <= now < w["end"]), None)


def covering(moment):
    """The window `moment` falls in, or None."""
    return next((w for w in windows() if w["start"] <= moment <= w["end"]), None)


def handle_request(now, work_mode_active):
    """The tracker's side: act on a pending request from `UPDATE_WINDOW.py`. Returns a (title, text) message
    for a popup, or None if there was no request. `work_mode_active()` says whether work mode is on."""
    if not os.path.exists(REQUEST_PATH):
        return None
    request = read_json(REQUEST_PATH, {})
    try:
        os.remove(REQUEST_PATH)
    except OSError:
        pass
    requested = _parse(request.get("requested_at"))
    action = request.get("action")
    if requested is None or abs((now - requested).total_seconds()) > REQUEST_MAX_AGE_SECONDS:
        ok, message = False, "The request was too old, so it was ignored. Run the command again."
    elif action == "start":
        ok, message = _start(now, work_mode_active)
    elif action == "end":
        ok, message = _end(now)
    else:
        ok, message = False, f"Unknown request {action!r}."
    write_json(RESULT_PATH, {"id": request.get("id"), "ok": ok, "message": message})
    from App_Log import log
    log(f"update window request {action!r}: {message}")
    return ("Update window", message) if action in ("start", "end") else None


def _start(now, work_mode_active):
    current = open_window(now)
    if current is not None:
        return False, f"An update window is already open until {_clock(current['end'])}."
    if work_mode_active():
        return False, "An update window can't be opened during work mode. End work mode first."
    end = now + timedelta(hours=UPDATE_WINDOW_HOURS)
    with locked(WINDOWS_PATH):
        earlier = windows()
        data = read_json(WINDOWS_PATH, {})
        data.setdefault("windows", []).append({"start": _iso(now), "end": _iso(end), "ended_early_at": None,
                                               "announced_end": False})
        write_json(WINDOWS_PATH, data)
    if UPDATE_WINDOW_TELLS_FRIEND:
        import Violations  # here: the UPDATE_WINDOW.py command doesn't need it
        previous = [_day(w["start"]) for w in reversed(earlier)][:UPDATE_WINDOW_HISTORY_IN_REPORT]
        history = (f"The {len(previous)} before it: {', '.join(previous)}. These should be rare." if previous
                   else "It's the first one.")
        Violations.record(Violations.UPDATE_WINDOW, f"update-window-{_iso(now)}",
                          f"{_day(now)} {_clock(now)}: I opened a {UPDATE_WINDOW_HOURS}-hour update window. {history}",
                          now, now=now)
    told = " Your friend gets told in the next report." if UPDATE_WINDOW_TELLS_FRIEND else ""
    return True, (f"Update window open until {_clock(end)}. Until then the tracker can be closed and restarted "
                  f"(end ActivityTracker.exe in Task Manager); have it running again by {_clock(end)}.{told}")


def _end(now):
    with locked(WINDOWS_PATH):
        data = read_json(WINDOWS_PATH, {})
        for w in data.get("windows", []):
            start, end = _parse(w.get("start")), _parse(w.get("end"))
            if start and end and start <= now < end and not w.get("ended_early_at"):
                w["ended_early_at"] = _iso(now)
                write_json(WINDOWS_PATH, data)
                return True, "The update window is closed."
    return False, "No update window is open."


def take_ended(now):
    """Windows that have ended and weren't announced yet (marks them announced). For the tracker's popup."""
    ended = []
    with locked(WINDOWS_PATH):
        data = read_json(WINDOWS_PATH, {})
        changed = False
        for w in data.get("windows", []):
            end = _parse(w.get("ended_early_at")) or _parse(w.get("end"))
            if end and end <= now and not w.get("announced_end"):
                w["announced_end"] = True
                changed = True
                ended.append(end)
        if changed:
            write_json(WINDOWS_PATH, data)
    return ended


# ── the command (UPDATE_WINDOW.py at the repo root runs this) ──

def _send_request(action):
    request_id = uuid.uuid4().hex
    try:
        os.remove(RESULT_PATH)
    except OSError:
        pass
    write_json(REQUEST_PATH, {"id": request_id, "action": action, "requested_at": _iso(datetime.now())})
    deadline = time.monotonic() + CLI_WAIT_SECONDS
    while time.monotonic() < deadline:
        time.sleep(0.5)
        result = read_json(RESULT_PATH, {})
        if result.get("id") == request_id:
            return result
    try:
        os.remove(REQUEST_PATH)  # never let a stale request be picked up later
    except OSError:
        pass
    return None


def main(argv):
    action = argv[0] if argv else "status"
    if action == "status":
        current = open_window()
        if current:
            print(f"An update window is open until {_clock(current['end'])} ({_day(current['end'])}).")
        else:
            print("No update window is open.")
        past = windows()[-UPDATE_WINDOW_HISTORY_IN_REPORT:]
        if past:
            print("Recent ones: " + ", ".join(f"{_day(w['start'])} {_clock(w['start'])}" for w in reversed(past)))
        return 0
    if action not in ("start", "end"):
        print("usage: python UPDATE_WINDOW.py [start | end | status] [--yes]")
        return 2
    if action == "start" and "--yes" not in argv:
        note = " It goes in your friend's next report." if UPDATE_WINDOW_TELLS_FRIEND else ""
        answer = input(f"Open a {UPDATE_WINDOW_HOURS}-hour update window?{note} Type yes to continue: ")
        if answer.strip().lower() != "yes":
            print("Not opened.")
            return 1
    result = _send_request(action)
    if result is None:
        print("The tracker didn't answer. It has to be running to open or close an update window.")
        return 1
    print(result.get("message", ""))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
