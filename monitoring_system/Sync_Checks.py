import os
from datetime import date, datetime, time as dtime, timedelta

import Sync
import Violations
from App_Log import log
from Config import (
    ACCOUNTABILITY_DIR,
    MACHINE_SILENT_DAYS,
    MACHINE_SILENT_WARN_DAYS_BEFORE,
    SYNC_LATE_HOURS,
)
from Json_Files import locked, read_json, write_json

'''
the two violations about the other machine (two-machine sync, Sync.py). The tracker runs check() every
SYNC_STATUS_SECONDS on each machine, about the other one; both are recorded by the machine that notices
(Violations.record, so they're pushed to the phone and go in the friend's 9 AM report like any other).

"Synced late": the other machine ran on day D, but its data for D reached this machine more than
SYNC_LATE_HOURS (24h) after D ended -- it wasn't syncing. Judged from the other machine's status.json, which has
a record per day it ran ({"first", "last"} alive times, "last" growing while it runs). This machine can only
tell "it arrived late" from "I wasn't looking" with its own checks, so: a day D record of the other machine that
appears (or grows) at a check counts as late only if this machine's PREVIOUS connected check was already
DOWNLOAD_GRACE_SECONDS past D's end + 24h -- this machine was running, online and had Google Drive running then
(Sync.connected), and D's data still wasn't there. So a machine that was off itself, or offline, or just
started, never blames the other one for its own gap. Report: "the laptop didn't sync for N days" (N = the days
that arrived late at one check); key sync_late:<device>:<first late day>.

"Went silent": the other machine's last_alive is MACHINE_SILENT_DAYS (7) days old while this machine runs
(and is connected, so it would have seen a newer one). One violation per silent stretch (key: the device and
its last_alive). Warnings first, to the phone and as a popup here, never to the friend: when the silence
reaches MACHINE_SILENT_DAYS minus each of MACHINE_SILENT_WARN_DAYS_BEFORE (5 and 6 days), once each per
stretch. The stretch ends (and its warnings reset) when the machine checks in again.

Nothing happens while sync is off or the other machine has no folder (it's never been set up).

File (data/accountability/, local: only this machine reads it):
  sync_seen.json  {"last_connected_check": iso,
                   "peers": {device: {"days": {"YYYY-MM-DD": the "last" seen},
                                      "silent": {"since": its last_alive, "warned": [days before], "reported": bool}}}}
'''

SEEN_PATH = os.path.join(ACCOUNTABILITY_DIR, "sync_seen.json")
DOWNLOAD_GRACE_SECONDS = 1800  # Drive can take a little while to bring a file down; this much slack
DAYS_KEPT = 120


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def _day_label(d):
    return f"{d:%a} {d.month}/{d.day}"


def _when(moment):
    return f"{_day_label(moment.date())} at {moment.hour % 12 or 12}:{moment.minute:02d} " \
           f"{'AM' if moment.hour < 12 else 'PM'}"


def check(now=None, connected=None, warn=None):
    """Look at the other machine(s). Records the violations; returns the warning texts (already pushed to the
    phone; the caller shows them as popups). `connected` replaces Sync.connected(now) and `warn` the phone push
    (tests)."""
    now = now or datetime.now()
    others = Sync.peers()
    if not others:
        return []
    if connected is None:
        connected = Sync.connected(now)
    if warn is None:
        from Push_Notifier import notify  # here: tests pass their own
        warn = lambda text: notify(text, priority=1)
    records, warnings = [], []
    with locked(SEEN_PATH):
        seen = read_json(SEEN_PATH, {})
        prev = _parse(seen.get("last_connected_check"))
        peers_seen = seen.setdefault("peers", {})
        for device in others:
            status = Sync.status_of(device)
            entry = peers_seen.setdefault(device, {})
            records += _late_days(device, status, entry, prev, now)
            found_records, found_warnings = _silence(device, status, entry, connected, now)
            records += found_records
            warnings += found_warnings
        if connected:
            seen["last_connected_check"] = _iso(now)
        write_json(SEEN_PATH, seen)
    for record in records:
        Violations.record(*record, now=now)
    for text in warnings:
        log(f"sync: warning: {text}")
        warn(text)
    return warnings


def _late_days(device, status, entry, prev, now):
    """The "synced late" violation (as Violations.record arguments) for days that arrived late at this check."""
    days = status.get("days") if isinstance(status.get("days"), dict) else {}
    seen_days = entry.get("days") if isinstance(entry.get("days"), dict) else {}
    late = []
    for day_text, record in days.items():
        last = record.get("last") if isinstance(record, dict) else None
        if not last or seen_days.get(day_text) == last:
            continue  # nothing new for that day
        seen_days[day_text] = last
        try:
            day = date.fromisoformat(day_text)
        except ValueError:
            continue
        window_end = datetime.combine(day + timedelta(days=1), dtime.min) + timedelta(hours=SYNC_LATE_HOURS)
        if prev is not None and (prev - window_end).total_seconds() >= DOWNLOAD_GRACE_SECONDS:
            late.append(day)
    entry["days"] = dict(sorted(seen_days.items())[-DAYS_KEPT:])
    if not late:
        return []
    late.sort()
    name = Sync.label(device)
    span = _day_label(late[0]) if len(late) == 1 else f"{_day_label(late[0])} to {_day_label(late[-1])}"
    text = (f"{_day_label(now.date())}: the {name} didn't sync for {len(late)} day{'s' if len(late) != 1 else ''} "
            f"(its activity tracker data for {span} arrived more than {SYNC_LATE_HOURS} hours after the day ended)")
    return [(Violations.SYNC_LATE, f"sync_late:{device}:{late[0].isoformat()}", text, now)]


def _silence(device, status, entry, connected, now):
    """(violation records, warning texts) for the other machine not checking in."""
    last_alive = _parse(status.get("last_alive"))
    if last_alive is None:
        return [], []
    silent = entry.get("silent") if isinstance(entry.get("silent"), dict) else {}
    if silent.get("since") != _iso(last_alive):
        silent = {"since": _iso(last_alive), "warned": [], "reported": False}  # it checked in: a new stretch
    entry["silent"] = silent
    if not connected:
        return [], []  # this machine can't tell (offline, Drive not running, just started)
    days = (now - last_alive).total_seconds() / 86400
    name = Sync.label(device)
    deadline = last_alive + timedelta(days=MACHINE_SILENT_DAYS)
    if days >= MACHINE_SILENT_DAYS:
        if silent["reported"]:
            return [], []
        silent["reported"] = True
        silent["warned"] = sorted(set(MACHINE_SILENT_WARN_DAYS_BEFORE))
        text = (f"{_day_label(deadline.date())}: the {name} hasn't checked in for {MACHINE_SILENT_DAYS} days (its "
                f"activity tracker last ran {_when(last_alive)})")
        return [(Violations.WENT_SILENT, f"went_silent:{device}:{_iso(last_alive)}", text, deadline)], []
    reached = [b for b in MACHINE_SILENT_WARN_DAYS_BEFORE
               if days >= MACHINE_SILENT_DAYS - b and b not in silent["warned"]]
    if not reached:
        return [], []
    silent["warned"] = sorted(set(silent["warned"]) | set(reached))
    text = (f"The {name} hasn't checked in for {int(days)} days. Turn it on and leave it running a few minutes "
            f"with internet before {_when(deadline)} or this will be reported to your friend.")
    return [], [text]


def silent_warning_level(device, now):
    """For the GUI: how many days the other machine has been silent, if that's past the first warning, else None."""
    last_alive = Sync.last_alive(device)
    if last_alive is None:
        return None
    days = (now - last_alive).total_seconds() / 86400
    return int(days) if days >= MACHINE_SILENT_DAYS - max(MACHINE_SILENT_WARN_DAYS_BEFORE) else None
