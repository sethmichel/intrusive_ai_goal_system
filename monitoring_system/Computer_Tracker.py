import os
import time
import traceback
from datetime import datetime, date, timedelta

from Tracker import (
    get_foreground_info,
    is_browser,
    is_new_tab_url,
    NEW_TAB_LABEL,
    acquire_single_instance_lock,
)
from Server import start_server, get_latest_url, pop_blocked_hit, set_control, set_pomodoro, set_url_policy
from Storage import (
    ensure_summary_dir,
    ensure_daily_csv,
    get_daily_csv_path,
    write_daily_row,
    extract_website,
    summarize_daily_csv,
    check_and_summarize_old_dailies,
)
from Config import (
    ACCOUNTABILITY_CHECK_SECONDS,
    POLL_INTERVAL,
    SERVER_HOST,
    SUSPEND_GAP_SECONDS,
    SUMMARY_IGNORED_APPS,
)
import Run_Guard
import Sync
from Accountability import Accountability
from Api_Sync import ApiSync
from App_Log import log
from Browser_Guard import BrowserGuard
from Games import GameGuard
from Pomodoro import Pomodoro
from Push_Notifier import BlockedContentNotifier
from Tracker_UI import TrackerUI
from Work_Mode import WorkMode
from Work_Push import WorkPush
from YouTube import YouTubeGuard

'''
main entry point/orchestrator. It runs the polling loop: checks the active window every 3s, detects app/browser switches,
writes activity rows to the daily CSV, handles midnight rollover, and starts the local server.

Every poll it also enforces blocking (police()): the full-screen block overlay over a blocked app (the blocked-content
list always; work mode's allow list while work mode enforces it), work mode learning, the browser tamper check
(Browser_Guard.py), work mode's timer/inactivity tick (Work_Mode.py), and (v1.8) the morning YouTube time
(YouTube.py: counted here, blocked through the extension's server, after work mode's own URL rules), and the
morning's push to enter work mode (Work_Push.py). Its windows live on their own Tk thread (Tracker_UI.py).

v1.6 accountability: at start, Run_Guard judges how the last run ended (killed outside an update window = a
violation) and keeps this run's record + heartbeat; a crash or Ctrl+C is written to it before exiting. Every
poll, Accountability.poll() picks up update window requests; at start, after midnight and every
ACCOUNTABILITY_CHECK_SECONDS, Accountability.run() judges finished days and deadlines (work goals, photo checks,
long-term goal), shows the photo check / subgoal popups, and sends the friend's 9 AM report (background thread).
Two-machine sync (Sync.py): at start, the first time sync is on, this machine's data is copied into the sync
folder; a start or a wake-up from sleep begins the startup wait before this machine judges or sends anything.

Every time a session ends (focus change, suspend, midnight, lock, quit) the finished duration is
also pushed to the Pi API via Api_Sync (offline-queued if the Pi is unreachable). The CSVs remain
the local raw log; the server's activity_daily table is the canonical shared copy.
'''

BLOCKED_APP_TEXT = ("Blocked content", "This app is on your blocked list.")
WORK_MODE_BLOCK_DETAIL = ("Work mode only allows apps on your allow list. If you need this one for work, add it to "
                          "the allow list while work mode is off.")

_work_mode = None  # the running WorkMode, for save_before_exit()
_games = None  # the running GameGuard, for save_before_exit()
_youtube = None  # the running YouTubeGuard, for save_before_exit()


def save_before_exit():
    """Called on Ctrl+C in a terminal run, so a running work mode session is credited up to now rather
    than up to its last periodic save. (The tray has no Quit; ending it relies on the periodic save, and
    outside an update window ending it is a violation -- see Run_Guard.py.)"""
    if _work_mode is not None:
        _work_mode.checkpoint(datetime.now())
    if _games is not None:
        _games.flush()
    if _youtube is not None:
        _youtube.flush()


def _end_session(daily_csv, now, app_label=""):
    """Write an end-marker row so the previous activity gets a correct duration."""
    write_daily_row(daily_csv, now.isoformat(), app_label, "")


def main():
    global _work_mode, _games, _youtube
    lock = acquire_single_instance_lock()
    if lock is None:
        print("Another tracker instance is already running; exiting.")
        return

    # two-machine sync: the first start with it on copies this machine's data into the sync folder (Sync.py);
    # before anything reads or writes the synced files
    log(f"this machine: {Sync.describe()}")
    try:
        Sync.migrate()
    except Exception:
        log(f"WARNING: sync: copying the local data into the sync folder failed:\n{traceback.format_exc()}")
    Sync.mark_started(datetime.now())  # wait for the other machine's newest files before judging

    ensure_summary_dir()
    check_and_summarize_old_dailies()

    current_date = date.today()
    daily_csv = ensure_daily_csv(current_date)

    ui = TrackerUI()
    ui.start()
    work = _work_mode = WorkMode(ui)
    # v1.8: outside work mode, YouTube before the freedom cutoff is limited (YouTube.py); work mode's rules come first
    youtube = _youtube = YouTubeGuard(ui, work)
    set_url_policy(lambda url, kind: work.url_block_reason(url, kind) or youtube.url_block_reason(url, kind))
    set_control(work)
    pomodoro = Pomodoro(ui)  # v1.7: the GUI's timer runs here, so it rings with the GUI closed (Pomodoro.py)
    work.set_listener(pomodoro.on_work_mode)
    set_pomodoro(pomodoro)

    push = WorkPush(ui, work)  # v1.8: popups until this morning's first 30-minute work mode session (Work_Push.py)
    work.set_stop_note(push.stop_note)

    server, port = start_server()
    print(f"Tracking started. Extension server on {SERVER_HOST}:{port}")

    work.startup(datetime.now())  # resumes a work mode session the last run left on
    games = _games = GameGuard(ui)  # v1.7: game time limits + the hours games are blocked (Games.py)
    accountability = Accountability(ui, work)
    Run_Guard.start()  # how did the last run end? (may record a violation) + this run's heartbeat
    accountability.flush_popups()
    accountability.run()
    last_goal_check = time.monotonic()
    # the extension is required: a browser without it pauses work mode, keeps it from starting, and warns
    # (with lockdown, the browser is also closed) -- Browser_Guard.py
    guard = BrowserGuard(ui, work)
    work.set_browser_check(guard.start_problem)

    current_app = None
    current_url = ""
    last_poll_time = datetime.now()
    session_start = None
    sync = ApiSync()
    blocked = BlockedContentNotifier()

    def police(info, now):
        """Every poll, before any tracking: block overlay, work mode learning, tamper check, work mode tick."""
        own = work.is_own_window(info)
        text = None
        if info is not None and not own:
            if not is_browser(info.process_name) and blocked.is_blocked_app(info.process_name):
                text = BLOCKED_APP_TEXT
                games.police(None, now)  # not counted as game time
            elif work.app_block_reason(info):
                text = (f"Not allowed in work mode: {info.process_name}", WORK_MODE_BLOCK_DETAIL)
                games.police(None, now)
            elif (game_text := games.police(info, now)) is not None:
                text = game_text  # a game, blocked (a blocked hour, or a limit reached)
            else:
                work.observe_app(info)
        else:
            games.police(None, now)  # nothing / the tracker's own window in front: no game time
        if text:
            ui.call(ui.show_block_overlay, *text)
        elif info is not None and not own:
            ui.call(ui.hide_block_overlay)  # moved on to an allowed app
        guard.check(info)
        url = get_latest_url(info.process_name) if info is not None and is_browser(info.process_name) else None
        work.tick(now, (info.hwnd if info else None, url))
        youtube.police(None if own else info, url, now)
        pomodoro.tick(now)
        push.tick(now)

    def sync_session_end(end_time):
        """Push the just-finished session's duration to the Pi API. Mirrors the
        summarizer's bucketing exactly: browsers -> ('', website), native apps
        -> (app, ''), OS chrome and blank tabs skipped. Bucketed under the day
        the session STARTED (midnight rollover closes sessions within seconds
        of 00:00, so spillover is negligible)."""
        if current_app is None or session_start is None:
            return
        duration = (end_time - session_start).total_seconds()
        if duration <= 0:
            return
        day = session_start.date().isoformat()
        if is_browser(current_app):
            website = extract_website(current_url)
            if website:
                sync.enqueue(day, "", website, duration, current_url)
        elif current_app.lower() not in SUMMARY_IGNORED_APPS:
            sync.enqueue(day, current_app, "", duration, None)

    try:
        while True:
            now = datetime.now()

            # ── suspend/resume detection ──
            # If far more wall-clock time elapsed than our poll interval, the
            # machine was almost certainly suspended (sleep/hibernate) or the
            # process was frozen. Don't credit that whole gap to whatever had
            # focus -- close the prior session at the last time we know it was
            # actually active (~one interval past the last poll) instead. This
            # runs before the midnight check so a sleep across midnight closes
            # out into the correct (old) day's CSV.
            if (now - last_poll_time).total_seconds() > SUSPEND_GAP_SECONDS:
                end_time = last_poll_time + timedelta(seconds=POLL_INTERVAL)
                if current_app is not None:
                    sync_session_end(end_time)
                    _end_session(daily_csv, end_time)
                    current_app = None
                    current_url = ""
                    session_start = None
                work.on_suspend_gap(end_time, now)
                games.on_suspend_gap(end_time, now)
                youtube.on_suspend_gap(end_time, now)
                guard.on_resume()
                Sync.mark_started(now)  # Drive needs a moment to catch up after sleep, like after a start
                accountability.on_resume(now)  # woke up for the wake-up alarm (Alarm.py)? then stay awake
                # an accountability run right away: if the PC woke itself up for the friend's report, it has to
                # ask Windows to stay awake within ~2 minutes (Report_Wake.py)
                last_goal_check = time.monotonic() - ACCOUNTABILITY_CHECK_SECONDS
            last_poll_time = now

            # ── midnight rollover ──
            if now.date() != current_date:
                if current_app is not None:
                    sync_session_end(now)
                    _end_session(daily_csv, now)
                old_path = daily_csv
                old_date = current_date
                if os.path.exists(old_path):
                    summarize_daily_csv(old_date, old_path)
                current_date = now.date()
                daily_csv = ensure_daily_csv(current_date)
                current_app = None
                current_url = ""
                session_start = None
                work.checkpoint(now)  # yesterday's work mode time is final on disk before it's judged
                accountability.run()
                last_goal_check = time.monotonic()
            elif time.monotonic() - last_goal_check >= ACCOUNTABILITY_CHECK_SECONDS:
                accountability.run()  # deadlines, finished days, the friend's 9 AM report
                last_goal_check = time.monotonic()
            accountability.poll(now)  # `UPDATE_WINDOW.py` requests

            # ── blocked site the extension already redirected away from ──
            # (usually gone before this poll could see it, so notify from the server's record)
            blocked_hit = pop_blocked_hit()
            if blocked_hit:
                blocked.check("", blocked_hit)

            # ── poll active window ──
            info = get_foreground_info()
            police(info, now)
            process_name = info.process_name if info else None

            if not process_name:
                blocked.check("", "")
                if current_app is not None:
                    sync_session_end(now)
                    _end_session(daily_csv, now)
                    current_app = None
                    current_url = ""
                    session_start = None
                time.sleep(POLL_INTERVAL)
                continue

            # ── browser handling ──
            if is_browser(process_name):
                url = get_latest_url(process_name)

                if url is None:  # its extension hasn't reported yet (police()'s guard warns if it never does)
                    blocked.check("", "")
                    if current_app is not None:
                        sync_session_end(now)
                        _end_session(daily_csv, now)
                        current_app = None
                        current_url = ""
                        session_start = None
                    time.sleep(POLL_INTERVAL)
                    continue

                if is_new_tab_url(url):
                    blocked.check("", "")
                    if current_app is not None:
                        sync_session_end(now)
                        _end_session(daily_csv, now, app_label=NEW_TAB_LABEL)
                        current_app = None
                        current_url = ""
                        session_start = None
                    time.sleep(POLL_INTERVAL)
                    continue

                new_app = process_name
                new_url = url
            else:
                new_app = process_name
                new_url = ""

            # ── detect activity change (compare by domain for browsers) ──
            new_site = extract_website(new_url)
            blocked.check(new_app, new_site)  # every poll, so it can re-notify while you stay on it
            cur_site = extract_website(current_url)
            if new_app == current_app and new_site == cur_site:
                time.sleep(POLL_INTERVAL)
                continue

            # ── record new activity ──
            sync_session_end(now)  # the new row is what ends the previous session
            write_daily_row(daily_csv, now.isoformat(), new_app, new_url)
            label = new_site if new_site else new_app
            #print(f"[{now.strftime('%H:%M:%S')}] {label}") # prints each activity to the terminal for debugging
            current_app = new_app
            current_url = new_url
            session_start = now

            time.sleep(POLL_INTERVAL)

    except KeyboardInterrupt:
        if current_app is not None:
            end_time = datetime.now()
            sync_session_end(end_time)
            _end_session(daily_csv, end_time)
        save_before_exit()
        # a quit like any other: judged at the next start (fine inside an update window)
        Run_Guard.record_exit(Run_Guard.CLEAN, "Ctrl+C in a terminal run")
        print("\nTracking stopped.")
    except Exception:
        Run_Guard.record_exit(Run_Guard.CRASH, traceback.format_exc().strip().splitlines()[-1])
        raise
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
