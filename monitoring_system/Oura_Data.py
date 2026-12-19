import os
import threading
from datetime import date, datetime, time as dtime, timedelta

import Oura
import Sync
from App_Log import log
from Config import (DIGEST_HOUR, HEALTH_DIR, IS_LAPTOP, OURA_APP_PATH, OURA_ERROR_RETRY_SECONDS, OURA_FIRST_IMPORT_DAYS,
                    OURA_IMPORT_DAYS, OURA_IMPORT_EVERY_HOURS, OURA_OFFLINE_RETRY_SECONDS, OURA_PROBLEM_PUSH_HOURS,
                    REPORT_WAKE_MINUTES_BEFORE)
from Json_Files import locked, read_json, write_json
from Push_Notifier import notify

'''
v2.0: imports the Oura ring's sleep and activity and stores it. Sleep.py (with its rules) and Exercise.py read it from
here.

SECRET: everything that comes from Oura, on the level of API keys (CLAUDE.md, "Secrets"). Never put a real value, or a
fact read from the data, in code, comments, docs, tests, logs, commit messages or chat. Counts and field names are fine.
It's stored only in the files below; the GUI shows it at runtime.

  tick(now)          the tracker, every accountability run: imports when it's due (the PC only; Oura.py says why)
  import_now(now)    import right now (tick, and the GUI's "Import now"). Returns the problem's text, or None
  records(endpoint)  what's stored for one endpoint, oldest first, on either machine
  imported_at(endpoint)  when that endpoint last came in, on either machine (None: never)
  status()           {"updated_at": the last import that stored something, "problem": text or None (the PC only)}

When: at the PC's wake-up for the friend's report (DIGEST_HOUR minus REPORT_WAKE_MINUTES_BEFORE), so it needs no
wake-up of its own, and whenever the last full import is OURA_IMPORT_EVERY_HOURS old. The ring's data only reaches
Oura once the phone app has synced, so a night can be missing in the morning and there later: every import asks for the
last OURA_IMPORT_DAYS before the last full import again and replaces them (an entry deleted or changed in Oura's app
follows, and a PC that was off for weeks leaves no hole).

Stored in the PC's sync folder (oura_data_SECRETS.json; data/health/ with sync off), Oura's records as they came:
  {"updated_at": "...", "imported_at": {"<endpoint>": "..."}, "data": {"<endpoint>": [record, ...]}}
minus DROPPED_FIELDS.

A problem: each endpoint is asked by itself, so one failing doesn't lose the others. The phone gets a push once a day
while it lasts: at once when only a new login helps, else after OURA_PROBLEM_PUSH_HOURS. Without the app's secrets file
(OURA_APP_PATH) Oura was never set up, and tick does nothing.
'''

ENDPOINTS = ("daily_sleep", "sleep", "sleep_time", "daily_readiness", "daily_spo2", "daily_activity", "workout")
DROPPED_FIELDS = {"daily_activity": ("met",)}  # 1440 numbers a day nobody reads

LOCAL_PATH = os.path.join(HEALTH_DIR, Sync.OURA_DATA)
PATH = Sync.own_path(Sync.OURA_DATA, LOCAL_PATH)
STATE_PATH = os.path.join(HEALTH_DIR, "oura_import.json")  # local: {"tried_at", "ok_at", "failing_since", "problem",
#                                                            "needs_login", "offline", "pushed_on"}

_importing = threading.Lock()


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


# ── reading ──

def _stored():
    """The newest stored data of any machine (only the PC writes it)."""
    files = [raw for _, raw in Sync.read_all(Sync.OURA_DATA, LOCAL_PATH, {}) if isinstance(raw.get("data"), dict)]
    return max(files, key=lambda raw: str(raw.get("updated_at") or ""), default={})


def records(endpoint):
    items = _stored().get("data", {}).get(endpoint)
    return [r for r in items if isinstance(r, dict) and r.get("day")] if isinstance(items, list) else []


def imported_at(endpoint):
    times = _stored().get("imported_at")
    return _parse(times.get(endpoint)) if isinstance(times, dict) else None


def status():
    return {"updated_at": _parse(_stored().get("updated_at")),
            "problem": None if IS_LAPTOP else read_json(STATE_PATH, {}).get("problem")}


# ── importing (the PC) ──

def _store(fetched, start, now):
    with locked(PATH):
        raw = read_json(PATH, {})
        data = raw["data"] if isinstance(raw.get("data"), dict) else {}
        for endpoint, new in fetched.items():
            dropped = DROPPED_FIELDS.get(endpoint, ())
            new = [{k: v for k, v in r.items() if k not in dropped} for r in new if isinstance(r, dict) and r.get("day")]
            ids = {r.get("id") for r in new}
            old = data[endpoint] if isinstance(data.get(endpoint), list) else []
            kept = [r for r in old if r["day"] < start.isoformat() and r.get("id") not in ids]
            data[endpoint] = sorted(kept + new, key=lambda r: r["day"])
        times = raw["imported_at"] if isinstance(raw.get("imported_at"), dict) else {}
        write_json(PATH, {"updated_at": _iso(now), "imported_at": {**times, **{e: _iso(now) for e in fetched}},
                          "data": data})


def import_now(now=None, get_all=None):
    """Ask Oura for the last days and store them. Returns None, or the problem's text (what did come is stored anyway).
    Blocks for the network."""
    now, get_all = now or datetime.now(), get_all or Oura.get_all
    with _importing:
        last = _parse(read_json(STATE_PATH, {}).get("ok_at")) if read_json(PATH, {}).get("data") else None
        oldest = now.date() - timedelta(days=OURA_FIRST_IMPORT_DAYS)
        start = max(oldest, min(last, now).date() - timedelta(days=OURA_IMPORT_DAYS)) if last else oldest
        # a day further than today: some endpoints leave the end date itself out
        params = {"start_date": start.isoformat(), "end_date": (now.date() + timedelta(days=1)).isoformat()}
        fetched, errors = {}, []
        for endpoint in ENDPOINTS:
            try:
                fetched[endpoint] = get_all(endpoint, params)
            except Oura.OuraError as e:
                errors.append(e)
                if e.offline:
                    break  # the others would each wait for the network too
        if fetched:
            _store(fetched, start, now)
        problem = " ".join(dict.fromkeys(str(e) for e in errors)) or None
        _save_state(now, problem, any(e.needs_login for e in errors), any(e.offline for e in errors))
    return problem


def _save_state(now, problem, needs_login, offline):
    with locked(STATE_PATH):
        state = read_json(STATE_PATH, {})
        if problem != state.get("problem"):
            log(f"WARNING: Oura import: {problem}" if problem else "Oura import: working again")
        state.update(tried_at=_iso(now), problem=problem, needs_login=needs_login, offline=offline)
        if problem is None:
            state.update(ok_at=_iso(now), failing_since=None)
        elif not state.get("failing_since"):
            state["failing_since"] = _iso(now)
        write_json(STATE_PATH, state)


def morning(day):
    """When the PC wakes up for that day's report: the day's main import."""
    return datetime.combine(day, dtime(DIGEST_HOUR)) - timedelta(minutes=REPORT_WAKE_MINUTES_BEFORE)


def due(now, state):
    tried, ok = _parse(state.get("tried_at")), _parse(state.get("ok_at"))
    if state.get("problem") and tried:
        wait = OURA_OFFLINE_RETRY_SECONDS if state.get("offline") else OURA_ERROR_RETRY_SECONDS
        return not 0 <= (now - tried).total_seconds() < wait
    if ok is None or not 0 <= (now - ok).total_seconds() < OURA_IMPORT_EVERY_HOURS * 3600:
        return True
    return ok < morning(now.date()) <= now


def tick(now=None, get_all=None, push=None):
    now = now or datetime.now()
    if IS_LAPTOP or not os.path.exists(OURA_APP_PATH) or not due(now, read_json(STATE_PATH, {})):
        return
    if import_now(now, get_all) is None:
        return
    with locked(STATE_PATH):
        state = read_json(STATE_PATH, {})
        failing = now - (_parse(state.get("failing_since")) or now)
        if state.get("pushed_on") == now.date().isoformat() or not (
                state.get("needs_login") or failing >= timedelta(hours=OURA_PROBLEM_PUSH_HOURS)):
            return
        state["pushed_on"] = now.date().isoformat()
        write_json(STATE_PATH, state)
    how = " On the PC: python monitoring_system/Oura.py --login" if state["needs_login"] else ""
    (push or notify)(f"Sleep and exercise data isn't coming in from Oura. {state['problem']}{how}")


# ── what Sleep.py and Exercise.py share ──

def moment(text):
    """Oura's time ("2026-01-01T23:10:00.000-05:00") as the clock showed it there, or None."""
    parsed = _parse(text.replace("Z", "+00:00") if isinstance(text, str) else None)
    return parsed.replace(tzinfo=None) if parsed else None


def day_of(record):
    try:
        return date.fromisoformat(record["day"])
    except (TypeError, ValueError):
        return None


def by_day(endpoint):
    """{date: its record} for an endpoint with one record a day."""
    return {day_of(r): r for r in records(endpoint) if day_of(r)}
