import sys
from datetime import datetime

from Config import LOG_PATH

'''
the single log file (activity_tracker.log at the repo root) shared by the tray app, the tracker,
and the GUI. The tray and GUI are separate processes; both append to the same file.

  - send_output_to_log(): call at startup. Under pythonw.exe stdout/stderr are None, so print()
    output and tracebacks would vanish -- this points them at the log file instead.
  - log(message): a timestamped line that always lands in the log file, and on the console too
    when there is one (e.g. RUN_ME.py in a terminal).
'''

_log_file = None  # set when stdout/stderr were redirected into the log file


def send_output_to_log():
    global _log_file
    if sys.stdout is None or sys.stderr is None:
        _log_file = open(LOG_PATH, "a", buffering=1)
        sys.stdout = sys.stderr = _log_file


def log(message):
    line = f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {message}"
    print(line, flush=True)  # flush: fatal paths os._exit right after
    if _log_file is None:  # print() went to a console (or nowhere), so write the file directly
        with open(LOG_PATH, "a") as f:
            f.write(line + "\n")
