import os

import Sync
from Config import HEALTH_DIR
from Json_Files import locked, read_json, write_json

'''
v2.0 (rough draft): where gym sessions are kept. Exercise.py adds them; Photo_Checks.used_hashes reads their
fingerprints, so a photo counts once across both (that's why this is its own file: neither imports the other).

Secret like everything from Oura (Oura_Data.py): never a real session in code, comments, docs, tests or logs.

gym_sessions_SECRETS.json, in this machine's sync folder or data/health/ (the photos themselves aren't kept):
  {"sessions": [{"id", "device", "submitted_at", "taken_at", "minutes", "hash", "status": approved|rejected,
                 "reason", "confidence"}]}
'''

LOCAL_PATH = os.path.join(HEALTH_DIR, Sync.GYM_SESSIONS)
PATH = Sync.own_path(Sync.GYM_SESSIONS, LOCAL_PATH)


def sessions():
    """Every machine's, approved or not, oldest first."""
    found = {}
    for _, raw in Sync.read_all(Sync.GYM_SESSIONS, LOCAL_PATH, {}):
        entries = raw.get("sessions")
        for s in entries if isinstance(entries, list) else []:
            if isinstance(s, dict) and s.get("id"):
                found[s["id"]] = s
    return sorted(found.values(), key=lambda s: str(s.get("taken_at") or ""))


def hashes():
    return {s["hash"] for s in sessions() if s.get("hash")}


def add(session):
    with locked(PATH):
        data = read_json(PATH, {})
        entries = data.get("sessions") if isinstance(data.get("sessions"), list) else []
        write_json(PATH, {"sessions": entries + [session]})
