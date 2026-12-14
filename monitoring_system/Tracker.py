import ctypes
import os
from collections import namedtuple
from ctypes import wintypes

'''
low-level Windows window-tracking logic: it uses ctypes to call Win32 APIs (GetForegroundWindow, QueryFullProcessImageNameW, etc.)
to get the current foreground process name/title, and has helpers is_browser() / is_new_tab_url() to classify browsers and filter
out new-tab pages. Also seconds_since_last_input() (GetLastInputInfo: any key press, mouse move or click) for work mode's
inactivity check, is_locked() for the morning work mode push (Work_Push.py), and is_windows_app() for work mode's "Windows itself is always allowed" rule.
'''


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# hwnd/pid identify the exact window and process; exe_path is the full image path; process_name is its
# lowercased file name (what the daily CSVs and every list use)
ForegroundInfo = namedtuple("ForegroundInfo", "hwnd pid process_name exe_path title")


class _LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]


user32.GetLastInputInfo.argtypes = [ctypes.POINTER(_LASTINPUTINFO)]
user32.GetLastInputInfo.restype = wintypes.BOOL
kernel32.GetTickCount.restype = wintypes.DWORD

WINDOWS_DIR = os.path.normcase(os.environ.get("SystemRoot", r"C:\Windows")).rstrip("\\") + "\\"

KNOWN_BROWSERS = frozenset({
    "chrome.exe",
    "msedge.exe",
    "brave.exe",
})

NEW_TAB_PATTERNS = frozenset({
    "chrome://newtab",
    "chrome://new-tab-page",
    "edge://newtab",
    "brave://newtab",
    "about:newtab",
    "about:blank",
    "about:home",
})

# Label written to the daily CSV's "app" column for the end-marker row that
# closes out a session when the user switches to a new (blank) browser tab.
# Kept distinct from "" so the daily CSV isn't confusing, but still dropped
# during summarize_daily_csv() same as a truly blank app.
NEW_TAB_LABEL = "blank browser tab"


def get_foreground_info():
    """ForegroundInfo for the foreground window, or None if there isn't one or its process can't be
    read (e.g. the lock screen, or an elevated app's window seen from this non-elevated process)."""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None

    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return None

    h_process = kernel32.OpenProcess(
        PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value
    )
    if not h_process:
        return None

    try:
        buf = ctypes.create_unicode_buffer(512)
        buf_size = wintypes.DWORD(512)
        ok = kernel32.QueryFullProcessImageNameW(
            h_process, 0, buf, ctypes.byref(buf_size)
        )
        if not ok:
            return None
        exe_path = buf.value
    finally:
        kernel32.CloseHandle(h_process)

    title_buf = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, title_buf, 512)

    return ForegroundInfo(hwnd, pid.value, exe_path.rsplit("\\", 1)[-1].lower(), exe_path, title_buf.value)


def get_active_window():
    """Return (process_name, window_title) for the foreground window."""
    info = get_foreground_info()
    if info is None:
        return None, None
    return info.process_name, info.title


def seconds_since_last_input():
    """Seconds since the last key press, mouse move, or click anywhere in this Windows session."""
    info = _LASTINPUTINFO(ctypes.sizeof(_LASTINPUTINFO), 0)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0  # can't tell -> assume someone's there rather than falsely pausing work mode
    # both are 32-bit millisecond tick counts; the mask keeps the difference right across the 49-day wrap
    return ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


class _WTSINFOEX(ctypes.Structure):  # the start of WTSINFOEXW (level 1); the rest isn't needed
    _fields_ = [("Level", wintypes.DWORD), ("_padding", wintypes.DWORD), ("SessionId", wintypes.ULONG),
                ("SessionState", ctypes.c_int), ("SessionFlags", wintypes.LONG)]


_WTS_CURRENT_SESSION = 0xFFFFFFFF
_WTS_SESSION_INFO_EX = 25
_WTS_LOCKED = 0  # SessionFlags: 0 locked, 1 unlocked, -1 unknown
_WTS_UNLOCKED = 1
_wtsapi32 = ctypes.WinDLL("wtsapi32")
_wtsapi32.WTSQuerySessionInformationW.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_int,
                                                  ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD)]
_wtsapi32.WTSQuerySessionInformationW.restype = wintypes.BOOL
_wtsapi32.WTSFreeMemory.argtypes = [ctypes.c_void_p]
_wtsapi32.WTSFreeMemory.restype = None


def is_locked():
    """Whether this Windows session is locked (the sign-in screen), or None if Windows won't say."""
    buffer, size = ctypes.c_void_p(), wintypes.DWORD()
    if not _wtsapi32.WTSQuerySessionInformationW(None, _WTS_CURRENT_SESSION, _WTS_SESSION_INFO_EX,
                                                 ctypes.byref(buffer), ctypes.byref(size)):
        return None
    try:
        if size.value < ctypes.sizeof(_WTSINFOEX):
            return None
        flags = ctypes.cast(buffer, ctypes.POINTER(_WTSINFOEX)).contents.SessionFlags
    finally:
        _wtsapi32.WTSFreeMemory(buffer)
    return {_WTS_LOCKED: True, _WTS_UNLOCKED: False}.get(flags)


def is_windows_app(exe_path):
    """Whether an executable lives under the Windows folder (C:\\Windows\\...): Windows' own programs,
    which work mode always allows. Microsoft Store apps show up as ApplicationFrameHost.exe from
    System32, so they slip through this too (a known, accepted gap)."""
    return bool(exe_path) and os.path.normcase(exe_path).startswith(WINDOWS_DIR)


def is_browser(process_name):
    return process_name in KNOWN_BROWSERS if process_name else False


class _ProcessEntry(ctypes.Structure):  # PROCESSENTRY32W
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


def running_process_names():
    """Lowercased exe names of every running process (a process list snapshot, no admin), or None if
    Windows wouldn't give a snapshot."""
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)  # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        return None
    try:
        names = set()
        entry = _ProcessEntry()
        entry.dwSize = ctypes.sizeof(_ProcessEntry)
        ok = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while ok:
            names.add(entry.szExeFile.lower())
            ok = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
        return names
    finally:
        kernel32.CloseHandle(snapshot)


# The extension's own "blocked content" page (chrome-extension://<id>/blocked.html) that it redirects
# blocked sites to. Treated like a blank tab: it isn't real activity, and logging it would show up as a
# site named after the extension's random id.
BLOCKED_PAGE_PREFIX = "chrome-extension://"
BLOCKED_PAGE_SUFFIX = "/blocked.html"


def is_new_tab_url(url):
    if not url:
        return False
    cleaned = url.lower().split("?")[0].split("#")[0].rstrip("/")
    if cleaned.startswith(BLOCKED_PAGE_PREFIX) and cleaned.endswith(BLOCKED_PAGE_SUFFIX):
        return True
    return cleaned in NEW_TAB_PATTERNS


def acquire_single_instance_lock(name="RescueTimeClone_Tracker_SingleInstance"):
    """Single-instance guard via a Windows named mutex. Returns an opaque handle
    if this is the only running instance (keep the returned value alive for the
    process lifetime), or None if another instance already holds the lock. The OS
    releases the mutex automatically when the process exits, so there is no stale
    lock file to clean up. Returns True if the mutex couldn't be created at all,
    so a failure here never blocks startup."""
    ERROR_ALREADY_EXISTS = 183
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    handle = kernel32.CreateMutexW(None, False, name)
    if not handle:
        return True
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        kernel32.CloseHandle(handle)
        return None
    return handle
