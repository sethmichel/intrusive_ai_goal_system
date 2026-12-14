import ctypes
import queue
import sys
import threading
import time
import tkinter as tk
import traceback
from ctypes import wintypes
from datetime import datetime

from App_Log import log
from Config import BLOCK_OVERLAY_REPEAT_SECONDS, WORK_MODE_STOP_DELAY_SECONDS

'''
the tracker's own windows, on one Tk thread inside the tracker process (separate from the GUI, which is
its own process and can be closed any time):
  - block overlay: full screen on every monitor, with a flashing band, over an app that's blocked (the
    blocked-content list, or work mode's allow list). Closing it hides it; if you're still on the blocked
    app it comes back after BLOCK_OVERLAY_REPEAT_SECONDS. It hides itself when you switch to an allowed app.
    Some full-screen games draw over it on their own monitor -- it still covers the other monitors.
  - friction window: the only way to end work mode. Shows today's and this session's work mode time as of
    opening, and its "End work mode" button unlocks after WORK_MODE_STOP_DELAY_SECONDS.
  - paused window (nobody at the computer), camera-problem countdown, and plain message popups.
  - work mode push (Work_Push.py): a window in the corner without a title bar, so it can't be closed, minimized or
    moved; every show_work_push() call puts it back on top (or makes it again) without taking the keyboard focus.
  - the friend's report being sent (show_report_sending): can't be closed, and stays up for a minute after it's sent,
    so you leave the computer on while Google Drive syncs.
  - popups with buttons (show_choice) and a file picker (ask_open_file), for the photo check reminders and
    the "set your next subgoal" reminder (Accountability.py).

Every other thread calls in through call(method, *args): it's queued and run on the Tk thread (Tk isn't
thread-safe). Button callbacks passed in (e.g. on_confirm) run on the Tk thread.
'''

APP_TITLE = "Activity Tracker"
DRAIN_MS = 300  # how often the Tk thread picks up queued calls
FLASH_MS = 500  # flashing band toggles twice a second -- 1 flash/s, well under the 3/s seizure guideline

BG = "#141414"
FG = "#f2f2f2"
MUTED = "#a8a8a8"
FLASH_A = "#d32f2f"
FLASH_B = "#ffeb3b"
WINDOW_BG = "#ffffff"
TEXT = "#1f1f1f"
TEXT_MUTED = "#6b6b6b"
WARN = "#c62828"


def format_duration(seconds):
    minutes = int(seconds) // 60
    return f"{minutes // 60}h {minutes % 60:02d}m"


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG), ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]


_MONITORENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(_RECT),
                                      wintypes.LPARAM)


def monitor_rects():
    """[(x, y, width, height), ...] of every monitor, primary first. Coordinates can be negative
    (a monitor left of / above the primary)."""
    user32 = ctypes.windll.user32
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    rects = []

    def callback(hmonitor, _hdc, _rect, _data):
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if user32.GetMonitorInfoW(hmonitor, ctypes.byref(info)):
            r = info.rcMonitor
            rects.append(((r.left, r.top, r.right - r.left, r.bottom - r.top), bool(info.dwFlags & 1)))
        return True

    user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(callback), 0)
    rects.sort(key=lambda item: not item[1])  # MONITORINFOF_PRIMARY first
    return [rect for rect, _ in rects] or [(0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1))]


_SPI_GETWORKAREA = 0x0030
_SW_SHOWNOACTIVATE = 4
_HWND_TOPMOST = -1
_SWP_NOSIZE, _SWP_NOACTIVATE, _SWP_SHOWWINDOW = 0x0001, 0x0010, 0x0040
_user32 = ctypes.WinDLL("user32")  # our own copy, so these argtypes don't clash with other modules'
_user32.SystemParametersInfoW.argtypes = [wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT]
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 wintypes.UINT]


def work_area():
    """(left, top, right, bottom) of the primary monitor without the taskbar."""
    rect = _RECT()
    if _user32.SystemParametersInfoW(_SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return rect.left, rect.top, rect.right, rect.bottom
    x, y, width, height = monitor_rects()[0]
    return x, y, x + width, y + height


class TrackerUI:
    def __init__(self):
        self._queue = queue.Queue()
        self._ready = threading.Event()
        self.root = None
        self._overlays = []
        self._overlay_labels = []
        self._overlay_closed_at = None
        self._flash_on = False
        self._friction = None
        self._friction_unlock_at = 0.0
        self._paused = None
        self._paused_text = None
        self._camera = None
        self._camera_text = None
        self._work_push = None
        self._work_push_text = None
        self._report = None
        self._report_status = None
        self._choices = {}  # key -> (window, text label) for show_choice()

    # ── threading ──

    def start(self):
        threading.Thread(target=self._run, name="tracker-ui", daemon=True).start()
        self._ready.wait(10)

    def call(self, method, *args):
        """Run method(*args) on the Tk thread. Safe from any thread; never blocks."""
        self._queue.put((method, args))

    def _run(self):
        try:
            self.root = tk.Tk()
            self.root.withdraw()
            self.root.title(APP_TITLE)
            self.root.report_callback_exception = self._report_error
        finally:
            self._ready.set()
        self.root.after(DRAIN_MS, self._drain)
        self.root.mainloop()

    def _report_error(self, exc_type, exc_value, exc_tb):
        log(f"error in a tracker window\n{''.join(traceback.format_exception(exc_type, exc_value, exc_tb))}")

    def _drain(self):
        while True:
            try:
                method, args = self._queue.get_nowait()
            except queue.Empty:
                break
            try:
                method(*args)
            except Exception:
                self._report_error(*sys.exc_info())
        self.root.after(DRAIN_MS, self._drain)

    # ── helpers ──

    def _popup(self, title, closable=True, on_close=None):
        win = tk.Toplevel(self.root, bg=WINDOW_BG, padx=24, pady=20)
        win.title(f"{APP_TITLE}: {title}")
        win.resizable(False, False)
        win.attributes("-topmost", True)
        win.protocol("WM_DELETE_WINDOW", (on_close or win.destroy) if closable else (lambda: None))
        return win

    def _show_centered(self, win):
        win.update_idletasks()
        x, y, width, height = monitor_rects()[0]
        win.geometry(f"+{x + (width - win.winfo_reqwidth()) // 2}+{y + (height - win.winfo_reqheight()) // 3}")
        win.deiconify()
        win.lift()
        win.focus_force()

    def _label(self, parent, text, size=11, bold=False, color=TEXT, wrap=460):
        label = tk.Label(parent, text=text, bg=parent["bg"], fg=color, justify="left", anchor="w",
                         wraplength=wrap, font=("Segoe UI", size, "bold" if bold else "normal"))
        label.pack(fill="x", pady=(0, 8))
        return label

    @staticmethod
    def _destroy(win):
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass

    # ── block overlay ──

    def show_block_overlay(self, headline, detail):
        """Cover every monitor, unless it was closed less than BLOCK_OVERLAY_REPEAT_SECONDS ago."""
        if self._overlays:
            for big, small in self._overlay_labels:
                big.configure(text=headline)
                small.configure(text=detail)
            return
        if (self._overlay_closed_at is not None
                and time.monotonic() - self._overlay_closed_at < BLOCK_OVERLAY_REPEAT_SECONDS):
            return
        for i, (x, y, width, height) in enumerate(monitor_rects()):
            win = tk.Toplevel(self.root, bg=BG)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            win.geometry(f"{width}x{height}+{x}+{y}")
            bands = [tk.Frame(win, bg=FLASH_A, height=max(60, height // 10)) for _ in range(2)]
            bands[0].pack(side="top", fill="x")
            bands[1].pack(side="bottom", fill="x")
            body = tk.Frame(win, bg=BG)
            body.place(relx=0.5, rely=0.5, anchor="center")
            tk.Label(body, text="BLOCKED", bg=BG, fg=FLASH_A, font=("Segoe UI", 54, "bold")).pack()
            big = tk.Label(body, text=headline, bg=BG, fg=FG, font=("Segoe UI", 24, "bold"),
                           wraplength=int(width * 0.8))
            big.pack(pady=(8, 4))
            small = tk.Label(body, text=detail, bg=BG, fg=MUTED, font=("Segoe UI", 14),
                             wraplength=int(width * 0.7), justify="center")
            small.pack(pady=(0, 24))
            tk.Button(body, text="Close", font=("Segoe UI", 13), padx=24, pady=6,
                      command=self._user_closed_overlay).pack()
            win.bands = bands
            self._overlays.append(win)
            self._overlay_labels.append((big, small))
            if i == 0:
                win.focus_force()
        self._flash()

    def _flash(self):
        if not self._overlays:
            return
        self._flash_on = not self._flash_on
        color = FLASH_B if self._flash_on else FLASH_A
        for win in self._overlays:
            for band in win.bands:
                band.configure(bg=color)
        self.root.after(FLASH_MS, self._flash)

    def _user_closed_overlay(self):
        self.hide_block_overlay()
        self._overlay_closed_at = time.monotonic()

    def hide_block_overlay(self):
        for win in self._overlays:
            self._destroy(win)
        self._overlays = []
        self._overlay_labels = []

    # ── friction window ──

    def show_friction(self, today_seconds, session_seconds, on_confirm, delay_seconds=None, note=None):
        """delay_seconds: how long until "End work mode" unlocks (default WORK_MODE_STOP_DELAY_SECONDS; 0 from
        the paused window when nobody was at the computer). Asked for a shorter wait while one is already open:
        that one is replaced. note: one more paragraph, in red (Work_Push.py: this morning's session isn't done)."""
        delay = WORK_MODE_STOP_DELAY_SECONDS if delay_seconds is None else delay_seconds
        if self._friction is not None:
            if time.monotonic() + delay < self._friction_unlock_at:
                self._close_friction()
            else:
                self._friction.lift()
                self._friction.focus_force()
                return
        win = self._friction = self._popup("End work mode?", on_close=self._close_friction)
        self._label(win, "End work mode?", size=16, bold=True)
        self._label(win, f"Today's work mode time: {format_duration(today_seconds)}", size=12)
        self._label(win, f"This session: {format_duration(session_seconds)}", size=12)
        self._label(win, "(as of when this window opened)", color=TEXT_MUTED)
        if note:
            self._label(win, note, bold=True, color=WARN)
        buttons = tk.Frame(win, bg=WINDOW_BG)
        buttons.pack(fill="x", pady=(8, 0))
        confirm = tk.Button(buttons, state="disabled", padx=12, pady=4,
                            command=lambda: (self._close_friction(), on_confirm()))
        confirm.pack(side="left")
        tk.Button(buttons, text="Keep working", padx=12, pady=4, command=self._close_friction).pack(side="right")
        unlock_at = self._friction_unlock_at = time.monotonic() + delay

        def countdown():
            if self._friction is not win:
                return
            left = int(unlock_at - time.monotonic() + 0.999)
            if left > 0:
                confirm.configure(text=f"End work mode ({left}s)")
                win.after(250, countdown)
            else:
                confirm.configure(text="End work mode", state="normal")

        countdown()
        self._show_centered(win)

    def _close_friction(self):
        self._destroy(self._friction)
        self._friction = None

    # ── paused (nobody at the computer) ──

    def show_paused(self, not_counted_seconds, on_resume, on_quit, reason=None):
        """reason: why it paused if it wasn't inactivity (a browser's extension not working, Browser_Guard.py)."""
        if reason:
            text = (f"The work mode timer stopped because of a browser:\n\n{reason}\n\n"
                    f"Resume works once it's fixed. Everything work mode blocks is still blocked.")
        else:
            text = (f"Nobody was detected at the computer, so the work mode timer stopped. "
                    f"{format_duration(not_counted_seconds)} of idle time wasn't counted.\n\n"
                    f"Everything work mode blocks is still blocked.")
        if self._paused is not None:
            self._paused_text.configure(text=text)
            self._paused.lift()
            return
        win = self._paused = self._popup("Work mode paused", closable=False)
        self._label(win, "Work mode paused", size=16, bold=True)
        self._paused_text = self._label(win, text)
        buttons = tk.Frame(win, bg=WINDOW_BG)
        buttons.pack(fill="x", pady=(8, 0))
        tk.Button(buttons, text="Resume", padx=16, pady=4, command=on_resume).pack(side="left")
        tk.Button(buttons, text="Quit work mode…", padx=12, pady=4, command=on_quit).pack(side="right")
        self._show_centered(win)

    def close_paused(self):
        self._destroy(self._paused)
        self._paused = None

    # ── camera problem countdown ──

    def show_camera_problem(self, text, deadline, on_check_now):
        if self._camera is not None:
            self.update_camera_problem(text)
            return
        win = self._camera = self._popup("Camera problem", closable=False)
        self._label(win, "Fix the camera to stay in work mode", size=16, bold=True)
        self._camera_text = self._label(win, text, color=WARN)
        countdown_label = self._label(win, "")
        self._label(win, "It's checked again every 30 seconds. If it isn't fixed in time, work mode ends and the "
                         "time since you were last active isn't counted.", color=TEXT_MUTED)
        tk.Button(win, text="Check now", padx=12, pady=4, command=on_check_now).pack(anchor="w", pady=(8, 0))

        def countdown():
            if self._camera is not win:
                return
            left = max(0, int((deadline - datetime.now()).total_seconds()))
            countdown_label.configure(text=f"Time left: {left // 60}:{left % 60:02d}")
            win.after(1000, countdown)

        countdown()
        self._show_centered(win)

    def update_camera_problem(self, text):
        if self._camera_text is not None and self._camera is not None:
            self._camera_text.configure(text=text)

    def close_camera_problem(self):
        self._destroy(self._camera)
        self._camera = None
        self._camera_text = None

    # ── everything work mode opened ──

    def close_work_mode_windows(self):
        self._close_friction()
        self.close_paused()
        self.close_camera_problem()

    # ── enter work mode: stays in the corner (Work_Push.py) ──

    def show_work_push(self, title, text, on_open):
        """Called again every few seconds while it should be up: makes it if it's gone, else puts it back on top and
        back in its place, unhidden, without taking the focus from what you're typing in."""
        win = self._work_push
        if win is None or not win.winfo_exists():
            win = self._work_push = tk.Toplevel(self.root, bg=WARN, padx=4, pady=4)
            win.withdraw()
            win.overrideredirect(True)
            win.protocol("WM_DELETE_WINDOW", lambda: None)
            win.attributes("-topmost", True)
            body = tk.Frame(win, bg=WINDOW_BG, padx=20, pady=14)
            body.pack()
            self._label(body, title, size=16, bold=True, color=WARN, wrap=340)
            self._work_push_text = self._label(body, text, wrap=340)
            tk.Button(body, text="Open the app", padx=12, pady=4, command=on_open).pack(anchor="w", pady=(4, 0))
            win.update_idletasks()
            win.deiconify()
        else:
            self._work_push_text.configure(text=text)
        win.update_idletasks()
        _, _, right, bottom = work_area()
        hwnd = int(win.wm_frame(), 16)
        _user32.ShowWindow(hwnd, _SW_SHOWNOACTIVATE)
        _user32.SetWindowPos(hwnd, _HWND_TOPMOST, right - win.winfo_reqwidth() - 16,
                             bottom - win.winfo_reqheight() - 16, 0, 0,
                             _SWP_NOSIZE | _SWP_NOACTIVATE | _SWP_SHOWWINDOW)

    def close_work_push(self):
        self._destroy(self._work_push)
        self._work_push = self._work_push_text = None

    # ── the friend's report is being sent (Accountability.py) ──

    def show_report_sending(self):
        self.close_report_sending()
        win = self._report = self._popup("Friend's report", closable=False)
        self._label(win, "Leave this computer on for a minute", size=16, bold=True)
        self._label(win, "Google Drive can take a minute or so to sync. If you close this computer and open your other "
                         "one before it has synced, your friend might get the report twice.")
        self._report_status = self._label(win, "Sending your friend's report…", bold=True)
        self._show_centered(win)

    def report_sent(self, seconds):
        """It's out: the window stays up for `seconds` more, then closes itself."""
        win = self._report
        if win is None:
            return
        until = time.monotonic() + seconds

        def countdown():
            if self._report is not win:
                return
            left = int(until - time.monotonic() + 0.999)
            if left <= 0:
                self.close_report_sending()
                return
            self._report_status.configure(text=f"The report was sent. This closes in {left // 60}:{left % 60:02d}.")
            win.after(250, countdown)

        countdown()

    def close_report_sending(self):
        self._destroy(self._report)
        self._report = self._report_status = None

    # ── plain message ──

    def show_message(self, title, text):
        win = self._popup(title)
        self._label(win, title, size=14, bold=True)
        self._label(win, text)
        tk.Button(win, text="OK", padx=16, pady=4, command=win.destroy).pack(anchor="e", pady=(8, 0))
        self._show_centered(win)

    # ── message with buttons (photo check reminders, subgoal reminders) ──

    def show_choice(self, key, title, text, actions):
        """A popup with one button per (label, callback) in actions; every button closes it first. Only one
        popup per key at a time: showing the same key again updates the open one's text."""
        existing = self._choices.get(key)
        if existing is not None and existing[0].winfo_exists():
            existing[1].configure(text=text)
            existing[0].lift()
            return
        win = self._popup(title, on_close=lambda: self._close_choice(key))
        self._label(win, title, size=14, bold=True)
        body = self._label(win, text)
        buttons = tk.Frame(win, bg=WINDOW_BG)
        buttons.pack(fill="x", pady=(8, 0))
        for i, (label, callback) in enumerate(actions):
            def run(cb=callback):
                self._close_choice(key)
                if cb is not None:
                    cb()
            tk.Button(buttons, text=label, padx=12, pady=4, command=run).pack(side="left" if i == 0 else "right",
                                                                               padx=(0, 8) if i == 0 else (8, 0))
        self._choices[key] = (win, body)
        self._show_centered(win)

    def _close_choice(self, key):
        win, _ = self._choices.pop(key, (None, None))
        self._destroy(win)

    def close_choice(self, key):
        self._close_choice(key)

    def ask_open_file(self, title, filetypes, on_chosen):
        """A file picker on the Tk thread; on_chosen(path) is called (on the Tk thread) if a file was picked."""
        from tkinter import filedialog
        path = filedialog.askopenfilename(parent=self.root, title=title, filetypes=filetypes)
        if path:
            on_chosen(path)
