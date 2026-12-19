"""
v1.7 video games (monitoring_system/Games.py): games blocked from 11 PM until the freedom cutoff, the daily / weekly limits, the
warnings, the cut-off warning, and the one-way games list. The limits and hours come from Config.py, so changing them
there doesn't break this test.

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
from Free_Time import clock, cutoff as free_from_on  # noqa: E402
from Config import (  # noqa: E402
    CATEGORIZING_ITEMS_PATH,
    GAME_BLOCKED_FROM_HOUR,
    GAME_CUTOFF_WARNING_MINUTES,
    GAME_DAILY_LIMIT_HOURS,
    GAME_DAILY_WARN_EVERY_MINUTES,
    GAME_DAILY_WARN_HOURS,
    GAME_WEEKLY_LIMIT_HOURS,
)
from Tracker import ForegroundInfo  # noqa: E402

DAILY_LIMIT = round(GAME_DAILY_LIMIT_HOURS * 3600)  # seconds
DAILY_WARN = round(GAME_DAILY_WARN_HOURS * 3600)
WEEKLY_LIMIT = round(GAME_WEEKLY_LIMIT_HOURS * 3600)
POLL = 30  # seconds between polls in play()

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


def play(guard, info, start, minutes, step=POLL):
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

free_from = free_from_on(datetime(2026, 12, 7).date())  # a Monday
free_label = clock(free_from)
print(f"before {free_label}: blocked, closed, no time counted")
ui = FakeUI()
guard = Games.GameGuard(ui)
text = guard.police(STEAM_GAME, free_from - timedelta(minutes=1))
check("a minute before: blocked", text is not None and free_label in text[0], text)
check("and asked to close", closed == ["examplegame.exe"], closed)
check("no game time", Games.totals(free_from)[0] == 0)
check("games list: the Category's apps were added (the website wasn't)", set(Games.games_list()) == {"listedgame.exe"},
      Games.games_list())

limit_label = Games.format_hm(DAILY_LIMIT)
warn_labels = [Games.format_hm(t) for t in range(DAILY_WARN, DAILY_LIMIT, GAME_DAILY_WARN_EVERY_MINUTES * 60)]
print(f"daily limit: warnings at {', '.join(warn_labels)}, {GAME_CUTOFF_WARNING_MINUTES}-minute warning, "
      f"blocked at {limit_label}")
closed.clear()
limit_at = free_from + timedelta(seconds=DAILY_LIMIT)
check("(test setup) the daily limit is reached before the night", limit_at < Games.night_start(free_from.date()), limit_at)
blocked, end = play(guard, STEAM_GAME, free_from, DAILY_LIMIT / 60 + 5)
check(f"blocked once {limit_label} were played",
      blocked and 0 <= (blocked[0][0] - limit_at).total_seconds() <= POLL, blocked[:1])
played, week = Games.totals(end)
check(f"{limit_label} logged, not more", abs(played - DAILY_LIMIT) <= POLL, played)
# by text, not title: a warning due in the same poll as the cut-off warning is shown in that popup
daily = [m for _, m in ui.messages if "of games today" in m]
check(f"a warning at each of: {', '.join(warn_labels)}",
      len(daily) == len(warn_labels) and all(label in m for label, m in zip(warn_labels, daily)), daily)
cutoff = [m for t, m in ui.messages if t == "Save your game"]
check(f"one {GAME_CUTOFF_WARNING_MINUTES}-minute warning before the cut-off",
      len(cutoff) == 1 and cutoff[0].startswith(f"{GAME_CUTOFF_WARNING_MINUTES} minute"), cutoff)
print("    ", cutoff[0] if cutoff else "")
check("the game was closed at the limit (again every 30s while it stays open)",
      set(closed) == {"examplegame.exe"} and len(closed) == len(blocked), closed)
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
# week of Sun 12/6: what was played on 12/7 above + 5 x 2h + 1h58; the weekly limit itself is checked with numbers
saturday = datetime(2026, 12, 12, 15)
today, week = Games.totals(datetime(2026, 12, 12, 17))
check("this week's total (Sun-Sat, both machines)", abs(week - (played + 7200 * 5 + 7080)) <= POLL, week)
reason = Games.block_reason(saturday, 0, WEEKLY_LIMIT)
check(f"{GAME_WEEKLY_LIMIT_HOURS:g}h this week: blocked until the week is over", reason and "Sun 12/13" in reason[1],
      reason)
left, kind, _ = Games.next_cutoff(saturday, 0, WEEKLY_LIMIT - 240)
check("4 minutes before the weekly limit, it's the next cut-off", kind == "weekly" and abs(left - 240) < 1, (left, kind))
check("next week starts from zero", Games.totals(datetime(2026, 12, 13, 15))[1] == 0)

night = Games.night_start(datetime(2026, 12, 14).date())
night_label = clock(night)
print(f"the night: {GAME_CUTOFF_WARNING_MINUTES}-minute warning before the block from {night_label} until {free_label}")
ui2 = FakeUI()
guard2 = Games.GameGuard(ui2)
blocked, _ = play(guard2, LISTED_GAME, night - timedelta(minutes=10), 12)
cutoff = [m for t, m in ui2.messages if t == "Save your game"]
check(f"warned {GAME_CUTOFF_WARNING_MINUTES} minutes before it", len(cutoff) == 1 and f"At {night_label} " in cutoff[0]
      and f"{free_label} tomorrow" in cutoff[0], ui2.messages)
check("blocked from then", blocked and blocked[0][0] == night, blocked[:1])
check("...and it says until when", f"{free_label} tomorrow" in blocked[0][1][0], blocked[0][1])
check("the time before it counted", 590 <= Games.totals(night)[0] <= 610, Games.totals(night))
check("still blocked after midnight", Games.block_reason(datetime(2026, 12, 15, 0, 30), 0, 0) is not None)
check("the hour is the one in Config", night.hour == GAME_BLOCKED_FROM_HOUR)

print("Saturday's own cutoff (5 AM)")
sat_from = free_from_on(datetime(2026, 12, 12).date())
check("Saturday starts at 5 AM", sat_from == datetime(2026, 12, 12, 5), sat_from)
friday_night = Games.block_reason(datetime(2026, 12, 11, 23, 30), 0, 0)
check("Friday night: blocked until Saturday's", friday_night and "5:00 AM tomorrow" in friday_night[0], friday_night)
check("just before 5 AM on Saturday: blocked", Games.block_reason(sat_from - timedelta(minutes=1), 0, 0) is not None)
check("5 AM and noon on Saturday: allowed", Games.block_reason(sat_from, 0, 0) is None
      and Games.block_reason(datetime(2026, 12, 12, 12), 0, 0) is None)
used_up = Games.block_reason(datetime(2026, 12, 12, 12), DAILY_LIMIT, 0)
check("the daily limit still counts on Saturday", used_up and "2:00 PM tomorrow" in used_up[1], used_up)
saturday_night = Games.block_reason(datetime(2026, 12, 12, 23, 0), 0, 0)
check("Saturday night: blocked until Sunday 2 PM", saturday_night and "2:00 PM tomorrow" in saturday_night[0], saturday_night)
check("Sunday morning: blocked", Games.block_reason(datetime(2026, 12, 13, 12), 0, 0) is not None)

print()
print(f"{sum(results)} of {len(results)} passed")
sys.exit(0 if all(results) else 1)
