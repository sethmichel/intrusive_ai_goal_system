import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from App_Log import log
from Config import DISCORD_INFO_PATH, NETWORK_TIMEOUT_SECONDS
from Push_Notifier import send_push_notification, split_text

'''
the Discord bot's connection to Discord: a bot that's in a server with the friend and you DMs either of you.
Plain Discord REST API over urllib, no gateway connection. This module only moves messages; it decides nothing.
  - to the friend: send_message, called only by Violations.py (the daily report and Claude's joke/poem after it).
  - to you: send_to_user (Violations.py's copy of each report) and, for everything in a conversation with you
    (questions, answers, reminders), post_to_user, called only by Discord_Inbox.py.
  - from you: open_user_dm, dm_messages and download_attachment, called only by Discord_Inbox.py (the one reader
    of your DMs; features go through it).
Text over Discord's 2000-character limit goes out as several messages, to either of you.

Everything about it is read from Config.DISCORD_INFO_PATH (outside the repo, never copied into it, never
logged), one JSON object of strings:
    "bot_token"                 the bot's token (Discord developer portal -> the application -> Bot)
    "friend_snowflake_id"       the friend's user id (Discord Developer Mode -> right-click them -> Copy User ID)
    "user_snowflake_id"         your own user id: the bot DMs you to approve Claude's addition to the report
                                (AI_Addition.py, v1.7) and reads your yes/no reply, and (v1.8) sends you a copy of
                                every report your friend gets, labeled as a copy (Violations.py), and (v1.8) asks for
                                tomorrow's alarm and takes the morning's photo (Alarm.py). Nothing else goes to you.
                                Your DMs with the bot are read only by Discord_Inbox.py, which decides which question
                                a message of yours answers.
                                Every message to you starts with an @-mention of you (this id), so it pings you;
                                the friend's messages never mention anyone.
  your own words, put above each kind of violation in the report (all optional; "\n" in the JSON is a line break;
  the keys are Violations.SECTIONS'):
    "failed_daily_work_goal_message"  missed / unset work goals, no 5-hour day in a week
    "app_closed_message"              the tracker was shut off (killed) outside an update window
    "update_window_mode_message"      an update window was opened
    "photo_check_message"             a photo check period missed, or a check changed / deleted / re-added (v1.8)
    "alarm_check_message"             a wake-up alarm photo missed, or the alarm turned off (v1.8)
    "oura_bedtime_message"            in bed too late (v2.0)
    "oura_sleep_data_missing_message" nights in a row without sleep data (v2.0)
    "failed_subgoal_message"          an overdue subgoal, or no next subgoal set in time (long-term goals
                                      themselves have no due date, so they have no message of their own)
    "synced_late_message"             the other computer's data arrived over a day late (two-machine sync)
    "device_went_silent_message"      the other computer hasn't checked in for a week (two-machine sync)
Other keys in the file (app_id, public_key, friend_name, ...) are ignored.

For a DM to go through, the bot has to share a server with the friend, the friend has to allow DMs
from that server's members, and the bot has to have connected to Discord's gateway at least once
(true for any bot that has ever been online).

send_message() tries once and reports why it failed; Violations.py decides about retrying. Logs hold only
HTTP status codes and Discord's numeric error codes, never the token or URLs with it.
`python Discord_Notifier.py --test` sends a test DM (and pushes the same text to the phone).
'''

API_BASE = "https://discord.com/api/v10"
# Discord's API wants a "DiscordBot (url, version)" user agent; Python's default one gets refused
USER_AGENT = "DiscordBot (https://localhost, 1.0)"
TOKEN_KEY = "bot_token"
FRIEND_KEY = "friend_snowflake_id"
USER_KEY = "user_snowflake_id"
MAX_MESSAGE_LENGTH = 2000  # Discord's limit per message; longer text goes out as several messages
TEST_MESSAGE = "this is a test message sent during bug fixes"

MESSAGES_PER_REQUEST = 100  # Discord's limit
SNOWFLAKE_EPOCH_MS = 1420070400000  # a Discord id holds the moment it was made, in ms since 2015
ATTACHMENT_HOSTS = ("cdn.discordapp.com", "media.discordapp.net")
MAX_ATTACHMENT_BYTES = 32 * 1024 * 1024

# Discord's numeric error codes worth explaining in the log (their text never includes the token)
ERROR_HINTS = {
    # (they apply to whoever was being messaged: the friend or you)
    50007: "that person doesn't accept DMs from this bot (no shared server, or DMs from server members are off)",
    10013: "there's no Discord user with that id (friend_snowflake_id / user_snowflake_id)",
    50035: "that user id isn't a valid Discord id (friend_snowflake_id / user_snowflake_id)",
}


def _read_info_file():
    """The info file's string values by key (keys lowercased, values stripped), or None if it can't be read or
    isn't a JSON object."""
    try:
        with open(DISCORD_INFO_PATH, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return {str(key).strip().lower(): value.strip() for key, value in data.items() if isinstance(value, str)}


def load_section_message(key):
    """Your words for one kind of violation, or None if there aren't any."""
    return (_read_info_file() or {}).get(key) or None


def friend_problem():
    """Why the info file doesn't let the bot message the friend (nothing secret in it), or "" if it does."""
    values = _read_info_file()
    if values is None:
        return "the Discord info file is missing, can't be read or isn't valid JSON"
    if not values.get(TOKEN_KEY):
        return f"the Discord info file has no {TOKEN_KEY}"
    friend = values.get(FRIEND_KEY)
    if not friend:
        return f"your friend's Discord id ({FRIEND_KEY}) is missing from the Discord info file"
    if not friend.isdigit():
        return f"your friend's Discord id ({FRIEND_KEY}) in the Discord info file isn't a number"
    return ""


def _post(token, path, payload):
    """POST JSON to the Discord API; returns the decoded reply. Raises urllib errors."""
    return _request(token, "POST", path, payload)


def _request(token, method, path, payload=None):
    """One Discord API request; returns the decoded reply. Raises urllib errors."""
    headers = {"Authorization": f"Bot {token}", "User-Agent": USER_AGENT}
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(API_BASE + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(request, timeout=NETWORK_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8") or "{}")


def _token():
    """The bot's token, or None. Doesn't depend on the friend's id: messages to you need only yours."""
    token = (_read_info_file() or {}).get(TOKEN_KEY) or ""
    if token.lower().startswith("bot "):
        token = token[4:].strip()  # tolerate the "Bot " prefix being pasted in too
    return token or None


def load_user_id():
    """Your own Discord user id (user_snowflake_id), or None."""
    value = (_read_info_file() or {}).get(USER_KEY, "")
    return value if value.isdigit() else None


def user_problem():
    """Why the info file doesn't let the bot message you (nothing secret in it), or "" if it does: the token and your
    own id are all it needs (not the friend's)."""
    return _user_problem(_token(), load_user_id())


def _to_user(user, text, limit=MAX_MESSAGE_LENGTH):
    """A message to you: @-mentions you first, so Discord pings you, and allows no other ping (a mention needs your
    id; a name typed after an @ doesn't ping anyone). user None: the text as it is."""
    if not user:
        return {"content": text[:limit]}
    mention = f"<@{user}> "
    return {"content": mention + text[:limit - len(mention)], "allowed_mentions": {"users": [user]}}


def _failure(e):
    """Why a request failed, with nothing secret in it (never the token or a URL with it)."""
    if isinstance(e, urllib.error.HTTPError):
        return _describe_http_error(e)
    return f"{type(e).__name__} (offline?)"


def _open_dm(token, recipient):
    """(the bot's DM channel id with `recipient` or None, why not). Never raises."""
    try:
        channel_id = _post(token, "/users/@me/channels", {"recipient_id": recipient}).get("id")
    except (urllib.error.URLError, OSError, ValueError) as e:  # HTTPError is a URLError
        return None, _failure(e)
    return (str(channel_id), "") if channel_id else (None, "Discord didn't open a DM channel")


def _post_pieces(token, channel_id, text, user=None, reply_to=None):
    """Post `text` in a DM channel, as several messages if it's over Discord's limit. user: your id, for a message to
    you (each piece @-mentions you); None for the friend (no mention). reply_to: the first piece is a Discord reply to
    that message. Returns (the ids of the pieces posted, oldest first; why the rest weren't, or ""). Never raises."""
    limit = MAX_MESSAGE_LENGTH - (len(f"<@{user}> ") if user else 0)
    ids = []
    for piece in split_text(text, limit):
        payload = _to_user(user, piece)
        if reply_to and not ids:
            payload["message_reference"] = {"message_id": str(reply_to), "fail_if_not_exists": False}
        try:
            ids.append(str(_post(token, f"/channels/{channel_id}/messages", payload).get("id") or ""))
        except (urllib.error.URLError, OSError, ValueError) as e:
            return [i for i in ids if i], _failure(e)
    return [i for i in ids if i], ""


def _user_problem(token, user):
    if not token:
        return f"the Discord info file has no {TOKEN_KEY}"
    return "" if user else f"your own Discord id ({USER_KEY}) is missing from the Discord info file or isn't a number"


def send_to_user(text):
    """DM YOU (user_snowflake_id, never the friend), each message @-mentioning you. Returns (ok, why). Never raises."""
    token, user = _token(), load_user_id()
    channel_id, why = (None, _user_problem(token, user)) if not token or not user else _open_dm(token, user)
    if channel_id:
        _, why = _post_pieces(token, channel_id, text, user=user)
    if why:
        log(f"Discord message to you not sent: {why}")
        return False, why
    log("Discord message to you sent")
    return True, ""


def post_to_user(channel_id, text, reply_to=None):
    """Post in the DM channel the bot has with you (open_user_dm), @-mentioning you, as several messages if it's long
    (reply_to: the first one is a Discord reply to that message). Returns the ids of the messages posted, oldest
    first ([] if none was). Discord_Inbox.py posts everything the bot says in a conversation with you through this."""
    token, user = _token(), load_user_id()
    if not token or not user:
        log(f"Discord message to you not sent: {_user_problem(token, user)}")
        return []
    ids, why = _post_pieces(token, channel_id, text, user=user, reply_to=reply_to)
    if why:
        log(f"Discord message to you {'only partly sent' if ids else 'not sent'}: {why}")
    return ids


# ── the DM channel with you, read only by Discord_Inbox.py ──

def snowflake_time(snowflake):
    """When a Discord message was sent (local time), from its id: Discord's own clock, and it can't be edited."""
    return datetime.fromtimestamp(((int(snowflake) >> 22) + SNOWFLAKE_EPOCH_MS) / 1000)


def snowflake_at(moment):
    """The id a message sent at `moment` (local time) would start from, to read the messages after it."""
    return str(max(0, int(moment.timestamp() * 1000) - SNOWFLAKE_EPOCH_MS) << 22)


def open_user_dm():
    """(channel id or None, why not) of the bot's DM channel with you."""
    token, user = _token(), load_user_id()
    if not token or not user:
        return None, _user_problem(token, user)
    return _open_dm(token, user)


def _message(raw, user):
    edited = None
    if raw.get("edited_timestamp"):
        try:
            edited = datetime.fromisoformat(raw["edited_timestamp"]).astimezone().replace(tzinfo=None)
        except (TypeError, ValueError):
            pass
    return {"id": str(raw["id"]), "mine": (raw.get("author") or {}).get("id") == user, "text": raw.get("content") or "",
            "sent_at": snowflake_time(raw["id"]), "edited_at": edited,
            "attachments": [{"id": str(a.get("id")), "url": a.get("url") or "", "name": a.get("filename") or ""}
                            for a in raw.get("attachments") or [] if isinstance(a, dict)],
            "answers": _replies_to(raw)}


def _replies_to(raw):
    """The id of the message `raw` is a Discord Reply to, or "". A forwarded message has a reference too (type 1), but
    it isn't a Reply."""
    reference = raw.get("message_reference")
    if not isinstance(reference, dict) or reference.get("type", 0) != 0:
        return ""
    return str(reference.get("message_id") or "")


def dm_messages(channel_id, after_id):
    """(every message in the DM channel after after_id, oldest first, or None; why not). Each: {"id", "mine" (you sent it,
    not the bot), "text", "sent_at" / "edited_at" (local time, Discord's clock), "attachments" [{"id", "url",
    "name"}], "answers" (the id of the message it's a Discord Reply to, or "")}."""
    token, user = _token(), load_user_id()
    if not token or not user:
        return None, f"the Discord info file has no {USER_KEY if token else TOKEN_KEY}"
    found, after = {}, int(after_id or 0)
    try:
        while True:
            batch = _request(token, "GET",
                             f"/channels/{channel_id}/messages?after={after}&limit={MESSAGES_PER_REQUEST}")
            if not isinstance(batch, list):
                return None, "an unexpected answer from Discord"
            batch = [m for m in batch if isinstance(m, dict) and str(m.get("id") or "").isdigit()]
            for m in batch:
                found[int(m["id"])] = _message(m, user)
            if len(batch) < MESSAGES_PER_REQUEST:
                return [found[i] for i in sorted(found)], ""
            after = max(int(m["id"]) for m in batch)
    except (urllib.error.URLError, OSError, ValueError) as e:
        return None, _failure(e)


def download_attachment(url):
    """(a photo's bytes or None, why not, whether trying again could help). Only from Discord's own file servers."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in ATTACHMENT_HOSTS:
        return None, "it isn't on Discord's file server", False
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # no token: it isn't needed here
        with urllib.request.urlopen(request, timeout=NETWORK_TIMEOUT_SECONDS) as response:
            data = response.read(MAX_ATTACHMENT_BYTES + 1)
    except urllib.error.HTTPError as e:
        return None, f"HTTP {e.code}", e.code >= 500 or e.code == 429
    except (urllib.error.URLError, OSError, ValueError) as e:
        return None, f"{type(e).__name__} (offline?)", True
    if len(data) > MAX_ATTACHMENT_BYTES:
        return None, "it's too big", False
    return data, "", False


def _describe_http_error(e):
    """'HTTP 403, Discord error 50007 (hint)' -- only status and Discord's numeric code, nothing secret."""
    code = None
    try:
        code = json.loads(e.read().decode("utf-8")).get("code")
    except (ValueError, AttributeError, OSError):
        pass
    if e.code == 401:
        return "HTTP 401: the bot token was refused (wrong, or reset in the developer portal)"
    text = f"HTTP {e.code}" + (f", Discord error {code}" if code else "")
    hint = ERROR_HINTS.get(code)
    return f"{text} ({hint})" if hint else text


def send_message(text):
    """DM the friend `text` (several messages if it's over Discord's limit). Returns (ok, why): why is ""
    on success, otherwise a reason with nothing secret in it. Never raises; blocks for the network."""
    problem = friend_problem()
    if problem:
        log(f"Discord message to the friend not sent: {problem}")
        return False, problem
    token, friend = _token(), _read_info_file()[FRIEND_KEY]
    channel_id, why = _open_dm(token, friend)
    if channel_id:
        _, why = _post_pieces(token, channel_id, text)
    if why:
        log(f"Discord message to the friend not sent: {why}")
        return False, why
    log("Discord message to the friend sent")
    return True, ""


if __name__ == "__main__":
    if sys.argv[1:2] == ["--test-me"]:
        ok, why = send_to_user(TEST_MESSAGE)
        print("sent to you" if ok else f"failed: {why}")
        sys.exit(0 if ok else 1)
    if sys.argv[1:2] != ["--test"]:
        print("usage: python Discord_Notifier.py --test       (DMs the FRIEND a test message)\n"
              "       python Discord_Notifier.py --test-me    (DMs you, user_snowflake_id)")
        sys.exit(2)
    if friend_problem():
        print(f"not configured: {friend_problem()} ({DISCORD_INFO_PATH})")
        sys.exit(1)
    ok, why = send_message(TEST_MESSAGE)
    send_push_notification(f"Your friend was just messaged on Discord:\n\n{TEST_MESSAGE}" if ok else
                           f"Test Discord message FAILED: {why}")
    print("sent" if ok else f"failed: {why}")
    sys.exit(0 if ok else 1)
