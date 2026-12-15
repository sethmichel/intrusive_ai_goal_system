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

    def user_says(self, at, text, edited=None):
        return self._add(at, True, text, edited=edited)

    def user_sends(self, at, data=None):
        self._n = getattr(self, "_n", 0) + 1
        url = f"https://cdn.discordapp.com/{self._n}.jpg"
        self.files[url] = jpeg() if data is None else data
        return self._add(at, True, "", [{"id": str(self._n), "url": url, "name": "IMG.jpg"}])

    def open_user_dm(self):
        return (None, "offline") if self.down else ("123", "")

    def dm_messages(self, channel, after):
        if self.down:
            return None, "offline"
        return [m for m in sorted(self.messages, key=lambda m: int(m["id"])) if int(m["id"]) > int(after)
                and m["sent_at"] <= self.now], ""

    def reply_in_channel(self, channel, text, reply_to=None):
        if self.down:
            return False
        self._add(self.now, False, text, answers=reply_to or "")
        return True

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


def make_bot():
    return Alarm.AlarmBot(discord, wake, lambda: idle[0], verdict(True), wakes=True)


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
with open(os.path.join(SCRATCH, "secrets", "activity_tracker_discord_info_SECRETS.txt"), "w") as f:
    f.write("bot_token=x\nuser_snowflake_id=1\n")
check("a weekly check refused", "every day" in refused(lambda: Alarm.turn_on(weekly, "7:00 am", t(1, 20))))
check("a bad time refused", refused(lambda: Alarm.turn_on(main_id, "11:00 am", t(1, 20))))
check("no alarm time while it's off", "off" in refused(lambda: Alarm.set_alarm_time("7:00 am", t(1, 20))))
Alarm.turn_on(main_id, "7:00 am", t(1, 20))
c = PC.find_check(main_id)
check("its due time is wiped", c["due_time"] is None)
check("...but today still has it", PC.deadline(c, date(2026, 12, 1), date(2026, 12, 1)) == t(1, 16))
check("tomorrow's deadline is 10 minutes after the alarm", PC.deadline(c, date(2026, 12, 2), date(2026, 12, 2)) == t(2, 7, 10))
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
check("not put to sleep during the alarm", not bot.back_to_sleep(t(2, 7, 1)))

print("the photo")
discord.user_sends(t(2, 6, 58))
said = tick(t(2, 6, 58, 30))
check("too early: told so", len(said) == 1 and "Too early" in said[0], said)
said = tick(t(2, 7, 0, 10))
check("at the alarm: a DM asking for the photo", len(said) == 1 and "Good morning" in said[0] and "7:10 AM" in said[0]
      and "Example" not in said[0], said)
check("only once", tick(t(2, 7, 1)) == [])
bot.check_fn = verdict(False)
discord.user_sends(t(2, 7, 2))
said = tick(t(2, 7, 2, 30))
check("rejected: says why and until when", len(said) == 1 and "too dark" in said[0] and "7:10 AM" in said[0], said)
check("the name isn't in the DM", "Example" not in said[0])
bot.check_fn = verdict(True)
same = jpeg()
discord.user_sends(t(2, 7, 5), same)
said = tick(t(2, 7, 5, 30))
check("another one approved", len(said) == 1 and "Approved" in said[0], said)
check("Claude's answer isn't repeated", tick(t(2, 7, 6)) == [])
st = PC.status(PC.find_check(main_id), t(2, 7, 20))
check("after it, the next period is tomorrow's", st["first"] == date(2026, 12, 3))
tick(t(2, 7, 11))
check("held until 2 minutes after", wake.held)
tick(t(2, 7, 12))
check("then let go", not wake.held)
wake.other = {"friend report"}
check("no sleep while something else needs the PC", not bot.back_to_sleep(t(2, 7, 12, 5)))
wake.other = set()
check("then put back to sleep", bot.back_to_sleep(t(2, 7, 12, 6)) and wake.slept == 1)
check("the next wake-up is 7 PM", wake.armed == t(2, 19), wake.armed)
check("only once", not bot.back_to_sleep(t(2, 7, 13)))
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
idle[0] = 3
check("someone at the keyboard: no sleep", not bot.back_to_sleep(t(3, 6, 43)))
idle[0] = 99999
check("...not later either", not bot.back_to_sleep(t(3, 6, 50)))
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
tick(t(4, 6, 41))
discord.user_sends(t(4, 6, 41))
said = tick(t(4, 6, 41, 30))
check("too late: told so", len(said) == 1 and "Too late" in said[0], said)
tick(t(4, 6, 46))
v = missed(main_id, 4)
check("a violation, in beta too", v is not None)
check("in that morning's report", v and v["due_at"] == "2026-12-04T09:00:00", v)
check("its text says alarm, not the name", v and "alarm" in v["text"] and "#1" in v["text"] and "Example" not in v["text"], v)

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
PC.retry_pending(t(6, 10, 10), verdict(True), tell_discord=bot.tell)
said = discord.bot_said(n)
check("the later answer comes by DM", len(said) == 1 and "approved" in said[0] and "Example" not in said[0], said)
check("and it's done", PC.period_result(PC.find_check(main_id), date(2026, 12, 6), date(2026, 12, 6), DAILY,
                                        PC.submissions())["done"])
bot.check_fn = verdict(True)
said = tick(t(7, 9, 30, 30))
check("the alarm DM", len(said) == 1 and "Good morning" in said[0] and "9:40 AM" in said[0], said)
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

print("the joke's yes / no in the same DMs")
replies = [("1", "7:30 am"), ("2", "yes")]
answers = []
Discord_Notifier.user_replies = lambda channel, after: replies
Discord_Notifier.reply_in_channel = lambda channel, text, reply_to=None: answers.append(text) or True
entry = {"channel_id": "1", "message_id": "0", "decision": None}
AI_Addition._read_replies({}, entry)
check("an alarm time isn't answered as a yes/no", entry["decision"] == "yes" and len(answers) == 1, answers)
discord.user_says(t(11, 8, 55), "yes")
check("and the alarm ignores a yes", tick(t(11, 8, 56)) == [])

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
discord.reply_in_channel("123", "Already set (the laptop said)", reply_to=mid)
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
tick(t(15, 8, 28))
check("let go after the photo's time", not wake.held)
check("...and put back to sleep, late wake-up or not", bot.back_to_sleep(t(15, 8, 28, 5)) and wake.slept == slept + 1)
bot.on_resume(t(15, 8, 47, 3))  # the friend report's scheduled task woke it
wake.other = {"friend report"}
tick(t(15, 8, 50))
check("woken for the report: not asleep while the report holds it", not bot.back_to_sleep(t(15, 8, 50, 5)))
wake.other = set()
tick(t(15, 9, 1))
check("asleep again once the report let go", bot.back_to_sleep(t(15, 9, 1, 5)) and wake.slept == slept + 2)
bot.on_resume(t(15, 9, 20))
idle[0] = 30
tick(t(15, 9, 40))
check("woken for the report, then used: stays awake", not bot.back_to_sleep(t(15, 9, 40, 5))
      and wake.slept == slept + 2)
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
check("its text survives the recheck", PC.recheck(off[0], datetime(2027, 1, 2, 9)) == off[0]["text"])
alarm = Alarm_Times.load()
check("no alarm from the next day on", alarm.window_on(date(2027, 1, 2)) is None
      and alarm.window_on(date(2027, 1, 1)) is not None)
check("and no wake-ups", bot.next_wake(alarm, datetime(2027, 1, 1, 21)) is None)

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
