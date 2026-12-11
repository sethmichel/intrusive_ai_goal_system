import os
import re
import shutil
import uuid
from datetime import date, datetime, time as dtime, timedelta

import Claude_Vision
import Photos
import Sync
import Violations
from App_Log import log
from Config import (
    DAY_JUDGE_DELAY_SECONDS,
    PHOTO_CHECK_BETA_DAYS,
    PHOTO_CHECK_DELETE_AFTER_MONTHS,
    PHOTO_CHECK_DIR,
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

Proof: a JPEG (Photos.open_jpeg) with its EXIF date, taken in the check's current period, after the check was
made, on a day that doesn't already have an approved photo for this period, never sent before (any check: SHA-256
of the file). Sending is only possible while the period is open, so a late photo never counts. Claude passes it
(Claude_Vision.check_photo, passed + confidence >= PHOTO_CHECK_MIN_CONFIDENCE) or not. Proof photos aren't kept: a
copy waits in data/photo_checks/pending/ (local, never synced) only while Claude can't be reached; that machine
retries it every VISION_RETRY_SECONDS, and it counts as sent at the time it was sent. A period with a photo still
waiting for Claude isn't judged until Claude answers.

Violations (section Violations.PHOTO_CHECK; the free pass never applies):
  - a finished period without enough approved photos: one per period (key photo-check-<id>-<first>-<last>),
    rechecked against the newest data before the report (recheck). Not in beta.
  - changing a check's schedule, changing its prompt (one each, not in beta)
  - deleting a check (always; out of beta only from PHOTO_CHECK_DELETE_AFTER_MONTHS after it was made)
  - making a check whose name matches one deleted before (lowercase, spaces/underscores/dashes ignored)
A schedule change starts a new schedule on the day of the change (that day's period is the first again); the
period the change cut short isn't judged. A deleted check's last, unfinished period isn't judged either.

Files, in this machine's sync folder (Sync.py) or data/photo_checks/ with sync off; every machine writes only its
own and reads both:
  photo_checks_SECRETS.json             {"events": [{"id", "check", "type": created|edited|deleted, "at", "device",
                                          created: "name", "number", "beta", "schedule", "prompt", "good_sample",
                                          "bad_sample", "reveal_name"; edited: any of "schedule", "prompt",
                                          "good_sample", "bad_sample", "reveal_name"}]}   schedule = {"unit": day|week|month, "every", "times",
                                          "every_day"}; a sample = {"device", "file", "hash"}
  photo_check_submissions_SECRETS.json  {"submissions": [{"id", "check", "device", "submitted_at", "taken_at",
                                          "hash", "status": approved|rejected|pending, "reason", "confidence",
                                          "checked_at", "tries", "pending_file"}]}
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
    """The moment a period that ends on `last` is over (midnight after it)."""
    return datetime.combine(last + timedelta(days=1), dtime.min)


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
    """Every check, by number. Each is a dict: id, number, label ('#3'), name, created_at, beta_until, device,
    schedule (now), segments [(start day, schedule)], prompt, good_sample, bad_sample, sample_hashes, reveal_name,
    deleted_at, delete_in_beta, edits [(event, [changed: "schedule" / "prompt"], in beta, old schedule)],
    readded_from."""
    checks = {}
    deleted_names = {}  # normalized name -> the check deleted with it
    for e in _all_events():
        cid, at, kind = e["check"], _parse(e["at"]), e.get("type")
        if kind == CREATED:
            schedule = _clean_schedule(e.get("schedule"))
            name = str(e.get("name") or "").strip()
            if cid in checks or schedule is None or not name:
                continue
            good, bad = _sample(e.get(GOOD)), _sample(e.get(BAD))
            checks[cid] = {
                "id": cid, "number": int(e.get("number") or 0), "name": name, "created_at": at,
                "beta_until": at + timedelta(days=PHOTO_CHECK_BETA_DAYS) if e.get("beta") else at,
                "device": e.get("device"), "schedule": schedule, "segments": [(at.date(), schedule)],
                "prompt": str(e.get("prompt") or ""), GOOD: good, BAD: bad,
                "sample_hashes": {s["hash"] for s in (good, bad) if s and s.get("hash")},
                "reveal_name": e.get("reveal_name") is True, "deleted_at": None, "delete_in_beta": False, "edits": [],
                "readded_from": deleted_names.get(normalize_name(name)),
            }
            continue
        check = checks.get(cid)
        if check is None or check["deleted_at"] is not None:
            continue  # nothing changes a deleted check (or one whose "created" hasn't arrived yet)
        if kind == EDITED:
            changed, old_schedule = [], check["schedule"]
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
            check["edits"].append((e, changed, at < check["beta_until"], old_schedule))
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


def report_label(check):
    """How the friend's report calls a check: '#3', or its name in quotes if the user chose to show it."""
    return f"\"{check['name']}\"" if check.get("reveal_name") else check["label"]


def deletable_from(check):
    """When a check out of beta can be deleted."""
    created = check["created_at"]
    return datetime.combine(add_months(created.date(), PHOTO_CHECK_DELETE_AFTER_MONTHS), created.time())


def can_delete(check, now):
    """(allowed, reason it isn't)."""
    if in_beta(check, now):
        return True, ""
    allowed_at = deletable_from(check)
    if now < allowed_at:
        return False, (f"A check that isn't in beta can only be deleted {PHOTO_CHECK_DELETE_AFTER_MONTHS} month after "
                       f"it was made. Photo check {check['label']} can be deleted from "
                       f"{day_label(allowed_at.date())} {clock(allowed_at)} on.")
    return True, ""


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
    change cut short, or that hadn't ended when the check was deleted, aren't in it."""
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
            result.append((first, last, schedule))
            first, last = period_containing(start, schedule, last + timedelta(days=1))
    return result


def current_period(check, today):
    start, schedule = check["segments"][-1]
    first, last = period_containing(start, schedule, today)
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
    end = _end(last)
    for s in subs:
        if s.get("check") != check["id"]:
            continue
        taken, sent = _parse(s.get("taken_at")), _parse(s.get("submitted_at"))
        if taken is None or sent is None or sent >= end or taken < check["created_at"]:
            continue
        if not first <= taken.date() <= last:
            continue
        if s.get("status") == APPROVED:
            approved.add(taken.date())
        elif s.get("status") == PENDING:
            pending.add(taken.date())
    need = required(check, first, last, schedule)
    return {"approved": sorted(approved), "pending": sorted(pending - approved), "required": need,
            "done": len(approved) >= need}


def is_beta_period(check, last):
    """Whether a period was still in beta when it ended (missing it isn't a violation)."""
    return _end(last) <= check["beta_until"]


def status(check, now, subs=None):
    """The check's current period for the GUI and the reminders: {"first", "last", "label", "required", "approved",
    "pending", "done", "needed" (still to send, pending ones counted as sent), "act_by" (the moment the next photo
    has to be in to still make it, None when done), "possible", "beta"}."""
    subs = submissions() if subs is None else subs
    today = now.date()
    first, last, schedule = current_period(check, today)
    result = period_result(check, first, last, schedule, subs)
    needed = max(0, result["required"] - len(result["approved"]) - len(result["pending"]))
    act_by, possible = None, True
    if needed:
        used_today = today in result["approved"] or today in result["pending"]
        act_by_day = last - timedelta(days=needed - 1)
        possible = act_by_day >= (today + timedelta(days=1) if used_today else today)
        act_by = _end(act_by_day)
    return dict(result, first=first, last=last, label=period_label(first, last), needed=needed, act_by=act_by,
                possible=possible, beta=is_beta_period(check, last), schedule=schedule)


# ── making, changing and deleting checks (the GUI) ──

def prompt_problem(prompt):
    """A readable reason the prompt can't be used as it is (length), or None."""
    n = len((prompt or "").strip())
    if n < PHOTO_CHECK_PROMPT_MIN_CHARS:
        return f"The prompt is {n} characters; it needs at least {PHOTO_CHECK_PROMPT_MIN_CHARS}."
    if n > PHOTO_CHECK_PROMPT_MAX_CHARS:
        return f"The prompt is {n} characters; it can have at most {PHOTO_CHECK_PROMPT_MAX_CHARS}."
    return None


def name_status(name):
    """(problem or None, the deleted check it re-adds or None) for a new check's name."""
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
        if normalize_name(c["name"]) == key:
            if c["deleted_at"] is None:
                return f"There's already a check with this name (photo check {c['label']}).", None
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


def create_check(name, schedule, beta, prompt, good_path, bad_path, now=None, reveal_name=False):
    """Make a check (after the GUI had Claude approve the prompt and the example photos). Returns the new check's
    id. Raises ValueError (or Photos.PhotoError) with a readable reason."""
    now = now or datetime.now()
    name = (name or "").strip()
    problem, readded = name_status(name)
    if problem:
        raise ValueError(problem)
    schedule = make_schedule(schedule["unit"], schedule["every"], schedule["times"], schedule.get("every_day"))
    problem = prompt_problem(prompt)
    if problem:
        raise ValueError(problem)
    number = max([c["number"] for c in load_checks(include_deleted=True)] or [0]) + 1
    good = _store_sample(good_path, number, GOOD, now)
    bad = _store_sample(bad_path, number, BAD, now)
    check_id = uuid.uuid4().hex
    _write_event({"id": uuid.uuid4().hex, "check": check_id, "type": CREATED, "at": _iso(now), "device": DEVICE,
                  "name": name, "number": number, "beta": bool(beta), "schedule": schedule,
                  "prompt": prompt.strip(), GOOD: good, BAD: bad, "reveal_name": bool(reveal_name)})
    log(f"photo check #{number} made ({describe_schedule(schedule)}{', beta' if beta else ''}"
        f"{', name shown in the report' if reveal_name else ''}"
        f"{'; re-adds a deleted name' if readded else ''})")
    return check_id


def edit_costs(check, now):
    """Whether changing this check's schedule or prompt now goes in the friend's report."""
    return not in_beta(check, now)


def edit_check(check_id, schedule=None, prompt=None, good_path=None, bad_path=None, now=None, reveal_name=None):
    """Change a check. Returns the list of changes that go in the friend's report (out of beta: "schedule",
    "prompt"; showing or hiding the name is always free). Raises ValueError with a readable reason."""
    now = now or datetime.now()
    check = find_check(check_id)
    if check is None:
        raise ValueError("That check doesn't exist anymore.")
    event = {"id": uuid.uuid4().hex, "check": check_id, "type": EDITED, "at": _iso(now), "device": DEVICE}
    changed = []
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
    if good_path:
        event[GOOD] = _store_sample(good_path, check["number"], GOOD, now)
    if bad_path:
        event[BAD] = _store_sample(bad_path, check["number"], BAD, now)
    reveal = reveal_name is not None and bool(reveal_name) != check["reveal_name"]
    if reveal:
        event["reveal_name"] = bool(reveal_name)
    if not changed and not good_path and not bad_path and not reveal:
        raise ValueError("Nothing was changed.")
    _write_event(event)
    what = changed + (["example photos"] if good_path or bad_path else [])
    if reveal:
        what.append("name shown in the report" if reveal_name else "name hidden in the report")
    log(f"photo check {check['label']} edited ({', '.join(what)}{', in beta' if in_beta(check, now) else ''})")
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
    first, last, schedule = current_period(check, now.date())
    label = period_label(first, last)
    if taken.date() < first:
        return "error", (f"This photo was taken {day_label(taken.date())}, before this period ({label}). A photo "
                         f"only counts for the period it was taken in, sent before that period is over; late photos "
                         f"don't count.")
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

    os.makedirs(PENDING_DIR, exist_ok=True)
    copy_name = f"{now:%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}.jpg"
    try:
        shutil.copy2(path, os.path.join(PENDING_DIR, copy_name))
    except OSError as e:
        return "error", f"Couldn't read the photo ({type(e).__name__})."
    entry = {"id": uuid.uuid4().hex, "check": check_id, "device": DEVICE, "submitted_at": _iso(now),
             "taken_at": _iso(taken), "hash": digest, "status": PENDING, "reason": "", "confidence": None,
             "checked_at": None, "tries": 1, "pending_file": copy_name}
    try:
        verdict = _ask(check, os.path.join(PENDING_DIR, copy_name), ask)
    except Claude_Vision.VisionError as e:
        if not e.temporary:
            _drop_pending_copy(copy_name)
            return "error", f"{e}\n\nThe photo wasn't sent. Fix that and send it again."
        entry["reason"] = str(e)
        _record(entry)
        log(f"photo check {check['label']}: photo saved, Claude check pending: {e}")
        return PENDING, (f"{e}\n\nThe photo counts as sent at {clock(now)}; the tracker asks Claude again every "
                         f"{VISION_RETRY_SECONDS // 60} minutes (on this computer, keep it on).")
    _apply(entry, verdict)
    _drop_pending_copy(copy_name)
    _record(entry)
    log(f"photo check {check['label']}: photo {entry['status']} (confidence {entry['confidence']})")
    if verdict.approved:
        have = len(result["approved"]) + 1
        progress = (f"{label} is done." if have >= result["required"] else
                    f"{have} of {result['required']} for {label}; the next one has to be taken on a different day.")
        return APPROVED, f"Approved for {check['name']}. {verdict.reason}\n\n{progress}"
    return REJECTED, (f"Not accepted for {check['name']}: {verdict.reason}\n\nThis photo can't be sent again; send "
                      f"a new one.")


def retry_pending(now=None, check_fn=None):
    """Ask Claude again about this machine's photos it couldn't check yet (each at most every VISION_RETRY_SECONDS).
    Returns [(status, message)] for the ones that got an answer."""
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
    last_finished = (now - timedelta(seconds=DAY_JUDGE_DELAY_SECONDS)).date() - timedelta(days=1)
    subs = submissions()
    beta_misses = []
    for check in load_checks(include_deleted=True):
        for first, last, schedule in periods(check, last_finished):
            if last > last_finished or last < oldest:
                continue
            result = period_result(check, first, last, schedule, subs)
            if result["done"] or result["pending"]:
                continue
            if is_beta_period(check, last):
                beta_misses.append((check, first, last))
                continue
            Violations.record(Violations.PHOTO_CHECK, period_key(check, first, last),
                              _period_text(check, first, last, result), _end(last), day=last, now=now)
        for key, text, at in change_violations(check, oldest):
            Violations.record(Violations.PHOTO_CHECK, key, text, at, now=now)
    return beta_misses


def change_violations(check, oldest=None):
    """[(key, text, when)] of the check's costly changes (schedule / prompt edits out of beta, its delete, re-adding a
    deleted name), from `oldest` (a date) on. The text uses the check's current report_label."""
    label = report_label(check)
    found = []
    for event, changed, beta, old_schedule in check["edits"]:
        at = _parse(event["at"])
        if beta or (oldest is not None and at.date() < oldest):
            continue
        if "schedule" in changed:
            new = _clean_schedule(event.get("schedule"))
            found.append((f"{KEY_PREFIX}schedule-{event['id']}",
                          f"I changed the schedule of photo check {label} (from \"{describe_schedule(old_schedule)}\" "
                          f"to \"{describe_schedule(new)}\")", at))
        if "prompt" in changed:
            found.append((f"{KEY_PREFIX}prompt-{event['id']}",
                          f"I changed what photo check {label} asks for (its instructions for the AI)", at))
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
    result = period_result(check, first, last, period[2], submissions())
    if result["done"]:
        return None
    return _period_text(check, first, last, result)


# ── reminders (the tracker's popups) ──

def reminder_level(hours_left):
    """The reminder mark the time left has reached (the smallest of PHOTO_CHECK_REMINDER_HOURS at or above it),
    or None while there's more time than the biggest one."""
    marks = [h for h in PHOTO_CHECK_REMINDER_HOURS if hours_left <= h]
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
        level = reminder_level((st["act_by"] - now).total_seconds() / 3600)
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


def rules_text():
    """Everything about photo checks, for the GUI's "i" button."""
    beta, months = PHOTO_CHECK_BETA_DAYS, PHOTO_CHECK_DELETE_AFTER_MONTHS
    return f"""What a photo check is
A photo check is something you have to prove on a schedule with a photo from your phone that Claude (Anthropic's AI, Sonnet) looks at: going to the library, walking on the treadmill, the gym, meal prep, anything. A check is a name, a schedule, a prompt (what Claude looks for) and two example photos. It only works if Claude can answer yes or no about one photo: "is this clearly a library?", "does the treadmill's display show at least 20 minutes?".

Schedules
- Every 1 to {PHOTO_CHECK_MAX_EVERY[DAY]} days, 1 to {PHOTO_CHECK_MAX_EVERY[WEEK]} weeks, or 1 to {PHOTO_CHECK_MAX_EVERY[MONTH]} months, and how many photos each period needs (1 by default).
- Weeks are Sunday to Saturday. Months are the 1st to the last day. A day ends at midnight.
- Every photo in a period has to be taken on a different day, so a week can ask for at most 7, and a month for at most {PHOTO_CHECK_MONTH_MAX_TIMES} (or "every day").
- A new check starts right away: the day (daily), week (weekly) or month (monthly) it's made in is its first period. A weekly check made on a Thursday has 3 days in its first week. If that first period has fewer days left than photos it needs, it needs one photo every day that's left.

Sending a photo
- Use the "Send photo..." button next to the check, or the "Choose photo..." button on a reminder.
- JPEG (.jpg) photos only. iPhones take HEIC photos unless you set Settings > Camera > Formats > Most Compatible; HEIC photos are always refused.
- The photo has to have its original date in it (EXIF). Screenshots, edited photos and copies saved from messaging apps usually don't, and get refused. Copy the original from your phone.
- It has to be taken in the check's current period, after the check was made, and sent before the period ends. A photo sent late doesn't count, and the missed period is still a violation.
- Each photo can be used only once (for any check), and a check's example photos can't be sent as proof.
- Claude has to pass it and be at least {PHOTO_CHECK_MIN_CONFIDENCE}% sure. Its reason is shown either way. If Claude can't be reached (offline), the photo counts as sent and is checked again later by the computer it was sent from.
- Proof photos aren't kept, only Claude's answer.

Missing a check
- A period that ends without enough approved photos goes in your friend's 9 AM report: one violation per missed period (2 photos needed and 1 sent is still one violation).
- The report calls a check by its number (photo check #3), unless you chose to show its name (see below).
- The free pass doesn't apply to photo checks; it's only for daily work goals.
- You're reminded with popups when {', '.join(f'{h:g}' for h in PHOTO_CHECK_REMINDER_HOURS)} hours are left to send the next photo in time.

Showing a check's name in the report
- By default your friend's report never says what a check is, only its number: "photo check #3".
- Tick "Show name in report" (when you make the check, or next to it on the checks screen any time) and the report uses its name instead: "photo check "Check the Stream"".
- Turning it on or off is free, and the next report uses whatever it's set to then, even for violations recorded before you changed it.

Beta
- A check can start in beta. It stays in beta for {beta} days and then becomes a normal check on its own.
- In beta, missing it isn't reported and changing it is free. Deleting it is still reported.

Changing and deleting
- Changing a check's schedule goes in your friend's report. The new schedule starts the day you change it (that day's period is its first), and the period it cut short isn't judged.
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
