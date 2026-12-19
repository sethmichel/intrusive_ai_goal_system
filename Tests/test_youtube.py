"""
v1.8 YouTube before the freedom cutoff (monitoring_system/YouTube.py): what counts (YouTube, not YouTube Music, not
the allow list's videos and playlists), counting only the browser in front outside work mode before 2 PM, the
2-minute warning, blocking once the 30 minutes are used up (and the server passing the blocked page's text on),
nothing after 2 PM, and both machines' time added up.

    python Tests/test_youtube.py

Scratch data/ and secrets folders, sync off, a fake UI and a fake work mode: nothing real is touched.
"""
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "youtube")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
os.environ["ACTIVITY_TRACKER_DATA_DIR"] = os.path.join(SCRATCH, "data")
os.environ["ACTIVITY_TRACKER_SECRETS_DIR"] = os.path.join(SCRATCH, "secrets")
os.makedirs(os.environ["ACTIVITY_TRACKER_DATA_DIR"])
os.makedirs(os.environ["ACTIVITY_TRACKER_SECRETS_DIR"])
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from datetime import datetime, timedelta  # noqa: E402

import Server  # noqa: E402
import YouTube  # noqa: E402
from Config import FREE_TIME_FROM_HOUR, WORK_ALLOW_LIST_PATH, YOUTUBE_MORNING_MINUTES  # noqa: E402
from Tracker import ForegroundInfo  # noqa: E402

results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


class FakeUI:
    def __init__(self):
        self.messages = []

    def call(self, method, *args):
        method(*args)

    def show_message(self, title, text):
        self.messages.append((title, text))


class FakeWork:
    active = False

    def is_active(self):
        return self.active


BROWSER = ForegroundInfo(1, 100, "chrome.exe", r"C:\Program Files\Google\Chrome\Application\chrome.exe", "")
EDITOR = ForegroundInfo(2, 101, "code.exe", r"C:\Program Files\Editor\code.exe", "")
VIDEO = "https://www.youtube.com/watch?v=exampleVid01"
ALLOWED_VIDEO = "https://www.youtube.com/watch?v=allowedVid01&t=22s"
FROM_PLAYLIST = "https://www.youtube.com/watch?v=otherVid0001&list=PLexampleList&index=6"

with open(WORK_ALLOW_LIST_PATH, "w", encoding="utf-8") as f:
    json.dump({"YouTube Videos": {"allowedVid01": "focus"}, "YouTube Playlists": {"PLexampleList": "music"}}, f)

print("what counts")
check("a video counts", YouTube.counts(VIDEO))
check("the home page and youtu.be count", YouTube.counts("https://www.youtube.com/") and
      YouTube.counts("https://youtu.be/exampleVid01") and YouTube.counts("https://m.youtube.com/results?q=x"))
check("YouTube Music doesn't", not YouTube.counts("https://music.youtube.com/watch?v=exampleVid01"))
check("an allowed video doesn't", not YouTube.counts(ALLOWED_VIDEO))
check("a video from an allowed playlist doesn't", not YouTube.counts(FROM_PLAYLIST))
check("other sites don't", not YouTube.counts("https://example.com/youtube.com") and not YouTube.counts(""))
check("the cutoff is the freedom cutoff", YouTube.cutoff(datetime(2026, 12, 7).date()).hour == FREE_TIME_FROM_HOUR)


def watch(guard, info, url, start, minutes, step=3):
    now = start
    while now < start + timedelta(minutes=minutes):
        guard.police(info, url, now)
        now += timedelta(seconds=step)
    guard.police(EDITOR, "", now)  # it leaves the front: the stretch is written
    return now


ui, work = FakeUI(), FakeWork()
guard = YouTube.YouTubeGuard(ui, work)
mon = datetime(2026, 12, 7, 9, 0)

print("counting")
watch(guard, BROWSER, VIDEO, mon, 5)
check("5 minutes in front: counted", abs(YouTube.seconds_today(mon) - 300) <= 3, YouTube.seconds_today(mon))
watch(guard, BROWSER, ALLOWED_VIDEO, mon + timedelta(minutes=10), 5)
check("an allowed video: not counted", abs(YouTube.seconds_today(mon) - 300) <= 3)
watch(guard, EDITOR, VIDEO, mon + timedelta(minutes=20), 5)
check("another app in front: not counted", abs(YouTube.seconds_today(mon) - 300) <= 3)
work.active = True
watch(guard, BROWSER, VIDEO, mon + timedelta(minutes=30), 5)
work.active = False
check("during work mode: not counted", abs(YouTube.seconds_today(mon) - 300) <= 3)
check("no popup yet", ui.messages == [], ui.messages)
check("not blocked yet", guard.url_block_reason(VIDEO, "nav", mon + timedelta(minutes=40)) is None)

print("the warning and the block")
start = mon + timedelta(hours=1)
watch(guard, BROWSER, VIDEO, start, YOUTUBE_MORNING_MINUTES - 6.5)
check("the 2-minute warning came", any("2 minutes of YouTube left" in t for _, t in ui.messages), ui.messages)
watch(guard, BROWSER, VIDEO, start + timedelta(minutes=YOUTUBE_MORNING_MINUTES - 6), 2)
check("used up: a popup says so", any(title == "YouTube is used up" for title, _ in ui.messages), ui.messages)
check("each popup once", len(ui.messages) == 2, ui.messages)
later = start + timedelta(minutes=YOUTUBE_MORNING_MINUTES + 5)
reason = guard.url_block_reason(VIDEO, "heartbeat", later)
check("YouTube blocked (heartbeats too)", reason is not None and reason[0] == YouTube.BLOCK_REASON, reason)
check("the blocked page's text names the cutoff", reason is not None and "2:00 PM" in reason[1], reason)
check("allowed videos still work", guard.url_block_reason(ALLOWED_VIDEO, "nav", later) is None)
check("YouTube Music still works",
      guard.url_block_reason("https://music.youtube.com/watch?v=x", "nav", later) is None)
work.active = True
check("work mode's rules decide during work mode", guard.url_block_reason(VIDEO, "nav", later) is None)
work.active = False
check("after 2 PM: not blocked", guard.url_block_reason(VIDEO, "nav", datetime(2026, 12, 7, 14, 0)) is None)
check("the next morning: not blocked", guard.url_block_reason(VIDEO, "nav", datetime(2026, 12, 8, 9, 0)) is None)

print("the cutoff")
tue = datetime(2026, 12, 8, 13, 58)
watch(guard, BROWSER, VIDEO, tue, 5)
used = YouTube.seconds_today(tue)
check("watching across 2 PM: only the time before it counts", 110 <= used <= 125, used)
before = YouTube.seconds_today(tue)
watch(guard, BROWSER, VIDEO, datetime(2026, 12, 8, 15, 0), 5)
check("after 2 PM: nothing counts", YouTube.seconds_today(tue) == before)
sat = datetime(2026, 12, 12, 9, 0)
watch(guard, BROWSER, VIDEO, sat, YOUTUBE_MORNING_MINUTES + 5)
check("Saturday (free from 5 AM): nothing counts, never blocked", YouTube.seconds_today(sat) == 0
      and guard.url_block_reason(VIDEO, "nav", sat + timedelta(hours=1)) is None, YouTube.seconds_today(sat))
check("...but limited before 5 AM", YouTube.limited(sat.replace(hour=4)))

print("the other machine's time counts")
other = os.path.join(SCRATCH, "data", "youtube", "other.csv")
YouTube.Sync.all_paths = lambda name, local: [("pc", local), ("laptop", other)]
os.makedirs(os.path.dirname(other), exist_ok=True)
with open(other, "w", encoding="utf-8") as f:
    f.write(f"date,start,end,seconds,session\n2026-12-09,2026-12-09T08:00:00,2026-12-09T08:{YOUTUBE_MORNING_MINUTES - 1:02d}:00,{(YOUTUBE_MORNING_MINUTES - 1) * 60},youtube\n")
wed = datetime(2026, 12, 9, 9, 0)
check("all but a minute on the laptop", abs(YouTube.seconds_today(wed) - (YOUTUBE_MORNING_MINUTES - 1) * 60) < 1, YouTube.seconds_today(wed))
watch(guard, BROWSER, VIDEO, wed, 1.5)
check("then a minute here: used up", guard.url_block_reason(VIDEO, "nav", wed + timedelta(minutes=2)) is not None)

print("the server passes the text on")
Server.set_url_policy(lambda url, kind: ("youtube", "Example title", "Example detail") if "youtube" in url else None)
check("tuple answer", Server._block_reason(VIDEO, "nav") == ("youtube", "Example title", "Example detail"))
Server.set_url_policy(lambda url, kind: "work_mode")
check("plain answer (work mode)", Server._block_reason("https://example.com/", "nav") == ("work_mode", "", ""))
Server.set_url_policy(lambda url, kind: None)
check("allowed", Server._block_reason("https://example.com/", "nav") is None)
check(f"limit is {YOUTUBE_MORNING_MINUTES} minutes", YouTube.LIMIT_SECONDS == YOUTUBE_MORNING_MINUTES * 60)

print()
print(f"{sum(results)} of {len(results)} passed")
