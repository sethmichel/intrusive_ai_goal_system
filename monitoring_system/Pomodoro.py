import json
import os
import threading
import winsound
from datetime import datetime

from App_Log import log
from Config import DATA_DIR, POMODORO_MAX_SECONDS
from Json_Files import write_json

'''
the pomodoro timer (v1.7), a quality-of-life tool: no rules, nothing reported. It runs in the tracker, so it keeps
going (and rings) with the GUI window closed; the GUI (gui/app.py, Pomodoro screen) only asks it over the local
server (Server.py: /pomodoro/start?seconds=N, /pomodoro/pause, /pomodoro/resume, /pomodoro/cancel; its status rides
along in /work_mode/status).

  - one timer at a time; starting one replaces the old one. It counts down, then plays a jingle and pops up.
  - pause / resume / cancel from the GUI.
  - work mode (Work_Mode.py tells this module through set_listener):
      * work mode pauses (nobody at the desk): the timer pauses too, and the idle time work mode didn't count
        is put back on the timer (you weren't working then either)
      * work mode is resumed from that pause: the timer resumes too (work mode is strict, so you're back at
        work; if not, the camera check catches it in a few minutes)
      * work mode ends for any reason: the timer pauses (with the uncounted idle time put back, if any); it
        doesn't resume on its own after that
  - survives a restart: the state is saved in data/pomodoro_state.json (this machine only, not synced) on every
    change, and a running timer keeps running by the clock while the tracker is down. If it ran out meanwhile, it
    rings when the tracker is back.
State: {"active", "duration", "remaining" (as of running_since, or while paused), "running_since" (iso or None),
        "paused_by" ("you" | "work mode" | "work mode ended" | None), "added_back" (seconds)}
'''

STATE_PATH = os.path.join(DATA_DIR, "pomodoro_state.json")
PAUSED_BY_YOU = "you"
PAUSED_BY_WORK_MODE = "work mode"  # resumes when work mode resumes
PAUSED_BY_WORK_MODE_END = "work mode ended"
JINGLE = [(523, 160), (659, 160), (784, 160), (1047, 320), (0, 250)] * 3  # (Hz, ms); 0 = rest


def _iso(dt):
    return dt.isoformat(timespec="seconds")


def _parse(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def format_clock(seconds):
    """1500 -> '25:00', 3725 -> '1:02:05'"""
    seconds = max(0, int(round(seconds)))
    hours, rest = divmod(seconds, 3600)
    return f"{hours}:{rest // 60:02d}:{rest % 60:02d}" if hours else f"{rest // 60}:{rest % 60:02d}"


def play_jingle():
    def run():
        try:
            for freq, ms in JINGLE:
                if freq:
                    winsound.Beep(freq, ms)
                else:
                    threading.Event().wait(ms / 1000)
        except RuntimeError:  # no sound device that can beep
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
    threading.Thread(target=run, name="pomodoro-jingle", daemon=True).start()


class Pomodoro:
    """Thread-safe: the tracker loop (tick), the server thread (GUI requests) and work mode call in."""

    def __init__(self, ui, now=None):
        self.ui = ui
        self._lock = threading.Lock()
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as f:
                state = json.load(f)
        except (OSError, ValueError):
            state = {}
        self._state = state if isinstance(state, dict) and state.get("active") else {"active": False}
        if self._state.get("active"):
            log(f"pomodoro: resumed after a restart ({self._describe(now or datetime.now())})")

    # ── state ──

    def _save(self):
        try:
            write_json(STATE_PATH, self._state)
        except OSError as e:
            log(f"WARNING: couldn't save the pomodoro timer ({type(e).__name__})")

    def _remaining(self, now):
        s = self._state
        if not s.get("active"):
            return 0.0
        since = _parse(s.get("running_since"))
        remaining = float(s.get("remaining", 0))
        return remaining - max(0.0, (now - since).total_seconds()) if since else remaining

    def _describe(self, now):
        s = self._state
        state = "running" if s.get("running_since") else f"paused by {s.get('paused_by')}"
        return f"{format_clock(self._remaining(now))} left of {format_clock(s.get('duration', 0))}, {state}"

    def status(self, now=None):
        now = now or datetime.now()
        with self._lock:
            s = self._state
            if not s.get("active"):
                return {"active": False}
            return {"active": True, "running": bool(s.get("running_since")),
                    "remaining": max(0.0, round(self._remaining(now), 1)), "duration": s.get("duration", 0),
                    "paused_by": s.get("paused_by"), "added_back": round(s.get("added_back", 0))}

    # ── from the GUI ──

    def start(self, seconds, now=None):
        now = now or datetime.now()
        if not 60 <= seconds <= POMODORO_MAX_SECONDS:
            return False, f"A timer can be 1 minute to {POMODORO_MAX_SECONDS // 3600} hours."
        with self._lock:
            self._state = {"active": True, "duration": int(seconds), "remaining": float(seconds),
                           "running_since": _iso(now), "paused_by": None, "added_back": 0}
            self._save()
        log(f"pomodoro: started ({format_clock(seconds)})")
        return True, ""

    def pause(self, now=None, by=PAUSED_BY_YOU, add_back=0.0):
        """Pause a running timer; add_back seconds go back on it (never above its full length)."""
        now = now or datetime.now()
        with self._lock:
            s = self._state
            if not s.get("active") or not s.get("running_since"):
                return False, "The timer isn't running."
            remaining = self._remaining(now)
            back = max(0.0, min(add_back, s["duration"] - remaining))
            s.update(remaining=remaining + back, running_since=None, paused_by=by,
                     added_back=s.get("added_back", 0) + back)
            self._save()
        log(f"pomodoro: paused by {by}" + (f", {back / 60:.1f} min put back" if back else ""))
        return True, ""

    def resume(self, now=None):
        now = now or datetime.now()
        with self._lock:
            s = self._state
            if not s.get("active") or s.get("running_since"):
                return False, "The timer isn't paused."
            s.update(running_since=_iso(now), paused_by=None)
            self._save()
        log("pomodoro: resumed")
        return True, ""

    def cancel(self):
        with self._lock:
            if not self._state.get("active"):
                return False, "There's no timer."
            self._state = {"active": False}
            self._save()
        log("pomodoro: cancelled")
        return True, ""

    # ── work mode (Work_Mode.set_listener) ──

    def on_work_mode(self, event, now, idle_since=None):
        """event: "paused" (nobody at the desk since idle_since), "resumed", or "ended" (idle_since: the time
        after it that wasn't counted, if any)."""
        with self._lock:
            s = self._state
            running = s.get("active") and s.get("running_since")
            paused_by_work = s.get("active") and s.get("paused_by") == PAUSED_BY_WORK_MODE
        idle = max(0.0, (now - idle_since).total_seconds()) if idle_since else 0.0
        if event == "paused" and running:
            self.pause(now, PAUSED_BY_WORK_MODE, idle)
        elif event == "resumed" and paused_by_work:
            self.resume(now)
        elif event == "ended" and (running or paused_by_work):
            if running:
                self.pause(now, PAUSED_BY_WORK_MODE_END, idle)
            else:
                with self._lock:
                    self._state["paused_by"] = PAUSED_BY_WORK_MODE_END  # no auto-resume anymore
                    self._save()

    # ── every poll ──

    def tick(self, now):
        try:
            self._tick(now)
        except Exception as e:  # never stop the tracker loop
            log(f"WARNING: pomodoro tick failed: {type(e).__name__}: {e}")

    def _tick(self, now):
        with self._lock:
            s = self._state
            if not s.get("active") or not s.get("running_since") or self._remaining(now) > 0:
                return
            duration = s.get("duration", 0)
            ended_at = _parse(s["running_since"])
            late = ended_at is not None and (now - ended_at).total_seconds() - float(s.get("remaining", 0)) > 60
            self._state = {"active": False}
            self._save()
        log("pomodoro: done")
        play_jingle()
        minutes = round(duration / 60)
        text = f"Your {format_clock(duration)} timer is done ({minutes} minute{'s' if minutes != 1 else ''})."
        if late:
            text += " It ran out while the tracker wasn't running."
        self.ui.call(self.ui.show_message, "Pomodoro done", text)
