import os
from datetime import datetime, time as dtime, timedelta

import Discord_Inbox
import Discord_Notifier
from App_Log import log
from Config import (ACCOUNTABILITY_DIR, AI_ADDITION_ASK_MINUTES_BEFORE, AI_ADDITION_ENABLED, AI_ADDITION_MODEL,
                    ALARM_PROOF_MINUTES, DIGEST_HOUR)
from Json_Files import read_json, write_json

'''
Claude's addition to the friend's report (v1.7): a short joke or poem about that morning's violations, written by
Claude Haiku (Config.AI_ADDITION_MODEL), sent right after the report, and ONLY if you said yes.

  1. AI_ADDITION_ASK_MINUTES_BEFORE (10) minutes before DIGEST_HOUR (8:50 AM), if a report with violations is due
     at 9: Claude writes the addition from the report as it stands then, and the bot DMs YOU (user_snowflake_id in
     the Discord info file, never the friend) the text, asking for yes or no. No popup on the PC: Discord only.
  2. Every accountability check until the report goes out, your DMs are read (Discord_Inbox.py, where the question
     is registered). A message of yours is an answer when it's a Discord Reply to the question, or when the question
     is the only one open; with another one open too (the wake-up alarm's photo), only a Reply counts and the bot
     tells you so. "yes" -> the bot answers "Got it, added it."; "no" -> "OK, not adding it."; anything else -> it
     says so. The latest yes/no counts.
  3. When the report is sent (Violations.send_due_report), it calls take_approved(slot): Claude's text if your last
     reply was yes, else None (no, nothing, or something else). Then this machine stops reading replies; a later
     reply is ignored. The report itself never waits for any of this.
  If the report can't go to the friend or the bot can't ask you (an id or the token is missing from the Discord
  info file), Claude isn't asked to write anything; the log says why. It's checked again every time until 9, so
  filling the id in before then still gets you the question.
  Only the machine that judges (Sync.can_judge) asks; if the other machine ends up sending the report, it goes
  without the addition. No violations, no request. If the report changed after asking (a new violation), the
  addition just doesn't mention it.

Local state (this machine only): data/accountability/ai_addition.json
  {slot date: {"asked_at", "message_id", "ai_text", "decision": "yes"|"no"|None, "closed"}}
The report record in violations.json keeps the report's text and the addition with its decision (Violations.py).
'''

STATE_PATH = os.path.join(ACCOUNTABILITY_DIR, "ai_addition.json")
KEPT_SLOTS = 60
PREFIX = "Claude's take (I approved this one):\n"
OWNER = "ai_addition"  # its question in Discord_Inbox: the slot's date
LABEL = "whether to add Claude's joke/poem to the friend's report (yes or no)"
ANSWER_HOURS = 2  # the question is over this long after DIGEST_HOUR even if the report never went out

SYSTEM_PROMPT = f"""You write a short add-on to a daily accountability report. The person ("I"/"me" in the report) \
built a program on their own computers to make themselves work more and procrastinate less, and asked a friend to \
hold them to it. They chose to have you add something fun after the report, which their friend will read.

What the program does, so you know what the report's lines mean:
- It tracks every app and website they use, and blocks the distracting ones outright.
- "Work mode" is a focus timer that blocks everything except an allow list of work apps and sites. It watches \
for keyboard and mouse activity and, when that stops, checks the webcam to see if they're still at the desk; time \
away doesn't count.
- Every day they must set a work goal of at least 3 hours of work mode time and then meet it. Every week (Sunday \
to Saturday) needs at least one 5-hour work day.
- They have "photo checks": things they must prove on a schedule (every day, week or month) with a photo that an AI checks. The report only gives each check a number; don't guess what they are.
- One photo check can be their wake-up alarm: within {ALARM_PROOF_MINUTES} minutes of the alarm they must send a photo proving they're up and out of bed.
- They have a long-term personal goal broken into subgoals with deadlines, each proven with an image an AI checks. \
The report never says what the goal is; don't guess at it.
- They jokingly call the program their "malware". It isn't: they wrote it, for themselves.
- The program is built to be hard to quit: closing it is reported, and the only allowed way to stop it is a \
4-hour "update window" for fixing the program, which is reported too.
- Each morning at 9 AM, the friend gets a Discord message listing every rule broken since the last one.

Write ONE of these, your choice:
- a witty joke, one to three sentences, or
- a short poem of at most six short lines.

It should be about the specific failures in the report, playful teasing of the person, never cruel, never about \
anything not in the report, and not a lecture. No paragraphs, no title, no hashtags, no emoji, no quotation \
marks around it. Reply with only the joke or poem."""

_lock = Discord_Inbox.lock  # the inbox calls _handle with it held; one lock can't deadlock
_skip_logged = None  # (slot, why) last logged for not asking Claude, so it isn't logged every minute


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _load():
    state = read_json(STATE_PATH, {})
    return state if isinstance(state, dict) else {}


def _save(state):
    write_json(STATE_PATH, dict(sorted(state.items())[-KEPT_SLOTS:]))


def write_addition(report_text):
    """Claude Haiku's joke/poem about the report. Raises RuntimeError with a reason."""
    try:
        import anthropic
    except ImportError:
        raise RuntimeError("the anthropic package isn't installed") from None
    from Claude_Vision import VisionError, _api_key
    try:
        key = _api_key()
    except VisionError as e:
        raise RuntimeError(str(e)) from None
    client = anthropic.Anthropic(api_key=key, max_retries=1, timeout=60.0)
    try:
        response = client.beta.messages.create(  # beta namespace: output_config on this SDK version
            model=AI_ADDITION_MODEL,
            max_tokens=2000,
            output_config={"effort": "low"},
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": f"Today's report:\n\n{report_text}"}],
        )
    except anthropic.APIStatusError as e:
        raise RuntimeError(f"Claude answered with an error (HTTP {e.status_code})") from None
    except anthropic.APIConnectionError:
        raise RuntimeError("couldn't reach Claude (offline?)") from None
    if response.stop_reason == "refusal":
        raise RuntimeError("Claude declined")
    text = "".join(block.text for block in response.content if getattr(block, "type", "") == "text").strip()
    if not text:
        raise RuntimeError(f"Claude returned no text (stop reason {response.stop_reason})")
    return text[:1500]


def _decide(text):
    word = text.strip().lower().strip(".!? ")
    if word in ("yes", "y", "yeah", "yep", "sure", "ok", "okay"):
        return "yes"
    if word in ("no", "n", "nope", "nah"):
        return "no"
    return None


def _cant_ask():
    """Why there's no point in writing anything (the report or the question to you can't be sent), or ""."""
    return Discord_Notifier.friend_problem() or Discord_Notifier.user_problem()


def tick(now, preview, report_sent):
    """Called by the judging machine every accountability check. `preview()` returns the report that would go out
    at the next DIGEST_HOUR (None if there's nothing to report); `report_sent(slot)` whether that slot's report
    went out already. Asks once per slot in the window before DIGEST_HOUR, then reads your replies."""
    global _skip_logged
    if not AI_ADDITION_ENABLED:
        return
    report_at = datetime.combine(now.date(), dtime(DIGEST_HOUR))
    slot = now.date().isoformat()
    with _lock:
        state = _load()
        entry = state.get(slot)
        if entry is None:
            if not report_at - timedelta(minutes=AI_ADDITION_ASK_MINUTES_BEFORE) <= now < report_at:
                return
            if report_sent(slot):
                return
            why = _cant_ask()
            if why:  # nothing is saved: the next check tries again
                if _skip_logged != (slot, why):
                    _skip_logged = (slot, why)
                    log(f"Claude's addition to the report: not asking Claude to write one: {why}")
                return
            _ask(state, slot, now, preview())
            return
        if entry.get("closed") or not entry.get("message_id"):
            return
        if report_sent(slot) or now >= report_at + timedelta(hours=ANSWER_HOURS):
            _close(state, slot, now)  # too late: later replies are ignored
            return
    Discord_Inbox.read(now)  # your answers come back through _handle


def _ask(state, slot, now, report_text):
    entry = state[slot] = {"asked_at": _iso(now), "message_id": None, "ai_text": None, "decision": None,
                           "closed": False}
    if not report_text:
        entry.update(closed=True, why="nothing to report")
        _save(state)
        return
    try:
        ai_text = write_addition(report_text)
    except RuntimeError as e:
        log(f"Claude's addition to the report wasn't written: {e}")
        entry.update(closed=True, why=str(e))
        _save(state)
        return
    entry["ai_text"] = ai_text
    question = (f"Your friend's report goes out at {DIGEST_HOUR % 12 or 12}:00 {'AM' if DIGEST_HOUR < 12 else 'PM'}. "
                f"Claude wrote this to send right after it:\n\n{ai_text}\n\n"
                f"Reply **yes** to add it, or **no**. No reply (or anything else) by then = it isn't added.")
    until = datetime.combine(now.date(), dtime(DIGEST_HOUR)) + timedelta(hours=ANSWER_HOURS)
    _save(state)  # before asking: your answer may be read (and saved) right after
    message_id = Discord_Inbox.ask(OWNER, slot, LABEL, question, until, now)
    state = _load()
    entry = state[slot]
    if message_id:
        entry["message_id"] = message_id
        log("Claude's addition to the report: asked you on Discord")
    else:
        entry.update(closed=True, why="the question couldn't be sent")
        log("Claude's addition to the report: written, but you couldn't be asked, so it isn't added")
    _save(state)


def _close(state, slot, now):
    state[slot]["closed"] = True
    _save(state)
    Discord_Inbox.close(OWNER, slot, now)


def _handle(m, question, now):
    """One of your messages that answers the question (Discord_Inbox): (handled, the bot's answer)."""
    slot = question["key"]
    with _lock:
        state = _load()
        entry = state.get(slot)
        if not entry or entry.get("closed") or not entry.get("ai_text"):
            return True, "Too late: that question is over, so this answer doesn't change anything."
        decision = None if m["attachments"] else _decide(m["text"])
        if decision is None:
            return True, "I only understand yes or no. Without a yes, it isn't added."
        entry["decision"] = decision
        _save(state)
    log(f"Claude's addition to the report: your answer so far: {decision}")
    return True, "Got it, added it." if decision == "yes" else "OK, not adding it."


def take_approved(slot):
    """When the report for `slot` is about to go out: Claude's text (with its heading) if you said yes, else None.
    Reads your replies one last time, then stops for good. Also returns the decision for the report record:
    (text or None, {"ai_text", "decision"} or None)."""
    with _lock:
        state = _load()
        entry = state.get(slot)
        if not entry or not entry.get("ai_text"):
            return None, None
        if not entry.get("closed") and entry.get("message_id"):
            try:
                Discord_Inbox.read(datetime.now())
            except Exception as e:  # never hold up the report
                log(f"WARNING: reading your reply failed: {type(e).__name__}")
            state = _load()
            entry = state[slot]
        _close(state, slot, datetime.now())
        record = {"ai_text": entry["ai_text"], "decision": entry.get("decision") or "no reply"}
        return (PREFIX + entry["ai_text"]) if entry.get("decision") == "yes" else None, record


Discord_Inbox.register(OWNER, _handle)
