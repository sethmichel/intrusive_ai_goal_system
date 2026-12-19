import threading
import time
from datetime import datetime, time as dtime, timedelta

import Alarm_Times
import Discord_App
import Discord_Inbox
import Discord_Notifier
import Photo_Checks
import Report_Wake
import Sync
import Violations
import Wake
from App_Log import log
from Config import (
    ALARM_ASK_EVERY_MINUTES,
    ALARM_ASK_HOUR,
    ALARM_ASK_STAY_AWAKE_MINUTES,
    ALARM_CLOSE_DISCORD_MINUTES_BEFORE,
    ALARM_DISCORD_CLOSED_WAIT_SECONDS,
    ALARM_EARLIEST_HOUR,
    ALARM_GRACE_DAYS,
    ALARM_IDLE_POLL_SECONDS,
    ALARM_LAST_CHECK,
    ALARM_LAST_CHECK_STAY_AWAKE_MINUTES,
    ALARM_LATEST_HOUR,
    ALARM_OPT_OUT_AFTER_MONTHS,
    ALARM_PROCESS_MINUTES,
    ALARM_PROOF_MINUTES,
    ALARM_WAKE_MINUTES_BEFORE,
    ALARM_WAKES_THIS_MACHINE,
)
from Device import DEVICE, PC
from Tracker import seconds_since_last_input
from Work_Goals import day_label

'''
the wake-up alarm (v1.8 step h): prove you're up and out of bed with a photo within ALARM_PROOF_MINUTES of your
alarm, every morning. It's an attachment to one "every day" photo check (Photo_Checks.py: the linked check's deadline
is the alarm's, a missed morning is that check's violation, even in beta,
except in the first ALARM_GRACE_DAYS mornings after it's turned on: a popup only). This doesn't ring; your phone does.

Turning it on, moving it to another check, setting tomorrow's alarm time and turning it off: the Alarm button on the
GUI's home screen (turn_on, move_to, set_alarm_time, turn_off). The bot can set a day's time only while it has none.
Off only ALARM_OPT_OUT_AFTER_MONTHS after it was turned on, and that's a violation (judge). All of it counts from the
next day on.

The bot (AlarmBot, run by the tracker every accountability check). It only ever talks to YOU (user_snowflake_id):
  - the alarm time: from ALARM_ASK_HOUR (7 PM), if tomorrow's alarm was set today, it DMs you a reminder of it (again
    after every change in the app); if not, it asks for it every ALARM_ASK_EVERY_MINUTES until it's set or it's
    midnight. Not set: the last alarm time stays. You set it by answering with a time (any time before midnight
    counts for the next day, the bot confirms it) only while the next day has none of its own; after that only the
    app changes it, and a time DMed to the bot gets "already set" back.
  - at the alarm: a DM asking for the photo (once, not if one is in already). Discord's app is closed on the computer
    first (Discord_App.py), or your phone may stay silent: from ALARM_CLOSE_DISCORD_MINUTES_BEFORE the alarm (on both
    machines, if they're awake), and again right before the DM. If it can't be closed, the DM goes out anyway.
  - the photo: DM it between the alarm and ALARM_PROOF_MINUTES after it. Claude checks it and the bot answers; if it
    isn't accepted you can send another one until the time is up.
  What counts is when Discord got a message, not when this read it, so everything also works late: a PC that was
  asleep reads the missed messages when it wakes up, and a morning isn't judged before your DMs were read past
  its end (Alarm_Times.read_past). Your DMs are read by Discord_Inbox.py: tomorrow's time is a text question, the
  morning's photo a photo request, declared (Discord_Inbox.expect) from EARLY_PHOTO_MINUTES before the alarm to
  LATE_PHOTO_MINUTES after its time is up (so a photo sent before the bot's "good morning" counts, and one a bit off
  is told "too early" / "too late"). A time comes here when it's a Reply to the time question, the only text question
  open, or when no text question is open (a time sent unasked); a photo when it's a Reply to the photo request or the
  only photo request open. Photos nobody asked for aren't the alarm's. With another question of the same kind open
  too (Claude's joke, another feature's photo), you have to use Reply. The photo goes through
  Photo_Checks.submit_discord_photo (the message's time is when it was taken). An answer is sent as a Discord reply
  to your message; one that already has a reply isn't answered twice (the other machine may have done it).
  Who does it: the lead machine, like the judges (a laptop only after the startup wait).

Waking (only where Config.ALARM_WAKES_THIS_MACHINE: the PC; Wake.py): the PC wakes itself
  - ALARM_WAKE_MINUTES_BEFORE the alarm, and stays awake until ALARM_PROCESS_MINUTES after the photo's time is up
  - at ALARM_ASK_HOUR to ask or remind, for ALARM_ASK_STAY_AWAKE_MINUTES
  - at ALARM_LAST_CHECK (11:50 PM) to say the last time stays, for ALARM_LAST_CHECK_STAY_AWAKE_MINUTES
  (the last two only while tomorrow's alarm isn't set, or its reminder isn't sent yet) and then goes back to sleep,
  if it was this that woke it (Wake.woke_for: up to WAKE_LATE_MINUTES late counts, the PC's wake-ups come minutes
  late) and nobody is using it (input in the first 30 seconds after the wake-up doesn't count; after a touch it
  sleeps once nobody touched it for 10 minutes, unless it was touched again 2+ minutes after the first touch).
  The same goes for the friend report's wake-up at 8:47
  (Report_Wake only holds the PC awake; once it lets go, back_to_sleep puts it to sleep: Windows itself often doesn't).
  If an alarm time was changed while the PC slept, it finds out at its next wake-up and sets the new one. After a
  restart overnight the tracker isn't running, so nothing wakes or asks; the photo still counts and is found once
  you sign in.
'''

HOLD_REASON = "wake-up alarm"
SET_IT_HERE = "the Alarm button on the Activity Tracker's home screen"
ASK, REMIND = "ask", "remind"  # what the bot still has to say about tomorrow's alarm in the evening
EARLY_PHOTO_MINUTES = 60  # the photo request opens this long before the alarm (a photo then gets "too early")
LATE_PHOTO_MINUTES = 5  # ...and closes this long after the photo's time is up (a photo then gets "too late")
SLEEP_ANYWAY_MINUTES = 10  # back to sleep after this long even if Discord couldn't be read
REPORT_SOON_MINUTES = 5  # not back to sleep this close to the next time it has to be awake
WAKE_INPUT_GRACE_SECONDS = 30  # input this soon after a wake-up isn't a person (devices reconnecting; 12/17)
IDLE_SLEEP_MINUTES = 10  # after a touch, back to sleep anyway once nobody has touched it for this long
IN_USE_MINUTES = 2  # input this long after the first touch since the wake-up = someone is really using it
JUDGE_LOOKBACK_DAYS = 60
OFF_KEY = "alarm-off-"
OWNER = "alarm"  # its questions in Discord_Inbox: "time:<the day it's for>" and "photo:<the day>"
TIME_Q, PHOTO_Q = "time", "photo"


def _key(kind, day):
    return f"{kind}:{day.isoformat()}"


def _photo_label(day, now):
    """How the inbox names the photo request (shown in Discord: never the check's name)."""
    return "the photo for this morning's alarm" if day == now.date() else f"the photo for {day_label(day)}'s alarm"


def _photo_until(window):
    return window[1] + _minutes(LATE_PHOTO_MINUTES)


# ── turning it on and off (the GUI) ──

def problem_with(check):
    """Why this check can't be the alarm's, or ""."""
    return "" if Photo_Checks.can_be_alarm(check) else "only a check that's due every day can be linked"


def _linkable(check_id):
    check = Photo_Checks.find_check(check_id)
    if check is None:
        raise ValueError("That check doesn't exist anymore.")
    problem = problem_with(check)
    if problem:
        raise ValueError(f"Photo check {check['label']} can't be linked: {problem}.")
    return check


def turn_on(check_id, time_text, now=None):
    """Turn the alarm on with this check; time_text: tomorrow's alarm ("7:30 am"). Raises ValueError."""
    now = now or datetime.now()
    if Alarm_Times.load().check is not None:
        raise ValueError("The alarm is on already.")
    check = _linkable(check_id)
    value = Alarm_Times.parse_time(time_text)
    problem = Discord_Notifier.user_problem()
    if problem:
        raise ValueError(f"The bot can't message you: {problem}.")
    Alarm_Times.set_time(value, now)
    Alarm_Times.add_event(Alarm_Times.LINKED, now, check=check_id)
    log(f"wake-up alarm turned on with photo check {check['label']}, first alarm tomorrow")


def move_to(check_id, now=None):
    """Link the alarm to another check, from tomorrow on (free). Raises ValueError."""
    now = now or datetime.now()
    alarm = Alarm_Times.load()
    if alarm.check is None:
        raise ValueError("The alarm is off.")
    if alarm.check == check_id:
        raise ValueError("It's linked to that check already.")
    check = _linkable(check_id)
    Alarm_Times.add_event(Alarm_Times.LINKED, now, check=check_id)
    log(f"wake-up alarm linked to photo check {check['label']} from tomorrow on")


def set_alarm_time(time_text, now=None):
    """Set tomorrow's alarm ("7:30 am"), the GUI being the only place to. Returns (that day, "HH:MM"). Raises
    ValueError."""
    now = now or datetime.now()
    if Alarm_Times.load().check is None:
        raise ValueError("The alarm is off.")
    value = Alarm_Times.parse_time(time_text)
    day = Alarm_Times.set_time(value, now)
    log(f"wake-up alarm: set to {Alarm_Times.describe(value)} for {day_label(day)}")
    return day, value


def last_time(alarm, now):
    """Today's alarm time ("HH:MM"; the one picked yesterday, or carried over), for the GUI's "Use again"; or None."""
    return alarm.time_on(now.date())


def reminder_note(now=None):
    """What the GUI says about the bot's reminder after a time was set."""
    now = now or datetime.now()
    if now.hour >= ALARM_ASK_HOUR:
        return "The bot will DM you a reminder of it in a few minutes."
    return f"The bot will DM you a reminder of it at {ALARM_ASK_HOUR % 12}:00 PM."


def can_turn_off(alarm, now):
    """(allowed, reason it isn't)."""
    if alarm.check is None:
        return False, "The alarm is off already."
    on_since = alarm.on_since
    allowed = datetime.combine(Photo_Checks.add_months(on_since.date(), ALARM_OPT_OUT_AFTER_MONTHS), on_since.time())
    if now < allowed:
        return False, (f"The alarm can be turned off {ALARM_OPT_OUT_AFTER_MONTHS} month after it was turned on: from "
                       f"{day_label(allowed.date())} {Photo_Checks.clock(allowed)} on.")
    return True, ""


def turn_off(now=None):
    """Turn the alarm off from tomorrow on (a violation). Raises ValueError if it's too early for that."""
    now = now or datetime.now()
    allowed, reason = can_turn_off(Alarm_Times.load(), now)
    if not allowed:
        raise ValueError(reason)
    Alarm_Times.add_event(Alarm_Times.OFF, now)
    log("wake-up alarm turned off")


def judge(now=None):
    """Record turning the alarm off (missed mornings are Photo_Checks.judge's)."""
    now = now or datetime.now()
    for e in Alarm_Times.load().offs:
        at = datetime.fromisoformat(e["at"])
        if at.date() >= now.date() - timedelta(days=JUDGE_LOOKBACK_DAYS):
            Violations.record(Violations.ALARM, f"{OFF_KEY}{e['id']}", "I turned off my wake-up alarm", at, now=now)


def next_window(alarm, now):
    """(day, alarm, last moment for the photo) of the next alarm whose photo can still be sent, or None."""
    for day in (now.date(), now.date() + timedelta(days=1)):
        window = alarm.window_on(day)
        if window is not None and now < window[1]:
            return day, *window
    return None


# ── the bot and the waking (the tracker) ──

def _at(day, hour, minute=0):
    return datetime.combine(day, dtime(hour, minute))


def _minutes(n):
    return timedelta(minutes=n)


class AlarmBot:
    """`wake`, `idle_seconds` and `close_discord` are replaced in tests (and Discord_Inbox.discord)."""

    def __init__(self, wake=Wake, idle_seconds=seconds_since_last_input, check_fn=None,
                 wakes=ALARM_WAKES_THIS_MACHINE, close_discord=Discord_App.close):
        self.wake = wake
        self.idle_seconds = idle_seconds
        self.check_fn = check_fn
        self.wakes = wakes
        self.close_discord = close_discord
        self._lock = threading.Lock()
        self._woke_at = None  # when the PC woke up for this, until it's asleep again or someone uses it
        self._touched_at = None  # the first input seen since that wake-up (past the grace), if any
        self._read_at = None  # the last time your DMs were read
        Discord_Inbox.register(OWNER, self._handle, unasked=(Discord_Inbox.TEXT,))

    # ── waking, staying awake, going back to sleep ──

    def _woke_for(self, now):
        """What the PC woke up for by itself, if this wake-up noticed at `now` is one of ours: the wake timer this
        sets, or the friend report's scheduled task (Report_Wake). None: someone woke it, or something else did."""
        if self.wake.woke_for(self.wake.armed_for(), now):
            return "the wake-up alarm"
        start, end = Report_Wake.window(now)
        if start <= now < end:
            return "the friend's report"
        return None

    def on_resume(self, now):
        """The tracker loop noticed the PC was asleep until now."""
        reason = self._woke_for(now) if self.wakes else None
        with self._lock:
            self._woke_at = now if reason else None
            self._touched_at = None
            self._read_at = None  # read your DMs right away
        if reason:
            log(f"the PC woke up by itself for {reason}; it goes back to sleep afterwards unless someone uses it")
        elif self.wakes:
            armed = self.wake.armed_for()
            log(f"the PC woke up, not for the alarm or the report (wake-up set for "
                f"{f'{armed:%m/%d %H:%M}' if armed else 'nothing'}): Windows decides when it sleeps again")
        self.stay_awake(now)

    def _hold_windows(self, alarm, now):
        """[(from, to)] today's times the PC has to be awake for."""
        today = now.date()
        windows = []
        proof = alarm.window_on(today)
        if proof is not None:
            windows.append((proof[0] - _minutes(ALARM_WAKE_MINUTES_BEFORE), proof[1] + _minutes(ALARM_PROCESS_MINUTES)))
        if alarm.check is not None and (self._woke_at is not None or self._evening_due(alarm, today)):
            ask, last = _at(today, ALARM_ASK_HOUR), _at(today, *ALARM_LAST_CHECK)
            windows.append((ask, ask + _minutes(ALARM_ASK_STAY_AWAKE_MINUTES)))
            windows.append((last, last + _minutes(ALARM_LAST_CHECK_STAY_AWAKE_MINUTES)))
        return windows

    def next_wake(self, alarm, now):
        """When the PC has to wake up next if it goes to sleep now, or None."""
        times = []
        for day in (now.date() + timedelta(days=i) for i in range(3)):
            proof = alarm.window_on(day)
            if proof is not None:
                times.append(proof[0] - _minutes(ALARM_WAKE_MINUTES_BEFORE))
            if self._evening_due(alarm, day):
                times += [_at(day, ALARM_ASK_HOUR), _at(day, *ALARM_LAST_CHECK)]
        return min((t for t in times if t > now), default=None)

    @staticmethod
    def _evening_due(alarm, day):
        """What the bot still has to say on the evening of `day` about the next day's alarm: ASK (not set yet),
        REMIND (set, but its reminder isn't sent yet) or None. Local files only (stay_awake runs right after a wake)."""
        if alarm.check is None:
            return None
        latest = alarm.latest_for(day + timedelta(days=1))
        if latest is None:
            return ASK
        return None if Alarm_Times.load_state().get("told") == latest[1] else REMIND

    def stay_awake(self, now):
        """Hold the PC awake (or let go) and set the next wake-up. No network: it has to happen right after a wake."""
        if not self.wakes:
            return
        alarm = Alarm_Times.load()
        want = any(start <= now < end for start, end in self._hold_windows(alarm, now))
        if self.wake.hold(HOLD_REASON, want):
            log("keeping the PC awake for the wake-up alarm" if want else "done with the wake-up alarm for now")
        self.wake.wake_at(self.next_wake(alarm, now))

    def _in_use(self, now):
        """Whether someone is using the PC that woke up by itself: None = no (nobody touched it since the wake-up,
        or not for IDLE_SLEEP_MINUTES), False = touched under IDLE_SLEEP_MINUTES ago (wait), True = in use. Input
        in the first WAKE_INPUT_GRACE_SECONDS doesn't count (on 12/17 something registered as input right after a
        wake-up nobody was there for, and the PC stayed up for hours). Input again IN_USE_MINUTES after the first
        touch is a person: then the PC is left to Windows for good."""
        idle = self.idle_seconds()
        last_input = now - timedelta(seconds=idle)
        if last_input <= self._woke_at + timedelta(seconds=WAKE_INPUT_GRACE_SECONDS):
            return None
        if self._touched_at is None:
            self._touched_at = last_input
            log("the PC was touched after it woke up by itself; it goes back to sleep if nobody touches it for "
                f"{IDLE_SLEEP_MINUTES} minutes")
        if last_input - self._touched_at >= _minutes(IN_USE_MINUTES):
            return True
        return False if idle < IDLE_SLEEP_MINUTES * 60 else None

    def back_to_sleep(self, now):
        """If the PC woke up by itself (for the alarm or the friend's report, _woke_for), nothing holds it awake any
        more (this, Report_Wake) and nobody is using the PC (_in_use): put it back to sleep. The last thing in a run.
        Returns whether it slept."""
        if not self.wakes or self._woke_at is None:
            return False
        awake = (now - self._woke_at).total_seconds()
        in_use = self._in_use(now)
        if in_use:
            self._woke_at = None
            log("someone is using the PC, so it isn't put back to sleep")
            return False
        self.stay_awake(now)
        if (in_use is False or self.wake.holding()
                or (self._read_at is None and awake < SLEEP_ANYWAY_MINUTES * 60)):
            return False
        upcoming = [t for t in (self.wake.armed_for(), Report_Wake.window(now)[0]) if t is not None and t > now]
        if any(t - now < _minutes(REPORT_SOON_MINUTES) for t in upcoming):
            return False
        self._woke_at = None
        log("putting the PC back to sleep")
        return self.wake.sleep_now()

    # ── Discord ──

    def _on_duty(self, now):
        return Sync.is_lead(now) and (DEVICE == PC or Sync.settled(now))

    def _due_to_read(self, alarm, now):
        if self._read_at is None:
            return True
        proof = alarm.window_on(now.date())
        if proof is not None and proof[0] - _minutes(ALARM_WAKE_MINUTES_BEFORE) <= now:
            if now < proof[1] + _minutes(ALARM_PROCESS_MINUTES) or not Alarm_Times.read_past(proof[1], now):
                return True
        return (alarm.check is not None and now.hour >= ALARM_ASK_HOUR
                or (now - self._read_at).total_seconds() >= ALARM_IDLE_POLL_SECONDS)

    def tick(self, now=None):
        """Read your DMs if it's time to, answer them, and ask for (or remind you of) tomorrow's alarm. Blocks for the
        network and Claude."""
        now = now or datetime.now()
        self.stay_awake(now)
        alarm = Alarm_Times.load()
        self._close_discord_early(alarm, now)
        if (alarm.check is None and alarm.check_on(now.date()) is None) or not self._on_duty(now):
            return
        if not self._due_to_read(alarm, now):
            return
        self._expect_photo(alarm, now)
        if not Discord_Inbox.read(now):
            return
        self._read_at = now
        self._wake_up_call(Alarm_Times.load(), now)
        self._evening(Alarm_Times.load(), now)
        self.stay_awake(now)  # a reminder sent, or a time set on the other machine, may have moved the next wake-up

    def _handle(self, m, question, now):
        """(handled, the answer or None) for one of your messages that Discord_Inbox gave the alarm: it answers one of
        its questions (`question`), or, for text, none at all (None: a time sent unasked). A photo is the morning's
        photo (only a Reply or the photo request brings one here) and a time tomorrow's time."""
        alarm = Alarm_Times.load()
        if m["attachments"]:
            if question is None:
                return True, None
            if question["kind"] != Discord_Inbox.PHOTO:
                return True, "That's a photo, but I asked for a time. Answer like **7:30 AM**."
            return self._photo(alarm, m)
        if alarm.check is None or (alarm.on_since is not None and m["sent_at"] < alarm.on_since):
            return True, None
        if Alarm_Times.looks_like_time(m["text"]):
            at = max(m["sent_at"], m["edited_at"] or m["sent_at"])  # editing an old message doesn't backdate a time
            return True, self._time(m, at)
        kind = question["key"].split(":")[0] if question else None
        if kind == TIME_Q and question["open"]:
            return True, f"I only understand an alarm time. {Alarm_Times.FORMAT_HINT}"
        if kind == PHOTO_Q and question["open"]:
            return True, "I need the photo itself: send it as an attachment."
        return True, None

    def _time(self, m, at):
        """An alarm time DMed to the bot: it sets the next day's alarm only while that day has none of its own yet;
        changing one that's set is for the app."""
        event_id = f"discord-{m['id']}"
        day = at.date() + timedelta(days=1)
        alarm = Alarm_Times.load()
        if alarm.answered(day) and not alarm.has_event(event_id):
            Discord_Inbox.close(OWNER, _key(TIME_Q, day), at)
            value, _ = alarm.latest_for(day)
            return (f"Your alarm on {day_label(day)} is already set to **{Alarm_Times.describe(value)}**, so I didn't "
                    f"change it. To change it, use {SET_IT_HERE}.")
        try:
            value = Alarm_Times.parse_time(m["text"])
        except ValueError as e:
            return f"That didn't work, your alarm wasn't set. {e}"
        Alarm_Times.set_time(value, at, event_id)
        Discord_Inbox.close(OWNER, _key(TIME_Q, day), at)
        log(f"wake-up alarm: set to {Alarm_Times.describe(value)} for {day_label(day)} (by Discord)")
        alarm = Alarm_Times.load()
        window = alarm.window_on(day)
        if window is None or alarm.latest_for(day) != (value, event_id):
            return None  # the app set it too, later
        state = Alarm_Times.load_state()
        state["told"] = event_id  # this answer is its reminder
        Alarm_Times.save_state(state)
        return (f"Got it: your alarm is **{Alarm_Times.describe(value)}** on {day_label(day)}. Send me the photo for "
                f"{self._check_label(alarm, day)} between {Photo_Checks.clock(window[0])} and "
                f"{Photo_Checks.clock(window[1])}. To change it, use {SET_IT_HERE}.")

    def _check_label(self, alarm, day):
        check = Photo_Checks.find_check(alarm.check_on(day) or "", include_deleted=True)
        return f"photo check {check['label']}" if check else "your alarm's photo check"

    def _photo(self, alarm, m):
        """The morning's photo: for the check that's the alarm's on the day it was sent (Discord's time)."""
        sent = m["sent_at"]
        window = alarm.window_on(sent.date())
        if window is None:
            return True, "There's no wake-up alarm that day, so I didn't do anything with this photo."
        answers = []
        for attachment in m["attachments"]:
            data, why, retry = b"", "", False
            if window[0] <= sent < window[1]:  # no need to download one that can't count
                data, why, retry = Discord_Inbox.download(attachment["url"])
            if data is None:
                if retry:
                    log(f"wake-up alarm: a photo couldn't be downloaded, trying again: {why}")
                    return False, None
                answers.append(f"I couldn't download that photo ({why}). Send it again.")
                continue
            status, message = Photo_Checks.submit_discord_photo(alarm.check_on(sent.date()), data, sent,
                                                                attachment["id"], self.check_fn)
            if message and message not in answers:
                answers.append(message)
            if status in (Photo_Checks.APPROVED, Photo_Checks.PENDING):  # in, in time: the question's answered
                Discord_Inbox.close(OWNER, _key(PHOTO_Q, sent.date()), sent)
            if status == Photo_Checks.APPROVED:
                break
        return True, "\n\n".join(answers) or None

    def _expect_photo(self, alarm, now):
        """Declare the photo requests of yesterday's and today's alarms (before reading, so a photo sent before the bot
        asked, or while this PC slept, still finds its request)."""
        for day in (now.date() - timedelta(days=1), now.date()):
            window = alarm.window_on(day)
            if window is not None:
                Discord_Inbox.expect(OWNER, _key(PHOTO_Q, day), _photo_label(day, now), window[0] -
                                     _minutes(EARLY_PHOTO_MINUTES), _photo_until(window), now)

    def _close_discord_early(self, alarm, now):
        """Just before the alarm: close Discord here, on the lead machine or not (either one can keep the phone
        silent), so Discord has noticed by the time the DM goes out."""
        window = alarm.window_on(now.date())
        if window is not None and window[0] - _minutes(ALARM_CLOSE_DISCORD_MINUTES_BEFORE) <= now < window[0]:
            self.close_discord()

    def _wake_up_call(self, alarm, now):
        """At the alarm: a DM asking for the photo, once a morning, unless one is in already."""
        today = now.date()
        window = alarm.window_on(today)
        if window is None or not window[0] <= now < window[1]:
            return
        state = Alarm_Times.load_state()
        if state.get("woke_you") == today.isoformat():
            return
        check = Photo_Checks.find_check(alarm.check_on(today) or "", include_deleted=True)
        if check is not None:
            result = Photo_Checks.period_result(check, today, today, check["schedule"], Photo_Checks.submissions())
            if today in result["approved"] or today in result["pending"]:
                return
        text = (f"Good morning! It's your {Photo_Checks.clock(window[0])} alarm: send me the photo for "
                f"{self._check_label(alarm, today)} by **{Photo_Checks.clock(window[1])}**.")
        if self.close_discord():  # opened again, or the PC woke up late
            time.sleep(ALARM_DISCORD_CLOSED_WAIT_SECONDS)
        if Discord_Inbox.ask(OWNER, _key(PHOTO_Q, today), _photo_label(today, now), text, _photo_until(window), now,
                             kind=Discord_Inbox.PHOTO):
            state["woke_you"] = today.isoformat()
            Alarm_Times.save_state(state)
            log("wake-up alarm: asked you for the photo")

    def _evening(self, alarm, now):
        """From ALARM_ASK_HOUR on: remind you of tomorrow's alarm if it was set today, else ask you to set it."""
        if now.hour < ALARM_ASK_HOUR:
            return
        due = self._evening_due(alarm, now.date())
        if due != ASK:  # set (here, in the app or on the other machine): the question is over
            Discord_Inbox.close(OWNER, _key(TIME_Q, now.date() + timedelta(days=1)), now)
        if due == REMIND:
            self._remind(alarm, now)
        elif due == ASK:
            self._ask(alarm, now)

    def _remind(self, alarm, now):
        """Tell you tomorrow's alarm, once per time set (a change gets its own reminder)."""
        tomorrow = now.date() + timedelta(days=1)
        value, event_id = alarm.latest_for(tomorrow)
        window = alarm.window_on(tomorrow)
        state = Alarm_Times.load_state()
        if window is None:  # the alarm is off from tomorrow on: nothing to remind
            return
        text = (f"Reminder: your alarm tomorrow ({day_label(tomorrow)}) is **{Alarm_Times.describe(value)}**. Send me "
                f"the photo for {self._check_label(alarm, tomorrow)} between {Photo_Checks.clock(window[0])} and "
                f"{Photo_Checks.clock(window[1])}. To change it before midnight, use {SET_IT_HERE}.")
        if Discord_Inbox.say(text):
            state["told"] = event_id
            Alarm_Times.save_state(state)
            log(f"wake-up alarm: reminded you of {day_label(tomorrow)}'s alarm")

    def _ask(self, alarm, now):
        """Ask you to set tomorrow's alarm in the app, until it's set."""
        tomorrow = now.date() + timedelta(days=1)
        state = Alarm_Times.load_state()
        asked = state.get("asked") if isinstance(state.get("asked"), dict) else {}
        if asked.get("day") != tomorrow.isoformat():
            asked = {"day": tomorrow.isoformat(), "at": None, "final": False}
        current = alarm.time_on(tomorrow)
        stays = Alarm_Times.describe(current) if current else None
        final = now >= _at(now.date(), *ALARM_LAST_CHECK)
        if asked.get("final"):
            return
        if final:
            text = (f"You didn't set it, so your alarm stays **{stays}** tomorrow ({day_label(tomorrow)}). You can still "
                    f"set it until midnight: answer with a time, or use {SET_IT_HERE}.")
        else:
            last = datetime.fromisoformat(asked["at"]) if asked.get("at") else None
            if last is not None and now - last < _minutes(ALARM_ASK_EVERY_MINUTES):
                return
            text = (f"What time is your alarm tomorrow ({day_label(tomorrow)})? Answer like **7:30 AM** "
                    f"({ALARM_EARLIEST_HOUR}:00 AM or later, before {ALARM_LATEST_HOUR}:00 AM), or set it with "
                    f"{SET_IT_HERE}. Not set by midnight: it stays **{stays}**. I'll keep asking every "
                    f"{ALARM_ASK_EVERY_MINUTES} minutes.")
        label = f"your alarm time for {day_label(tomorrow)}"
        if Discord_Inbox.ask(OWNER, _key(TIME_Q, tomorrow), label, text, _at(tomorrow, 0), now):
            asked.update(at=now.isoformat(timespec="seconds"), final=final)
            state["asked"] = asked
            Alarm_Times.save_state(state)


def rules_text():
    """Everything about the alarm, for the GUI's alarm window."""
    last_hour, last_minute = ALARM_LAST_CHECK
    last_check = f"{last_hour % 12 or 12}:{last_minute:02d} PM"
    return (f"Every morning, send the linked check's photo to the bot on Discord within {ALARM_PROOF_MINUTES} minutes of "
            f"your alarm. Missing it goes in your friend's report, even if the check is in beta. Only the first "
            f"{ALARM_GRACE_DAYS} mornings after you turn the alarm on are free, to make sure Discord's notifications "
            f"reach you. (Your phone rings, not this.)\n\n"
            f"Set tomorrow's alarm here ({ALARM_EARLIEST_HOUR}:00 AM or later, before {ALARM_LATEST_HOUR}:00 AM; "
            f"\"Use again\" takes today's time), or answer the bot on Discord with a time like 7:30 AM while it isn't "
            f"set yet; once it's set, only here can change it. From {ALARM_ASK_HOUR % 12}:00 PM the bot DMs you a "
            f"reminder of it if you set it today, else it asks you to set it until you do. Not set by midnight: the "
            f"last alarm time stays. A time set after midnight is for the next day, never that morning. At the alarm, "
            f"the bot DMs you for the photo; Discord is closed on this computer just before that, so your phone makes a "
            f"sound. If the bot has more than one question waiting for you (say, Claude's joke "
            f"before the friend's report), answer with Discord's Reply on the question you mean.\n\n"
            f"If it's asleep, the PC wakes itself just before the alarm, at {ALARM_ASK_HOUR % 12}:00 PM to ask or "
            f"remind, and at {last_check} if you haven't set it, then goes back to sleep. Don't shut it down at "
            f"night.\n\n"
            f"Everything you change here counts from tomorrow on. Turning the alarm off is only possible "
            f"{ALARM_OPT_OUT_AFTER_MONTHS} month after turning it on, and goes in your friend's report. Linking another "
            f"check is free.")
