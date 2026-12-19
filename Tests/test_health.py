"""
v2.0 sleep and exercise (monitoring_system/Oura_Data.py, Sleep.py, Exercise.py, Gym_Sessions.py): when an import is
due, storing and replacing days, one endpoint or all of Oura failing, the phone push, the list of nights, the sleep
rules (too late, 3 nights without data, when each is reported, syncing late) and the reminder, which workouts count,
and gym sessions (photo rules, fingerprints shared with photo checks).

    python Tests/test_health.py

Scratch data/ and secrets folders, sync off, a fake Oura and a fake Claude: nothing real is touched, nothing goes online.
Everything from Oura is secret: all records here are made up, never copy a real one in.
"""
import os
import shutil
import sys
import tempfile
from datetime import date, datetime, timedelta

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "health")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
os.environ["ACTIVITY_TRACKER_DATA_DIR"] = os.path.join(SCRATCH, "data")
os.environ["ACTIVITY_TRACKER_SECRETS_DIR"] = os.path.join(SCRATCH, "secrets")
os.environ["ACTIVITY_TRACKER_DEVICE"] = "pc"
os.makedirs(os.environ["ACTIVITY_TRACKER_DATA_DIR"])
os.makedirs(os.environ["ACTIVITY_TRACKER_SECRETS_DIR"])
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from PIL import Image  # noqa: E402

import Claude_Vision  # noqa: E402
import Exercise  # noqa: E402
import Gym_Sessions  # noqa: E402
import Oura_Data  # noqa: E402
import Photo_Checks  # noqa: E402
import Sleep  # noqa: E402
import Violations  # noqa: E402
from Config import LOG_PATH, OURA_APP_PATH  # noqa: E402
from Json_Files import read_json, write_json  # noqa: E402
from Oura import OuraError  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


class FakeOura:
    def __init__(self):
        self.data, self.errors, self.asked, self.params = {}, {}, [], None

    def get_all(self, endpoint, params):
        self.asked.append(endpoint)
        self.params = params
        error = self.errors.get(endpoint) or self.errors.get("all")
        if error:
            raise error
        return [dict(r) for r in self.data.get(endpoint, []) if params["start_date"] <= r["day"]]


fake, pushes = FakeOura(), []


def tick(now):
    """How many requests this run made."""
    fake.asked = []
    Oura_Data.tick(now, fake.get_all, pushes.append)
    return len(fake.asked)


def night(day, kind="long_sleep", total=25200, **extra):
    return dict({"id": f"{day}-{kind}-{total}", "day": day, "type": kind, "total_sleep_duration": total,
                 "bedtime_start": f"{day}T00:10:00.000-05:00", "bedtime_end": f"{day}T07:40:00.000-05:00"}, **extra)


def workout(day, source, **extra):
    return dict({"id": f"{day}-{source}", "day": day, "activity": "example_walk", "source": source, "label": None,
                 "intensity": "moderate", "calories": 100.0, "distance": None,
                 "start_datetime": f"{day}T17:00:00.000-05:00", "end_datetime": f"{day}T17:45:00.000-05:00"}, **extra)


ALL = len(Oura_Data.ENDPOINTS)
NOW = datetime(2026, 1, 20, 2, 0)

print("when it imports")
check("never set up: nothing is asked, no push", tick(NOW) == 0 and pushes == [])
write_json(OURA_APP_PATH, {"client_id": "example"})
fake.data = {"sleep": [night("2026-01-17"), night("2026-01-19"), night("2026-01-19", "sleep", 1800),
                       night("2026-01-19", "rest", 900)],
             "daily_sleep": [{"id": "a", "day": "2026-01-19", "score": 80, "contributors": {}}],
             "daily_activity": [{"id": "b", "day": "2026-01-19", "steps": 1, "met": {"items": [1] * 1440}}],
             "daily_spo2": [{"id": "c", "day": "2026-01-19", "spo2_percentage": None}]}
check("the first run imports everything", tick(NOW) == ALL)
check("the end date is a day further", fake.params["end_date"] == "2026-01-21")
check("not again a minute later", tick(NOW + timedelta(minutes=1)) == 0)
check("again after 4 hours", tick(NOW + timedelta(hours=4)) == ALL)
check("not at 8:46, though the last one was at 6:00", tick(datetime(2026, 1, 20, 8, 46)) == 0)
check("at the report's wake-up, 8:47", tick(datetime(2026, 1, 20, 8, 47)) == ALL)
check("once", tick(datetime(2026, 1, 20, 8, 48)) == 0)

print("storing")
check("unused fields are dropped", "met" not in Oura_Data.records("daily_activity")[0])
fake.data["sleep"] = [night("2026-01-17", total=20000), night("2026-01-20")]
Oura_Data.import_now(datetime(2026, 1, 20, 13, 0), fake.get_all)
stored = [(r["day"], r["total_sleep_duration"]) for r in Oura_Data.records("sleep")]
check("the last days are replaced: changed, deleted, new", stored == [("2026-01-17", 20000), ("2026-01-20", 25200)], stored)
fake.data["sleep"] += [night("2026-01-25"), night("2026-02-20")]
Oura_Data.import_now(datetime(2026, 2, 20, 13, 0), fake.get_all)
check("after a month off there's no hole", "2026-01-25" in [r["day"] for r in Oura_Data.records("sleep")])
fake.data["sleep"] = [night("2026-02-20")]
Oura_Data.import_now(datetime(2026, 2, 20, 14, 0), fake.get_all)
check("older days stay", [r["day"] for r in Oura_Data.records("sleep")] == ["2026-01-17", "2026-01-20", "2026-01-25", "2026-02-20"])

print("problems")
T = datetime(2026, 2, 21, 10, 0)
fake.errors = {"workout": OuraError("no workouts", needs_login=True)}
fake.data["sleep"] = [night("2026-02-20"), night("2026-02-21")]
check("one endpoint failing: the rest is stored", tick(T) == ALL and Oura_Data.records("sleep")[-1]["day"] == "2026-02-21")
check("a login problem is pushed at once", len(pushes) == 1 and "--login" in pushes[0], pushes)
check("the GUI gets the problem", Oura_Data.status()["problem"] == "no workouts")
check("not retried after 10 minutes", tick(T + timedelta(minutes=10)) == 0)
check("retried after 30, without a second push that day", tick(T + timedelta(minutes=31)) == ALL and len(pushes) == 1)
tick(T + timedelta(days=1))
check("pushed again the next day", len(pushes) == 2)
fake.errors, pushes[:] = {}, []
T += timedelta(days=2)
tick(T)
check("working again", Oura_Data.status()["problem"] is None and pushes == [])
fake.errors = {"all": OuraError("offline", offline=True)}
before = read_json(Oura_Data.PATH, {})
check("offline: only one request", tick(T + timedelta(hours=5)) == 1)
check("... nothing stored is lost, no push yet", read_json(Oura_Data.PATH, {}) == before and pushes == [])
check("... tried again after 5 minutes", tick(T + timedelta(hours=5, minutes=5)) == 1)
tick(T + timedelta(hours=11, minutes=1))
check("failing for 6 hours: a push, no login text", len(pushes) == 1 and "--login" not in pushes[0], pushes)
fake.errors = {}

print("nights")
os.remove(Oura_Data.PATH)
fake.data["sleep"] = [night("2026-01-17"), night("2026-01-19"), night("2026-01-19", total=12000),
                      night("2026-01-19", "sleep", 1800), night("2026-01-19", "rest", 900)]
Oura_Data.import_now(NOW, fake.get_all)
nights = Sleep.nights(date(2026, 1, 20))
check("every day from the first one, newest first", [n["day"].day for n in nights] == [20, 19, 18, 17])
check("today isn't here yet, the 18th has no data", [n["missing"] for n in nights] ==
      [Sleep.NOT_YET, None, Sleep.NO_DATA, None], [n["missing"] for n in nights])
check("the longest long sleep, and only the confirmed nap", nights[1]["sleep"]["total_sleep_duration"] == 25200 and
      len(nights[1]["naps"]) == 1)
check("score in, blood oxygen missing is fine", nights[1]["score"]["score"] == 80 and nights[1]["spo2"] is None)
check("times as the clock showed them", Oura_Data.moment("2026-01-19T00:10:00.000-05:00") == datetime(2026, 1, 19, 0, 10)
      and Oura_Data.moment("2026-01-19T00:10:00Z") == datetime(2026, 1, 19, 0, 10) and Oura_Data.moment(None) is None)

print("sleep rules")
recorded, notes = [], []
Violations.notify_long = lambda text, priority=0: notes.append(text)
Sleep.notify = notes.append


def start_over(*days, now):
    """Only these nights, imported at `now`, and the rules began long before."""
    for path in (Oura_Data.PATH, Violations.PATH, Sleep.STATE_PATH):
        if os.path.exists(path):
            os.remove(path)
    sync_ring(*days, now=now)


def sync_ring(*days, now):
    fake.data = {"sleep": list(days)}
    Oura_Data.import_now(now, fake.get_all)


def bed(day, start, **extra):
    return night(day, bedtime_start=f"{start}.000-05:00", **extra)


def found():
    return [(v["key"], v["due"]) for v in Violations.waiting()]


D = datetime(2026, 3, 10, 8, 48)
late = bed("2026-03-10", "2026-03-10T00:16:00")
start_over(late, now=D)
Sleep.judge(D)
check("the first run only starts the rules: last night isn't judged", found() == [])
Sleep.Settings.set_value(Sleep.RULES_FROM, "2026-03-01")
Sleep.judge(D)
Sleep.judge(D)
check("in bed at 12:16: in this morning's 9 AM report, once", found() ==
      [("sleep-late-2026-03-10", datetime(2026, 3, 10, 9, 0))], found())
text = Violations.waiting()[0]["text"]
check("the text has no time from the data", "12:15 AM" in text and "12:16" not in text, text)
with open(Violations.PATH, encoding="utf-8") as f, open(LOG_PATH, encoding="utf-8") as log_file:
    saved, logged = f.read(), log_file.read()
check("the real bedtime isn't saved with it, the log has no text", "T00:16" not in saved and "(secret)" in logged and
      "went to bed" not in logged)
Violations.Discord_Notifier.load_section_message = lambda key: f"<{key}>"
check("under your own words for bedtimes", "<oura_bedtime_message>" in Violations.build_report(Violations.waiting(), D))
sync_ring(bed("2026-03-10", "2026-03-09T23:00:00"), now=D)
check("edited in Oura's app afterwards: it stays", Violations._recheck(Violations.waiting()[0], D) == text)
start_over(late, now=D.replace(hour=13))
Sleep.judge(D.replace(hour=13))
check("synced after 9: tomorrow's report", found()[0][1] == datetime(2026, 3, 11, 9, 0), found())
start_over(bed("2026-03-10", "2026-03-10T00:15:40"), bed("2026-03-09", "2026-03-08T22:00:00"), now=D)
Sleep.judge(D)
check("12:15 itself and 10 PM are fine", found() == [])
start_over(bed("2026-03-10", "2026-03-09T23:00:00", total=12000), bed("2026-03-10", "2026-03-10T04:00:00"), now=D)
Sleep.judge(D)
check("woke up in the night: the first bedtime counts", found() == [])
start_over(late, now=D)
Sleep.judge(D + timedelta(days=1))
check("nothing imported today: nothing judged", found() == [])

start_over(night("2026-03-06"), now=D - timedelta(days=1))
Sleep.judge(D - timedelta(days=1))
check("2 nights missing + last night: not yet", found() == [], found())
sync_ring(night("2026-03-06"), now=D)
Sleep.judge(D)
check("3 nights missing + last night: in TOMORROW's report", found() ==
      [("sleep-missing-2026-03-07", datetime(2026, 3, 11, 9, 0))], found())
v = Violations.waiting()[0]
check("under your own words for missing data",
      "<oura_sleep_data_missing_message>" in Violations.build_report([v], D))
check("still missing the next morning: sent", Violations._recheck(v, D + timedelta(days=1)) == v["text"])
for days, expected in ((1, 1), (2, 1), (3, 2)):
    later = D + timedelta(days=days)
    sync_ring(night("2026-03-06"), now=later)
    Sleep.judge(later)
    check(f"{days} more night(s) missing: {expected} violation(s) in all", len(found()) == expected, found())
sync_ring(night("2026-03-06"), night("2026-03-08"), now=D)
check("one of them synced in time: taken out", Violations._recheck(v, D) is None)
start_over(night("2026-03-06"), night("2026-03-08", "sleep", 3000), now=D)
Sleep.judge(D)
check("a short sleep is data too", found() == [], found())

said = []
say = lambda text: said.append(text) or "1"
start_over(night("2026-03-08"), now=D.replace(minute=30))
Sleep.remind(D, say)
check("no reminder before the morning's import", said == [])
sync_ring(night("2026-03-08"), now=D)
Sleep.remind(D, say)
Sleep.remind(D + timedelta(minutes=5), say)
check("last night missing: one reminder, 2 nights in a row", len(said) == 1 and "2 nights in a row now" in said[0], said)
start_over(night("2026-03-08"), now=D)
notes.clear()
Sleep.remind(D, lambda text: None)
check("Discord down: the phone gets it", len(notes) == 1)
start_over(night("2026-03-10"), now=D)
Sleep.remind(D, said.append)
check("last night is there: no reminder", len(said) == 1)

print("workouts")
fake.data["workout"] = [workout("2026-01-17", "manual"), workout("2026-01-18", "confirmed"),
                        workout("2026-01-19", "something_new"), workout("2026-01-16", "autodetected", end_datetime=None),
                        workout("2026-01-15", "confirmed", end_datetime="2026-01-15T17:19:00.000-05:00")]
Oura_Data.import_now(NOW, fake.get_all)
listed = Exercise.workouts()
check("newest first, one without an end left out", [w["start"].day for w in listed] == [19, 18, 17, 15])
check("typed in, an unknown source or 19 minutes doesn't count", [w["counts"] for w in listed] == [False, True, False, False])
check("minutes", [w["minutes"] for w in listed] == [45, 45, 45, 19])

print("gym sessions")


def photo(name, taken, color):
    path, exif = os.path.join(SCRATCH, name), Image.Exif()
    if taken:
        exif.get_ifd(0x8769)[36867] = exif[306] = taken.strftime("%Y:%m:%d %H:%M:%S")
    Image.new("RGB", (40, 40), color).save(path, exif=exif)
    return path


asked = []


def claude(passed):
    def ask(path, name, prompt):
        asked.append(prompt)
        return Claude_Vision.Verdict(passed, "example reason", {"confidence": 90})
    return ask


def down(path, name, prompt):
    raise Claude_Vision.VisionError("down", temporary=True)


gym = photo("gym.jpg", NOW - timedelta(hours=8), "red")
check("minutes out of range", Exercise.submit_gym_photo(gym, 19, NOW, claude(True))[0] == "error")
check("no date in the photo", Exercise.submit_gym_photo(photo("nodate.jpg", None, "blue"), 60, NOW, claude(True))[0] == "error")
check("Claude down: nothing recorded", Exercise.submit_gym_photo(gym, 60, NOW, down)[0] == "error" and Gym_Sessions.sessions() == [])
check("then approved", Exercise.submit_gym_photo(gym, 60, NOW, claude(True))[0] == Photo_Checks.APPROVED)
check("Claude got the gym prompt", asked == [Exercise.GYM_PROMPT])
check("the same photo again is refused", Exercise.submit_gym_photo(gym, 60, NOW, claude(True))[0] == "error" and len(asked) == 1)
check("a photo check can't use it either", Gym_Sessions.sessions()[0]["hash"] in Photo_Checks.used_hashes())
bad = photo("bad.jpg", NOW - timedelta(hours=7), "green")
check("not accepted", Exercise.submit_gym_photo(bad, 30, NOW, claude(False))[0] == Photo_Checks.REJECTED)
check("... and can't be tried again", Exercise.submit_gym_photo(bad, 30, NOW, claude(True))[0] == "error")
in_list = [(w["minutes"], w["counts"]) for w in Exercise.workouts() if w["activity"] == "gym"]
check("both listed at the photo's time, one counts", in_list == [(30, False), (60, True)], in_list)

print()
print(f"{sum(results)} of {len(results)} passed")
sys.exit(0 if all(results) else 1)
