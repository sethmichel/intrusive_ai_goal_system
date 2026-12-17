import os
import re
import uuid
from datetime import date, datetime, time as dtime, timedelta

import Discord_Inbox
import Sync
from Config import (ACCOUNTABILITY_DIR, ALARM_EARLIEST_HOUR, ALARM_GRACE_DAYS, ALARM_JUDGE_ANYWAY_HOURS,
                    ALARM_LATEST_HOUR, ALARM_PROOF_MINUTES)
from Device import DEVICE
from Json_Files import locked, read_json, write_json

'''
the wake-up alarm's data (v1.8 step h): which photo check it's linked to and what time the alarm is each day. No
rules about photos and no Discord here: Photo_Checks.py uses this for the linked check's deadlines, and Alarm.py
(the bot, the waking, turning it on and off) writes it.

Stored as events, like photo checks: alarm.json in this machine's sync folder (or data/accountability/ with sync
off); every machine writes its own and reads both. No names in it, only check ids and times.
  {"events": [{"id", "type", "at", "device", ...}]}
    linked  "check"              the alarm was turned on with this check, or moved to it
    off                          the alarm was turned off
    time    "value" ("HH:MM"), "for_day"   the alarm time from this day on, until a later day has its own

Every change counts from the next day on, so nothing done in the morning can move that morning's alarm:
  - linked / off: from the day after `at`
  - a time set on one day is for the next day (set in the GUI's alarm window, or DMed to the bot while that day has
    none yet: id "discord-<message id>", "at" = when Discord got the message, not when it was read)
The alarm time of a day without its own is the last one before it.

alarm_bot.json (data/accountability/, this machine only) is what the bot remembers: {"asked" {"day", "at", "final"},
"told" (the id of the last time event it sent a reminder or confirmation for), "woke_you" (the last day it DMed you at
the alarm)}. Where your DMs were read up to is Discord_Inbox.py's (it took over "channel_id", "last_seen_id" and
"read_until" from this file).
'''

LOCAL_PATH = os.path.join(ACCOUNTABILITY_DIR, Sync.ALARM)
PATH = Sync.own_path(Sync.ALARM, LOCAL_PATH)
STATE_PATH = os.path.join(ACCOUNTABILITY_DIR, "alarm_bot.json")  # local, never synced

LINKED, OFF, TIME = "linked", "off", "time"
TIME_FORMAT = re.compile(r"(\d{1,2}):(\d{2})\s*([ap])\.?m\.?", re.IGNORECASE)
FORMAT_HINT = "Write it like 7:30 AM."


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def looks_like_time(text):
    """Whether a message is meant as an alarm time ('7:30 am'), valid or not."""
    return TIME_FORMAT.fullmatch((text or "").strip()) is not None


def parse_time(text):
    """'7:30 am' -> "07:30". Raises ValueError with a readable reason."""
    match = TIME_FORMAT.fullmatch((text or "").strip())
    if not match:
        raise ValueError(FORMAT_HINT)
    hour, minute = int(match.group(1)), int(match.group(2))
    if not 1 <= hour <= 12 or minute > 59:
        raise ValueError(f"That isn't a time of day. {FORMAT_HINT}")
    hour = hour % 12 + (12 if match.group(3).lower() == "p" else 0)
    if not ALARM_EARLIEST_HOUR <= hour < ALARM_LATEST_HOUR:
        raise ValueError(f"The alarm has to be {ALARM_EARLIEST_HOUR}:00 AM or later, and before "
                         f"{ALARM_LATEST_HOUR}:00 AM.")
    return f"{hour:02d}:{minute:02d}"


def _valid_value(value):
    match = re.fullmatch(r"(\d{2}):(\d{2})", value) if isinstance(value, str) else None
    return bool(match) and int(match.group(1)) < 24 and int(match.group(2)) < 60


def describe(value):
    """"07:30" -> '7:30 AM'"""
    hour, minute = (int(x) for x in value.split(":"))
    return f"{hour % 12 or 12}:{minute:02d} {'AM' if hour < 12 else 'PM'}"


class Alarm:
    """Everything recorded about the alarm, from both machines (load())."""

    def __init__(self, events):
        self.links = []  # [(first day it counts, check id or None, event)], oldest first
        self.times = []  # [(for_day, at, "HH:MM", event id)], sorted
        self.check = None  # the check linked now (what the GUI shows), None = off
        self.on_since = None  # when it was last turned on
        self.linked_at = None  # when the current check was linked
        self.offs = []  # every "off" event
        self.first_days = []  # the first alarm day after each time it was turned on (grace_on)
        for e in events:
            at = _parse(e["at"])
            if e.get("type") == LINKED and e.get("check"):
                if self.check is None:
                    self.on_since = at
                    self.first_days.append(at.date() + timedelta(days=1))
                self.check, self.linked_at = e["check"], at
                self.links.append((at.date() + timedelta(days=1), e["check"], e))
            elif e.get("type") == OFF and self.check is not None:
                self.check = self.on_since = self.linked_at = None
                self.links.append((at.date() + timedelta(days=1), None, e))
                self.offs.append(e)
            elif e.get("type") == TIME and _valid_value(e.get("value")):
                try:
                    day = date.fromisoformat(e.get("for_day"))
                except (TypeError, ValueError):
                    continue
                self.times.append((day, at, e["value"], e["id"]))
        self.times.sort()

    def check_on(self, day):
        """The id of the check that's the alarm's on `day`, or None."""
        found = None
        for first, check, _ in self.links:
            if first <= day:
                found = check
        return found

    def grace_on(self, day):
        """Whether `day` is one of the first ALARM_GRACE_DAYS mornings since the alarm was (last) turned on: missing
        it isn't a violation. Linking another check doesn't start a new grace."""
        starts = [first for first in self.first_days if first <= day]
        return bool(starts) and day < starts[-1] + timedelta(days=ALARM_GRACE_DAYS)

    def ever_linked(self, check_id):
        return any(c == check_id for _, c, _ in self.links)

    def time_on(self, day):
        """The alarm time of `day` ("HH:MM"), carried over from the last day that has one; None without any."""
        found = None
        for for_day, _, value, _ in self.times:
            if for_day <= day:
                found = value
        return found

    def answered(self, day):
        """Whether `day` was given its own alarm time."""
        return any(for_day == day for for_day, _, _, _ in self.times)

    def latest_for(self, day):
        """(value "HH:MM", event id) of the last time set for `day` itself, or None."""
        found = None
        for for_day, at, value, event_id in self.times:
            if for_day == day and (found is None or at >= found[0]):
                found = (at, value, event_id)
        return found[1:] if found else None

    def has_event(self, event_id):
        return any(e == event_id for _, _, _, e in self.times)

    def window_on(self, day, check_id=None):
        """(alarm, last moment for the photo) of `day`, or None if there's no alarm that day (or it isn't check_id's)."""
        linked, value = self.check_on(day), self.time_on(day)
        if linked is None or value is None or (check_id is not None and linked != check_id):
            return None
        hour, minute = (int(x) for x in value.split(":"))
        start = datetime.combine(day, dtime(hour, minute))
        return start, start + timedelta(minutes=ALARM_PROOF_MINUTES)


def load():
    by_id = {}
    for _, raw in Sync.read_all(Sync.ALARM, LOCAL_PATH, {}):
        events = raw.get("events") if isinstance(raw, dict) else None
        for e in events if isinstance(events, list) else []:
            if isinstance(e, dict) and e.get("id") and _parse(e.get("at")) is not None:
                by_id.setdefault(e["id"], e)
    return Alarm(sorted(by_id.values(), key=lambda e: (_parse(e["at"]), str(e["id"]))))


def add_event(kind, at, event_id=None, **fields):
    """Write one event (a no-op if this machine already has one with event_id)."""
    event = dict({"id": event_id or uuid.uuid4().hex, "type": kind, "at": _iso(at), "device": DEVICE}, **fields)
    with locked(PATH):
        data = read_json(PATH, {})
        events = data.get("events") if isinstance(data.get("events"), list) else []
        if any(isinstance(e, dict) and e.get("id") == event["id"] for e in events):
            return
        events.append(event)
        data["events"] = events
        write_json(PATH, data)


def set_time(value, sent_at, event_id=None):
    """The alarm time for the day after sent_at (and the days after it without their own). Returns that day."""
    day = sent_at.date() + timedelta(days=1)
    add_event(TIME, sent_at, event_id, value=value, for_day=day.isoformat())
    return day


# ── what the bot remembers on this machine ──

def load_state():
    state = read_json(STATE_PATH, {})
    return state if isinstance(state, dict) else {}


def save_state(state):
    write_json(STATE_PATH, state)


def read_past(moment, now):
    """Whether your DMs were read up to `moment` on this machine, so a photo sent by then would be known (or reading
    them has failed for so long that it doesn't wait anymore)."""
    until = Discord_Inbox.read_until()
    return (until is not None and until >= moment) or now >= moment + timedelta(hours=ALARM_JUDGE_ANYWAY_HOURS)
