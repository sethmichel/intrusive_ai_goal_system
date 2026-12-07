"""
v1.7 treadmill trial (monitoring_system/Treadmill.py) and the synced settings (Settings.py): the on/off switch
(latest change on either machine wins), the photo date rule (this week only), Claude's minutes reading (faked),
pending photos retried, and the weekly history.

    python Tests/test_treadmill.py

Scratch data/secrets/sync folders; Photos.date_taken and Claude are faked, nothing is sent anywhere.
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "treadmill")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
SYNC = os.path.join(SCRATCH, "sync")
os.environ["ACTIVITY_TRACKER_DATA_DIR"] = os.path.join(SCRATCH, "data")
os.environ["ACTIVITY_TRACKER_SECRETS_DIR"] = os.path.join(SCRATCH, "secrets")
os.environ["ACTIVITY_TRACKER_SYNC_DIR"] = SYNC
os.environ["ACTIVITY_TRACKER_DEVICE"] = "pc"
for d in ("data", "secrets", "sync"):
    os.makedirs(os.path.join(SCRATCH, d))
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from datetime import date, datetime  # noqa: E402

import Claude_Vision  # noqa: E402
import Json_Files  # noqa: E402
import Photos  # noqa: E402
import Settings  # noqa: E402
import Treadmill  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


photo = os.path.join(SCRATCH, "photo.jpg")
with open(photo, "wb") as f:
    f.write(b"not really a jpeg")
taken = {"day": None}
Photos.date_taken = lambda path: taken["day"]


def reads(minutes):
    def check_fn(path):
        ok = minutes >= 15
        return Claude_Vision.Verdict(ok, f"reads {minutes}", {"minutes": minutes, "reason": "x"})
    return check_fn


def offline(path):
    raise Claude_Vision.VisionError("Couldn't reach Claude (offline?).", temporary=True)


wed = datetime(2026, 12, 9, 12, 0)  # a Wednesday; the week is Sun 12/6 - Sat 12/12

print("the switch: off by default, synced, latest change wins")
check("off by default", not Treadmill.enabled())
status, _ = Treadmill.submit_photo(photo, wed, check=reads(20))
check("no photos while it's off", status == "error")
Treadmill.set_enabled(True, datetime(2026, 12, 9, 9, 0))
check("on", Treadmill.enabled())
laptop_settings = os.path.join(SYNC, "laptop", Settings.Sync.SETTINGS)
os.makedirs(os.path.dirname(laptop_settings), exist_ok=True)
Json_Files.write_json(laptop_settings, {Settings.TREADMILL_ENABLED: {"value": False,
                                                                      "updated_at": "2026-12-09T08:00:00"}})
check("an older change on the laptop doesn't win", Treadmill.enabled())
Json_Files.write_json(laptop_settings, {Settings.TREADMILL_ENABLED: {"value": False,
                                                                      "updated_at": "2026-12-09T10:00:00"}})
check("a newer change on the laptop wins", not Treadmill.enabled())
Treadmill.set_enabled(True, datetime(2026, 12, 9, 11, 0))

print("photo dates")
taken["day"] = None
check("no EXIF date refused", Treadmill.submit_photo(photo, wed, check=reads(20))[0] == "error")
taken["day"] = date(2026, 12, 5)
check("last week's photo refused", Treadmill.submit_photo(photo, wed, check=reads(20))[0] == "error")
taken["day"] = date(2026, 12, 10)
check("a future date refused", Treadmill.submit_photo(photo, wed, check=reads(20))[0] == "error")

print("Claude's reading")
taken["day"] = date(2026, 12, 7)  # Monday, earlier this week: fine
status, message = Treadmill.submit_photo(photo, wed, check=reads(9))
check("9 minutes isn't enough", status == Treadmill.REJECTED, message)
week = Treadmill.week_status(date(2026, 12, 6))
check("week not done after a rejected photo", week["approved"] is None and week["count"] == 1, week)
status, _ = Treadmill.submit_photo(photo, wed, check=offline)
check("offline -> pending", status == Treadmill.PENDING)
check("week shows pending", Treadmill.week_status(date(2026, 12, 6))["pending"])
later = datetime(2026, 12, 9, 13, 0)
answers = Treadmill.retry_pending(later, check=reads(31))
check("pending photo retried and approved", answers and answers[0][0] == Treadmill.APPROVED, answers)
week = Treadmill.week_status(date(2026, 12, 6))
check("week done, 31 minutes", week["approved"] and week["approved"]["minutes"] == 31 and not week["pending"], week)
check("photos are copied into the sync folder", len(os.listdir(Treadmill.PHOTOS_DIR)) == 2)

print("history")
h = Treadmill.history(date(2026, 12, 9), weeks=3)
check("3 weeks, newest first", [w["first"] for w in h] == [date(2026, 12, 6), date(2026, 11, 29), date(2026, 11, 22)])
check("older weeks empty", all(w["count"] == 0 for w in h[1:]))

print()
print(f"{sum(results)} of {len(results)} passed")
sys.exit(0 if all(results) else 1)
