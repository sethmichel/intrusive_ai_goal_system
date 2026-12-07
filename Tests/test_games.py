"""
v1.7 video games (monitoring_system/Games.py): games blocked until 2 PM, the daily / weekly limits, the warnings,
the 5-minute cut-off warning, and the one-way games list.

    python Tests/test_games.py

Scratch data/ and secrets folders, sync off, a fake UI, and closing a game is replaced by a fake: nothing real is
touched or closed.
"""
import json
import os
import shutil
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRATCH = os.path.join(tempfile.gettempdir(), "activity_tracker_port_tests", "games")
shutil.rmtree(SCRATCH, ignore_errors=True)
for k in [k for k in os.environ if k.startswith("ACTIVITY_TRACKER_")]:
    del os.environ[k]
os.environ["ACTIVITY_TRACKER_DATA_DIR"] = os.path.join(SCRATCH, "data")
os.environ["ACTIVITY_TRACKER_SECRETS_DIR"] = os.path.join(SCRATCH, "secrets")
os.makedirs(os.environ["ACTIVITY_TRACKER_DATA_DIR"])
os.makedirs(os.environ["ACTIVITY_TRACKER_SECRETS_DIR"])
sys.path.insert(0, os.path.join(REPO, "monitoring_system"))

from datetime import datetime, timedelta  # noqa: E402

import Games  # noqa: E402
from Config import CATEGORIZING_ITEMS_PATH  # noqa: E402
from Tracker import ForegroundInfo  # noqa: E402

results = []
closed = []
Games.close_game = lambda name: closed.append(name)
Games.threading.Thread = lambda target, **kw: type("T", (), {"start": lambda self: target()})()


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


STEAM_GAME = ForegroundInfo(1, 100, "examplegame.exe", r"D:\SteamLibrary\steamapps\common\Example Game\examplegame.exe", "")
LISTED_GAME = ForegroundInfo(2, 101, "listedgame.exe", r"C:\Games\Listed\listedgame.exe", "")
WORK_APP = ForegroundInfo(3, 102, "code.exe", r"C:\Program Files\Editor\code.exe", "")
STEAM_CLIENT = ForegroundInfo(4, 103, "steamwebhelper.exe", r"C:\Program Files (x86)\Steam\bin\cef\steamwebhelper.exe", "")


def play(guard, info, start, minutes, step=30):
    """Poll every `step` seconds for `minutes`; returns the block texts seen."""
    blocked, now = [], start
    while now < start + timedelta(minutes=minutes):
        text = guard.police(info, now)
        if text:
            blocked.append((now, text))
        now += timedelta(seconds=step)
    return blocked, now


print("what's a game")
os.makedirs(os.path.dirname(CATEGORIZING_ITEMS_PATH), exist_ok=True)
with open(CATEGORIZING_ITEMS_PATH, "w") as f:
    json.dump({"Games": {"listedgame.exe": "Listed Game", "example.gg": "example.gg"}, "Work": {"code.exe": "Code"}}, f)
check("a Steam library game counts", Games.is_game(STEAM_GAME))
check("an app in the Games category counts", Games.is_game(LISTED_GAME))
check("a work app doesn't", not Games.is_game(WORK_APP))
check("the Steam client doesn't", not Games.is_game(STEAM_CLIENT))

print("before 2 PM: blocked, closed, no time counted")
ui = FakeUI()
guard = Games.GameGuard(ui)
text = guard.police(STEAM_GAME, datetime(2026, 12, 7, 13, 59))
check("1:59 PM: blocked", text is not None and "2:00 PM" in text[0], text)
check("and asked to close", closed == ["examplegame.exe"], closed)
check("no game time", Games.totals(datetime(2026, 12, 7, 14))[0] == 0)
check("games list: the Category's apps were added (the website wasn't)", set(Games.games_list()) == {"listedgame.exe"},
      Games.games_list())

print("daily limit: warnings at 1.5h + every 10 min, 5-minute warning, blocked at 2h")
closed.clear()
blocked, end = play(guard, STEAM_GAME, datetime(2026, 12, 7, 15, 0), 125)
titles = [t for t, _ in ui.messages]
check("blocked once 2h were played", blocked and blocked[0][0] == datetime(2026, 12, 7, 17, 0), blocked[:1])
today, week = Games.totals(datetime(2026, 12, 7, 17, 5))
check("2h logged, not more", abs(today - 7200) <= 30, today)
daily = [m for t, m in ui.messages if t == "Game time"]
check("warnings at 1h30, 1h40, 1h50", len(daily) == 3 and "1h 30m" in daily[0] and "1h 50m" in daily[2], daily)
cutoff = [m for t, m in ui.messages if t == "Save your game"]
check("one 5-minute warning before the cut-off", len(cutoff) == 1 and cutoff[0].startswith("5 minutes left"), cutoff)
print("    ", cutoff[0] if cutoff else "")
check("the game was closed at the limit (again every 30s while it stays open)", set(closed) == {"examplegame.exe"} and len(closed) == 10, closed)
check("the Steam game was added to the games list", "examplegame.exe" in Games.games_list())

print("the games list is one-way")
with open(CATEGORIZING_ITEMS_PATH, "w") as f:
    json.dump({"Games": {}, "Work": {"code.exe": "Code", "listedgame.exe": "Listed Game"}}, f)
Games.known_games(force=True)
check("moved out of Games, still a game", Games.is_game(LISTED_GAME))

print("weekly limit (both machines' time in one log here)")
Games._append_csv(Games.TIME_PATH, Games.TIME_COLUMNS, [
    ["2026-12-08", "2026-12-08T14:00:00", "2026-12-08T16:00:00", 7200.0, "x"],
    ["2026-12-09", "2026-12-09T14:00:00", "2026-12-09T16:00:00", 7200.0, "x"],
    ["2026-12-10", "2026-12-10T14:00:00", "2026-12-10T16:00:00", 7200.0, "x"],
    ["2026-12-11", "2026-12-11T14:00:00", "2026-12-11T16:00:00", 7200.0, "x"],
    ["2026-12-12", "2026-12-12T14:00:00", "2026-12-12T16:00:00", 7200.0, "x"],
    ["2026-12-06", "2026-12-06T14:00:00", "2026-12-06T15:58:00", 7080.0, "x"],
])
# week of Sun 12/6: 2h (12/7) + 5 x 2h + 1h58 = 13h58m; one more test day isn't possible in 7 days at 2h/day,
# so check the numbers directly
today, week = Games.totals(datetime(2026, 12, 12, 17))
check("this week's total (Sun-Sat, both machines)", abs(week - (7200 * 6 + 7080)) <= 30, week)
reason = Games.block_reason(datetime(2026, 12, 12, 17), 0, 20 * 3600)
check("20h this week: blocked until the week is over", reason and "Sun 12/13" in reason[1], reason)
left, kind, _ = Games.next_cutoff(datetime(2026, 12, 12, 15), 0, 20 * 3600 - 240)
check("4 minutes before the weekly limit, it's the next cut-off", kind == "weekly" and left == 240, (left, kind))
check("next week starts from zero", Games.totals(datetime(2026, 12, 13, 15))[1] == 0)

print("midnight: 5-minute warning before the 2 PM block starts")
ui2 = FakeUI()
guard2 = Games.GameGuard(ui2)
blocked, _ = play(guard2, LISTED_GAME, datetime(2026, 12, 14, 23, 50), 12)
cutoff = [m for t, m in ui2.messages if t == "Save your game"]
check("warned 5 minutes before midnight", len(cutoff) == 1 and "midnight" in cutoff[0], ui2.messages)
check("blocked at midnight", blocked and blocked[0][0] == datetime(2026, 12, 15, 0, 0), blocked[:1])
check("the time before midnight counted on its own day", 590 <= Games.totals(datetime(2026, 12, 14, 23, 59))[0] <= 630,
      Games.totals(datetime(2026, 12, 14, 23, 59)))

print()
print(f"{sum(results)} of {len(results)} passed")
sys.exit(0 if all(results) else 1)
