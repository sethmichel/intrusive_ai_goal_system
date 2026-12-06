import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from Blocked_Content import load_blocked_items, load_blocked_message
from Config import (
    BLOCKED_CONTENT_PATH,
    PUSH_SECRETS_PATH,
    BLOCKED_NOTIFICATION_PRIORITY,
    BLOCKED_REPEAT_SECONDS,
    BLOCKED_MIN_GAP_SECONDS,
    NETWORK_TIMEOUT_SECONDS,
)

'''
all Pushover pushes to the phone. send_push_notification() / notify() send one; send_long_push() /
notify_long() split text past Pushover's 1024-character limit into numbered parts (v1.6 violations and the
friend's report, which are pushed word for word -- see Violations.py).

It also sends a Pushover notification when the focused app/website is in the blocked-content
file (BLOCKED_CONTENT_PATH, outside the repo -- see Blocked_Content.py). Notifies on entering a blocked item,
then again every BLOCKED_REPEAT_SECONDS while it stays focused. Sends run on a daemon thread so
a slow or offline network never stalls the polling loop. The notification text is also read from
the blocked-content file (it's sensitive too); if it's missing, nothing is sent.

Credentials are read from PUSH_SECRETS_PATH (outside the repo, "USER_KEY = ..." / "API_TOKEN = ..."
lines). If that file is missing or incomplete, notifications are disabled and the tracker runs as normal.

Pushover priority (-2 to 2):
    -2: no notification, just badge/history
    -1: no sound or vibration
     0: normal
     1: high, bypasses quiet hours
     2: emergency, requires acknowledgment (needs extra retry/expire params, not supported here)
'''

PUSHOVER_URL = "https://api.pushover.net/1/messages.json"
PUSHOVER_MAX_LENGTH = 1024  # Pushover cuts messages off here; send_long_push() splits instead


def _load_credentials():
    """Parse the secrets file into (user_key, api_token), or None if unusable."""
    try:
        with open(PUSH_SECRETS_PATH, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    values = {}
    for line in lines:
        if "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    user_key = values.get("USER_KEY")
    api_token = values.get("API_TOKEN")
    if not user_key or not api_token:
        return None
    return user_key, api_token


def send_push_notification(message, priority=0):
    """POST one message to Pushover. Returns True on success. Never raises."""
    credentials = _load_credentials()
    if credentials is None:
        print("Push notification skipped: secrets file missing or incomplete.")
        return False
    user_key, api_token = credentials
    data = urllib.parse.urlencode({
        "token": api_token,
        "user": user_key,
        "message": message,
        "priority": priority,
    }).encode()
    try:
        with urllib.request.urlopen(PUSHOVER_URL, data=data, timeout=NETWORK_TIMEOUT_SECONDS) as response:
            return response.status == 200
    except (urllib.error.URLError, OSError) as e:
        # don't print the exception body: an HTTPError's URL/response could echo the token
        print(f"Push notification failed: {type(e).__name__}")
        return False


def _send_async(message, priority):
    threading.Thread(target=send_push_notification, args=(message, priority), daemon=True).start()


def notify(message, priority=0):
    """Send a push in the background (never blocks, never raises). Silently skipped without credentials."""
    _send_async(message, priority)


def split_text(text, limit):
    """Pieces of at most `limit` characters, broken at line ends where possible."""
    pieces = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut <= limit // 2:
            cut = limit
        pieces.append(text[:cut].rstrip())
        text = text[cut:].lstrip("\n")
    if text.strip():
        pieces.append(text)
    return pieces


def send_long_push(message, priority=0):
    """Like send_push_notification, but text over Pushover's 1024-character limit goes out as numbered
    parts instead of being cut off. Blocks for the network; True only if every part went through."""
    parts = split_text(message, PUSHOVER_MAX_LENGTH - 12)
    if len(parts) > 1:
        parts = [f"({i}/{len(parts)}) {part}" for i, part in enumerate(parts, 1)]
    return all([send_push_notification(part, priority) for part in parts])


def notify_long(message, priority=0):
    """send_long_push in the background (never blocks, never raises)."""
    threading.Thread(target=send_long_push, args=(message, priority), daemon=True).start()


class BlockedContentNotifier:
    """Call check(app, website) every poll. Reloads the blocked list and message whenever their file changes."""

    def __init__(self):
        self._blocked = set()
        self._message = None
        self._mtime = None
        self._current_key = None  # blocked item currently focused, or None
        self._last_sent = None    # time.monotonic() of the last notification

    def _reload_if_changed(self):
        try:
            mtime = os.path.getmtime(BLOCKED_CONTENT_PATH)
        except OSError:
            self._blocked = set()
            self._message = None
            self._mtime = None
            return
        if mtime == self._mtime:
            return
        self._mtime = mtime
        self._blocked = {name.lower() for name in load_blocked_items()}
        self._message = load_blocked_message()
        if self._blocked and self._message is None:
            print("Blocked-content notifications disabled: no notification message in the blocked-content file.")

    def is_blocked_app(self, app):
        """Whether a (non-browser) process name is on the blocked-content list -- for the block overlay."""
        self._reload_if_changed()
        return bool(app) and app.lower() in self._blocked

    def _match(self, app, website):
        """Return the blocked entry matching this activity, or None. Websites also match on
        subdomains (a blocked 'example.com' catches 'm.example.com')."""
        if website:
            site = website.lower()
            for blocked in self._blocked:
                if site == blocked or site.endswith("." + blocked):
                    return blocked
        if app and app.lower() in self._blocked:
            return app.lower()
        return None

    def check(self, app, website):
        self._reload_if_changed()
        key = self._match(app, website)
        if key is None:
            self._current_key = None
            return

        now = time.monotonic()
        entered = key != self._current_key
        self._current_key = key
        since_last = float("inf") if self._last_sent is None else now - self._last_sent
        if self._message is None:
            return
        if (entered and since_last >= BLOCKED_MIN_GAP_SECONDS) or since_last >= BLOCKED_REPEAT_SECONDS:
            self._last_sent = now
            _send_async(self._message, BLOCKED_NOTIFICATION_PRIORITY)
