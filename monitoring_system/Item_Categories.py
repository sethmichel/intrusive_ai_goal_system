import json
import os
import tempfile

from Blocked_Content import is_blocked_name, load_blocked_items
from Config import CATEGORIZING_ITEMS_PATH, BLOCKED_CATEGORY
from Summary_Reader import UNCATEGORIZED

'''
write side of data/Categorizing_Items.json, for the GUI's "categorize" dropdown on the monitoring
screen (Summary_Reader.py is the read side). Moving an item keeps the display name it already had
(e.g. "example game.exe": "Example Game" stays "Example Game" under its new category); an item
that wasn't in the file yet is added under its raw name, as is ("example.com": "example.com").
Blocked content is never written here -- it lives only in the blocked-content file outside the repo
(see Blocked_Content.py), so any name matching it is skipped.
'''

RESERVED_CATEGORY_NAMES = {BLOCKED_CATEGORY.lower(), UNCATEGORIZED.lower()}


def _read_file():
    """The file as a dict, or {} if it doesn't exist yet. Raises ValueError if it exists but can't be
    parsed -- writing then would wipe out whatever is in it."""
    try:
        with open(CATEGORIZING_ITEMS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except ValueError as e:
        raise ValueError(f"{CATEGORIZING_ITEMS_PATH} isn't valid JSON, so it wasn't changed: {e}") from e
    if not isinstance(data, dict):
        raise ValueError(f"{CATEGORIZING_ITEMS_PATH} isn't a JSON object, so it wasn't changed.")
    return data


def _write_file(data):
    """Write to a temp file in the same folder, then os.replace() it into place, so a crash
    mid-write can't leave the file half-written."""
    dir_name = os.path.dirname(CATEGORIZING_ITEMS_PATH)
    os.makedirs(dir_name, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=4, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp_path, CATEGORIZING_ITEMS_PATH)
    except BaseException:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def get_category_names():
    """Categories in Categorizing_Items.json, in file order (the blocked category is never one of
    them). [] if the file is missing or malformed."""
    try:
        data = _read_file()
    except ValueError:
        return []
    return [c for c, items in data.items() if isinstance(items, dict) and c != BLOCKED_CATEGORY]


def check_new_category_name(name):
    """Return the cleaned-up name, or raise ValueError saying why it can't be used."""
    name = name.strip()
    if not name:
        raise ValueError("Type a category name.")
    if name.lower() in RESERVED_CATEGORY_NAMES:
        raise ValueError(f"\"{name}\" is reserved, pick another name.")
    # "Apps" / "Websites" would show up as kind "App" / "Website", same as uncategorized items
    if name.lower().rstrip("s") in ("app", "website"):
        raise ValueError(f"\"{name}\" would look the same as uncategorized items, pick another name.")
    return name


def set_category(raw_names, category):
    """Move each raw process name / website into `category` (created at the end of the file if it's
    new), or out of every category if `category` is None. Returns (changed, skipped_blocked) counts."""
    data = _read_file()
    blocked = {name.lower() for name in load_blocked_items()}
    if category is not None and category not in data:
        category = check_new_category_name(category)
        data[category] = {}

    changed = skipped_blocked = 0
    for raw_name in raw_names:
        if is_blocked_name(raw_name, blocked):
            skipped_blocked += 1
            continue
        display_name = raw_name
        for cat, items in data.items():
            if not isinstance(items, dict) or cat == BLOCKED_CATEGORY:
                continue
            for key in [k for k in items if k.lower() == raw_name.lower()]:
                display_name = items.pop(key)
        if category is not None:
            data[category][raw_name] = display_name
        changed += 1

    if changed:
        _write_file(data)
    return changed, skipped_blocked
