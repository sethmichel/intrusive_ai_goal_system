import os
import threading
import time
from datetime import datetime, time as dtime
from urllib.parse import urlparse

import Sync
from App_Log import log
from Config import (
    DATA_DIR,
    FREE_TIME_FROM_HOUR,
    WORK_ALLOW_LIST_PATH,
    YOUTUBE_MORNING_MINUTES,
    YOUTUBE_NOT_COUNTED_HOSTS,
    YOUTUBE_TIME_SAVE_SECONDS,
    YOUTUBE_WARNING_MINUTES,
)
from Tracker import is_browser
from Work_Allow_List import load_allow_list, youtube_ids
from Work_Mode import TIME_COLUMNS, _append_csv, logged_seconds_by_day, split_at_midnight

'''
YouTube before the freedom cutoff (v1.8). Not a violation: YouTube is simply blocked, like games.

Outside work mode, before Config.FREE_TIME_FROM_HOUR (2 PM), YOUTUBE_MORNING_MINUTES (30) of YouTube a day, both
machines together (enough for one video). YOUTUBE_WARNING_MINUTES (2) before it's used up a popup says so; once
it's used up, YouTube is blocked until 2 PM: the tracker answers the extension's reports with blocked / "youtube"
(url_block_reason, chained after work mode's in Computer_Tracker), and the extension sends the tab to its blocked
page. That happens on the next report: a navigation, a tab switch, or the 30-second heartbeat, so a video that's
playing when the time runs out is stopped within about 30 seconds. After 2 PM YouTube is unlimited again.

What counts: the browser in front with YouTube in its active tab (youtube.com and its subdomains, youtu.be),
except YOUTUBE_NOT_COUNTED_HOSTS (music.youtube.com) and the videos and playlists on the work mode allow list
("YouTube Videos" / "YouTube Playlists"; a video played from an allowed playlist counts as allowed). The allow
list file is re-read when it changes, not snapshotted like work mode's. A YouTube tab playing behind another
window or tab isn't counted (the tracker can't see it; that's fine). During work mode nothing counts here: work
mode's allow list decides.

YouTube time: youtube_time.csv (Work_Mode.TIME_COLUMNS: date,start,end,seconds,session="youtube"), in this
machine's sync folder or data/ with sync off, written when YouTube leaves the front and every
YOUTUBE_TIME_SAVE_SECONDS while it stays. Both machines' logs are summed with time on both at once counted once
(Work_Mode.logged_seconds_by_day). Which warnings were shown is per machine and in memory.
'''

LOCAL_TIME_PATH = os.path.join(DATA_DIR, "youtube", "youtube_time.csv")
TIME_PATH = Sync.own_path(Sync.YOUTUBE_TIME, LOCAL_TIME_PATH)
BLOCK_REASON = "youtube"  # what the extension is told (extension/src/blocked.js)
SESSION = "youtube"
YOUTUBE_HOSTS = ("youtube.com", "youtu.be")
ALLOW_LIST_RECHECK_SECONDS = 10  # the allow list file's modified time is looked at at most this often
LIMIT_SECONDS = YOUTUBE_MORNING_MINUTES * 60
WARN_SECONDS = LIMIT_SECONDS - YOUTUBE_WARNING_MINUTES * 60

_time_cache = {"key": None, "rows": {}, "totals": {}}
_allow = {"mtime": None, "checked": None, "list": None}
_allow_lock = threading.Lock()


def clock(moment):
    return f"{moment.hour % 12 or 12}:{moment.minute:02d} {'AM' if moment.hour < 12 else 'PM'}"


def cutoff(day):
    """The freedom cutoff on `day`: YouTube is limited before it."""
    return datetime.combine(day, dtime(FREE_TIME_FROM_HOUR))


def cutoff_label():
    return clock(cutoff(datetime.now().date()))


def limited(now):
    return now < cutoff(now.date())


def _allow_list():
    """The work mode allow list, re-read when the file changes (looked at every ALLOW_LIST_RECHECK_SECONDS)."""
    with _allow_lock:
        if _allow["checked"] is None or time.monotonic() - _allow["checked"] >= ALLOW_LIST_RECHECK_SECONDS:
            _allow["checked"] = time.monotonic()
            try:
                mtime = os.path.getmtime(WORK_ALLOW_LIST_PATH)
            except OSError:
                mtime = None
            if _allow["list"] is None or mtime != _allow["mtime"]:
                _allow["mtime"], _allow["list"] = mtime, load_allow_list()
        return _allow["list"]


def is_youtube(url):
    """Whether url is a YouTube page that counts (music.youtube.com doesn't)."""
    if not url:
        return False
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    if any(host == h or host.endswith("." + h) for h in YOUTUBE_NOT_COUNTED_HOSTS):
        return False
    return any(host == h or host.endswith("." + h) for h in YOUTUBE_HOSTS)


def counts(url, allow=None):
    """Whether time on url counts against the morning YouTube time: YouTube, and not a video or playlist on the
    allow list."""
    if not is_youtube(url):
        return False
    allow = allow if allow is not None else _allow_list()
    video, playlist = youtube_ids(url)
    return not ((video and video in allow.videos) or (playlist and playlist in allow.playlists))


def seconds_today(now, live=None):
    """Today's YouTube time before the cutoff, on every machine (`live` = (start, now) adds the stretch running
    here)."""
    return logged_seconds_by_day(Sync.YOUTUBE_TIME, LOCAL_TIME_PATH, _time_cache, live).get(now.date(), 0.0)


def block_text():
    """(title, detail) for the extension's blocked page."""
    return (f"No more YouTube until {cutoff_label()}",
            f"Your {YOUTUBE_MORNING_MINUTES} minutes of YouTube before {cutoff_label()} are used up for today. "
            f"Videos and playlists on your allow list still work, and so does YouTube Music. YouTube is back at "
            f"{cutoff_label()}.")


def status(now=None):
    """For the GUI: {"used", "limit", "limited" (before the cutoff), "blocked"} (both machines; finished stretches
    only, so up to YOUTUBE_TIME_SAVE_SECONDS behind)."""
    now = now or datetime.now()
    used = seconds_today(now)
    return {"used": used, "limit": LIMIT_SECONDS, "limited": limited(now),
            "blocked": limited(now) and used >= LIMIT_SECONDS}


def rules_text():
    return (f"YouTube: {YOUTUBE_MORNING_MINUTES} minutes a day before {cutoff_label()} outside work mode (both "
            f"computers together), then it's blocked until {cutoff_label()}. Videos and playlists on your work mode "
            f"allow list and YouTube Music don't count. Not a rule for your friend.")


class YouTubeGuard:
    """The tracker's side: police(foreground info, its URL, now) every poll counts YouTube time and shows the
    warnings; url_block_reason(url, kind) answers the extension (Server.py's URL policy). on_suspend_gap() after the
    machine slept, flush() before exiting."""

    def __init__(self, ui, work):
        self.ui = ui
        self.work = work
        self._lock = threading.Lock()
        self._start = None  # when the YouTube now in front started counting (this run, this machine)
        self._warned = set()
        self._last_error = None

    def _write(self, end):
        start, self._start = self._start, None
        if start is None:
            return
        end = min(end, cutoff(start.date()))  # nothing counts after the cutoff
        if end <= start:
            return
        rows = [[day.isoformat(), s.isoformat(timespec="seconds"), e.isoformat(timespec="seconds"),
                 round((e - s).total_seconds(), 1), SESSION] for day, s, e in split_at_midnight(start, end)]
        try:
            _append_csv(TIME_PATH, TIME_COLUMNS, rows)
        except OSError as e:
            log(f"WARNING: couldn't write YouTube time ({type(e).__name__})")

    def flush(self, now=None):
        with self._lock:
            self._write(now or datetime.now())

    def on_suspend_gap(self, end_time, now):
        with self._lock:
            self._write(end_time)

    def _live(self, now):
        return (self._start, now) if self._start is not None and self._start < now else None

    def police(self, info, url, now):
        try:
            self._police(info, url, now)
        except Exception as e:  # a bug here must never stop the tracker loop
            if self._last_error is None or time.monotonic() - self._last_error >= 600:
                self._last_error = time.monotonic()
                log(f"WARNING: YouTube check failed: {type(e).__name__}: {e}")

    def _police(self, info, url, now):
        watching = (info is not None and is_browser(info.process_name) and limited(now) and counts(url)
                    and not self.work.is_active())
        with self._lock:
            if not watching:
                self._write(now)
                return
            if self._start is None:
                self._start = now
            elif (now - self._start).total_seconds() >= YOUTUBE_TIME_SAVE_SECONDS:
                self._write(now)
                self._start = now
            used = seconds_today(now, self._live(now))
        self._warnings(now, used)

    def _warnings(self, now, used):
        day = now.date().isoformat()
        if used >= LIMIT_SECONDS:
            key, title = f"used-{day}", "YouTube is used up"
            text = (f"Your {YOUTUBE_MORNING_MINUTES} minutes of YouTube before {cutoff_label()} are used up. YouTube "
                    f"will be blocked in this browser within 30 seconds, until {cutoff_label()}.")
        elif used >= WARN_SECONDS:
            left = max(1, round((LIMIT_SECONDS - used) / 60))
            key, title = f"warn-{day}", "YouTube"
            text = (f"{left} minute{'s' if left != 1 else ''} of YouTube left before {cutoff_label()}. Then YouTube "
                    f"is blocked until {cutoff_label()} (your allow list's videos and playlists still work).")
        else:
            return
        if key in self._warned:
            return
        self._warned.add(key)
        log(f"youtube: {key.split('-')[0]} popup shown ({int(used)}s used today)")
        self.ui.call(self.ui.show_message, title, text)

    def url_block_reason(self, url, kind, now=None):
        """Server.py's URL policy (after work mode's): (BLOCK_REASON, title, detail) once today's YouTube time before
        the cutoff is used up, else None. Called on the server's thread."""
        now = now or datetime.now()
        if not limited(now) or not counts(url) or self.work.is_active():
            return None
        with self._lock:
            live = self._live(now)
        if seconds_today(now, live) < LIMIT_SECONDS:
            return None
        return (BLOCK_REASON,) + block_text()
