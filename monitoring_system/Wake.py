import ctypes
import threading
from ctypes import wintypes
from datetime import datetime, timedelta

from App_Log import log

'''
v1.8: waking the PC from sleep, keeping it awake, and putting it back to sleep. Used by Report_Wake.py (keep awake
for the 9 AM report) and Alarm.py (all three). Nothing here needs admin or changes a Windows setting.

  - wake_at(when): a Windows wake timer (SetWaitableTimer with fResume) the tracker holds, so it can be any time and
    moved whenever the alarm changes. It only works while the tracker is running (asleep counts, signed out or
    restarted doesn't) and with "Allow wake timers" on (install_startup.ps1 -WakeForReport turns that on). One timer:
    always the next wake.
  - hold(reason, want): keep the PC awake (the screen may go off) while any reason wants it. Windows otherwise puts a
    PC that woke on its own back to sleep after about 2 minutes.
  - sleep_now(): put the PC to sleep. Letting go of the hold isn't enough: a PC that woke by itself doesn't reliably go
    back to sleep on its own (12/15: Windows counted the wake as attended, so its normal "Sleep after" applied, and
    the PC stayed up for hours). Who calls it (Alarm.AlarmBot.back_to_sleep) makes sure nobody is using the PC.
'''

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ERROR_NOT_SUPPORTED = 50

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.SetThreadExecutionState.restype = ctypes.c_uint32
_kernel32.SetThreadExecutionState.argtypes = [ctypes.c_uint32]
_kernel32.CreateWaitableTimerW.restype = wintypes.HANDLE
_kernel32.CreateWaitableTimerW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.SetWaitableTimer.restype = wintypes.BOOL
_kernel32.SetWaitableTimer.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong), wintypes.LONG,
                                       ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL]
_kernel32.CancelWaitableTimer.restype = wintypes.BOOL
_kernel32.CancelWaitableTimer.argtypes = [wintypes.HANDLE]


# ── keeping it awake ──

class _Holder:
    """Owns the execution state on one thread of its own: SetThreadExecutionState belongs to the thread that
    calls it, and the hold ends when that thread does (here: when the tracker exits)."""

    def __init__(self):
        self._cond = threading.Condition()
        self._reasons = set()
        self._thread = None

    def set(self, reason, want):
        """Returns whether this reason changed."""
        with self._cond:
            if want == (reason in self._reasons):
                return False
            if want:
                self._reasons.add(reason)
            else:
                self._reasons.discard(reason)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="stay-awake", daemon=True)
                self._thread.start()
            self._cond.notify()
            return True

    def reasons(self):
        with self._cond:
            return set(self._reasons)

    def _run(self):
        applied = False
        while True:
            with self._cond:
                while bool(self._reasons) == applied:
                    self._cond.wait()
                want = bool(self._reasons)
            if not _kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if want else 0)):
                log("WARNING: Windows refused the keep-awake request (SetThreadExecutionState)")
            applied = want


_holder = _Holder()


def hold(reason, want):
    return _holder.set(reason, bool(want))


def holding():
    """The reasons the PC is being kept awake for (empty: it isn't)."""
    return _holder.reasons()


# ── waking it ──

_timer_lock = threading.Lock()
_timer = None
_armed_for = None


def _filetime(when):
    """A local datetime as a Windows FILETIME (100 ns since 1601, UTC): an absolute time for SetWaitableTimer."""
    return int(when.timestamp() * 10_000_000) + 116444736000000000


def armed_for():
    return _armed_for


def wake_at(when):
    """Wake the PC at `when` (local time), replacing the wake set before; None: no wake. Returns whether it's set."""
    global _timer, _armed_for
    with _timer_lock:
        if when == _armed_for:
            return when is not None
        if _timer is None:
            _timer = _kernel32.CreateWaitableTimerW(None, True, None)
            if not _timer:
                log(f"WARNING: no wake timer (CreateWaitableTimer error {ctypes.get_last_error()})")
                return False
        _armed_for = None
        if when is None:
            _kernel32.CancelWaitableTimer(_timer)
            return False
        due = ctypes.c_longlong(_filetime(when))
        ctypes.set_last_error(0)
        ok = _kernel32.SetWaitableTimer(_timer, ctypes.byref(due), 0, None, None, True)
        error = ctypes.get_last_error()
        if not ok or error == ERROR_NOT_SUPPORTED:
            log(f"WARNING: this computer can't be woken at {when:%H:%M} (SetWaitableTimer error {error})")
            if not ok:
                return False
        _armed_for = when
        return True


# ── putting it back to sleep ──

def sleep_now():
    """Put the PC to sleep (it can still be woken by timers). Returns when it wakes up again; False if Windows refused."""
    powrprof = ctypes.WinDLL("powrprof", use_last_error=True)
    powrprof.SetSuspendState.restype = ctypes.c_ubyte
    powrprof.SetSuspendState.argtypes = [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_ubyte]
    if powrprof.SetSuspendState(0, 0, 0):
        return True
    log(f"WARNING: Windows didn't put the PC to sleep (SetSuspendState error {ctypes.get_last_error()})")
    return False


WAKE_EARLY_MINUTES = 2  # a wake-up noticed this long before the time set still counts as that one...
WAKE_LATE_MINUTES = 15  # ...and this long after it: on the PC they come minutes late (12/15: set for 7:27, the
                        # firmware woke it at 7:30:20; the old hibernate wake-ups were ~2.5 minutes late too)


def woke_for(armed, now):
    """Whether a wake-up noticed at `now` is the one set for `armed`. Generous on the late side: a wake-up that
    isn't recognized is never put back to sleep, and a person who woke it touches the keyboard or mouse anyway."""
    return (armed is not None
            and armed - timedelta(minutes=WAKE_EARLY_MINUTES) <= now <= armed + timedelta(minutes=WAKE_LATE_MINUTES))


if __name__ == "__main__":  # python Wake.py: can this computer set a wake timer? (set and cancelled right away)
    when = datetime.now() + timedelta(hours=1)
    print(f"wake timer for {when:%H:%M}: {'ok' if wake_at(when) else 'failed'}")
    wake_at(None)
