import os
import threading
from datetime import datetime, timedelta

import Discord_Notifier
from App_Log import log
from Config import ACCOUNTABILITY_DIR
from Json_Files import read_json, write_json

'''
The bot's one inbox (v2.0): the only code that reads your DMs with the bot, and the bot's questions to you.

Features that ask you something on Discord (Alarm.py: tomorrow's alarm time, the morning's photo; AI_Addition.py:
yes/no to Claude's joke) don't read the DMs themselves. Each one registers a handler (register) and posts its
questions through here (ask), so this knows which bot messages are waiting for an answer. A question is one or more
bot messages: the alarm asking every 30 minutes is one question, and the bot's answers to you about it are its
messages too. It's open from when it's asked until its owner closes it (close: answered) or its `until` passes.

Every question wants one kind of answer: TEXT (a time, yes/no) or a PHOTO (any message with an attachment). Any
feature can ask for a photo, so several can be waiting at once. A photo request can also be declared ahead (expect)
for a time range, before the bot says anything: the alarm's is open from an hour before the alarm, so a photo sent
before the bot's "good morning" still finds it.

Which question one of your messages answers -- decided only from Discord, never from what the message says:
  - a Discord Reply to one of a question's messages: that question (open or not, either kind: its owner says what it
    makes of a late or wrong answer).
  - otherwise, the open questions of the message's kind (a photo: photo requests; text: text questions) when you sent
    it (Discord's time):
      none -> no question: handlers registered with unasked=(that kind) may take it (the alarm takes a time sent
              unasked); nobody else sees it. A photo nobody asked for gets "I'm not waiting for a photo".
      one  -> that one.
      more -> nobody handles it. The bot answers that N are waiting and that you have to use Reply on the one you
              mean, and lists them (a declared request without a message yet gets one, to Reply to).
A Reply to a bot message that isn't part of any question (a reminder, a report copy, this explanation) counts as no
Reply at all.

read(now) handles every new message in order: the handler's answer goes back as a Discord reply to your message. A
message that already has a bot reply (the other machine answered it) is still handled but not answered again. A
handler that can't finish (a photo that couldn't be downloaded) stops the read there; the next read starts from it.
Only the lead machine reads (whoever calls read: Alarm.AlarmBot.tick, AI_Addition.tick / take_approved).

Local state (this machine only), data/accountability/discord_inbox.json:
  {"channel_id", "last_seen_id" (the last message handled), "read_until" (your DMs were read up to here),
   "questions": {id: {"owner", "key", "label", "kind", "opened_at", "until", "closed_at",
                      "messages": [bot message ids]}},
   "explained": [ids of your messages that got the "use Reply" answer]}
The first read on a machine starts from the alarm's old cursor (alarm_bot.json, before v2.0 had this inbox; remove that once
both machines have run v2.0), else
FIRST_READ_DAYS back. Labels never hold a photo check's name or a goal: they're shown in Discord.
`discord` is replaced in tests.
'''

PATH = os.path.join(ACCOUNTABILITY_DIR, "discord_inbox.json")
OLD_ALARM_STATE_PATH = os.path.join(ACCOUNTABILITY_DIR, "alarm_bot.json")
FIRST_READ_DAYS = 2  # a machine that never read your DMs starts this far back at most
KEEP_QUESTION_DAYS = 30  # a question over this long is forgotten (a Reply to it then counts as no Reply)
KEEP_EXPLAINED = 200

TEXT, PHOTO = "text", "photo"  # what a question wants as its answer

discord = Discord_Notifier
_handlers = {}  # owner -> (fn(message, question or None, now) -> (done, answer or None), kinds of unasked messages)
lock = threading.RLock()  # also AI_Addition's: handlers run with it held, so one lock, never two
_problem = None  # the last reason the DMs couldn't be read (logged once)


def _iso(moment):
    return moment.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def _qid(owner, key):
    return f"{owner}:{key}"


def _load():
    if os.path.exists(PATH):
        state = read_json(PATH, {})
    else:  # this machine's first read since the inbox: carry on from where the alarm's own reader got to
        old = read_json(OLD_ALARM_STATE_PATH, {})
        state = {k: old[k] for k in ("channel_id", "last_seen_id", "read_until") if old.get(k)}
    if not isinstance(state.get("questions"), dict):
        state["questions"] = {}
    if not isinstance(state.get("explained"), list):
        state["explained"] = []
    return state


def _save(state):
    write_json(PATH, state)


def register(owner, handler, unasked=()):
    """`handler(message, question, now)` handles your messages that answer `owner`'s questions; and the ones of the
    kinds in `unasked` (TEXT, PHOTO) that answer no question (question None). It returns (done, answer or None); done
    False = try this message again at the next read. `message`: Discord_Notifier.dm_messages' dict. `question`:
    {"owner", "key", "kind", "open" (whether it was open when you sent it)}."""
    with lock:
        _handlers[owner] = (handler, tuple(unasked))


def kind_of(message):
    """PHOTO for a message with an attachment, else TEXT."""
    return PHOTO if message.get("attachments") else TEXT


# ── what the bot says ──

def _channel(state):
    if state.get("channel_id"):
        return state["channel_id"], ""
    channel, why = discord.open_user_dm()
    if channel:
        state["channel_id"] = channel
    return channel, why


def say(text, reply_to=None, owner=None, key=None):
    """Post `text` in the DM with you (reply_to: as a Discord reply to that message); long text goes out as several
    messages. With owner/key they're that question's messages, so a Reply to any of them answers the question.
    Returns the (last) message's id, or None if nothing was sent."""
    with lock:
        state = _load()
        channel, why = _channel(state)
        if not channel:
            log(f"Discord message to you not sent: {why}")
            return None
        ids = discord.post_to_user(channel, text, reply_to=reply_to)
        state = dict(_load(), channel_id=channel)
        question = state["questions"].get(_qid(owner, key)) if owner else None
        if question is not None:
            question["messages"] += [str(i) for i in ids]
        _save(state)
        return str(ids[-1]) if ids else None


def download(url):
    """(a photo DMed to the bot: its bytes or None, why not, whether trying again could help)."""
    return discord.download_attachment(url)


def _new(state, owner, key, label, kind, opens, until, now):
    """Add question (owner, key) if it isn't there yet. Returns whether it was added."""
    qid = _qid(owner, key)
    if qid in state["questions"]:
        state["questions"][qid].setdefault("kind", kind)  # one stored before questions had kinds
        return False
    state["questions"][qid] = {"owner": owner, "key": key, "label": label, "kind": kind, "opened_at": _iso(opens),
                               "until": _iso(until), "closed_at": None, "messages": []}
    forget = now - timedelta(days=KEEP_QUESTION_DAYS)
    state["questions"] = {i: q for i, q in state["questions"].items() if (_end(q) or now) >= forget}
    return True


def ask(owner, key, label, text, until, now, kind=TEXT):
    """Ask you something: post `text` and keep it as question (owner, key) until `until` or close(). Asking the same
    question again (or one declared with expect) adds a message to it. `label` names it in the "use Reply" answer
    ("tomorrow's alarm time"). Returns the message's id, or None if it wasn't sent (then a new question isn't open)."""
    with lock:
        state = _load()
        added = _new(state, owner, key, label, kind, now, until, now)
        _save(state)
        message_id = say(text, owner=owner, key=key)
        if message_id is None and added:
            state = _load()
            state["questions"].pop(_qid(owner, key), None)  # never sent: it isn't waiting for anything
            _save(state)
        return message_id


def expect(owner, key, label, opens, until, now, kind=PHOTO):
    """Declare question (owner, key) open from `opens` to `until` without posting anything (yet): a message of that
    kind sent in that range finds it like any open question, even one sent before this was called (a DM read late).
    Calling it again changes nothing (a closed one stays closed); ask() later adds the bot's message to it."""
    with lock:
        state = _load()
        _new(state, owner, key, label, kind, opens, until, now)
        _save(state)


def close(owner, key, at):
    """The question is answered (or over) from `at` on: your messages after that aren't for it, unless they Reply to it."""
    with lock:
        state = _load()
        question = state["questions"].get(_qid(owner, key))
        if question is None:
            return
        closed = _parse(question.get("closed_at"))
        if closed is None or at < closed:
            question["closed_at"] = _iso(at)
            _save(state)


# ── reading ──

def _end(question):
    ends = [t for t in (_parse(question.get("until")), _parse(question.get("closed_at"))) if t is not None]
    return min(ends) if ends else None


def _open_at(question, at):
    opened, end = _parse(question.get("opened_at")), _end(question)
    return opened is not None and opened <= at and (end is None or at < end)


def target(message, questions):
    """(the question id `message` answers or None, the open questions it could be for if that's more than one)."""
    replied_to = message.get("answers") or ""
    if replied_to:
        for qid, question in questions.items():
            if replied_to in question.get("messages", []):
                return qid, []
    kind = kind_of(message)
    waiting = [(qid, q) for qid, q in questions.items()
               if q.get("kind", TEXT) == kind and _open_at(q, message["sent_at"])]
    if len(waiting) == 1:
        return waiting[0][0], []
    return None, sorted(waiting, key=lambda w: w[1]["opened_at"]) if len(waiting) > 1 else []


def _explain(message, waiting, answered):
    """Your message wasn't a Reply while several questions of its kind were open: say so, once. A question that has no
    message yet (declared with expect) gets one, so there's something to Reply to."""
    log(f"a Discord message of yours wasn't handled: {len(waiting)} questions were waiting and it wasn't a Reply")
    state = _load()
    if answered or message["id"] in state["explained"]:
        return
    lines = "\n".join(f"- {q['label']}" for _, q in waiting)
    what = (f"{len(waiting)} photos" if kind_of(message) == PHOTO else
            f"{len(waiting)} questions waiting for your answer")
    text = (f"I'm waiting for {what}, so I can't tell which one this is for:\n{lines}\n\n"
            f"Send it again as a **Reply** to the message it's for (hover over my message and click Reply, "
            f"or long-press it on your phone). I didn't do anything with this message.")
    if say(text, reply_to=message["id"]):
        state = _load()
        state["explained"] = (state["explained"] + [message["id"]])[-KEEP_EXPLAINED:]
        _save(state)
        for _, q in waiting:
            if not q.get("messages"):
                say(f"{q['label'][0].upper()}{q['label'][1:]}: Reply to this message with it.",
                    owner=q["owner"], key=q["key"])


def _handle(message, now, answered):
    """Hand one of your messages to whoever it's for. Returns False if that couldn't finish (read it again later)."""
    questions = _load()["questions"]
    qid, waiting = target(message, questions)
    if waiting:
        _explain(message, waiting, answered)
        return True
    if qid is None:
        handlers = [(owner, fn) for owner, (fn, unasked) in _handlers.items() if kind_of(message) in unasked]
        question = None
        if not handlers and kind_of(message) == PHOTO and not answered:
            say("I'm not waiting for a photo right now, so I didn't do anything with this one.", reply_to=message["id"])
    else:
        q = questions[qid]
        handler = _handlers.get(q["owner"])
        handlers = [(q["owner"], handler[0])] if handler else []
        question = {"owner": q["owner"], "key": q["key"], "kind": q.get("kind", TEXT),
                    "open": _open_at(q, message["sent_at"])}
    for owner, fn in handlers:
        done, answer = fn(message, question, now)
        if not done:
            return False
        if answer and not answered:
            if question is None:
                say(answer, reply_to=message["id"])
            else:
                say(answer, reply_to=message["id"], owner=question["owner"], key=question["key"])
    return True


def read(now):
    """Handle every message of yours since the last read. Returns whether your DMs are read up to now. Blocks for the
    network (and for Claude, through the handlers)."""
    global _problem
    with lock:
        state = _load()
        channel, why = _channel(state)
        messages = None
        if channel:
            after = state.get("last_seen_id") or discord.snowflake_at(now - timedelta(days=FIRST_READ_DAYS))
            messages, why = discord.dm_messages(channel, str(after))
        if messages is None:
            if why != _problem:
                _problem = why
                log(f"your Discord messages couldn't be read: {why}")
            return False
        if _problem is not None:
            _problem = None
            log("reading your Discord messages works again")
        answered = {m["answers"] for m in messages if not m["mine"] and m["answers"]}
        for m in messages:
            if m["mine"] and not _handle(m, now, m["id"] in answered):
                return False  # tried again at the next read, from this message on
            state = _load()  # handling it may have changed it (a question closed, an answer sent)
            state.update(channel_id=channel, last_seen_id=m["id"])
            _save(state)
        state = _load()
        state.update(channel_id=channel, read_until=_iso(now))
        _save(state)
        return True


def read_until():
    """Up to when your DMs were read on this machine, or None."""
    return _parse(_load().get("read_until"))
