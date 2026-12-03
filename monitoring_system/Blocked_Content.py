import json

from Config import BLOCKED_CONTENT_PATH, BLOCKED_CATEGORY, BLOCKED_MESSAGE_KEY

'''
the one place that reads the blocked-content file. It lives outside the repo at BLOCKED_CONTENT_PATH
(<Config.SECRETS_DIR>/activity_tracker_blocked_content_SECRETS.json) and is treated like an API key: never write
its entries or its notification message into code, comments, docs, logs, test data, or commit
messages -- only load them at runtime.
File format (the blocked category has the same shape as a Categorizing_Items.json category):
    {
        "Blocked Content": {"<process name or website>": "<display name>", ...},
        "Notification Message": "<text of the push notification>"
    }
'''


def _load_file():
    """The whole file as a dict, or {} if it's missing or malformed."""
    try:
        with open(BLOCKED_CONTENT_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_blocked_items():
    """{raw name: display name} from the blocked-content file, or {} if it's missing or malformed
    (notifications and the GUI's blocked category then just stay empty)."""
    items = _load_file().get(BLOCKED_CATEGORY, {})
    return items if isinstance(items, dict) else {}


def is_blocked_name(name, blocked):
    """Whether a process name / website is in `blocked` (a set of lowercased load_blocked_items()
    keys). Websites also match on subdomains, like Push_Notifier: a blocked 'example.com' catches
    'm.example.com'."""
    name = name.lower()
    return name in blocked or any(name.endswith("." + b) for b in blocked)


def load_blocked_message():
    """The push notification text, or None if the file or the message is missing."""
    message = _load_file().get(BLOCKED_MESSAGE_KEY)
    return message.strip() if isinstance(message, str) and message.strip() else None
