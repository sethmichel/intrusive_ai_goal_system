"""
v1.7 pomodoro timer (monitoring_system/Pomodoro.py): countdown, pause/resume, work mode pausing it (with the idle
time put back), resuming with work mode, pausing when work mode ends, surviving a restart, ringing.

    python Tests/test_pomodoro.py

Scratch data folder, a fake UI and a silent jingle.
"""
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "pomodoro")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
os.environ["ACTIVITY_TRACKER_DATA_DIR"] = os.path.join(SCRATCH, "data")
os.environ["ACTIVITY_TRACKER_SECRETS_DIR"] = os.path.join(SCRATCH, "secrets")
os.makedirs(os.environ["ACTIVITY_TRACKER_DATA_DIR"])
os.makedirs(os.environ["ACTIVITY_TRACKER_SECRETS_DIR"])
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from datetime import datetime, timedelta  # noqa: E402

import Pomodoro  # noqa: E402

results = []
rang = []
Pomodoro.play_jingle = lambda: rang.append(True)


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


t0 = datetime(2026, 12, 7, 10, 0)
ui = FakeUI()
p = Pomodoro.Pomodoro(ui)
check("starts empty", p.status(t0) == {"active": False})
p.start(50 * 60, t0)
check("counts down", p.status(t0 + timedelta(minutes=10))["remaining"] == 40 * 60)

print("work mode pauses it, putting the uncounted idle time back")
p.on_work_mode("paused", t0 + timedelta(minutes=20), idle_since=t0 + timedelta(minutes=17))
s = p.status(t0 + timedelta(minutes=40))
check("paused, with 3 idle minutes put back (30 + 3 = 33 left)", not s["running"] and s["remaining"] == 33 * 60, s)
check("paused by work mode", s["paused_by"] == "work mode", s)
p.on_work_mode("resumed", t0 + timedelta(minutes=45))
check("resumes with work mode", p.status(t0 + timedelta(minutes=46))["remaining"] == 32 * 60)

print("a pause by you isn't resumed by work mode")
p.pause(t0 + timedelta(minutes=47))
p.on_work_mode("resumed", t0 + timedelta(minutes=48))
check("still paused", not p.status(t0 + timedelta(minutes=50))["running"])
p.resume(t0 + timedelta(minutes=50))

print("survives a restart (keeps running by the clock)")
p2 = Pomodoro.Pomodoro(ui, t0 + timedelta(minutes=55))
check("same timer after a restart", p2.status(t0 + timedelta(minutes=55))["remaining"] == 26 * 60,
      p2.status(t0 + timedelta(minutes=55)))

print("work mode ending pauses it, and resuming work mode later doesn't restart it")
p2.on_work_mode("ended", t0 + timedelta(minutes=60), idle_since=t0 + timedelta(minutes=58))
s = p2.status(t0 + timedelta(minutes=61))
check("paused, 2 idle minutes put back (21 + 2 = 23 left)", not s["running"] and s["remaining"] == 23 * 60, s)
p2.on_work_mode("resumed", t0 + timedelta(minutes=62))
check("not resumed by work mode", not p2.status(t0 + timedelta(minutes=63))["running"])

print("the idle time put back never goes above the full length")
p2.start(10 * 60, t0)
p2.on_work_mode("paused", t0 + timedelta(minutes=2), idle_since=t0 - timedelta(minutes=30))
check("capped at 10:00", p2.status(t0 + timedelta(minutes=3))["remaining"] == 10 * 60)

print("rings when done")
p2.resume(t0 + timedelta(minutes=3))
p2.tick(t0 + timedelta(minutes=12))
check("not yet at 9 minutes", not rang)
p2.tick(t0 + timedelta(minutes=13))
check("rang + popup at 10 minutes", rang and ui.messages and ui.messages[-1][0] == "Pomodoro done", ui.messages)
check("then no timer", p2.status(t0 + timedelta(minutes=14)) == {"active": False})
p2.tick(t0 + timedelta(minutes=15))
check("rings once", len(rang) == 1)

print("ran out while the tracker was off: rings at the next start")
p2.start(5 * 60, t0)
p3 = Pomodoro.Pomodoro(ui, t0 + timedelta(hours=1))
p3.tick(t0 + timedelta(hours=1))
check("rang, saying so", len(rang) == 2 and "wasn't running" in ui.messages[-1][1], ui.messages[-1])
check("bad lengths are refused", p3.start(10, t0)[0] is False and p3.start(13 * 3600, t0)[0] is False)

print()
print(f"{sum(results)} of {len(results)} passed")
sys.exit(0 if all(results) else 1)
