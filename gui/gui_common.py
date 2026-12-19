import json
import os
import threading
import tkinter as tk
import traceback
import urllib.error
import urllib.request
from datetime import datetime
from tkinter import ttk

from App_Log import log
import Claude_Vision
import Photos
from Config import SERVER_HOST, SERVER_PORT
from Server import CONTROL_HEADER, CONTROL_HEADER_VALUE, GUI_PID_HEADER
from Summary_Reader import DAY_ABBREVIATIONS, format_day_label
from Work_Goals import day_label, hour_label

'''
What the GUI's screens share: colors, formatting helpers, the tracker's local server, a background
runner for Claude checks, and a few widgets (scrollable frame, table, text window).
'''

TRACKER_URL = f"http://{SERVER_HOST}:{SERVER_PORT}"
# ignore any system proxy: the tracker is always on this machine
_tracker_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
REPORT_ROWS = 200  # rows in the Friend Reports table
IMAGE_TYPES = Photos.FILE_TYPES
JPEG_TYPES = Photos.JPEG_FILE_TYPES

COLOR_BG = "#ffffff"
COLOR_TEXT = "#1f1f1f"
COLOR_OVERDUE = "#c62828"
COLOR_OVERDUE_BG = "#fdecea"
COLOR_BLOCKED_BG = "#ffd6d6"  # monitoring rows in the blocked category (from the blocked-content file)
COLOR_MUTED = "#6b6b6b"
COLOR_MET = "#2e7d32"
COLOR_WORK_ON = "#2e7d32"
COLOR_WORK_PAUSED = "#ef6c00"
COLOR_WARNING = "#ef6c00"
COLOR_WEEK_BG = "#eef1f5"  # the Work Goals table's row above each week
COLOR_INFO_BG = "#b3e5fc"  # the light blue "i" button
COLOR_INFO_FG = "#01579b"


def tracker_request(path, method="GET"):
    """Ask the tracker's work mode endpoints (monitoring_system/Server.py). Returns its JSON reply, or
    None if the tracker isn't running / didn't answer."""
    request = urllib.request.Request(
        TRACKER_URL + path, method=method, data=b"" if method == "POST" else None,
        headers={CONTROL_HEADER: CONTROL_HEADER_VALUE, GUI_PID_HEADER: str(os.getpid())})
    try:
        with _tracker_opener.open(request, timeout=2) as response:
            return json.loads(response.read())
    except (urllib.error.URLError, OSError, ValueError):
        return None


def format_seconds(seconds):
    """3930 -> '1h 05m', 300 -> '5m', 20 -> '<1m', 0 -> '0m'"""
    if not seconds:
        return "0m"
    hours, remainder = divmod(int(seconds), 3600)
    minutes = remainder // 60
    if hours:
        return f"{hours}h {minutes:02d}m"
    if minutes:
        return f"{minutes}m"
    return "<1m"


def format_due(d, today):
    """'9/13 Sun' this year, '1/5/2027 Tue' otherwise."""
    if d.year == today.year:
        return format_day_label(d)
    return f"{d.month}/{d.day}/{d.year} {DAY_ABBREVIATIONS[d.weekday()]}"


def clock(moment):
    return hour_label(moment.hour, moment.minute)


def when_label(moment, today):
    """'3:05 PM' today, 'Wed 12/3 3:05 PM' otherwise."""
    return clock(moment) if moment.date() == today else f"{day_label(moment.date())} {clock(moment)}"


def parse_iso(text):
    try:
        return datetime.fromisoformat(text) if text else None
    except (TypeError, ValueError):
        return None


def run_in_background(widget, fn, on_done):
    """Run fn() on a thread (a Claude check takes seconds) and call on_done(result, error) back on the Tk
    thread. Unexpected errors are logged with their traceback."""
    outcome = {}

    def work():
        try:
            outcome["result"] = fn()
        except Exception as e:
            outcome["error"] = e
            if not isinstance(e, (ValueError, Claude_Vision.VisionError)):
                log(f"error in a background GUI action\n{traceback.format_exc()}")

    thread = threading.Thread(target=work, name="gui-background", daemon=True)
    thread.start()

    def check():
        if thread.is_alive():
            widget.after(200, check)
        else:
            on_done(outcome.get("result"), outcome.get("error"))
    widget.after(200, check)


class ScrollableFrame(ttk.Frame):
    """A vertically scrollable area; put child widgets in self.inner. Mouse wheel scrolls it
    while the pointer is over it."""

    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, bg=COLOR_BG, highlightthickness=0)
        scrollbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = tk.Frame(self.canvas, bg=COLOR_BG)
        self._window = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")

        self.canvas.configure(yscrollcommand=scrollbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._window, width=e.width))
        self.bind_all("<MouseWheel>", self._on_mousewheel, add="+")

    def _on_mousewheel(self, event):
        # the wheel event goes to whatever widget is under the pointer (a row label, checkbox, ...),
        # so check that it's inside this frame rather than relying on <Enter>/<Leave>
        hovered = self.winfo_containing(event.x_root, event.y_root)
        if hovered is None or not str(hovered).startswith(str(self)):
            return
        # only scroll when the content is taller than the visible area
        if self.inner.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(int(-event.delta / 120), "units")

    def clear(self):
        for child in self.inner.winfo_children():
            child.destroy()
        self.canvas.yview_moveto(0)


def make_table(parent, columns):
    """A Treeview with a scrollbar; columns = [(id, heading, width, anchor, stretch)]."""
    frame = ttk.Frame(parent)
    tree = ttk.Treeview(frame, columns=[c[0] for c in columns], show="headings")
    for column, text, width, anchor, stretch in columns:
        tree.heading(column, text=text, anchor=anchor)
        tree.column(column, width=width, anchor=anchor, stretch=stretch)
    tree.tag_configure("good", foreground=COLOR_MET)
    tree.tag_configure("bad", foreground=COLOR_OVERDUE, background=COLOR_OVERDUE_BG)
    tree.tag_configure("muted", foreground=COLOR_MUTED)
    tree.tag_configure("week", background=COLOR_WEEK_BG, font=("Segoe UI", 10, "bold"))
    tree.tag_configure("weekbad", background=COLOR_WEEK_BG, foreground=COLOR_OVERDUE, font=("Segoe UI", 10, "bold"))
    scrollbar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=scrollbar.set)
    tree.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")
    return frame, tree


def show_text_window(parent, title, text, width=100, height=34, formatted=False):
    """A read-only window with long text (rules, examples) and a Close button. `formatted`: the first line of every
    block (blocks are split by blank lines) is a bold heading, and lines starting with "- " become bullet points."""
    win = tk.Toplevel(parent)
    win.title(title)
    win.transient(parent.winfo_toplevel())
    frame = ttk.Frame(win, padding=12)
    frame.pack(fill="both", expand=True)
    box = tk.Text(frame, wrap="word", width=width, height=height, relief="flat", bg=COLOR_BG, fg=COLOR_TEXT,
                  padx=8, pady=8, font=("Segoe UI", 10))
    scrollbar = ttk.Scrollbar(frame, orient="vertical", command=box.yview)
    box.configure(yscrollcommand=scrollbar.set)
    if formatted:
        box.tag_configure("heading", font=("Segoe UI", 11, "bold"), spacing1=4, spacing3=2)
        box.tag_configure("bullet", lmargin1=8, lmargin2=24, spacing1=1)
        for block in text.split("\n\n"):
            lines = block.split("\n")
            if box.index("end-1c") != "1.0":
                box.insert("end", "\n\n")
            if len(lines) > 1:
                box.insert("end", lines[0], "heading")
                lines = lines[1:]
                box.insert("end", "\n")
            for i, line in enumerate(lines):
                if line.startswith("- "):
                    box.insert("end", "•  " + line[2:], "bullet")
                else:
                    box.insert("end", line)
                if i < len(lines) - 1:
                    box.insert("end", "\n")
    else:
        box.insert("1.0", text)
    box.configure(state="disabled")
    box.pack(side="left", fill="both", expand=True)
    scrollbar.pack(side="right", fill="y")
    ttk.Button(win, text="Close", command=win.destroy).pack(anchor="e", padx=12, pady=(0, 12))
    win.focus_set()
    return win
