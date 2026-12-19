import json
import os
import shutil
import socket
import threading
import time
from datetime import datetime, timedelta

from App_Log import log
from Config import (
    DRIVE_UP_BEFORE_REPORT_SECONDS,
    ACCOUNTABILITY_DIR,
    INTERNET_CHECK_HOST,
    PEER_ALIVE_FRESH_SECONDS,
    REPORT_STARTUP_WAIT_SECONDS,
    SYNC_FILE_LOCATIONS_OLD_PATH,
    SYNC_FILE_LOCATIONS_PATH,
    SYNC_FOLDER_NAME,
    SYNC_LOCATION_KEY,
    SYNC_MIGRATE_LOCAL_DATA,
    SYNC_STATUS_SECONDS,
    WORK_MODE_DIR,
)
from Device import DEVICE, LAPTOP, PC
from Json_Files import locked, read_json, write_json
from Tracker import running_process_names

'''
two-machine sync: the desktop PC and the laptop act as one machine for the accountability rules (work mode
time, work goals, free passes, photo checks, long-term goal 1's subgoals, violations and the 9 AM report), through a Google Drive for desktop folder (Mirror mode) that Drive keeps the same on both machines.
The code only reads and writes files there; Drive moves them.

Where the folder is: Config.SYNC_FILE_LOCATIONS_PATH (in each machine's own Secrets folder, which isn't synced),
a JSON object whose key Config.SYNC_LOCATION_KEY (one per machine) is this machine's folder. The value can be
the sync folder itself or the "My Drive" folder it's in (then Config.SYNC_FOLDER_NAME is added). Other keys are
ignored. ACTIVITY_TRACKER_SYNC_DIR overrides it (tests). Sync is OFF -- everything stays in data/ exactly like
before sync existed -- when there's no such key/file, the folder doesn't exist, or a test data folder is in use
(ACTIVITY_TRACKER_DATA_DIR without ACTIVITY_TRACKER_SYNC_DIR: a test run never touches the real Drive folder).
Decided once, when the program starts.

Layout of the sync folder. Each machine writes ONLY inside its own subfolder (named by Device.py: pc/ or
laptop/) and reads both, so Drive never sees two machines editing one file (no conflict copies):
  <sync>/<device>/
    status.json             {"device", "last_alive", "days": {"YYYY-MM-DD": {"first", "last"}}} (this module)
    work_mode_time.csv      work mode time (Work_Mode.py)
    work_mode_sessions.csv
    work_goals.json         daily goals (Work_Goals.py)
    free_passes.json
    photo_checks_SECRETS.json             photo checks: created / edited / deleted events (Photo_Checks.py, v1.8)
    photo_check_submissions_SECRETS.json  photos sent for them and Claude's answers (no photos kept)
    photo_check_samples_SECRETS/          each check's good and bad example photo
    violations.json         violations + sent reports (Violations.py)
    goals_SECRETS.json      long-term goal 1's subgoals (Long_Term_Goals.py) ...
    goal_proofs_SECRETS/    ... and copies of the proof images
    game_time.csv           time a game was in front (Games.py, v1.7)
    games_list.json         apps known to be games (Games.py, v1.7)
    settings.json           toggles both machines share (Settings.py, v1.7)
    oura_data_SECRETS.json     sleep and activity from the Oura ring, written by the PC only (Oura_Data.py, v2.0)
    gym_sessions_SECRETS.json  gym sessions and Claude's answers, no photos kept (Gym_Sessions.py, v2.0)
    migration.json          when this machine's old local data was copied in (migrate())
Everything else stays local (data/ and the Secrets folder): live work mode state, run records, update windows,
activity CSVs and summaries, and every file in Secrets.

Reading: read_all() gives every machine's copy of a file; the modules above merge them (rules in each module).
The other machine's file can be missing, half-downloaded or malformed: then its last good version is used
(or nothing), never an error.

Who does what: the shared judges (work goals, photo checks, long-term goal 1) and the friend's report run only on the
"lead" machine (is_lead): the PC while it's alive (status written within PEER_ALIVE_FRESH_SECONDS), otherwise
the laptop; a machine alone is always the lead. A machine that just started or woke up first waits
REPORT_STARTUP_WAIT_SECONDS (settled()), so Drive can bring the other machine's newest files. The report also waits
until Google Drive has been running for DRIVE_UP_BEFORE_REPORT_SECONDS (drive_ready()). Kill detection,
update windows and the sync checks (Sync_Checks.py) run on each machine for itself.
'''

OVERRIDE_ENV = "ACTIVITY_TRACKER_SYNC_DIR"
DEVICES = (PC, LAPTOP)  # lead order: the first one that's alive leads
LABELS = {PC: "PC", LAPTOP: "laptop"}
DRIVE_PROCESS = "googledrivefs.exe"  # Google Drive for desktop

# file names inside <sync>/<device>/
TIME_LOG = "work_mode_time.csv"
SESSIONS = "work_mode_sessions.csv"
WORK_GOALS = "work_goals.json"
FREE_PASSES = "free_passes.json"
VIOLATIONS = "violations.json"
GOALS = "goals_SECRETS.json"
GOAL_PROOFS = "goal_proofs_SECRETS"
STATUS = "status.json"
MIGRATION = "migration.json"
GAME_TIME = "game_time.csv"  # v1.7: time a game was in front (Games.py)
GAMES_LIST = "games_list.json"  # v1.7: every app known to be a game, merged as a union (Games.py)
SETTINGS = "settings.json"  # v1.7: toggles both machines share, latest change wins (Settings.py)
YOUTUBE_TIME = "youtube_time.csv"  # v1.8: YouTube in front before the freedom cutoff (YouTube.py)
# v1.8 photo checks (Photo_Checks.py): names, prompts and example photos are personal, hence _SECRETS
PHOTO_CHECKS = "photo_checks_SECRETS.json"
PHOTO_CHECK_SUBMISSIONS = "photo_check_submissions_SECRETS.json"
PHOTO_CHECK_SAMPLES = "photo_check_samples_SECRETS"
FIRST_LOGINS = "first_logins.json"  # v1.8: the first login of each day (Work_Push.py)
ALARM = "alarm.json"  # v1.8: which check the wake-up alarm is linked to, and every alarm time (Alarm_Times.py)
# v2.0: health data is personal, hence _SECRETS
OURA_DATA = "oura_data_SECRETS.json"  # Oura_Data.py (only the PC writes one)
GYM_SESSIONS = "gym_sessions_SECRETS.json"  # Gym_Sessions.py
STATUS_DAYS_KEPT = 120


def _resolve():
    """(the sync folder or None, why) for this machine."""
    override = os.environ.get(OVERRIDE_ENV)
    if override:
        if os.path.isdir(override):
            return os.path.abspath(override), f"folder set by {OVERRIDE_ENV}"
        return None, f"the {OVERRIDE_ENV} folder doesn't exist"
    if os.environ.get("ACTIVITY_TRACKER_DATA_DIR"):
        return None, f"a test data folder is in use (set {OVERRIDE_ENV} to sync in a test)"
    path = next((p for p in (SYNC_FILE_LOCATIONS_PATH, SYNC_FILE_LOCATIONS_OLD_PATH) if os.path.exists(p)), None)
    if path is None:
        return None, "no file-locations file in the Secrets folder"
    locations = None
    for attempt in range(5):  # a read that fails now and then (file briefly locked) must not turn sync off
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                locations = json.load(f)
            break
        except (OSError, ValueError) as e:
            error = e
            time.sleep(0.5)
    if not isinstance(locations, dict):
        if locations is None:
            log(f"WARNING: {os.path.basename(path)} couldn't be read 5 times "
                f"({type(error).__name__}); sync is off this run")
        return None, "the file-locations file couldn't be read"
    folder = locations.get(SYNC_LOCATION_KEY)
    if not isinstance(folder, str) or not folder.strip():
        return None, f"the file-locations file has no {SYNC_LOCATION_KEY}"
    folder = os.path.normpath(folder.strip())
    if os.path.basename(folder).lower() != SYNC_FOLDER_NAME.lower():
        folder = os.path.join(folder, SYNC_FOLDER_NAME)
    if not os.path.isdir(folder):
        return None, "the sync folder doesn't exist (is Google Drive for desktop running, in Mirror mode?)"
    return folder, "Google Drive folder from the file-locations file"


ROOT, WHY = _resolve()
OWN_DIR = os.path.join(ROOT, DEVICE) if ROOT else None


def enabled():
    return ROOT is not None


def label(device):
    return LABELS.get(device, device)


def describe():
    """One line for the log: is sync on, and which machines are in it."""
    if not enabled():
        return f"sync off ({WHY})"
    others = peers()
    return (f"sync on ({WHY}); this machine writes {DEVICE}/, "
            f"other machine: {', '.join(others) if others else 'none yet'}")


def own_path(name, local_path):
    """Where this machine keeps `name`: its own sync subfolder, or `local_path` (data/) when sync is off."""
    return os.path.join(OWN_DIR, name) if OWN_DIR else local_path


def path_for(device, name):
    return os.path.join(ROOT, device, name)


def peers():
    """The other machines that have a folder in the sync folder (none when sync is off)."""
    if not enabled():
        return []
    return [d for d in DEVICES if d != DEVICE and os.path.isdir(os.path.join(ROOT, d))]


# ── reading every machine's copy ──

_peer_cache = {}  # path -> ((mtime, size), last good data)
_cache_lock = threading.Lock()


def read_peer_json(path, default):
    """The other machine's JSON file: `default` if it's missing; its last good version (or `default`) if it's
    being downloaded or malformed. Cached until the file changes. Callers must not modify what's returned."""
    try:
        stat = os.stat(path)
    except OSError:
        return default
    key = (stat.st_mtime_ns, stat.st_size)
    with _cache_lock:
        cached = _peer_cache.get(path)
        if cached is not None and cached[0] == key:
            return cached[1] if isinstance(cached[1], type(default)) else default
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except (OSError, ValueError):
            log(f"sync: the other machine's {os.path.basename(path)} can't be read right now; using its last "
                f"good version")
            data = cached[1] if cached is not None else default
        if not isinstance(data, type(default)):
            data = cached[1] if cached is not None and isinstance(cached[1], type(default)) else default
        _peer_cache[path] = (key, data)
        return data


def read_all(name, local_path, default):
    """[(device, data)] for every machine's copy of `name`, this machine first. Sync off: just the local file.
    Other machines' data must not be modified (it's cached)."""
    if not enabled():
        return [(DEVICE, read_json(local_path, default))]
    result = [(DEVICE, read_json(path_for(DEVICE, name), default))]
    for device in peers():
        result.append((device, read_peer_json(path_for(device, name), default)))
    return result


def all_paths(name, local_path):
    """[(device, path)] of every machine's copy of `name` (for files that aren't JSON)."""
    if not enabled():
        return [(DEVICE, local_path)]
    return [(DEVICE, path_for(DEVICE, name))] + [(d, path_for(d, name)) for d in peers()]


# ── status, lead machine, startup wait ──

def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


_last_status_write = None
_settle_from = None  # when this machine last started or woke up (mark_started)
_drive_up_since = None  # since when Google Drive was seen running at every check (drive_ready)


def write_status(now, force=False):
    """This machine's status.json: "last_alive" and today's first/last alive time. At most every
    SYNC_STATUS_SECONDS unless forced. Called by the tracker only."""
    global _last_status_write
    if not enabled():
        return
    if (not force and _last_status_write is not None
            and 0 <= (now - _last_status_write).total_seconds() < SYNC_STATUS_SECONDS):
        return
    path = path_for(DEVICE, STATUS)
    try:
        with locked(path):
            status = read_json(path, {})
            days = status.get("days") if isinstance(status.get("days"), dict) else {}
            today = days.get(now.date().isoformat())
            today = dict(today) if isinstance(today, dict) and today.get("first") else {"first": _iso(now)}
            today["last"] = _iso(now)
            days[now.date().isoformat()] = today
            write_json(path, {"device": DEVICE, "last_alive": _iso(now),
                              "days": dict(sorted(days.items())[-STATUS_DAYS_KEPT:])})
        _last_status_write = now
    except OSError as e:
        log(f"WARNING: sync: couldn't write status.json ({type(e).__name__}); trying again next check")


def status_of(device):
    """A machine's status.json ({} if missing/unreadable)."""
    if not enabled():
        return {}
    if device == DEVICE:
        return read_json(path_for(DEVICE, STATUS), {})
    return read_peer_json(path_for(device, STATUS), {})


def last_alive(device):
    return _parse(status_of(device).get("last_alive"))


def is_alive(device, now):
    seen = last_alive(device)
    return seen is not None and abs((now - seen).total_seconds()) <= PEER_ALIVE_FRESH_SECONDS


def is_lead(now):
    """Whether this machine runs the shared judges and sends the friend's report (see the top of this file)."""
    others = peers()
    if not others:
        return True
    for device in DEVICES:
        if device == DEVICE:
            return True
        if device in others and is_alive(device, now):
            return False
    return True


def mark_started(now):
    """The tracker started or the machine woke up: wait REPORT_STARTUP_WAIT_SECONDS before judging/sending."""
    global _settle_from, _last_status_write, _drive_up_since
    _settle_from = now
    _drive_up_since = None  # Drive was frozen too
    _last_status_write = None  # tell the other machine right away


def settled(now):
    """False during the startup wait (only when there's another machine to wait for)."""
    if _settle_from is None or not peers():
        return True
    return (now - _settle_from).total_seconds() >= REPORT_STARTUP_WAIT_SECONDS


def can_judge(now):
    return is_lead(now) and settled(now)


# ── is this machine actually syncing? (Sync_Checks.py) ──

def drive_running():
    """Whether Google Drive for desktop is running (a process list snapshot, no admin)."""
    names = running_process_names()
    return names is None or DRIVE_PROCESS in names  # can't tell: don't hold it against anyone


def drive_ready(now):
    """Whether Google Drive has been running for DRIVE_UP_BEFORE_REPORT_SECONDS, so the report may be sent. Called at
    every accountability check: the time counts from the first check that saw Drive running (since the start or the
    last wake). Always true with sync off. (Running doesn't prove it finished syncing; that can't be seen.)"""
    global _drive_up_since
    if not enabled():
        return True
    if not drive_running():
        _drive_up_since = None
        return False
    if _drive_up_since is None or _drive_up_since > now:
        _drive_up_since = now
    return (now - _drive_up_since).total_seconds() >= DRIVE_UP_BEFORE_REPORT_SECONDS


def online(timeout=5):
    try:
        socket.create_connection((INTERNET_CHECK_HOST, 443), timeout=timeout).close()
        return True
    except OSError:
        return False


def connected(now):
    """This machine is in a position to have the other machine's newest files: online, Drive running, and past
    the startup wait. Blocks up to a few seconds (network); background threads only."""
    return settled(now) and drive_running() and online()


# ── one-time migration of this machine's local data into its sync folder ──

def _local_sources():
    """(name in the sync folder, the local file/folder it came from) for every synced file."""
    return [
        (TIME_LOG, os.path.join(WORK_MODE_DIR, "work_mode_time.csv")),
        (SESSIONS, os.path.join(WORK_MODE_DIR, "work_mode_sessions.csv")),
        (WORK_GOALS, os.path.join(WORK_MODE_DIR, "work_goals.json")),
        (FREE_PASSES, os.path.join(WORK_MODE_DIR, "free_passes.json")),
        (VIOLATIONS, os.path.join(ACCOUNTABILITY_DIR, "violations.json")),
    ]


def _copy_missing(src, dest):
    """Copy a file, or a folder's files, never overwriting anything. Returns how many files were copied."""
    if os.path.isfile(src):
        if os.path.exists(dest):
            return 0
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copy2(src, dest)
        return 1
    count = 0
    for name in os.listdir(src):
        count += _copy_missing(os.path.join(src, name), os.path.join(dest, name))
    return count


def migrate(now=None, goals_export=None):
    """The first start with sync on: copy this machine's current local data (the files above, and long-term goal
    1's subgoals from the goals secrets file) into its own sync folder. The originals stay where they are as a
    backup and aren't used anymore. Never overwrites a file in the sync folder; done once (migration.json), so
    safe to call at every start (the tracker and the GUI both do). Only on machines with
    Config.SYNC_MIGRATE_LOCAL_DATA (the PC): the laptop's local data was tests. `goals_export` replaces
    Long_Term_Goals.export_state (tests)."""
    if not enabled():
        return False
    marker = path_for(DEVICE, MIGRATION)
    if os.path.exists(marker):
        return False
    now = now or datetime.now()
    with locked(marker):
        if os.path.exists(marker):
            return False
        os.makedirs(OWN_DIR, exist_ok=True)
        copied = []
        if SYNC_MIGRATE_LOCAL_DATA:
            for name, src in _local_sources():
                if os.path.exists(src) and _copy_missing(src, path_for(DEVICE, name)):
                    copied.append(name)
            if goals_export is None:
                import Long_Term_Goals  # here: it imports this module
                goals_export = Long_Term_Goals.export_state
            goals_path = path_for(DEVICE, GOALS)
            state = goals_export()
            if state and not os.path.exists(goals_path):
                write_json(goals_path, state)
                copied.append(GOALS)
            note = "copied this machine's local data (the originals were left in place as a backup)"
        else:
            note = "nothing copied: this machine's local data was test data (Config.SYNC_MIGRATE_LOCAL_DATA)"
        write_json(marker, {"device": DEVICE, "at": _iso(now), "copied": copied, "note": note})
    log(f"sync: first start with sync on: {note}" + (f" ({', '.join(copied)})" if copied else ""))
    return True
