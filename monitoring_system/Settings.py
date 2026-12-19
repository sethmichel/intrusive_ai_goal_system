import os
from datetime import datetime

import Sync
from Config import DATA_DIR
from Json_Files import locked, read_json, write_json

'''
toggles both machines share (v1.7), so a switch flipped on the laptop is also flipped on the PC.

File, in this machine's sync folder (Sync.SETTINGS), or data/settings.json when sync is off:
  {"<name>": {"value": ..., "updated_at": "<iso time>"}}
Each machine writes only its own copy; reading takes, per name, the value changed most recently on any machine.

Names in use: sleep_rules_from (v2.0, Sleep.py: the day the sleep rules first ran). (v1.7's treadmill_enabled went with the treadmill trial in v1.8; an old copy of it
in the file is just ignored).
'''

LOCAL_PATH = os.path.join(DATA_DIR, "settings.json")
PATH = Sync.own_path(Sync.SETTINGS, LOCAL_PATH)


def get(name, default=None):
    best = None
    for _, data in Sync.read_all(Sync.SETTINGS, LOCAL_PATH, {}):
        entry = data.get(name) if isinstance(data, dict) else None
        if isinstance(entry, dict) and "value" in entry:
            if best is None or str(entry.get("updated_at") or "") > str(best.get("updated_at") or ""):
                best = entry
    return default if best is None else best["value"]


def set_value(name, value, now=None):
    now = now or datetime.now()
    with locked(PATH):
        data = read_json(PATH, {})
        data[name] = {"value": value, "updated_at": now.isoformat(timespec="seconds")}
        write_json(PATH, data)
