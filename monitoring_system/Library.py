import os
import shutil
import uuid
from datetime import date, datetime, time as dtime, timedelta

import Claude_Vision
import Photos
import Sync
import Violations
from App_Log import log
from Config import (
    LIBRARY_DIR,
    LIBRARY_REMINDER_MINUTES,
    LIBRARY_REQUEST_HOUR,
    LIBRARY_REQUEST_MINUTE,
    LIBRARY_SUBMIT_HOURS,
    LIBRARY_VISITS_PER_WEEK,
    VISION_RETRY_SECONDS,
)
from Json_Files import locked, read_json, write_json
from Work_Goals import (day_label, finished_weeks, free_pass_days, hour_label, library_days, week_is_judged,
                        week_label, week_start)

'''
library visits, proven with a photo taken at the library that Claude approves (Claude_Vision.py).

  - Library days are set on the Work Goals screen (Work_Goals.set_library_day). On a library day the photo is
    asked for at LIBRARY_REQUEST_HOUR:MINUTE (9:30 AM), or the moment the day is made a library day if that's
    later, and it's due LIBRARY_SUBMIT_HOURS (4h) after that. The tracker pops up the request (with a
    "Choose photo" button) and a reminder LIBRARY_REMINDER_MINUTES before it's due. No approved photo by then
    is a violation (excused by that day's free pass).
  - Every week (Sunday through Saturday, Work_Goals.week_start) needs LIBRARY_VISITS_PER_WEEK approved photos,
    on any days (library day or not; one counts per day). Judged once the week's Saturday is over: one
    violation per week (key library-visits-week-<Sunday>), only for weeks starting on or after tracking_start.
    (v1.6 used rolling 7-day windows, keys library-week-<day>; that rule is gone.)
  - A photo only counts for the day it's sent, and has to have been taken that day: its EXIF date is checked
    before Claude sees it (only the date, not the time).
  - Every photo sent is copied to data/library/photos/ first, as proof in case it's ever needed. If Claude
    can't be reached (offline, overloaded), the submission stays "pending" and the tracker retries it every
    VISION_RETRY_SECONDS; it still counts as sent at the time you sent it. A deadline with a pending photo
    isn't judged until Claude has answered.

The photo gets from the phone to the PC by hand (any folder); iPhone HEIC photos are fine (Photos.py).

File, in this machine's sync folder (Sync.py; photos in library_photos/), or data/library/ when sync is off:
  library_log.json  {"submissions": [{"id", "day", "submitted_at", "photo", "taken", "status", "reason",
                                      "checked_at", "tries"}]}   status: approved | rejected | pending
Two machines: every machine's submissions count (an approved photo sent on the laptop satisfies the library day
on the PC). A pending photo is retried only by the machine it was sent on (it has the photo); the other machine
just sees the answer when it arrives.
'''

LOG_PATH = Sync.own_path(Sync.LIBRARY_LOG, os.path.join(LIBRARY_DIR, "library_log.json"))
PHOTOS_DIR = Sync.own_path(Sync.LIBRARY_PHOTOS, os.path.join(LIBRARY_DIR, "photos"))
LOCAL_LOG_PATH = os.path.join(LIBRARY_DIR, "library_log.json")
DAY_KEY_PREFIX = "library-day-"
WEEK_KEY_PREFIX = "library-visits-week-"  # + the week's Sunday
LEGACY_WEEK_KEY_PREFIX = "library-week-"  # v1.6's rolling-window rule: never recorded anymore

APPROVED = "approved"
REJECTED = "rejected"
PENDING = "pending"
STATUS_RANK = {APPROVED: 3, REJECTED: 2, PENDING: 1}  # the same submission on two machines: the most final wins
JUDGE_LOOKBACK_DAYS = 60


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def clock(moment):
    return hour_label(moment.hour, moment.minute)


def _own_submissions():
    return [s for s in read_json(LOG_PATH, {}).get("submissions", []) if isinstance(s, dict)]


def submissions():
    """Every machine's submissions, oldest first. One without an id gets a stable one (machine + time sent)."""
    by_id = {}
    for device, raw in Sync.read_all(Sync.LIBRARY_LOG, LOCAL_LOG_PATH, {}):
        entries = raw.get("submissions", [])
        for s in entries if isinstance(entries, list) else []:
            if not isinstance(s, dict):
                continue
            sid = s.get("id") or f"{device}-{s.get('submitted_at')}-{s.get('photo')}"
            old = by_id.get(sid)
            if old is None or STATUS_RANK.get(s.get("status"), 0) > STATUS_RANK.get(old.get("status"), 0):
                by_id[sid] = s
    return sorted(by_id.values(), key=lambda s: str(s.get("submitted_at") or ""))


def approved_days():
    days = set()
    for s in submissions():
        if s.get("status") == APPROVED:
            try:
                days.add(date.fromisoformat(s["day"]))
            except (KeyError, TypeError, ValueError):
                continue
    return days


def schedule(day, library_set_at):
    """(when the photo is asked for, when it's due) on library day `day`."""
    request_at = datetime.combine(day, dtime(LIBRARY_REQUEST_HOUR, LIBRARY_REQUEST_MINUTE))
    if library_set_at is not None and library_set_at > request_at:
        request_at = library_set_at
    return request_at, request_at + timedelta(hours=LIBRARY_SUBMIT_HOURS)


def day_status(day, deadline=None, subs=None):
    """{"approved_at": datetime of the first approved photo that day (by the deadline, if given) or None,
        "pending": a photo sent by then is still waiting for Claude, "last": the latest submission that day}"""
    subs = submissions() if subs is None else subs
    approved_at, pending, last = None, False, None
    for s in subs:
        if s.get("day") != day.isoformat():
            continue
        sent = _parse(s.get("submitted_at"))
        last = s
        if deadline is not None and (sent is None or sent > deadline):
            continue
        if s.get("status") == APPROVED and (approved_at is None or sent < approved_at):
            approved_at = sent
        elif s.get("status") == PENDING:
            pending = True
    return {"approved_at": approved_at, "pending": pending, "last": last}


def today_plan(now):
    """For the GUI and the tracker's popups: None if today isn't a library day, else
    {"request_at", "deadline", "approved_at", "pending", "last"}."""
    days = library_days()
    if now.date() not in days:
        return None
    request_at, deadline = schedule(now.date(), days[now.date()])
    status = day_status(now.date(), deadline)
    return dict(status, request_at=request_at, deadline=deadline)


def _record_submission(entry):
    with locked(LOG_PATH):
        data = read_json(LOG_PATH, {})
        data.setdefault("submissions", []).append(entry)
        write_json(LOG_PATH, data)


def submit_photo(path, now=None, check=None):
    """Send a library photo for today. Returns (status, message): APPROVED / REJECTED / PENDING, or "error" when
    it wasn't sent at all (wrong date, unreadable file, no API key). Blocks for Claude (a few seconds).
    `check` replaces Claude_Vision.check_library_photo (tests)."""
    now = now or datetime.now()
    check = check or Claude_Vision.check_library_photo
    today = now.date()
    try:
        taken = Photos.date_taken(path)
    except Photos.PhotoError as e:
        return "error", str(e)
    if taken is None:
        return "error", ("This photo has no record of when it was taken (EXIF date). Send the original photo from "
                         "your phone, not a screenshot or a copy from a messaging app.")
    if taken != today:
        return "error", f"This photo was taken {day_label(taken)}, not today. It has to be taken today."

    os.makedirs(PHOTOS_DIR, exist_ok=True)
    ext = os.path.splitext(path)[1].lower() or ".jpg"
    copy_name = f"{today.isoformat()}_{now:%H%M%S}_{uuid.uuid4().hex[:6]}{ext}"
    try:
        shutil.copy2(path, os.path.join(PHOTOS_DIR, copy_name))
    except OSError as e:
        return "error", f"Couldn't save a copy of the photo ({type(e).__name__})."

    entry = {"id": uuid.uuid4().hex, "day": today.isoformat(), "submitted_at": now.isoformat(timespec="seconds"),
             "photo": copy_name, "taken": taken.isoformat(), "status": PENDING, "reason": "", "checked_at": None,
             "tries": 1}
    try:
        verdict = check(os.path.join(PHOTOS_DIR, copy_name))
    except Claude_Vision.VisionError as e:
        if not e.temporary:
            entry.update(status=REJECTED, reason=f"Couldn't be checked: {e}",
                         checked_at=datetime.now().isoformat(timespec="seconds"))
            _record_submission(entry)
            return "error", f"{e}\n\nThe photo was saved, but it wasn't checked. Fix that and send it again."
        entry["reason"] = str(e)
        _record_submission(entry)
        log(f"library photo saved, check pending: {e}")
        return PENDING, (f"{e}\n\nThe photo is saved and counts as sent at {clock(now)}. The tracker asks Claude "
                         f"again every {VISION_RETRY_SECONDS // 60} minutes.")
    entry.update(status=APPROVED if verdict.approved else REJECTED, reason=verdict.reason,
                 checked_at=datetime.now().isoformat(timespec="seconds"))
    _record_submission(entry)
    log(f"library photo {entry['status']}")
    if verdict.approved:
        return APPROVED, f"Library photo approved. {verdict.reason}"
    return REJECTED, f"Library photo not accepted: {verdict.reason}\n\nYou can send another one."


def retry_pending(now=None, check=None):
    """Ask Claude again about photos it couldn't check yet (at most every VISION_RETRY_SECONDS each).
    Returns [(status, message)] for the ones that got an answer."""
    now = now or datetime.now()
    check = check or Claude_Vision.check_library_photo
    due = []
    for s in _own_submissions():  # only this machine has the photo of its own submissions
        if s.get("status") != PENDING:
            continue
        last_try = _parse(s.get("checked_at")) or _parse(s.get("submitted_at")) or now
        if (now - last_try).total_seconds() >= VISION_RETRY_SECONDS:
            due.append(s)
    results = []
    for s in due:
        update = {"checked_at": datetime.now().isoformat(timespec="seconds")}
        try:
            verdict = check(os.path.join(PHOTOS_DIR, s["photo"]))
        except Claude_Vision.VisionError as e:
            update["reason"] = str(e)
            if not e.temporary:
                update["status"] = REJECTED
                results.append((REJECTED, f"The library photo you sent at {clock(_parse(s['submitted_at']))} "
                                          f"couldn't be checked: {e}"))
        else:
            update.update(status=APPROVED if verdict.approved else REJECTED, reason=verdict.reason)
            sent = clock(_parse(s["submitted_at"]))
            results.append((update["status"], f"The library photo you sent at {sent} was "
                                              f"{'approved' if verdict.approved else 'not accepted'}: {verdict.reason}"))
        with locked(LOG_PATH):
            data = read_json(LOG_PATH, {})
            for entry in data.get("submissions", []):
                if entry.get("id") == s.get("id"):
                    entry.update(update)
                    entry["tries"] = int(entry.get("tries", 1)) + 1
            write_json(LOG_PATH, data)
    return results


def judge(now=None):
    """Record library violations: library days with no approved photo by the deadline, and finished weeks
    (Sun-Sat) with too few approved visits. Repeats are no-ops. Called by the tracker."""
    now = now or datetime.now()
    start = Violations.tracking_start(now, create=True)
    subs = submissions()
    oldest = max(start, now.date() - timedelta(days=JUDGE_LOOKBACK_DAYS))

    passes = free_pass_days()
    for day, set_at in sorted(library_days().items()):
        if day < oldest or day in passes:
            continue  # a free pass used later the same day still excuses it at report time (Violations.py)
        _, deadline = schedule(day, set_at)
        if deadline > now:
            continue
        text = _day_violation(day, set_at, subs)
        if text:
            Violations.record(Violations.LIBRARY, f"{DAY_KEY_PREFIX}{day.isoformat()}", text, deadline, day=day,
                              excusable_by_pass=True, now=now)

    approved = approved_days()
    for first in finished_weeks(now, start, JUDGE_LOOKBACK_DAYS):
        text = _week_violation(first, start, subs, approved)
        if text:
            saturday = first + timedelta(days=6)
            Violations.record(Violations.LIBRARY, f"{WEEK_KEY_PREFIX}{first.isoformat()}", text,
                              datetime.combine(saturday + timedelta(days=1), dtime.min), day=saturday, now=now)


def _day_violation(day, set_at, subs):
    """The violation text for library day `day` (switched on at `set_at`), or None if a photo was approved by
    its deadline or one sent by then is still waiting for Claude."""
    _, deadline = schedule(day, set_at)
    status = day_status(day, deadline, subs)
    if status["approved_at"] is not None or status["pending"]:
        return None
    return f"{day_label(day)} was a library day, but no library photo was approved by {clock(deadline)}"


def _week_violation(first, start, subs, approved):
    """The violation text if the week starting on Sunday `first` had too few approved visits, else None (also
    None while a photo that week is waiting for Claude)."""
    if not week_is_judged(first, start):
        return None
    week = [first + timedelta(days=i) for i in range(7)]
    pending_days = {s.get("day") for s in subs if s.get("status") == PENDING}
    if any(d.isoformat() in pending_days for d in week):
        return None
    visits = sum(1 for d in week if d in approved)
    if visits >= LIBRARY_VISITS_PER_WEEK:
        return None
    return (f"Week of {week_label(first)}: {visits} approved library visit{'s' if visits != 1 else ''} "
            f"({LIBRARY_VISITS_PER_WEEK} needed)")


def recheck(violation, now):
    """The last check before the friend's report (Violations.py): does a library violation still hold with the
    newest data from both machines? Returns its (possibly updated) text, None if it doesn't hold anymore, or the
    old text for anything this module didn't record (or v1.6's rolling-window violations, sent as they were)."""
    key = violation.get("key", "")
    prefix = next((p for p in (DAY_KEY_PREFIX, WEEK_KEY_PREFIX) if key.startswith(p)), None)
    try:
        day = date.fromisoformat(key[len(prefix):]) if prefix else None
    except ValueError:
        day = None
    if day is None:
        return violation.get("text")
    subs = submissions()
    if prefix == DAY_KEY_PREFIX:
        days = library_days()
        return _day_violation(day, days[day], subs) if day in days else None
    return _week_violation(day, Violations.tracking_start(now), subs, approved_days())


def visits_this_week(today):
    """(approved visits this week so far, the week's Sunday, its Saturday)."""
    first = week_start(today)
    approved = approved_days()
    return sum(1 for i in range(7) if first + timedelta(days=i) in approved), first, first + timedelta(days=6)


def reminder_due(now, plan, reminder_minutes=LIBRARY_REMINDER_MINUTES):
    """Which popup today's plan calls for right now: "request" (from request time), "reminder" (the last
    LIBRARY_REMINDER_MINUTES before the deadline), or None (not due, done, waiting on Claude, or too late)."""
    if plan is None or plan["approved_at"] is not None or plan["pending"]:
        return None
    if now < plan["request_at"] or now >= plan["deadline"]:
        return None
    if now >= plan["deadline"] - timedelta(minutes=reminder_minutes):
        return "reminder"
    return "request"
