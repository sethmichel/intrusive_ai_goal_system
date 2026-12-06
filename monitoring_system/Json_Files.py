import ctypes
import hashlib
import json
import os
import tempfile
import time
from ctypes import wintypes

from App_Log import log

'''
JSON files shared by the tracker and the GUI (two processes): atomic writes (temp file + os.replace, so a
crash mid-write never leaves half a file) and a cross-process lock around read-modify-write.

    with locked(path):
        data = read_json(path, {})
        data["x"] = 1
        write_json(path, data)

locked() is a Windows named mutex derived from the file's path, so a test run pointed at a scratch data
folder never waits on the real app's lock. Mutexes are recursive for the thread that holds them, so a
function holding the lock can call another that takes it again.
'''

_kernel32 = ctypes.windll.kernel32
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.ReleaseMutex.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]

WAIT_OBJECT_0 = 0x0
WAIT_ABANDONED = 0x80
LOCK_TIMEOUT_MS = 15_000
REPLACE_TRIES = 10
REPLACE_RETRY_SECONDS = 0.3


class locked:
    """Cross-process lock for one file's read-modify-write. If it can't be had in 15s (a process stuck
    holding it), it goes ahead anyway rather than freezing the caller; that's logged."""

    def __init__(self, path):
        digest = hashlib.sha1(os.path.normcase(os.path.abspath(path)).encode("utf-8")).hexdigest()[:16]
        self._name = f"Local\\ActivityTracker_File_{digest}"
        self._handle = None
        self._owned = False

    def __enter__(self):
        self._handle = _kernel32.CreateMutexW(None, False, self._name)
        if self._handle:
            result = _kernel32.WaitForSingleObject(self._handle, LOCK_TIMEOUT_MS)
            # WAIT_ABANDONED: the last holder died while holding it -- we own it now, carry on
            self._owned = result in (WAIT_OBJECT_0, WAIT_ABANDONED)
            if not self._owned:
                log(f"WARNING: a shared file stayed locked for {LOCK_TIMEOUT_MS // 1000}s; going ahead without the lock")
        return self

    def __exit__(self, *exc):
        if self._handle:
            if self._owned:
                _kernel32.ReleaseMutex(self._handle)
            _kernel32.CloseHandle(self._handle)
        self._handle = None
        self._owned = False
        return False


def read_json(path, default):
    """The file's JSON, or `default` if it's missing, unreadable, or not the same type as `default`."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        log(f"WARNING: {os.path.basename(path)} is unreadable; treating it as empty.")
        return default
    return data if isinstance(data, type(default)) else default


def replace_with_retry(src, dest, tries=REPLACE_TRIES):
    """os.replace, retried for a moment if the file is in use: Google Drive for desktop briefly opens files in
    the sync folder (Sync.py) to upload them, which makes Windows refuse the replace."""
    for attempt in range(tries):
        try:
            os.replace(src, dest)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(REPLACE_RETRY_SECONDS)


def write_json(path, data):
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
