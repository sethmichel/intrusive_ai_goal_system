"""
v1.8 the morning push to enter work mode (monitoring_system/Work_Push.py): the first login (4 AM on, both machines,
the earlier one), the popups from 1 hour, the corner window from 2 hours, 30 counted minutes in one session ending
it (on either machine), when it doesn't apply (2 PM, a login after 1 PM, a free pass), and the "End work mode?" note.

    python Tests/test_work_push.py

Scratch data/, secrets and sync folders, a fake UI, and the real WorkMode with made-up times: nothing real is touched,
no window is shown and no camera is used.
"""
import csv
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "work_push")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
SYNC = os.path.join(SCRATCH, "sync")
for name, folder in (("DATA", "data"), ("SECRETS", "secrets"), ("SYNC", "sync")):
    os.environ[f"ACTIVITY_TRACKER_{name}_DIR"] = os.path.join(SCRATCH, folder)
    os.makedirs(os.path.join(SCRATCH, folder))
os.environ["ACTIVITY_TRACKER_DEVICE"] = "pc"
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from datetime import datetime, timedelta  # noqa: E402

import Event_Log  # noqa: E402
import Sync  # noqa: E402
import Work_Push  # noqa: E402
from Work_Mode import TIME_COLUMNS, WorkMode, _load_state  # noqa: E402

assert Sync.enabled() and Sync.DEVICE == "pc" and Sync.OWN_DIR.startswith(SCRATCH)
results = []


def check(name, ok, detail=""):
    results.append(bool(ok))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}{(' -- ' + str(detail)) if detail and not ok else ''}")


class FakeUI:
    """Records what's on screen; every other window call is ignored."""

    def __init__(self):
        self.popup = self.window = self.friction = None
        self.popups = self.raised = 0

    def call(self, method, *args):
        method(*args)

    def show_choice(self, key, title, text, actions):
        self.popup, self.popups = text, self.popups + 1

    def close_choice(self, key):
        self.popup = None

    def show_work_push(self, title, text, on_open):
        self.window, self.raised = text, self.raised + 1

    def close_work_push(self):
        self.window = None

    def show_friction(self, today, session, on_confirm, delay=None, note=None):
        self.friction = (delay, note)

    def __getattr__(self, name):
        return lambda *args: None


class World:
    """One machine (the PC) on a clean sync folder."""

    def __init__(self, logged=None):
        for device in ("pc", "laptop"):
            shutil.rmtree(os.path.join(SYNC, device), ignore_errors=True)
            os.makedirs(os.path.join(SYNC, device))
        shutil.rmtree(os.path.join(SCRATCH, "data", "work_mode"), ignore_errors=True)
        self.ui, self.locked, self.idle, self.logged = FakeUI(), False, 0, logged
        self.work = WorkMode(self.ui)
        self.restart_push()

    def restart_push(self):
        self.push = Work_Push.WorkPush(self.ui, self.work, lambda: self.locked, lambda: self.idle,
                                       lambda now: self.logged, lambda: None)
        self.work.set_stop_note(self.push.stop_note)

    def run(self, start, end, step=3):
        now = start
        while now <= end:
            self.push.tick(now)
            now += timedelta(seconds=step)

    def session(self, start, minutes):
        self.work._activate(start)
        self.run(start, start + timedelta(minutes=minutes))
        self.work._end_session(start + timedelta(minutes=minutes), "test")


def at(hour, minute=0, second=0, day=7):
    return datetime(2026, 12, day, hour, minute, second)


def write_laptop(name, data):
    with open(os.path.join(SYNC, "laptop", name), "w", encoding="utf-8") as f:
        f.write(data if isinstance(data, str) else json.dumps(data))


def laptop_session(start, minutes):
    path = os.path.join(SYNC, "laptop", "work_mode_time.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(TIME_COLUMNS)
        end = start + timedelta(minutes=minutes)
        writer.writerow([start.date(), start.isoformat(), end.isoformat(), minutes * 60, start.isoformat()])


print("the first login")
w = World()
w.run(at(3, 50), at(3, 59))
check("nothing before 4 AM", Work_Push.first_login(at(0).date()) is None)
w.locked = True
w.run(at(8, 47), at(8, 50))
check("nothing at the sign-in screen", Work_Push.first_login(at(0).date()) is None)
w.locked, w.idle = False, 4000
w.run(at(8, 50), at(8, 52))
check("nothing while unlocked with nobody there", Work_Push.first_login(at(0).date()) is None)
w.idle = 1
w.run(at(8, 53), at(8, 54))
check("unlocked and touched: that's it", Work_Push.first_login(at(0).date()) == at(8, 53))
w = World(logged=at(7, 30))
w.run(at(8), at(8))
check("the event log's time wins (the tracker started later)", Work_Push.first_login(at(0).date()) == at(7, 30))
w.logged = at(7, 59)
w.restart_push()
w.run(at(9), at(9))
check("kept over a tracker restart", Work_Push.first_login(at(0).date()) == at(7, 30))
write_laptop("first_logins.json", {at(0).date().isoformat(): at(6, 45).isoformat()})
check("the earlier machine wins", Work_Push.first_login(at(0).date()) == at(6, 45))
for bad in ({at(0).date().isoformat(): "nonsense"}, {at(0).date().isoformat(): at(2).isoformat()}, "{half a fi", [1]):
    write_laptop("first_logins.json", bad)
    check("a bad laptop file is ignored", Work_Push.first_login(at(0).date()) == at(7, 30), bad)

print("popups, then the corner window")
w = World()
w.run(at(8), at(8, 59, 57))
check("nothing in the first hour", w.ui.popups == 0 and w.ui.window is None)
w.run(at(9), at(9, 0, 3))
check("the first popup at 1 hour", w.ui.popups == 1 and "next 60 minutes" in w.ui.popup and "10:00 AM" in w.ui.popup,
      w.ui.popup)
w.run(at(9, 0, 6), at(9, 10, 3))
check("the second one 10 minutes later", w.ui.popups == 2 and "next 50 minutes" in w.ui.popup, w.ui.popup)
w.run(at(9, 10, 6), at(9, 59, 57))
check("six in all, no window yet", w.ui.popups == 6 and w.ui.window is None, w.ui.popups)
w.run(at(10), at(10, 0, 3))
check("the window at 2 hours, the popup is gone", w.ui.window and w.ui.popup is None)
before = w.ui.raised
w.run(at(10, 0, 6), at(10, 1, 6))
check("put back on top about every 10 seconds", 5 <= w.ui.raised - before <= 7, w.ui.raised - before)
w.locked = True
before = w.ui.raised
w.run(at(10, 2), at(10, 4))
check("left alone at the sign-in screen", w.ui.raised == before)
w.locked = False

print("one 30-minute session")
w.work._activate(at(10, 5))
w.run(at(10, 5), at(10, 5))
check("entering work mode closes the window", w.ui.window is None)
w.run(at(10, 5), at(10, 25))
note = w.push.stop_note(at(10, 25))
check("the end window says how much is left", note and "10 minutes more" in note and "come right back" in note, note)
w.ui.friction = None
w.work._stop_note = lambda: "Example note"
w.work.request_stop()
check("...and it gets there", w.ui.friction == (None, "Example note"), w.ui.friction)
w.work._stop_note = lambda: 1 / 0
w.work.request_stop()
check("a broken note can't keep work mode on", w.ui.friction == (None, None), w.ui.friction)
w.work.set_stop_note(w.push.stop_note)
w.work._end_session(at(10, 25), "test")
w.run(at(10, 25, 3), at(10, 25, 6))
check("quitting at 20 minutes: the window is back", w.ui.window and "longest session today is 20 min" in w.ui.window,
      w.ui.window)
w.session(at(10, 30), 15)
w.run(at(10, 46), at(10, 47))
check("20 + 15 minutes in two sessions isn't enough", w.ui.window is not None)
w.work._activate(at(11))
w.run(at(11), at(11, 10))
w.work._pause(at(11, 10), at(11, 13))
w.run(at(11, 13), at(11, 50))
check("paused: nothing on screen, nothing done", w.ui.window is None and not w.push._done)
check("the note while paused: 20 minutes to go", "20 minutes more" in (w.push.stop_note(at(11, 50)) or ""),
      w.push.stop_note(at(11, 50)))
w.work._state.update(paused=False, segment_start=at(11, 50).isoformat())
w.run(at(11, 50), at(12, 9))
check("not yet at 29 minutes", not w.push._done)
w.run(at(12, 9), at(12, 10, 18))
check("done at 30 minutes, the pause left out", w.push._done)
check("no note any more", w.push.stop_note(at(12, 11)) is None)
rows = open(os.path.join(SYNC, "pc", "work_mode_time.csv"), encoding="utf-8").read()
check("written out right away, for the other machine", at(12, 10).isoformat()[:15] in rows.splitlines()[-1], rows)
total = sum(s for (_, name), s in Work_Push.session_seconds_since(at(4), w.work.live_stretch(at(12, 12))).items()
            if name == at(11).isoformat())
check("and nothing counted twice", abs(total - 32 * 60) < 2, total)
w.work._end_session(at(12, 12), "test")
w.restart_push()
w.ui.popup = w.ui.window = None
w.run(at(12, 15), at(13, 59))
check("still done after a tracker restart", w.ui.popup is None and w.ui.window is None)
w.run(at(8, day=8), at(9, 0, 3, day=8))
check("the next morning starts over", w.ui.popup is not None)

print("when the tracker is restarted mid-session")
w = World()
w.run(at(8), at(8))
w.work._activate(at(8, 5))
w.work._state["last_alive"] = at(8, 20).isoformat()
w.work._save(at(8, 20))
w.work = WorkMode(w.ui)
w.work.startup(at(8, 25))
w.restart_push()
w.run(at(8, 25), at(8, 39))
check("29 minutes over the restart: not yet", _load_state()["active"] and not w.push._done)
w.run(at(8, 39), at(8, 40, 18))
check("30: done", w.push._done)

print("the other machine")
w = World()
write_laptop("first_logins.json", {at(0).date().isoformat(): at(7).isoformat()})
w.run(at(8, 30), at(8, 30, 3))
check("the laptop's earlier login counts here", w.ui.popups == 1 and "7:00 AM" in w.ui.popup, w.ui.popup)
laptop_session(at(8), 29)
w.run(at(8, 31), at(8, 32))
check("29 minutes on the laptop: not enough", not w.push._done)
laptop_session(at(8), 30)
w.run(at(8, 33), at(8, 34))
check("30 minutes on the laptop: done, popup gone", w.push._done and w.ui.popup is None)

print("when it doesn't apply")
w = World()
w.run(at(12, 59), at(13, 58))
check("login 12:59 PM: nothing before 1:59", w.ui.popups == 0)
w.run(at(13, 59), at(13, 59, 57))
check("then a popup without a 2-hour mark", w.ui.popups == 1 and "every 10 minutes" in w.ui.popup, w.ui.popup)
w.run(at(14), at(17), step=30)
check("gone at 2 PM for good", w.ui.popup is None and w.ui.popups == 1 and w.ui.window is None)
w = World()
w.run(at(13), at(17), step=10)
check("login at 1 PM: not that day", w.ui.popups == 0 and w.ui.window is None)
w = World()
w.run(at(4, day=12), at(12, day=12), step=10)
check("a Saturday (free from 5 AM): never, even after a 4 AM login", w.ui.popups == 0 and w.ui.window is None)
w = World()
w.run(at(8), at(11), step=10)
check("(the window is up)", w.ui.window is not None)
with open(os.path.join(SYNC, "pc", "free_passes.json"), "w") as f:
    json.dump({"used": [{"day": at(0).date().isoformat(), "used_at": at(11).isoformat()}]}, f)
w.run(at(11), at(11, 0, 30))
check("a free pass ends it", w.ui.window is None)
w.run(at(11, 1), at(13, 59), step=10)
check("for the whole day", w.ui.window is None)
w = World()
w.run(at(8), at(11), step=10)
w.run(at(14), at(14))
check("the window goes away at 2 PM", w.ui.window is None)
w = World()
w.run(at(8), at(8))
w.work._activate(at(8, 10))
w.run(at(8, 10), at(8, 15))
check("quitting in the first hour: the note says when it starts", "start at 9:00 AM" in (w.push.stop_note(at(8, 15)) or ""),
      w.push.stop_note(at(8, 15)))
w.push.ui = None  # every window call now fails
w.work._end_session(at(8, 15), "test")
w.run(at(9, 0, 3), at(9, 0, 6))
check("a bug in here doesn't reach the tracker loop", True)

print("the event log")
Event = Event_Log.Event
WINLOGON = "Microsoft-Windows-Winlogon"
real_query = Event_Log.query
Event_Log.query = lambda name, after, before, ids=None, count=None: (
    [Event(10, 811, WINLOGON, ["4", "Sens"]), Event(20, 811, WINLOGON, ["5", "Sens"]),
     Event(30, 811, WINLOGON, ["5", "Sens"])] if name == Event_Log.WINLOGON_LOG else logons)
logons = []
check("the first unlock, not a lock", Event_Log.first_unlock(0, 100) == 20)
logons = [Event(15, 7001, WINLOGON, [])]
check("or an earlier sign-in", Event_Log.first_unlock(0, 100) == 15)
Event_Log.query = real_query

print()
print(f"{sum(results)} of {len(results)} passed")
sys.exit(0 if all(results) else 1)
