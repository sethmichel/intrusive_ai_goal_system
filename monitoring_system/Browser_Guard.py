import subprocess
import threading
import time

from App_Log import log
from Config import (
    BROWSER_CLOSE_GRACE_SECONDS,
    EXTENSION_GRACE_SECONDS,
    EXTENSION_SILENT_SECONDS,
    LOCKDOWN_ENABLED,
    TAMPER_REPEAT_SECONDS,
    UNSUPPORTED_BROWSERS,
)
from Push_Notifier import notify
from Server import extension_incognito_allowed, last_report_age
from Tracker import KNOWN_BROWSERS

'''
part of lockdown (v1.5 part 1): the browser extension is what blocks websites, and it's easy to switch
off. So a browser in front whose extension isn't reporting counts as tampering:
  - a browser the extension can't run in (Firefox, Opera, ... -- Config.UNSUPPORTED_BROWSERS)
  - a supported browser that hasn't sent anything for EXTENSION_SILENT_SECONDS (the extension sends a
    heartbeat every 30s), once it's been in front for EXTENSION_GRACE_SECONDS
  - a supported browser whose extension says it isn't allowed in private windows (so incognito tabs
    would go unchecked)
With Config.LOCKDOWN_ENABLED the browser is asked to close (like clicking its X, so tabs restore next
time), force-killed BROWSER_CLOSE_GRACE_SECONDS later if it's still open, and you get a push. Without
it, tampering is only logged (the tracker's old "no extension" beep still works either way).

Browsers are the only programs this ever closes: killing anything else is too risky.
'''

KILLABLE_BROWSERS = KNOWN_BROWSERS | UNSUPPORTED_BROWSERS
CREATE_NO_WINDOW = 0x08000000
LOG_REPEAT_SECONDS = 600


def close_browser(process_name):
    """Politely close every window of a browser, then force-kill whatever's left. Browsers only."""
    if process_name not in KILLABLE_BROWSERS:
        raise ValueError(f"refusing to close {process_name!r}: only browsers are ever closed")
    subprocess.run(["taskkill", "/IM", process_name], capture_output=True, creationflags=CREATE_NO_WINDOW)
    time.sleep(BROWSER_CLOSE_GRACE_SECONDS)
    subprocess.run(["taskkill", "/F", "/T", "/IM", process_name], capture_output=True,
                   creationflags=CREATE_NO_WINDOW)


class BrowserGuard:
    """check(foreground info) every poll; on_resume() after the machine wakes up."""

    def __init__(self):
        self._started = time.monotonic()
        self._front_name = None
        self._front_since = time.monotonic()
        self._last_action = {}
        self._last_logged = {}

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
        if not name:
            return
        problem = self.problem(name)
        if problem:
            self._tamper(name, problem)

    def _tamper(self, name, problem):
        now = time.monotonic()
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
