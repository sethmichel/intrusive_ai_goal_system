import json
import os
import re
import tempfile
import threading
from datetime import date, datetime, timedelta

import Discord_Notifier
from App_Log import log
from Config import (
    BAD_DAY_WINDOW_DAYS,
    BAD_DAYS_BEFORE_ALERT,
    WORK_GOAL_DEADLINE_HOUR,
    WORK_GOAL_MAX_HOURS,
    WORK_GOAL_MIN_HOURS,
    WORK_MODE_DIR,
)
from Work_Mode import worked_seconds_by_day

'''
daily work goals (hours of work mode time per day) and the friend alerts behind them.

Rules (enforced here, not just in the GUI):
  - a goal is at least WORK_GOAL_MIN_HOURS (and at most WORK_GOAL_MAX_HOURS, against typos)
  - today's goal must be set before WORK_GOAL_DEADLINE_HOUR:00 and can't be changed once set
  - tomorrow's goal can be set and changed until midnight, when it becomes today's (and locks)
  - no other day can be set
A day ends at midnight. A finished day is MET (work mode time >= goal), MISSED, or NO_GOAL. Missed and
no-goal days are both "bad" -- a day the PC stayed off counts as bad too (no goal, or 0 time).

Friend alerts: a finished day is alert-worthy when it's bad and it makes BAD_DAYS_BEFORE_ALERT or more
bad days in the BAD_DAY_WINDOW_DAYS days ending on it (a rolling window). So the 2nd bad day in any 7
messages the friend on Discord (Discord_Notifier.py), the 3rd another, and so on.
Hard limit: at most one message a day, and nothing is ever queued. If several alert-worthy days are
judged at once (the PC was off for a few days), one message covers the latest; if the send fails
(offline, Discord info file not filled in) it's logged and dropped, never retried later.

Days are judged from the first full day after this first ran ("tracking_start"), so install day
(when it may already be past 3 PM) doesn't count against you. Deleting work_goal_alerts.json restarts
that count from tomorrow.

Files (data/work_mode/, gitignored):
  work_goals.json        {"YYYY-MM-DD": {"seconds": int, "set_at": iso}}  -- written by the GUI
  work_goal_alerts.json  {"tracking_start", "last_evaluated", "alerted_days",
                          "last_alert": {"on": date sent, "about": day, "sent": bool}}  -- written by the tracker
'''

GOALS_PATH = os.path.join(WORK_MODE_DIR, "work_goals.json")
ALERTS_PATH = os.path.join(WORK_MODE_DIR, "work_goal_alerts.json")

MET = "met"
MISSED = "missed"
NO_GOAL = "no goal set"
IN_PROGRESS = "in progress"
NOT_TRACKED = "before tracking started"
UPCOMING = "upcoming"
BAD_RESULTS = (MISSED, NO_GOAL)

_lock = threading.Lock()


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        log(f"WARNING: {os.path.basename(path)} is unreadable; treating it as empty.")
        return default
    return data if isinstance(data, type(default)) else default


def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def format_hm(seconds):
    """5400 -> '1h 30m', 3600 -> '1h 00m', 300 -> '0h 05m'"""
    minutes = int(seconds) // 60
    return f"{minutes // 60}h {minutes % 60:02d}m"


def parse_hours(text):
    """'3', '2.5', '2:30', '2h30m', '2h', '90m' -> hours as a float. Raises ValueError."""
    text = text.strip().lower().replace(" ", "")
    if not text:
        raise ValueError("Type a number of hours, like 3 or 2.5 or 2:30.")
    match = re.fullmatch(r"(\d+):(\d{1,2})", text)
    if match:
        return int(match.group(1)) + int(match.group(2)) / 60
    match = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+)m(?:in)?)?", text)
    if match and (match.group(1) or match.group(2)):
        return float(match.group(1) or 0) + int(match.group(2) or 0) / 60
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"Couldn't read {text!r} as hours. Use something like 3, 2.5, 2:30 or 2h30m.") from None


def load_goals():
    """{date: goal seconds}"""
    goals = {}
    for day, entry in _read_json(GOALS_PATH, {}).items():
        try:
            goals[date.fromisoformat(day)] = int(entry["seconds"])
        except (KeyError, TypeError, ValueError):
            continue
    return goals


def deadline_passed(now):
    return now.hour >= WORK_GOAL_DEADLINE_HOUR


def can_set_goal(day, now):
    """(allowed, reason it isn't)."""
    today = now.date()
    if day == today:
        if today in load_goals():
            return False, "Today's goal is already set, and it can't be changed."
        if deadline_passed(now):
            return False, f"Today's goal had to be set before {_hour_label(WORK_GOAL_DEADLINE_HOUR)}."
        return True, ""
    if day == today + timedelta(days=1):
        return True, ""
    return False, "Only today's and tomorrow's goals can be set."


def set_goal(day, hours, now=None):
    """Set day's goal to `hours`, following the rules above. Raises ValueError with a readable reason."""
    now = now or datetime.now()
    if hours < WORK_GOAL_MIN_HOURS:
        raise ValueError(f"A work goal has to be at least {WORK_GOAL_MIN_HOURS} hour{'s' if WORK_GOAL_MIN_HOURS != 1 else ''}.")
    if hours > WORK_GOAL_MAX_HOURS:
        raise ValueError(f"A work goal can be at most {WORK_GOAL_MAX_HOURS} hours.")
    with _lock:
        allowed, reason = can_set_goal(day, now)
        if not allowed:
            raise ValueError(reason)
        raw = _read_json(GOALS_PATH, {})
        raw[day.isoformat()] = {"seconds": round(hours * 3600), "set_at": now.isoformat(timespec="seconds")}
        _write_json(GOALS_PATH, raw)


def _hour_label(hour):
    return f"{hour % 12 or 12}:00 {'AM' if hour < 12 else 'PM'}"


def rules_text():
    return (f"Goals are at least {WORK_GOAL_MIN_HOURS}h of work mode time. Today's goal must be set before "
            f"{_hour_label(WORK_GOAL_DEADLINE_HOUR)} and can't be changed after; tomorrow's can be changed until "
            f"midnight. Missing a goal or not setting one is a bad day: {BAD_DAYS_BEFORE_ALERT} or more bad days in "
            f"any {BAD_DAY_WINDOW_DAYS} messages your friend on Discord, once per bad day (at most one message a day).")


def load_alert_state():
    return _read_json(ALERTS_PATH, {})


def tracking_start():
    text = load_alert_state().get("tracking_start")
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def day_result(day, goals, worked, today, start=None):
    """MET / MISSED / NO_GOAL for a finished day; IN_PROGRESS today; UPCOMING after; NOT_TRACKED before start."""
    if day > today:
        return UPCOMING
    if day == today:
        return IN_PROGRESS
    if start is None or day < start:
        return NOT_TRACKED
    goal = goals.get(day)
    if goal is None:
        return NO_GOAL
    return MET if worked.get(day, 0.0) >= goal else MISSED


def bad_days_in_window(end_day, goals, worked, today, start):
    """The bad finished days in the BAD_DAY_WINDOW_DAYS days ending on end_day, oldest first."""
    days = [end_day - timedelta(days=i) for i in range(BAD_DAY_WINDOW_DAYS - 1, -1, -1)]
    return [d for d in days if day_result(d, goals, worked, today, start) in BAD_RESULTS]


def _describe(day, goals, worked):
    label = f"{day:%a} {day.month}/{day.day}"
    goal = goals.get(day)
    if goal is None:
        return f"{label}: no work goal set"
    return f"{label}: missed the goal ({format_hm(worked.get(day, 0.0))} of {format_hm(goal)})"


def _alert_body(day, bad_days, goals, worked):
    # your own words from the Discord info file go first; the generic line is only a fallback
    intro = Discord_Notifier.load_friend_message() or "This is an automatic message from my activity tracker."
    lines = [
        intro,
        "",
        f"{day:%A, %B} {day.day}: {_describe(day, goals, worked).split(': ', 1)[1]}.",
        "",
        f"That's {len(bad_days)} bad days in the last {BAD_DAY_WINDOW_DAYS} days:",
        *[f"  - {_describe(d, goals, worked)}" for d in bad_days],
        "",
        f"A bad day is a missed work goal or a day with no goal set. I'm allowed {BAD_DAYS_BEFORE_ALERT - 1} per "
        f"{BAD_DAY_WINDOW_DAYS} days; every one past that sends you this message (at most one a day).",
    ]
    return "\n".join(lines)


def last_alert():
    """{"on": date it was sent/tried, "about": the bad day, "sent": bool} or None."""
    entry = load_alert_state().get("last_alert")
    return entry if isinstance(entry, dict) else None


def evaluate(today=None, send=None):
    """Judge every newly finished day; if any is alert-worthy and no alert went out today, message the
    friend once about the latest one. Safe to call any time (the tracker calls it at start, at midnight,
    and periodically). Returns the day the message was about, or None. `send` replaces
    Discord_Notifier.send_message (tests)."""
    today = today or date.today()
    send = send or Discord_Notifier.send_message
    with _lock:
        state = load_alert_state()
        try:
            start = date.fromisoformat(state["tracking_start"])
        except (KeyError, TypeError, ValueError):
            start = today + timedelta(days=1)
            _write_json(ALERTS_PATH, {"tracking_start": start.isoformat(), "last_evaluated": today.isoformat(),
                                      "alerted_days": []})
            log(f"work goals: friend alerts count days from {start.isoformat()} on")
            return None
        try:
            last = date.fromisoformat(state.get("last_evaluated", ""))
        except ValueError:
            last = start - timedelta(days=1)
        day = max(last + timedelta(days=1), start)
        if day >= today:
            return None
        goals, worked = load_goals(), worked_seconds_by_day()
        alerted = set(state.get("alerted_days", []))
        worthy = []
        while day < today:
            if day_result(day, goals, worked, today, start) in BAD_RESULTS and day.isoformat() not in alerted:
                if len(bad_days_in_window(day, goals, worked, today, start)) >= BAD_DAYS_BEFORE_ALERT:
                    worthy.append(day)
            day += timedelta(days=1)
        state["last_evaluated"] = (today - timedelta(days=1)).isoformat()
        # every alert-worthy day is used up now, whether or not a message goes out: nothing waits for later
        alerted.update(d.isoformat() for d in worthy)
        state["alerted_days"] = sorted(alerted)[-90:]
        previous = state.get("last_alert") if isinstance(state.get("last_alert"), dict) else {}
        about = worthy[-1] if worthy and previous.get("on") != today.isoformat() else None
        if worthy and about is None:
            log("work goals: a friend alert already went out today, so this one is skipped")
        if about is not None:
            body = _alert_body(about, bad_days_in_window(about, goals, worked, today, start), goals, worked)
            # recorded before sending, so a crash mid-send can't lead to a second message today
            state["last_alert"] = {"on": today.isoformat(), "about": about.isoformat(), "sent": False}
        _write_json(ALERTS_PATH, state)
    if about is None:
        return None
    sent = send(body)  # outside the lock: the network can take a while
    with _lock:
        state = load_alert_state()
        if isinstance(state.get("last_alert"), dict) and state["last_alert"].get("on") == today.isoformat():
            state["last_alert"]["sent"] = bool(sent)
            _write_json(ALERTS_PATH, state)
    return about


class GoalChecker:
    """Runs evaluate() (which may message the friend) on a background thread, so a slow network never
    stalls the tracker loop. run() is a no-op while the previous run is still going."""

    def __init__(self):
        self._running = threading.Lock()

    def run(self):
        if self._running.acquire(blocking=False):
            threading.Thread(target=self._work, name="work-goals", daemon=True).start()

    def _work(self):
        try:
            evaluate()
        except Exception as e:
            log(f"WARNING: work goal check failed: {type(e).__name__}: {e}")
        finally:
            self._running.release()
