import os

'''
central place for constants shared across the tracker: server port/host, poll interval,
data directory layout, secrets file paths, and the work mode / lockdown settings.
'''

# ── server ──
SERVER_HOST = "127.0.0.1"
SERVER_PORT = 7834

# ── polling ──
POLL_INTERVAL = 3  # seconds between foreground-window checks
NO_EXTENSION_ALERT_THRESHOLD = 10  # consecutive polls with no extension POST before beeping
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
# work mode state, session/segment logs, work goals + friend-alert state (see Work_Mode.py, Work_Goals.py)
WORK_MODE_DIR = os.path.join(DATA_DIR, "work_mode")
# the one log file for the whole program (tray, tracker, GUI), at the repo root -- see App_Log.py
LOG_PATH = (os.path.join(_DATA_OVERRIDE, "activity_tracker.log") if _DATA_OVERRIDE
            else os.path.join(REPO_DIR, "activity_tracker.log"))
# YuNet face detector (OpenCV model zoo, MIT license) used by Camera.py
YUNET_MODEL_PATH = os.path.join(BASE_DIR, "models", "face_detection_yunet_2023mar.onnx")

# ── secrets (outside the repo, never copied into it) ──
# Every personal/secret file lives in one folder outside the repo, two levels up from it:
# <repo>/../../Secrets (the repo is Documents/Work code/activity_tracker, so Documents/Secrets).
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
# Discord bot token + the friend's user id for missed-work-goal messages, see Discord_Notifier.py
DISCORD_INFO_PATH = os.path.join(SECRETS_DIR, "activity_tracker_discord_info_SECRETS.txt")

# ── blocked-content push notifications (Push_Notifier.py) ──
BLOCKED_CATEGORY = "Blocked Content"  # top-level key in the blocked-content file, and its category name in the GUI
# the notification text is sensitive too, so it's in the blocked-content file under this key, not here
BLOCKED_MESSAGE_KEY = "Notification Message"
BLOCKED_NOTIFICATION_PRIORITY = 1  # Pushover priority, see Push_Notifier.py
BLOCKED_REPEAT_SECONDS = 300  # re-notify this often while a blocked item stays focused
BLOCKED_MIN_GAP_SECONDS = 30  # never notify more often than this (stops tab-flipping spam)

# ── lockdown (v1.5 part 1) -- OFF while the app is still being developed ──
# When True: a browser whose extension isn't reporting (removed, disabled, not allowed in private
# windows, or Firefox & co.) is closed and you get a push. (The tray icon has no right-click menu either way.)
# When False those tamper checks only log + beep. The 1-minute restart task is separate: it's only
# installed by `computer_app/install_startup.ps1 -Lockdown`. See WORK_MODE.md "Turning on lockdown".
LOCKDOWN_ENABLED = False
EXTENSION_SILENT_SECONDS = 90  # a browser in front with no extension report for this long = tampering
EXTENSION_GRACE_SECONDS = 20  # ...but only after it's been in front this long (browser just started)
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
WORK_MODE_ENFORCE = False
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

# ── work goals + friend alerts (Work_Goals.py, Discord_Notifier.py) ──
WORK_GOAL_MIN_HOURS = 1
WORK_GOAL_MAX_HOURS = 16
WORK_GOAL_DEADLINE_HOUR = 15  # today's goal has to be set before 3:00 PM
BAD_DAY_WINDOW_DAYS = 7  # rolling window, not calendar weeks
BAD_DAYS_BEFORE_ALERT = 2  # the 2nd bad day in the window messages the friend, and every bad day after
# friend alerts are never queued: at most one message a day, tried once; a failed send is dropped (logged)
GOAL_CHECK_SECONDS = 1800  # finished days are judged at start, at midnight, and this often
