import json
import os
import subprocess
import threading
import time
from datetime import datetime, time as dtime, timedelta

import Sync
from App_Log import log
from Blocked_Content import is_blocked_name, load_blocked_items
from Config import (
    CATEGORIZING_ITEMS_PATH,
    DATA_DIR,
    GAME_BLOCKED_FROM_HOUR,
    GAME_CLOSE_BLOCKED,
    GAME_CLOSE_GRACE_SECONDS,
    GAME_CUTOFF_WARNING_MINUTES,
    GAME_DAILY_LIMIT_HOURS,
    GAME_DAILY_WARN_EVERY_MINUTES,
    GAME_DAILY_WARN_HOURS,
    GAME_TIME_SAVE_SECONDS,
    GAME_WEEKLY_LIMIT_HOURS,
    GAME_WEEKLY_WARN_EVERY_MINUTES,
    GAME_WEEKLY_WARN_HOURS,
    GAMES_CATEGORY,
    NOT_GAMES,
    WEEK_FIRST_WEEKDAY,
)
from Free_Time import clock, cutoff, cutoff_rule, hour_text
from Json_Files import locked, read_json, write_json
from Tracker import is_browser, is_windows_app
from Work_Mode import TIME_COLUMNS, _append_csv, logged_seconds_by_day, split_at_midnight

'''
video games (v1.7). Not violations: games are simply blocked, so the limits can't be gone over.

What's a game: an app run from a Steam library folder (...\\steamapps\\common\\...: every Steam game, no list
needed), or one in the games list. The games list is games_list.json in each machine's sync folder, merged as
a union: every app (.exe) in the "Games" category of Categorizing_Items.json (the monitoring screen's Type
dropdown) is added to it, and so is every Steam game seen. Nothing is ever taken out, so moving a game to
another category doesn't stop it counting. Config.NOT_GAMES (the Steam client and its tools) never count.
Websites in the Games category (guides, wikis) aren't games here.

Rules, checked every poll for the app in front (GameGuard.police):
  - every game is blocked from GAME_BLOCKED_FROM_HOUR (11 PM) until the next day's freedom cutoff
    (Free_Time.cutoff: 2 PM, 5 AM on Saturdays), every day
  - GAME_DAILY_LIMIT_HOURS (3.5h) of game time a day: then blocked until the next day's freedom cutoff
  - GAME_WEEKLY_LIMIT_HOURS (20h) a week (Sunday to Saturday): then blocked until the week is over
  - popups: at GAME_DAILY_WARN_HOURS (3h) and every GAME_DAILY_WARN_EVERY_MINUTES after; at
    GAME_WEEKLY_WARN_HOURS (15h) and every GAME_WEEKLY_WARN_EVERY_MINUTES after; and GAME_CUTOFF_WARNING_MINUTES
    (5 min) before any cut-off (a limit, or 11 PM), so the game can be saved.
  - a blocked game in front gets the block overlay, and with GAME_CLOSE_BLOCKED it's asked to close (like its
    X) and force-closed GAME_CLOSE_GRACE_SECONDS later.
Only the game in front counts (one behind another window doesn't, which basically never happens).

Game time: game_time.csv (Work_Mode.TIME_COLUMNS: date,start,end,seconds,session=process name), in this
machine's sync folder or data/ with sync off, written when the game leaves the front and every
GAME_TIME_SAVE_SECONDS while it stays. The limits use both machines' time, with time on both at once counted
once (Work_Mode.logged_seconds_by_day), so the laptop isn't a second allowance. Which warnings were shown is
per machine and in memory (a restart may show the current one again).
'''

LOCAL_TIME_PATH = os.path.join(DATA_DIR, "games", "game_time.csv")
LOCAL_LIST_PATH = os.path.join(DATA_DIR, "games", "games_list.json")
TIME_PATH = Sync.own_path(Sync.GAME_TIME, LOCAL_TIME_PATH)
LIST_PATH = Sync.own_path(Sync.GAMES_LIST, LOCAL_LIST_PATH)
STEAM_LIBRARY_MARK = "\\steamapps\\common\\"
KNOWN_GAMES_SECONDS = 30  # the games list is re-read at most this often
CLOSE_REPEAT_SECONDS = 30  # the same game isn't asked to close more often than this
CREATE_NO_WINDOW = 0x08000000

_time_cache = {"key": None, "rows": {}, "totals": {}}
_known = {"at": None, "names": frozenset()}
_known_lock = threading.Lock()


def format_hm(seconds):
    minutes = int(seconds) // 60
    return f"{minutes // 60}h {minutes % 60:02d}m"


def week_start(d):
    """The Sunday the week of `d` starts on (the same weeks as Work_Goals.week_start)."""
    return d - timedelta(days=(d.weekday() - WEEK_FIRST_WEEKDAY) % 7)


# ── what's a game ──

def steam_game_folder(exe_path):
    """The game's folder name under steamapps\\common (e.g. 'Factorio'), or None if it isn't run from Steam."""
    lower = (exe_path or "").lower()
    at = lower.find(STEAM_LIBRARY_MARK)
    if at < 0:
        return None
    rest = exe_path[at + len(STEAM_LIBRARY_MARK):]
    return rest.split("\\", 1)[0] or None


def _category_games():
    """{exe name: display name} of the apps in the Games category of Categorizing_Items.json."""
    try:
        with open(CATEGORIZING_ITEMS_PATH, "r", encoding="utf-8") as f:
            items = json.load(f).get(GAMES_CATEGORY, {})
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(items, dict):
        return {}
    return {str(k).lower(): v for k, v in items.items() if str(k).lower().endswith(".exe")}


def games_list():
    """{exe name: display name} from every machine's games list, merged (a union)."""
    merged = {}
    for _, raw in Sync.read_all(Sync.GAMES_LIST, LOCAL_LIST_PATH, {}):
        games = raw.get("games") if isinstance(raw, dict) else None
        if isinstance(games, dict):
            for name, display in games.items():
                merged.setdefault(str(name).lower(), display)
    return merged


def known_games(force=False):
    """Every exe name that's a game (the games list + the Games category), cached for KNOWN_GAMES_SECONDS."""
    with _known_lock:
        if force or _known["at"] is None or time.monotonic() - _known["at"] >= KNOWN_GAMES_SECONDS:
            _known["names"] = frozenset(set(games_list()) | set(_category_games())) - NOT_GAMES
            _known["at"] = time.monotonic()
        return _known["names"]


def is_game(info):
    """Whether the foreground app (Tracker.ForegroundInfo) is a game."""
    if info is None or not info.process_name or info.process_name in NOT_GAMES:
        return False
    if is_browser(info.process_name) or is_windows_app(info.exe_path):
        return False
    return steam_game_folder(info.exe_path) is not None or info.process_name in known_games()


def add_to_games_list(games):
    """Add {exe name: display name} to this machine's games list (one-way: nothing is ever removed). Names on the
    blocked list are never written (the sync folder isn't secret). Returns the names added."""
    blocked = {k.lower() for k in load_blocked_items()}
    with locked(LIST_PATH):
        raw = read_json(LIST_PATH, {})
        own = raw.get("games") if isinstance(raw.get("games"), dict) else {}
        known = set(games_list())
        added = [name for name in games if name not in known and name not in own and name not in NOT_GAMES
                 and not is_blocked_name(name, blocked)]
        if not added:
            return []
        for name in added:
            own[name] = games[name]
        raw["games"] = dict(sorted(own.items()))
        write_json(LIST_PATH, raw)
    known_games(force=True)
    log(f"games list: added {len(added)} game{'s' if len(added) != 1 else ''}")
    return added


def absorb_category_games():
    """Copy the Games category's apps into the games list (so taking one out of the category later changes
    nothing)."""
    return add_to_games_list(_category_games())


# ── game time ──

def game_seconds_by_day(live=None):
    """{date: seconds} of game time on every machine (finished stretches; `live` = (start, now) adds the one
    running on this machine)."""
    return logged_seconds_by_day(Sync.GAME_TIME, LOCAL_TIME_PATH, _time_cache, live)


def totals(now, live=None):
    """(today's game seconds, this week's game seconds) on every machine."""
    by_day = game_seconds_by_day(live)
    first = week_start(now.date())
    week = sum(seconds for d, seconds in by_day.items() if first <= d <= now.date())
    return by_day.get(now.date(), 0.0), week


def night_start(day):
    """When games get blocked for the night on `day`."""
    return datetime.combine(day, dtime(GAME_BLOCKED_FROM_HOUR))


def block_reason(now, today_seconds, week_seconds):
    """(headline, detail) if games are blocked right now, else None."""
    tomorrow = now.date() + timedelta(days=1)
    night = now >= night_start(now.date())
    if night or now < cutoff(now.date()):
        until = f"{clock(cutoff(tomorrow))} tomorrow" if night else clock(cutoff(now.date()))
        return (f"Games are blocked until {until}",
                f"Every game is blocked from {hour_text(GAME_BLOCKED_FROM_HOUR)} until {cutoff_rule()} the next day. "
                f"{'Nights are for sleep.' if night else 'Mornings are for work.'}")
    if week_seconds >= GAME_WEEKLY_LIMIT_HOURS * 3600:
        next_week = week_start(now.date()) + timedelta(weeks=1)
        return ("This week's game time is used up",
                f"{format_hm(week_seconds)} of games this week (the limit is {GAME_WEEKLY_LIMIT_HOURS}h). Games are "
                f"blocked until the week is over: {next_week:%a} {next_week.month}/{next_week.day}, after "
                f"{clock(cutoff(next_week))}.")
    if today_seconds >= GAME_DAILY_LIMIT_HOURS * 3600:
        return ("Today's game time is used up",
                f"{format_hm(today_seconds)} of games today (the limit is {GAME_DAILY_LIMIT_HOURS}h). Games are "
                f"blocked until {clock(cutoff(tomorrow))} tomorrow.")
    return None


def next_cutoff(now, today_seconds, week_seconds):
    """(seconds until games get blocked if the game keeps going, kind, what happens) for the earliest cut-off:
    the daily limit, the weekly limit, or the night (GAME_BLOCKED_FROM_HOUR)."""
    until = clock(cutoff(now.date() + timedelta(days=1)))
    options = [
        (GAME_DAILY_LIMIT_HOURS * 3600 - today_seconds, "daily", "today's game time is used up"),
        (GAME_WEEKLY_LIMIT_HOURS * 3600 - week_seconds, "weekly", "this week's game time is used up"),
        ((night_start(now.date()) - now).total_seconds(), "night", f"games are blocked until {until} tomorrow"),
    ]
    return min(options, key=lambda o: o[0])


def status(now=None):
    """For the GUI: {"today", "week", "blocked": (headline, detail) or None, "daily_limit", "weekly_limit"}
    (finished stretches only, so up to GAME_TIME_SAVE_SECONDS behind)."""
    now = now or datetime.now()
    today, week = totals(now)
    return {"today": today, "week": week, "blocked": block_reason(now, today, week),
            "daily_limit": GAME_DAILY_LIMIT_HOURS * 3600, "weekly_limit": GAME_WEEKLY_LIMIT_HOURS * 3600}


def blocked_hours_text():
    return f"Games are blocked every day from {hour_text(GAME_BLOCKED_FROM_HOUR)} until {cutoff_rule()}."


def rules_text():
    return (f"Games are also blocked after {GAME_DAILY_LIMIT_HOURS:g} hours in a day (for the rest of it) and after "
            f"{GAME_WEEKLY_LIMIT_HOURS:g} hours in a week (Sunday to Saturday). Not a rule for your friend: a blocked game is just closed.")


def close_game(process_name):
    """Ask every window of a game to close (like its X), then force-close what's left. Games only."""
    if process_name in NOT_GAMES or is_browser(process_name):
        raise ValueError(f"refusing to close {process_name!r}: not a game")
    subprocess.run(["taskkill", "/IM", process_name], capture_output=True, creationflags=CREATE_NO_WINDOW)
    time.sleep(GAME_CLOSE_GRACE_SECONDS)
    subprocess.run(["taskkill", "/F", "/IM", process_name], capture_output=True, creationflags=CREATE_NO_WINDOW)


class GameGuard:
    """The tracker's side: police(foreground info, now) every poll returns the block overlay text for a blocked
    game, or None. on_suspend_gap() after the machine slept, flush() before exiting."""

    def __init__(self, ui):
        self.ui = ui
        self._lock = threading.Lock()
        self._start = None      # when the game now in front started counting (this run, this machine)
        self._process = ""
        self._warned = set()    # warning keys already shown
        self._last_close = {}   # process name -> when it was last asked to close
        self._last_absorb = None
        self._last_error = None

    # ── writing game time ──

    def _write(self, end):
        start, self._start = self._start, None
        if start is None or end <= start:
            return
        rows = [[day.isoformat(), s.isoformat(timespec="seconds"), e.isoformat(timespec="seconds"),
                 round((e - s).total_seconds(), 1), self._process] for day, s, e in split_at_midnight(start, end)]
        try:
            _append_csv(TIME_PATH, TIME_COLUMNS, rows)
        except OSError as e:
            log(f"WARNING: couldn't write game time ({type(e).__name__})")

    def flush(self, now=None):
        with self._lock:
            self._write(now or datetime.now())

    def on_suspend_gap(self, end_time, now):
        """The machine slept from end_time to now: the game time ends at end_time."""
        with self._lock:
            self._write(end_time)

    # ── every poll ──

    def police(self, info, now):
        try:
            return self._police(info, now)
        except Exception as e:  # a bug here must never stop the tracker loop
            if self._last_error is None or time.monotonic() - self._last_error >= 600:
                self._last_error = time.monotonic()
                log(f"WARNING: game check failed: {type(e).__name__}: {e}")
            return None

    def _police(self, info, now):
        with self._lock:
            self._absorb(now)
            if not is_game(info):
                self._write(now)
                return None
            if self._start is not None and info.process_name != self._process:
                self._write(now)
            live = (self._start, now) if self._start is not None else None
            today, week = totals(now, live)
            reason = block_reason(now, today, week)
            if reason:
                self._write(now)
                self._close(info.process_name, reason, now)
                return reason
            if self._start is None:
                self._start, self._process = now, info.process_name
                self._remember_steam_game(info)
            elif (now - self._start).total_seconds() >= GAME_TIME_SAVE_SECONDS:
                self._write(now)
                self._start = now
            self._warnings(now, today, week)
            return None

    def _absorb(self, now):
        if self._last_absorb is not None and time.monotonic() - self._last_absorb < 60:
            return
        self._last_absorb = time.monotonic()
        try:
            absorb_category_games()
        except Exception as e:  # the games list must never stop the tracker
            log(f"WARNING: games list update failed: {type(e).__name__}: {e}")

    def _remember_steam_game(self, info):
        folder = steam_game_folder(info.exe_path)
        if folder and info.process_name not in known_games():
            try:
                add_to_games_list({info.process_name: folder})
            except Exception as e:
                log(f"WARNING: games list update failed: {type(e).__name__}: {e}")

    def _close(self, process_name, reason, now):
        if not GAME_CLOSE_BLOCKED:
            return
        last = self._last_close.get(process_name)
        if last is not None and 0 <= (now - last).total_seconds() < CLOSE_REPEAT_SECONDS:
            return
        self._last_close[process_name] = now
        log(f"games: closing {process_name}: {reason[0]}")

        def run():
            try:
                close_game(process_name)
            except Exception as e:
                log(f"WARNING: closing a game failed: {type(e).__name__}: {e}")
        threading.Thread(target=run, name="close-game", daemon=True).start()

    def _warnings(self, now, today, week):
        lines, keys = [], []
        warn_at = GAME_DAILY_WARN_HOURS * 3600
        if today >= warn_at:
            key = f"daily-{now.date()}-{int((today - warn_at) // (GAME_DAILY_WARN_EVERY_MINUTES * 60))}"
            if key not in self._warned:
                keys.append(key)
                lines.append(f"You've played {format_hm(today)} of games today. The limit is "
                             f"{GAME_DAILY_LIMIT_HOURS}h, then games are blocked for the rest of the day.")
        warn_at = GAME_WEEKLY_WARN_HOURS * 3600
        if week >= warn_at:
            key = f"weekly-{week_start(now.date())}-{int((week - warn_at) // (GAME_WEEKLY_WARN_EVERY_MINUTES * 60))}"
            if key not in self._warned:
                keys.append(key)
                lines.append(f"You've played {format_hm(week)} of games this week (since Sunday). The limit is "
                             f"{GAME_WEEKLY_LIMIT_HOURS}h, then games are blocked until the week is over.")
        left, kind, what = next_cutoff(now, today, week)
        if 0 < left <= GAME_CUTOFF_WARNING_MINUTES * 60:
            key = f"cutoff-{kind}-{week_start(now.date()) if kind == 'weekly' else now.date()}"
            if key not in self._warned:
                keys.append(key)
                minutes = max(1, int(left // 60 + (1 if left % 60 else 0)))
                at = now + timedelta(seconds=left)
                lines.insert(0, f"{minutes} minute{'s' if minutes != 1 else ''} left: save your game now. At "
                                f"{clock(at)} {what}{', and the game will be closed' if GAME_CLOSE_BLOCKED else ''}.")
        if not keys:
            return
        self._warned.update(keys)
        save_now = any(k.startswith("cutoff-") for k in keys)
        log(f"games: warning shown ({', '.join(keys)})")
        self.ui.call(self.ui.show_message, "Save your game" if save_now else "Game time", "\n\n".join(lines))
