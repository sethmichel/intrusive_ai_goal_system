import json
import os
import threading
import time
import traceback
from http.server import HTTPServer, BaseHTTPRequestHandler

from App_Log import log
from Blocked_Content import load_blocked_items, is_blocked_name
from Config import POLL_INTERVAL, SERVER_HOST, SERVER_PORT, BLOCKED_CONTENT_PATH
from Storage import extract_website


'''
the tracker's localhost HTTP server (127.0.0.1 only). Two clients:

1. The browser extension: POST / with {url, browser, kind, incognito_allowed}. kind is "nav" (tab switch,
   navigation, window focus) or "heartbeat" (every 30s, so a silent extension can be noticed -- see
   Browser_Guard.py). Each POST is answered with {"blocked": bool, "reason": "blocked" | "work_mode" | "youtube"
   | "", "title": "", "detail": ""}: "blocked" if the website is in the blocked-content file, else what the policy
   set with set_url_policy says: "work_mode" if work mode doesn't allow the URL, "youtube" (v1.8) once the morning
   YouTube time is used up (YouTube.py). A policy can also give the blocked page's title and detail text. The
   extension then sends the tab to its own blocked page, so neither list ever ships inside the extension. Reports
   are kept per browser (get_latest_url(), last_report_age()), and a blocked hit is remembered until the tracker
   loop collects it with pop_blocked_hit() -- the redirect usually happens before the next poll, so otherwise the
   phone notification would never fire.

2. The GUI (gui/app.py), for work mode: GET /work_mode/status, POST /work_mode/start, POST /work_mode/stop
   (stop only opens the friction window); and the pomodoro timer (Pomodoro.py, v1.7): POST
   /pomodoro/start?seconds=N, /pomodoro/pause, /pomodoro/resume, /pomodoro/cancel. Every reply carries the work
   mode status plus "pomodoro" (the timer's status). These need the X-Activity-Tracker header: a custom header makes a
   web page's fetch() need a CORS preflight, which this server never answers, so websites can't call them.
'''

CONTROL_HEADER = "X-Activity-Tracker"
CONTROL_HEADER_VALUE = "gui"
GUI_PID_HEADER = "X-Activity-Tracker-Pid"

_reports = {}  # browser process name -> {"url", "time" (monotonic), "incognito_allowed"}
_blocked_hit = None  # website of the last blocked POST, until pop_blocked_hit() takes it
_lock = threading.Lock()

_url_policy = None  # fn(url, kind) -> reason | (reason, title, detail) | None, set by the tracker
_control = None  # the WorkMode object behind /work_mode/*
_pomodoro = None  # the Pomodoro object behind /pomodoro/*

_blocked_sites = set()
_blocked_mtime = None
_blocked_lock = threading.Lock()


def set_url_policy(policy):
    global _url_policy
    _url_policy = policy


def set_control(control):
    global _control
    _control = control


def set_pomodoro(pomodoro):
    global _pomodoro
    _pomodoro = pomodoro


def _is_blocked_site(website):
    """Whether website is in the blocked-content file (reloaded whenever the file changes)."""
    global _blocked_sites, _blocked_mtime
    if not website:
        return False
    with _blocked_lock:
        try:
            mtime = os.path.getmtime(BLOCKED_CONTENT_PATH)
        except OSError:
            _blocked_sites, _blocked_mtime = set(), None
            return False
        if mtime != _blocked_mtime:
            _blocked_mtime = mtime
            _blocked_sites = {name.lower() for name in load_blocked_items()}
        return is_blocked_name(website, _blocked_sites)


def _block_reason(url, kind):
    """(reason, title, detail) if the URL is blocked, else None. Empty title/detail: the blocked page's own text."""
    website = extract_website(url)
    if _is_blocked_site(website):
        return "blocked", "", ""  # the blocked list always wins over the work mode allow list
    if _url_policy is not None:
        try:
            answer = _url_policy(url, kind)
        except Exception:
            log(f"URL policy failed:\n{traceback.format_exc()}")
            return None
        if isinstance(answer, str):
            return answer, "", ""
        return tuple(answer) if answer else None
    return None


class _Handler(BaseHTTPRequestHandler):

    def _send_json(self, status, body):
        response = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        return self.rfile.read(length) if length > 0 else b""

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        body = self._read_body()
        if path == "/":
            self._extension_report(body)
        elif path in ("/work_mode/start", "/work_mode/stop") or path.startswith("/pomodoro/"):
            self._control_request(path)
        else:
            self._send_json(404, {"error": "not found"})

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/work_mode/status":
            self._control_request(path)
        else:
            self._send_json(404, {"error": "not found"})

    def _extension_report(self, body):
        global _blocked_hit
        reason = None
        try:
            data = json.loads(body)
            url = data.get("url", "") or ""
            browser = data.get("browser", "") or ""
            kind = data.get("kind", "nav")
            incognito_allowed = data.get("incognito_allowed")
            if url:
                reason = _block_reason(url, kind)
            if browser:
                with _lock:
                    report = _reports.setdefault(browser, {"url": None, "incognito_allowed": None})
                    report["time"] = time.monotonic()
                    if url:
                        report["url"] = url
                    if isinstance(incognito_allowed, bool):
                        report["incognito_allowed"] = incognito_allowed
                    if reason and reason[0] == "blocked":
                        _blocked_hit = extract_website(url)
        except (json.JSONDecodeError, AttributeError, UnicodeDecodeError, TypeError):
            pass
        reason, title, detail = reason or ("", "", "")
        self._send_json(200, {"blocked": bool(reason), "reason": reason, "title": title, "detail": detail})

    def _control_request(self, path):
        if self.headers.get(CONTROL_HEADER) != CONTROL_HEADER_VALUE or _control is None:
            self._send_json(403, {"error": "forbidden"})
            return
        try:
            pid = int(self.headers.get(GUI_PID_HEADER, "0"))
        except ValueError:
            pid = 0
        if pid > 0:
            _control.register_gui_pid(pid)
        try:
            body = {"ok": True, "message": ""}
            if path == "/work_mode/start":
                body["ok"], body["message"] = _control.request_start()
            elif path == "/work_mode/stop":
                body["ok"], body["message"] = _control.request_stop()
            elif path.startswith("/pomodoro/"):
                body["ok"], body["message"] = self._pomodoro_request(path)
            body.update(_control.status())
            if _pomodoro is not None:
                body["pomodoro"] = _pomodoro.status()
            self._send_json(200, body)
        except Exception as e:
            log(f"work mode request {path} failed:\n{traceback.format_exc()}")
            self._send_json(500, {"ok": False, "message": f"{type(e).__name__}: {e}"})

    def _pomodoro_request(self, path):
        if _pomodoro is None:
            return False, "The pomodoro timer isn't running in the tracker."
        if path == "/pomodoro/start":
            query = dict(part.split("=", 1) for part in self.path.partition("?")[2].split("&") if "=" in part)
            try:
                seconds = int(query.get("seconds", ""))
            except ValueError:
                return False, "No timer length was given."
            return _pomodoro.start(seconds)
        if path == "/pomodoro/pause":
            return _pomodoro.pause()
        if path == "/pomodoro/resume":
            return _pomodoro.resume()
        if path == "/pomodoro/cancel":
            return _pomodoro.cancel()
        return False, "Unknown timer request."

    def log_message(self, format, *args):
        pass


def get_latest_url(process_name):
    """The URL most recently reported by process_name's extension (the browser in the foreground), or
    None if that browser's extension hasn't reported anything since the tracker started. Kept per
    browser, so another browser's report (or heartbeat) is never attributed to this one."""
    with _lock:
        report = _reports.get(process_name)
        return report["url"] if report else None


def last_report_age(process_name):
    """Seconds since process_name's extension last reported anything (heartbeats included), or None."""
    with _lock:
        report = _reports.get(process_name)
        return time.monotonic() - report["time"] if report else None


def extension_incognito_allowed(process_name):
    """True/False as that browser's extension last said, or None if it never said (older extension)."""
    with _lock:
        report = _reports.get(process_name)
        return report["incognito_allowed"] if report else None


def pop_blocked_hit():
    """The website of the most recent blocked POST since the last call, or None. The extension redirects
    away from blocked sites almost instantly, so the tracker loop uses this to still notice the visit."""
    global _blocked_hit
    with _lock:
        hit, _blocked_hit = _blocked_hit, None
        return hit


def start_server(port=SERVER_PORT):
    server = HTTPServer((SERVER_HOST, port), _Handler)
    # poll_interval only sets how often the idle loop wakes to check for shutdown() -- requests are
    # still handled the instant they arrive. The 0.5s default meant 2 wakeups/sec forever; this
    # matches the tracker's own cadence (shutdown() on Ctrl+C in RUN_ME.py can take up to that long).
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": POLL_INTERVAL}, daemon=True)
    thread.start()
    return server, port
