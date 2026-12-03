import json
import sys
import urllib.error
import urllib.request

from App_Log import log
from Config import DISCORD_INFO_PATH
from Push_Notifier import send_push_notification

'''
messages a friend on Discord when work goals are missed (see Work_Goals.py): a bot that's in a server
we're both in sends them a direct message. Plain Discord REST API over urllib, no gateway connection.

Everything about it is read from Config.DISCORD_INFO_PATH (outside the repo, never copied into it, never
logged), one "key=value" per line:
    bot_token=...             the bot's token (Discord developer portal -> the application -> Bot)
    friend_snowflake_id=...   the friend's user id (Discord Developer Mode -> right-click them -> Copy User ID)
    message=...               optional: your own words, put at the top of every alert (Work_Goals adds the
                              missed days below it). One line; write \\n for a line break.

For a DM to go through, the bot has to share a server with the friend, the friend has to allow DMs
from that server's members, and the bot has to have connected to Discord's gateway at least once
(true for any bot that has ever been online).

There's no queue or retry: send_message() tries once, and a failure is logged and dropped. Work_Goals
calls it at most once a day. Every send, sent or failed, also pushes a short Pushover status to the
phone (never the message itself), so a setup that breaks months later doesn't go unnoticed.
`python Discord_Notifier.py --test` sends a test DM to check the setup.
'''

API_BASE = "https://discord.com/api/v10"
# Discord's API wants a "DiscordBot (url, version)" user agent; Python's default one gets refused
USER_AGENT = "DiscordBot (https://localhost, 1.0)"
TOKEN_KEY = "bot_token"
FRIEND_KEY = "friend_snowflake_id"
MESSAGE_KEY = "message"
MAX_MESSAGE_LENGTH = 2000  # Discord's limit per message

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


def load_friend_message():
    """The `message=` text from the info file (\\n turned into line breaks), or None if there isn't one."""
    values = _read_info_file() or {}
    text = values.get(MESSAGE_KEY, "").replace("\\n", "\n").strip()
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
    request = urllib.request.Request(
        API_BASE + path,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Authorization": f"Bot {token}", "Content-Type": "application/json", "User-Agent": USER_AGENT},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8") or "{}")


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


def _send(text):
    """One try at DMing the friend: (True, "") or (False, why). Never raises; `why` holds nothing secret."""
    config = load_discord_config()
    if config is None:
        return False, "the Discord info file is missing or incomplete"
    token = config[TOKEN_KEY]
    if len(text) > MAX_MESSAGE_LENGTH:
        text = text[:MAX_MESSAGE_LENGTH - 1] + "…"
    try:
        channel = _post(token, "/users/@me/channels", {"recipient_id": config[FRIEND_KEY]})
        channel_id = channel.get("id")
        if not channel_id:
            return False, "Discord didn't open a DM channel"
        _post(token, f"/channels/{channel_id}/messages", {"content": text})
    except urllib.error.HTTPError as e:
        return False, _describe_http_error(e)
    except (urllib.error.URLError, OSError, ValueError) as e:
        # only the exception type: never anything that could carry the token
        return False, f"{type(e).__name__} (offline?)"
    return True, ""


def send_message(text):
    """DM the friend once, then push the outcome to the phone. Returns True if Discord accepted it.
    Never raises, never logs secrets. Blocks for the network (callers run it off the main loop)."""
    ok, why = _send(text)
    log("friend alert sent on Discord" if ok else f"friend alert not sent: {why}")
    # the status only, never the message: Pushover isn't where the friend alert's text belongs
    send_push_notification("Work goal alert: your friend's Discord message was sent." if ok else
                           f"Work goal alert FAILED, your friend was not messaged: {why}. "
                           "Check activity_tracker.log.")
    return ok


if __name__ == "__main__":
    if sys.argv[1:2] != ["--test"]:
        print("usage: python Discord_Notifier.py --test    (DMs the friend a test message)")
        sys.exit(2)
    if not is_configured():
        print(f"not configured: {DISCORD_INFO_PATH} is missing, or bot_token / friend_snowflake_id is empty")
        sys.exit(1)
    ok = send_message("Test message from my activity tracker's work goal alerts. You can ignore this one.")
    print("sent" if ok else "failed -- the reason is in activity_tracker.log")
    sys.exit(0 if ok else 1)
