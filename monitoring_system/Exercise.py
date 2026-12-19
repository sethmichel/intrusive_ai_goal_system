import uuid
from datetime import datetime

import Claude_Vision
import Gym_Sessions
import Oura_Data
import Photo_Checks
import Photo_Proof
import Photos
from App_Log import log
from Config import DEVICE, GYM_MAX_MINUTES, WORKOUT_MIN_MINUTES

'''
v2.0 (rough draft): one list of workouts from two places, and adding a gym session. No rules yet.

SECRET: everything that comes from Oura, on the level of API keys (CLAUDE.md, "Secrets"). Never put a real value, or a
fact read from the data, in code, comments, docs, tests, logs, commit messages or chat. Counts and field names are fine.

  workouts()          newest first, dicts: start, end (None for a gym session), minutes, activity, source (words for
                      the screen), counts (whether it's a proven workout), and Oura's intensity, calories, distance (meters), or
                      None; note (Claude's reason for a gym session)
  activity_days()     Oura's daily_activity records, newest first (steps, active time, ...)
  submit_gym_photo()  a gym session: the ring can't be worn while lifting, so a photo proves it instead

What counts: at least WORKOUT_MIN_MINUTES, and an Oura workout unless it was typed in by hand in Oura's app ("manual"; a source this code doesn't know
doesn't count either), and a gym session whose photo Claude approved.

The gym photo: one is enough, and the minutes are taken on trust. A JPEG with its EXIF date (Photo_Proof.from_file), that's when
the session was; a fingerprint never sent before, here or for a photo check; then Claude with GYM_PROMPT. Not accepted
is recorded too, so the same photo can't be tried until it passes. There's no deadline, so when Claude can't be reached
nothing is recorded and the photo is simply sent again later.
'''

SOURCES = {  # Oura's "source": (words, counts)
    "manual": ("Typed into Oura's app", False),
    "autodetected": ("Ring detected it", True),
    "confirmed": ("Ring detected it, you confirmed", True),
    "workout_heart_rate": ("Recorded in Oura's app", True),
    "live_oura_heart_rate": ("Recorded in Oura's app (live)", True),
    "live_third_party_heart_rate": ("Recorded with another device", True),
}

GYM_NAME = "Gym session"
GYM_PROMPT = """The photo has to show that the user is at a gym. Either one of these passes:
- Inside: clearly the inside of a gym or fitness center, with gym equipment in view (machines, weight racks, dumbbells, \
barbells, benches, cardio machines).
- Outside: the outside of a gym or fitness center, with its name or sign readable, or otherwise clearly a gym.
Fail a home gym or a single piece of equipment in what looks like a home, a store that sells equipment, and any other \
kind of building."""


def workouts():
    found = []
    for r in Oura_Data.records("workout"):
        start, end = Oura_Data.moment(r.get("start_datetime")), Oura_Data.moment(r.get("end_datetime"))
        if start is None or end is None:
            continue
        words, counts = SOURCES.get(r.get("source"), (str(r.get("source")), False))
        # the length from the original times: the clock changes twice a year
        minutes = round((datetime.fromisoformat(r["end_datetime"].replace("Z", "+00:00"))
                         - datetime.fromisoformat(r["start_datetime"].replace("Z", "+00:00"))).total_seconds() / 60)
        long_enough = minutes >= WORKOUT_MIN_MINUTES
        found.append({"start": start, "end": end, "minutes": minutes,
                      "activity": r.get("label") or str(r.get("activity") or "workout").replace("_", " "),
                      "source": words, "counts": counts and long_enough, "intensity": r.get("intensity"),
                      "calories": r.get("calories"), "distance": r.get("distance"),
                      "note": "" if long_enough else f"Under {WORKOUT_MIN_MINUTES} minutes"})
    for s in Gym_Sessions.sessions():
        start = Oura_Data.moment(s.get("taken_at"))
        if start is None:
            continue
        approved = s.get("status") == Photo_Checks.APPROVED
        found.append({"start": start, "end": None, "minutes": s.get("minutes"), "activity": "gym",
                      "source": "Photo" if approved else "Photo, not accepted", "counts": approved, "intensity": None,
                      "calories": None, "distance": None, "note": s.get("reason") or ""})
    return sorted(found, key=lambda w: w["start"], reverse=True)


def activity_days():
    return sorted(Oura_Data.records("daily_activity"), key=lambda r: r["day"], reverse=True)


def submit_gym_photo(path, minutes, now=None, check_fn=None):
    """(status, message) like Photo_Checks.submit_photo: APPROVED / REJECTED, or "error" when nothing was recorded.
    Blocks for Claude (seconds). check_fn replaces Claude_Vision.check_photo (tests)."""
    now = now or datetime.now()
    if not WORKOUT_MIN_MINUTES <= minutes <= GYM_MAX_MINUTES:
        return "error", f"A workout is {WORKOUT_MIN_MINUTES} to {GYM_MAX_MINUTES} minutes."
    try:
        photo = Photo_Proof.from_file(path, now)
    except Photos.PhotoError as e:
        return "error", str(e)
    if photo.digest in Photo_Checks.used_hashes():
        return "error", "This exact photo was already sent. Every photo can be used only once."
    try:
        verdict = (check_fn or Claude_Vision.check_photo)(path, GYM_NAME, GYM_PROMPT)
    except Claude_Vision.VisionError as e:
        return "error", f"{e}\n\nNothing was saved. Send the photo again later."
    status = Photo_Checks.APPROVED if verdict.approved else Photo_Checks.REJECTED
    Gym_Sessions.add({"id": uuid.uuid4().hex, "device": DEVICE, "submitted_at": now.isoformat(timespec="seconds"),
                      "taken_at": photo.taken.isoformat(timespec="seconds"), "minutes": minutes, "hash": photo.digest,
                      "status": status, "reason": verdict.reason, "confidence": verdict.fields.get("confidence")})
    log(f"gym session: photo {status}")
    if verdict.approved:
        return status, f"Gym session added: {minutes} minutes. {verdict.reason}"
    return status, f"{verdict.reason}\n\nThis photo can't be sent again; send a new one."
