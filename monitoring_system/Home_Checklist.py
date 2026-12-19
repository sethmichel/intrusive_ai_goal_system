from datetime import datetime, time as dtime, timedelta

import Long_Term_Goals
import Photo_Checks
import Violations
import Work_Goals
from Config import ALARM_PROOF_MINUTES, LONG_WORK_DAY_HOURS, WORK_GOAL_DEADLINE_HOUR, WORK_GOAL_MIN_HOURS
from Work_Goals import day_label, format_hm, hour_label, week_start
from Work_Mode import worked_seconds_by_day

'''
v1.8 home screen (gui/home_screen.py's HomeScreen): a checklist of everything the rules still want this week and next
(calendar weeks, Sunday to Saturday), and what's already done. The user can't tick anything off: every item comes
from the same functions the judges behind the friend's 9 AM report use (Work_Goals.day_result and the 5-hour-day
rule, Photo_Checks.periods / status / period_result, Long_Term_Goals.next_subgoal_deadline), on the merged view of
both machines, so the list and the report can't disagree.

build(now, worked) -> [item], each a dict:
    group     THIS_WEEK / NEXT_WEEK / LATER (by the day it's due; overdue things are this week's)
    state     TODO (still to do), UPCOMING (not started yet), DONE, MISSED (in the friend's report, or a beta miss)
    kind      WORK_GOAL / LONG_DAY / PHOTO_CHECK / SUBGOAL (which screen has more)
    text      one line for the screen. Photo check and subgoal names are in it: shown at runtime only, never logged
    due       datetime it's due by, or None
    urgency   None / SOON (a day or less left) / LATE (6 hours or less, overdue, or can't be met anymore)
'''

THIS_WEEK, NEXT_WEEK, LATER = "this week", "next week", "later"
GROUPS = (THIS_WEEK, NEXT_WEEK, LATER)
TODO, UPCOMING, DONE, MISSED = "todo", "upcoming", "done", "missed"
WORK_GOAL, LONG_DAY, PHOTO_CHECK, SUBGOAL = "work goal", "long day", "photo check", "subgoal"
SOON, LATE = "soon", "late"
SOON_HOURS = 24
LATE_HOURS = 6


def window(today):
    """(this week's Sunday, next week's Saturday): the two weeks the home screen shows."""
    first = week_start(today)
    return first, first + timedelta(days=13)


def group_of(day, today):
    first, last = window(today)
    if day <= first + timedelta(days=6):
        return THIS_WEEK
    return NEXT_WEEK if day <= last else LATER


def urgency(due, now, need_seconds=0, possible=True):
    """SOON / LATE / None for something due at `due` that still needs need_seconds of doing."""
    if due is None:
        return None
    left = (due - now).total_seconds()
    if not possible or left <= need_seconds or left <= LATE_HOURS * 3600:
        return LATE
    if left <= SOON_HOURS * 3600 + need_seconds:
        return SOON
    return None


def _item(group, state, kind, text, due=None, urgency_=None):
    return {"group": group, "state": state, "kind": kind, "text": text, "due": due, "urgency": urgency_}


def _midnight_after(day):
    return datetime.combine(day + timedelta(days=1), dtime.min)


def _span(first, last):
    return day_label(first) if first == last else f"{day_label(first)} - {day_label(last)}"


# ── work goals (Work_Goals.py) ──

def _work_goal_items(now, worked, start, goals, passes):
    today = now.date()
    first, last = window(today)
    items = []
    met = []
    for day in (first + timedelta(days=i) for i in range((today - first).days)):
        result = Work_Goals.day_result(day, goals, worked, today, start, passes)
        if result == Work_Goals.MET:
            met.append(day_label(day))
        elif result == Work_Goals.FREE_PASS:
            met.append(f"{day_label(day)} (free pass)")
        elif result == Work_Goals.MISSED:
            items.append(_item(THIS_WEEK, MISSED, WORK_GOAL,
                               f"Work goal missed {day_label(day)}: {format_hm(worked.get(day, 0))} of "
                               f"{format_hm(goals[day])}", _midnight_after(day)))
        elif result == Work_Goals.NO_GOAL:
            items.append(_item(THIS_WEEK, MISSED, WORK_GOAL, f"No work goal was set for {day_label(day)}",
                               _midnight_after(day)))
    if met:
        items.append(_item(THIS_WEEK, DONE, WORK_GOAL, f"Work goals met: {', '.join(met)}"))

    tonight = _midnight_after(today)
    goal, done = goals.get(today), worked.get(today, 0)
    if today in passes:
        items.append(_item(THIS_WEEK, DONE, WORK_GOAL, "Today's work goal: free pass used"))
    elif goal is not None and done >= goal:
        items.append(_item(THIS_WEEK, DONE, WORK_GOAL,
                           f"Today's work goal is met: {format_hm(done)} of {format_hm(goal)}"))
    elif goal is not None:
        items.append(_item(THIS_WEEK, TODO, WORK_GOAL,
                           f"Today's work goal: {format_hm(done)} of {format_hm(goal)} done, "
                           f"{format_hm(goal - done)} to go", tonight, urgency(tonight, now, goal - done)))
    elif not Work_Goals.deadline_passed(now):
        by = datetime.combine(today, dtime(WORK_GOAL_DEADLINE_HOUR))
        items.append(_item(THIS_WEEK, TODO, WORK_GOAL,
                           f"Set today's work goal ({WORK_GOAL_MIN_HOURS}h or more)", by, urgency(by, now)))
    else:
        items.append(_item(THIS_WEEK, MISSED, WORK_GOAL,
                           f"No work goal was set for today (it had to be set before "
                           f"{hour_label(WORK_GOAL_DEADLINE_HOUR)})", tonight))

    # the days still to come, one line per week
    tomorrow = today + timedelta(days=1)
    for week_first in (first, first + timedelta(days=7)):
        days = [d for d in (week_first + timedelta(days=i) for i in range(7)) if d >= tomorrow and d <= last]
        if not days:
            continue
        text = f"Work goal ({WORK_GOAL_MIN_HOURS}h+ of work mode) every day: {_span(days[0], days[-1])}"
        if tomorrow in days:
            text += (f" (tomorrow's is set to {format_hm(goals[tomorrow])})" if tomorrow in goals else
                     " (tomorrow's isn't set yet)")
        items.append(_item(group_of(days[0], today), UPCOMING, WORK_GOAL, text, _midnight_after(days[0])))
    return items


def _long_day_items(now, worked, start):
    """The 5-hour day each week needs (Work_Goals.judge's weekly rule)."""
    today = now.date()
    first, _ = window(today)
    items = []
    week = Work_Goals.long_day_week_status(today, worked, start)
    span = _span(week["first"], week["last"])
    if week["long_day"] is not None:
        day = week["long_day"]
        items.append(_item(THIS_WEEK, DONE, LONG_DAY,
                           f"This week's {LONG_WORK_DAY_HOURS}-hour day: {day_label(day)} "
                           f"({format_hm(worked.get(day, 0))})"))
    elif week["judged"] or start is None:
        due = _midnight_after(week["last"])
        best = max((d for d in (first + timedelta(days=i) for i in range(7)) if d <= today),
                   key=lambda d: worked.get(d, 0), default=None)
        best_text = (f"; the most so far was {format_hm(worked[best])} on {day_label(best)}"
                     if best is not None and worked.get(best, 0) > 0 else "")
        need = max(0, LONG_WORK_DAY_HOURS * 3600 - worked.get(today, 0))
        items.append(_item(THIS_WEEK, TODO, LONG_DAY,
                           f"A {LONG_WORK_DAY_HOURS}-hour day this week ({span}): none yet{best_text}", due,
                           urgency(due, now, need)))
    next_first = first + timedelta(days=7)
    items.append(_item(NEXT_WEEK, UPCOMING, LONG_DAY,
                       f"A {LONG_WORK_DAY_HOURS}-hour day ({LONG_WORK_DAY_HOURS}h+ of work mode in one day): "
                       f"{_span(next_first, next_first + timedelta(days=6))}",
                       _midnight_after(next_first + timedelta(days=6))))
    return items


# ── photo checks (Photo_Checks.py) ──

def _photos(n):
    return f"{n} photo{'s' if n != 1 else ''}"


def _photo_check_items(now, checks, subs):
    today = now.date()
    first_day, last_day = window(today)
    items = []
    for check in checks:
        title = f"Photo check {check['label']} \"{check['name']}\""
        st = Photo_Checks.status(check, now, subs)
        current = (st["first"], st["last"])
        done, upcoming = {}, {}  # group -> [period labels] / [(first, last, schedule, deadline)]
        for first, last, schedule in Photo_Checks.periods(check, max(last_day, st["first"])):
            if last < first_day:
                continue
            ends = Photo_Checks.deadline(check, first, last)
            group = THIS_WEEK if ends <= now else group_of(last, today)
            label = Photo_Checks.period_label(first, last)
            if (first, last) == current:
                if st["done"]:
                    done.setdefault(group, []).append(label)
                elif not st["needed"]:
                    items.append(_item(group, TODO, PHOTO_CHECK, f"{title}: waiting for Claude ({label})", ends))
                else:
                    items.append(_item(group, TODO, PHOTO_CHECK, _need_text(title, st), st["act_by"],
                                       urgency(st["act_by"], now, possible=st["possible"])))
            elif ends <= now:
                result = Photo_Checks.period_result(check, first, last, schedule, subs)
                if result["done"]:
                    done.setdefault(group, []).append(label)
                elif result["pending"]:
                    items.append(_item(group, TODO, PHOTO_CHECK, f"{title}: waiting for Claude ({label})", ends))
                else:
                    beta = Photo_Checks.is_beta_period(check, first, last)
                    items.append(_item(group, MISSED, PHOTO_CHECK,
                                       f"{title}: missed {label}, {len(result['approved'])} of "
                                       f"{_photos(result['required'])} approved"
                                       + ((" (alarm's first days: not reported)" if Photo_Checks.alarm_window(check, first, last)
                                          else " (beta: not reported)") if beta else ""), ends))
            elif first <= last_day:
                upcoming.setdefault(group, []).append((first, last, schedule, ends))
        for group, labels in done.items():
            items.append(_item(group, DONE, PHOTO_CHECK, f"{title}: done for {', '.join(labels)}"))
        for group, periods in upcoming.items():
            items.append(_upcoming_photos(group, title, check, periods, now))
    return items


def _need_text(title, st):
    """What the current period still needs; when the next photo is due goes in the screen's right column."""
    text = f"{title}: {st['needed']} more {'photo' if st['needed'] == 1 else 'photos'} for {st['label']}"
    if st["approved"] or st["pending"]:
        text += f" ({len(st['approved'])} of {st['required']} approved so far)"
    if not st["possible"]:
        text += ", on different days: not enough days left"
    elif st["alarm"]:
        text += (f": send it to the bot on Discord between {Photo_Checks.clock(st['alarm'][0])} (your alarm) and "
                 f"{Photo_Checks.clock(st['alarm'][1])}")
    elif st["needed"] > 1:
        text += ", on different days"
    if not st["beta"]:
        return text
    return text + (" (the alarm's first days: missing it isn't reported)" if st["alarm"] else
                   " (beta: missing it isn't reported)")


def _upcoming_photos(group, title, check, periods, now):
    """One line for a check's periods that haven't started yet in one week."""
    first, last, schedule, ends = periods[0]
    alarm = Photo_Checks.alarm_window(check, first, last)
    if alarm is not None:
        return _item(group, UPCOMING, PHOTO_CHECK,
                     f"{title}: a photo to the bot on Discord within {ALARM_PROOF_MINUTES} minutes of your alarm "
                     f"({Photo_Checks.clock(alarm[0])} on {day_label(first)}), {_span(first, periods[-1][1])}", ends)
    if len(periods) == 1:
        need = Photo_Checks.required(check, first, last, schedule)
        span = Photo_Checks.period_label(first, last)
        how = " (different days)" if need > 1 and not schedule["every_day"] else ""
        return _item(group, UPCOMING, PHOTO_CHECK,
                     f"{title}: {_photos(need)}{how} for {span}, due {Photo_Checks.when_text(ends, now.date())}",
                     ends)
    due = Photo_Checks.due_time_for(check, first)
    due = "11:59 PM" if due is None else Photo_Checks.describe_due_time(due)
    span = _span(first, periods[-1][1])
    if schedule["unit"] == Photo_Checks.DAY and schedule["every"] == 1:
        text = f"{title}: a photo every day by {due}, {span}"
    else:
        text = (f"{title}: {Photo_Checks.describe_schedule(schedule).lower()}, due {due} on each period's last day, "
                f"{span}")
    return _item(group, UPCOMING, PHOTO_CHECK, text, ends)


# ── long-term goal 1 (Long_Term_Goals.py) ──

def _subgoal_items(now, goal, start):
    today = now.date()
    first_day, _ = window(today)
    if goal is None or goal["completed"]:
        return []
    items = []
    for subgoal in goal["done"]:
        if subgoal["completed_at"].date() >= first_day:
            items.append(_item(group_of(subgoal["completed_at"].date(), today), DONE, SUBGOAL,
                               f"Subgoal {subgoal['number']} \"{subgoal['name']}\": done "
                               f"{day_label(subgoal['completed_at'].date())}"))
    current = goal["current"]
    if current is not None:
        due = _midnight_after(current["due_date"])
        late = (today - current["due_date"]).days
        state = (f"{late} day{'s' if late != 1 else ''} overdue: every day until it's done goes in your friend's "
                 f"report") if late > 0 else f"due {day_label(current['due_date'])} by 11:59 PM"
        items.append(_item(THIS_WEEK if late > 0 else group_of(current["due_date"], today), TODO, SUBGOAL,
                           f"Subgoal {current['number']} \"{current['name']}\": {state}", due, urgency(due, now)))
    else:
        deadline = Long_Term_Goals.next_subgoal_deadline(goal, start)
        if deadline is not None:
            text = "Set the next subgoal for long-term goal 1" + (
                "" if deadline > now else ": it's overdue, and every day without one goes in your friend's report")
            items.append(_item(THIS_WEEK if deadline <= now else group_of(deadline.date(), today), TODO, SUBGOAL,
                               text, deadline, urgency(deadline, now)))
    return items


# ── all of it ──

STATE_ORDER = (TODO, UPCOMING, DONE, MISSED)


def _sort_key(item):
    return (GROUPS.index(item["group"]), STATE_ORDER.index(item["state"]), item["due"] or datetime.max, item["text"])


def build(now=None, worked=None):
    """Every item for the home screen, sorted by group, then state (STATE_ORDER), then due time. worked: {date: work
    mode seconds} (the GUI passes it with today's still-running stretch included); None reads the logs."""
    now = now or datetime.now()
    worked = worked_seconds_by_day() if worked is None else worked
    start = Violations.tracking_start()
    items = (_work_goal_items(now, worked, start, Work_Goals.load_goals(), Work_Goals.free_pass_days())
             + _long_day_items(now, worked, start)
             + _photo_check_items(now, Photo_Checks.load_checks(), Photo_Checks.submissions())
             + _subgoal_items(now, Long_Term_Goals.load_goal(), start))
    return sorted(items, key=_sort_key)

