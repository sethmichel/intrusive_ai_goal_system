import os
import re
from datetime import date, datetime, time as dtime, timedelta

import Sync
import Violations
from App_Log import log
from Config import (
    DAY_JUDGE_DELAY_SECONDS,
    FREE_PASS_COOLDOWN_WEEKS,
    LONG_WORK_DAY_HOURS,
    WEEK_FIRST_WEEKDAY,
    WORK_GOAL_DEADLINE_HOUR,
    WORK_GOAL_MAX_HOURS,
    WORK_GOAL_MIN_HOURS,
    WORK_MODE_DIR,
)
from Json_Files import locked, read_json, write_json
from Work_Mode import worked_seconds_by_day

'''
daily work goals (hours of work mode time per day), library days, and the free day pass.

Rules (enforced here, not just in the GUI):
  - every day needs a goal of at least WORK_GOAL_MIN_HOURS (3h; at most WORK_GOAL_MAX_HOURS, against typos)
  - today's goal must be set before WORK_GOAL_DEADLINE_HOUR:00 (3 PM) and can't be changed once set;
    tomorrow's can be set and changed until midnight, when it becomes today's (and locks)
  - every finished day has to meet its goal. A missed goal or a day with no goal is a violation: it goes in
    the friend's next report (Violations.py). A day the PC stayed off counts too (no goal, or 0 time).
  - every week (Sunday through Saturday, see week_start) needs at least one day with LONG_WORK_DAY_HOURS (5h)
    of work mode time. Judged once the week's Saturday is over: one violation per week without one (key
    five-hour-week-<Sunday>). Only weeks starting on or after tracking_start are judged. (v1.6 used rolling
    7-day windows, keys long-day-<day>; that rule is gone, and old keys are only ever re-sent as they are.)
  - library days (see Library.py for the photo): today can be made a library day before 3 PM, and then can't
    be undone; tomorrow can be switched on and off until midnight.
  - free pass: one day off, only for today (any time before midnight, never for a day that's over). After
    it's used, it's back on the Sunday FREE_PASS_COOLDOWN_WEEKS (2) weeks after the Sunday of the week it was
    used in (used any day of the week of Sun 12/6 -> available again Sun 12/20). That day's work goal and
    library day aren't judged. It doesn't count as a 5-hour day or a library visit.
Days are judged from Violations.tracking_start() on, DAY_JUDGE_DELAY_SECONDS after midnight (work mode's
midnight save happens first).

Files (written by the GUI), in this machine's sync folder (Sync.py), or data/work_mode/ when sync is off:
  work_goals.json   {"YYYY-MM-DD": {"seconds": int, "set_at": iso, "library": bool, "library_set_at": iso,
                                    "library_changed_at": iso}}   (a day can have only the library part)
  free_passes.json  {"used": [{"day": "YYYY-MM-DD", "used_at": iso}]}

Two machines (Sync.py): each writes only its own files; everything here reads both, merged, and the rules above
are checked against the merged view (the laptop can't change a goal the PC already set for today):
  - a day's goal: if one was set before the day started, the latest of those (tomorrow's goal can be changed);
    otherwise the earliest one set on the day itself (today's is locked once set)
  - a library day: the latest switch on/off made before the day started; on the day itself it can only be
    switched on, and the earliest switch-on counts
  - free passes: every machine's used days; if two were used within the cooldown (both machines offline),
    the earliest counts and the other is ignored
'''

LOCAL_GOALS_PATH = os.path.join(WORK_MODE_DIR, "work_goals.json")
LOCAL_PASSES_PATH = os.path.join(WORK_MODE_DIR, "free_passes.json")
GOALS_PATH = Sync.own_path(Sync.WORK_GOALS, LOCAL_GOALS_PATH)
PASSES_PATH = Sync.own_path(Sync.FREE_PASSES, LOCAL_PASSES_PATH)

MET = "met"
MISSED = "missed"
NO_GOAL = "no goal set"
FREE_PASS = "free pass"
IN_PROGRESS = "in progress"
NOT_TRACKED = "before tracking started"
UPCOMING = "upcoming"
BAD_RESULTS = (MISSED, NO_GOAL)
JUDGE_LOOKBACK_DAYS = 60  # days further back than this are never judged again


def format_hm(seconds):
    """5400 -> '1h 30m', 3600 -> '1h 00m', 300 -> '0h 05m'"""
    minutes = int(seconds) // 60
    return f"{minutes // 60}h {minutes % 60:02d}m"


def day_label(d):
    return f"{d:%a} {d.month}/{d.day}"


def week_start(d):
    """The first day (Sunday) of the week `d` is in."""
    return d - timedelta(days=(d.weekday() - WEEK_FIRST_WEEKDAY) % 7)


def week_label(first_day):
    """'Sun 12/6 - Sat 12/12' for the week starting on first_day."""
    return f"{day_label(first_day)} - {day_label(first_day + timedelta(days=6))}"


def hour_label(hour, minute=0):
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


def parse_hours(text):
    """'3', '2.5', '2:30', '2h30m', '2h', '90m' -> hours as a float. Raises ValueError."""
    text = text.strip().lower().replace(" ", "")
    if not text:
        raise ValueError("Type a number of hours, like 3 or 3.5 or 3:30.")
    match = re.fullmatch(r"(\d+):(\d{1,2})", text)
    if match:
        return int(match.group(1)) + int(match.group(2)) / 60
    match = re.fullmatch(r"(?:(\d+(?:\.\d+)?)h)?(?:(\d+)m(?:in)?)?", text)
    if match and (match.group(1) or match.group(2)):
        return float(match.group(1) or 0) + int(match.group(2) or 0) / 60
    try:
        return float(text)
    except ValueError:
        raise ValueError(f"Couldn't read {text!r} as hours. Use something like 3, 3.5, 3:30 or 3h30m.") from None


# ── goals + library days ──

def _parse_time(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def _merge_goal(entries, day_start):
    """(seconds, set_at) from every machine's entry for one day (rules at the top of this file)."""
    candidates = []
    for entry in entries:
        try:
            seconds = int(entry["seconds"]) if entry.get("seconds") is not None else None
        except (TypeError, ValueError):
            continue
        if seconds is not None:
            candidates.append((_parse_time(entry.get("set_at")), seconds))
    if not candidates:
        return None, None
    before = [c for c in candidates if c[0] is not None and c[0] < day_start]
    if before:
        return max(before, key=lambda c: c[0])[::-1]
    return min(candidates, key=lambda c: c[0] or datetime.max)[::-1]


def _merge_library(entries, day_start):
    """(is a library day, when it was switched on) from every machine's entry for one day."""
    changes = []  # (when, on, switched on at)
    for entry in entries:
        on = bool(entry.get("library"))
        set_at = _parse_time(entry.get("library_set_at"))
        when = _parse_time(entry.get("library_changed_at")) or set_at
        if when is not None or on:
            changes.append((when, on, set_at))
    before = [c for c in changes if c[0] is not None and c[0] < day_start]
    on, set_at = False, None
    if before:
        _, on, set_at = max(before, key=lambda c: c[0])
    if not on:
        on_the_day = [c for c in changes if c[1] and c not in before]
        if on_the_day:
            on = True
            set_at = min(on_the_day, key=lambda c: c[2] or c[0] or datetime.max)[2]
    return on, set_at if on else None


def load_plans():
    """{date: {"seconds": int or None, "set_at": datetime or None, "library": bool, "library_set_at": datetime or None}}
    merged from every machine's copy."""
    by_day = {}
    for _, raw in Sync.read_all(Sync.WORK_GOALS, LOCAL_GOALS_PATH, {}):
        for day, entry in raw.items():
            try:
                d = date.fromisoformat(day)
            except ValueError:
                continue
            if isinstance(entry, dict):
                by_day.setdefault(d, []).append(entry)
    plans = {}
    for d, entries in by_day.items():
        day_start = datetime.combine(d, dtime.min)
        seconds, set_at = _merge_goal(entries, day_start)
        library, library_set_at = _merge_library(entries, day_start)
        plans[d] = {"seconds": seconds, "set_at": set_at, "library": library, "library_set_at": library_set_at}
    return plans


def _update_own_entry(day, changes):
    """Write `changes` into this machine's entry for `day` (hold locked(GOALS_PATH))."""
    raw = read_json(GOALS_PATH, {})
    entry = raw.get(day.isoformat()) if isinstance(raw.get(day.isoformat()), dict) else {}
    entry.update(changes)
    raw[day.isoformat()] = entry
    write_json(GOALS_PATH, raw)


def load_goals():
    """{date: goal seconds} for days that have a goal."""
    return {d: p["seconds"] for d, p in load_plans().items() if p["seconds"] is not None}


def library_days():
    """{date: when it was made a library day} for every library day."""
    return {d: p["library_set_at"] for d, p in load_plans().items() if p["library"]}


def deadline_passed(now):
    return now.hour >= WORK_GOAL_DEADLINE_HOUR


def can_set_goal(day, now):
    """(allowed, reason it isn't)."""
    today = now.date()
    if day == today:
        if today in load_goals():
            return False, "Today's goal is already set, and it can't be changed."
        if deadline_passed(now):
            return False, f"Today's goal had to be set before {hour_label(WORK_GOAL_DEADLINE_HOUR)}."
        return True, ""
    if day == today + timedelta(days=1):
        return True, ""
    return False, "Only today's and tomorrow's goals can be set."


def set_goal(day, hours, now=None):
    """Set day's goal to `hours`, following the rules above. Raises ValueError with a readable reason."""
    now = now or datetime.now()
    if hours < WORK_GOAL_MIN_HOURS:
        raise ValueError(f"A work goal has to be at least {WORK_GOAL_MIN_HOURS} hours.")
    if hours > WORK_GOAL_MAX_HOURS:
        raise ValueError(f"A work goal can be at most {WORK_GOAL_MAX_HOURS} hours.")
    with locked(GOALS_PATH):
        allowed, reason = can_set_goal(day, now)
        if not allowed:
            raise ValueError(reason)
        _update_own_entry(day, {"seconds": round(hours * 3600), "set_at": now.isoformat(timespec="seconds")})


def can_set_library(day, on, now):
    """(allowed, reason it isn't) for switching day's library flag to `on`."""
    today = now.date()
    is_library = day in library_days()
    if day == today:
        if is_library:
            return False, "Today is already a library day, and that can't be undone."
        if not on:
            return False, "Today isn't a library day."
        if deadline_passed(now):
            return False, f"Today could only be made a library day before {hour_label(WORK_GOAL_DEADLINE_HOUR)}."
        return True, ""
    if day == today + timedelta(days=1):
        return True, ""
    return False, "Only today and tomorrow can be made library days."


def set_library_day(day, on, now=None):
    """Make `day` a library day (on=True) or not. Raises ValueError with a readable reason."""
    now = now or datetime.now()
    with locked(GOALS_PATH):
        allowed, reason = can_set_library(day, on, now)
        if not allowed:
            raise ValueError(reason)
        stamp = now.isoformat(timespec="seconds")
        _update_own_entry(day, {"library": bool(on), "library_set_at": stamp if on else None,
                                "library_changed_at": stamp})
    log(f"library day {'set' if on else 'removed'} for {day.isoformat()}")


# ── free pass ──

def free_pass_available_again(used_day):
    """The first day the free pass can be used again after it was used on used_day: the Sunday
    FREE_PASS_COOLDOWN_WEEKS weeks after the Sunday of used_day's week."""
    return week_start(used_day) + timedelta(weeks=FREE_PASS_COOLDOWN_WEEKS)


def free_pass_days():
    """Every day a free pass was used on, on any machine. Two within the cooldown (used on both machines while
    they were offline): the earlier counts, the later is ignored."""
    used = set()
    for _, raw in Sync.read_all(Sync.FREE_PASSES, LOCAL_PASSES_PATH, {}):
        entries = raw.get("used", [])
        for entry in entries if isinstance(entries, list) else []:
            try:
                used.add(date.fromisoformat(entry["day"]))
            except (KeyError, TypeError, ValueError):
                continue
    days = set()
    last = None
    for day in sorted(used):
        if last is None or day >= free_pass_available_again(last):
            days.add(day)
            last = day
    return days


def free_pass_status(today):
    """(available today?, the first day it's available again or None, the last day it was used or None)."""
    used = free_pass_days()
    last = max(used) if used else None
    if today in used:
        return False, free_pass_available_again(last), last
    if last is None:
        return True, None, None
    next_day = free_pass_available_again(last)
    return today >= next_day, (None if today >= next_day else next_day), last


def use_free_pass(now=None):
    """Use the free pass for today. Raises ValueError if it isn't available."""
    now = now or datetime.now()
    today = now.date()
    with locked(PASSES_PATH):
        available, next_day, last = free_pass_status(today)
        if not available:
            if today in free_pass_days():
                raise ValueError("Today already has the free pass.")
            raise ValueError(f"The free pass was last used {day_label(last)}; it's available again {day_label(next_day)}.")
        raw = read_json(PASSES_PATH, {})
        raw.setdefault("used", []).append({"day": today.isoformat(), "used_at": now.isoformat(timespec="seconds")})
        write_json(PASSES_PATH, raw)
    log(f"free pass used for {today.isoformat()}")


# ── judging ──

def day_result(day, goals, worked, today, start=None, passes=()):
    """MET / MISSED / NO_GOAL / FREE_PASS for a finished day; IN_PROGRESS today; UPCOMING after; NOT_TRACKED
    before start."""
    if day > today:
        return UPCOMING
    if day in passes:
        return FREE_PASS
    if day == today:
        return IN_PROGRESS
    if start is None or day < start:
        return NOT_TRACKED
    goal = goals.get(day)
    if goal is None:
        return NO_GOAL
    return MET if worked.get(day, 0.0) >= goal else MISSED


def is_long_day(day, worked):
    return worked.get(day, 0.0) >= LONG_WORK_DAY_HOURS * 3600


def week_is_judged(first_day, start):
    """Whether the week starting on first_day counts for the weekly rules (it starts on/after tracking_start)."""
    return start is not None and first_day >= start


def long_day_week_status(today, worked, start):
    """This week's 5-hour-day rule for the GUI: {"first": Sunday, "last": Saturday, "long_day": the first day
    this week with LONG_WORK_DAY_HOURS or None, "judged": whether this week counts}."""
    first = week_start(today)
    days = [first + timedelta(days=i) for i in range(7)]
    long_day = next((d for d in days if d <= today and is_long_day(d, worked)), None)
    return {"first": first, "last": days[-1], "long_day": long_day, "judged": week_is_judged(first, start)}


def finished_weeks(now, start, lookback_days):
    """The Sundays of every week that's over (its Saturday finished, with the midnight delay) and is judged,
    newest last, at most lookback_days back."""
    last_finished = (now - timedelta(seconds=DAY_JUDGE_DELAY_SECONDS)).date() - timedelta(days=1)
    if start is None:
        return []
    first = week_start(max(start, now.date() - timedelta(days=lookback_days)))
    weeks = []
    while first + timedelta(days=6) <= last_finished:
        if week_is_judged(first, start):
            weeks.append(first)
        first += timedelta(weeks=1)
    return weeks


def judge(now=None, worked=None):
    """Record the violations of every finished, not-yet-judged day (a missed / unset goal) and week (no 5-hour
    day). Repeats are no-ops (each violation has a key). Called by the tracker."""
    now = now or datetime.now()
    start = Violations.tracking_start(now, create=True)
    worked = worked if worked is not None else worked_seconds_by_day()
    goals, passes = load_goals(), free_pass_days()
    # the newest day that's over, with the midnight delay
    last_finished = (now - timedelta(seconds=DAY_JUDGE_DELAY_SECONDS)).date() - timedelta(days=1)
    day = max(start, now.date() - timedelta(days=JUDGE_LOOKBACK_DAYS))
    while day <= last_finished:
        midnight_after = datetime.combine(day + timedelta(days=1), dtime.min)
        text = _goal_violation(day, goals, worked, now.date(), start, passes)
        if text:
            Violations.record(Violations.WORK, f"{GOAL_KEY_PREFIX}{day.isoformat()}", text, midnight_after, day=day,
                              excusable_by_pass=True, now=now)
        day += timedelta(days=1)
    for first in finished_weeks(now, start, JUDGE_LOOKBACK_DAYS):
        text = _long_week_violation(first, worked, start)
        if text:
            saturday = first + timedelta(days=6)
            Violations.record(Violations.WORK, f"{LONG_WEEK_KEY_PREFIX}{first.isoformat()}", text,
                              datetime.combine(saturday + timedelta(days=1), dtime.min), day=saturday, now=now)


GOAL_KEY_PREFIX = "work-goal-"
LONG_WEEK_KEY_PREFIX = "five-hour-week-"  # + the week's Sunday
LEGACY_LONG_DAY_KEY_PREFIX = "long-day-"  # v1.6's rolling-window rule: never recorded anymore


def _goal_violation(day, goals, worked, today, start, passes):
    """The violation text for a finished day's goal, or None if it was met (or isn't judged)."""
    result = day_result(day, goals, worked, today, start, passes)
    if result == NO_GOAL:
        return f"{day_label(day)}: I didn't set a work goal"
    if result == MISSED:
        return (f"{day_label(day)}: I missed my work goal "
                f"({format_hm(worked.get(day, 0.0))} of {format_hm(goals[day])} done)")
    return None


def _long_week_violation(first, worked, start):
    """The violation text if the week starting on Sunday `first` had no long day, else None."""
    if not week_is_judged(first, start):
        return None
    week = [first + timedelta(days=i) for i in range(7)]
    if any(is_long_day(d, worked) for d in week):
        return None
    most = max(worked.get(d, 0.0) for d in week)
    return (f"Week of {week_label(first)}: no {LONG_WORK_DAY_HOURS}-hour work day "
            f"(the most was {format_hm(most)})")


def recheck(violation, now):
    """The last check before the friend's report (Violations.py): does a work violation still hold with the
    newest data from both machines? Returns its (possibly updated) text, None if it doesn't hold anymore, or
    the old text for anything this module didn't record (or v1.6's rolling-window violations, sent as they were).
    (Free passes are handled by the report itself.)"""
    key = violation.get("key", "")
    for prefix in (GOAL_KEY_PREFIX, LONG_WEEK_KEY_PREFIX):
        if key.startswith(prefix):
            try:
                day = date.fromisoformat(key[len(prefix):])
            except ValueError:
                return violation.get("text")
            break
    else:
        return violation.get("text")
    worked = worked_seconds_by_day()
    start = Violations.tracking_start(now)
    if key.startswith(GOAL_KEY_PREFIX):
        return _goal_violation(day, load_goals(), worked, now.date(), start, ())
    return _long_week_violation(day, worked, start)


def rules_text():
    return (f"Every day needs a work goal of at least {WORK_GOAL_MIN_HOURS}h of work mode time, and every goal has to "
            f"be met. Today's goal must be set before {hour_label(WORK_GOAL_DEADLINE_HOUR)} and can't be changed "
            f"after; tomorrow's can be changed until midnight. Every week (Sunday to Saturday) needs one "
            f"{LONG_WORK_DAY_HOURS}-hour day. A missed goal, a day with no goal, or a week with no "
            f"{LONG_WORK_DAY_HOURS}-hour day goes in your friend's 9 AM report. One free pass every "
            f"{FREE_PASS_COOLDOWN_WEEKS} weeks excuses today's goal and library day (it isn't a "
            f"{LONG_WORK_DAY_HOURS}-hour day or a library visit); once used, it's back on the Sunday "
            f"{FREE_PASS_COOLDOWN_WEEKS} weeks after that week's Sunday.")
