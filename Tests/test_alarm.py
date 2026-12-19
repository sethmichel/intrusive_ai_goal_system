"""
v1.8 step h, the wake-up alarm (monitoring_system/Alarm.py, Alarm_Times.py, the alarm parts of Photo_Checks.py,
Wake.py): turning it on / moving it / turning it off, alarm times set in the app or by DM while unset (carried over,
locked at midnight), the bot reminding of / asking for tomorrow's alarm from 7 PM, the DM at the alarm, the photo by DM (too early, too late, rejected, approved, Claude or Discord down), judging (also in
beta, only after Discord was read), when the PC wakes, stays awake and goes back to sleep, and two machines.

    python Tests/test_alarm.py

Scratch data/secrets/sync folders. Discord, Claude, the wake timer and sleeping are faked: nothing is sent anywhere and
the PC isn't put to sleep.
"""
import io
import json
import os
import random
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "alarm")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
SYNC = os.path.join(SCRATCH, "sync")
os.environ["ACTIVITY_TRACKER_DATA_DIR"] = os.path.join(SCRATCH, "data")
os.environ["ACTIVITY_TRACKER_SECRETS_DIR"] = os.path.join(SCRATCH, "secrets")
os.environ["ACTIVITY_TRACKER_SYNC_DIR"] = SYNC
os.environ["ACTIVITY_TRACKER_DEVICE"] = "pc"
for d in ("data", "secrets", "sync", "photos"):
    os.makedirs(os.path.join(SCRATCH, d))
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from datetime import date, datetime, timedelta  # noqa: E402

from PIL import Image  # noqa: E402

import AI_Addition  # noqa: E402
import Alarm  # noqa: E402
import Alarm_Times  # noqa: E402
import Claude_Vision  # noqa: E402
import Discord_App  # noqa: E402
import Discord_Inbox  # noqa: E402
import Discord_Notifier  # noqa: E402
import Home_Checklist  # noqa: E402
import Photo_Checks as PC  # noqa: E402
import Violations  # noqa: E402
import Wake  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


def refused(fn):
    try:
        fn()
    except ValueError as e:
        return str(e)
    return ""


def t(day, hour, minute=0, second=0):
    return datetime(2026, 12, day, hour, minute, second)


_n = [0]


def jpeg(taken=None):
    _n[0] += 1
    image = Image.new("RGB", (64, 48), tuple(random.randrange(256) for _ in range(3)))
    image.putpixel((_n[0] % 64, 0), (_n[0] % 256, 0, 0))
    out, kwargs = io.BytesIO(), {}
    if taken is not None:
        exif = Image.Exif()
        exif[306] = taken.strftime("%Y:%m:%d %H:%M:%S")
        kwargs["exif"] = exif
    image.save(out, format="JPEG", **kwargs)
    return out.getvalue()


def photo_file(taken=None):
    data = jpeg(taken)
    path = os.path.join(SCRATCH, "photos", f"p{_n[0]}.jpg")
    with open(path, "wb") as f:
        f.write(data)
    return path


class FakeDiscord:
    """The DM channel: user_says / user_sends put messages in it, the bot's land in it too."""

    def __init__(self):
        self.messages, self.files, self.down, self.now = [], {}, False, t(1, 0)
        self._last = 0

    snowflake_at = staticmethod(Discord_Notifier.snowflake_at)

    def _add(self, at, mine, text, attachments=(), answers="", edited=None):
        mid = max(int(self.snowflake_at(at)), self._last + 1)
        self._last = max(self._last, mid)
        self.messages.append({"id": str(mid), "mine": mine, "text": text, "sent_at": at, "edited_at": edited,
                              "attachments": list(attachments), "answers": answers})
        return str(mid)

    def user_says(self, at, text, edited=None, answers=""):
        """answers: the id of the message it's a Discord Reply to."""
        return self._add(at, True, text, edited=edited, answers=answers)

    def user_sends(self, at, data=None, answers=""):
        self._n = getattr(self, "_n", 0) + 1
        url = f"https://cdn.discordapp.com/{self._n}.jpg"
        self.files[url] = jpeg() if data is None else data
        return self._add(at, True, "", [{"id": str(self._n), "url": url, "name": "IMG.jpg"}], answers)

    def open_user_dm(self):
        return (None, "offline") if self.down else ("123", "")

    def dm_messages(self, channel, after):
        if self.down:
            return None, "offline"
        return [m for m in sorted(self.messages, key=lambda m: int(m["id"])) if int(m["id"]) > int(after)
                and m["sent_at"] <= self.now], ""

    def post_to_user(self, channel, text, reply_to=None):
        if self.down:
            return []
        return [self._add(self.now, False, text, answers=reply_to or "")]

    def last_bot_message(self, containing):
        return next(m["id"] for m in reversed(self.messages) if not m["mine"] and containing in m["text"])

    def download_attachment(self, url):
        return (None, "offline", True) if self.down else (self.files[url], "", False)

    def bot_said(self, since=0):
        return [m["text"] for m in self.messages[since:] if not m["mine"]]


class FakeWake:
    woke_for = staticmethod(Wake.woke_for)

    def __init__(self):
        self.held, self.armed, self.slept, self.other = False, None, 0, set()

    def hold(self, reason, want):
        changed, self.held = want != self.held, want
        return changed

    def holding(self):
        return ({"alarm"} if self.held else set()) | self.other

    def armed_for(self):
        return self.armed

    def wake_at(self, when):
        self.armed = when
        return when is not None

    def sleep_now(self):
        self.slept += 1
        return True


def verdict(ok):
    return lambda path, name, prompt: Claude_Vision.Verdict(
        ok, "looks right" if ok else "too dark", {"passed": ok, "confidence": 90, "reason": ""})


def claude_down(path, name, prompt):
    raise Claude_Vision.VisionError("Couldn't reach Claude (offline?).", temporary=True)


discord, wake, idle = FakeDiscord(), FakeWake(), [99999]
closes = []  # (when Discord's app was told to close, how many messages there were by then)
Alarm.ALARM_DISCORD_CLOSED_WAIT_SECONDS = 0


def close_discord():
    closes.append((discord.now, len(discord.messages)))
    return False


Discord_Inbox.discord = discord


def make_bot():
    return Alarm.AlarmBot(wake, lambda: idle[0], verdict(True), wakes=True, close_discord=close_discord)


bot = make_bot()


def tick(now):
    """One accountability run at `now`: what the bot newly said."""
    discord.now = now
    n = len(discord.messages)
    bot.tick(now)
    PC.judge(now)
    Alarm.judge(now)
    return discord.bot_said(n)


def violations():
    return {v["key"]: v for v in Violations.merged_state().get("violations", [])}


def missed(check_id, day):
    d = f"2026-12-{day:02d}"
    return violations().get(f"photo-check-{check_id}-{d}-{d}")


PROMPT = "Pass the photo only when it clearly shows an example place, inside or outside. " * 6
DAILY = PC.make_schedule("day", 1, 1)

print("alarm times")
for text, want in (("7:30 AM", "07:30"), ("7:30am", "07:30"), ("07:05 a.m.", "07:05"), ("4:00 am", "04:00"),
                   ("9:59 am", "09:59")):
    check(f"'{text}' works", Alarm_Times.parse_time(text) == want)
for text in ("7:30", "7 am", "7:30:10 am", "10:00 am", "3:59 am", "12:05 am", "7:30 pm", "13:00 am", "7:75 am", "yes"):
    check(f"'{text}' refused", refused(lambda text=text: Alarm_Times.parse_time(text)))

print("turning it on")
main_id = PC.create_check("Example place", DAILY, True, PROMPT, photo_file(), photo_file(), t(1, 12), due_time="16:00")
other = PC.create_check("Example other", DAILY, False, PROMPT, photo_file(), photo_file(), t(1, 12))
weekly = PC.create_check("Example weekly", dict(DAILY, unit="week"), False, PROMPT, photo_file(), photo_file(), t(1, 12))
check("off: no wake-ups, nothing read or asked", tick(t(1, 20)) == [] and wake.armed is None and not wake.held)
check("refused without your Discord id", "Discord" in refused(lambda: Alarm.turn_on(main_id, "7:00 am", t(1, 20))))
with open(os.path.join(SCRATCH, "secrets", "activity_tracker_discord_info_SECRETS.json"), "w") as f:
    json.dump({"bot_token": "x", "user_snowflake_id": "1"}, f)
check("a weekly check refused", "every day" in refused(lambda: Alarm.turn_on(weekly, "7:00 am", t(1, 20))))
check("a bad time refused", refused(lambda: Alarm.turn_on(main_id, "11:00 am", t(1, 20))))
check("no alarm time while it's off", "off" in refused(lambda: Alarm.set_alarm_time("7:00 am", t(1, 20))))
Alarm.turn_on(main_id, "7:00 am", t(1, 20))
c = PC.find_check(main_id)
check("its due time is wiped", c["due_time"] is None)
check("...but today still has it", PC.deadline(c, date(2026, 12, 1), date(2026, 12, 1)) == t(1, 16))
check("tomorrow's deadline is 15 minutes after the alarm", PC.deadline(c, date(2026, 12, 2), date(2026, 12, 2)) == t(2, 7, 15))
check("wiping the due time isn't a violation", not PC.change_violations(c))
check("not deletable while linked (even in beta)", not PC.can_delete(c, t(1, 21))[0]
      and refused(lambda: PC.delete_check(main_id, t(1, 21))))
check("no schedule change while linked", refused(lambda: PC.edit_check(main_id, schedule=dict(DAILY, every=2), now=t(1, 21))))
check("no due time while linked", refused(lambda: PC.edit_check(main_id, due_time="23:00", now=t(1, 21))))
check("showing its name still works", PC.edit_check(main_id, reveal_name=True, now=t(1, 21)) == [])
PC.edit_check(main_id, reveal_name=False, now=t(1, 21, 1))
check("no turning it on twice", refused(lambda: Alarm.turn_on(other, "7:00 am", t(1, 21))))
check("no turning it off before a month", refused(lambda: Alarm.turn_off(t(20, 12))))

print("waking for the alarm")
said = tick(t(1, 21))
check("set today: a reminder, not a question", len(said) == 1 and "Reminder" in said[0] and "7:00 AM" in said[0]
      and "What time" not in said[0], said)
check("the reminder doesn't name the check", "Example" not in said[0])
check("only once", tick(t(1, 21, 30)) == [])
check("the PC wakes 3 minutes before the alarm", wake.armed == t(2, 6, 57), wake.armed)
bot.on_resume(t(2, 6, 57, 4))
check("awake: held", wake.held)
tick(t(2, 6, 57, 5))
check("Discord isn't closed yet, nor for the evening reminder", closes == [], closes)
check("not put to sleep during the alarm", not bot.back_to_sleep(t(2, 7, 1)))

print("the photo")
discord.user_sends(t(2, 6, 58))
said = tick(t(2, 6, 58, 30))
check("too early: told so", len(said) == 1 and "Too early" in said[0], said)
check("Discord is closed 2 minutes before the alarm", [c[0] for c in closes] == [t(2, 6, 58, 30)], closes)
before = len(discord.messages)
said = tick(t(2, 7, 0, 10))
check("...and again before the DM, which goes out even if it didn't close", closes[1:] == [(t(2, 7, 0, 10), before)], closes)
check("at the alarm: a DM asking for the photo", len(said) == 1 and "Good morning" in said[0] and "7:15 AM" in said[0]
      and "Example" not in said[0], said)
check("only once", tick(t(2, 7, 1)) == [])
check("Discord can be opened again after it", len(closes) == 2, closes)
bot.check_fn = verdict(False)
discord.user_sends(t(2, 7, 2))
said = tick(t(2, 7, 2, 30))
check("rejected: says why and until when", len(said) == 1 and "too dark" in said[0] and "7:15 AM" in said[0], said)
check("the name isn't in the DM", "Example" not in said[0])
bot.check_fn = verdict(True)
same = jpeg()
discord.user_sends(t(2, 7, 5), same)
said = tick(t(2, 7, 5, 30))
check("another one approved", len(said) == 1 and "Approved" in said[0], said)
check("Claude's answer isn't repeated", tick(t(2, 7, 6)) == [])
st = PC.status(PC.find_check(main_id), t(2, 7, 20))
check("after it, the next period is tomorrow's", st["first"] == date(2026, 12, 3))
tick(t(2, 7, 16))
check("held until 2 minutes after", wake.held)
tick(t(2, 7, 17))
check("then let go", not wake.held)
wake.other = {"friend report"}
check("no sleep while something else needs the PC", not bot.back_to_sleep(t(2, 7, 17, 5)))
wake.other = set()
check("then put back to sleep", bot.back_to_sleep(t(2, 7, 17, 6)) and wake.slept == 1)
check("the next wake-up is 7 PM", wake.armed == t(2, 19), wake.armed)
check("only once", not bot.back_to_sleep(t(2, 7, 18)))
tick(t(2, 9))
check("no violation", missed(main_id, 2) is None)

print("asking at 7 PM")
bot.on_resume(t(2, 19, 0, 3))
check("held for the question", wake.held)
said = tick(t(2, 19, 0, 4))
check("asks, with the last time as the default", len(said) == 1 and "What time" in said[0] and "7:00 AM" in said[0], said)
check("...and says where to set it", "home screen" in said[0], said)
check("not again right away", tick(t(2, 19, 5)) == [])
tick(t(2, 19, 10))
check("asleep again after 10 minutes", not wake.held and bot.back_to_sleep(t(2, 19, 10, 5)))
check("the 11:50 PM check is next", wake.armed == t(2, 23, 50), wake.armed)
Alarm.set_alarm_time("6:30 am", t(2, 22, 48))  # on the laptop, while the PC slept
check("the PC still wakes at 11:50 PM for the reminder", bot.next_wake(Alarm_Times.load(), t(2, 22, 49)) == t(2, 23, 50))
bot.on_resume(t(2, 23, 50, 2))
said = tick(t(2, 23, 50, 3))
check("a time set while it slept is reminded", len(said) == 1 and "Reminder" in said[0] and "6:30 AM" in said[0]
      and "Thu 12/3" in said[0], said)
check("and the PC wakes for the new time", wake.armed == t(3, 6, 27), wake.armed)
tick(t(2, 23, 55))
check("asleep after 5 minutes", bot.back_to_sleep(t(2, 23, 55, 5)))

print("nobody's asleep: asking until answered")
discord.user_sends(t(3, 6, 31))
bot.on_resume(t(3, 6, 27, 2))
said = tick(t(3, 6, 31, 30))
check("a photo in before the bot got to it: no alarm DM", len(said) == 1 and "Approved" in said[0], said)
idle[0] = 3  # touched at 6:42:57
check("someone at the keyboard: no sleep", not bot.back_to_sleep(t(3, 6, 43)))
idle[0] = 7 * 60 + 3
check("...not while it was touched under 10 minutes ago", not bot.back_to_sleep(t(3, 6, 50)))
idle[0] = 10 * 60 + 3
check("...but asleep once nobody touched it for 10 minutes", bot.back_to_sleep(t(3, 6, 53)))
idle[0] = 99999
asked = [bool(tick(t(3, 19) + timedelta(minutes=m))) for m in range(0, 290, 10)]
check("every 30 minutes from 7 PM", [i * 10 for i, a in enumerate(asked) if a] == list(range(0, 290, 30)), asked)
check("the question says a reply works", "Answer like" in discord.bot_said()[-1])
check("Use again offers today's time", Alarm.last_time(Alarm_Times.load(), t(3, 23)) == "06:30")
discord.user_says(t(3, 23, 45), "seven")
said = tick(t(3, 23, 45, 30))
check("a wrong format is explained", len(said) == 1 and "only understand" in said[0], said)
said = tick(t(3, 23, 50))
check("11:50 PM: it stays 6:30", len(said) == 1 and "stays **6:30 AM**" in said[0], said)
check("then it stops asking", tick(t(3, 23, 59)) == [])

print("nothing changes a morning's alarm after midnight")
discord.user_says(t(4, 0, 30), "9:30 am")
said = tick(t(4, 0, 31))
check("not set yet: a DMed time sets it, for the next day after midnight", len(said) == 1 and "Got it" in said[0]
      and "Sat 12/5" in said[0] and "9:30 AM" in said[0], said)
check("this morning's alarm is the same", Alarm_Times.load().window_on(date(2026, 12, 4))[0] == t(4, 6, 30))
check("the confirmation counts as its reminder", bot._evening_due(Alarm_Times.load(), date(2026, 12, 4)) is None)
discord.user_says(t(4, 0, 40), "9:45 am")
said = tick(t(4, 0, 41))
check("set already: a DMed time doesn't change it", len(said) == 1 and "already set" in said[0] and "9:30 AM" in said[0]
      and Alarm_Times.load().time_on(date(2026, 12, 5)) == "09:30", said)
discord.user_says(t(3, 23, 58), "9:30 am", edited=t(4, 6, 0))
tick(t(4, 6, 1))
check("editing an old message doesn't either", Alarm_Times.load().window_on(date(2026, 12, 4))[0] == t(4, 6, 30))
day, _ = Alarm.set_alarm_time("9:15 am", t(4, 1))
check("the app can still change it", day == date(2026, 12, 5) and Alarm_Times.load().time_on(day) == "09:15")
check("...and that gets its own reminder", bot._evening_due(Alarm_Times.load(), date(2026, 12, 4)) == Alarm.REMIND)
Alarm.set_alarm_time("9:30 am", t(4, 1, 1))

print("missing it")
tick(t(4, 6, 46))
discord.user_sends(t(4, 6, 46))
said = tick(t(4, 6, 46, 30))
check("too late: told so", len(said) == 1 and "Too late" in said[0], said)
tick(t(4, 6, 51))
v = missed(main_id, 4)
check("a violation, in beta too", v is not None)
check("in that morning's report", v and v["due_at"] == "2026-12-04T09:00:00", v)
check("its text says alarm, not the name", v and "alarm" in v["text"] and "#1" in v["text"] and "Example" not in v["text"], v)

print("the first 2 mornings are free")
alarm = Alarm_Times.load()
check("grace: the 2 mornings after turning it on, not the day it was turned on or after",
      [alarm.grace_on(date(2026, 12, d)) for d in (1, 2, 3, 4)] == [False, True, True, False])
main = PC.find_check(main_id)
check("a missed grace morning isn't a violation (judged like beta)", PC.is_beta_period(main, date(2026, 12, 3), date(2026, 12, 3))
      and not PC.is_beta_period(main, date(2026, 12, 4), date(2026, 12, 4)))
check("the popup says why", "first 2 mornings" in PC.free_miss_reason(True))

print("Discord or Claude down")
discord.down = True
tick(t(5, 9, 31))
tick(t(5, 9, 50))
check("not judged before Discord could be read", missed(main_id, 5) is None)
discord.user_sends(t(5, 9, 35))
discord.down = False
said = tick(t(5, 10, 20))
check("a photo sent in time is found later and counts", len(said) == 1 and "Approved" in said[0]
      and missed(main_id, 5) is None, said)
bot.check_fn = claude_down
discord.user_sends(t(6, 9, 32))
said = tick(t(6, 9, 33))
check("Claude down: in time, checked later", len(said) == 1 and "in time" in said[0], said)
tick(t(6, 9, 50))
check("a waiting photo blocks judging", missed(main_id, 6) is None)
n = len(discord.messages)
discord.now = t(6, 10, 10)
PC.retry_pending(t(6, 10, 10), verdict(True), tell_discord=Discord_Inbox.say)
said = discord.bot_said(n)
check("the later answer comes by DM", len(said) == 1 and "approved" in said[0] and "Example" not in said[0], said)
check("and it's done", PC.period_result(PC.find_check(main_id), date(2026, 12, 6), date(2026, 12, 6), DAILY,
                                        PC.submissions())["done"])
bot.check_fn = verdict(True)
said = tick(t(7, 9, 30, 30))
check("the alarm DM", len(said) == 1 and "Good morning" in said[0] and "9:45 AM" in said[0], said)
discord.user_sends(t(7, 9, 31), same)
said = tick(t(7, 9, 32))
check("a photo used before is refused", len(said) == 1 and "already sent" in said[0], said)
discord.user_sends(t(7, 9, 33), b"not a photo")
said = tick(t(7, 9, 34))
check("a file that isn't a photo is refused", len(said) == 1 and "can't be opened" in said[0], said)
discord.down = True
tick(t(8, 9, 45))
check("...judged after 24 hours even if Discord stays down", missed(main_id, 7) is not None)
tick(t(9, 9, 46))
check("so cutting off the bot is no way out", missed(main_id, 8) is not None)
discord.down = False

print("sending it on the computer instead")
status, message = PC.submit_photo(main_id, photo_file(t(10, 9, 0)), t(10, 9, 5), check_fn=verdict(True))
check("a photo from before the alarm refused", status == "error" and "wake-up alarm" in message, message)
status, message = PC.submit_photo(main_id, photo_file(t(10, 9, 32)), t(10, 9, 33), check_fn=verdict(True))
check("one from after it counts", status == PC.APPROVED, message)

print("two questions at once: only a Reply counts (Discord_Inbox)")
discord.user_says(t(11, 8, 55), "yes")
check("no question open: the alarm ignores a yes", tick(t(11, 8, 56)) == [])
AI_Addition.write_addition = lambda text: "Example joke"
discord.now = t(11, 9, 28)
AI_Addition._ask(AI_Addition._load(), "2026-12-11", t(11, 9, 28), "Example report")
joke = AI_Addition._load()["2026-12-11"]
check("the joke's question is asked in the same DM", joke["message_id"] and "Example joke" in discord.bot_said()[-1])
discord.user_says(t(11, 9, 29), "yes")
said = tick(t(11, 9, 29, 30))
check("the only question open: a plain answer is for it", said == ["Got it, added it."]
      and AI_Addition._load()["2026-12-11"]["decision"] == "yes", said)
said = tick(t(11, 9, 30, 10))
check("the alarm DM is a second question", len(said) == 1 and "Good morning" in said[0], said)
wake_up_call = discord.last_bot_message("Good morning")
discord.user_says(t(11, 9, 31), "no")
said = tick(t(11, 9, 31, 30))
check("text goes to the only text question, even with the alarm's photo request open", said == ["OK, not adding it."]
      and AI_Addition._load()["2026-12-11"]["decision"] == "no", said)
got_photo = []
Discord_Inbox.register("test_photo", lambda m, q, now: (got_photo.append(q and q["key"]) or True, "Example got it"))
Discord_Inbox.expect("test_photo", "p", "the photo for a test feature", t(11, 9), t(11, 10), t(11, 9, 32))
discord.user_sends(t(11, 9, 32, 30))
said = tick(t(11, 9, 33))


def alarm_done():
    return PC.period_result(PC.find_check(main_id), date(2026, 12, 11), date(2026, 12, 11), DAILY,
                            PC.submissions())["done"]


check("two photo requests and no Reply: nobody takes it, the bot says to use Reply", len(said) == 2
      and "2 photos" in said[0] and "Reply" in said[0] and not got_photo and not alarm_done(), said)
check("...and lists them, without the check's name", "this morning's alarm" in said[0] and "test feature" in said[0]
      and "Example" not in said[0], said)
check("...and the request that had no message yet gets one to Reply to", "test feature" in said[1]
      and "Reply to this" in said[1], said)
check("said once", tick(t(11, 9, 33, 10)) == [])
discord.user_sends(t(11, 9, 33, 20), answers=discord.last_bot_message("Reply to this"))
said = tick(t(11, 9, 33, 25))
check("a photo as a Reply to it goes to that feature", said == ["Example got it"] and got_photo == ["p"]
      and not alarm_done(), said)
discord.user_sends(t(11, 9, 33, 30), answers=wake_up_call)
said = tick(t(11, 9, 34))
check("a photo as a Reply to the alarm DM counts", len(said) == 1 and "Approved" in said[0] and alarm_done(), said)
Discord_Inbox.close("test_photo", "p", t(11, 9, 34))
discord.user_sends(t(11, 9, 34, 30))
said = tick(t(11, 9, 35))
check("no photo request open: a photo isn't taken, and the bot says so", len(said) == 1
      and "not waiting for a photo" in said[0] and got_photo == ["p"], said)
discord.user_says(t(11, 9, 35), "no")
said = tick(t(11, 9, 35, 30))
check("the joke is still the only text question", said == ["OK, not adding it."]
      and AI_Addition._load()["2026-12-11"]["decision"] == "no", said)
answer = discord.last_bot_message("OK, not adding it.")
discord.user_says(t(11, 9, 36), "yes", answers=answer)
said = tick(t(11, 9, 36, 30))
check("a Reply to the bot's answer counts for its question", said == ["Got it, added it."], said)
discord.user_says(t(11, 9, 37), "7:30 am", answers=joke["message_id"])
said = tick(t(11, 9, 37, 30))
check("a time as a Reply to the joke goes to the joke, not the alarm", said == ["I only understand yes or no. "
      "Without a yes, it isn't added."] and not Alarm_Times.load().answered(date(2026, 12, 12)), said)
text, record = AI_Addition.take_approved("2026-12-11")
check("the report takes the last answer", text and "Example joke" in text and record["decision"] == "yes")
discord.user_says(t(11, 9, 40), "no", answers=joke["message_id"])
said = tick(t(11, 9, 40, 30))
check("a Reply after the report: too late", len(said) == 1 and "Too late" in said[0], said)
discord.user_says(t(11, 11, 1), "no")  # (take_approved closes it at the real clock's now; it's over at 11 anyway)
check("not a Reply, nothing open: nobody answers", tick(t(11, 11, 1, 30)) == [])
fwd = {"id": Discord_Notifier.snowflake_at(t(11, 9, 42)), "author": {"id": "1"}, "content": "",
       "message_reference": {"type": 1, "message_id": joke["message_id"]}}
check("a forwarded message isn't a Reply", Discord_Notifier._message(fwd, "1")["answers"] == "")
fwd["message_reference"] = {"message_id": joke["message_id"]}
check("a Reply is", Discord_Notifier._message(fwd, "1")["answers"] == joke["message_id"])

print("a question too long for one message")
real_post = discord.post_to_user
discord.post_to_user = lambda channel, text, reply_to=None: (real_post(channel, text + " (1/2)", reply_to)
                                                             + real_post(channel, text + " (2/2)"))
got = []
Discord_Inbox.register("test", lambda m, q, now: (got.append(q and q["key"]) or True, None))
discord.now = t(11, 12)
last = Discord_Inbox.ask("test", "k", "a test question", "Example question", t(11, 13), t(11, 12))
discord.post_to_user = real_post
check("asking gives back the last piece's id", last == discord.last_bot_message("(2/2)"))
discord.user_says(t(11, 12, 1), "an answer", answers=discord.last_bot_message("(1/2)"))
discord.now = t(11, 12, 2)
Discord_Inbox.read(t(11, 12, 2))
check("a Reply to any of its pieces answers it", got == ["k"], got)
Discord_Inbox.close("test", "k", t(11, 12, 2))

print("home screen")
items = [i["text"] for i in Home_Checklist.build(t(11, 12), {}) if i["kind"] == Home_Checklist.PHOTO_CHECK]
check("the linked check says it's the alarm's", any("Example place" in i and "alarm" in i for i in items), items)

print("linking another check")
Alarm.move_to(other, t(12, 5))
alarm = Alarm_Times.load()
check("today's alarm is still the first one's", alarm.check_on(date(2026, 12, 12)) == main_id)
check("tomorrow's is the other's", alarm.check_on(date(2026, 12, 13)) == other)
check("the first can't be deleted today", not PC.can_delete(PC.find_check(main_id), t(12, 6))[0])
check("it can tomorrow", PC.can_delete(PC.find_check(main_id), t(13, 6))[0])
c = PC.find_check(main_id)
check("it's due at midnight again", PC.deadline(c, date(2026, 12, 13), date(2026, 12, 13)) == datetime(2026, 12, 14))
PC.edit_check(main_id, due_time="16:00", now=t(13, 12))
c = PC.find_check(main_id)
check("it can get its old due time back", PC.deadline(c, date(2026, 12, 14), date(2026, 12, 14)) == t(14, 16))

print("the other machine")
with open(os.path.join(SYNC, "pc", Alarm_Times.Sync.ALARM), encoding="utf-8") as f:
    own = json.load(f)
check("no names in the alarm file", "Example" not in json.dumps(own))
os.makedirs(os.path.join(SYNC, "laptop"))
with open(os.path.join(SYNC, "laptop", Alarm_Times.Sync.ALARM), "w", encoding="utf-8") as f:
    json.dump({"events": [{"id": "discord-x", "type": "time", "at": "2026-12-14T21:00:00", "device": "laptop",
                           "value": "08:15", "for_day": "2026-12-15"}, {"broken": 1}]}, f)
check("a time the laptop took counts here", Alarm_Times.load().window_on(date(2026, 12, 15), other)[0] == t(15, 8, 15))
mid = discord.user_says(t(14, 20), "5:00 am")
discord.now = t(14, 20, 1)
discord.post_to_user("123", "Already set (the laptop said)", reply_to=mid)
said = tick(t(14, 22))
check("a message the other machine answered isn't answered again", not any("already set" in x for x in said), said)
check("the laptop's time is reminded", len(said) == 1 and "8:15 AM" in said[0], said)

print("late wake-ups and the report's wake-up")
check("a wake-up minutes late is still the one set", Wake.woke_for(t(15, 8, 12), t(15, 8, 15, 24)))
check("...and one a little early", Wake.woke_for(t(15, 8, 12), t(15, 8, 10, 30)))
check("one much later or earlier isn't", not Wake.woke_for(t(15, 8, 12), t(15, 8, 40))
      and not Wake.woke_for(t(15, 8, 12), t(15, 8, 5)) and not Wake.woke_for(None, t(15, 8, 12)))
tick(t(15, 1))
check("the PC wakes 3 minutes before the laptop's 8:15", wake.armed == t(15, 8, 12), wake.armed)
slept = wake.slept
bot.on_resume(t(15, 8, 15, 24))  # the firmware woke it 3m24s late, as on the real PC on 12/15
check("a late wake-up is still held", wake.held)
tick(t(15, 8, 15, 30))
tick(t(15, 8, 33))
check("let go after the photo's time", not wake.held)
check("...and put back to sleep, late wake-up or not", bot.back_to_sleep(t(15, 8, 33, 5)) and wake.slept == slept + 1)
bot.on_resume(t(15, 8, 47, 3))  # the friend report's scheduled task woke it
wake.other = {"friend report"}
tick(t(15, 8, 50))
check("woken for the report: not asleep while the report holds it", not bot.back_to_sleep(t(15, 8, 50, 5)))
wake.other = set()
tick(t(15, 9, 1))
check("asleep again once the report let go", bot.back_to_sleep(t(15, 9, 1, 5)) and wake.slept == slept + 2)
print("input right after a wake-up isn't a person (12/17)")
bot.on_resume(t(16, 8, 47))
wake.other = {"friend report"}
idle[0] = 50  # input at 8:47:10, 10 seconds after the wake-up
tick(t(16, 8, 48))
check("input in the first 30 seconds: still put back to sleep once the report lets go",
      not bot.back_to_sleep(t(16, 8, 48)))
wake.other = set()
idle[0] = 14 * 60 - 10
tick(t(16, 9, 1))
check("...and it is", bot.back_to_sleep(t(16, 9, 1)) and wake.slept == slept + 3)
slept += 1
bot.on_resume(t(15, 9, 20))
idle[0] = 30
tick(t(15, 9, 40))
check("woken for the report, then used: stays awake", not bot.back_to_sleep(t(15, 9, 40, 5))
      and wake.slept == slept + 2)
idle[0] = 5  # touched again 5 minutes after the first touch: someone is really using it
tick(t(15, 9, 45))
check("...used again minutes later: left to Windows", not bot.back_to_sleep(t(15, 9, 45, 5))
      and bot._woke_at is None)
idle[0] = 20 * 60
check("...even once it's idle", not bot.back_to_sleep(t(15, 10, 10)) and wake.slept == slept + 2)
idle[0] = 99999
bot.on_resume(t(15, 13))  # woken by something else (a person, Windows)
tick(t(15, 13, 20))
check("a wake-up that isn't ours is left to Windows", not bot.back_to_sleep(t(15, 13, 20, 5))
      and wake.slept == slept + 2)

print("turning it off")
Alarm.turn_off(datetime(2027, 1, 1, 20))
Alarm.judge(datetime(2027, 1, 1, 20, 1))
off = [v for k, v in violations().items() if k.startswith(Alarm.OFF_KEY)]
check("a violation", len(off) == 1 and "wake-up alarm" in off[0]["text"])
check("in the report's alarm section", off[0]["section"] == Violations.ALARM)
alarm_misses = [v for k, v in violations().items() if k.startswith("photo-check-") and "alarm" in v["text"]]
check("missed mornings are in the alarm section too", alarm_misses and
      all(v["section"] == Violations.ALARM for v in alarm_misses), [v["section"] for v in alarm_misses])
report = Violations.build_report(alarm_misses[:1], datetime(2027, 1, 2, 9))
check("the report puts them under the alarm heading", "Wake-up alarm (" in report and "Photo checks (" not in report, report)
check("its text survives the recheck", PC.recheck(off[0], datetime(2027, 1, 2, 9)) == off[0]["text"])
alarm = Alarm_Times.load()
check("no alarm from the next day on", alarm.window_on(date(2027, 1, 2)) is None
      and alarm.window_on(date(2027, 1, 1)) is not None)
check("and no wake-ups", bot.next_wake(alarm, datetime(2027, 1, 1, 21)) is None)

print("closing Discord's app (no real process is touched)")


class FakeTaskkill:
    def __init__(self, open_, works=True, error=None):
        self.open, self.works, self.error, self.ran = open_, works, error, []

    def run(self, args, **kwargs):
        self.ran.append(args)
        if self.error:
            raise self.error
        self.open = self.open and not self.works


def closing(fake):
    Discord_App.subprocess = fake
    Discord_App.running_process_names = lambda: {"Discord.exe", "example.exe"} if fake.open else {"example.exe"}
    return Discord_App.close()


Discord_App.GONE_WITHIN_SECONDS = 0
fake = FakeTaskkill(False)
check("not open: nothing is run", closing(fake) is False and fake.ran == [])
fake = FakeTaskkill(True)
check("open: closed, only Discord", closing(fake) is True and fake.ran == [["taskkill", "/F", "/IM", "discord.exe"]], fake.ran)
check("won't close: no error", closing(FakeTaskkill(True, works=False)) is False)
check("taskkill fails: no error", closing(FakeTaskkill(True, error=OSError("x"))) is False)

print("Discord's ids and timestamps, the real timer")
check("an id made for a time gives that time back",
      Discord_Notifier.snowflake_time(Discord_Notifier.snowflake_at(t(5, 7, 3, 2))) == t(5, 7, 3, 2))
raw = {"id": Discord_Notifier.snowflake_at(t(5, 7)), "author": {"id": "1"}, "content": "", "edited_timestamp": None,
       "attachments": [{"id": "9", "url": "https://cdn.discordapp.com/x", "filename": "a.jpg"}]}
m = Discord_Notifier._message(raw, "1")
check("a message with a photo is read", m["mine"] and m["sent_at"] == t(5, 7) and m["attachments"][0]["id"] == "9", m)
check("photos only come from Discord's servers", Discord_Notifier.download_attachment("https://example.com/x")[0] is None)
check("Windows accepts a wake timer", Wake.wake_at(datetime.now() + timedelta(hours=3)) and not Wake.wake_at(None))

print()
print(f"{sum(results)} of {len(results)} passed")
sys.exit(0 if all(results) else 1)
