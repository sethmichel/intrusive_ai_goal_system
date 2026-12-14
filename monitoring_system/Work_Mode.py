import csv
import json
import os
import tempfile
import threading
import traceback
from datetime import date, datetime, time as dtime, timedelta
from urllib.parse import urlparse

import Camera
import Sync
from App_Log import log
from Json_Files import replace_with_retry
from Config import (
    CAMERA_FIX_SECONDS,
    CAMERA_RECHECK_SECONDS,
    CRASH_LOOP_RESTARTS,
    CRASH_LOOP_WINDOW_SECONDS,
    INACTIVITY_SECONDS,
    LOCKDOWN_ENABLED,
    WORK_MODE_ALWAYS_ALLOWED_APPS,
    WORK_MODE_DIR,
    WORK_MODE_ENFORCE,
    WORK_STATE_SAVE_SECONDS,
)
from Tracker import is_browser, is_windows_app, seconds_since_last_input
from Work_Allow_List import AllowList, Learner, load_allow_list

'''
work mode: a session where everything except Windows itself, the allow list (Work_Allow_List.py) and a
few always-allowed apps is blocked, with a timer of how long you actually worked. This module is the
state + rules; it runs inside the tracker process (Computer_Tracker.py calls tick() every poll) and
shows its windows through Tracker_UI.py. The GUI (gui/app.py) talks to it over the tracker's localhost
server (Server.py): status, start, and "stop", which only opens the friction window.

Starting: no confirmation, but the camera must be connected and not covered (Camera.check_camera_ready)
-- it's what the inactivity check relies on. The allow list is read once here and saved with the state,
so edits during work mode (or a kill + restart) don't change what's allowed until the next session.

Stopping: the friction window (60s before "End work mode" unlocks), from the GUI's button or the paused
window's "Quit work mode" (no wait there when the camera found nobody at the computer; a browser pause keeps
it). Nothing else ends a session except an unfixed camera problem or a crash loop.

Surviving restarts: the state is saved to data/work_mode/work_mode_state.json on every change, plus a
"last alive" time every WORK_STATE_SAVE_SECONDS. On start (kill, crash, reboot) a running session
resumes, crediting the time up to "last alive" and nothing while the tracker was down. Exception: if
that's the CRASH_LOOP_RESTARTS-th resume within CRASH_LOOP_WINDOW_SECONDS, something is crashing the
tracker, so work mode ends instead.

Inactivity (only while a session runs and isn't paused):
  1. a focus change (app, window, or the browser's URL) or
  2. keyboard/mouse input (Tracker.seconds_since_last_input) within INACTIVITY_SECONDS means you're there.
  3. Otherwise the camera looks for a face (Camera.detect_presence, up to 10 frames over 10s). Found:
     fine, check again after another INACTIVITY_SECONDS without input. Not found: the timer pauses and the
     idle time since your last activity isn't counted. The paused window offers Resume (timer restarts
     now; the idle time stays uncounted) or Quit work mode. Pausing only stops the timer -- everything
     work mode blocks stays blocked.
  Camera unplugged/busy/covered at step 3: a CAMERA_FIX_SECONDS countdown window, rechecking every
  CAMERA_RECHECK_SECONDS. Fixed: the face check runs again. Not fixed: work mode ends without counting
  the time since your last activity.

The browser extension is required (it's what filters websites): a browser in front whose extension isn't
reporting pauses work mode the same way (Browser_Guard.py calls pause_for_browser), and while that browser is
still running with the problem, work mode can't be started or resumed (set_browser_check).

Time is logged per day, split at midnight (a session from 11pm to 1am is 1h on each day):
  work_mode_time.csv      one row per stretch of counted time: date,start,end,seconds,session
  work_mode_sessions.csv  one row per session: session,start,end,worked_seconds,idle_seconds_not_counted,end_reason
in this machine's sync folder (Sync.py), or data/work_mode/ when sync is off. A day's total is every machine's
time added up, except that time work mode ran on both machines at once counts once (the overlap of their
start-end stretches is taken off).
'''

STATE_PATH = os.path.join(WORK_MODE_DIR, "work_mode_state.json")  # live state: always local
# the time logs are synced (Sync.py): this machine writes its own copy, worked_seconds_by_day() reads every copy
LOCAL_TIME_LOG_PATH = os.path.join(WORK_MODE_DIR, "work_mode_time.csv")
TIME_LOG_PATH = Sync.own_path(Sync.TIME_LOG, LOCAL_TIME_LOG_PATH)
SESSIONS_PATH = Sync.own_path(Sync.SESSIONS, os.path.join(WORK_MODE_DIR, "work_mode_sessions.csv"))
PEER_ROW_TOLERANCE_SECONDS = 2  # another machine's row whose seconds don't match its start/end is half-downloaded
TIME_COLUMNS = ["date", "start", "end", "seconds", "session"]
SESSION_COLUMNS = ["session", "start", "end", "worked_seconds", "idle_seconds_not_counted", "end_reason"]

END_BY_USER = "ended by you"
END_CAMERA = "camera problem not fixed in time"
END_CRASH_LOOP = "tracker kept crashing"

# browser-internal pages are browser chrome, not websites: always allowed in work mode, never learned
BROWSER_INTERNAL_PREFIXES = ("chrome://", "edge://", "brave://", "about:", "chrome-extension://",
                             "extension://", "devtools://", "chrome-search://", "chrome-untrusted://")

LOOPBACK_HOSTS = ("localhost", "::1")

GUI_PID_TTL_SECONDS = 60  # the GUI re-registers its process id with every status poll


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def is_browser_internal(url):
    return bool(url) and url.lower().startswith(BROWSER_INTERNAL_PREFIXES)


def is_loopback(url):
    """A page served by a program on this computer (http://127.0.0.1:<port>/..., localhost): e.g. Google Drive's
    sign-in confirmation. Always allowed in work mode, never learned (v1.7)."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in LOOPBACK_HOSTS or host.startswith("127.")


def _write_json_atomic(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2)
            out.flush()
            os.fsync(out.fileno())
        replace_with_retry(tmp_path, path)
    except BaseException:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def _append_csv(path, columns, rows, tries=10):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    for attempt in range(tries):
        new_file = not os.path.exists(path)
        try:
            with open(path, "a", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                if new_file:
                    writer.writerow(columns)
                writer.writerows(rows)
            return
        except PermissionError:  # Google Drive uploading the file in the sync folder; try again in a moment
            if attempt == tries - 1:
                raise
            threading.Event().wait(0.3)


def split_at_midnight(start, end):
    """[(day, piece_start, piece_end), ...] covering start..end, one piece per calendar day."""
    pieces = []
    while start < end:
        next_midnight = datetime.combine(start.date() + timedelta(days=1), dtime.min)
        piece_end = min(end, next_midnight)
        pieces.append((start.date(), start, piece_end))
        start = piece_end
    return pieces


_time_cache = {"key": None, "rows": {}, "totals": {}}
_time_cache_lock = threading.Lock()  # guards every cache passed to logged_seconds_by_day (work and game time)


def _read_time_log(path, peer):
    """{date: [(start or None, end or None, seconds)]} from one machine's time log. Another machine's rows must
    have a start/end that match their seconds (a half-downloaded last row is skipped)."""
    rows = {}
    try:
        with open(path, "r", newline="", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                try:
                    day = date.fromisoformat(row["date"])
                    seconds = float(row["seconds"])
                except (KeyError, TypeError, ValueError):
                    continue
                start, end = _parse(row.get("start")), _parse(row.get("end"))
                if peer and (start is None or end is None
                             or abs((end - start).total_seconds() - seconds) > PEER_ROW_TOLERANCE_SECONDS):
                    continue
                rows.setdefault(day, []).append((start, end, seconds))
    except (OSError, UnicodeDecodeError, csv.Error):
        if not peer:
            raise
    return rows


def _union_seconds(intervals):
    total, current_start, current_end = 0.0, None, None
    for start, end in sorted(intervals):
        if current_end is None or start > current_end:
            if current_end is not None:
                total += (current_end - current_start).total_seconds()
            current_start, current_end = start, end
        else:
            current_end = max(current_end, end)
    if current_end is not None:
        total += (current_end - current_start).total_seconds()
    return total


def _day_total(by_machine):
    """One day's counted seconds from {machine: [(start, end, seconds)]}: every row's seconds, minus the time
    two machines' stretches overlap (counted once). One machine: exactly its sum, as before sync."""
    total = sum(seconds for rows in by_machine.values() for _, _, seconds in rows)
    if sum(1 for rows in by_machine.values() if rows) < 2:
        return total
    spans = {m: [(s, e) for s, e, _ in rows if s is not None and e is not None and e > s]
             for m, rows in by_machine.items()}
    each = sum(_union_seconds(intervals) for intervals in spans.values())
    together = _union_seconds([span for intervals in spans.values() for span in intervals])
    return max(0.0, total - (each - together))


def worked_seconds_by_day(live=None):
    """{date: seconds} of counted work mode time from every machine's time log (finished stretches only). `live`
    = (start, now) adds this machine's stretch that's still running (WorkMode does). Cached until a file
    changes, so it's cheap to call often."""
    return logged_seconds_by_day(Sync.TIME_LOG, LOCAL_TIME_LOG_PATH, _time_cache, live)


def logged_seconds_by_day(sync_name, local_path, cache, live=None):
    """{date: seconds} from every machine's copy of a time log in TIME_COLUMNS format (work mode time, and game
    time in Games.py): time both machines logged at once counts once. `cache` = {"key", "rows", "totals"}, one
    per log."""
    paths = Sync.all_paths(sync_name, local_path)
    stats = []
    for device, path in paths:
        try:
            stat = os.stat(path)
        except OSError:
            continue
        stats.append((device, path, stat.st_mtime_ns, stat.st_size))
    key = tuple(stats)
    with _time_cache_lock:
        if cache.get("key") != key:
            by_day = {}
            for device, path, _, _ in stats:
                for day, rows in _read_time_log(path, peer=device != Sync.DEVICE).items():
                    by_day.setdefault(day, {})[device] = rows
            cache.update(key=key, rows=by_day, totals={day: _day_total(m) for day, m in by_day.items()})
        totals = dict(cache["totals"])
        if live is not None and live[0] < live[1]:
            for day, start, end in split_at_midnight(*live):
                machines = {m: list(rows) for m, rows in cache["rows"].get(day, {}).items()}
                machines.setdefault(Sync.DEVICE, []).append((start, end, (end - start).total_seconds()))
                totals[day] = _day_total(machines)
        return totals


def session_seconds_since(since, live=None):
    """{(machine, session): counted seconds} of every session's time from `since` on, every machine's log (finished
    stretches) plus `live` = (session, start, now), this machine's stretch that's still running."""
    totals = {}

    def add(device, session, start, end):
        seconds = (end - max(start, since)).total_seconds()
        if seconds > 0:
            totals[(device, session)] = totals.get((device, session), 0.0) + seconds

    for device, path in Sync.all_paths(Sync.TIME_LOG, LOCAL_TIME_LOG_PATH):
        try:
            with open(path, "r", newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    start, end = _parse(row.get("start")), _parse(row.get("end"))
                    try:
                        seconds = float(row["seconds"])
                    except (KeyError, TypeError, ValueError):
                        continue
                    if (start is None or end is None
                            or abs((end - start).total_seconds() - seconds) > PEER_ROW_TOLERANCE_SECONDS):
                        continue  # a half-downloaded last row
                    add(device, row.get("session") or "", start, end)
        except (OSError, UnicodeDecodeError, csv.Error):
            continue
    if live is not None:
        add(Sync.DEVICE, *live)
    return totals


def _load_state():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as f:
            state = json.load(f)
    except FileNotFoundError:
        return {"active": False}
    except (OSError, ValueError):
        log("WARNING: the work mode state file is unreadable, so work mode starts off.")
        return {"active": False}
    return state if isinstance(state, dict) else {"active": False}


class WorkMode:
    """Owned by the tracker loop; every public method is thread-safe (the loop, the server thread,
    the UI thread and the camera-check threads all call in)."""

    def __init__(self, ui):
        self.ui = ui
        self._lock = threading.RLock()
        self._state = _load_state()
        self._allow = AllowList(self._state.get("allow_list"))
        self._learner = Learner()
        self._starting = False        # camera check before starting is running
        self._check_running = False   # presence check (inactivity step 3) is running
        self._camera_problem = None   # dict while the "fix the camera" countdown is up
        self._gui_pids = {}           # GUI process id -> last time it checked in
        self._listener = None         # fn(event, now, idle_since) for "paused" / "resumed" / "ended" (Pomodoro.py)
        self._stop_note = None        # fn() -> extra text for the friction window, or None (Work_Push.py)
        self._browser_check = None    # fn() -> why a browser's extension blocks work mode, or None (Browser_Guard.py)
        self._reset_activity(datetime.now())
        self._last_state_save = datetime.now()

    def set_browser_check(self, fn):
        """fn() returns why work mode can't start or resume (a browser without a working extension is open), or
        None. Browser_Guard.start_problem."""
        self._browser_check = fn

    def set_stop_note(self, fn):
        """fn() returns what else the friction window should say before you end work mode, or None.
        Work_Push.stop_note."""
        self._stop_note = fn

    def _stop_note_text(self):
        """Call without holding the lock: the note's side has its own and calls back in here."""
        if self._stop_note is None:
            return None
        try:
            return self._stop_note()
        except Exception:  # a bug there must never keep work mode from ending
            log(f"WARNING: the end work mode note failed:\n{traceback.format_exc()}")
            return None

    def _browser_problem(self):
        if self._browser_check is None:
            return None
        try:
            return self._browser_check()
        except Exception:  # a bug in the check shouldn't lock you out of work mode
            log(f"WARNING: browser extension check failed:\n{traceback.format_exc()}")
            return None

    def set_listener(self, fn):
        """fn(event, now, idle_since=None) is told when work mode pauses (nobody at the desk since idle_since),
        is resumed from that, or ends (idle_since: where the uncounted time began, if any). Used by Pomodoro.py."""
        self._listener = fn

    def _tell(self, event, now, idle_since=None):
        if self._listener is None:
            return
        try:
            self._listener(event, now, idle_since)
        except Exception:  # the timer must never break work mode
            log(f"WARNING: work mode listener failed:\n{traceback.format_exc()}")

    # ── persistence ──

    def _save(self, now=None):
        self._last_state_save = now or datetime.now()
        try:
            _write_json_atomic(STATE_PATH, self._state)
        except OSError as e:
            log(f"WARNING: couldn't save work mode state: {e}")

    def _reset_activity(self, now):
        self._last_focus_key = None
        self._last_focus_change = now
        self._last_presence_ok = now

    def _close_segment(self, end):
        """Credit the running stretch (segment_start -> end) to the time log, split at midnight.
        Returns the seconds credited."""
        state = self._state
        start = _parse(state.get("segment_start"))
        state["segment_start"] = None
        if start is None or end <= start:
            return 0.0
        rows = [[day.isoformat(), _iso(s), _iso(e), round((e - s).total_seconds(), 1), state.get("session", "")]
                for day, s, e in split_at_midnight(start, end)]
        _append_csv(TIME_LOG_PATH, TIME_COLUMNS, rows)
        seconds = (end - start).total_seconds()
        state["worked_seconds"] = state.get("worked_seconds", 0.0) + seconds
        return seconds

    def _end_session(self, now, reason, close_at=None):
        state = self._state
        segment_start = _parse(state.get("segment_start"))
        uncounted_from = None
        if segment_start:
            end = min(max(close_at or now, segment_start), now)
            self._close_segment(end)
            state["idle_seconds"] = state.get("idle_seconds", 0.0) + (now - end).total_seconds()
            uncounted_from = end if end < now else None
        worked = state.get("worked_seconds", 0.0)
        _append_csv(SESSIONS_PATH, SESSION_COLUMNS, [[
            state.get("session", ""), state.get("session_start", ""), _iso(now),
            round(worked), round(state.get("idle_seconds", 0.0)), reason,
        ]])
        self._state = {"active": False}
        self._allow = AllowList()
        self._camera_problem = None
        self._save(now)
        self.ui.call(self.ui.close_work_mode_windows)
        self.ui.call(self.ui.hide_block_overlay)
        log(f"work mode ended ({reason}); {worked / 60:.0f} min counted this session")
        self._tell("ended", now, uncounted_from)

    # ── startup / clock events from the tracker loop ──

    def startup(self, now):
        """Resume a session that was running when the tracker last stopped (kill, crash, reboot)."""
        with self._lock:
            state = self._state
            if not state.get("active"):
                return
            last_alive = min(_parse(state.get("last_alive")) or now, now)
            if state.get("segment_start"):
                self._close_segment(last_alive)  # nothing is credited for the time the tracker was down
            window_start = now - timedelta(seconds=CRASH_LOOP_WINDOW_SECONDS)
            resumes = [t for t in state.get("resume_starts", []) if (_parse(t) or now) >= window_start]
            resumes.append(_iso(now))
            if len(resumes) >= CRASH_LOOP_RESTARTS:
                self._end_session(last_alive, END_CRASH_LOOP)
                self.ui.call(self.ui.show_message, "Work mode was turned off",
                             f"The tracker restarted {len(resumes)} times in {CRASH_LOOP_WINDOW_SECONDS // 60} "
                             "minutes during work mode, so something is probably crashing it. Work mode didn't "
                             "resume this time. Details are in activity_tracker.log.")
                return
            state["resume_starts"] = resumes
            if not state.get("paused"):
                state["segment_start"] = _iso(now)
            state["last_alive"] = _iso(now)
            self._reset_activity(now)
            self._save(now)
            log(f"work mode resumed after a restart{' (still paused)' if state.get('paused') else ''}")
            if state.get("paused"):
                self.ui.call(self.ui.show_paused, state.get("last_idle_not_counted", 0.0), self.resume,
                             self.quit_from_pause, state.get("pause_reason"))

    def on_suspend_gap(self, end_time, now):
        """The machine slept (or the process froze) from end_time to now: don't count that gap."""
        with self._lock:
            if self._state.get("active") and self._state.get("segment_start"):
                self._close_segment(end_time)
                self._state["segment_start"] = _iso(now)
                self._reset_activity(now)
                self._save(now)

    def checkpoint(self, now):
        """Write the running stretch to the time log up to now (and keep going). At midnight this makes
        yesterday's total final on disk; before a clean exit it credits the session right up to now."""
        with self._lock:
            if self._state.get("active"):
                if self._state.get("segment_start"):
                    self._close_segment(now)
                    self._state["segment_start"] = _iso(now)
                self._state["last_alive"] = _iso(now)
                self._save(now)

    # ── start / stop (from the GUI via Server.py, and from the paused window) ──

    def request_start(self):
        """Returns (accepted, message). The camera check runs in the background; if it fails, the
        tracker shows a window saying why."""
        with self._lock:
            if self._state.get("active"):
                return False, "Work mode is already on."
            if self._starting:
                return False, "Already checking the camera."
        problem = self._browser_problem()  # outside the lock: it takes a process list
        if problem:
            log("work mode didn't start: a browser's extension isn't working")
            return False, f"Work mode can't start: {problem}"
        with self._lock:
            if self._state.get("active") or self._starting:
                return False, "Work mode is already on."
            self._starting = True
        threading.Thread(target=self._start_after_camera_check, name="work-mode-start", daemon=True).start()
        return True, "Checking the camera..."

    def _start_after_camera_check(self):
        try:
            result = Camera.check_camera_ready()
        except Exception:
            log(f"camera check crashed:\n{traceback.format_exc()}")
            result = Camera.NO_CAMERA
        with self._lock:
            try:
                if result != Camera.OK:
                    log(f"work mode didn't start: camera {result}")
                    self.ui.call(self.ui.show_message, "Work mode didn't start",
                                 f"{Camera.PROBLEM_TEXT[result]}\n\nWork mode needs a working, uncovered camera "
                                 "to check that you're at the computer. Fix it and try again.")
                elif not self._state.get("active"):
                    self._activate(datetime.now())
            finally:
                self._starting = False

    def _activate(self, now):
        allow = load_allow_list()
        self._state = {
            "active": True,
            "session": _iso(now),
            "session_start": _iso(now),
            "segment_start": _iso(now),
            "paused": False,
            "worked_seconds": 0.0,
            "idle_seconds": 0.0,
            "allow_list": allow.raw,  # the snapshot this session uses, even across restarts
            "resume_starts": [],
            "last_alive": _iso(now),
        }
        self._allow = allow
        self._camera_problem = None
        self._reset_activity(now)
        self._save(now)
        mode = "enforcing the allow list" if WORK_MODE_ENFORCE else "learning mode: nothing new is blocked"
        log(f"work mode started ({mode})")
        if WORK_MODE_ENFORCE and allow.is_empty():
            self.ui.call(self.ui.show_message, "Work mode: the allow list is empty",
                         "Only Windows itself and the browsers' new tab pages are allowed this session.")

    def request_stop(self):
        """Open the friction window (the only way a user ends work mode). Returns (accepted, message)."""
        with self._lock:
            if not self._state.get("active"):
                return False, "Work mode is off."
            now = datetime.now()
            today_seconds, session_seconds = self._today_seconds(now), self._session_seconds(now)
        self.ui.call(self.ui.show_friction, today_seconds, session_seconds, self.confirm_stop, None,
                     self._stop_note_text())
        return True, ""

    def confirm_stop(self):
        """The friction window's confirm button (it only unlocks after WORK_MODE_STOP_DELAY_SECONDS)."""
        with self._lock:
            if self._state.get("active"):
                self._end_session(datetime.now(), END_BY_USER)

    def _paused_for_inactivity(self):
        state = self._state
        return bool(state.get("active") and state.get("paused") and not state.get("pause_reason"))

    def quit_from_pause(self):
        """The paused window's "Quit work mode": when the camera found nobody at the computer, the friction
        window opens without its wait (you already left, there's nothing to cool off from). A pause caused by a
        browser keeps the normal wait."""
        with self._lock:
            if not self._paused_for_inactivity():
                skip_wait = False
            else:
                skip_wait = True
                now = datetime.now()
                today_seconds, session_seconds = self._today_seconds(now), self._session_seconds(now)
        if not skip_wait:
            return self.request_stop()
        self.ui.call(self.ui.show_friction, today_seconds, session_seconds, self._confirm_stop_from_pause, 0,
                     self._stop_note_text())
        return True, ""

    def _confirm_stop_from_pause(self):
        """The no-wait friction window's confirm: only ends work mode if it's still paused for inactivity
        (Resume was clicked meanwhile → the normal friction window with its wait opens instead)."""
        with self._lock:
            if self._paused_for_inactivity():
                self._end_session(datetime.now(), END_BY_USER)
                return
            still_active = bool(self._state.get("active"))
        if still_active:
            self.request_stop()

    def resume(self):
        """The paused window's Resume: the timer restarts now (idle time already dropped stays dropped)."""
        problem = self._browser_problem()
        if problem:
            self.ui.call(self.ui.show_message, "Work mode stays paused", problem)
            return
        with self._lock:
            state = self._state
            if not state.get("active") or not state.get("paused"):
                return
            now = datetime.now()
            state["paused"] = False
            state.pop("pause_reason", None)
            state["segment_start"] = _iso(now)
            self._reset_activity(now)
            self._save(now)
            log("work mode resumed")
            self._tell("resumed", now)
        self.ui.call(self.ui.close_paused)

    # ── every poll ──

    def tick(self, now, focus_key):
        """focus_key changes whenever the focused window or the browser's URL does (inactivity step 1)."""
        with self._lock:
            state = self._state
            if not state.get("active"):
                return
            if focus_key != self._last_focus_key:
                self._last_focus_key = focus_key
                self._last_focus_change = now
            if (now - self._last_state_save).total_seconds() >= WORK_STATE_SAVE_SECONDS:
                state["last_alive"] = _iso(now)
                self._save(now)
            if self._camera_problem is not None:
                self._tick_camera_problem(now)
                return
            if state.get("paused") or self._check_running:
                return
            idle_since = self._idle_since(now)
            if (now - idle_since).total_seconds() >= INACTIVITY_SECONDS:
                self._start_presence_check(now, idle_since)

    def _idle_since(self, now):
        """The last moment anything showed you were there."""
        last_input = now - timedelta(seconds=seconds_since_last_input())
        candidates = [last_input, self._last_focus_change, self._last_presence_ok]
        segment_start = _parse(self._state.get("segment_start"))
        if segment_start:
            candidates.append(segment_start)
        return min(max(candidates), now)

    def _start_presence_check(self, now, idle_since):
        self._check_running = True
        threading.Thread(target=self._run_presence_check, args=(self._state.get("session"), now, idle_since),
                         name="presence-check", daemon=True).start()

    def _run_presence_check(self, session, started, idle_since):
        try:
            result = Camera.detect_presence()
        except Exception:
            # a bug here shouldn't cost you work time: treat it as "someone's there" and log it
            log(f"presence check crashed:\n{traceback.format_exc()}")
            result = Camera.PRESENT
        with self._lock:
            self._check_running = False
            state = self._state
            if not state.get("active") or state.get("session") != session or state.get("paused"):
                return
            now = datetime.now()
            if result == Camera.PRESENT or seconds_since_last_input() < (now - started).total_seconds():
                # a face, or someone touched the keyboard/mouse while the camera was looking
                self._last_presence_ok = now
                return
            log(f"inactivity check: {result}")
            if result == Camera.ABSENT:
                self._pause(idle_since, now)
            else:
                self._start_camera_problem(result, idle_since, now)

    def _pause(self, idle_since, now):
        state = self._state
        segment_start = _parse(state.get("segment_start"))
        not_counted = 0.0
        if segment_start:
            stop_at = min(max(idle_since, segment_start), now)
            self._close_segment(stop_at)
            not_counted = (now - stop_at).total_seconds()
        state["idle_seconds"] = state.get("idle_seconds", 0.0) + not_counted
        state["paused"] = True
        state["last_idle_not_counted"] = not_counted
        state.pop("pause_reason", None)
        self._save(now)
        log(f"work mode paused: nobody at the computer ({not_counted / 60:.1f} idle min not counted)")
        self._tell("paused", now, now - timedelta(seconds=not_counted))
        self.ui.call(self.ui.show_paused, not_counted, self.resume, self.quit_from_pause)

    def pause_for_browser(self, reason):
        """A browser in front without a working extension (Browser_Guard.py, every poll while it lasts): pause the
        timer (nothing idle to drop) with reason in the paused window. True while work mode is on, so the caller
        knows the paused window is already telling you; False when work mode is off."""
        with self._lock:
            state = self._state
            if not state.get("active"):
                return False
            if state.get("paused") and state.get("pause_reason") == reason:
                return True
            now = datetime.now()
            was_paused = state.get("paused")
            if not was_paused:
                if state.get("segment_start"):
                    self._close_segment(now)
                state["paused"] = True
                state["last_idle_not_counted"] = 0.0
            state["pause_reason"] = reason
            self._save(now)
            log("work mode paused: a browser's extension isn't working")
            if not was_paused:
                self._tell("paused", now, now)
        self.ui.call(self.ui.show_paused, 0.0, self.resume, self.quit_from_pause, reason)
        return True

    # ── camera problem during work mode ──

    def _start_camera_problem(self, kind, idle_since, now):
        deadline = now + timedelta(seconds=CAMERA_FIX_SECONDS)
        self._camera_problem = {
            "kind": kind, "idle_since": idle_since, "deadline": deadline, "checking": False,
            "next_check": now + timedelta(seconds=CAMERA_RECHECK_SECONDS), "session": self._state.get("session"),
        }
        log(f"work mode camera problem: {kind}")
        self.ui.call(self.ui.show_camera_problem, Camera.PROBLEM_TEXT[kind], deadline, self.check_camera_now)

    def check_camera_now(self):
        """The camera window's "Check now" button."""
        with self._lock:
            if self._camera_problem is not None:
                self._camera_problem["next_check"] = datetime.now()

    def _tick_camera_problem(self, now):
        problem = self._camera_problem
        if problem["checking"]:
            return
        if now >= problem["deadline"]:
            self._end_session(now, END_CAMERA, close_at=problem["idle_since"])
            self.ui.call(self.ui.show_message, "Work mode ended",
                         f"The camera wasn't fixed within {CAMERA_FIX_SECONDS // 60} minutes, so work mode "
                         "ended. The time since you were last active wasn't counted.")
            return
        if now >= problem["next_check"]:
            problem["checking"] = True
            threading.Thread(target=self._recheck_camera, args=(problem,), name="camera-recheck",
                             daemon=True).start()

    def _recheck_camera(self, problem):
        try:
            result = Camera.check_camera_ready()
        except Exception:
            log(f"camera recheck crashed:\n{traceback.format_exc()}")
            result = Camera.NO_CAMERA
        with self._lock:
            if self._camera_problem is not problem or not self._state.get("active"):
                return
            problem["checking"] = False
            now = datetime.now()
            if result == Camera.OK:
                log("work mode camera problem fixed")
                self._camera_problem = None
                self.ui.call(self.ui.close_camera_problem)
                self._start_presence_check(now, problem["idle_since"])  # same idle stretch, camera works now
                return
            problem["kind"] = result
            problem["next_check"] = now + timedelta(seconds=CAMERA_RECHECK_SECONDS)
            self.ui.call(self.ui.update_camera_problem, Camera.PROBLEM_TEXT[result])

    # ── what's allowed ──

    def register_gui_pid(self, pid):
        with self._lock:
            self._gui_pids[pid] = datetime.now()

    def is_own_window(self, info):
        """The tracker's own windows (overlay, popups) or the GUI: never blocked, never learned."""
        if info is None:
            return False
        if info.pid == os.getpid():
            return True
        with self._lock:
            seen = self._gui_pids.get(info.pid)
        return seen is not None and (datetime.now() - seen).total_seconds() < GUI_PID_TTL_SECONDS

    def _always_allowed(self, info):
        return (self.is_own_window(info) or is_windows_app(info.exe_path)
                or info.process_name in WORK_MODE_ALWAYS_ALLOWED_APPS or is_browser(info.process_name))

    def app_block_reason(self, info):
        """"work_mode" if work mode should block the focused app, else None."""
        if info is None:
            return None
        with self._lock:
            if not self._state.get("active") or not WORK_MODE_ENFORCE:
                return None
            allow = self._allow
        if self._always_allowed(info) or allow.allows_app(info.process_name):
            return None
        return "work_mode"

    def observe_app(self, info):
        """Learning mode: remember the focused app for the allow list."""
        if info is None or WORK_MODE_ENFORCE:
            return
        with self._lock:
            if not self._state.get("active"):
                return
        if not self._always_allowed(info):
            self._learner.record_app(info.process_name, info.exe_path)

    def url_block_reason(self, url, kind):
        """Called by Server.py for every URL the extension reports (after the blocked-content check).
        "work_mode" if work mode blocks it, else None. In learning mode, navigations get learned."""
        with self._lock:
            if not self._state.get("active"):
                return None
            allow = self._allow
        if is_browser_internal(url) or is_loopback(url):
            return None
        if not WORK_MODE_ENFORCE:
            if kind == "nav":
                self._learner.record_url(url)
            return None
        return None if allow.allows_url(url) else "work_mode"

    # ── status for the GUI ──

    def _today_seconds(self, now):
        """Today's counted time on every machine, the stretch running here included."""
        start = _parse(self._state.get("segment_start"))
        live = (max(start, datetime.combine(now.date(), dtime.min)), now) if start else None
        return worked_seconds_by_day(live).get(now.date(), 0.0)

    def _session_seconds(self, now):
        if not self._state.get("active"):
            return 0.0
        total = self._state.get("worked_seconds", 0.0)
        start = _parse(self._state.get("segment_start"))
        if start:
            total += max(0.0, (now - start).total_seconds())
        return total

    def is_active(self):
        """On, or starting (its camera check is running)."""
        with self._lock:
            return bool(self._state.get("active")) or self._starting

    def current_session(self):
        """The running session's id (paused included), or None."""
        with self._lock:
            return self._state.get("session") if self._state.get("active") else None

    def live_stretch(self, now):
        """(session, start, now) of the counted stretch running right now, or None (off or paused)."""
        with self._lock:
            start = _parse(self._state.get("segment_start")) if self._state.get("active") else None
            return (self._state.get("session", ""), start, now) if start else None

    def status(self):
        now = datetime.now()
        with self._lock:
            state = self._state
            return {
                "active": bool(state.get("active")),
                "paused": bool(state.get("paused")),
                "starting": self._starting,
                "camera_problem": self._camera_problem["kind"] if self._camera_problem else None,
                "enforce": WORK_MODE_ENFORCE,
                "lockdown": LOCKDOWN_ENABLED,
                "today_seconds": round(self._today_seconds(now)),
                "session_seconds": round(self._session_seconds(now)),
                "tracker_pid": os.getpid(),
            }
