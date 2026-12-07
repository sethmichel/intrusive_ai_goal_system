"""
v1.7 weekly rules: calendar weeks (Sunday to Saturday) for the 5-hour day and library visits, and the free
pass's 2-week cooldown.

    python Tests/test_weeks.py

Runs in scratch data/ and secrets folders with sync off; nothing touches the real data, Discord, Claude or
Pushover (the scratch secrets have no keys, so pushes are silently off).
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "weeks")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
os.environ["ACTIVITY_TRACKER_DATA_DIR"] = os.path.join(SCRATCH, "data")
os.environ["ACTIVITY_TRACKER_SECRETS_DIR"] = os.path.join(SCRATCH, "secrets")
os.makedirs(os.environ["ACTIVITY_TRACKER_DATA_DIR"])
os.makedirs(os.environ["ACTIVITY_TRACKER_SECRETS_DIR"])
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from datetime import date, datetime, timedelta  # noqa: E402

import Library  # noqa: E402
import Sync  # noqa: E402
import Violations  # noqa: E402
import Work_Goals  # noqa: E402
from Json_Files import write_json  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


def keys(prefix):
    return sorted(v["key"] for v in Violations.merged_state().get("violations", []) if v["key"].startswith(prefix))


assert not Sync.enabled()
print("weeks start on Sunday")
check("Sun 12/6 starts its own week", Work_Goals.week_start(date(2026, 12, 6)) == date(2026, 12, 6))
check("Sat 12/12 is in the week of Sun 12/6", Work_Goals.week_start(date(2026, 12, 12)) == date(2026, 12, 6))
check("Sat 12/5 is in the week of Sun 11/29", Work_Goals.week_start(date(2026, 12, 5)) == date(2026, 11, 29))
check("Mon 12/7 is in the week of Sun 12/6", Work_Goals.week_start(date(2026, 12, 7)) == date(2026, 12, 6))

# tracking started Fri 12/4 (as on the real machine): the week of 11/29 isn't judged, the week of 12/6 is
write_json(Violations.PATH, {"tracking_start": "2026-12-04", "violations": []})
worked = {date(2026, 12, 4): 4 * 3600, date(2026, 12, 8): 4.5 * 3600}

print("5-hour day: one violation per finished week, never per day")
for day in range(5, 13):  # every day of the week, just after midnight + the judge delay
    Work_Goals.judge(datetime(2026, 12, day, 0, 10), worked=worked)
check("nothing while the week of Sun 12/6 is still going", keys("five-hour-week-") == [], keys("five-hour-week-"))
check("the week of Sun 11/29 (started before tracking) isn't judged", "five-hour-week-2026-11-29" not in
      keys("five-hour-week-"))
Work_Goals.judge(datetime(2026, 12, 13, 0, 2), worked=worked)
check("not judged before the midnight delay is over", keys("five-hour-week-") == [])
for _ in range(3):
    Work_Goals.judge(datetime(2026, 12, 13, 0, 10), worked=worked)
    Work_Goals.judge(datetime(2026, 12, 14, 0, 10), worked=worked)
check("after Sat 12/12: exactly one violation for that week", keys("five-hour-week-") == ["five-hour-week-2026-12-06"],
      keys("five-hour-week-"))
check("no v1.6 rolling-window keys", keys("long-day-") == [] and keys("library-week-") == [])
v = next(v for v in Violations.merged_state()["violations"] if v["key"] == "five-hour-week-2026-12-06")
check("it goes in the 9 AM report on Sunday 12/13", v["due_at"] == "2026-12-13T09:00:00", v["due_at"])
print("    text:", v["text"])
worked_late = {**worked, date(2026, 12, 10): 5 * 3600}
check("recheck: a 5-hour day that arrived late (other machine) withdraws it",
      Work_Goals._long_week_violation(date(2026, 12, 6), worked_late, date(2026, 12, 4)) is None)
check("recheck leaves a v1.6 key's text as it was",
      Work_Goals.recheck({"key": "long-day-2026-12-05", "text": "old"}, datetime(2026, 12, 13, 9)) == "old")
status = Work_Goals.long_day_week_status(date(2026, 12, 9), worked, date(2026, 12, 4))
check("GUI status mid-week", status == {"first": date(2026, 12, 6), "last": date(2026, 12, 12), "long_day": None,
                                         "judged": True}, status)
status = Work_Goals.long_day_week_status(date(2026, 12, 10), worked_late, date(2026, 12, 4))
check("GUI status after a 5-hour day", status["long_day"] == date(2026, 12, 10), status)
# the 5-hour day counts what was worked, whatever the goal was: a 3h30m goal with 5h04m worked is the week's long day
Work_Goals.set_goal(date(2026, 12, 15), 3.5, datetime(2026, 12, 14, 20, 0))
worked_over = {date(2026, 12, 15): 5 * 3600 + 4 * 60}
check("a 3h30m goal with 5h04m worked counts as the 5-hour day",
      Work_Goals._long_week_violation(date(2026, 12, 13), worked_over, date(2026, 12, 4)) is None
      and Work_Goals.long_day_week_status(date(2026, 12, 16), worked_over, date(2026, 12, 4))["long_day"]
      == date(2026, 12, 15))

print("library visits: one violation per finished week")
approved_day = date(2026, 12, 16)  # Wed of the week of 12/13; the week of 12/6 has none
write_json(Library.LOG_PATH, {"submissions": [
    {"id": "a", "day": approved_day.isoformat(), "submitted_at": "2026-12-16T11:00:00", "status": "approved"}]})
for day in range(6, 21):
    Library.judge(datetime(2026, 12, day, 0, 10))
check("week of 12/6 without a visit: one violation; week of 12/13 with one: none",
      keys("library-visits-week-") == ["library-visits-week-2026-12-06"], keys("library-visits-week-"))
v = next(v for v in Violations.merged_state()["violations"] if v["key"] == "library-visits-week-2026-12-06")
print("    text:", v["text"])
check("visits_this_week", Library.visits_this_week(date(2026, 12, 18)) ==
      (1, date(2026, 12, 13), date(2026, 12, 19)))

print("free pass: 2-week cooldown, counted in weeks")
Work_Goals.use_free_pass(datetime(2026, 12, 9, 10))  # Wednesday
available, next_day, last = Work_Goals.free_pass_status(date(2026, 12, 9))
check("used Wed 12/9: available again Sun 12/20", next_day == date(2026, 12, 20) and not available,
      (available, next_day))
check("not available Sat 12/19", Work_Goals.free_pass_status(date(2026, 12, 19))[0] is False)
check("available Sun 12/20", Work_Goals.free_pass_status(date(2026, 12, 20))[0] is True)
try:
    Work_Goals.use_free_pass(datetime(2026, 12, 19, 10))
    refused = False
except ValueError as e:
    refused = True
    print("    refusal:", e)
check("using it Sat 12/19 is refused", refused)
write_json(Work_Goals.PASSES_PATH, {"used": [{"day": "2026-12-09", "used_at": "x"},
                                             {"day": "2026-12-19", "used_at": "x"},
                                             {"day": "2026-12-20", "used_at": "x"}]})
check("merge: a pass inside the cooldown is ignored, the next allowed one counts",
      Work_Goals.free_pass_days() == {date(2026, 12, 9), date(2026, 12, 20)}, Work_Goals.free_pass_days())

print("monitoring 'This week' starts on Sunday")
from Summary_Reader import get_range_options  # noqa: E402
check("this week = Sun..today", get_range_options(date(2026, 12, 9))[0][1] == date(2026, 12, 6))

print()
print(f"{sum(results)} of {len(results)} passed")
sys.exit(0 if all(results) else 1)
