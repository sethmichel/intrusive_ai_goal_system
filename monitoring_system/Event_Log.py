import subprocess
import xml.etree.ElementTree as ET
from collections import namedtuple
from datetime import datetime, timezone

'''
reads Windows' event log (wevtutil, no admin needed for the System and Application logs) for Run_Guard.py:
did the PC shut down / sign out / lose power, or keep running, after the tracker stopped? And (v1.8) for
Work_Push.py: when was the PC first unlocked or signed in to?

Times in and out are Unix epoch seconds (the log itself is in UTC). Every function raises EventLogError if
the log can't be read.

What's looked for (event id + provider, since ids alone collide between providers):
  session ends  User32 1074 (shutdown/restart started), Kernel-Power 109 (shutdown transition),
                Kernel-General 13 (OS shutting down), EventLog 6006 (clean shutdown), Winlogon 7002 (sign-out;
                Fast Startup "shutdowns" on this PC log only this, then hibernate)
  boots         Kernel-Boot 27 (every boot, Fast Startup included), Kernel-General 12, EventLog 6005,
                EventLog 6008 (the last shutdown was unexpected), Kernel-Power 41 (rebooted without a clean shutdown)
  sign-ins      Winlogon 7001 (a user signed in; the tracker starts at sign-in)
  unlocks       Winlogon 811 in its own log (Microsoft-Windows-Winlogon/Operational) with notification event 5;
                4 is a lock. (Security 4800/4801, the documented ones, need admin and auditing turned on.)
  activity      any event at all in System or Application: proof the PC was on at that moment (both logs see
                dozens of events an hour) -- unless it was asleep then, see below
  crashes       Application Error 1000 / Application Hang 1002 naming the tracker's process id
  sleep         Kernel-Power 506 / 507 (into / out of Modern Standby, what laptops do instead of S3 sleep),
                Kernel-Power 42 / 107 (into / out of sleep or hibernate). A boot also ends one (power lost
                while asleep, or resuming from hibernate). See design_docs/how_laptops_work.md: in Modern Standby Windows
                freezes the tracker but keeps logging events, so events while asleep aren't "the PC was on".

User32 1074 also names who started a shutdown and why (e.g. Windows Update's MoUsoCoreWorker.exe, "Service pack
(Planned)"); shutdown_initiator() reads that for the log.
'''

NS = "{http://schemas.microsoft.com/win/2004/08/events/event}"
CREATE_NO_WINDOW = 0x08000000  # no console window flashing up under pythonw
TIMEOUT_SECONDS = 30

Event = namedtuple("Event", "time id provider data")  # time: epoch seconds

SESSION_END = {
    ("User32", 1074), ("Microsoft-Windows-Kernel-Power", 109), ("Microsoft-Windows-Kernel-General", 13),
    ("EventLog", 6006), ("Microsoft-Windows-Winlogon", 7002),
}
BOOT = {
    ("Microsoft-Windows-Kernel-Boot", 27), ("Microsoft-Windows-Kernel-General", 12), ("EventLog", 6005),
    ("EventLog", 6008), ("Microsoft-Windows-Kernel-Power", 41),
}
LOGON = {("Microsoft-Windows-Winlogon", 7001)}
WINLOGON_LOG = "Microsoft-Windows-Winlogon/Operational"
WINLOGON_NOTIFICATION = 811
UNLOCKED = "5"  # what Winlogon told its subscribers
CRASH = {("Application Error", 1000), ("Application Hang", 1002)}
SLEEP_START = {("Microsoft-Windows-Kernel-Power", 506), ("Microsoft-Windows-Kernel-Power", 42)}
SLEEP_END = {("Microsoft-Windows-Kernel-Power", 507), ("Microsoft-Windows-Kernel-Power", 107)}
# Modern Standby wakes up for a second or two every few hours (maintenance) and goes straight back to sleep:
# awake stretches shorter than this count as still asleep
SLEEP_BLIP_SECONDS = 60
SLEEP_LOOKBACK_SECONDS = 2 * 86400  # how far back to look for the sleep that `after` may fall in


class EventLogError(Exception):
    pass


def _utc(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _epoch(system_time):
    # e.g. "2026-12-03T10:12:42.1234567Z": 7 fraction digits, which fromisoformat (3.10) can't take
    return datetime.strptime(system_time[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()


def query(log_name, after, before, ids=None, count=None):
    """Events in log_name with after <= time <= before (epoch seconds), oldest first."""
    condition = f"TimeCreated[@SystemTime>='{_utc(after)}' and @SystemTime<='{_utc(before)}']"
    if ids:
        condition = "(" + " or ".join(f"EventID={i}" for i in sorted(ids)) + ") and " + condition
    command = ["wevtutil", "qe", log_name, f"/q:*[System[{condition}]]", "/f:xml"]
    if count:
        command.append(f"/c:{count}")
    try:
        result = subprocess.run(command, capture_output=True, timeout=TIMEOUT_SECONDS,
                                creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise EventLogError(f"wevtutil didn't run: {type(e).__name__}") from None
    if result.returncode != 0:
        raise EventLogError(f"wevtutil failed ({result.returncode}): "
                            f"{result.stderr.decode('utf-8', 'replace').strip()[:200]}")
    try:
        root = ET.fromstring("<events>" + result.stdout.decode("utf-8", "replace") + "</events>")
    except ET.ParseError as e:
        raise EventLogError(f"unreadable wevtutil output: {e}") from None
    events = []
    for element in root:
        system = element.find(NS + "System")
        if system is None:
            continue
        try:
            events.append(Event(
                _epoch(system.find(NS + "TimeCreated").get("SystemTime")),
                int(system.find(NS + "EventID").text),
                system.find(NS + "Provider").get("Name"),
                [d.text or "" for d in element.iter(NS + "Data")],
            ))
        except (AttributeError, TypeError, ValueError):
            continue
    events.sort(key=lambda e: e.time)
    return events


def _first_of(kinds, after, before):
    if after >= before:
        return None
    ids = {event_id for _, event_id in kinds}
    for event in query("System", after, before, ids):
        if (event.provider, event.id) in kinds:
            return event.time
    return None


def first_session_end(after, before):
    """Epoch of the first shutdown / sign-out event in [after, before], or None."""
    return _first_of(SESSION_END, after, before)


def first_boot(after, before):
    """Epoch of the first boot event in [after, before], or None."""
    return _first_of(BOOT, after, before)


def first_logon(after, before):
    """Epoch of the first sign-in in [after, before], or None."""
    return _first_of(LOGON, after, before)


def first_unlock(after, before):
    """Epoch of the first unlock or sign-in in [after, before], or None."""
    if after >= before:
        return None
    times = [event.time for event in query(WINLOGON_LOG, after, before, {WINLOGON_NOTIFICATION})
             if event.data and event.data[0] == UNLOCKED]
    logon = first_logon(after, before)
    if logon is not None:
        times.append(logon)
    return min(times) if times else None


def first_activity(after, before):
    """Epoch of the first event of any kind in System or Application within [after, before], or None."""
    if after >= before:
        return None
    times = [events[0].time for events in (query(log, after, before, count=1) for log in ("System", "Application"))
             if events]
    return min(times) if times else None


def sleep_periods(after, before):
    """[(start, end)] epochs when the PC was asleep (Modern Standby, sleep or hibernate) within [after, before],
    oldest first, clipped to that range. Brief maintenance wake-ups (under SLEEP_BLIP_SECONDS) count as asleep.
    A sleep ended by a boot (power lost while asleep, hibernate resume) ends at the boot; one still going at
    `before` ends there."""
    if after >= before:
        return []
    kinds = SLEEP_START | SLEEP_END | BOOT
    events = [e for e in query("System", after - SLEEP_LOOKBACK_SECONDS, before, {i for _, i in kinds})
              if (e.provider, e.id) in kinds]
    periods = []  # [start, end, ended_by_boot]
    start = None
    for event in events:
        key = (event.provider, event.id)
        if key in SLEEP_START:
            if start is None:
                start = event.time
        elif start is not None:
            periods.append([start, event.time, key in BOOT])
            start = None
    if start is not None:
        periods.append([start, before, False])
    merged = []
    for period in periods:
        if merged and not merged[-1][2] and period[0] - merged[-1][1] < SLEEP_BLIP_SECONDS:
            merged[-1][1:] = [max(merged[-1][1], period[1]), period[2]]
        else:
            merged.append(period)
    return [(max(s, after), min(e, before)) for s, e, _ in merged if e > after and s < before]


def shutdown_initiator(after, before):
    """'<process>: <reason>' of the first User32 1074 (shutdown/restart started) in [after, before], or None."""
    if after >= before:
        return None
    for event in query("System", after, before, {1074}):
        if event.provider == "User32" and len(event.data) >= 3:
            process = event.data[0].split(" (")[0].rsplit("\\", 1)[-1]
            return f"{process}: {event.data[2]}"
    return None


def crashed(pid, after, before):
    """Whether Windows logged a crash or hang of process `pid` in [after, before]."""
    if after >= before:
        return False
    wanted = {hex(pid).lower(), str(pid)}
    for event in query("Application", after, before, {event_id for _, event_id in CRASH}):
        if (event.provider, event.id) in CRASH and any(d.strip().lower() in wanted for d in event.data):
            return True
    return False
