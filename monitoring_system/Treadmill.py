import os
import shutil
import uuid
from datetime import datetime, timedelta

import Claude_Vision
import Photos
import Settings
import Sync
from App_Log import log
from Config import TREADMILL_DIR, TREADMILL_MIN_MINUTES, VISION_RETRY_SECONDS
from Json_Files import locked, read_json, write_json
from Work_Goals import day_label, hour_label, week_label, week_start

'''
the treadmill trial (v1.7): once a week (Sunday-Saturday, like the other weekly rules) a photo of the walking
treadmill's display showing at least TREADMILL_MIN_MINUTES minutes. Claude (Sonnet, Claude_Vision.
read_treadmill_minutes) reads only the TIME reading off the photo; speed, calories and distance don't matter.

  - NOT a violation: nothing goes to the friend and nothing is pushed. It's a trial with an on/off switch on the
    GUI's Treadmill screen (Settings.TREADMILL_ENABLED, synced, default off). While it's off, no photos are taken.
  - The photo has to have been taken this week (EXIF date, Photos.date_taken) and counts for the week it was taken.
  - Like library photos: a copy is kept, and if Claude can't be reached the photo is "pending" and retried by the
    machine it was sent on every VISION_RETRY_SECONDS (Accountability.py).

File, in this machine's sync folder (Sync.TREADMILL_LOG; photos in treadmill_photos/), or data/treadmill/:
  treadmill_log.json  {"submissions": [{"id", "week" (its Sunday), "taken", "submitted_at", "photo", "status",
                                         "minutes", "reason", "checked_at", "tries"}]}  status: approved|rejected|pending
'''

LOCAL_LOG_PATH = os.path.join(TREADMILL_DIR, "treadmill_log.json")
LOG_PATH = Sync.own_path(Sync.TREADMILL_LOG, LOCAL_LOG_PATH)
PHOTOS_DIR = Sync.own_path(Sync.TREADMILL_PHOTOS, os.path.join(TREADMILL_DIR, "photos"))

APPROVED = "approved"
REJECTED = "rejected"
PENDING = "pending"
STATUS_RANK = {APPROVED: 3, REJECTED: 2, PENDING: 1}


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def _clock(moment):
    return hour_label(moment.hour, moment.minute)


def enabled():
    return bool(Settings.get(Settings.TREADMILL_ENABLED, False))


def set_enabled(on, now=None):
    Settings.set_value(Settings.TREADMILL_ENABLED, bool(on), now)
    log(f"treadmill trial switched {'on' if on else 'off'}")


def _check(path):
    return Claude_Vision.read_treadmill_minutes(path, TREADMILL_MIN_MINUTES)


def submissions():
    """Every machine's submissions, oldest first."""
    by_id = {}
    for device, raw in Sync.read_all(Sync.TREADMILL_LOG, LOCAL_LOG_PATH, {}):
        entries = raw.get("submissions", []) if isinstance(raw, dict) else []
        for s in entries if isinstance(entries, list) else []:
            if not isinstance(s, dict):
                continue
            sid = s.get("id") or f"{device}-{s.get('submitted_at')}"
            old = by_id.get(sid)
            if old is None or STATUS_RANK.get(s.get("status"), 0) > STATUS_RANK.get(old.get("status"), 0):
                by_id[sid] = s
    return sorted(by_id.values(), key=lambda s: str(s.get("submitted_at") or ""))


def week_status(first, subs=None):
    """{"first", "last", "approved": the best approved submission that week or None, "pending": bool,
    "count": photos sent that week}"""
    subs = submissions() if subs is None else subs
    week = [s for s in subs if s.get("week") == first.isoformat()]
    approved = [s for s in week if s.get("status") == APPROVED]
    best = max(approved, key=lambda s: int(s.get("minutes") or 0)) if approved else None
    return {"first": first, "last": first + timedelta(days=6), "approved": best,
            "pending": any(s.get("status") == PENDING for s in week), "count": len(week)}


def history(today, weeks=8):
    """week_status for this week and the `weeks - 1` before it, newest first."""
    subs = submissions()
    first = week_start(today)
    return [week_status(first - timedelta(weeks=i), subs) for i in range(weeks)]


def _record(entry):
    with locked(LOG_PATH):
        data = read_json(LOG_PATH, {})
        data.setdefault("submissions", []).append(entry)
        write_json(LOG_PATH, data)


def submit_photo(path, now=None, check=None):
    """Send a treadmill photo taken this week. Returns (status, message): APPROVED / REJECTED / PENDING, or "error"
    when it wasn't sent (trial off, wrong date, unreadable file, no API key). Blocks for Claude (a few seconds)."""
    now = now or datetime.now()
    check = check or _check
    if not enabled():
        return "error", "The treadmill trial is switched off."
    today = now.date()
    first = week_start(today)
    try:
        taken = Photos.date_taken(path)
    except Photos.PhotoError as e:
        return "error", str(e)
    if taken is None:
        return "error", ("This photo has no record of when it was taken (EXIF date). Send the original photo from "
                         "your phone, not a screenshot or a copy from a messaging app.")
    if not first <= taken <= today:
        return "error", (f"This photo was taken {day_label(taken)}. It has to be taken this week "
                         f"({week_label(first)}).")

    os.makedirs(PHOTOS_DIR, exist_ok=True)
    ext = os.path.splitext(path)[1].lower() or ".jpg"
    copy_name = f"{today.isoformat()}_{now:%H%M%S}_{uuid.uuid4().hex[:6]}{ext}"
    try:
        shutil.copy2(path, os.path.join(PHOTOS_DIR, copy_name))
    except OSError as e:
        return "error", f"Couldn't save a copy of the photo ({type(e).__name__})."

    entry = {"id": uuid.uuid4().hex, "week": first.isoformat(), "taken": taken.isoformat(),
             "submitted_at": now.isoformat(timespec="seconds"), "photo": copy_name, "status": PENDING,
             "minutes": None, "reason": "", "checked_at": None, "tries": 1}
    try:
        verdict = check(os.path.join(PHOTOS_DIR, copy_name))
    except Claude_Vision.VisionError as e:
        if not e.temporary:
            entry.update(status=REJECTED, reason=f"Couldn't be checked: {e}",
                         checked_at=datetime.now().isoformat(timespec="seconds"))
            _record(entry)
            return "error", f"{e}\n\nThe photo was saved, but it wasn't checked. Fix that and send it again."
        entry["reason"] = str(e)
        _record(entry)
        log(f"treadmill photo saved, check pending: {e}")
        return PENDING, (f"{e}\n\nThe photo is saved. The tracker asks Claude again every "
                         f"{VISION_RETRY_SECONDS // 60} minutes.")
    _apply(entry, verdict)
    _record(entry)
    log(f"treadmill photo {entry['status']} ({entry['minutes']} min read)")
    if verdict.approved:
        return APPROVED, f"Treadmill photo approved. {verdict.reason} This week is done."
    return REJECTED, f"Treadmill photo not accepted: {verdict.reason}\n\nYou can send another one."


def _apply(entry, verdict):
    minutes = verdict.fields.get("minutes")
    entry.update(status=APPROVED if verdict.approved else REJECTED, reason=verdict.reason,
                 minutes=minutes if isinstance(minutes, int) and minutes >= 0 else None,
                 checked_at=datetime.now().isoformat(timespec="seconds"))


def retry_pending(now=None, check=None):
    """Ask Claude again about this machine's photos it couldn't check yet (each at most every
    VISION_RETRY_SECONDS). Returns [(status, message)] for the ones that got an answer."""
    now = now or datetime.now()
    check = check or _check
    own = [s for s in read_json(LOG_PATH, {}).get("submissions", []) if isinstance(s, dict)]
    due = [s for s in own if s.get("status") == PENDING and
           (now - (_parse(s.get("checked_at")) or _parse(s.get("submitted_at")) or now)).total_seconds()
           >= VISION_RETRY_SECONDS]
    results = []
    for s in due:
        update = {"checked_at": datetime.now().isoformat(timespec="seconds")}
        sent = _clock(_parse(s["submitted_at"]))
        try:
            verdict = check(os.path.join(PHOTOS_DIR, s["photo"]))
        except Claude_Vision.VisionError as e:
            update["reason"] = str(e)
            if not e.temporary:
                update["status"] = REJECTED
                results.append((REJECTED, f"The treadmill photo you sent at {sent} couldn't be checked: {e}"))
        else:
            _apply(update, verdict)
            results.append((update["status"], f"The treadmill photo you sent at {sent} was "
                                              f"{'approved' if verdict.approved else 'not accepted'}: {verdict.reason}"))
        with locked(LOG_PATH):
            data = read_json(LOG_PATH, {})
            for entry in data.get("submissions", []):
                if entry.get("id") == s.get("id"):
                    entry.update(update)
                    entry["tries"] = int(entry.get("tries", 1)) + 1
            write_json(LOG_PATH, data)
    return results


def rules_text():
    return (f"Treadmill (trial, never sent to your friend): once a week (Sunday to Saturday), a photo of the "
            f"treadmill's display showing at least {TREADMILL_MIN_MINUTES} minutes on its TIME reading. Only the "
            f"minutes count. The photo has to be taken that week; copy it from your phone to this PC first (HEIC "
            f"is fine).")

