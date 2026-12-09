import subprocess
import threading
import time

from App_Log import log
from Config import (
    BROWSER_CLOSE_GRACE_SECONDS,
    EXTENSION_GRACE_SECONDS,
    EXTENSION_SILENT_SECONDS,
    EXTENSION_WARNING_REPEAT_SECONDS,
    LOCKDOWN_ENABLED,
    TAMPER_REPEAT_SECONDS,
    UNSUPPORTED_BROWSERS,
)
from Push_Notifier import notify
from Server import extension_incognito_allowed, last_report_age
from Tracker import KNOWN_BROWSERS, running_process_names

'''
the browser extension is required: it's what blocks websites (and what work mode filters sites with), and it's
easy to switch off. So a browser in front whose extension isn't reporting counts as tampering:
  - a browser the extension can't run in (Firefox, Opera, ... -- Config.UNSUPPORTED_BROWSERS)
  - a supported browser that hasn't sent anything for EXTENSION_SILENT_SECONDS (the extension sends a
    heartbeat every 30s), once it's been in front for EXTENSION_GRACE_SECONDS
  - a supported browser whose extension says it isn't allowed in private windows (so incognito tabs
    would go unchecked)
On every machine (lockdown or not):
  - a popup says what's wrong, again every EXTENSION_WARNING_REPEAT_SECONDS while it lasts
  - work mode pauses (and with it the pomodoro timer), and can't be started or resumed while that browser is
    still running with the problem (start_problem(), which WorkMode asks)
With Config.LOCKDOWN_ENABLED the browser is also asked to close (like clicking its X, so tabs restore next
time), force-killed BROWSER_CLOSE_GRACE_SECONDS later if it's still open, and you get a push.

Browsers are the only programs this ever closes: killing anything else is too risky.
'''

KILLABLE_BROWSERS = KNOWN_BROWSERS | UNSUPPORTED_BROWSERS
CREATE_NO_WINDOW = 0x08000000
LOG_REPEAT_SECONDS = 600
WARNING_KEY = "browser-extension"  # Tracker_UI.show_choice key: one warning popup at a time
HOW_TO_FIX = ("The activity tracker extension is required. Turn it back on (and allow it in private windows) on "
              "the browser's extensions page, or close the browser. Setup: "
              "monitoring_system/extension/HOW_TO_INSTALL.md.")


def close_browser(process_name):
    """Politely close every window of a browser, then force-kill whatever's left. Browsers only."""
    if process_name not in KILLABLE_BROWSERS:
        raise ValueError(f"refusing to close {process_name!r}: only browsers are ever closed")
    subprocess.run(["taskkill", "/IM", process_name], capture_output=True, creationflags=CREATE_NO_WINDOW)
    time.sleep(BROWSER_CLOSE_GRACE_SECONDS)
    subprocess.run(["taskkill", "/F", "/T", "/IM", process_name], capture_output=True,
                   creationflags=CREATE_NO_WINDOW)


def extension_ok(process_name):
    """A supported browser whose extension reported recently and may run in private windows."""
    age = last_report_age(process_name)
    return (process_name in KNOWN_BROWSERS and age is not None and age <= EXTENSION_SILENT_SECONDS
            and extension_incognito_allowed(process_name) is not False)


class BrowserGuard:
    """check(foreground info) every poll from the tracker loop; on_resume() after the machine wakes up;
    start_problem() from any thread (WorkMode, before starting or resuming)."""

    def __init__(self, ui, work):
        self.ui = ui
        self.work = work
        self._started = time.monotonic()
        self._front_name = None
        self._front_since = time.monotonic()
        self._last_action = {}
        self._last_logged = {}
        self._last_warned = {}
        self._lock = threading.Lock()
        self._bad = {}  # browser -> the problem it had the last time it was in front (until it's fixed or closed)

    def on_resume(self):
        # the extension's heartbeat clock was asleep too: give it a fresh grace period
        self._started = time.monotonic()

    def problem(self, process_name):
        """Why this browser counts as tampered with, or None."""
        now = time.monotonic()
        if process_name in UNSUPPORTED_BROWSERS:
            return "it can't run the activity tracker extension"
        if process_name not in KNOWN_BROWSERS:
            return None
        if now - self._started >= EXTENSION_SILENT_SECONDS and now - self._front_since >= EXTENSION_GRACE_SECONDS:
            age = last_report_age(process_name)
            if age is None or age > EXTENSION_SILENT_SECONDS:
                return "its activity tracker extension isn't reporting (removed or turned off?)"
        if extension_incognito_allowed(process_name) is False:
            return "its activity tracker extension isn't allowed in private windows"
        return None

    def check(self, info):
        name = info.process_name if info else None
        if name != self._front_name:
            self._front_name = name
            self._front_since = time.monotonic()
        if not name or name not in KILLABLE_BROWSERS:
            return
        problem = self.problem(name)
        with self._lock:
            if problem:
                self._bad[name] = problem
            elif extension_ok(name):  # not just "in its grace period": it really reports again
                self._bad.pop(name, None)
        if problem:
            self._tamper(name, problem)

    def start_problem(self):
        """Why work mode can't start / resume right now (a browser with a problem is still running), or None.
        A remembered problem is dropped once the browser is closed or its extension reports properly again."""
        with self._lock:
            bad = dict(self._bad)
        if not bad:
            return None
        running = running_process_names()
        for name, problem in bad.items():
            if (running is not None and name not in running) or extension_ok(name):
                with self._lock:
                    if self._bad.get(name) == problem:
                        del self._bad[name]
                continue
            return f"{name} is open and {problem}.\n\n{HOW_TO_FIX}"
        return None

    def _tamper(self, name, problem):
        now = time.monotonic()
        text = f"{name}: {problem}."
        in_work_mode = self.work.pause_for_browser(f"{text}\n\n{HOW_TO_FIX}")  # its paused window says why
        if not in_work_mode and now - self._last_warned.get((name, problem), -EXTENSION_WARNING_REPEAT_SECONDS) \
                >= EXTENSION_WARNING_REPEAT_SECONDS:
            self._last_warned[(name, problem)] = now
            closing = "\n\nLockdown is on, so the browser is being closed." if LOCKDOWN_ENABLED else ""
            self.ui.call(self.ui.show_choice, WARNING_KEY, "Browser extension needed",
                         f"{text}\n\n{HOW_TO_FIX}\n\nWork mode can't be started until it's fixed.{closing}",
                         [("OK", None)])
        if not LOCKDOWN_ENABLED:
            if now - self._last_logged.get((name, problem), -LOG_REPEAT_SECONDS) >= LOG_REPEAT_SECONDS:
                self._last_logged[(name, problem)] = now
                log(f"tamper check (lockdown is off, so nothing was closed): {name}: {problem}")
            return
        if now - self._last_action.get(name, -TAMPER_REPEAT_SECONDS) < TAMPER_REPEAT_SECONDS:
            return
        self._last_action[name] = now
        log(f"tamper: closing {name}: {problem}")
        notify(f"Activity tracker closed {name}: {problem}.")
        threading.Thread(target=close_browser, args=(name,), name="close-browser", daemon=True).start()
