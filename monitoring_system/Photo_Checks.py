import hashlib
import os
import re
import shutil
import uuid
from datetime import date, datetime, time as dtime, timedelta

import Alarm_Times
import Claude_Vision
import Photos
import Sync
import Violations
from App_Log import log
from Config import (
    ALARM_GRACE_DAYS,
    ALARM_PROOF_MINUTES,
    DAY_JUDGE_DELAY_SECONDS,
    PHOTO_CHECK_BETA_DAYS,
    PHOTO_CHECK_DELETE_AFTER_MONTHS,
    PHOTO_CHECK_DIR,
    PHOTO_CHECK_FREE_EDIT_HOURS,
    PHOTO_CHECK_FUTURE_SLACK_MINUTES,
    PHOTO_CHECK_MAX_EVERY,
    PHOTO_CHECK_MIN_CONFIDENCE,
    PHOTO_CHECK_MONTH_MAX_TIMES,
    PHOTO_CHECK_NAME_MAX_CHARS,
    PHOTO_CHECK_PROMPT_MAX_CHARS,
    PHOTO_CHECK_PROMPT_MIN_CHARS,
    PHOTO_CHECK_REMINDER_HOURS,
    VISION_RETRY_SECONDS,
)
from Device import DEVICE
from Json_Files import locked, read_json, write_json
from Work_Goals import day_label, hour_label, week_start

'''
photo checks (v1.8): anything the user has to prove on a schedule with a photo that Claude checks (going to the
library, walking on the treadmill, the gym, ...). Each check is just a name, a schedule, a prompt for Claude and two
example photos; the code has nothing specific to any one check. Made, edited and deleted on the GUI's
Misc > Photo Checks screen; the tracker reminds, retries and judges (Accountability.py).

A check:
  - name: personal. It's shown on this PC's screens and may be in the log, but never in the repo or a commit, and
    in the friend's report (and its phone copies) only if reveal_name is on. Everywhere else a check is "photo check
    #N" (its number, given in order).
  - reveal_name (the user's choice when making it, and toggled any time for free on the checks screen): whether the
    friend's report names it (photo check "Check the Stream") instead of its number (photo check #3). Off by default.
    The report always uses the current setting: every photo check violation's text is rewritten before it's sent.
  - schedule: every 1-14 days, 1-8 weeks or 1-2 months, and how many photos each period needs ("times"), each
    taken on a different day (so at most one a day: up to 7 a week, PHOTO_CHECK_MONTH_MAX_TIMES a month, or
    "every day"). Weeks are Sunday to Saturday, months the 1st to the last day, days end at midnight. Periods
    count from the day the check is made: that day (daily), its week (weekly) or its month (monthly) is the
    first period, so a weekly check made on a Thursday has 3 days in its first week. A first period with fewer
    days left than photos needed asks for one a day.
  - prompt: what Claude looks for, PHOTO_CHECK_PROMPT_MIN_CHARS-PHOTO_CHECK_PROMPT_MAX_CHARS characters, written by
    the user and approved by Claude (Claude_Vision.review_prompt) before the check can be made.
  - good / bad example photo: Claude has to pass the good one and fail the bad one with the prompt before the check
    can be made (or its prompt changed). Kept in the sync folder, renamed. Their fingerprints can't be sent as proof.
  - beta (chosen when it's made, PHOTO_CHECK_BETA_DAYS days): missing it isn't a violation and editing it is free;
    deleting it is still a violation. After that it's a normal check.
  - the first PHOTO_CHECK_FREE_EDIT_HOURS (free_edit_until): everything can be changed for free, in beta or not, to
    fix a mistake made when making it: the schedule, due time, prompt and example photos, and only in this window
    the name (renaming it needs the prompt and example photos tested again, Claude sees the name) and beta. Beta
    turned on counts from when the check was made (its periods missed before then aren't violations, recheck
    withdraws one not reported yet); turned off, it ends right then. The other rules stay (the alarm's lock, a
    schedule change starting a new period, a due time change applying from the next period on).
  - due time (optional, v1.8 step c): the time of day the period's last photo is due on the period's last day,
    "HH:MM"; none = midnight at the end of that day (checks made before due times existed have none). A period's
    deadline is its last day at the due time. A photo has to be sent before the deadline (one taken on the last day
    after it doesn't count), and a period is judged at its deadline, not at midnight, so a miss at 7 AM is in that
    day's 9 AM report. Changing the due time is a violation out of beta, and it only applies from the next period
    on (the period running when it's changed keeps the time it had, so a missed deadline can't be moved later). A
    period whose deadline had passed before the check was made isn't judged (made at 5 PM with a 4 PM due time:
    the first period is the next one).

The wake-up alarm (step h; Alarm_Times.py has its data, Alarm.py the bot): one "every day" check can be linked to it.
From the day after it's linked, that check's photo each day has to be sent between the alarm and ALARM_PROOF_MINUTES
after it (alarm_window), by DM to the bot (submit_alarm_photo) or here like any other. Its own due time is wiped, and
the alarm time changing from day to day is never a violation. A missed alarm counts even in beta, but not in the
alarm's first ALARM_GRACE_DAYS mornings after it's turned on (Alarm_Times.grace_on). A DMed photo has
no EXIF date to go by: Discord's own time for the message is when it was "taken" and sent. While it's linked (and for
the rest of the day it's unlinked), its schedule and due time can't be changed and it can't be deleted.

Proof: a JPEG (Photos.open_jpeg) with its EXIF date, taken in the check's current period, after the check was
made, on a day that doesn't already have an approved photo for this period, never sent before (any check: SHA-256
of the file). Sending is only possible while the period is open, so a late photo never counts. Claude passes it
(Claude_Vision.check_photo, passed + confidence >= PHOTO_CHECK_MIN_CONFIDENCE) or not. Proof photos aren't kept: a
copy waits in data/photo_checks/pending/ (local, never synced) only while Claude can't be reached; that machine
retries it every VISION_RETRY_SECONDS, and it counts as sent at the time it was sent. A period with a photo still
waiting for Claude isn't judged until Claude answers.

Violations (section Violations.PHOTO_CHECK, a missed wake-up alarm Violations.ALARM; the free pass never applies):
  - a finished period without enough approved photos: one per period (key photo-check-<id>-<first>-<last>),
    rechecked against the newest data before the report (recheck). Not in beta.
  - changing a check's schedule, its prompt or its due time (one each, not in beta)
  - deleting a check (always; out of beta only from PHOTO_CHECK_DELETE_AFTER_MONTHS after it was made)
  - making a check whose name matches one deleted before (lowercase, spaces/underscores/dashes ignored)
A schedule change starts a new schedule on the day of the change (that day's period is the first again); the
period the change cut short isn't judged. A deleted check's last, unfinished period isn't judged either.

Files, in this machine's sync folder (Sync.py) or data/photo_checks/ with sync off; every machine writes only its
own and reads both:
  photo_checks_SECRETS.json             {"events": [{"id", "check", "type": created|edited|deleted, "at", "device",
                                          created: "name", "number", "beta", "schedule", "prompt", "good_sample",
                                          "bad_sample", "reveal_name", "due_time"; edited: any of "schedule",
                                          "prompt", "good_sample", "bad_sample", "reveal_name", "due_time" (null =
                                          back to midnight), "name", "beta" (the last two only in the first
                                          PHOTO_CHECK_FREE_EDIT_HOURS, ignored after)}]}
                                          schedule = {"unit": day|week|month, "every", "times", "every_day"};
                                          a sample = {"device", "file", "hash"}
  photo_check_submissions_SECRETS.json  {"submissions": [{"id", "check", "device", "submitted_at", "taken_at",
                                          "hash", "status": approved|rejected|pending, "reason", "confidence",
                                          "checked_at", "tries", "pending_file", "source" ("discord": DMed to the
                                          bot; missing: sent here)}]}
  photo_check_samples_SECRETS/          the example photos (an unused one is deleted by the machine that has it)
Two machines: the events of both are put in time order, so the latest change wins; anything after a check was
deleted is ignored. Submissions are merged by id.
'''

LOCAL_EVENTS_PATH = os.path.join(PHOTO_CHECK_DIR, Sync.PHOTO_CHECKS)
EVENTS_PATH = Sync.own_path(Sync.PHOTO_CHECKS, LOCAL_EVENTS_PATH)
LOCAL_SUBMISSIONS_PATH = os.path.join(PHOTO_CHECK_DIR, Sync.PHOTO_CHECK_SUBMISSIONS)
SUBMISSIONS_PATH = Sync.own_path(Sync.PHOTO_CHECK_SUBMISSIONS, LOCAL_SUBMISSIONS_PATH)
LOCAL_SAMPLES_DIR = os.path.join(PHOTO_CHECK_DIR, "samples")
SAMPLES_DIR = Sync.own_path(Sync.PHOTO_CHECK_SAMPLES, LOCAL_SAMPLES_DIR)
PENDING_DIR = os.path.join(PHOTO_CHECK_DIR, "pending")  # local only, never synced

DAY, WEEK, MONTH = "day", "week", "month"
UNITS = (DAY, WEEK, MONTH)
UNIT_WORDS = {DAY: ("day", "days"), WEEK: ("week", "weeks"), MONTH: ("month", "months")}
CREATED, EDITED, DELETED = "created", "edited", "deleted"
ALARM_LINKED = "alarm_linked"  # not stored here: Alarm_Times' "linked" events, put in order with the check's own
DISCORD = "discord"  # a submission's "source" when it was DMed to the bot
APPROVED, REJECTED, PENDING = "approved", "rejected", "pending"
STATUS_RANK = {APPROVED: 3, REJECTED: 2, PENDING: 1}
GOOD, BAD = "good_sample", "bad_sample"
JUDGE_LOOKBACK_DAYS = 60
SAMPLE_CLEANUP_AGE_SECONDS = 3600  # an unused example photo is deleted once it's this old (never one being saved)
PENDING_CLEANUP_AGE_SECONDS = 86400
KEY_PREFIX = "photo-check-"
PERIOD_KEY = re.compile(r"photo-check-([0-9a-f]{32})-(\d{4}-\d{2}-\d{2})-(\d{4}-\d{2}-\d{2})")

NO_DATE_TEXT = ("This photo has no record of when it was taken (its EXIF date). Send the original photo from your "
                "phone: screenshots, edited photos and copies saved from messaging apps lose that record.")


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def clock(moment):
    return hour_label(moment.hour, moment.minute)


def when_text(moment, today):
    """'11:59 PM' / 'Sat 12/12 11:59 PM' for the end of a day: midnight is shown as 11:59 PM of the day before."""
    shown = moment - timedelta(minutes=1) if moment.time() == dtime.min else moment
    return clock(shown) if shown.date() == today else f"{day_label(shown.date())} {clock(shown)}"


def normalize_name(name):
    """For spotting a re-added name: lowercase, without spaces, underscores and dashes."""
    return re.sub(r"[\s_\-]+", "", (name or "").lower())


def add_months(day, months):
    """The same day `months` months later (the month's last day if it's shorter)."""
    year, month = divmod(day.month - 1 + months, 12)
    year, month = day.year + year, month + 1
    for d in range(day.day, 27, -1):
        try:
            return date(year, month, d)
        except ValueError:
            continue
    return date(year, month, min(day.day, 28))


# ── schedules ──

def max_times(unit, every):
    """The most photos a period can ask for (one a day); for months, more than this is "every day"."""
    return every if unit == DAY else 7 * every if unit == WEEK else PHOTO_CHECK_MONTH_MAX_TIMES * every


def make_schedule(unit, every, times, every_day=False):
    """A checked schedule dict. Raises ValueError with a readable reason."""
    if unit not in UNITS:
        raise ValueError("Pick days, weeks or months.")
    try:
        every = int(every)
    except (TypeError, ValueError):
        raise ValueError("'Every' has to be a whole number.") from None
    if not 1 <= every <= PHOTO_CHECK_MAX_EVERY[unit]:
        raise ValueError(f"Every 1 to {PHOTO_CHECK_MAX_EVERY[unit]} {UNIT_WORDS[unit][1]}.")
    if every_day:
        return {"unit": unit, "every": every, "times": max_times(unit, every), "every_day": True}
    try:
        times = int(times)
    except (TypeError, ValueError):
        raise ValueError("'Times in each period' has to be a whole number.") from None
    most = max_times(unit, every)
    if not 1 <= times <= most:
        raise ValueError(f"A period of {every} {UNIT_WORDS[unit][every != 1]} can ask for 1 to {most} photos "
                         f"(each on a different day).")
    if unit != MONTH and times == most:
        every_day = True  # every day of the period
    return {"unit": unit, "every": every, "times": times, "every_day": every_day}


def _clean_schedule(raw):
    if not isinstance(raw, dict):
        return None
    try:
        return make_schedule(raw.get("unit"), raw.get("every"), raw.get("times"), bool(raw.get("every_day")))
    except ValueError:
        return None


def describe_schedule(schedule):
    """'Every day', 'Every 2 weeks, 3 times (different days)', 'Every month, every day'"""
    unit, every = schedule["unit"], schedule["every"]
    period = f"Every {UNIT_WORDS[unit][0]}" if every == 1 else f"Every {every} {UNIT_WORDS[unit][1]}"
    if unit == DAY and every == 1:
        return "Every day"
    if schedule["every_day"]:
        return f"{period}, every day"
    times = schedule["times"]
    if times == 1:
        return f"{period}, once"
    return f"{period}, {'twice' if times == 2 else f'{times} times'} (different days)"


def period_containing(start, schedule, day):
    """(first day, last day) of the period that has `day`, for a schedule that started on `start`."""
    unit, every = schedule["unit"], schedule["every"]
    day = max(day, start)
    if unit == DAY:
        first = start + timedelta(days=(day - start).days // every * every)
        return first, first + timedelta(days=every - 1)
    if unit == WEEK:
        anchor = week_start(start)
        first = anchor + timedelta(days=(day - anchor).days // (7 * every) * 7 * every)
        return first, first + timedelta(days=7 * every - 1)
    anchor = date(start.year, start.month, 1)
    months = (day.year - anchor.year) * 12 + day.month - anchor.month
    first = add_months(anchor, months // every * every)
    return first, add_months(first, every) - timedelta(days=1)


def period_label(first, last):
    if first == last:
        return day_label(first)
    if first.day == 1 and last == add_months(first, 1) - timedelta(days=1):
        return f"{first:%B %Y}"
    return f"{day_label(first)} - {day_label(last)}"


def _end(last):
    """Midnight after the day `last` (a period's deadline when its check has no due time)."""
    return datetime.combine(last + timedelta(days=1), dtime.min)


# ── due times ──

DUE_TIME_FORMAT = re.compile(r"(\d{1,2})(?::(\d{2}))?\s*([ap])?\.?\s*m?\.?")


def _clean_due_time(raw):
    """A stored due time ("HH:MM") if it's a valid one, else None (midnight)."""
    if not isinstance(raw, str):
        return None
    match = re.fullmatch(r"(\d{2}):(\d{2})", raw)
    if not match:
        return None
    hour, minute = int(match.group(1)), int(match.group(2))
    return raw if 0 <= hour <= 23 and 0 <= minute <= 59 and (hour, minute) != (0, 0) else None


def parse_due_time(text):
    """What the user typed -> "HH:MM", or None when it's empty (midnight, the end of the day). '4pm', '4:30 PM',
    '16:30', '9 am' all work. Raises ValueError with a readable reason."""
    text = (text or "").strip().lower()
    if not text or text in ("midnight", "none"):
        return None
    match = DUE_TIME_FORMAT.fullmatch(text)
    if not match:
        raise ValueError("Write the due time like 4:00 PM, 4pm or 16:00 (or leave it empty for midnight).")
    hour, minute, half = int(match.group(1)), int(match.group(2) or 0), match.group(3)
    if half:
        if not 1 <= hour <= 12:
            raise ValueError("With AM/PM the hour is 1 to 12.")
        hour = hour % 12 + (12 if half == "p" else 0)
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("That isn't a time of day.")
    if (hour, minute) == (0, 0):
        raise ValueError("Leave the due time empty for midnight (the end of the last day).")
    return f"{hour:02d}:{minute:02d}"


def describe_due_time(due_time):
    """'4:00 PM', or 'midnight' for none."""
    if due_time is None:
        return "midnight"
    hour, minute = (int(x) for x in due_time.split(":"))
    return hour_label(hour, minute)


def alarm_window(check, first, last):
    """(alarm, last moment for the photo) if the period (first, last) is a day this check is the wake-up alarm's,
    else None."""
    alarm = check.get("alarm")
    return alarm.window_on(first, check["id"]) if alarm is not None and first == last else None


def is_alarm_check(check, now):
    """Whether the check is linked to the wake-up alarm (or was until today: today's alarm still counts)."""
    alarm = check.get("alarm")
    return alarm is not None and check["id"] in (alarm.check, alarm.check_on(now.date()))


def can_be_alarm(check):
    """Only a check that's due every single day can be the alarm's."""
    return check["schedule"]["unit"] == DAY and check["schedule"]["every"] == 1


def describe_due(check, now):
    """When the check's photos are due: its due time, or the wake-up alarm."""
    alarm = check.get("alarm")
    if alarm is None or alarm.check != check["id"]:
        return describe_due_time(check["due_time"])
    value = alarm.time_on(now.date() + timedelta(days=1))
    return "with the wake-up alarm" + (f" ({Alarm_Times.describe(value)})" if value else "")


def due_time_for(check, first):
    """The due time of the check's period that starts on `first`: the one in effect when that period began (the
    one it was made with for its first period). A change applies from the next period on."""
    begins = datetime.combine(first, dtime.min)
    due = check["due_times"][0][1]
    for at, value in check["due_times"][1:]:
        if at <= begins:
            due = value
    return due


def first_period(schedule, due_time, now):
    """(first, last) of the first period a check made now would have (the next one if today's deadline is over)."""
    check = {"due_times": [(now, due_time)], "segments": [(now.date(), schedule)]}
    first, last = period_containing(now.date(), schedule, now.date())
    if deadline(check, first, last) <= now:
        first, last = period_containing(now.date(), schedule, last + timedelta(days=1))
    return first, last


def deadline(check, first, last):
    """The moment the period (first, last) is over: its last day at the due time, or midnight after it. On a day the
    check is the wake-up alarm's, ALARM_PROOF_MINUTES after the alarm."""
    window = alarm_window(check, first, last)
    if window is not None:
        return window[1]
    due = due_time_for(check, first)
    if due is None:
        return _end(last)
    hour, minute = (int(x) for x in due.split(":"))
    return datetime.combine(last, dtime(hour, minute))


# ── the checks (from every machine's events) ──

def _all_events():
    by_id = {}
    for _, raw in Sync.read_all(Sync.PHOTO_CHECKS, LOCAL_EVENTS_PATH, {}):
        events = raw.get("events") if isinstance(raw, dict) else None
        for e in events if isinstance(events, list) else []:
            if isinstance(e, dict) and e.get("id") and e.get("check") and _parse(e.get("at")) is not None:
                by_id.setdefault(e["id"], e)
    return sorted(by_id.values(), key=lambda e: (_parse(e["at"]), e["id"]))


def _sample(raw):
    if isinstance(raw, dict) and raw.get("file") and raw.get("device"):
        return {"device": raw["device"], "file": raw["file"], "hash": raw.get("hash")}
    return None


def load_checks(include_deleted=False):
    """Every check, by number. Each is a dict: id, number, label ('#3'), name, created_at, beta (on now), beta_until,
    device, schedule (now), segments [(start day, schedule)], prompt, good_sample, bad_sample, sample_hashes,
    reveal_name, due_time (now: "HH:MM" or None = midnight), due_times [(from, due time)] (every value it had, oldest
    first), deleted_at, delete_in_beta, edits [(event, [changed: "schedule" / "prompt" / "due_time" / "name" / "beta"],
    free (in beta or in the first PHOTO_CHECK_FREE_EDIT_HOURS), old schedule, old due time)], readded_from, alarm
    (the Alarm_Times.Alarm if the check was ever linked to it, else None)."""
    alarm = Alarm_Times.load()
    links = [{"id": e["id"], "check": e["check"], "at": e["at"], "type": ALARM_LINKED, "from": first}
             for first, linked, e in alarm.links if linked is not None]
    checks = {}
    deleted_names = {}  # normalized name -> the check deleted with it
    for e in sorted(_all_events() + links, key=lambda e: (_parse(e["at"]), e["type"] == ALARM_LINKED)):
        cid, at, kind = e["check"], _parse(e["at"]), e.get("type")
        if kind == CREATED:
            schedule = _clean_schedule(e.get("schedule"))
            name = str(e.get("name") or "").strip()
            if cid in checks or schedule is None or not name:
                continue
            good, bad = _sample(e.get(GOOD)), _sample(e.get(BAD))
            checks[cid] = {
                "id": cid, "number": int(e.get("number") or 0), "name": name, "created_at": at,
                "beta": bool(e.get("beta")),
                "beta_until": at + timedelta(days=PHOTO_CHECK_BETA_DAYS) if e.get("beta") else at,
                "device": e.get("device"), "schedule": schedule, "segments": [(at.date(), schedule)],
                "prompt": str(e.get("prompt") or ""), GOOD: good, BAD: bad,
                "sample_hashes": {s["hash"] for s in (good, bad) if s and s.get("hash")},
                "reveal_name": e.get("reveal_name") is True, "deleted_at": None, "delete_in_beta": False, "edits": [],
                "due_time": _clean_due_time(e.get("due_time")), "due_times": [(at, _clean_due_time(e.get("due_time")))],
                "readded_from": deleted_names.get(normalize_name(name)),
                "alarm": alarm if alarm.ever_linked(cid) else None,
            }
            continue
        check = checks.get(cid)
        if check is None or check["deleted_at"] is not None:
            continue  # nothing changes a deleted check (or one whose "created" hasn't arrived yet)
        if kind == EDITED:
            changed, old_schedule, old_due = [], check["schedule"], check["due_time"]
            free = at < check["beta_until"] or at < free_edit_until(check)
            if at < free_edit_until(check):  # name and beta: only in the first hours (edit_check refuses them after)
                name = str(e.get("name") or "").strip()
                if name and name != check["name"]:
                    check["name"] = name
                    changed.append("name")
                if isinstance(e.get("beta"), bool) and e["beta"] != check["beta"]:
                    check["beta"] = e["beta"]  # on: from when it was made; off: it ends now
                    check["beta_until"] = (check["created_at"] + timedelta(days=PHOTO_CHECK_BETA_DAYS) if e["beta"]
                                           else at)
                    changed.append("beta")
            schedule = _clean_schedule(e.get("schedule"))
            if schedule is not None and schedule != check["schedule"]:
                check["schedule"] = schedule
                start = at.date()
                if check["segments"][-1][0] >= start:
                    check["segments"][-1] = (check["segments"][-1][0], schedule)
                else:
                    check["segments"].append((start, schedule))
                changed.append("schedule")
            prompt = str(e.get("prompt") or "")
            if prompt.strip() and prompt != check["prompt"]:
                check["prompt"] = prompt
                changed.append("prompt")
            for which in (GOOD, BAD):
                sample = _sample(e.get(which))
                if sample:
                    check[which] = sample
                    if sample.get("hash"):
                        check["sample_hashes"].add(sample["hash"])
            if isinstance(e.get("reveal_name"), bool):
                check["reveal_name"] = e["reveal_name"]
            if "due_time" in e:
                due = _clean_due_time(e.get("due_time"))
                if due != check["due_time"]:
                    check["due_time"] = due
                    check["due_times"].append((at, due))
                    changed.append("due_time")
            check["edits"].append((e, changed, free, old_schedule, old_due))
        elif kind == ALARM_LINKED:  # the alarm's time replaces its due time (and it has none if it's unlinked later)
            if check["due_time"] is not None:
                check["due_time"] = None
                check["due_times"].append((datetime.combine(e["from"], dtime.min), None))
        elif kind == DELETED:
            check["deleted_at"] = at
            check["delete_in_beta"] = at < check["beta_until"]
            check["delete_event"] = e
            deleted_names[normalize_name(check["name"])] = check
    result = sorted(checks.values(), key=lambda c: (c["number"], c["created_at"]))
    seen = set()
    for c in result:  # two checks made at once on two machines while offline can get the same number
        c["label"] = f"#{c['number']}" if c["number"] not in seen else f"#{c['number']}-{c['id'][:4]}"
        seen.add(c["number"])
    return result if include_deleted else [c for c in result if c["deleted_at"] is None]


def find_check(check_id, include_deleted=False):
    return next((c for c in load_checks(include_deleted) if c["id"] == check_id), None)


def in_beta(check, now):
    return now < check["beta_until"]


def free_edit_until(check):
    """Until when anything about the check can be changed for free, in beta or not."""
    return check["created_at"] + timedelta(hours=PHOTO_CHECK_FREE_EDIT_HOURS)


def in_free_edit(check, now):
    return now < free_edit_until(check)


def report_label(check):
    """How the friend's report calls a check: '#3', or its name in quotes if the user chose to show it."""
    return f"\"{check['name']}\"" if check.get("reveal_name") else check["label"]


def deletable_from(check):
    """When a check out of beta can be deleted."""
    created = check["created_at"]
    return datetime.combine(add_months(created.date(), PHOTO_CHECK_DELETE_AFTER_MONTHS), created.time())


def can_delete(check, now):
    """(allowed, reason it isn't)."""
    if is_alarm_check(check, now):
        return False, alarm_locked_text(check, "deleted")
    if in_beta(check, now):
        return True, ""
    allowed_at = deletable_from(check)
    if now < allowed_at:
        return False, (f"A check that isn't in beta can only be deleted {PHOTO_CHECK_DELETE_AFTER_MONTHS} month after "
                       f"it was made. Photo check {check['label']} can be deleted from "
                       f"{day_label(allowed_at.date())} {clock(allowed_at)} on.")
    return True, ""


def alarm_locked_text(check, what):
    if check["alarm"].check == check["id"]:
        return (f"Photo check {check['label']} is linked to your wake-up alarm, so it can't be {what}. Link the alarm to "
                f"another check first (Home > Alarm).")
    return (f"Photo check {check['label']} was linked to your wake-up alarm until today, and today's alarm still counts. "
            f"It can be {what} tomorrow.")


def sample_path(sample):
    """Where an example photo is (it may still be on its way from the other machine)."""
    if sample is None:
        return None
    if Sync.enabled():
        return os.path.join(Sync.path_for(sample["device"], Sync.PHOTO_CHECK_SAMPLES), sample["file"])
    return os.path.join(LOCAL_SAMPLES_DIR, sample["file"])


# ── periods ──

def periods(check, until_day):
    """[(first, last, schedule)] of every period that started by until_day and that's judged: periods a schedule
    change cut short, that hadn't ended when the check was deleted, or whose deadline had passed before the check
    was made (a due time earlier in the day than the moment it was made) aren't in it."""
    result = []
    segments = check["segments"]
    deleted_day = check["deleted_at"].date() if check["deleted_at"] else None
    for i, (start, schedule) in enumerate(segments):
        next_start = segments[i + 1][0] if i + 1 < len(segments) else None
        first, last = period_containing(start, schedule, start)
        while first <= until_day:
            if next_start is not None and last >= next_start:
                break
            if deleted_day is not None and last >= deleted_day:
                return result
            if deadline(check, first, last) > check["created_at"]:
                result.append((first, last, schedule))
            first, last = period_containing(start, schedule, last + timedelta(days=1))
    return result


def current_period(check, now):
    """(first, last, schedule) of the period photos go to now: the one with today in it, or once its deadline has
    passed (a due time earlier today), the next one."""
    start, schedule = check["segments"][-1]
    first, last = period_containing(start, schedule, now.date())
    if deadline(check, first, last) <= now:
        first, last = period_containing(start, schedule, last + timedelta(days=1))
    return first, last, schedule


def required(check, first, last, schedule):
    """Photos the period needs: `times`, but never more than the days it has from when the check was made."""
    days = (last - max(first, check["created_at"].date())).days + 1
    return days if schedule["every_day"] else min(schedule["times"], days)


def submissions():
    """Every machine's submissions, oldest first."""
    by_id = {}
    for _, raw in Sync.read_all(Sync.PHOTO_CHECK_SUBMISSIONS, LOCAL_SUBMISSIONS_PATH, {}):
        entries = raw.get("submissions") if isinstance(raw, dict) else None
        for s in entries if isinstance(entries, list) else []:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            old = by_id.get(s["id"])
            if old is None or STATUS_RANK.get(s.get("status"), 0) > STATUS_RANK.get(old.get("status"), 0):
                by_id[s["id"]] = s
    return sorted(by_id.values(), key=lambda s: str(s.get("submitted_at") or ""))


def period_result(check, first, last, schedule, subs):
    """{"approved": sorted days with an approved photo, "pending": days with one waiting for Claude,
    "required": photos needed, "done": bool}"""
    approved, pending = set(), set()
    end = deadline(check, first, last)
    window = alarm_window(check, first, last)
    for s in subs:
        if s.get("check") != check["id"]:
            continue
        taken, sent = _parse(s.get("taken_at")), _parse(s.get("submitted_at"))
        if taken is None or sent is None or sent >= end or taken >= end or taken < check["created_at"]:
            continue
        if not first <= taken.date() <= last or (window is not None and min(taken, sent) < window[0]):
            continue
        if s.get("status") == APPROVED:
            approved.add(taken.date())
        elif s.get("status") == PENDING:
            pending.add(taken.date())
    need = required(check, first, last, schedule)
    return {"approved": sorted(approved), "pending": sorted(pending - approved), "required": need,
            "done": len(approved) >= need}


def free_miss_reason(alarm):
    """Why a missed period (is_beta_period) isn't reported, for popups; alarm: whether it's a wake-up alarm day."""
    if alarm:
        return (f"It's one of the wake-up alarm's first {ALARM_GRACE_DAYS} mornings, so missing it isn't reported (time "
                f"to make sure Discord's notifications reach you).")
    return "It's in beta, so missing it isn't reported."


def is_beta_period(check, first, last):
    """Whether missing the period isn't a violation: it was still in beta at its deadline, or, for a wake-up alarm
    day (where the check's beta never counts), it's one of the alarm's first ALARM_GRACE_DAYS mornings."""
    if alarm_window(check, first, last) is not None:
        return check["alarm"].grace_on(first)
    return deadline(check, first, last) <= check["beta_until"]


def status(check, now, subs=None):
    """The check's current period for the GUI and the reminders: {"first", "last", "label", "required", "approved",
    "pending", "done", "needed" (still to send, pending ones counted as sent), "deadline" (the period's), "act_by"
    (the moment the next photo has to be in to still make it: midnight after its day, or the deadline for a photo
    on the last day; None when done), "alarm" (alarm_window), "window_from" (when the photo due at act_by could first be taken), "possible",
    "beta"}."""
    subs = submissions() if subs is None else subs
    today = now.date()
    first, last, schedule = current_period(check, now)
    result = period_result(check, first, last, schedule, subs)
    needed = max(0, result["required"] - len(result["approved"]) - len(result["pending"]))
    ends = deadline(check, first, last)
    act_by, possible = None, True
    if needed:
        used_today = today in result["approved"] or today in result["pending"]
        act_by_day = last - timedelta(days=needed - 1)
        possible = act_by_day >= max(first, today + timedelta(days=1) if used_today else today)
        act_by = ends if act_by_day == last else _end(act_by_day)
    alarm = alarm_window(check, first, last)
    window_from = max(alarm[0] if alarm else datetime.combine(first, dtime.min), check["created_at"])
    return dict(result, first=first, last=last, label=period_label(first, last), needed=needed, act_by=act_by,
                deadline=ends, alarm=alarm, window_from=window_from, possible=possible, beta=is_beta_period(check, first, last),
                schedule=schedule)


# ── making, changing and deleting checks (the GUI) ──

def prompt_problem(prompt):
    """A readable reason the prompt can't be used as it is (length), or None."""
    n = len((prompt or "").strip())
    if n < PHOTO_CHECK_PROMPT_MIN_CHARS:
        return f"The prompt is {n} characters; it needs at least {PHOTO_CHECK_PROMPT_MIN_CHARS}."
    if n > PHOTO_CHECK_PROMPT_MAX_CHARS:
        return f"The prompt is {n} characters; it can have at most {PHOTO_CHECK_PROMPT_MAX_CHARS}."
    return None


def name_status(name, renaming=None):
    """(problem or None, the deleted check it re-adds or None) for a new check's name, or for `renaming` (a check)'s
    new name: a deleted check's name is refused for a rename (re-adding it is only for a new check, and reported)."""
    name = (name or "").strip()
    if not name:
        return "Give the check a name.", None
    if len(name) > PHOTO_CHECK_NAME_MAX_CHARS:
        return f"The name can have at most {PHOTO_CHECK_NAME_MAX_CHARS} characters.", None
    key = normalize_name(name)
    if not key:
        return "The name needs at least one letter or number.", None
    readded = None
    for c in load_checks(include_deleted=True):
        if renaming is not None and c["id"] == renaming["id"]:
            continue
        if normalize_name(c["name"]) == key:
            if c["deleted_at"] is None:
                return f"There's already a check with this name (photo check {c['label']}).", None
            if renaming is not None:
                return f"A deleted check had this name (photo check {c['label']}). Pick another one.", None
            readded = c
    return None, readded


def check_sample(path):
    """Raises Photos.PhotoError if the file can't be an example photo (JPEG only)."""
    Photos.open_jpeg(path)


def _store_sample(path, number, which, now):
    os.makedirs(SAMPLES_DIR, exist_ok=True)
    Photos.open_jpeg(path)
    digest = Photos.file_hash(path)
    name = f"check{number}_{'good' if which == GOOD else 'bad'}_sample_{now:%Y%m%d_%H%M%S}.jpg"
    shutil.copy2(path, os.path.join(SAMPLES_DIR, name))
    return {"device": Sync.DEVICE if Sync.enabled() else DEVICE, "file": name, "hash": digest}


def _write_event(event):
    with locked(EVENTS_PATH):
        data = read_json(EVENTS_PATH, {})
        events = data.get("events") if isinstance(data.get("events"), list) else []
        events.append(event)
        data["events"] = events
        write_json(EVENTS_PATH, data)


def create_check(name, schedule, beta, prompt, good_path, bad_path, now=None, reveal_name=False, due_time=None):
    """Make a check (after the GUI had Claude approve the prompt and the example photos). due_time: "HH:MM" (see
    parse_due_time) or None for midnight. Returns the new check's id. Raises ValueError (or Photos.PhotoError) with a
    readable reason."""
    now = now or datetime.now()
    name = (name or "").strip()
    problem, readded = name_status(name)
    if problem:
        raise ValueError(problem)
    schedule = make_schedule(schedule["unit"], schedule["every"], schedule["times"], schedule.get("every_day"))
    problem = prompt_problem(prompt)
    if problem:
        raise ValueError(problem)
    if due_time is not None and _clean_due_time(due_time) is None:
        raise ValueError("That due time isn't valid.")
    number = max([c["number"] for c in load_checks(include_deleted=True)] or [0]) + 1
    good = _store_sample(good_path, number, GOOD, now)
    bad = _store_sample(bad_path, number, BAD, now)
    check_id = uuid.uuid4().hex
    _write_event({"id": uuid.uuid4().hex, "check": check_id, "type": CREATED, "at": _iso(now), "device": DEVICE,
                  "name": name, "number": number, "beta": bool(beta), "schedule": schedule,
                  "prompt": prompt.strip(), GOOD: good, BAD: bad, "reveal_name": bool(reveal_name),
                  "due_time": due_time})
    log(f"photo check #{number} made ({describe_schedule(schedule)}, due {describe_due_time(due_time)}"
        f"{', beta' if beta else ''}"
        f"{', name shown in the report' if reveal_name else ''}"
        f"{'; re-adds a deleted name' if readded else ''})")
    return check_id


def edit_costs(check, now):
    """Whether changing this check's schedule, prompt or due time now goes in the friend's report."""
    return not in_beta(check, now) and not in_free_edit(check, now)


KEEP = object()  # edit_check's due_time: leave it as it is


def edit_check(check_id, schedule=None, prompt=None, good_path=None, bad_path=None, now=None, reveal_name=None,
               due_time=KEEP, name=None, beta=None):
    """Change a check. due_time: "HH:MM", None (back to midnight) or KEEP. name / beta: only in the first
    PHOTO_CHECK_FREE_EDIT_HOURS (None: unchanged). Returns the list of changes that go in the friend's report (out
    of beta and past the first hours: "schedule", "prompt", "due_time"; showing or hiding the name is always free).
    Raises ValueError with a readable reason."""
    now = now or datetime.now()
    check = find_check(check_id)
    if check is None:
        raise ValueError("That check doesn't exist anymore.")
    event = {"id": uuid.uuid4().hex, "check": check_id, "type": EDITED, "at": _iso(now), "device": DEVICE}
    changed, free_only = [], []
    too_late = (f"can only be changed in the first {PHOTO_CHECK_FREE_EDIT_HOURS} hours after the check was made "
                f"(until {day_label(free_edit_until(check).date())} {clock(free_edit_until(check))})")
    if name is not None and name.strip() != check["name"]:
        if not in_free_edit(check, now):
            raise ValueError(f"The name {too_late}.")
        problem, _ = name_status(name, renaming=check)
        if problem:
            raise ValueError(problem)
        event["name"] = name.strip()
        free_only.append("name")
    if beta is not None and bool(beta) != check["beta"]:
        if not in_free_edit(check, now):
            raise ValueError(f"Whether it's in beta {too_late}.")
        event["beta"] = bool(beta)
        free_only.append("beta on" if beta else "beta off")
    if is_alarm_check(check, now):
        if schedule is not None and _clean_schedule(schedule) != check["schedule"]:
            raise ValueError(alarm_locked_text(check, "given another schedule"))
        if due_time is not KEEP and due_time != check["due_time"]:
            raise ValueError(alarm_locked_text(check, "given a due time"))
    if schedule is not None:
        schedule = make_schedule(schedule["unit"], schedule["every"], schedule["times"], schedule.get("every_day"))
        if schedule != check["schedule"]:
            event["schedule"] = schedule
            changed.append("schedule")
    if prompt is not None and prompt.strip() != check["prompt"].strip():
        problem = prompt_problem(prompt)
        if problem:
            raise ValueError(problem)
        event["prompt"] = prompt.strip()
        changed.append("prompt")
    if due_time is not KEEP and due_time != check["due_time"]:
        if due_time is not None and _clean_due_time(due_time) is None:
            raise ValueError("That due time isn't valid.")
        event["due_time"] = due_time
        changed.append("due_time")
    if good_path:
        event[GOOD] = _store_sample(good_path, check["number"], GOOD, now)
    if bad_path:
        event[BAD] = _store_sample(bad_path, check["number"], BAD, now)
    reveal = reveal_name is not None and bool(reveal_name) != check["reveal_name"]
    if reveal:
        event["reveal_name"] = bool(reveal_name)
    if not changed and not free_only and not good_path and not bad_path and not reveal:
        raise ValueError("Nothing was changed.")
    _write_event(event)
    what = [c.replace("_", " ") for c in changed] + free_only + (["example photos"] if good_path or bad_path else [])
    if reveal:
        what.append("name shown in the report" if reveal_name else "name hidden in the report")
    when = (", in beta" if in_beta(check, now) else "") + (", in its first hours" if in_free_edit(check, now) else "")
    log(f"photo check {check['label']} edited ({', '.join(what)}{when})")
    return changed if edit_costs(check, now) else []


def set_reveal_name(check_id, reveal, now=None):
    """Show (True) or hide the check's name in the friend's report. Free, any time; already so = nothing written.
    Raises ValueError if the check doesn't exist anymore."""
    check = find_check(check_id)
    if check is None:
        raise ValueError("That check doesn't exist anymore.")
    if check["reveal_name"] != bool(reveal):
        edit_check(check_id, reveal_name=bool(reveal), now=now)


def delete_check(check_id, now=None):
    """Delete a check (a violation either way). Raises ValueError if it can't be deleted yet."""
    now = now or datetime.now()
    check = find_check(check_id)
    if check is None:
        raise ValueError("That check doesn't exist anymore.")
    allowed, reason = can_delete(check, now)
    if not allowed:
        raise ValueError(reason)
    _write_event({"id": uuid.uuid4().hex, "check": check_id, "type": DELETED, "at": _iso(now), "device": DEVICE})
    log(f"photo check {check['label']} deleted")


# ── sending a photo ──

def _record(entry):
    with locked(SUBMISSIONS_PATH):
        data = read_json(SUBMISSIONS_PATH, {})
        entries = data.get("submissions") if isinstance(data.get("submissions"), list) else []
        entries.append(entry)
        data["submissions"] = entries
        write_json(SUBMISSIONS_PATH, data)


def _update(entry_id, update):
    with locked(SUBMISSIONS_PATH):
        data = read_json(SUBMISSIONS_PATH, {})
        for entry in data.get("submissions", []) if isinstance(data.get("submissions"), list) else []:
            if isinstance(entry, dict) and entry.get("id") == entry_id:
                entry.update(update)
                entry["tries"] = int(entry.get("tries", 1)) + 1
        write_json(SUBMISSIONS_PATH, data)


def used_hashes(checks=None, subs=None):
    """Fingerprints that can't be sent: every photo sent before (any check, any machine) and every example photo."""
    checks = load_checks(include_deleted=True) if checks is None else checks
    subs = submissions() if subs is None else subs
    used = {s["hash"] for s in subs if s.get("hash")}
    for c in checks:
        used |= c["sample_hashes"]
    return used


def _drop_pending_copy(name):
    if name:
        try:
            os.remove(os.path.join(PENDING_DIR, name))
        except OSError:
            pass


def _apply(entry, verdict):
    entry.update(status=APPROVED if verdict.approved else REJECTED, reason=verdict.reason,
                 confidence=verdict.fields.get("confidence"), checked_at=_iso(datetime.now()), pending_file=None)


def _ask(check, path, ask):
    return ask(path, check["name"], check["prompt"])


def submit_photo(check_id, path, now=None, check_fn=None):
    """Send a photo for a check. Returns (status, message): APPROVED / REJECTED / PENDING, or "error" when it
    wasn't sent at all (wrong file, no date, wrong period, already used, no API key). Blocks for Claude (seconds).
    `check_fn` replaces Claude_Vision.check_photo (tests)."""
    now = now or datetime.now()
    ask = check_fn or Claude_Vision.check_photo
    checks = load_checks(include_deleted=True)
    check = next((c for c in checks if c["id"] == check_id and c["deleted_at"] is None), None)
    if check is None:
        return "error", "That check doesn't exist anymore."
    try:
        image = Photos.open_jpeg(path)
        taken = Photos.datetime_taken(path, image)
        image.close()
        digest = Photos.file_hash(path)
    except Photos.PhotoError as e:
        return "error", str(e)
    if taken is None:
        return "error", NO_DATE_TEXT
    if taken > now + timedelta(minutes=PHOTO_CHECK_FUTURE_SLACK_MINUTES):
        return "error", (f"This photo's date ({day_label(taken.date())} {clock(taken)}) is in the future. Check the "
                         f"date and time on your phone and on this PC.")
    if taken < check["created_at"]:
        return "error", (f"This photo was taken {day_label(taken.date())} {clock(taken)}, before photo check "
                         f"{check['label']} was made. Only photos taken after that count.")
    subs = submissions()
    first, last, schedule = current_period(check, now)
    label = period_label(first, last)
    window = alarm_window(check, first, last)
    if window is not None and taken < window[0]:
        return "error", (f"Photo check {check['label']} is your wake-up alarm: its photo has to be taken and sent "
                         f"between the alarm and {ALARM_PROOF_MINUTES} minutes after it, the next one "
                         f"{day_label(first)} from {clock(window[0])} to {clock(window[1])}. This one was taken "
                         f"{day_label(taken.date())} {clock(taken)}.")
    if taken.date() < first:
        return "error", (f"This photo was taken {day_label(taken.date())}, before this period ({label}). A photo "
                         f"only counts for the period it was taken in, sent before that period's deadline "
                         f"({when_text(deadline(check, first, last), now.date())} for this one); late photos don't "
                         f"count.")
    if taken >= deadline(check, first, last):
        return "error", (f"This photo was taken {day_label(taken.date())} {clock(taken)}, after this period's "
                         f"deadline. Late photos don't count.")
    if digest in used_hashes(checks, subs):
        return "error", ("This exact photo was already sent (or it's a check's example photo). Every photo can be "
                         "used only once.")
    result = period_result(check, first, last, schedule, subs)
    if result["done"]:
        return "error", (f"Photo check {check['label']} ({check['name']}) is already done for {label} "
                         f"({len(result['approved'])} of {result['required']} approved).")
    if taken.date() in result["approved"] or taken.date() in result["pending"]:
        return "error", (f"There's already a photo taken {day_label(taken.date())} for this period. Each photo has to "
                         f"be taken on a different day.")

    copy_name = _pending_name(now)
    try:
        os.makedirs(PENDING_DIR, exist_ok=True)
        shutil.copy2(path, os.path.join(PENDING_DIR, copy_name))
    except OSError as e:
        return "error", f"Couldn't read the photo ({type(e).__name__})."
    entry = {"id": uuid.uuid4().hex, "check": check_id, "device": DEVICE, "submitted_at": _iso(now),
             "taken_at": _iso(taken), "hash": digest, "status": PENDING, "reason": "", "confidence": None,
             "checked_at": None, "tries": 1, "pending_file": copy_name}
    try:
        verdict = _check_copy(check, entry, ask)
    except Claude_Vision.VisionError as e:  # not temporary: nothing was sent
        return "error", f"{e}\n\nThe photo wasn't sent. Fix that and send it again."
    if verdict is None:
        return PENDING, (f"{entry['reason']}\n\nThe photo counts as sent at {clock(now)}; the tracker asks Claude again "
                         f"every {VISION_RETRY_SECONDS // 60} minutes (on this computer, keep it on).")
    if verdict.approved:
        have = len(result["approved"]) + 1
        progress = (f"{label} is done." if have >= result["required"] else
                    f"{have} of {result['required']} for {label}; the next one has to be taken on a different day.")
        return APPROVED, f"Approved for {check['name']}. {verdict.reason}\n\n{progress}"
    return REJECTED, (f"Not accepted for {check['name']}: {verdict.reason}\n\nThis photo can't be sent again; send "
                      f"a new one.")


def _pending_name(now):
    return f"{now:%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}.jpg"


def _check_copy(check, entry, ask, keep_always=False):
    """Have Claude check the copy in the pending folder and record the answer. Returns the verdict, or None if Claude
    couldn't answer now (recorded as pending, entry["reason"] says why). Raises VisionError, with nothing recorded, for a
    problem that won't fix itself (keep_always: that's recorded as pending too)."""
    try:
        verdict = _ask(check, os.path.join(PENDING_DIR, entry["pending_file"]), ask)
    except Claude_Vision.VisionError as e:
        if not e.temporary and not keep_always:
            _drop_pending_copy(entry["pending_file"])
            raise
        entry["reason"] = str(e)
        _record(entry)
        log(f"photo check {check['label']}: photo saved, Claude check pending: {e}")
        return None
    copy_name = entry["pending_file"]
    _apply(entry, verdict)
    _drop_pending_copy(copy_name)
    _record(entry)
    log(f"photo check {check['label']}: photo {entry['status']} (confidence {entry['confidence']})")
    return verdict


def submit_alarm_photo(check_id, data, sent_at, source_id, check_fn=None):
    """A photo DMed to the bot for the wake-up alarm: `data` its bytes, sent_at Discord's time for the message,
    source_id the attachment's id (the same one again does nothing). Returns (status, message) like submit_photo,
    the message being for a DM (no check names), or (None, "") when there's nothing to say. Blocks for Claude."""
    ask = check_fn or Claude_Vision.check_photo
    checks = load_checks(include_deleted=True)
    check = next((c for c in checks if c["id"] == check_id and c["deleted_at"] is None), None)
    window = alarm_window(check, sent_at.date(), sent_at.date()) if check is not None else None
    if window is None:
        return None, ""
    day, label = sent_at.date(), f"photo check {check['label']}"
    until = f"You have until {clock(window[1])}."
    if sent_at < window[0]:
        return "error", (f"Too early: the photo for {label} only counts from {clock(window[0])} (your alarm) to "
                         f"{clock(window[1])}. Send a new one then.")
    if sent_at >= window[1]:
        return "error", f"Too late: the photo for {label} had to be here before {clock(window[1])}."
    subs = submissions()
    entry_id = f"{DISCORD}-{source_id}"
    if any(s["id"] == entry_id for s in subs):
        return None, ""
    schedule = next((s for f, l, s in periods(check, day) if f == day and l == day), check["schedule"])
    if period_result(check, day, day, schedule, subs)["done"]:
        return None, ""
    digest = hashlib.sha256(data).hexdigest()
    if digest in used_hashes(checks, subs):
        return "error", f"This exact photo was already sent (or it's an example photo). Take a new one. {until}"
    copy_name = _pending_name(sent_at)
    path = os.path.join(PENDING_DIR, copy_name)
    os.makedirs(PENDING_DIR, exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)
    try:
        image = Photos.open_image(path)
        has_date = Photos.datetime_taken(path, image) is not None
        image.close()
    except Photos.PhotoError:
        _drop_pending_copy(copy_name)
        return "error", f"That file can't be opened as a photo. {Photos.IPHONE_HINT} {until}"
    log(f"photo check {check['label']}: a photo came in on Discord ({'with' if has_date else 'without'} its EXIF date)")
    entry = {"id": entry_id, "check": check_id, "device": DEVICE, "submitted_at": _iso(sent_at),
             "taken_at": _iso(sent_at), "hash": digest, "status": PENDING, "reason": "", "confidence": None,
             "checked_at": None, "tries": 1, "pending_file": copy_name, "source": DISCORD}
    verdict = _check_copy(check, entry, ask, keep_always=True)  # sent in time: a problem here isn't the photo's fault
    if verdict is None:
        return PENDING, (f"Got it, sent in time at {clock(sent_at)}, but Claude couldn't check it yet ({entry['reason']}) "
                         f"It's tried again every {VISION_RETRY_SECONDS // 60} minutes.")
    if verdict.approved:
        return APPROVED, f"Approved, {label} is done for today. {verdict.reason}"
    return REJECTED, f"Not accepted: {verdict.reason}\nSend a new photo. {until}"


def retry_pending(now=None, check_fn=None, tell_discord=None):
    """Ask Claude again about this machine's photos it couldn't check yet (each at most every VISION_RETRY_SECONDS).
    Returns [(status, message)] for the ones that got an answer; tell_discord(message without names) is called for the
    ones that came in on Discord."""
    now = now or datetime.now()
    ask = check_fn or Claude_Vision.check_photo
    own = read_json(SUBMISSIONS_PATH, {}).get("submissions", [])
    due = [s for s in own if isinstance(s, dict) and s.get("status") == PENDING and
           (now - (_parse(s.get("checked_at")) or _parse(s.get("submitted_at")) or now)).total_seconds()
           >= VISION_RETRY_SECONDS]
    if not due:
        return []
    checks = {c["id"]: c for c in load_checks(include_deleted=True)}
    results = []
    for s in due:
        check = checks.get(s.get("check"))
        sent = _parse(s.get("submitted_at"))
        what = f"The photo you sent at {clock(sent) if sent else '?'} for {check['name'] if check else 'a check'}"
        path = os.path.join(PENDING_DIR, s.get("pending_file") or "")
        update = {"checked_at": _iso(datetime.now())}
        if check is None or not s.get("pending_file") or not os.path.isfile(path):
            update.update(status=REJECTED, pending_file=None,
                          reason="Its check was deleted." if check is None else "The saved copy of the photo is gone.")
            results.append((REJECTED, f"{what} couldn't be checked: {update['reason']}"))
        else:
            try:
                verdict = _ask(check, path, ask)
            except Claude_Vision.VisionError as e:
                update["reason"] = str(e)
                if not e.temporary:
                    update.update(status=REJECTED, pending_file=None)
                    results.append((REJECTED, f"{what} couldn't be checked: {e}"))
            else:
                _apply(update, verdict)
                results.append((update["status"], f"{what} was "
                                                  f"{'approved' if verdict.approved else 'not accepted'}: {verdict.reason}"))
        if s.get("source") == DISCORD and update.get("status") in (APPROVED, REJECTED) and tell_discord is not None:
            tell_discord(f"The photo you sent at {clock(sent) if sent else '?'} was "
                         f"{'approved' if update['status'] == APPROVED else 'not accepted'}: {update['reason']}")
        _update(s["id"], update)
        if update.get("status") in (APPROVED, REJECTED):
            _drop_pending_copy(s.get("pending_file"))
    return results


def cleanup(now=None):
    """This machine's example photos no check uses anymore (replaced, or the check deleted), and stray copies in the
    pending folder. Only files old enough that they can't be in the middle of being saved."""
    now = now or datetime.now()
    used = set()
    for c in load_checks(include_deleted=True):
        if c["deleted_at"] is None:
            used |= {s["file"] for s in (c[GOOD], c[BAD]) if s}
    pending = {s.get("pending_file") for s in read_json(SUBMISSIONS_PATH, {}).get("submissions", [])
               if isinstance(s, dict) and s.get("status") == PENDING}
    removed = 0
    for folder, keep, age in ((SAMPLES_DIR, used, SAMPLE_CLEANUP_AGE_SECONDS),
                              (PENDING_DIR, pending, PENDING_CLEANUP_AGE_SECONDS)):
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            try:
                if name in keep or not os.path.isfile(path) or now.timestamp() - os.path.getmtime(path) < age:
                    continue
                os.remove(path)
                removed += 1
            except OSError:
                continue
    if removed:
        log(f"photo checks: removed {removed} photo file{'s' if removed != 1 else ''} nothing uses anymore")
    return removed


# ── judging (the tracker, on the lead machine) ──

def period_key(check, first, last):
    return f"{KEY_PREFIX}{check['id']}-{first.isoformat()}-{last.isoformat()}"


def _period_text(check, first, last, result):
    label = period_label(first, last)
    window = alarm_window(check, first, last)
    if window is not None:
        return (f"{label}: I didn't prove I was up for my {clock(window[0])} alarm (photo check {report_label(check)}: "
                f"no approved photo by {clock(window[1])})")
    if result["required"] == 1:
        return f"Photo check {report_label(check)}: no approved photo for {label}"
    have = len(result["approved"])
    return (f"Photo check {report_label(check)}: {have} of {result['required']} approved photos for {label} "
            f"(each on a different day)")


def judge(now=None):
    """Record the violations of every finished period and every costly change (see the top of this file). Repeats
    are no-ops. Returns [(check, first, last)] for beta periods that were missed (not violations, for a popup)."""
    now = now or datetime.now()
    oldest = now.date() - timedelta(days=JUDGE_LOOKBACK_DAYS)
    judged_until = now - timedelta(seconds=DAY_JUDGE_DELAY_SECONDS)  # a period is judged this long after its deadline
    subs = submissions()
    beta_misses = []
    for check in load_checks(include_deleted=True):
        for first, last, schedule in periods(check, judged_until.date()):
            ends = deadline(check, first, last)
            if ends > judged_until or last < oldest:
                continue
            if alarm_window(check, first, last) is not None and not Alarm_Times.read_past(ends, now):
                continue  # its photo may be on Discord, not read yet (the PC was asleep, offline, ...)
            result = period_result(check, first, last, schedule, subs)
            if result["done"] or result["pending"]:
                continue
            if is_beta_period(check, first, last):
                beta_misses.append((check, first, last))
                continue
            section = Violations.ALARM if alarm_window(check, first, last) is not None else Violations.PHOTO_CHECK
            Violations.record(section, period_key(check, first, last),
                              _period_text(check, first, last, result), ends, day=last, now=now)
        for key, text, at in change_violations(check, oldest):
            Violations.record(Violations.PHOTO_CHECK, key, text, at, now=now)
    return beta_misses


def change_violations(check, oldest=None):
    """[(key, text, when)] of the check's costly changes (schedule / prompt / due time edits out of beta and past its
    first PHOTO_CHECK_FREE_EDIT_HOURS, its delete, re-adding a deleted name), from `oldest` (a date) on. The text uses
    the check's current report_label."""
    label = report_label(check)
    found = []
    for event, changed, free, old_schedule, old_due in check["edits"]:
        at = _parse(event["at"])
        if free or (oldest is not None and at.date() < oldest):
            continue
        if "schedule" in changed:
            new = _clean_schedule(event.get("schedule"))
            found.append((f"{KEY_PREFIX}schedule-{event['id']}",
                          f"I changed the schedule of photo check {label} (from \"{describe_schedule(old_schedule)}\" "
                          f"to \"{describe_schedule(new)}\")", at))
        if "prompt" in changed:
            found.append((f"{KEY_PREFIX}prompt-{event['id']}",
                          f"I changed what photo check {label} asks for (its instructions for the AI)", at))
        if "due_time" in changed:
            new_due = _clean_due_time(event.get("due_time"))
            found.append((f"{KEY_PREFIX}due-time-{event['id']}",
                          f"I changed the due time of photo check {label} (from {describe_due_time(old_due)} to "
                          f"{describe_due_time(new_due)})", at))
    if check["deleted_at"] is not None and (oldest is None or check["deleted_at"].date() >= oldest):
        found.append((f"{KEY_PREFIX}deleted-{check['id']}",
                      f"I deleted photo check {label}" + (" (it was in its trial period)"
                                                          if check["delete_in_beta"] else ""), check["deleted_at"]))
    old = check["readded_from"]
    if old is not None and (oldest is None or check["created_at"].date() >= oldest):
        found.append((f"{KEY_PREFIX}readded-{check['id']}",
                      f"I made photo check {label} again after deleting it (it was photo check {old['label']})",
                      check["created_at"]))
    return found


def recheck(violation, now):
    """The last check before the friend's report (Violations.py): does a missed period still hold with the newest
    data from both machines? Its (maybe updated) text, None if it doesn't hold anymore. Any other photo check
    violation keeps holding, its text rewritten with the check's current report_label (the name may have been shown
    or hidden since it was recorded)."""
    key = violation.get("key", "")
    match = PERIOD_KEY.fullmatch(key)
    if not match:
        for check in load_checks(include_deleted=True):
            for k, text, _ in change_violations(check):
                if k == key:
                    return text
        return violation.get("text")
    check = find_check(match.group(1), include_deleted=True)
    if check is None:
        return violation.get("text")
    first, last = date.fromisoformat(match.group(2)), date.fromisoformat(match.group(3))
    period = next((p for p in periods(check, last) if p[0] == first and p[1] == last), None)
    if period is None:
        return violation.get("text")
    if is_beta_period(check, first, last):
        return None  # beta was turned on in the check's first hours: as if it had been made in beta
    result = period_result(check, first, last, period[2], submissions())
    if result["done"]:
        return None
    return _period_text(check, first, last, result)


# ── reminders (the tracker's popups) ──

def reminder_level(hours_left, window_hours):
    """The reminder mark the time left has reached (the smallest of PHOTO_CHECK_REMINDER_HOURS at or above it), or
    None before the first one. A mark only counts when the photo could be taken for longer than that before it's due
    (window_hours): the day-before reminder only when there's more than a day to take it, and no 2-hour reminder for
    a daily check due at 1:30 AM (it would come before the day the photo can be taken)."""
    marks = [h for h in PHOTO_CHECK_REMINDER_HOURS if h < window_hours and hours_left <= h]
    return min(marks) if marks else None


def reminders(now, subs=None):
    """[(check, status, level)] for every check whose period still needs photos and has reached a reminder mark
    (level None for a period that can't be met anymore)."""
    subs = submissions() if subs is None else subs
    due = []
    for check in load_checks():
        st = status(check, now, subs)
        if not st["needed"]:
            continue
        if not st["possible"]:
            due.append((check, st, None))
            continue
        level = reminder_level((st["act_by"] - now).total_seconds() / 3600,
                               (st["act_by"] - st["window_from"]).total_seconds() / 3600)
        if level is not None:
            due.append((check, st, level))
    return due


def describe_need(check, st, now):
    """One line on what the check's current period still needs, e.g. 'needs 1 more photo by 11:59 PM'."""
    if st["done"]:
        return f"done for {st['label']}"
    if not st["needed"]:
        return f"waiting for Claude ({st['label']})"
    photos = f"{st['needed']} more photo{'s' if st['needed'] != 1 else ''}"
    if not st["possible"]:
        return f"needs {photos} for {st['label']}, on different days: not enough days left"
    return f"needs {photos} for {st['label']}, the next one by {when_text(st['act_by'], now.date())}"


def _hours(h):
    return f"{h:g} hour{'s' if h != 1 else ''}"


def rules_text():
    """Everything about photo checks, for the GUI's "i" button."""
    beta, months = PHOTO_CHECK_BETA_DAYS, PHOTO_CHECK_DELETE_AFTER_MONTHS
    return f"""What a photo check is
A photo check is something you have to prove on a schedule with a photo from your phone that Claude (Anthropic's AI, Sonnet) looks at: going to the library, walking on the treadmill, the gym, meal prep, anything. A check is a name, a schedule, a prompt (what Claude looks for) and two example photos. It only works if Claude can answer yes or no about one photo: "is this clearly a library?", "does the treadmill's display show at least 20 minutes?".

Schedules
- Every 1 to {PHOTO_CHECK_MAX_EVERY[DAY]} days, 1 to {PHOTO_CHECK_MAX_EVERY[WEEK]} weeks, or 1 to {PHOTO_CHECK_MAX_EVERY[MONTH]} months, and how many photos each period needs (1 by default).
- Weeks are Sunday to Saturday. Months are the 1st to the last day. A day ends at midnight.
- Every photo in a period has to be taken on a different day, so a week can ask for at most 7, and a month for at most {PHOTO_CHECK_MONTH_MAX_TIMES} (or "every day").
- Due time (optional): the time of day a period's last photo is due, on the period's last day (for a weekly check due at 4:00 PM, Saturday at 4:00 PM). Without one it's midnight at the end of that day. Photos for the other days only have to be taken on their own day.
- A missed period is judged at its due time, not at midnight: one missed at 7 AM goes in that morning's 9 AM report, one missed at 4 PM in the next morning's.
- A new check starts right away: the day (daily), week (weekly) or month (monthly) it's made in is its first period. A weekly check made on a Thursday has 3 days in its first week. If that first period has fewer days left than photos it needs, it needs one photo every day that's left.

Sending a photo
- Use the "Send photo..." button next to the check, or the "Choose photo..." button on a reminder.
- JPEG (.jpg) photos only. iPhones take HEIC photos unless you set Settings > Camera > Formats > Most Compatible; HEIC photos are always refused.
- The photo has to have its original date in it (EXIF). Screenshots, edited photos and copies saved from messaging apps usually don't, and get refused. Copy the original from your phone.
- It has to be taken in the check's current period, after the check was made, and sent before the period's due time. A photo sent late doesn't count, and the missed period is still a violation.
- Each photo can be used only once (for any check), and a check's example photos can't be sent as proof.
- Claude has to pass it and be at least {PHOTO_CHECK_MIN_CONFIDENCE}% sure. Its reason is shown either way. If Claude can't be reached (offline), the photo counts as sent and is checked again later by the computer it was sent from.
- Proof photos aren't kept, only Claude's answer.

Missing a check
- A period that ends without enough approved photos goes in your friend's 9 AM report: one violation per missed period (2 photos needed and 1 sent is still one violation).
- The report calls a check by its number (photo check #3), unless you chose to show its name (see below).
- The free pass doesn't apply to photo checks; it's only for daily work goals.
- You're reminded with a popup {_hours(min(PHOTO_CHECK_REMINDER_HOURS))} before the next photo is due, and, when there's more than a day to take it, also {_hours(max(PHOTO_CHECK_REMINDER_HOURS))} before (the day before).

The wake-up alarm (Home > Alarm)
- One check that's due every day can be linked to your wake-up alarm. From the next day on, its photo has to be sent within {ALARM_PROOF_MINUTES} minutes of the alarm, every day; a missed one goes in your friend's report, even in beta. Only the first {ALARM_GRACE_DAYS} mornings after you turn the alarm on are free, so you can make sure Discord's notifications reach you.
- The bot asks you for tomorrow's alarm on Discord in the evening. Without an answer by midnight, the last alarm time stays. Nothing changes a morning's alarm after midnight.
- Send the photo to the bot on Discord (that's what counts as when it was taken), or here with its original date in it.
- Linking wipes the check's own due time. While it's linked, its schedule and due time can't be changed and it can't be deleted; you can link another check instead.

Showing a check's name in the report
- By default your friend's report never says what a check is, only its number: "photo check #3".
- Tick "Show name in report" (when you make the check, or next to it on the checks screen any time) and the report uses its name instead: "photo check "Check the Stream"".
- Turning it on or off is free, and the next report uses whatever it's set to then, even for violations recorded before you changed it.

Beta
- A check can start in beta. It stays in beta for {beta} days and then becomes a normal check on its own.
- In beta, missing it isn't reported and changing it is free. Deleting it is still reported.

Changing and deleting
- For the first {PHOTO_CHECK_FREE_EDIT_HOURS} hours after you make a check, changing it is free, in beta or not, so a mistake can be fixed: its schedule, due time, prompt and example photos, and (only in those hours) its name and whether it's in beta. A new name has to pass the prompt and example photo tests again. Beta turned on counts from when the check was made; turned off, it ends right then. A change still takes effect the way it says below (a new schedule starts that day, a new due time the next period); it just isn't reported. Deleting is still reported.
- After that, changing a check's schedule goes in your friend's report (unless it's in beta). The new schedule starts the day you change it (that day's period is its first), and the period it cut short isn't judged.
- Changing its due time goes in your friend's report too, and the new due time only applies from the next period on (the period you change it in keeps its old one).
- Changing its prompt goes in your friend's report too, and the new prompt has to pass Claude's review and the example photo test again. You can replace the example photos on the same screen (the old ones are deleted).
- A check can be deleted only {months} month after it was made (any time in beta), and deleting goes in your friend's report.
- Names are remembered after a check is deleted: making a check with the same name again goes in your friend's report too (capitals, spaces, dashes and underscores don't make it a different name).
- When both computers change a check, the latest change wins.

Writing the prompt ({PHOTO_CHECK_PROMPT_MIN_CHARS} to {PHOTO_CHECK_PROMPT_MAX_CHARS} characters)
- Say exactly what the photo has to show to pass, and what makes it fail. Give specifics: for a treadmill, how to read its display and how many minutes it has to show; for a library, what makes it clearly a library.
- If the photo is of a building or a place, say whether the inside, the outside or either one counts, and what each looks like (the outside may show the name on a sign; the inside has no sign but is clearly that kind of place).
- Don't put how often it's due in the prompt: the schedule is set separately, and Claude looking at one photo doesn't use it.
- Don't make it absurdly easy to pass. Claude reviews the prompt first and turns it down if it's vague, too easy, mentions the schedule, or (for a place) doesn't say inside or outside.
- Then the example photos are tested with your prompt: the good one has to pass and the bad one has to fail. Make the bad one a near miss (close to passing, but it shouldn't), not something absurd.
- See "See examples" on the prompt screen for two prompts that work.

Two computers
- Checks, their prompts, example photos and every photo's result are in the shared Google Drive folder, so both computers see the same checks. Only the PC (while it's on) judges and sends the report."""


EXAMPLE_PROMPTS = (
    ("Library (a place: inside or outside)", """The user has to prove they're at a local public library, with a photo taken there with their phone.

Pass the photo only when it clearly shows a library:
- the outside of a library building, with the library's name or the word "Library" visible on the building or on a sign in front of it, or
- the inside of a building that is unmistakably a library: rows of library shelving, library signage, a circulation or checkout desk, study tables among the shelves, and similar.

Fail it when it isn't clearly a library. That includes a home or office bookshelf, a bookstore, a classroom, a cafe, and a photo too dark, blurry or cropped to tell."""),
    ("Treadmill (reading a number off a display)", """The user has to prove they walked at least 15 minutes on their desk treadmill, with a photo of the treadmill's display. The only number that matters is the TIME reading, in minutes.

The display is a dark panel with glowing blue seven-segment digits. Green labels above the digits read, from left to right: SPEED (mph), CALORIES (kcal), TIME (min), DISTANCE (mi). There is a wide empty black gap between CALORIES and TIME.

The trap: the TIME reading is always exactly 2 digits, and it sits so close to the DISTANCE digits that the two look like one long number. TIME is only the first 2 digits after the gap, under the TIME label; everything after those 2 digits is DISTANCE. For example, if the digits after the gap read "0100.02", TIME is 01 (1 minute) and DISTANCE is 00.02 miles. If they read "2301.15", TIME is 23 minutes.

Pass the photo only when the TIME reading is 15 or more. Ignore speed, calories and distance completely. Fail it when TIME is under 15, or when you can't read the TIME digits with certainty: no treadmill display in the photo, or the TIME digits cut off, blurred, covered or washed out by glare. Don't guess a digit you can't see clearly. In the reason, say what the TIME reading shows."""),
)
