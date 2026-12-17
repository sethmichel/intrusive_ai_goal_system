"""
v1.8 photo checks (monitoring_system/Photo_Checks.py): schedules and periods, making / editing / deleting checks,
sending photos (JPEG only, EXIF date in the current period, after the check was made, one per day, never twice),
pending photos retried, judging missed periods (not in beta), the costly changes (schedule, prompt, delete,
re-adding a deleted name), the recheck before the report, and two machines (the other machine's events and photos
count; the latest change wins).

    python Tests/test_photo_checks.py

Scratch data/secrets/sync folders; Claude is faked (nothing is sent anywhere). The test photos are made here
with Pillow and given EXIF dates.
"""
import os
import random
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "photo_checks")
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

import Claude_Vision  # noqa: E402
import Json_Files  # noqa: E402
import Photo_Checks as PC  # noqa: E402
import Violations  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


_n = [0]


def photo(taken=None, ext=".jpg", fmt="JPEG"):
    """A small, unique photo with `taken` as its EXIF date (None: no date)."""
    _n[0] += 1
    path = os.path.join(SCRATCH, "photos", f"p{_n[0]}{ext}")
    image = Image.new("RGB", (64, 48), tuple(random.randrange(256) for _ in range(3)))
    image.putpixel((_n[0] % 64, 0), (_n[0] % 256, 0, 0))
    kwargs = {}
    if taken is not None:
        exif = Image.Exif()
        exif[306] = taken.strftime("%Y:%m:%d %H:%M:%S")
        kwargs["exif"] = exif
    image.save(path, format=fmt, **kwargs)
    return path


def passes(path, name, prompt):
    return Claude_Vision.Verdict(True, "looks right", {"passed": True, "confidence": 90, "reason": "looks right"})


def fails(path, name, prompt):
    return Claude_Vision.Verdict(False, "nope", {"passed": False, "confidence": 80, "reason": "nope"})


def offline(path, name, prompt):
    raise Claude_Vision.VisionError("Couldn't reach Claude (offline?).", temporary=True)


def keys(prefix=PC.KEY_PREFIX):
    return sorted(v["key"] for v in Violations.merged_state().get("violations", []) if v["key"].startswith(prefix))


PROMPT = "Pass the photo only when it clearly shows an example place, inside or outside. " * 6  # > 350 chars
WEEKLY = {"unit": "week", "every": 1, "times": 1}

print("schedules and periods")
try:
    PC.make_schedule("week", 1, 8)
    check("8 photos a week refused", False)
except ValueError:
    check("8 photos a week refused", True)
check("7 a week = every day", PC.make_schedule("week", 1, 7)["every_day"])
for bad in (("day", 15, 1), ("week", 9, 1), ("month", 3, 1), ("month", 1, 29), ("year", 1, 1)):
    try:
        PC.make_schedule(*bad)
        check(f"refused {bad}", False)
    except ValueError:
        check(f"refused {bad}", True)
check("month: 'every day' allowed", PC.make_schedule("month", 1, 0, every_day=True)["every_day"])
check("describe", PC.describe_schedule(PC.make_schedule("week", 2, 3)) == "Every 2 weeks, 3 times (different days)",
      PC.describe_schedule(PC.make_schedule("week", 2, 3)))
wk = PC.make_schedule("week", 1, 1)
check("week period = Sun-Sat", PC.period_containing(date(2026, 12, 10), wk, date(2026, 12, 10)) ==
      (date(2026, 12, 6), date(2026, 12, 12)))
d3 = PC.make_schedule("day", 3, 1)
check("every 3 days from the start day", PC.period_containing(date(2026, 12, 10), d3, date(2026, 12, 14)) ==
      (date(2026, 12, 13), date(2026, 12, 15)))
m2 = PC.make_schedule("month", 2, 1)
check("every 2 months from the start month", PC.period_containing(date(2026, 12, 10), m2, date(2027, 2, 3)) ==
      (date(2027, 2, 1), date(2027, 3, 31)))
check("add_months clamps", PC.add_months(date(2027, 1, 31), 1) == date(2027, 2, 28))
check("period label: a whole month", PC.period_label(date(2026, 12, 1), date(2026, 12, 31)) == "December 2026")

print("making a check")
thu = datetime(2026, 12, 10, 10, 0)  # Thursday
good, bad = photo(thu - timedelta(days=1)), photo(thu - timedelta(days=1))
try:
    PC.check_sample(photo(thu, ".png", "PNG"))
    check("a PNG example photo is refused", False)
except Exception as e:
    check("a PNG example photo is refused", "JPEG" in str(e), e)
try:
    PC.create_check("Short prompt", WEEKLY, False, "too short", good, bad, thu)
    check("a short prompt is refused", False)
except ValueError:
    check("a short prompt is refused", True)
weekly_id = PC.create_check("Example place", {"unit": "week", "every": 1, "times": 2}, False, PROMPT, good, bad, thu)
c = PC.find_check(weekly_id)
check("number 1, label #1", c["number"] == 1 and c["label"] == "#1", c)
check("example photos copied and renamed", sorted(os.listdir(PC.SAMPLES_DIR)) ==
      ["check1_bad_sample_20261210_100000.jpg", "check1_good_sample_20261210_100000.jpg"], os.listdir(PC.SAMPLES_DIR))
check("a duplicate name (other spacing / case) is refused",
      PC.name_status("example_PLACE")[0] is not None)
st = PC.status(c, thu)
check("first week Thu-Sat: 2 photos needed (3 days left)", st["required"] == 2 and st["first"] == date(2026, 12, 6),
      st)

print("sending photos")
check("PNG refused", PC.submit_photo(weekly_id, photo(thu, ".png", "PNG"), thu, passes)[0] == "error")
check("no EXIF date refused", PC.submit_photo(weekly_id, photo(None), thu, passes)[0] == "error")
check("taken before the check was made refused",
      PC.submit_photo(weekly_id, photo(thu - timedelta(hours=1)), thu + timedelta(hours=1), passes)[0] == "error")
check("an example photo can't be sent", PC.submit_photo(weekly_id, good, thu + timedelta(hours=1), passes)[0]
      == "error")
p1 = photo(thu + timedelta(hours=1))
status, message = PC.submit_photo(weekly_id, p1, thu + timedelta(hours=2), passes)
check("approved", status == PC.APPROVED, message)
check("the same file again refused", PC.submit_photo(weekly_id, p1, thu + timedelta(hours=3), passes)[0] == "error")
check("a second photo taken the same day refused",
      PC.submit_photo(weekly_id, photo(thu + timedelta(hours=2)), thu + timedelta(hours=3), passes)[0] == "error")
status, _ = PC.submit_photo(weekly_id, photo(thu + timedelta(days=1)), thu + timedelta(days=1, hours=1), fails)
check("Claude says no -> rejected", status == PC.REJECTED)
fri = thu + timedelta(days=1, hours=2)
status, message = PC.submit_photo(weekly_id, photo(fri - timedelta(minutes=30)), fri, offline)
check("offline -> pending, copy kept locally", status == PC.PENDING and len(os.listdir(PC.PENDING_DIR)) == 1, message)
check("pending counts as sent (nothing more needed)", PC.status(PC.find_check(weekly_id), fri)["needed"] == 0)
answers = PC.retry_pending(fri + timedelta(hours=1), passes)
check("pending retried and approved, copy deleted",
      answers and answers[0][0] == PC.APPROVED and os.listdir(PC.PENDING_DIR) == [], answers)
check("week done", PC.status(PC.find_check(weekly_id), fri)["done"])
check("a third photo refused (done)",
      PC.submit_photo(weekly_id, photo(fri + timedelta(hours=20)), fri + timedelta(hours=21), passes)[0] == "error")
nxt = datetime(2026, 12, 14, 9)
late = photo(datetime(2026, 12, 12, 20))
check("last week's photo sent this week refused (late)", PC.submit_photo(weekly_id, late, nxt, passes)[0] == "error")

print("judging")
daily_id = PC.create_check("Daily thing", {"unit": "day", "every": 1, "times": 1}, True, PROMPT,
                           photo(thu - timedelta(days=2)), photo(thu - timedelta(days=2)), thu)
misses = PC.judge(datetime(2026, 12, 16, 0, 10))
check("the week of 12/6 was done: no violation; the week of 12/13 isn't over", keys() == [], keys())
check("beta daily check: missed days aren't violations, but are reported back",
      [(m[0]["label"], m[1]) for m in misses][:2] == [("#2", date(2026, 12, 10)), ("#2", date(2026, 12, 11))], misses)
PC.judge(datetime(2026, 12, 20, 0, 10))
check("week of 12/13 with no photos: one violation", keys() == [f"photo-check-{weekly_id}-2026-12-13-2026-12-19"],
      keys())
v = next(v for v in Violations.merged_state()["violations"] if v["key"].startswith("photo-check-"))
print("    text:", v["text"])
check("the report text has the number, not the name", "#1" in v["text"] and "Example" not in v["text"], v["text"])
check("section is photo_check, not excusable by the free pass", v["section"] == Violations.PHOTO_CHECK
      and not v["excusable_by_pass"])
PC.judge(datetime(2026, 12, 25, 12))  # beta ends 12/24 10:00
check("daily check: the first day out of beta (12/24) is judged",
      f"photo-check-{daily_id}-2026-12-24-2026-12-24" in keys() and
      f"photo-check-{daily_id}-2026-12-23-2026-12-23" not in keys(), keys())

print("changes")
try:
    PC.delete_check(weekly_id, datetime(2026, 12, 20))
    check("deleting before a month is refused", False)
except ValueError as e:
    check("deleting before a month is refused", "1/10" in str(e), e)
reported = PC.edit_check(weekly_id, schedule={"unit": "week", "every": 2, "times": 1}, prompt=PROMPT + " More.",
                         now=datetime(2026, 12, 21, 12))
check("out of beta: schedule + prompt change reported", sorted(reported) == ["prompt", "schedule"], reported)
PC.judge(datetime(2026, 12, 21, 12, 5))
check("one violation each", len(keys(f"{PC.KEY_PREFIX}schedule-")) == 1 and len(keys(f"{PC.KEY_PREFIX}prompt-")) == 1,
      keys())
print("    text:", next(v["text"] for v in Violations.merged_state()["violations"]
                        if v["key"].startswith(f"{PC.KEY_PREFIX}schedule-")))
c = PC.find_check(weekly_id)
check("new schedule starts on the change day's week", PC.current_period(c, datetime(2026, 12, 21, 12, 0))[:2] ==
      (date(2026, 12, 20), date(2027, 1, 2)), PC.current_period(c, datetime(2026, 12, 21, 12, 0)))
PC.edit_check(daily_id, prompt=PROMPT + " Beta edit.", now=datetime(2026, 12, 12, 9))  # in beta: free
PC.judge(datetime(2026, 12, 21, 12, 10))
check("a change in beta isn't reported", not any(k.endswith(PC.find_check(daily_id)["edits"][0][0]["id"])
                                                  for k in keys()))
PC.delete_check(daily_id, datetime(2026, 12, 21, 13))
PC.judge(datetime(2026, 12, 21, 13, 5))
check("deleting a check in beta is allowed any time, and reported",
      f"{PC.KEY_PREFIX}deleted-{daily_id}" in keys(), keys())

print("showing the name in the report")


def violation(key_or_prefix):
    return next(v for v in Violations.merged_state()["violations"] if v["key"].startswith(key_or_prefix))


period_key = f"photo-check-{weekly_id}-2026-12-13-2026-12-19"
check("hidden by default", not PC.find_check(weekly_id)["reveal_name"])
before = keys()
PC.set_reveal_name(weekly_id, True, datetime(2026, 12, 21, 14))
check("shown after the toggle", PC.find_check(weekly_id)["reveal_name"])
PC.set_reveal_name(weekly_id, True, datetime(2026, 12, 21, 14, 1))  # already shown: nothing written
check("toggling to the same value writes nothing",
      sum(1 for e in PC._all_events() if "reveal_name" in e and e.get("type") == PC.EDITED) == 1)
PC.judge(datetime(2026, 12, 21, 14, 5))
check("toggling isn't a violation", keys() == before, keys())
text = PC.recheck(violation(period_key), datetime(2026, 12, 21, 15))
check("recheck: the missed period now names the check", '"Example place"' in text and "#1" not in text, text)
text = PC.recheck(violation(f"{PC.KEY_PREFIX}schedule-"), datetime(2026, 12, 21, 15))
check("recheck: the schedule change now names the check", '"Example place"' in text, text)
preview = Violations.preview_report(datetime(2026, 12, 21, 15)) or ""
check("the report preview (for the AI joke) names it too", '"Example place"' in preview, preview)
PC.set_reveal_name(weekly_id, False, datetime(2026, 12, 21, 16))
text = PC.recheck(violation(period_key), datetime(2026, 12, 21, 17))
check("hidden again: back to the number", "#1" in text and "Example" not in text, text)
preview = Violations.preview_report(datetime(2026, 12, 21, 17)) or ""
check("hidden again: the preview has no name", "Example place" not in preview, preview)
shown_id = PC.create_check("Shown thing", {"unit": "day", "every": 1, "times": 1}, True, PROMPT,
                           photo(thu), photo(thu), datetime(2026, 12, 21, 18), reveal_name=True)
check("a check can be made with its name shown", PC.find_check(shown_id)["reveal_name"])
PC.delete_check(shown_id, datetime(2026, 12, 21, 19))
PC.judge(datetime(2026, 12, 21, 19, 5))
check("its delete violation names it", '"Shown thing"' in violation(f"{PC.KEY_PREFIX}deleted-{shown_id}")["text"])

print("two machines")
laptop_events = os.path.join(SYNC, "laptop", "photo_checks_SECRETS.json")
laptop_subs = os.path.join(SYNC, "laptop", "photo_check_submissions_SECRETS.json")
os.makedirs(os.path.dirname(laptop_events), exist_ok=True)
re_id = "ab" * 16
Json_Files.write_json(laptop_events, {"events": [
    {"id": "e1", "check": re_id, "type": "created", "at": "2026-12-22T08:00:00", "device": "laptop",
     "name": "daily-thing", "number": 3, "beta": False, "schedule": {"unit": "day", "every": 1, "times": 1},
     "prompt": PROMPT, "good_sample": {"device": "laptop", "file": "x.jpg", "hash": "h1"},
     "bad_sample": {"device": "laptop", "file": "y.jpg", "hash": "h2"}},
    # the PC changes it at 9:00 (below); the laptop's later change at 10:00 wins
    {"id": "e2", "check": re_id, "type": "edited", "at": "2026-12-22T10:00:00", "device": "laptop",
     "schedule": {"unit": "day", "every": 2, "times": 1}},
]})
check("the laptop's check shows on the PC", PC.find_check(re_id) is not None)
PC.edit_check(re_id, schedule={"unit": "day", "every": 3, "times": 1}, now=datetime(2026, 12, 22, 9))
check("latest change wins (the laptop's, at 10:00)", PC.find_check(re_id)["schedule"]["every"] == 2,
      PC.find_check(re_id)["schedule"])
PC.judge(datetime(2026, 12, 22, 10, 5))
check("re-adding a deleted name is reported", f"{PC.KEY_PREFIX}readded-{re_id}" in keys(), keys())
# a missed period, then the laptop's approved photo for it arrives late: withdrawn before the report
PC.judge(datetime(2026, 12, 24, 0, 10))
key = f"photo-check-{re_id}-2026-12-22-2026-12-23"  # both edits were on its first day: every 2 days from 12/22
check("the PC records the laptop check's missed period", key in keys(), keys())
Json_Files.write_json(laptop_subs, {"submissions": [
    {"id": "s1", "check": re_id, "device": "laptop", "submitted_at": "2026-12-22T18:00:00",
     "taken_at": "2026-12-22T17:30:00", "hash": "h3", "status": "approved", "reason": "ok", "confidence": 90}]})
violation = next(v for v in Violations.merged_state()["violations"] if v["key"] == key)
check("recheck: the laptop's approved photo undoes it", PC.recheck(violation, datetime(2026, 12, 24, 9)) is None)
check("the laptop photo's hash can't be sent on the PC", "h3" in PC.used_hashes())

print("cleanup")
old = os.path.join(PC.SAMPLES_DIR, "check9_good_sample_old.jpg")
shutil.copy2(good, old)
os.utime(old, (0, 0))
PC.cleanup(datetime.now())
check("an unused old example photo is deleted; used ones stay",
      not os.path.exists(old) and any(n.startswith("check1_good") for n in os.listdir(PC.SAMPLES_DIR)),
      os.listdir(PC.SAMPLES_DIR))

print("reminders")
now = datetime(2026, 12, 22, 14)  # check #1's period: Sun 12/20 - Sat 1/2, nothing sent
check("no reminder 11 days early", not any(r[0]["id"] == weekly_id for r in PC.reminders(now)))
r = [x for x in PC.reminders(datetime(2027, 1, 2, 18, 30)) if x[0]["id"] == weekly_id]
check("5.5 hours left -> still the day-before (24-hour) mark", r and r[0][2] == 24, r)
r = [x for x in PC.reminders(datetime(2027, 1, 2, 22, 30)) if x[0]["id"] == weekly_id]
check("1.5 hours left -> the 2-hour mark", r and r[0][2] == 2, r)
print("    line:", PC.describe_need(r[0][0], r[0][1], datetime(2027, 1, 2, 18, 30)))

print("due times")
for typed, want in (("4pm", "16:00"), ("4:30 PM", "16:30"), ("16:30", "16:30"), ("9 am", "09:00"),
                    ("12pm", "12:00"), ("1:30 a.m.", "01:30"), ("", None), ("midnight", None)):
    try:
        got = PC.parse_due_time(typed)
    except ValueError as e:
        got = e
    check(f"due time {typed!r} -> {want}", got == want, got)
for typed in ("12am", "0:00", "25:00", "13pm", "soon"):
    try:
        PC.parse_due_time(typed)
        check(f"due time {typed!r} refused", False)
    except ValueError:
        check(f"due time {typed!r} refused", True)
check("describe 16:30 / none", PC.describe_due_time("16:30") == "4:30 PM" and PC.describe_due_time(None) == "midnight")


def violation(key):
    return next((v for v in Violations.merged_state().get("violations", []) if v["key"] == key), None)


def new_check(name, schedule, made, due, beta=False):
    return PC.create_check(name, schedule, beta, PROMPT, photo(made - timedelta(days=1)),
                           photo(made - timedelta(days=1)), made, due_time=due)


mon = datetime(2027, 1, 4, 10, 0)  # Monday
DAILY = {"unit": "day", "every": 1, "times": 1}
daily_due = new_check("Example daily due", DAILY, mon, "16:00")
c = PC.find_check(daily_due)
st = PC.status(c, datetime(2027, 1, 4, 12, 0))
check("daily due 4 PM: next photo due today 4 PM", st["act_by"] == datetime(2027, 1, 4, 16, 0) and
      st["deadline"] == st["act_by"], st["act_by"])
check("after 4 PM the current period is tomorrow", PC.status(c, datetime(2027, 1, 4, 17, 0))["first"] ==
      date(2027, 1, 5))
status_, message = PC.submit_photo(daily_due, photo(datetime(2027, 1, 4, 16, 30)), datetime(2027, 1, 4, 16, 40),
                                   check_fn=passes)
check("a photo taken after the due time doesn't count for that day", status_ == "error", message)
key = PC.period_key(c, date(2027, 1, 4), date(2027, 1, 4))
PC.judge(datetime(2027, 1, 4, 16, 3))
check("not judged until the judge delay after the due time", violation(key) is None)
PC.judge(datetime(2027, 1, 4, 16, 6))
v = violation(key)
check("missed at 4 PM: judged at 4 PM, not midnight", v is not None and v["occurred_at"] == "2027-01-04T16:00:00", v)
check("a 4 PM miss goes in the next morning's report", v is not None and v["due_at"] == "2027-01-05T09:00:00", v)
status_, _ = PC.submit_photo(daily_due, photo(datetime(2027, 1, 5, 9, 0)), datetime(2027, 1, 5, 9, 10),
                             check_fn=passes)
PC.judge(datetime(2027, 1, 5, 16, 10))
check("a photo before the due time: no violation", status_ == PC.APPROVED and
      violation(PC.period_key(c, date(2027, 1, 5), date(2027, 1, 5))) is None)

morning = new_check("Example morning due", DAILY, mon, "07:00")
c = PC.find_check(morning)
check("made after today's due time: the first period is tomorrow",
      PC.first_period(PC.make_schedule("day", 1, 1), "07:00", mon) == (date(2027, 1, 5), date(2027, 1, 5)) and
      PC.status(c, mon)["first"] == date(2027, 1, 5))
PC.judge(datetime(2027, 1, 5, 7, 6))
check("...and today isn't judged", violation(PC.period_key(c, date(2027, 1, 4), date(2027, 1, 4))) is None)
v = violation(PC.period_key(c, date(2027, 1, 5), date(2027, 1, 5)))
check("a 7 AM miss goes in that same morning's 9 AM report", v is not None and v["due_at"] == "2027-01-05T09:00:00",
      v)

print("due time reminders")
c = PC.find_check(daily_due)


def level(cid, at):
    return next((r[2] for r in PC.reminders(at) if r[0]["id"] == cid), "none")


check("daily, due 4 PM: nothing at 2.5 hours left", level(daily_due, datetime(2027, 1, 6, 13, 30)) == "none")
check("daily, due 4 PM: the 2-hour reminder", level(daily_due, datetime(2027, 1, 6, 14, 30)) == 2)
check("daily: never a day-before reminder", level(daily_due, datetime(2027, 1, 6, 0, 30)) == "none")
late = new_check("Example late night", DAILY, mon, "01:30")
check("daily due 1:30 AM: no 2-hour reminder (it would be the day before)",
      level(late, datetime(2027, 1, 6, 0, 30)) == "none" and level(late, datetime(2027, 1, 5, 23, 45)) == "none")
weekly_due = new_check("Example weekly due", WEEKLY, mon, "16:00")
check("weekly due Sat 4 PM: the day-before reminder on Friday",
      level(weekly_due, datetime(2027, 1, 8, 17, 0)) == 24 and level(weekly_due, datetime(2027, 1, 8, 15, 0)) == "none")
check("weekly due Sat 4 PM: the 2-hour reminder", level(weekly_due, datetime(2027, 1, 9, 14, 30)) == 2)
twice = new_check("Example twice due", {"unit": "week", "every": 1, "times": 2}, mon, "16:00")
st = PC.status(PC.find_check(twice), datetime(2027, 1, 5, 12, 0))
check("2 photos left: the first is due Friday midnight, not at the due time",
      st["act_by"] == datetime(2027, 1, 9, 0, 0) and st["deadline"] == datetime(2027, 1, 9, 16, 0), st["act_by"])

print("changing the due time")
changes = PC.edit_check(daily_due, due_time="20:00", now=datetime(2027, 1, 6, 12, 0))
c = PC.find_check(daily_due)
check("out of beta: changing the due time costs", changes == ["due_time"], changes)
check("the period it's changed in keeps its old due time",
      PC.deadline(c, date(2027, 1, 6), date(2027, 1, 6)) == datetime(2027, 1, 6, 16, 0))
check("the next period has the new one", PC.deadline(c, date(2027, 1, 7), date(2027, 1, 7)) ==
      datetime(2027, 1, 7, 20, 0))
PC.judge(datetime(2027, 1, 6, 16, 6))
found = [v for v in Violations.merged_state()["violations"] if v["key"].startswith(PC.KEY_PREFIX + "due-time-")]
check("a due time change is a violation", len(found) == 1 and "from 4:00 PM to 8:00 PM" in found[0]["text"], found)
changes = PC.edit_check(daily_due, due_time=None, now=datetime(2027, 1, 6, 13, 0))
check("back to midnight is a change too", changes == ["due_time"] and PC.find_check(daily_due)["due_time"] is None)
beta_due = new_check("Example beta due", DAILY, mon, None, beta=True)
check("in beta: a due time change is free", PC.edit_check(beta_due, due_time="18:00", now=mon + timedelta(hours=1))
      == [])
check("old checks without a due time: midnight", PC.find_check(weekly_id)["due_time"] is None)

print("the first 24 hours: anything can be changed for free")
made = datetime(2027, 2, 1, 8, 0)  # Monday
fix_id = new_check("Example wrong schedule", {"unit": "week", "every": 3, "times": 1}, made, "19:00")
check("free to edit until 24 hours after it was made",
      PC.free_edit_until(PC.find_check(fix_id)) == made + timedelta(hours=24) and
      not PC.edit_costs(PC.find_check(fix_id), made + timedelta(hours=23)))
check("...and not after", PC.edit_costs(PC.find_check(fix_id), made + timedelta(hours=24)))
changes = PC.edit_check(fix_id, schedule=DAILY, prompt=PROMPT + " Fixed.", due_time="20:00",
                        now=made + timedelta(hours=2))
check("not in beta, 2 hours in: schedule + prompt + due time changes are free", changes == [], changes)
PC.judge(made + timedelta(hours=2, minutes=5))
edit_id = PC.find_check(fix_id)["edits"][-1][0]["id"]
check("...and not violations", not any(k.endswith(edit_id) for k in keys()), keys())
check("the schedule is the new one", PC.find_check(fix_id)["schedule"]["unit"] == "day")
PC.edit_check(fix_id, name="Example right schedule", now=made + timedelta(hours=3))
c = PC.find_check(fix_id)
check("renamed in its first hours", c["name"] == "Example right schedule", c["name"])
for taken, why in (("example_daily_due", "an existing check's name"), ("Shown thing", "a deleted check's name")):
    try:
        PC.edit_check(fix_id, name=taken, now=made + timedelta(hours=4))
        check(f"renaming to {why} is refused", False)
    except ValueError as e:
        check(f"renaming to {why} is refused", True, e)
check("its old name is free again", PC.name_status("Example wrong schedule")[0] is None)
try:
    PC.edit_check(fix_id, name="Too late", now=made + timedelta(hours=25))
    check("renaming after 24 hours is refused", False)
except ValueError as e:
    check("renaming after 24 hours is refused", "24 hours" in str(e), e)
check("the schedule after 24 hours costs again",
      PC.edit_check(fix_id, schedule=WEEKLY, now=made + timedelta(hours=25)) == ["schedule"])

# beta turned on in the first hours: as if it was made in beta (a miss already recorded is withdrawn)
early = new_check("Example early miss", DAILY, made, "09:00")
PC.judge(made + timedelta(hours=1, minutes=6))
miss_key = PC.period_key(PC.find_check(early), made.date(), made.date())
check("not in beta: the 9 AM miss is recorded", violation(miss_key) is not None, keys())
PC.edit_check(early, beta=True, now=made + timedelta(hours=4))
c = PC.find_check(early)
check("beta turned on: in beta for 14 days from when it was made",
      c["beta"] and c["beta_until"] == made + timedelta(days=PC.PHOTO_CHECK_BETA_DAYS))
check("...and the recorded miss is withdrawn before the report",
      PC.recheck(violation(miss_key), made + timedelta(hours=5)) is None)
# beta turned off: it ends right then
off_id = new_check("Example beta off", DAILY, made, None, beta=True)
PC.edit_check(off_id, beta=False, now=made + timedelta(hours=6))
c = PC.find_check(off_id)
check("beta turned off: it ended when it was turned off",
      not c["beta"] and c["beta_until"] == made + timedelta(hours=6) and not PC.in_beta(c, made + timedelta(hours=7)))
PC.judge(made + timedelta(days=1, minutes=10))
check("...so that day's missed period is a violation",
      violation(PC.period_key(c, made.date(), made.date())) is not None)
try:
    PC.edit_check(off_id, beta=True, now=made + timedelta(hours=30))
    check("turning beta on after 24 hours is refused", False)
except ValueError:
    check("turning beta on after 24 hours is refused", True)
# a late "beta" or "name" event (written by hand, or by an old version) is ignored after the first hours
events = Json_Files.read_json(PC.EVENTS_PATH, {})
events["events"].append({"id": "late1", "check": off_id, "type": "edited", "at": "2027-02-03T08:00:00",
                         "device": "pc", "beta": True, "name": "Example sneaky"})
Json_Files.write_json(PC.EVENTS_PATH, events)
c = PC.find_check(off_id)
check("name / beta in an event after the first hours are ignored", not c["beta"] and c["name"] == "Example beta off",
      (c["beta"], c["name"]))

print("the rules text has no gaps")
text = PC.rules_text()
check("rules text mentions HEIC, beta, deleting, the free pass", all(w in text for w in ("HEIC", "beta", "deleted",
                                                                                         "free pass")))

print()
print(f"{sum(results)} of {len(results)} passed")
sys.exit(0 if all(results) else 1)
