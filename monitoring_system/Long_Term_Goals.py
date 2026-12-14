import os
import shutil
from datetime import date, datetime, time as dtime, timedelta

import Claude_Vision
import Sync
import Violations
from App_Log import log
from Config import DAY_JUDGE_DELAY_SECONDS, GOALS_SECRETS_PATH, NEXT_SUBGOAL_HOURS, SUBGOAL_MAX_DAYS
from Json_Files import locked, read_json, write_json
from Work_Goals import day_label, hour_label

'''
long-term goals and their subgoals. For now there's one long-term goal (goal 1); its subgoals come one at a
time, each replacing the last.

Goals are secret like API keys: their names, dates and everything else about them live only in
Config.GOALS_SECRETS_PATH (outside the repo). Code, comments, docs and logs only ever say "long-term goal 1"
and "subgoal N", never what they're about; the GUI shows the names at runtime. The friend's report doesn't
name them either.

Rules:
  - A subgoal has a name and a due date (it ends at 11:59 PM that day), at most SUBGOAL_MAX_DAYS (4) days
    after the day it's set. Once set, it can't be changed here.
  - It's done when an image proving it passes Claude's check (Claude_Vision.check_subgoal_proof): proof that
    it's done, about this subgoal (by name), not dated before the subgoal was set. What counts as proof is in
    the goal's own prompt for Claude, "ai_prompt_goal_proof" in the secrets file, which is secret too (it says
    what the goal is about). The image stays wherever it is on the PC; only its path is kept.
  - v1.8, for now: it can also just be checked off as done in the GUI with no image (check_off; "proof_image" is
    null and "proof_reason" is CHECKED_OFF_REASON). Stopgap until how subgoals are proven is decided again.
  - Every day from the due date on that it isn't done is a violation (one per day).
  - After a subgoal is done, the next one has to be set within NEXT_SUBGOAL_HOURS (24h); every 24h that passes
    without one is a violation. Before the first subgoal ever, that clock starts when the goal was created (or
    at the start of the first tracked day). The tracker reminds you while none is set.
  - "completed": true in the goal's entry (set by hand, in the file) means the long-term goal is reached: no
    more subgoals are asked for.

The secrets file (written by the GUI; the tracker only reads it):
  {"long_term_goal_1": {"name", "created_at", "completed",
                        "ai_prompt_goal_proof": ["line", "line", ...],  (written by hand, never by the code)
                        "current_subgoal": {"number", "name", "start_date", "due_date", "set_at"} or null,
                        "completed_subgoals": [{... same ..., "completed_at", "proof_image", "proof_reason"}]}}
ai_prompt_goal_proof is a list of lines so it's readable in the file; they're joined with line breaks. It has
to tell Claude to fill in the fields of Claude_Vision.GOAL_PROOF_SCHEMA. Saving keeps it (and any other key
the code doesn't know) as it is.
A hand-made "subgoal_N": {"name", "start_date", "due_date"} entry is read as the current subgoal, and
rewritten in the format above the next time the file is saved.

Two machines (Sync.py, sync on): the subgoals move out of the secrets file into each machine's own
goals_SECRETS.json in the sync folder ({"long_term_goal_1": {"name", "created_at", "completed",
"current_subgoal", "completed_subgoals", "updated_at"}}, subgoals as above plus "updated_at", and for a done one
"proof_copy" / "proof_device": a copy of the proof image in that machine's goal_proofs_SECRETS/). The hand-written
part stays in each machine's own secrets file: the goal's name, "completed" and ai_prompt_goal_proof (those
win over the synced copies; the name and created_at come from a synced copy if this machine's file has none).
The secrets file's own subgoal keys are then ignored (the first start with sync on copied them over, see
Sync.migrate). Merging: subgoals are matched by number; a done copy beats a not-done one, otherwise the
latest updated wins. One current subgoal at a time, checked on the merged view; every save writes the merged
view (plus the change) into this machine's copy.
'''

GOAL_KEY = "long_term_goal_1"
PROOF_PROMPT_KEY = "ai_prompt_goal_proof"
CHECKED_OFF_REASON = "Checked off by hand, no image."
GOAL_LABEL = "long-term goal 1"
JUDGE_LOOKBACK_DAYS = 60
MAX_LATE_DAYS = 60  # caps the "no next subgoal" count after a very long gap
# sync on: this machine's copy of the subgoals and its proof image copies (None when sync is off: then the
# subgoals live in the goals secrets file, as before sync)
STATE_PATH = Sync.own_path(Sync.GOALS, None)
PROOFS_DIR = Sync.own_path(Sync.GOAL_PROOFS, None)
LOCK_PATH = STATE_PATH or GOALS_SECRETS_PATH  # held for every change to the subgoals


def _parse_dt(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def _parse_day(text):
    try:
        return date.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def _normalize_subgoal(entry, number):
    if not isinstance(entry, dict) or not str(entry.get("name", "")).strip():
        return None
    start = _parse_day(entry.get("start_date") or entry.get("state_date"))
    due = _parse_day(entry.get("due_date"))
    if due is None:
        return None
    set_at = _parse_dt(entry.get("set_at")) or datetime.combine(start or due, dtime.min)
    try:
        number = int(entry.get("number") or number)
    except (TypeError, ValueError):
        return None
    return {
        "number": number,
        "name": str(entry["name"]).strip(),
        "start_date": start or due,
        "due_date": due,
        "set_at": set_at,
        "updated_at": _parse_dt(entry.get("updated_at")) or set_at,
        "completed_at": _parse_dt(entry.get("completed_at")),
        "proof_image": entry.get("proof_image"),
        "proof_reason": entry.get("proof_reason"),
        "proof_copy": entry.get("proof_copy"),
        "proof_device": entry.get("proof_device"),
    }


def _local_raw():
    raw = read_json(GOALS_SECRETS_PATH, {}).get(GOAL_KEY)
    return raw if isinstance(raw, dict) else {}


def load_goal():
    """Goal 1 as {"name", "created_at", "completed", "current", "done": [subgoals oldest first]}, or None if it
    has no name yet. Dates/times are date/datetime objects. Sync on: merged from every machine (top of file)."""
    if Sync.enabled():
        return _merged_goal(_local_raw(), [c.get(GOAL_KEY) for _, c in Sync.read_all(Sync.GOALS, None, {})
                                           if isinstance(c.get(GOAL_KEY), dict)])
    return _goal_from_secrets(_local_raw())


def _better(a, b):
    """Whether copy `a` of a subgoal beats copy `b` (same number): done beats not done, then the latest update."""
    if (a["completed_at"] is None) != (b["completed_at"] is None):
        return a["completed_at"] is not None
    if a["completed_at"] is not None:
        return a["completed_at"] < b["completed_at"]
    return a["updated_at"] > b["updated_at"]


def _merged_goal(local, copies):
    named = sorted((c for c in copies if str(c.get("name", "")).strip()),
                   key=lambda c: _parse_dt(c.get("created_at")) or datetime.max)
    name = str(local.get("name", "")).strip() or (str(named[0]["name"]).strip() if named else "")
    if not name:
        return None
    created = [t for t in [_parse_dt(local.get("created_at"))] + [_parse_dt(c.get("created_at")) for c in copies] if t]
    best = {}
    for copy in copies:
        entries = list(copy.get("completed_subgoals") or []) + [copy.get("current_subgoal")]
        for i, entry in enumerate(entries, 1):
            subgoal = _normalize_subgoal(entry, i)
            if subgoal is None:
                continue
            old = best.get(subgoal["number"])
            if old is None or _better(subgoal, old):
                best[subgoal["number"]] = subgoal
    done = sorted((s for s in best.values() if s["completed_at"] is not None), key=lambda s: s["number"])
    last_done = done[-1]["number"] if done else 0
    open_ones = [s for s in best.values() if s["completed_at"] is None and s["number"] > last_done]
    return {
        "name": name,
        "created_at": _parse_dt(local.get("created_at")) or (min(created) if created else None),
        "completed": bool(local.get("completed")) or any(bool(c.get("completed")) for c in copies),
        "current": max(open_ones, key=lambda s: s["number"]) if open_ones else None,
        "done": done,
    }


def _goal_from_secrets(raw):
    """Goal 1 from the goals secrets file alone (sync off, and the migration to the sync folder)."""
    if not str(raw.get("name", "")).strip():
        return None
    done = []
    for i, entry in enumerate(raw.get("completed_subgoals") or [], 1):
        subgoal = _normalize_subgoal(entry, i)
        if subgoal is not None and subgoal["completed_at"] is not None:
            done.append(subgoal)
    current = _normalize_subgoal(raw.get("current_subgoal"), len(done) + 1)
    if current is None and "current_subgoal" not in raw:
        # the hand-made template: "subgoal_N" entries
        for key in sorted(k for k in raw if k.startswith("subgoal_")):
            current = _normalize_subgoal(raw[key], len(done) + 1) or current
    return {
        "name": str(raw["name"]).strip(),
        "created_at": _parse_dt(raw.get("created_at")),
        "completed": bool(raw.get("completed")),
        "current": current,
        "done": done,
    }


def load_proof_prompt():
    """Goal 1's prompt for Claude's subgoal proof check: its "ai_prompt_goal_proof" lines joined with line
    breaks (a single string also works), or None if it's missing or empty."""
    raw = read_json(GOALS_SECRETS_PATH, {}).get(GOAL_KEY)
    value = raw.get(PROOF_PROMPT_KEY) if isinstance(raw, dict) else None
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list) or not all(isinstance(line, str) for line in value):
        return None
    prompt = "\n".join(line.strip() for line in value).strip()
    return prompt or None


def _subgoal_to_json(subgoal):
    out = {
        "number": subgoal["number"], "name": subgoal["name"],
        "start_date": subgoal["start_date"].isoformat(), "due_date": subgoal["due_date"].isoformat(),
        "set_at": subgoal["set_at"].isoformat(timespec="seconds"),
    }
    if subgoal.get("updated_at") is not None:
        out["updated_at"] = subgoal["updated_at"].isoformat(timespec="seconds")
    if subgoal.get("completed_at") is not None:
        out.update(completed_at=subgoal["completed_at"].isoformat(timespec="seconds"),
                   proof_image=subgoal.get("proof_image"), proof_reason=subgoal.get("proof_reason"))
        if subgoal.get("proof_copy"):
            out.update(proof_copy=subgoal["proof_copy"], proof_device=subgoal.get("proof_device"))
    return out


def _goal_to_json(goal, now):
    return {
        "name": goal["name"],
        "created_at": goal["created_at"].isoformat(timespec="seconds") if goal["created_at"] else None,
        "completed": goal["completed"],
        "current_subgoal": _subgoal_to_json(goal["current"]) if goal["current"] else None,
        "completed_subgoals": [_subgoal_to_json(s) for s in goal["done"]],
        "updated_at": now.isoformat(timespec="seconds"),
    }


def export_state():
    """Goal 1 from the goals secrets file in the sync folder's format, or None: Sync.migrate copies it into this
    machine's goals_SECRETS.json the first time sync is on."""
    goal = _goal_from_secrets(_local_raw())
    return {GOAL_KEY: _goal_to_json(goal, datetime.now())} if goal else None


def _save_goal(goal, now=None):
    """Write goal 1 back. Sync on: into this machine's synced copy (hold locked(LOCK_PATH)). Sync off: into the
    secrets file in the current format (drops the template's subgoal_N keys); other goals untouched."""
    if STATE_PATH is not None:
        raw = read_json(STATE_PATH, {})
        raw[GOAL_KEY] = _goal_to_json(goal, now or datetime.now())
        write_json(STATE_PATH, raw)
        return
    raw = read_json(GOALS_SECRETS_PATH, {})
    old = raw.get(GOAL_KEY) if isinstance(raw.get(GOAL_KEY), dict) else {}
    entry = {k: v for k, v in old.items() if not k.startswith("subgoal_")}
    entry.update({
        "name": goal["name"],
        "created_at": goal["created_at"].isoformat(timespec="seconds") if goal["created_at"] else None,
        "completed": goal["completed"],
        "current_subgoal": _subgoal_to_json(goal["current"]) if goal["current"] else None,
        "completed_subgoals": [_subgoal_to_json(s) for s in goal["done"]],
    })
    raw[GOAL_KEY] = entry
    write_json(GOALS_SECRETS_PATH, raw)


def create_goal(name, now=None):
    """Name goal 1 (only if it has no name yet). Raises ValueError."""
    now = now or datetime.now()
    name = name.strip()
    if not name:
        raise ValueError("Type a name for the long-term goal.")
    with locked(LOCK_PATH):
        if load_goal() is not None:
            raise ValueError("Long-term goal 1 already exists.")
        goal = {"name": name, "created_at": now, "completed": False, "current": None, "done": []}
        _save_goal(goal, now)
        if STATE_PATH is not None:
            # the name also goes in this machine's secrets file, where the hand-written part of the goal lives
            with locked(GOALS_SECRETS_PATH):
                raw = read_json(GOALS_SECRETS_PATH, {})
                entry = raw.get(GOAL_KEY) if isinstance(raw.get(GOAL_KEY), dict) else {}
                entry.update(name=name, created_at=now.isoformat(timespec="seconds"),
                             completed=bool(entry.get("completed")))
                raw[GOAL_KEY] = entry
                write_json(GOALS_SECRETS_PATH, raw)
    log(f"{GOAL_LABEL} created")


def latest_due_date(today):
    return today + timedelta(days=SUBGOAL_MAX_DAYS)


def set_subgoal(name, due_date, now=None):
    """Set the next subgoal of goal 1. Raises ValueError with a readable reason."""
    now = now or datetime.now()
    today = now.date()
    name = name.strip()
    if not name:
        raise ValueError("Type the subgoal's name.")
    if due_date < today:
        raise ValueError("The due date can't be in the past.")
    if due_date > latest_due_date(today):
        raise ValueError(f"The due date can be at most {SUBGOAL_MAX_DAYS} days from today "
                         f"({day_label(latest_due_date(today))}).")
    with locked(LOCK_PATH):
        goal = load_goal()
        if goal is None:
            raise ValueError("Create the long-term goal first.")
        if goal["completed"]:
            raise ValueError("This long-term goal is marked completed.")
        if goal["current"] is not None:
            raise ValueError("There's already a current subgoal. It has to be done first.")
        number = (goal["done"][-1]["number"] if goal["done"] else 0) + 1
        goal["current"] = {"number": number, "name": name, "start_date": today, "due_date": due_date,
                           "set_at": now, "updated_at": now, "completed_at": None}
        _save_goal(goal, now)
    log(f"{GOAL_LABEL}: subgoal {number} set")


def _copy_proof(path, number, now):
    """Sync on: copy an approved proof image into this machine's goal_proofs_SECRETS/ (so the other machine has
    it too). Returns the copy's file name, or None (sync off, or the copy failed -- the proof still counts)."""
    if PROOFS_DIR is None:
        return None
    name = f"subgoal_{number}_{now:%Y-%m-%d_%H%M%S}{os.path.splitext(str(path))[1].lower() or '.jpg'}"
    try:
        os.makedirs(PROOFS_DIR, exist_ok=True)
        shutil.copy2(path, os.path.join(PROOFS_DIR, name))
    except OSError as e:
        log(f"WARNING: {GOAL_LABEL}: couldn't copy the proof image to the sync folder ({type(e).__name__})")
        return None
    return name


def proof_image_path(subgoal):
    """Where a done subgoal's proof image can be opened on this machine: the synced copy if there is one."""
    if subgoal.get("proof_copy") and subgoal.get("proof_device") and Sync.enabled():
        return Sync.path_for(subgoal["proof_device"], os.path.join(Sync.GOAL_PROOFS, subgoal["proof_copy"]))
    return subgoal.get("proof_image")


def submit_proof(path, now=None, check=None):
    """Send an image proving the current subgoal is done. Returns (approved, message). Blocks for Claude.
    Raises ValueError if there's no current subgoal or no proof prompt; Claude_Vision.VisionError if it couldn't
    be checked. `check` replaces Claude_Vision.check_subgoal_proof (tests); it's called as
    check(path, prompt, subgoal_name, start_date, today)."""
    now = now or datetime.now()
    check = check or Claude_Vision.check_subgoal_proof
    goal = load_goal()
    if goal is None or goal["current"] is None:
        raise ValueError("There's no current subgoal to prove.")
    prompt = load_proof_prompt()
    if prompt is None:
        raise ValueError(f"The prompt Claude uses to check subgoal proof is missing: add \"{PROOF_PROMPT_KEY}\" "
                         f"(a list of lines) to {GOAL_LABEL} in the goals secrets file.")
    current = goal["current"]
    verdict = check(path, prompt, current["name"], current["start_date"], now.date())
    if not verdict.approved:
        log(f"{GOAL_LABEL}: subgoal {current['number']} proof not accepted")
        return False, verdict.reason
    proof_copy = _copy_proof(path, current["number"], now)
    return True, _finish_current(current["number"], now, verdict.reason, str(path), proof_copy)


def check_off(number, now=None):
    """Mark the current subgoal (it has to be subgoal `number`, the one on screen) done without proof. Returns
    the message to show. Raises ValueError if it isn't the current one anymore."""
    return _finish_current(number, now or datetime.now(), CHECKED_OFF_REASON)


def _finish_current(number, now, reason, proof_image=None, proof_copy=None):
    """Move current subgoal `number` to the done ones. Returns the message to show."""
    with locked(LOCK_PATH):
        goal = load_goal()
        if goal is None or goal["current"] is None or goal["current"]["number"] != number:
            raise ValueError("The current subgoal changed in the meantime.")
        current = goal["current"]
        goal["done"].append(dict(current, completed_at=now, updated_at=now, proof_image=proof_image,
                                 proof_reason=reason, proof_copy=proof_copy,
                                 proof_device=Sync.DEVICE if proof_copy else None))
        goal["current"] = None
        _save_goal(goal, now)
    log(f"{GOAL_LABEL}: subgoal {number} done{'' if proof_image else ' (checked off, no image)'}")
    deadline = now + timedelta(hours=NEXT_SUBGOAL_HOURS)
    late = " (after its due date, so the overdue days still count)" if now.date() > current["due_date"] else ""
    return (f"Subgoal {number} is done{late}. {reason}\n\nSet the next subgoal by "
            f"{hour_label(deadline.hour, deadline.minute)} {day_label(deadline.date())}.")


def next_subgoal_deadline(goal, start=None):
    """When the next subgoal has to be set by, or None if one is set (or the goal is completed / missing)."""
    if goal is None or goal["completed"] or goal["current"] is not None:
        return None
    if goal["done"]:
        anchor = goal["done"][-1]["completed_at"]
    else:
        anchor = goal["created_at"] or (datetime.combine(start, dtime.min) if start else None)
    return anchor + timedelta(hours=NEXT_SUBGOAL_HOURS) if anchor else None


def judge(now=None):
    """Record goal violations: each day a subgoal is past due and not done, and each 24h without a next
    subgoal. Repeats are no-ops. Called by the tracker (read-only on the secrets file)."""
    now = now or datetime.now()
    start = Violations.tracking_start(now, create=True)
    goal = load_goal()
    if goal is None or goal["completed"]:
        return
    oldest = max(start, now.date() - timedelta(days=JUDGE_LOOKBACK_DAYS))
    last_finished = (now - timedelta(seconds=DAY_JUDGE_DELAY_SECONDS)).date() - timedelta(days=1)

    subgoals = goal["done"] + ([goal["current"]] if goal["current"] else [])
    for subgoal in subgoals:
        day = max(subgoal["due_date"], oldest)
        while day <= last_finished:
            done_at = subgoal["completed_at"]
            if done_at is not None and done_at.date() <= day:
                break
            late = (day - subgoal["due_date"]).days
            text = (f"{day_label(day)}: my subgoal for {GOAL_LABEL} was due and wasn't done by 11:59 PM" if late == 0
                    else f"{day_label(day)}: my subgoal for {GOAL_LABEL} is {late} day{'s' if late != 1 else ''} "
                         f"overdue and still isn't done")
            Violations.record(Violations.GOAL, f"goal1-overdue-{subgoal['number']}-{day.isoformat()}", text,
                              datetime.combine(day + timedelta(days=1), dtime.min), day=day, now=now)
            day += timedelta(days=1)

    # each stretch with no subgoal set: after every done subgoal, and before the first one
    stretches = []
    for i, subgoal in enumerate(goal["done"]):
        following = goal["done"][i + 1] if i + 1 < len(goal["done"]) else goal["current"]
        stretches.append((subgoal["completed_at"], following["set_at"] if following else None))
    if not subgoals:
        anchor = goal["created_at"] or datetime.combine(start, dtime.min)
        stretches.append((max(anchor, datetime.combine(start, dtime.min)), None))
    for anchor, set_at in stretches:
        for k in range(MAX_LATE_DAYS):
            deadline = anchor + timedelta(hours=NEXT_SUBGOAL_HOURS * (k + 1))
            if deadline > now or (set_at is not None and set_at <= deadline):
                break
            if deadline.date() < oldest:
                continue
            text = (f"{day_label(deadline.date())}: I didn't set my next subgoal for {GOAL_LABEL} within "
                    f"{NEXT_SUBGOAL_HOURS} hours" if k == 0 else
                    f"{day_label(deadline.date())}: still no next subgoal set for {GOAL_LABEL} "
                    f"({k + 1} days late)")
            Violations.record(Violations.GOAL, f"goal1-next-{anchor.isoformat(timespec='seconds')}-{k}", text,
                              deadline, now=now)
