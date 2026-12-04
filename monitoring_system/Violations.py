import os
import threading
from datetime import date, datetime, time as dtime, timedelta

import Discord_Notifier
from App_Log import log
from Config import ACCOUNTABILITY_DIR, DIGEST_HOUR, DIGEST_RETRY_SECONDS
from Json_Files import locked, read_json, write_json
from Push_Notifier import notify_long, send_long_push

'''
violations and the friend's daily report.

A violation is anything the friend gets told about: a missed or unset work goal, no 5-hour work day in a
week, a missed library photo or too few library visits, an overdue subgoal or no next subgoal set in time,
the tracker being shut off outside an update window, and opening an update window. The modules that judge
those (Work_Goals, Library, Long_Term_Goals, Run_Guard, Update_Window) call record().

When a violation is recorded:
  - it's pushed to your phone right away (Pushover), with the same line the friend will see
  - it waits for the next report. Its report time is the first DIGEST_HOUR:00 (9 AM) at or after it happened,
    so yesterday's violations go out this morning (a work goal can still be met at 11:30 PM, and 9 AM is when
    you and your friend will both see it).

The report: one Discord message a day (Discord_Notifier.py) with every waiting violation whose report time
has come, grouped by kind, each group under your own words from the Discord info file. It goes out at 9 AM,
or the first moment after that the tracker runs (PC off or tracker down at 9 AM). At most one report per
9 AM "slot": a violation that becomes due after today's report went out waits for tomorrow's (and a late
report that would go out less than an hour before the next 9 AM waits for it instead). A report that
fails to send (offline, Discord down) is retried every DIGEST_RETRY_SECONDS; the failure is pushed to your
phone at most once a day. A sent report is pushed to your phone too, word for word, so a message never goes
to your friend without you seeing it. (A push failing never stops the Discord message.)

Free pass: a work goal or library-day violation for a day you used your free pass on is dropped
("excused") instead of being sent; the pass can only be used on the day itself, so by the report it's final.

Days are judged from `tracking_start` on: the first full day after v1.6 first ran (install day may already
be past 3 PM). Violations that aren't about a day (the tracker shut off, update windows) count from install.

File (data/accountability/, gitignored):
  violations.json  {"tracking_start": date,
                    "violations": [{"key", "section", "text", "day", "occurred_at", "recorded_at", "due_at",
                                    "excusable_by_pass", "status": waiting|sent|excused, "sent_at"}],
                    "reports": {slot date: {"tried_at", "sent_at", "keys", "why"}},
                    "failure_pushed_on": date}
'''

PATH = os.path.join(ACCOUNTABILITY_DIR, "violations.json")

WORK = "work"
LIBRARY = "library"
GOAL = "goal"
APP_CLOSED = "app"
UPDATE_WINDOW = "update"

# report order; each section's intro is your own words from the Discord info file, or the default
SECTIONS = (
    (WORK, "failed_workgoal_message", "Work goals:"),
    (LIBRARY, "library_message", "Library visits:"),
    (GOAL, "failed_subgoal_message", "Long-term goal:"),
    (APP_CLOSED, "app_exited_out_message", "The activity tracker was shut off:"),
    (UPDATE_WINDOW, "update_window_mode_message",
     "I opened an update window (it lets me close the activity tracker for a while, to fix it):"),
)
LEGACY_INTRO_KEYS = {WORK: Discord_Notifier.LEGACY_MESSAGE_KEY}

WAITING = "waiting"
SENT = "sent"
EXCUSED = "excused"
# the report's last line: it arrives the morning after, so most of what's in it is about yesterday
REPORT_TIMING_NOTE = ("(Violations pool together and are all sent at once at 9 AM the next morning, so most "
                      "of these are about yesterday.)")
HOLD_BEFORE_NEXT_SECONDS = 3600  # a late report this close to the next 9 AM waits for it
MAX_KEPT = 1000  # oldest violations are forgotten past this (days older than ~2 months are never re-judged)

_listener = None  # fn(text) the tracker sets to show a popup on the PC when a violation is recorded
_send_lock = threading.Lock()


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def set_listener(fn):
    global _listener
    _listener = fn


def report_time_after(moment):
    """The first DIGEST_HOUR:00 at or after `moment`."""
    slot = datetime.combine(moment.date(), dtime(DIGEST_HOUR))
    return slot if slot >= moment else slot + timedelta(days=1)


def slot_for(now):
    """The date of the latest DIGEST_HOUR:00 at or before `now` (the report "slot" now belongs to)."""
    return now.date() if now.hour >= DIGEST_HOUR else now.date() - timedelta(days=1)


def load_state():
    return read_json(PATH, {})


def tracking_start(now=None, create=False):
    """The first day that's judged. With create=True (the tracker), set it to tomorrow if it isn't set yet."""
    try:
        return date.fromisoformat(load_state()["tracking_start"])
    except (KeyError, TypeError, ValueError):
        pass
    if not create:
        return None
    with locked(PATH):
        state = load_state()
        if not state.get("tracking_start"):
            state["tracking_start"] = ((now or datetime.now()).date() + timedelta(days=1)).isoformat()
            state.setdefault("violations", [])
            write_json(PATH, state)
            log(f"violations: days are judged from {state['tracking_start']} on")
        return date.fromisoformat(state["tracking_start"])


def has(key):
    return any(v.get("key") == key for v in load_state().get("violations", []))


def record(section, key, text, occurred_at, day=None, excusable_by_pass=False, now=None, notify=True):
    """Record a violation once (`key` makes repeats no-ops), push it to the phone and tell the listener.
    Returns True if it was new."""
    now = now or datetime.now()
    due = report_time_after(occurred_at)
    with locked(PATH):
        state = load_state()
        violations = state.setdefault("violations", [])
        if any(v.get("key") == key for v in violations):
            return False
        violations.append({
            "key": key, "section": section, "text": text,
            "day": (day or occurred_at.date()).isoformat(),
            "occurred_at": _iso(occurred_at), "recorded_at": _iso(now), "due_at": _iso(due),
            "excusable_by_pass": bool(excusable_by_pass), "status": WAITING, "sent_at": None,
        })
        state["violations"] = violations[-MAX_KEPT:]
        write_json(PATH, state)
    log(f"violation recorded ({section}): {text}")
    when = "your friend's next report" if due <= now else f"your friend's report at {_clock(due)}"
    if notify:
        notify_long(f"Recorded for {when}:\n{text}", priority=1)
        if _listener is not None:
            try:
                _listener(f"This goes in {when}:\n\n{text}")
            except Exception as e:  # a popup failing must never lose the violation
                log(f"WARNING: violation popup failed: {type(e).__name__}: {e}")
    return True


def _clock(moment):
    day = "today" if moment.date() == datetime.now().date() else \
        "tomorrow" if moment.date() == datetime.now().date() + timedelta(days=1) else f"{moment:%a} {moment.month}/{moment.day}"
    return f"{moment.hour % 12 or 12}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'} {day}"


def waiting(now=None):
    """Violations not sent yet, oldest first, each with its report time as "due" (datetime)."""
    result = []
    for v in load_state().get("violations", []):
        if v.get("status") == WAITING:
            result.append(dict(v, due=_parse(v.get("due_at"))))
    return result


def recent(limit=60):
    """The most recent violations (any status), newest first."""
    return list(reversed(load_state().get("violations", [])))[:limit]


def last_report():
    """(slot date, entry) of the latest report that was sent or tried, or (None, None)."""
    reports = load_state().get("reports", {})
    if not reports:
        return None, None
    slot = max(reports)
    return date.fromisoformat(slot), reports[slot]


def build_report(violations, now):
    lines = [f"Daily report from my activity tracker, {now:%A, %B} {now.day}:"]
    for section, key, default in SECTIONS:
        items = [v for v in violations if v.get("section") == section]
        if not items:
            continue
        intro = Discord_Notifier.load_section_message(key, LEGACY_INTRO_KEYS.get(section)) or default
        lines += ["", intro, *[f"- {v['text']}" for v in items]]
    lines += ["", REPORT_TIMING_NOTE]
    return "\n".join(lines)


def send_due_report(now=None, send=None, push=None):
    """Send the friend's report if one is due (see the top of this file). Safe to call any time; the tracker
    calls it every ACCOUNTABILITY_CHECK_SECONDS. Returns True if a report went out. `send`/`push` replace
    Discord_Notifier.send_message / Push_Notifier.send_long_push (tests)."""
    now = now or datetime.now()
    send = send or Discord_Notifier.send_message
    push = push or send_long_push
    if not _send_lock.acquire(blocking=False):
        return False  # another send is in progress
    try:
        return _send_due_report(now, send, push)
    finally:
        _send_lock.release()


def _send_due_report(now, send, push):
    from Work_Goals import free_pass_days  # here, not at the top: Work_Goals imports this module
    slot = slot_for(now).isoformat()
    with locked(PATH):
        state = load_state()
        reports = state.setdefault("reports", {})
        report = reports.get(slot, {})
        if report.get("sent_at"):
            return False
        tried = _parse(report.get("tried_at"))
        if tried is not None and (now - tried).total_seconds() < DIGEST_RETRY_SECONDS:
            return False
        next_slot = datetime.combine(slot_for(now) + timedelta(days=1), dtime(DIGEST_HOUR))
        if tried is None and next_slot - now < timedelta(seconds=HOLD_BEFORE_NEXT_SECONDS):
            return False  # the next report is close: this backlog goes out with it, as one message
        passes = {d.isoformat() for d in free_pass_days()}
        due = []
        for v in state.get("violations", []):
            if v.get("status") != WAITING or (_parse(v.get("due_at")) or now) > now:
                continue
            if v.get("excusable_by_pass") and v.get("day") in passes:
                v["status"] = EXCUSED
                log(f"violation excused by the free pass: {v.get('text')}")
                continue
            due.append(v)
        if not due:
            write_json(PATH, state)  # keeps any excusals
            return False
        text = build_report(due, now)
        keys = [v["key"] for v in due]
        # recorded before sending, so two checks can't both send it (a crash mid-send retries later)
        reports[slot] = {"tried_at": _iso(now), "sent_at": None, "keys": keys, "why": ""}
        state["reports"] = dict(sorted(reports.items())[-120:])
        write_json(PATH, state)

    ok, why = send(text)  # outside the lock: the network can take a while

    with locked(PATH):
        state = load_state()
        report = state.setdefault("reports", {}).setdefault(slot, {})
        report["why"] = why
        push_failure = False
        if ok:
            report["sent_at"] = _iso(datetime.now())
            sent = set(keys)
            for v in state.get("violations", []):
                if v.get("key") in sent and v.get("status") == WAITING:
                    v["status"], v["sent_at"] = SENT, report["sent_at"]
        elif state.get("failure_pushed_on") != now.date().isoformat():
            state["failure_pushed_on"] = now.date().isoformat()
            push_failure = True
        write_json(PATH, state)

    if ok:
        log(f"friend report sent ({len(keys)} violation{'s' if len(keys) != 1 else ''})")
        push(f"Your friend was just messaged on Discord:\n\n{text}")
    else:
        log(f"friend report NOT sent: {why}; retrying in {DIGEST_RETRY_SECONDS // 60} min")
        if push_failure:
            push(f"Your friend's report could NOT be sent to Discord ({why}). It's retried every "
                 f"{DIGEST_RETRY_SECONDS // 60} minutes. Details in activity_tracker.log.", 1)
    return ok
