import os
import threading
from datetime import date, datetime, time as dtime, timedelta

import Discord_Notifier
import Sync
from App_Log import log
from Config import ACCOUNTABILITY_DIR, DIGEST_HOUR, DIGEST_RETRY_SECONDS, REPORT_SYNC_SECONDS
from Json_Files import locked, read_json, write_json
from Push_Notifier import notify_long, send_long_push

'''
violations and the friend's daily report.

A violation is anything the friend gets told about: a missed or unset work goal, no 5-hour work day in a
week, a missed photo check period or a costly change to a check (v1.8), an overdue subgoal or no next subgoal
set in time, going to bed too late or nights without sleep data (v2.0), the tracker being shut off outside an update window, and opening an update window. The modules
that judge those (Work_Goals, Photo_Checks, Long_Term_Goals, Sleep, Run_Guard, Update_Window) call record().

When a violation is recorded:
  - it's pushed to your phone right away (Pushover), with the same line the friend will see
  - it waits for the next report. Its report time is the first DIGEST_HOUR:00 (9 AM) at or after it happened,
    so yesterday's violations go out this morning (a work goal can still be met at 11:30 PM, and 9 AM is when
    you and your friend will both see it). Sleep.py picks its own report time (`due`).

The report: one Discord message a day (Discord_Notifier.py) with every waiting violation whose report time
has come, grouped by kind, each group under your own words from the Discord info file. It goes out at 9 AM,
or the first moment after that the tracker runs (PC off or tracker down at 9 AM). At most one report per
9 AM "slot": a violation that becomes due after today's report went out waits for tomorrow's (and a late
report that would go out less than an hour before the next 9 AM waits for it instead). A report that
fails to send (offline, Discord down) is retried every DIGEST_RETRY_SECONDS; the failure is pushed to your
phone at most once a day. A sent report is pushed to your phone too, word for word, so a message never goes
to your friend without you seeing it. (A push failing never stops the Discord message.) Since v1.8 the bot also
DMs you (user_snowflake_id) the exact same messages right after your friend gets them, each under a line saying it's
a copy (REPORT_COPY_LABEL): the report, and Claude's joke/poem if it went out. One try; whether it went is kept in the report record (copy_to_user_sent).

Free pass: a work goal violation for a day you used your free pass on is dropped ("excused") instead of being
sent; the pass can only be used on the day itself, so by the report it's final. It never excuses photo checks.

The last check before sending: every work goal, photo check period and missing sleep data violation in the report is
checked again against the newest data (Work_Goals.recheck, Photo_Checks.recheck, Sleep.recheck). If it doesn't hold anymore (the other
machine's work time or approved photo arrived late), it's taken out ("withdrawn", for good) and the phone gets a note; your
friend never sees it. Nothing waits for that: it's only a recheck of what's already there.

Days are judged from `tracking_start` on: the first full day after v1.6 first ran (install day may already
be past 3 PM). Violations that aren't about a day (the tracker shut off, update windows) count from install.

File, in this machine's sync folder (Sync.py), or data/accountability/ when sync is off:
  violations.json  {"tracking_start": date,
                    "violations": [{"key", "section", "text", "day", "occurred_at", "recorded_at", "due_at",
                                    "excusable_by_pass", "status": waiting|sent|excused|withdrawn, "sent_at"}],
                    "reports": {slot date: {"tried_at", "sent_at", "keys", "why"}},
                    "failure_pushed_on": date}
Two machines: each records into its own file; everything reads the merged pool (merged_state): violations by
key (a key recorded anywhere isn't recorded again; sent anywhere = sent), reports by slot (sent anywhere =
sent), the earliest tracking_start. A machine that changes a violation found in the other machine's file (sent,
excused, withdrawn) writes its own copy of it. Only one machine sends the report (Sync.can_judge, and Sync.drive_ready:
Google Drive has to be running; both checked by Accountability.py). The other one knows it went out once Drive has
brought it this file, so for REPORT_SYNC_SECONDS after sending (syncing_report) a popup asks you to leave the computer
on and Report_Wake.py keeps it awake.
'''

LOCAL_PATH = os.path.join(ACCOUNTABILITY_DIR, "violations.json")
PATH = Sync.own_path(Sync.VIOLATIONS, LOCAL_PATH)

WORK = "work"
LIBRARY = "library"  # v1.6-v1.7 library visits (replaced by photo checks in v1.8); kept so old violations show
PHOTO_CHECK = "photo_check"  # v1.8 (Photo_Checks.py): a missed period, or changing / deleting / re-adding a check
ALARM = "alarm"  # v1.8: a missed wake-up alarm photo (Photo_Checks.judge), or turning the alarm off (Alarm.judge)
PHOTO_SECTIONS = (PHOTO_CHECK, ALARM)  # rechecked by Photo_Checks.recheck
GOAL = "goal"
APP_CLOSED = "app"
UPDATE_WINDOW = "update"
SYNC_LATE = "sync_late"  # the other machine's data arrived over a day late (Sync_Checks.py)
BEDTIME = "bedtime"  # v2.0: in bed too late (Sleep.py)
SLEEP_MISSING = "sleep_missing"  # v2.0: nights in a row without data from the ring (Sleep.py)
SECRET_SECTIONS = (BEDTIME, SLEEP_MISSING)  # from Oura's data, which is secret: the log never gets their text
WENT_SILENT = "went_silent"  # the other machine hasn't checked in for a week (Sync_Checks.py)

# report order; each section's intro is your own words from the Discord info file (its key), or the default
SECTIONS = (
    (WORK, "failed_daily_work_goal_message", "Work goals:"),
    (PHOTO_CHECK, "photo_check_message", "Photo checks (things I have to prove with a photo an AI checks; "
                                         "each one only goes by its number here):"),
    (ALARM, "alarm_check_message", "Wake-up alarm (I have to send a photo proving I'm up right after my alarm):"),
    (BEDTIME, "oura_bedtime_message", "Bedtime (my smart ring tracks my sleep):"),
    (SLEEP_MISSING, "oura_sleep_data_missing_message", "Missing sleep data (I have to wear my smart ring at night):"),
    (LIBRARY, None, "Library visits:"),  # old violations only: no key of its own
    (GOAL, "failed_subgoal_message", "Long-term goal:"),
    (APP_CLOSED, "app_closed_message", "The activity tracker was shut off:"),
    (UPDATE_WINDOW, "update_window_mode_message",
     "I opened an update window (it lets me close the activity tracker for a while, to fix it):"),
    (SYNC_LATE, "synced_late_message",
     "One of my computers didn't sync its activity tracker data in time (my PC and laptop share it):"),
    (WENT_SILENT, "device_went_silent_message",
     "One of my computers stopped checking in (its activity tracker hasn't run):"),
)

WAITING = "waiting"
SENT = "sent"
EXCUSED = "excused"
WITHDRAWN = "withdrawn"  # taken out by the last check before sending (newer data shows it didn't happen)
STATUS_RANK = {SENT: 4, WITHDRAWN: 3, EXCUSED: 2, WAITING: 1}  # one key on two machines: the most final wins
# the report's last line: it arrives the morning after, so most of what's in it is about yesterday
REPORT_TIMING_NOTE = ("(Violations pool together and are all sent at once at 9 AM the next morning, so most "
                      "of these are about yesterday.)")
# the line above your own copy of what the friend got, so the two can't be mixed up (the friend never sees these)
REPORT_COPY_LABEL = "Exact copy of the report sent:"
ADDITION_COPY_LABEL = "Exact copy of Claude's joke/poem sent after it:"
HOLD_BEFORE_NEXT_SECONDS = 3600  # a late report this close to the next 9 AM waits for it
MAX_KEPT = 1000  # oldest violations are forgotten past this (days older than ~2 months are never re-judged)

_listener = None  # fn(text) the tracker sets to show a popup on the PC when a violation is recorded
_send_lock = threading.Lock()
_sent_here_at = None  # when this machine last sent a report (this run)
SENDING, SENT_OUT, NOT_SENT = "sending", "sent out", "not sent"  # send_due_report's on_progress


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def set_listener(fn):
    global _listener
    _listener = fn


def report_time_after(moment):
    """The first DIGEST_HOUR:00 at or after `moment`."""
    slot = datetime.combine(moment.date(), dtime(DIGEST_HOUR))
    return slot if slot >= moment else slot + timedelta(days=1)


def slot_for(now):
    """The date of the latest DIGEST_HOUR:00 at or before `now` (the report "slot" now belongs to)."""
    return now.date() if now.hour >= DIGEST_HOUR else now.date() - timedelta(days=1)


def load_state():
    """This machine's own file (the one it writes)."""
    return read_json(PATH, {})


def _better(a, b):
    """Whether copy `a` of a violation beats copy `b` (same key, two machines)."""
    rank_a, rank_b = STATUS_RANK.get(a.get("status"), 0), STATUS_RANK.get(b.get("status"), 0)
    if rank_a != rank_b:
        return rank_a > rank_b
    return a.get("status") == SENT and str(a.get("sent_at") or "") < str(b.get("sent_at") or "")


def merged_state():
    """Every machine's violations, reports and tracking_start merged (see the top of this file). Don't modify
    what's returned: parts of it are the other machine's cached data (copy a violation before changing it)."""
    copies = Sync.read_all(Sync.VIOLATIONS, LOCAL_PATH, {})
    if len(copies) == 1:
        return copies[0][1]
    by_key, reports, starts = {}, {}, []
    for _, state in copies:
        for v in state.get("violations", []) if isinstance(state.get("violations"), list) else []:
            if isinstance(v, dict) and v.get("key"):
                old = by_key.get(v["key"])
                if old is None or _better(v, old):
                    by_key[v["key"]] = v
        for slot, entry in (state.get("reports") or {}).items() if isinstance(state.get("reports"), dict) else ():
            if not isinstance(entry, dict):
                continue
            old = reports.get(slot)
            if (old is None or (entry.get("sent_at") and (not old.get("sent_at") or entry["sent_at"] < old["sent_at"]))
                    or (not old.get("sent_at") and not entry.get("sent_at")
                        and str(entry.get("tried_at") or "") > str(old.get("tried_at") or ""))):
                reports[slot] = entry
        if state.get("tracking_start"):
            starts.append(str(state["tracking_start"]))
    merged = {"violations": sorted(by_key.values(), key=lambda v: str(v.get("recorded_at") or "")),
              "reports": dict(sorted(reports.items()))}
    if starts:
        merged["tracking_start"] = min(starts)
    return merged


def _upsert(state, violation):
    """Put this machine's copy of `violation` into its own `state` (replacing one with the same key)."""
    violations = state.setdefault("violations", [])
    for i, v in enumerate(violations):
        if v.get("key") == violation.get("key"):
            violations[i] = violation
            return
    violations.append(violation)


def tracking_start(now=None, create=False):
    """The first day that's judged (the earliest any machine has). With create=True (the tracker), set it to
    tomorrow if no machine has one yet."""
    try:
        return date.fromisoformat(merged_state()["tracking_start"])
    except (KeyError, TypeError, ValueError):
        pass
    if not create:
        return None
    with locked(PATH):
        state = load_state()
        if not state.get("tracking_start"):
            state["tracking_start"] = ((now or datetime.now()).date() + timedelta(days=1)).isoformat()
            state.setdefault("violations", [])
            write_json(PATH, state)
            log(f"violations: days are judged from {state['tracking_start']} on")
        return date.fromisoformat(state["tracking_start"])


def _log_text(section, text):
    return "(secret)" if section in SECRET_SECTIONS else text


def has(key):
    return any(v.get("key") == key for v in merged_state().get("violations", []))


def record(section, key, text, occurred_at, day=None, excusable_by_pass=False, now=None, notify=True, due=None):
    """Record a violation once (`key` makes repeats no-ops), push it to the phone and tell the listener. `due`: the
    report it goes in, if not the first one after occurred_at.
    Returns True if it was new."""
    now = now or datetime.now()
    due = due or report_time_after(occurred_at)
    with locked(PATH):
        if has(key):  # on any machine: a late-arriving duplicate isn't recorded (or pushed) twice
            return False
        state = load_state()
        violations = state.setdefault("violations", [])
        violations.append({
            "key": key, "section": section, "text": text,
            "day": (day or occurred_at.date()).isoformat(),
            "occurred_at": _iso(occurred_at), "recorded_at": _iso(now), "due_at": _iso(due),
            "excusable_by_pass": bool(excusable_by_pass), "status": WAITING, "sent_at": None,
        })
        state["violations"] = violations[-MAX_KEPT:]
        write_json(PATH, state)
    log(f"violation recorded ({section}): {_log_text(section, text)}")
    when = "your friend's next report" if due <= now else f"your friend's report at {_clock(due)}"
    if notify:
        notify_long(f"Recorded for {when}:\n{text}", priority=1)
        if _listener is not None:
            try:
                _listener(f"This goes in {when}:\n\n{text}")
            except Exception as e:  # a popup failing must never lose the violation
                log(f"WARNING: violation popup failed: {type(e).__name__}: {e}")
    return True


def _clock(moment):
    day = "today" if moment.date() == datetime.now().date() else \
        "tomorrow" if moment.date() == datetime.now().date() + timedelta(days=1) else f"{moment:%a} {moment.month}/{moment.day}"
    return f"{moment.hour % 12 or 12}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'} {day}"


def waiting(now=None):
    """Violations not sent yet, oldest first, each with its report time as "due" (datetime)."""
    result = []
    for v in merged_state().get("violations", []):
        if v.get("status") == WAITING:
            result.append(dict(v, due=_parse(v.get("due_at"))))
    return result


def recent(limit=60):
    """The most recent violations (any status, every machine), newest first."""
    return list(reversed(merged_state().get("violations", [])))[:limit]


def last_report():
    """(slot date, entry) of the latest report that was sent or tried (by any machine), or (None, None)."""
    reports = merged_state().get("reports", {})
    if not reports:
        return None, None
    slot = max(reports)
    return date.fromisoformat(slot), reports[slot]


def build_report(violations, now):
    lines = [f"Report from the malware, {now:%A, %B} {now.day}:"]
    for section, key, default in SECTIONS:
        items = [v for v in violations if v.get("section") == section]
        if not items:
            continue
        intro = (Discord_Notifier.load_section_message(key) if key else None) or default
        lines += ["", intro, *[f"- {v['text']}" for v in items]]
    lines += ["", REPORT_TIMING_NOTE]
    return "\n".join(lines)


def preview_report(now):
    """The report as it would go out at the next DIGEST_HOUR:00 (every waiting violation due by then, minus free-pass
    days; no rechecks, but photo check texts are rewritten as they'd be sent now), or None if there's nothing in it.
    For Claude's addition (AI_Addition.py)."""
    from Work_Goals import free_pass_days  # here: Work_Goals imports this module
    report_at = report_time_after(now)
    passes = {d.isoformat() for d in free_pass_days()}
    due = [v for v in merged_state().get("violations", [])
           if v.get("status") == WAITING and (_parse(v.get("due_at")) or now) <= report_at
           and not (v.get("excusable_by_pass") and v.get("day") in passes)]
    # photo check texts as they'd go out now: whether a check's name is shown can change after it was recorded
    due = [dict(v, text=_recheck(v, now) or v.get("text")) if v.get("section") in PHOTO_SECTIONS else v for v in due]
    return build_report(due, report_at) if due else None


def report_sent(slot):
    """Whether the report for `slot` (a date string) went out, on any machine."""
    return bool((merged_state().get("reports", {}).get(slot) or {}).get("sent_at"))


def syncing_report(now):
    """Whether this machine sent a report so recently that Google Drive may still be syncing that (sync on)."""
    return (Sync.enabled() and _sent_here_at is not None
            and now < _sent_here_at + timedelta(seconds=REPORT_SYNC_SECONDS))


def _send_copy_to_user(text):
    return Discord_Notifier.send_to_user(text)


def send_due_report(now=None, send=None, push=None, send_copy=None, on_progress=None):
    """Send the friend's report if one is due (see the top of this file). Safe to call any time; the tracker
    calls it every ACCOUNTABILITY_CHECK_SECONDS. Returns True if a report went out. `send`/`push` replace
    Discord_Notifier.send_message / Push_Notifier.send_long_push (tests). v1.8: once the friend has it, the same
    messages (the report, and Claude's addition if it went out), labeled as copies, go to the user on Discord: `send_copy`
    replaces that (a test that replaces `send` and not `send_copy` sends no copy). on_progress(SENDING) is called right
    before a report is sent, on_progress(SENT_OUT or NOT_SENT) once the result is saved; not at all if none is due."""
    now = now or datetime.now()
    if send_copy is None:
        send_copy = _send_copy_to_user if send is None else (lambda text: (False, "no copy in tests"))
    send = send or Discord_Notifier.send_message
    push = push or send_long_push
    if not _send_lock.acquire(blocking=False):
        return False  # another send is in progress
    try:
        return _send_due_report(now, send, push, send_copy, on_progress or (lambda stage: None))
    finally:
        _send_lock.release()


def _recheck(violation, now):
    """The violation's text if it still holds (maybe updated with newer numbers), None if it doesn't."""
    try:
        if violation.get("section") == WORK:
            from Work_Goals import recheck  # here: Work_Goals imports this module
        elif violation.get("section") in PHOTO_SECTIONS:
            from Photo_Checks import recheck  # here: Photo_Checks imports this module
        elif violation.get("section") == SLEEP_MISSING:
            from Sleep import recheck  # here: Sleep imports this module
        else:
            return violation.get("text")
        return recheck(violation, now)
    except Exception as e:  # a bug in a recheck must never lose a violation
        log(f"WARNING: recheck of a violation failed ({type(e).__name__}: {e}); it's sent as it was")
        return violation.get("text")


def _send_due_report(now, send, push, send_copy, on_progress):
    global _sent_here_at
    from Work_Goals import free_pass_days  # here, not at the top: Work_Goals imports this module
    slot = slot_for(now).isoformat()
    withdrawn = []
    with locked(PATH):
        merged = merged_state()
        report = merged.get("reports", {}).get(slot, {})
        if report.get("sent_at"):
            return False  # sent already (by this machine or the other one)
        tried = _parse(report.get("tried_at"))
        if tried is not None and (now - tried).total_seconds() < DIGEST_RETRY_SECONDS:
            return False
        next_slot = datetime.combine(slot_for(now) + timedelta(days=1), dtime(DIGEST_HOUR))
        if tried is None and next_slot - now < timedelta(seconds=HOLD_BEFORE_NEXT_SECONDS):
            return False  # the next report is close: this backlog goes out with it, as one message
        passes = {d.isoformat() for d in free_pass_days()}
        state = load_state()
        due, changed = [], False
        for v in merged.get("violations", []):
            if v.get("status") != WAITING or (_parse(v.get("due_at")) or now) > now:
                continue
            if v.get("excusable_by_pass") and v.get("day") in passes:
                _upsert(state, dict(v, status=EXCUSED))
                changed = True
                log(f"violation excused by the free pass: {_log_text(v.get('section'), v.get('text'))}")
                continue
            text = _recheck(v, now)  # the last check: newer data (the other machine's) may undo it
            if text is None:
                _upsert(state, dict(v, status=WITHDRAWN, withdrawn_at=_iso(now)))
                changed = True
                withdrawn.append(v.get("text", ""))
                log(f"violation withdrawn before the report, newer data shows it didn't happen: "
                    f"{_log_text(v.get('section'), v.get('text'))}")
                continue
            if text != v.get("text"):
                v = dict(v, text=text)
                _upsert(state, v)
            due.append(v)
        if due:
            text = build_report(due, now)
            keys = [v["key"] for v in due]
            # recorded before sending, so two checks can't both send it (a crash mid-send retries later)
            reports = state.setdefault("reports", {})
            reports[slot] = {"tried_at": _iso(now), "sent_at": None, "keys": keys, "why": "", "text": text}
            state["reports"] = dict(sorted(reports.items())[-120:])
        if due or changed:  # not every minute for nothing: in the sync folder each write is a Drive upload
            write_json(PATH, state)

    if withdrawn:
        push("Taken out of your friend's report before it was sent (the newest data shows it didn't happen):\n"
             + "\n".join(f"- {t}" for t in withdrawn))
    if not due:
        return False

    on_progress(SENDING)
    ok, why = send(text)  # outside the lock: the network can take a while
    addition, addition_record = None, None
    if ok:
        try:
            import AI_Addition
            addition, addition_record = AI_Addition.take_approved(slot)
            if addition:
                added, _ = send(addition)  # right after the report, as its own message
                addition_record["sent"] = added
        except Exception as e:  # Claude's addition must never cost the report
            log(f"WARNING: Claude's addition failed: {type(e).__name__}: {e}")
    copy_sent = None
    if ok:
        # the same messages to the user, word for word under a "copy" label (one try: the friend's report never waits on this)
        try:
            copies = [f"{REPORT_COPY_LABEL}\n\n{text}"]
            if addition and addition_record.get("sent"):
                copies.append(f"{ADDITION_COPY_LABEL}\n\n{addition}")
            results = [send_copy(message) for message in copies]
            copy_sent = all(r[0] for r in results)
            if not copy_sent:
                log(f"WARNING: the copy of the friend's report to you wasn't sent: "
                    f"{next(r[1] for r in results if not r[0])}")
        except Exception as e:
            copy_sent = False
            log(f"WARNING: the copy of the friend's report to you failed: {type(e).__name__}: {e}")

    with locked(PATH):
        state = load_state()
        report = state.setdefault("reports", {}).setdefault(slot, {})
        report["why"] = why
        if addition_record:
            report["ai_addition"] = addition_record  # Claude's text + your yes / no / no reply
        if copy_sent is not None:
            report["copy_to_user_sent"] = copy_sent
        push_failure = False
        if ok:
            report["sent_at"] = _iso(datetime.now())
            for v in due:
                _upsert(state, dict(v, status=SENT, sent_at=report["sent_at"]))
        elif state.get("failure_pushed_on") != now.date().isoformat():
            state["failure_pushed_on"] = now.date().isoformat()
            push_failure = True
        write_json(PATH, state)
    if ok:
        _sent_here_at = datetime.now()
    on_progress(SENT_OUT if ok else NOT_SENT)

    if ok:
        log(f"friend report sent ({len(keys)} violation{'s' if len(keys) != 1 else ''})")
        sent_addition = addition if addition and addition_record.get("sent") else ""
        push(f"Your friend was just messaged on Discord:\n\n{text}" + (f"\n\n{sent_addition}" if sent_addition else ""))
    else:
        log(f"friend report NOT sent: {why}; retrying in {DIGEST_RETRY_SECONDS // 60} min")
        if push_failure:
            push(f"Your friend's report could NOT be sent to Discord ({why}). It's retried every "
                 f"{DIGEST_RETRY_SECONDS // 60} minutes. Details in activity_tracker.log.", 1)
    return ok
