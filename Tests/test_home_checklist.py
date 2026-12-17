"""
v1.8 home screen checklist (monitoring_system/Home_Checklist.py): this week's and next week's to-dos and what's done,
from the same rule checks as the friend's report: work goals (met / missed / no goal / free pass / today's progress /
the days to come), the 5-hour day, photo checks (done, missed, the current period, the periods to come, a monthly
one due later) and long-term goal 1's subgoal.

    python Tests/test_home_checklist.py

Scratch data/secrets folders with sync off; Claude is faked (nothing is sent anywhere).
"""
import os
import random
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "home_checklist")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
os.environ["ACTIVITY_TRACKER_DATA_DIR"] = os.path.join(SCRATCH, "data")
os.environ["ACTIVITY_TRACKER_SECRETS_DIR"] = os.path.join(SCRATCH, "secrets")
for d in ("data", "secrets", "photos"):
    os.makedirs(os.path.join(SCRATCH, d))
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from datetime import date, datetime, timedelta  # noqa: E402

from PIL import Image  # noqa: E402

import Claude_Vision  # noqa: E402
import Home_Checklist as H  # noqa: E402
import Long_Term_Goals  # noqa: E402
import Photo_Checks as PC  # noqa: E402
import Violations  # noqa: E402
import Work_Goals  # noqa: E402
from Json_Files import write_json  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


_n = [0]


def photo(taken):
    _n[0] += 1
    path = os.path.join(SCRATCH, "photos", f"p{_n[0]}.jpg")
    image = Image.new("RGB", (64, 48), tuple(random.randrange(256) for _ in range(3)))
    image.putpixel((_n[0] % 64, 0), (_n[0] % 256, 0, 0))
    exif = Image.Exif()
    exif[306] = taken.strftime("%Y:%m:%d %H:%M:%S")
    image.save(path, format="JPEG", exif=exif)
    return path


def passes(path, name, prompt):
    return Claude_Vision.Verdict(True, "looks right", {"passed": True, "confidence": 90, "reason": "looks right"})


def find(items, state, kind, *words):
    return [i for i in items if i["state"] == state and i["kind"] == kind and all(w in i["text"] for w in words)]


PROMPT = "Pass the photo only when it clearly shows an example place, inside or outside. " * 6

write_json(Violations.PATH, {"tracking_start": "2026-12-01", "violations": []})
thu = datetime(2026, 12, 10, 12, 0)  # Thursday; this week is Sun 12/6 - Sat 12/12, next week 12/13 - 12/19

print("the two weeks")
check("window = this Sunday to next Saturday", H.window(thu.date()) == (date(2026, 12, 6), date(2026, 12, 19)))
check("groups", (H.group_of(date(2026, 12, 12), thu.date()), H.group_of(date(2026, 12, 13), thu.date()),
                 H.group_of(date(2026, 12, 20), thu.date())) == (H.THIS_WEEK, H.NEXT_WEEK, H.LATER))

print("work goals")
for day, hours in ((date(2026, 12, 6), 3), (date(2026, 12, 7), 3), (date(2026, 12, 10), 4)):
    Work_Goals.set_goal(day, hours, datetime.combine(day, datetime.min.time()) + timedelta(hours=8))
Work_Goals.use_free_pass(datetime(2026, 12, 9, 10, 0))
Work_Goals.set_goal(date(2026, 12, 11), 3.5, thu)
worked = {date(2026, 12, 6): 3.5 * 3600, date(2026, 12, 7): 3600, date(2026, 12, 10): 3600}
items = H.build(thu, worked)
met = find(items, H.DONE, H.WORK_GOAL, "Work goals met")
check("met days and the free pass in one done line", len(met) == 1 and "Sun 12/6" in met[0]["text"] and
      "Wed 12/9 (free pass)" in met[0]["text"], met)
check("a missed goal", len(find(items, H.MISSED, H.WORK_GOAL, "missed Mon 12/7", "1h 00m of 3h 00m")) == 1)
check("a day without a goal", len(find(items, H.MISSED, H.WORK_GOAL, "No work goal was set for Tue 12/8")) == 1)
today = find(items, H.TODO, H.WORK_GOAL, "Today's work goal", "3h 00m to go")
check("today's progress, due tonight, a day or less left = soon",
      len(today) == 1 and today[0]["due"] == datetime(2026, 12, 11) and today[0]["urgency"] == H.SOON, today)
rest = find(items, H.UPCOMING, H.WORK_GOAL)
check("the days to come: one line per week, tomorrow's goal in it",
      len(rest) == 2 and "Fri 12/11 - Sat 12/12" in rest[0]["text"] and "3h 30m" in rest[0]["text"] and
      rest[1]["group"] == H.NEXT_WEEK, [r["text"] for r in rest])
worked_met = {**worked, date(2026, 12, 10): 4.2 * 3600}
check("today's goal met -> done", len(find(H.build(thu, worked_met), H.DONE, H.WORK_GOAL, "is met")) == 1)
no_goal = H._work_goal_items(datetime(2026, 12, 10, 11, 0), {}, date(2026, 12, 1), {}, set())
check("no goal today before 3 PM: a to-do due at 3 PM",
      any(i["state"] == H.TODO and i["due"] == datetime(2026, 12, 10, 15) for i in no_goal))
no_goal = H._work_goal_items(datetime(2026, 12, 10, 16, 0), {}, date(2026, 12, 1), {}, set())
check("...after 3 PM: missed", any(i["state"] == H.MISSED and "today" in i["text"] for i in no_goal))

print("the 5-hour day")
long_day = find(items, H.TODO, H.LONG_DAY)
check("none yet: a to-do due Saturday night, with the best day so far",
      len(long_day) == 1 and long_day[0]["due"] == datetime(2026, 12, 13) and "3h 30m on Sun 12/6" in
      long_day[0]["text"], long_day)
check("next week's is upcoming", len(find(items, H.UPCOMING, H.LONG_DAY, "Sun 12/13 - Sat 12/19")) == 1)
worked_long = {**worked, date(2026, 12, 8): 5.1 * 3600}
check("a 5-hour day -> done", len(find(H.build(thu, worked_long), H.DONE, H.LONG_DAY, "Tue 12/8")) == 1)
sat = datetime(2026, 12, 12, 20, 0)
check("Saturday evening without one: late",
      find(H.build(sat, worked), H.TODO, H.LONG_DAY)[0]["urgency"] == H.LATE)

print("photo checks")
mon = datetime(2026, 12, 7, 9, 0)
DAILY = {"unit": "day", "every": 1, "times": 1}
daily = PC.create_check("Example daily", DAILY, False, PROMPT, photo(mon - timedelta(days=1)),
                        photo(mon - timedelta(days=1)), mon)
weekly = PC.create_check("Example weekly", {"unit": "week", "every": 1, "times": 2}, False, PROMPT,
                         photo(mon - timedelta(days=1)), photo(mon - timedelta(days=1)), mon)
monthly = PC.create_check("Example monthly", {"unit": "month", "every": 1, "times": 1}, False, PROMPT,
                          photo(mon - timedelta(days=1)), photo(mon - timedelta(days=1)), mon)
for day in (7, 8):
    at = datetime(2026, 12, day, 10, 0)
    status_, message = PC.submit_photo(daily, photo(at), at + timedelta(minutes=5), check_fn=passes)
    check(f"daily photo {day} approved", status_ == PC.APPROVED, message)
at = datetime(2026, 12, 8, 11, 0)
check("weekly photo approved", PC.submit_photo(weekly, photo(at), at, check_fn=passes)[0] == PC.APPROVED)
items = H.build(thu, worked)
check("daily: past days done in one line",
      len(find(items, H.DONE, H.PHOTO_CHECK, "#1", "Mon 12/7, Tue 12/8")) == 1)
check("daily: a missed day", len(find(items, H.MISSED, H.PHOTO_CHECK, "#1", "missed Wed 12/9")) == 1)
check("daily: today's photo is a to-do",
      len(find(items, H.TODO, H.PHOTO_CHECK, "#1", "1 more photo")) == 1)
up = find(items, H.UPCOMING, H.PHOTO_CHECK, "#1")
check("daily: the days to come, one line per week",
      len(up) == 2 and "Fri 12/11 - Sat 12/12" in up[0]["text"] and up[1]["group"] == H.NEXT_WEEK,
      [u["text"] for u in up])
check("weekly: 1 more this week", len(find(items, H.TODO, H.PHOTO_CHECK, "#2", "1 more photo")) == 1)
check("weekly: next week's period", len(find(items, H.UPCOMING, H.PHOTO_CHECK, "#2", "2 photos (different days)",
                                             "Sun 12/13 - Sat 12/19")) == 1)
month = find(items, H.TODO, H.PHOTO_CHECK, "#3")
check("monthly: due after the two weeks -> later", len(month) == 1 and month[0]["group"] == H.LATER, month)
at = datetime(2026, 12, 10, 11, 0)
PC.submit_photo(daily, photo(at), at, check_fn=passes)
check("today's photo sent -> done", len(find(H.build(thu, worked), H.DONE, H.PHOTO_CHECK, "#1", "Thu 12/10")) == 1)

print("long-term goal 1")
check("no goal yet: nothing", not [i for i in items if i["kind"] == H.SUBGOAL])
Long_Term_Goals.create_goal("Example goal", datetime(2026, 12, 8, 9, 0))
items = H.build(thu, worked)
nxt = find(items, H.TODO, H.SUBGOAL, "Set the next subgoal")
check("no subgoal: set the next one", len(nxt) == 1, [i["text"] for i in items if i["kind"] == H.SUBGOAL])
Long_Term_Goals.set_subgoal("Example subgoal", date(2026, 12, 12), thu)
items = H.build(thu, worked)
sub = find(items, H.TODO, H.SUBGOAL, "Example subgoal", "due Sat 12/12")
check("the current subgoal, due this week", len(sub) == 1 and sub[0]["group"] == H.THIS_WEEK, sub)
late = find(H.build(datetime(2026, 12, 14, 9, 0), worked), H.TODO, H.SUBGOAL, "2 days overdue")
check("overdue: late, in this week's list", len(late) == 1 and late[0]["urgency"] == H.LATE, late)

print("sorted")
order = [H.GROUPS.index(i["group"]) for i in items]
check("groups in order", order == sorted(order))

print()
print(f"{sum(results)} of {len(results)} passed")
