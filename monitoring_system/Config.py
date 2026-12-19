import os

from Device import DEVICE, DEVICE_REASON, IS_LAPTOP  # noqa: F401 (DEVICE*: re-exported for the startup log)

'''
central place for constants shared across the tracker: server port/host, poll interval,
data directory layout, secrets file paths, and the work mode / lockdown settings.

The same code runs on the desktop PC and the laptop. Device.py decides which one this is once at startup;
the few settings that differ per machine are in "this machine" below, everything else is shared.
'''

# ── this machine: laptop or desktop PC (Device.py; see design_docs/how_laptops_work.md) ──
# lockdown per machine (what it does: the "lockdown" section below)
LOCKDOWN_ON_PC = True
LOCKDOWN_ON_LAPTOP = True
# kill detection counts only the time the PC was awake (Run_Guard.py): needed on a laptop, whose Modern Standby
# freezes the tracker while Windows keeps logging events. The desktop keeps the rules it was tested with.
SLEEP_AWARE_KILL_DETECTION = IS_LAPTOP
# two-machine sync (Sync.py): which key of the file-locations file (in Secrets, see "sync" below) holds this
# machine's Google Drive folder
SYNC_LOCATION_KEY = "activity_tracker_sync_file_laptop" if IS_LAPTOP else "activity_tracker_sync_file_pc"
# the first start with sync on copies this machine's existing local data into the sync folder. Only the PC's
# data is real; the laptop's local files were test runs, so they're never put in the shared pool
SYNC_MIGRATE_LOCAL_DATA = not IS_LAPTOP
# the wake-up alarm (Alarm.py, v1.8) wakes this machine from sleep and puts it back: the PC only
ALARM_WAKES_THIS_MACHINE = not IS_LAPTOP

# ── server ──
SERVER_HOST = "127.0.0.1"
SERVER_PORT = 7834

# ── polling ──
POLL_INTERVAL = 3  # seconds between foreground-window checks
SUSPEND_GAP_SECONDS = 30  # wall-clock gap between polls above this => machine was suspended/frozen

# ── summary filtering ──
# Windows processes that still get logged to the daily CSV like any other app, but are
# excluded from the monthly Summarized_Activities_*.csv files because they're OS chrome, not real activity.
SUMMARY_IGNORED_APPS = frozenset({
    "lockapp.exe",
    "searchhost.exe",
    "explorer.exe",
})

# ── paths ──
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(BASE_DIR)
# ACTIVITY_TRACKER_DATA_DIR points data/ and the log file somewhere else -- for testing only, so a test
# run never touches the real logs, work mode state, or goals
_DATA_OVERRIDE = os.environ.get("ACTIVITY_TRACKER_DATA_DIR")
DATA_DIR = _DATA_OVERRIDE or os.path.join(BASE_DIR, "data")
DAILY_LOGS_DIR = os.path.join(DATA_DIR, "daily_activity_logs")
# one summary file per calendar month: Summarized_Activities_<MM>_<YYYY>.csv
SUMMARY_DIR = os.path.join(DATA_DIR, "monthly_summaries")
# display names + categories for raw process names, applied only when the GUI reads summaries
CATEGORIZING_ITEMS_PATH = os.path.join(DATA_DIR, "Categorizing_Items.json")
# work mode state, session/segment logs, work goals + free passes (Work_Mode.py, Work_Goals.py)
WORK_MODE_DIR = os.path.join(DATA_DIR, "work_mode")
# violations waiting for the friend's 9 AM report, run records (kill detection), update windows
# (Violations.py, Run_Guard.py, Update_Window.py)
ACCOUNTABILITY_DIR = os.path.join(DATA_DIR, "accountability")
# photo checks with sync off, and (always, never synced) photos waiting for Claude (Photo_Checks.py, v1.8)
PHOTO_CHECK_DIR = os.path.join(DATA_DIR, "photo_checks")
# Oura ring data and gym sessions with sync off, and (always, never synced) when the last import ran (Oura_Data.py)
HEALTH_DIR = os.path.join(DATA_DIR, "health")
# the one log file for the whole program (tray, tracker, GUI), at the repo root -- see App_Log.py
LOG_PATH = (os.path.join(_DATA_OVERRIDE, "activity_tracker.log") if _DATA_OVERRIDE
            else os.path.join(REPO_DIR, "activity_tracker.log"))
# YuNet face detector (OpenCV model zoo, MIT license) used by Camera.py
YUNET_MODEL_PATH = os.path.join(BASE_DIR, "models", "face_detection_yunet_2023mar.onnx")

# ── secrets (outside the repo, never copied into it) ──
# Every personal/secret file lives in one folder outside the repo, two levels up from it:
# <repo>/../../Secrets (the repo is Documents/work_code/activity_tracker, so Documents/Secrets).
# ACTIVITY_TRACKER_SECRETS_DIR overrides it (testing with fake files, or another machine's layout).
# Every file in it ends in _SECRETS.
SECRETS_DIR = (os.environ.get("ACTIVITY_TRACKER_SECRETS_DIR")
               or os.path.normpath(os.path.join(REPO_DIR, "..", "..", "Secrets")))
# Pushover credentials ("USER_KEY = ..." / "API_TOKEN = ..." lines), see Push_Notifier.py
PUSH_SECRETS_PATH = os.path.join(SECRETS_DIR, "Push_Notification_SECRETS.txt")
# the blocked-content list is treated like an API key -- read it only through Blocked_Content.py
BLOCKED_CONTENT_PATH = os.path.join(SECRETS_DIR, "activity_tracker_blocked_content_SECRETS.json")
# what work mode allows (see Work_Allow_List.py for the format); also personal, so it lives here too
WORK_ALLOW_LIST_PATH = os.path.join(SECRETS_DIR, "activity_tracker_work_mode_allow_list_SECRETS.json")
# Discord bot token, the friend's user id and your own words for each kind of violation, see Discord_Notifier.py
DISCORD_INFO_PATH = os.path.join(SECRETS_DIR, "activity_tracker_discord_info_SECRETS.json")
# long-term goals and their subgoals: names, dates, everything (Long_Term_Goals.py). Goals are secret like API
# keys: code and docs only ever say goal 1 / subgoal, never what they are about
GOALS_SECRETS_PATH = os.path.join(SECRETS_DIR, "activity_tracker_goals_SECRETS.json")
# the Claude API key (just the key on one line), used to check photo checks' photos and subgoal proof (Claude_Vision.py)
CLAUDE_API_KEY_PATH = os.path.join(SECRETS_DIR, "claude_api_key_SECRETS.txt")
# Oura (Oura.py): the app's client_id / client_secret / redirect_uri, and the login tokens Oura.py saves itself.
# The tokens are the PC's only: never copy that file to the laptop (each refresh token works once)
OURA_APP_PATH = os.path.join(SECRETS_DIR, "Oura_SECRETS.json")
OURA_TOKENS_PATH = os.path.join(SECRETS_DIR, "Oura_tokens_SECRETS.json")
# where each machine's Google Drive folders are ({"<key>": "<folder>"}, more keys may be added), see Sync.py.
# The Secrets folder isn't synced, so each machine needs its own copy
SYNC_FILE_LOCATIONS_PATH = os.path.join(SECRETS_DIR, "file_locations.json")
# its name before v1.7 (still read if the new one isn't there, e.g. a machine not renamed yet)
SYNC_FILE_LOCATIONS_OLD_PATH = os.path.join(SECRETS_DIR, "file_locations.json.txt")

# ── two-machine sync (Sync.py, Sync_Checks.py): the PC and the laptop act as one machine through a Google Drive
# folder. Each machine writes only its own subfolder (pc/ or laptop/) and reads both ──
SYNC_FOLDER_NAME = "activity_tracker_sync"  # the folder inside "My Drive" (added if the location is My Drive itself)
SYNC_STATUS_SECONDS = 300  # how often this machine writes "still alive" to its status.json in the sync folder
PEER_ALIVE_FRESH_SECONDS = 600  # the PC counts as running (and so sends the 9 AM report) if it wrote that this recently
# a machine that just started or woke up waits this long before judging or sending the report, so the other
# machine's newest files (and its "report sent" note) have arrived through Drive first
REPORT_STARTUP_WAIT_SECONDS = 300
# v1.8, against the friend getting a report twice: no machine sends it before Google Drive has been running this long
# (counted again after a wake), and after sending, this machine stays awake with a popup up for this long, so Drive
# can bring the "report sent" note to the other machine
DRIVE_UP_BEFORE_REPORT_SECONDS = 60
REPORT_SYNC_SECONDS = 60
SYNC_LATE_HOURS = 24  # the other machine's data for a day arriving later than this after the day ended = "synced late"
MACHINE_SILENT_DAYS = 7  # the other machine not checking in for this long = a violation ("went silent")
MACHINE_SILENT_WARN_DAYS_BEFORE = (2, 1)  # warnings (phone + popup, not the friend) this many days before that
DRIVE_WARNING_REPEAT_SECONDS = 3600  # Google Drive for desktop not running: popup + phone push this often (v1.7)
INTERNET_CHECK_HOST = "drive.google.com"  # reachable = this machine was online for the "synced late" check

# ── blocked-content push notifications (Push_Notifier.py) ──
BLOCKED_CATEGORY = "Blocked Content"  # top-level key in the blocked-content file, and its category name in the GUI
# the notification text is sensitive too, so it's in the blocked-content file under this key, not here
BLOCKED_MESSAGE_KEY = "Notification Message"
BLOCKED_NOTIFICATION_PRIORITY = 1  # Pushover priority, see Push_Notifier.py
BLOCKED_REPEAT_SECONDS = 300  # re-notify this often while a blocked item stays focused
BLOCKED_MIN_GAP_SECONDS = 30  # never notify more often than this (stops tab-flipping spam)

# ── lockdown (v1.5 part 1) + the required browser extension (Browser_Guard.py) ──
# A browser in front whose extension isn't reporting (removed, disabled, not allowed in private windows, or
# Firefox & co.) always gets a warning popup, pauses work mode (and the pomodoro timer), and keeps work mode from
# starting or resuming while it's open. When LOCKDOWN_ENABLED is True that browser is also closed and you get a
# push. (The tray icon has no right-click menu either way.) The 1-minute restart task is separate: it's only
# installed by `computer_app/install_startup.ps1 -Lockdown`. See design_docs/v1.5_how_work_mode_works.md "Turning on lockdown".
# Set per machine at the top of this file (LOCKDOWN_ON_PC / LOCKDOWN_ON_LAPTOP).
LOCKDOWN_ENABLED = LOCKDOWN_ON_LAPTOP if IS_LAPTOP else LOCKDOWN_ON_PC
EXTENSION_SILENT_SECONDS = 90  # a browser in front with no extension report for this long = tampering
EXTENSION_GRACE_SECONDS = 20  # ...but only after it's been in front this long (browser just started)
EXTENSION_WARNING_REPEAT_SECONDS = 300  # the "extension needed" popup comes back this often while it's not fixed
TAMPER_REPEAT_SECONDS = 60  # don't close the same browser more often than this
BROWSER_CLOSE_GRACE_SECONDS = 5  # ask the browser to close, force-kill it after this long
# browsers the extension can't run in. In front at all = tampering (only these and KNOWN_BROWSERS are
# ever killed -- killing anything else is too risky)
UNSUPPORTED_BROWSERS = frozenset({
    "firefox.exe", "opera.exe", "opera_gx.exe", "vivaldi.exe", "waterfox.exe", "librewolf.exe",
    "floorp.exe", "zen.exe", "chromium.exe", "thorium.exe", "yandex.exe", "iexplore.exe", "arc.exe",
})

# ── work mode (Work_Mode.py) ──
# False = "learning" work mode: nothing new is blocked; every app and website you use in work mode is
# added to the allow list file, so you can prune it into the real list. True = enforce the allow list.
WORK_MODE_ENFORCE = True
WORK_MODE_STOP_DELAY_SECONDS = 60  # the "end work mode" confirm button unlocks after this long
# allowed in work mode on top of the allow list: anything under C:\Windows (cmd, PowerShell 5, Settings,
# Task Manager, ...), the browsers the extension covers (sites are filtered per URL instead), and these
WORK_MODE_ALWAYS_ALLOWED_APPS = frozenset({
    "pwsh.exe",                                   # PowerShell 7
    "windowsterminal.exe", "openconsole.exe",     # Windows Terminal
    "mintty.exe", "git-bash.exe", "bash.exe",     # Git Bash
})
BLOCK_OVERLAY_REPEAT_SECONDS = 10  # a closed block overlay comes back after this long if still on a blocked app
# crash-loop guard: if work mode got resumed this many times within this window, a bug is probably
# crashing the tracker, so the next start doesn't resume work mode
CRASH_LOOP_RESTARTS = 4
CRASH_LOOP_WINDOW_SECONDS = 600
WORK_STATE_SAVE_SECONDS = 15  # how often the running session's "still alive" time is saved (crash recovery)

# ── inactivity (Work_Mode.py + Camera.py), work mode only ──
INACTIVITY_SECONDS = 180  # no input / focus change for this long -> check the camera for a person
CAMERA_INDEX = 0  # first camera; the laptop's built-in camera is usually 0 too
PRESENCE_CHECK_FRAMES = 10  # frames looked at, one per PRESENCE_CHECK_INTERVAL, stopping at the first face
PRESENCE_CHECK_INTERVAL = 1.0
CAMERA_WARMUP_SECONDS = 1.0  # auto-exposure settles in about this long; earlier frames are discarded
CAMERA_FRAME_WIDTH = 320  # frames are shrunk to this width before any check
FACE_SCORE_THRESHOLD = 0.6  # YuNet confidence; only "is anyone there" matters, not who (measured ~0.85 at the desk)
# motion also counts as someone there (a face turned to the side monitor can be missed): frames 1s apart
# differing in this % of pixels, in 3 pairs (a one-frame glitch changes 2 pairs: appearing + disappearing).
# Measured at the desk: 0.1-10% with a person there, ~0-0.1% camera noise. Tune with `python Camera.py`.
MOTION_PIXEL_DELTA = 25  # brightness change (0-255) for a pixel to count as changed
MOTION_PERCENT = 0.5
MOTION_PAIRS_FOR_PRESENT = 3
# a frame counts as black (lens cover on) when it's this dark overall with no bright spots
CAMERA_BLACK_MEAN = 15
CAMERA_BLACK_BRIGHTEST = 40  # 99th-percentile brightness (0-255)
CAMERA_FIX_SECONDS = 300  # camera unplugged / covered during work mode: this long to fix it...
CAMERA_RECHECK_SECONDS = 30  # ...checking again this often, then work mode ends

# ── work goals (Work_Goals.py): every day needs a goal, and every goal has to be met ──
WORK_GOAL_MIN_HOURS = 3
WORK_GOAL_MAX_HOURS = 16
WORK_GOAL_DEADLINE_HOUR = 15  # today's goal has to be set before 3:00 PM
# Weekly rules use calendar weeks, Sunday through Saturday (v1.7; v1.6 used rolling 7-day windows). A week is
# judged once its Saturday is over. Only weeks starting on or after tracking_start are judged.
WEEK_FIRST_WEEKDAY = 6  # Python's weekday() of the first day of the week: 6 = Sunday
LONG_WORK_DAY_HOURS = 5  # every week (Sun-Sat) needs at least one day with this much work mode time
FREE_PASS_COOLDOWN_WEEKS = 2  # one free day pass; after using it, it's back on the Sunday 2 weeks after that week's Sunday
DAY_JUDGE_DELAY_SECONDS = 300  # a finished day is judged this long after midnight (work mode's midnight save first)

# ── the freedom cutoff (v1.8) ──
# Before this hour: games are blocked (Games.py), YouTube is limited (YouTube.py) and you're pushed to enter work mode
# (Work_Push.py). Change it here only; the code asks Free_Time.cutoff(day).
FREE_TIME_FROM_HOUR = 14  # 2:00 PM
FREE_TIME_FROM_HOUR_ON = {5: 5}  # weekdays with their own hour (Python's weekday(), 5 = Saturday): 5:00 AM (v2.0)

# ── YouTube before the freedom cutoff (YouTube.py, v1.8): not a violation -- YouTube is simply blocked ──
# Outside work mode only (work mode has its own rules). Both machines' time together. YouTube = youtube.com and its
# subdomains and youtu.be, except YOUTUBE_NOT_COUNTED_HOSTS and the videos/playlists on the work mode allow list.
YOUTUBE_MORNING_MINUTES = 30  # YouTube allowed a day before FREE_TIME_FROM_HOUR; then blocked until it
YOUTUBE_WARNING_MINUTES = 2  # a popup this long before it's used up
YOUTUBE_NOT_COUNTED_HOSTS = ("music.youtube.com",)
YOUTUBE_TIME_SAVE_SECONDS = 30  # YouTube time still running is written to youtube_time.csv this often

# ── pushing you to enter work mode in the morning (Work_Push.py, v1.8 step j): not a violation, only popups ──
# Counted from the day's first login (unlock or sign-in) on either machine, until one work mode session has
# WORK_PUSH_SESSION_MINUTES counted minutes. Never after FREE_TIME_FROM_HOUR or on a free pass day.
MORNING_FROM_HOUR = 4  # a login before 4:00 AM is still the night before
WORK_PUSH_AFTER_MINUTES = 60  # this long after the first login the popups start...
WORK_PUSH_EVERY_MINUTES = 10  # ...again this often...
WORK_PUSH_STUCK_AFTER_MINUTES = 120  # ...and this long after the login a window stays in the corner of the screen
WORK_PUSH_REPEAT_SECONDS = 10  # it's put back on top (or opened again) this often
WORK_PUSH_SESSION_MINUTES = 30  # one session this long (pauses not counted) ends it for the day
WORK_PUSH_SKIP_LOGIN_MINUTES = 60  # a first login this close to FREE_TIME_FROM_HOUR (or after it): not that day

# ── video games (Games.py, v1.7): not violations -- games are simply blocked ──
# A game = an app run from a Steam library (...\steamapps\common\...), or one in the games list (games_list.json in
# the sync folder; every app put in the "Games" category on the monitoring screen is added to it, and never taken
# out again). Only the game in front counts. Times are both machines' together.
GAMES_CATEGORY = "Games"  # the category in Categorizing_Items.json whose apps are added to the games list
GAME_BLOCKED_FROM_HOUR = 23  # 11:00 PM: games are blocked from here until the next day's freedom cutoff (v2.0)
GAME_DAILY_LIMIT_HOURS = 3.5  # then blocked for the rest of the day
GAME_DAILY_WARN_HOURS = 3  # a popup at this much game time today...
GAME_DAILY_WARN_EVERY_MINUTES = 10  # ...and again this often until the limit
GAME_WEEKLY_LIMIT_HOURS = 20  # per week (Sun-Sat); then blocked until the week is over
GAME_WEEKLY_WARN_HOURS = 15
GAME_WEEKLY_WARN_EVERY_MINUTES = 30
GAME_CUTOFF_WARNING_MINUTES = 5  # warning before any cut-off (a limit, or GAME_BLOCKED_FROM_HOUR), to save the game
GAME_CLOSE_BLOCKED = True  # a blocked game in front is closed (False: only the block overlay, like work mode)
GAME_CLOSE_GRACE_SECONDS = 15  # a blocked game is asked to close, and force-closed after this long
GAME_TIME_SAVE_SECONDS = 60  # game time still running is written to game_time.csv this often
# never games, even in the games list / a Steam folder: the Steam client itself (games run from it) and Steam's tools
NOT_GAMES = frozenset({
    "steam.exe", "steamwebhelper.exe", "steamservice.exe", "gameoverlayui.exe", "gameoverlayui64.exe",
    "steamerrorreporter.exe", "steamerrorreporter64.exe", "crashhandler.exe", "unitycrashhandler64.exe",
    "unitycrashhandler32.exe", "crashreportclient.exe", "vrmonitor.exe", "vrserver.exe",
})

# ── pomodoro timer (Pomodoro.py, v1.7): no rules, just a timer that runs in the tracker ──
POMODORO_PRESET_MINUTES = (50, 40, 30, 20)  # the Pomodoro screen's buttons (plus "custom")
POMODORO_MAX_SECONDS = 12 * 3600

# ── photo checks (Photo_Checks.py, v1.8): things proven on a schedule with a photo Claude checks ──
# Each check has its own name, schedule and prompt (all made on the GUI's Misc > Photo Checks screen, stored in the
# sync folder). A period that ends without enough approved photos is a violation (except in beta).
PHOTO_CHECK_BETA_DAYS = 14  # a check made "in beta" stays in beta this long: missing it isn't reported, edits are free
PHOTO_CHECK_FREE_EDIT_HOURS = 24  # this long after a check is made, anything about it can be changed for free, beta or not
PHOTO_CHECK_DELETE_AFTER_MONTHS = 1  # a check out of beta can only be deleted this long after it was made
PHOTO_CHECK_MIN_CONFIDENCE = 65  # Claude has to pass a photo AND be at least this sure (0-100)
PHOTO_CHECK_PROMPT_MIN_CHARS = 350  # a check's prompt for Claude: at least this long...
PHOTO_CHECK_PROMPT_MAX_CHARS = 2000  # ...and at most this long
PHOTO_CHECK_NAME_MAX_CHARS = 60
# how far apart periods can be: every 1-14 days, 1-8 weeks (Sun-Sat), 1-2 months (1st to last day)
PHOTO_CHECK_MAX_EVERY = {"day": 14, "week": 8, "month": 2}
PHOTO_CHECK_MONTH_MAX_TIMES = 28  # photos per month, at most (on different days); more = "every day"
# reminder popups (and phone pushes) this many hours before a check's next photo is due (v1.8 step c: 2 hours before, and a day before
# when the photo can be taken on more than one day; a mark longer than the time there is to take it is skipped)
PHOTO_CHECK_REMINDER_HOURS = (24, 2)
PHOTO_CHECK_FUTURE_SLACK_MINUTES = 10  # a photo "taken" this far in the future (phone vs PC clock) still counts

# ── wake-up alarm (Alarm.py, v1.8 step h): one "every day" photo check linked to a daily alarm time ──
# The bot asks YOU (never the friend) on Discord for tomorrow's alarm; the linked check's photo has to be DMed to the
# bot between the alarm and ALARM_PROOF_MINUTES after it. The tracker doesn't ring: your phone does that.
ALARM_PROOF_MINUTES = 15  # time to send the photo after the alarm; later = a violation
ALARM_PROCESS_MINUTES = 2  # the PC stays awake this much longer, for the bot to finish
ALARM_WAKE_MINUTES_BEFORE = 3  # the PC wakes itself this long before the alarm
ALARM_CLOSE_DISCORD_MINUTES_BEFORE = 2  # Discord's app is closed on the computer this long before the alarm (while it's
                                        # open there, the phone may get no sound or banner), so Discord notices in time
ALARM_DISCORD_CLOSED_WAIT_SECONDS = 5  # still open at the alarm: closed then, and the DM waits this long
ALARM_EARLIEST_HOUR = 4  # alarms are 4:00 AM or later (an alarm at 12:05 AM could be "proven" before going to bed)...
ALARM_LATEST_HOUR = 10  # ...and before 10:00 AM
ALARM_ASK_HOUR = 19  # at 7 PM the bot reminds you of tomorrow's alarm, or asks you to set it (waking the PC if asleep)...
ALARM_ASK_EVERY_MINUTES = 30  # ...asking again this often until it's set, or midnight (then the last alarm time stays)
ALARM_ASK_STAY_AWAKE_MINUTES = 10  # how long the PC stays awake at ALARM_ASK_HOUR
ALARM_LAST_CHECK = (23, 50)  # not set yet: the PC wakes again at 11:50 PM to say the last one stays...
ALARM_LAST_CHECK_STAY_AWAKE_MINUTES = 5  # ...for this long
ALARM_IDLE_POLL_SECONDS = 600  # outside those times your DMs are read this often
ALARM_OPT_OUT_AFTER_MONTHS = 1  # it can be turned off this long after it was turned on (and that's a violation)
ALARM_GRACE_DAYS = 2  # its first mornings after being turned on: a missed one isn't a violation (time to check that
                      # Discord's notifications reach you)
ALARM_JUDGE_ANYWAY_HOURS = 24  # a morning is judged even if Discord couldn't be read for this long after it

# ── sleep and exercise (Oura_Data.py, Sleep.py, Exercise.py; v2.0): sleep has rules, exercise has none yet ──
# Only the PC asks Oura: at the report's wake-up (REPORT_WAKE_MINUTES_BEFORE), and when the last import is this old
OURA_IMPORT_EVERY_HOURS = 4
OURA_IMPORT_DAYS = 14  # each import asks for this many days again (the ring can sync late, and you can edit in Oura's app)
OURA_FIRST_IMPORT_DAYS = 90  # the first one ever
OURA_OFFLINE_RETRY_SECONDS = 120  # Oura couldn't be reached: try again after this long...
OURA_ERROR_RETRY_SECONDS = 1800  # ...or any other problem
OURA_PROBLEM_PUSH_HOURS = 6  # failing for this long = a phone push (at once if you have to log in again), once a day
BEDTIME_LATEST = (0, 15)  # going to bed after 12:15 AM is a violation
SLEEP_MISSING_NIGHTS = 3  # this many nights in a row without data (last night never counts: it may not have synced yet)
WORKOUT_MIN_MINUTES = 20  # shorter isn't a workout
GYM_MAX_MINUTES = 300  # the most that can be typed for a gym session

# ── long-term goals (Long_Term_Goals.py) ──
SUBGOAL_MAX_DAYS = 4  # a subgoal's due date is at most this many days after the day it's set
NEXT_SUBGOAL_HOURS = 24  # after a subgoal is done, the next one has to be set within this long
SUBGOAL_REMINDER_SECONDS = 3 * 3600  # while no subgoal is set, the tracker reminds you this often

# ── Claude (Claude_Vision.py): checks photo checks' photos and prompts, and subgoal proof images ──
CLAUDE_MODEL = "claude-sonnet-5-5"
VISION_RETRY_SECONDS = 1800  # a photo that couldn't be checked (API down, offline) is retried this often
# one photo check gives up after this long in all (its retries included), then it's "pending" and retried later.
# A minute leaves Claude time to look at the image; a dead Wi-Fi used to hold the popup for ~4.5 minutes
CLAUDE_TIMEOUT_SECONDS = 60
CLAUDE_CONNECT_TIMEOUT_SECONDS = 15  # per try: no connection by then = the network is dead, try again / give up

# ── network waits for the phone and the friend (Push_Notifier.py, Discord_Notifier.py) ──
NETWORK_TIMEOUT_SECONDS = 20  # a Pushover / Discord request gives up after this long (offline, dead Wi-Fi)

# ── friend reports (Violations.py, Discord_Notifier.py) ──
# Every violation is pushed to your phone when it happens. Your friend gets one Discord message a day, at
# DIGEST_HOUR (or the first moment after it that the tracker runs), with every violation due by then.
DIGEST_HOUR = 9
DIGEST_RETRY_SECONDS = 1800  # a report that didn't go through (offline) is retried this often
# v1.8: this long before the report, you're warned if the friend's Discord id (or the bot token) is missing
REPORT_PROBLEM_WARNING_MINUTES_BEFORE = 10
# v1.7: Claude's joke/poem added after the report, only with your OK (AI_Addition.py). This long before the report
# the bot DMs YOU (user_snowflake_id) Claude's text; reply "yes" before the report goes out to add it.
AI_ADDITION_ENABLED = True
AI_ADDITION_MODEL = "claude-haiku-5-5"
AI_ADDITION_ASK_MINUTES_BEFORE = 10
ACCOUNTABILITY_CHECK_SECONDS = 60  # deadlines, finished days and the 9 AM report are checked this often
# v1.8: the PC wakes itself from sleep for the report and stays awake until it's out (Report_Wake.py). The wake is
# a scheduled task from `computer_app/install_startup.ps1 -WakeForReport` (its -WakeTime defaults to 8:47, this
# many minutes before DIGEST_HOUR: keep the two in step). After the wake the startup wait
# (REPORT_STARTUP_WAIT_SECONDS) still runs first, so it's judging by 8:52.
REPORT_WAKE_MINUTES_BEFORE = 13
REPORT_STAY_AWAKE_MAX_MINUTES = 30  # stops holding the PC awake this long after DIGEST_HOUR even if sending keeps failing

# ── kill detection (Run_Guard.py, Event_Log.py) ──
# The tracker stopping outside an update window is a violation, unless it crashed or the PC went down with it
# (shut down, signed out, lost power). Windows' event log shows whether the PC kept running without it.
HEARTBEAT_SECONDS = 30  # how often the tracker writes "still alive"
KILL_GRACE_SECONDS = 300  # PC activity this long after the tracker's last sign of life still counts as "went down with it"
BOOT_EVENT_MARGIN_SECONDS = 180  # events this close before a boot belong to the boot, not to the PC being used
STARTUP_GRACE_SECONDS = 600  # after the PC went down: signed in this long without the tracker running = a violation

# ── update window (Update_Window.py): `python UPDATE_WINDOW.py start` ──
UPDATE_WINDOW_HOURS = 4  # quitting / restarting the tracker is allowed for this long (code updates, bug fixes)
UPDATE_WINDOW_HISTORY_IN_REPORT = 3  # the friend's report lists this many earlier windows
UPDATE_WINDOW_TELLS_FRIEND = True  # opening one is put in the friend's next report
