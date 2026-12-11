import json
import sys
import urllib.error
import urllib.request

from App_Log import log
from Config import DISCORD_INFO_PATH, NETWORK_TIMEOUT_SECONDS
from Push_Notifier import send_push_notification, split_text

'''
messages a friend on Discord: a bot that's in a server we're both in sends them a direct message. Plain
Discord REST API over urllib, no gateway connection. Only Violations.py sends real messages (the daily
report, one a day); see there for when and what.

Everything about it is read from Config.DISCORD_INFO_PATH (outside the repo, never copied into it, never
logged), one "key=value" per line:
    bot_token=...               the bot's token (Discord developer portal -> the application -> Bot)
    friend_snowflake_id=...     the friend's user id (Discord Developer Mode -> right-click them -> Copy User ID)
    user_snowflake_id=...       your own user id: the bot DMs you to approve Claude's addition to the report
                                (AI_Addition.py, v1.7) and reads your yes/no reply. Nothing else ever goes to you.
  your own words, put above each kind of violation in the report (all optional; write \\n for a line break):
    failed_workgoal_message=...   missed / unset work goals, no 5-hour day in a week
    app_exited_out_message=...    the tracker was shut off (killed) outside an update window
    update_window_mode_message=...  an update window was opened
    photo_check_message=...       a photo check period missed, or a check changed / deleted / re-added (v1.8)
    library_message=...           v1.6-v1.7's library visits (only for old violations still in the file)
    failed_subgoal_message=...    an overdue subgoal, or no next subgoal set in time (long-term goals
                                  themselves have no due date, so they have no message of their own)
    synced_late_message=...       the other computer's data arrived over a day late (two-machine sync)
    went_silent_message=...       the other computer hasn't checked in for a week (two-machine sync)
    (message=... is v1.5's name for failed_workgoal_message and still works)
Other keys in the file (app_id, public_key, ...) are ignored.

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
LEGACY_MESSAGE_KEY = "message"
MAX_MESSAGE_LENGTH = 2000  # Discord's limit per message; longer text goes out as several messages
TEST_MESSAGE = "this is a test message sent during bug fixes"

# Discord's numeric error codes worth explaining in the log (their text never includes the token)
ERROR_HINTS = {
    50007: "the friend doesn't accept DMs from this bot (no shared server, or DMs from server members are off)",
    10013: "there's no Discord user with that friend_snowflake_id",
    50035: "friend_snowflake_id isn't a valid user id",
}


def _read_info_file():
    """The info file's key=value lines as a dict (keys lowercased), or None if it can't be read."""
    try:
        with open(DISCORD_INFO_PATH, "r", encoding="utf-8-sig") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    values = {}
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip().lower()] = value.strip().strip('"').strip("'")
    return values


def load_section_message(key, fallback_key=None):
    """Your words for one kind of violation (\\n turned into line breaks), or None if there aren't any."""
    values = _read_info_file() or {}
    text = values.get(key, "") or (values.get(fallback_key, "") if fallback_key else "")
    text = text.replace("\\n", "\n").strip()
    return text or None


def load_discord_config():
    """{"bot_token", "friend_snowflake_id"} from the info file, or None if it's missing or incomplete."""
    values = _read_info_file()
    if values is None:
        return None
    token, friend = values.get(TOKEN_KEY), values.get(FRIEND_KEY)
    if not token or not friend or not friend.isdigit():
        return None
    if token.lower().startswith("bot "):
        token = token[4:].strip()  # tolerate the "Bot " prefix being pasted in too
    return {TOKEN_KEY: token, FRIEND_KEY: friend}


def is_configured():
    return load_discord_config() is not None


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
    config = load_discord_config()
    return config[TOKEN_KEY] if config else None


def load_user_id():
    """Your own Discord user id (user_snowflake_id), or None."""
    value = (_read_info_file() or {}).get(USER_KEY, "")
    return value if value.isdigit() else None


def send_to_user(text):
    """DM YOU (user_snowflake_id, never the friend). Returns (ok, why, channel id, id of the last message sent).
    Never raises."""
    token, user = _token(), load_user_id()
    if not token or not user:
        return False, "the Discord info file has no bot_token or user_snowflake_id", None, None
    try:
        channel_id = _post(token, "/users/@me/channels", {"recipient_id": user}).get("id")
        if not channel_id:
            return False, "Discord didn't open a DM channel", None, None
        message_id = None
        for piece in split_text(text, MAX_MESSAGE_LENGTH):
            message_id = _post(token, f"/channels/{channel_id}/messages", {"content": piece}).get("id")
    except urllib.error.HTTPError as e:
        why = _describe_http_error(e)
    except (urllib.error.URLError, OSError, ValueError) as e:
        why = f"{type(e).__name__} (offline?)"
    else:
        log("Discord message to you sent")
        return True, "", channel_id, message_id
    log(f"Discord message to you not sent: {why}")
    return False, why, None, None


def reply_in_channel(channel_id, text):
    """Post in a DM channel the bot already has with you (an answer to your reply). Returns ok."""
    token = _token()
    if not token:
        return False
    try:
        _post(token, f"/channels/{channel_id}/messages", {"content": text})
        return True
    except (urllib.error.URLError, OSError, ValueError) as e:
        log(f"Discord reply to you not sent: {type(e).__name__}")
        return False


def user_replies(channel_id, after_id):
    """Your messages in the DM channel after message after_id, oldest first: [(id, text)]. None if Discord
    couldn't be asked. Only your own messages count (the bot's are skipped)."""
    token, user = _token(), load_user_id()
    if not token or not user:
        return None
    try:
        messages = _request(token, "GET", f"/channels/{channel_id}/messages?after={after_id}&limit=50")
    except urllib.error.HTTPError as e:
        log(f"Discord: couldn't read your replies: {_describe_http_error(e)}")
        return None
    except (urllib.error.URLError, OSError, ValueError) as e:
        log(f"Discord: couldn't read your replies: {type(e).__name__}")
        return None
    if not isinstance(messages, list):
        return None
    mine = [(m.get("id"), m.get("content") or "") for m in messages
            if isinstance(m, dict) and (m.get("author") or {}).get("id") == user]
    return sorted(mine, key=lambda m: int(m[0] or 0))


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
    config = load_discord_config()
    if config is None:
        return False, "the Discord info file is missing or incomplete"
    token = config[TOKEN_KEY]
    try:
        channel = _post(token, "/users/@me/channels", {"recipient_id": config[FRIEND_KEY]})
        channel_id = channel.get("id")
        if not channel_id:
            return False, "Discord didn't open a DM channel"
        for piece in split_text(text, MAX_MESSAGE_LENGTH):
            _post(token, f"/channels/{channel_id}/messages", {"content": piece})
    except urllib.error.HTTPError as e:
        why = _describe_http_error(e)
    except (urllib.error.URLError, OSError, ValueError) as e:
        # only the exception type: never anything that could carry the token
        why = f"{type(e).__name__} (offline?)"
    else:
        log("Discord message to the friend sent")
        return True, ""
    log(f"Discord message to the friend not sent: {why}")
    return False, why


if __name__ == "__main__":
    if sys.argv[1:2] == ["--test-me"]:
        ok, why, _, _ = send_to_user(TEST_MESSAGE)
        print("sent to you" if ok else f"failed: {why}")
        sys.exit(0 if ok else 1)
    if sys.argv[1:2] != ["--test"]:
        print("usage: python Discord_Notifier.py --test       (DMs the FRIEND a test message)\n"
              "       python Discord_Notifier.py --test-me    (DMs you, user_snowflake_id)")
        sys.exit(2)
    if not is_configured():
        print(f"not configured: {DISCORD_INFO_PATH} is missing, or bot_token / friend_snowflake_id is empty")
        sys.exit(1)
    ok, why = send_message(TEST_MESSAGE)
    send_push_notification(f"Your friend was just messaged on Discord:\n\n{TEST_MESSAGE}" if ok else
                           f"Test Discord message FAILED: {why}")
    print("sent" if ok else f"failed: {why}")
    sys.exit(0 if ok else 1)
