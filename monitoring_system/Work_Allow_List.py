import json
import os
import tempfile
import threading
from datetime import date
from urllib.parse import parse_qs, urlparse

from App_Log import log
from Blocked_Content import is_blocked_name, load_blocked_items
from Config import WORK_ALLOW_LIST_PATH
from Storage import extract_website

'''
the work mode allow list: what work mode lets you use besides Windows itself. It lives outside the
repo at Config.WORK_ALLOW_LIST_PATH (personal, like the blocked-content file). Format:

    {
        "Apps":              {"code.exe": "<anything, e.g. where it was seen>", ...},
        "Websites":          {"docs.google.com": "", "linkedin.com/learning": "", "pdf file": "", ...},
        "YouTube Videos":    {"<video id or a youtube URL>": "<note>", ...},
        "YouTube Playlists": {"<playlist id or a youtube URL>": "<note>", ...},
        "Reddit Communities": {"<community, e.g. examplesub, r/examplesub or its URL>": "<note>", ...}
    }

Keys are what matter; values are free-text notes for you. Lists instead of objects work too.
  - Apps: process names, as the monitoring screen shows them (case doesn't matter).
  - Websites: a hostname also allows its subdomains ("google.com" allows "docs.google.com"). Add a
    path to allow only part of a site: "linkedin.com/learning" allows linkedin.com/learning/... but not
    the rest of linkedin.com. Local files opened in the browser use names like "pdf file" / "html file";
    "pdf file" allows every PDF, local or on the web (any URL whose path ends in .pdf).
  - YouTube Videos / Playlists: a video is allowed by its id (the v=... part, or a youtu.be link); a
    playlist allows its page and any video played from it (the list=... part). Whole channels can't be
    allowed: their videos' URLs don't say which channel they're from.
  - Reddit Communities (v1.8): allows one subreddit and everything under it (its feed, posts, comments, wiki:
    reddit.com/r/<community>/...), on any reddit.com subdomain (old.reddit.com too); the rest of Reddit stays
    blocked. The same as a Websites entry "reddit.com/r/<community>", which works too. Links that don't name
    the community (reddit.com/comments/<id>, redd.it/<id>) are redirected by Reddit to the full address before
    the page loads, which is what gets checked. Images opened on their own (i.redd.it) aren't allowed.
The blocked-content list always wins: anything on it stays blocked even if it's on this list too.

Work mode reads this once, when it starts (load_allow_list(), kept in its saved state as a snapshot),
so editing the file during work mode changes nothing until the next work mode. In learning mode
(Config.WORK_MODE_ENFORCE = False) record_learned() adds every app and website you use in work mode
to the file, so it can be pruned down into the real list.
'''

APPS_KEY = "Apps"
WEBSITES_KEY = "Websites"
YOUTUBE_VIDEOS_KEY = "YouTube Videos"
YOUTUBE_PLAYLISTS_KEY = "YouTube Playlists"
REDDIT_KEY = "Reddit Communities"
ALL_KEYS = (APPS_KEY, WEBSITES_KEY, YOUTUBE_VIDEOS_KEY, YOUTUBE_PLAYLISTS_KEY, REDDIT_KEY)
REDDIT_HOST = "reddit.com"

YOUTUBE_HOSTS = ("youtube.com", "youtu.be", "youtube-nocookie.com")
PDF_ENTRY = "pdf file"  # the Websites entry that allows every PDF, local (file://) or on the web

_write_lock = threading.Lock()


def _entries(raw, key):
    """The names under one key, whether it's stored as {name: note} or [name, ...]."""
    value = raw.get(key) if isinstance(raw, dict) else None
    if isinstance(value, dict):
        return [k for k in value if isinstance(k, str) and k.strip()]
    if isinstance(value, list):
        return [k for k in value if isinstance(k, str) and k.strip()]
    return []


def _is_youtube_host(host):
    return any(host == h or host.endswith("." + h) for h in YOUTUBE_HOSTS)


def youtube_ids(url):
    """(video id or None, playlist id or None) for a YouTube URL, else (None, None)."""
    try:
        parsed = urlparse(url if "://" in url else f"https://{url}")
    except ValueError:
        return None, None
    host = (parsed.hostname or "").lower()
    if not _is_youtube_host(host):
        return None, None
    query = parse_qs(parsed.query)
    video = (query.get("v") or [None])[0]
    playlist = (query.get("list") or [None])[0]
    parts = [p for p in parsed.path.split("/") if p]
    if host.endswith("youtu.be") and parts:
        video = parts[0]
    elif len(parts) >= 2 and parts[0] in ("embed", "shorts", "live", "v"):
        video = parts[1]
    return video, playlist


def _normalize_site(entry):
    """'https://www.LinkedIn.com/learning/' -> ('linkedin.com', '/learning'); 'pdf file' -> ('pdf file', '')"""
    entry = entry.strip().lower()
    if "://" in entry:
        entry = entry.split("://", 1)[1]
    entry = entry.split("?", 1)[0].split("#", 1)[0]
    host, _, path = entry.partition("/")
    if host.startswith("www."):
        host = host[4:]
    path = "/" + path.strip("/") if path.strip("/") else ""
    return host, path


def reddit_community(entry):
    """'examplesub', 'r/examplesub', '/r/ExampleSub/' or 'https://www.reddit.com/r/examplesub/comments/...' ->
    'examplesub' (lowercase); None if it doesn't name one."""
    entry = entry.strip().lower()
    if "://" in entry:
        entry = entry.split("://", 1)[1]
    entry = entry.split("?", 1)[0].split("#", 1)[0]
    parts = [p for p in entry.split("/") if p]
    if parts and (parts[0] == REDDIT_HOST or parts[0].endswith("." + REDDIT_HOST)):
        parts = parts[1:]
    if parts and parts[0] == "r":
        parts = parts[1:]  # r/<community>/anything...
    elif len(parts) != 1:
        return None  # e.g. reddit.com/user/someone
    name = parts[0] if parts else ""
    return name if name and all(c.isalnum() or c == "_" for c in name) else None


def _normalize_youtube(entry, want_playlist):
    entry = entry.strip()
    if "/" in entry or "?" in entry or "." in entry:
        video, playlist = youtube_ids(entry)
        return playlist if want_playlist else video
    return entry


class AllowList:
    """An immutable, parsed snapshot of the allow list."""

    def __init__(self, raw=None):
        self.raw = raw if isinstance(raw, dict) else {}
        self.apps = frozenset(name.strip().lower() for name in _entries(self.raw, APPS_KEY))
        communities = {c for c in (reddit_community(e) for e in _entries(self.raw, REDDIT_KEY)) if c}
        self.sites = tuple({_normalize_site(e) for e in _entries(self.raw, WEBSITES_KEY)}
                           | {(REDDIT_HOST, f"/r/{c}") for c in communities})
        self.videos = frozenset(v for v in (_normalize_youtube(e, False)
                                            for e in _entries(self.raw, YOUTUBE_VIDEOS_KEY)) if v)
        self.playlists = frozenset(p for p in (_normalize_youtube(e, True)
                                               for e in _entries(self.raw, YOUTUBE_PLAYLISTS_KEY)) if p)

    def is_empty(self):
        return not (self.apps or self.sites or self.videos or self.playlists)  # communities are in self.sites

    def allows_app(self, process_name):
        return bool(process_name) and process_name.lower() in self.apps

    def allows_url(self, url):
        if not url:
            return False
        if url.lower().startswith("file://"):
            name = extract_website(url)  # "pdf file", "html file", ...
            return any(host == name and not path for host, path in self.sites)
        try:
            parsed = urlparse(url)
        except ValueError:
            return False
        host = (parsed.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if not host:
            return False
        # "pdf file" covers PDFs on the web too, not just local ones (the blocked list still wins first)
        if parsed.path.lower().endswith(".pdf") and (PDF_ENTRY, "") in self.sites:
            return True
        if _is_youtube_host(host):
            video, playlist = youtube_ids(url)
            if (video and video in self.videos) or (playlist and playlist in self.playlists):
                return True
        path = parsed.path.lower().rstrip("/")
        for site_host, site_path in self.sites:
            if host == site_host or host.endswith("." + site_host):
                if not site_path or path == site_path or path.startswith(site_path + "/"):
                    return True
        return False


def _read_raw():
    """(raw dict, ok). A missing or blank file is an empty list (ok); a malformed one is ({}, False)."""
    try:
        with open(WORK_ALLOW_LIST_PATH, "r", encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError:
        return {}, True
    except OSError:
        return {}, False
    if not text.strip():
        return {}, True
    try:
        data = json.loads(text)
    except ValueError:
        return {}, False
    return (data, True) if isinstance(data, dict) else ({}, False)


def load_allow_list():
    """The allow list as an AllowList (empty if the file is missing, blank or malformed)."""
    raw, ok = _read_raw()
    if not ok:
        log("WARNING: the work mode allow list file isn't valid JSON, so work mode treats it as empty.")
    return AllowList(raw)


def _write_raw(data):
    """Atomic write next to the file (temp file + os.replace), so a crash can't leave it half-written."""
    dir_name = os.path.dirname(WORK_ALLOW_LIST_PATH)
    os.makedirs(dir_name, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=4, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        os.replace(tmp_path, WORK_ALLOW_LIST_PATH)
    except BaseException:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


class Learner:
    """Learning mode: add each new app / website used during work mode to the allow list file. Never
    records anything on the blocked-content list, and never removes or changes existing entries."""

    def __init__(self):
        self._seen = set()  # (key, lowercased name) already in the file or already written
        self._warned_malformed = False

    def record(self, key, name, note=""):
        if not name:
            return
        marker = (key, name.lower())
        if marker in self._seen:
            return
        blocked = {n.lower() for n in load_blocked_items()}
        if is_blocked_name(name, blocked):
            self._seen.add(marker)
            return
        with _write_lock:
            raw, ok = _read_raw()
            if not ok:
                if not self._warned_malformed:
                    log("WARNING: work mode learning can't add to the allow list file: it isn't valid JSON. "
                        "Fix the file and new entries will be added again.")
                    self._warned_malformed = True
                return
            self._warned_malformed = False
            for k in ALL_KEYS:
                if not isinstance(raw.get(k), (dict, list)):
                    raw[k] = {}
            section = raw[key]
            existing = {e.lower() for e in _entries(raw, key)}
            if name.lower() not in existing:
                if isinstance(section, list):
                    section.append(name)
                else:
                    section[name] = note or f"learned {date.today().isoformat()}"
                try:
                    _write_raw(raw)
                except OSError as e:
                    log(f"WARNING: couldn't add to the work mode allow list file: {type(e).__name__}")
                    return
                log(f"work mode learning: added a new {key[:-1].lower()} to the allow list")
            self._seen.add(marker)

    def record_app(self, process_name, exe_path):
        self.record(APPS_KEY, process_name, exe_path or "")

    def record_url(self, url):
        site = extract_website(url)
        if site:
            self.record(WEBSITES_KEY, site)
