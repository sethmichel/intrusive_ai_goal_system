import os
from datetime import date, datetime, time as dtime, timedelta

import Discord_Inbox
import Oura_Data
import Settings
import Violations
from App_Log import log
from Config import BEDTIME_LATEST, HEALTH_DIR, OURA_IMPORT_DAYS, SLEEP_MISSING_NIGHTS
from Json_Files import read_json, write_json
from Push_Notifier import notify
from Work_Goals import day_label, hour_label

'''
v2.0: sleep, from the Oura ring's data (Oura_Data.py). A night belongs to the day you woke up (Oura's "day").

SECRET: everything that comes from Oura, on the level of API keys (CLAUDE.md, "Secrets"). Never put a real value, or a
fact read from the data, in code, comments, docs, tests, logs, commit messages or chat. Counts and field names are fine.

  nights(today)  newest first, one dict for every day from the first one the ring has data for until today:
      day        the day you woke up
      sleep      the night's `sleep` record (its long_sleep, the longest if there are several), or None
      naps       the other confirmed sleeps that day (NAP_TYPES); "rest" (you rejected it) and "deleted" are ignored
      bed, late  when you went to bed (the start of the day's first long_sleep: waking up in the middle of the night
                 can split it in two), or None, and whether that's after BEDTIME_LATEST
      score      daily_sleep's record (score + contributors), or None
      readiness  daily_readiness's record, or None
      spo2       average blood oxygen in %, or None
      missing    None, NOT_YET (today: the phone may not have synced yet) or NO_DATA (the ring wasn't worn)

Violations (the free pass never applies; judge(), on the lead machine):
  - BEDTIME: going to bed after BEDTIME_LATEST (12:15 AM; by the minute, 12:15 itself is fine). It goes in the next report
    after the data came in. It stays even if the bedtime is edited in Oura's app afterwards.
  - SLEEP_MISSING: SLEEP_MISSING_NIGHTS nights in a row without any sleep data, not counting last night, which may not have synced yet.
    It goes in the next DAY's report, not that morning's, so there's a day left to sync the ring: if any of those nights
    has data by then, it's taken out (recheck). A longer stretch is one violation per 3 nights. Only judged on a
    day the data really was imported: Oura being down or logged out is never held against you.
That a rule was broken, and for which night, is all the friend and violations.json ever get: no times, no scores (so not
even the real bedtime as the violation's time). The log only gets that there was one.
The rules start with the night after the day they first ran (the shared setting RULES_FROM).

remind(): not a violation. When the PC is up for the morning's report and last night isn't there, the bot asks you once
to sync the ring.
'''

NIGHT_TYPE = "long_sleep"
NAP_TYPES = ("sleep", "late_nap")
NOT_YET, NO_DATA = "not yet", "no data"
RULES_FROM = "sleep_rules_from"
MISSING_KEY, LATE_KEY = "sleep-missing-", "sleep-late-"
STATE_PATH = os.path.join(HEALTH_DIR, "sleep_reminder.json")  # local: {"reminded_on": date}
LIMIT_TEXT = hour_label(*BEDTIME_LATEST)


def _bedtime(periods):
    return min(filter(None, (Oura_Data.moment(p.get("bedtime_start")) for p in periods if p.get("type") == NIGHT_TYPE)),
               default=None)


def is_late(day, bed):
    return bed is not None and bed.replace(second=0, microsecond=0) > datetime.combine(day, dtime(*BEDTIME_LATEST))


def nights(today):
    by_day = {}
    for r in Oura_Data.records("sleep"):
        if r.get("type") in (NIGHT_TYPE, *NAP_TYPES):
            by_day.setdefault(Oura_Data.day_of(r), []).append(r)
    scores, readiness, spo2 = (Oura_Data.by_day(e) for e in ("daily_sleep", "daily_readiness", "daily_spo2"))
    days = [d for d in [*by_day, *scores] if d and d <= today]
    result = []
    day = today
    while days and day >= min(days):
        periods = by_day.get(day, [])
        sleep = max((p for p in periods if p.get("type") == NIGHT_TYPE),
                    key=lambda p: p.get("total_sleep_duration") or 0, default=None)
        bed = _bedtime(periods)
        oxygen = (spo2.get(day) or {}).get("spo2_percentage")
        result.append({
            "day": day, "sleep": sleep, "naps": [p for p in periods if p.get("type") in NAP_TYPES],
            "bed": bed, "late": is_late(day, bed), "score": scores.get(day), "readiness": readiness.get(day),
            "spo2": oxygen.get("average") if isinstance(oxygen, dict) else None,
            "missing": None if periods or day in scores else NOT_YET if day == today else NO_DATA})
        day -= timedelta(days=1)
    return result


def suggestion():
    """Oura's latest bedtime advice: its sleep_time record ("status", "recommendation", "optimal_bedtime"), or None."""
    return max(Oura_Data.records("sleep_time"), key=lambda r: r["day"], default=None)


# ── the rules (the tracker, on the lead machine) ──

def rules_text():
    return (f"Going to bed after {LIMIT_TEXT} goes in your friend's report, and so do {SLEEP_MISSING_NIGHTS} nights in a "
            f"row without data (last night never counts: it may not have synced yet). Sync the ring in Oura's app.")


def _rules_from(today):
    try:
        return date.fromisoformat(Settings.get(RULES_FROM))
    except (TypeError, ValueError):
        Settings.set_value(RULES_FROM, today.isoformat())
        log(f"sleep: nights after {today} are judged")
        return today


def _imported_today(now):
    at = Oura_Data.imported_at("sleep")
    return at is not None and at.date() == now.date()


def _missing_text(first, last):
    return f"My ring has no sleep data for {(last - first).days + 1} nights in a row ({day_label(first)} to {day_label(last)})"


def missing_stretches(found):
    """[(first, last)] of every SLEEP_MISSING_NIGHTS missing nights in a row in `found` (nights(), newest first). A night
    is only ever in one of them."""
    stretches, run = [], []
    for night in reversed(found):
        run = run + [night["day"]] if night["missing"] == NO_DATA else []
        if len(run) == SLEEP_MISSING_NIGHTS:
            stretches.append((run[0], run[-1]))
            run = []
    return stretches


def judge(now=None):
    now = now or datetime.now()
    today = now.date()
    start = _rules_from(today)
    if not _imported_today(now):
        return
    found = [n for n in nights(today) if n["day"] > start]
    oldest = today - timedelta(days=OURA_IMPORT_DAYS)
    for n in found:
        if n["late"] and n["day"] >= oldest:
            before = n["day"] - timedelta(days=1)
            Violations.record(
                Violations.BEDTIME, f"{LATE_KEY}{n['day']}",
                f"I went to bed after {LIMIT_TEXT} (the night from {day_label(before)} to {day_label(n['day'])})",
                datetime.combine(n["day"], dtime(*BEDTIME_LATEST)), day=n["day"], now=now, due=Violations.report_time_after(now))
    for first, last in missing_stretches(found):
        if last >= oldest:
            report = datetime.combine(today + timedelta(days=1), Violations.report_time_after(now).time())
            Violations.record(Violations.SLEEP_MISSING, f"{MISSING_KEY}{first}", _missing_text(first, last), now, day=last,
                              now=now, due=report)


def recheck(violation, now):
    """The last check before the friend's report (Violations.py), for SLEEP_MISSING: None if one of those nights has data now."""
    first = date.fromisoformat(violation["key"][len(MISSING_KEY):])
    stretch = {first + timedelta(days=i) for i in range(SLEEP_MISSING_NIGHTS)}
    synced = any(n["day"] in stretch and n["missing"] is None for n in nights(now.date()))
    return None if synced else violation.get("text")


def remind(now=None, say=None):
    """Once a day, from the report's wake-up on (on the lead machine): last night's data isn't there after an import."""
    now = now or datetime.now()
    today = now.date()
    imported = Oura_Data.imported_at("sleep")
    if (imported is None or not Oura_Data.morning(today) <= imported <= now
            or read_json(STATE_PATH, {}).get("reminded_on") == today.isoformat()):
        return
    found = nights(today)
    if not found or found[0]["missing"] is None:
        return
    write_json(STATE_PATH, {"reminded_on": today.isoformat()})
    in_a_row = next((i for i, n in enumerate(found) if n["missing"] is None), len(found))
    text = ("There's no sleep data from last night. Open Oura's app to sync your ring, and charge it if it's empty." +
            (f" That's {in_a_row} nights in a row now." if in_a_row > 1 else "") +
            f" {SLEEP_MISSING_NIGHTS} nights in a row without data, not counting last night, go in your friend's report.")
    if (say or Discord_Inbox.say)(text) is None:
        notify(text)
