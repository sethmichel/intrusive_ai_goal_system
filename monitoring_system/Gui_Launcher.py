import os
import subprocess
import sys

from Config import REPO_DIR

'''
opens the GUI window (gui/app.py via RUN_GUI.py) as its own process -- from the tray icon
(computer_app/launcher.py) and from the tracker's popups. The GUI focuses its existing window instead of
opening a second one.

As ActivityTracker.exe (computer_app/build_exe.py) the exe runs it with --gui; otherwise pythonw (no console).
'''

RUN_GUI_PATH = os.path.join(REPO_DIR, "RUN_GUI.py")


def open_gui():
    if getattr(sys, "frozen", False):
        subprocess.Popen([sys.executable, "--gui"], cwd=REPO_DIR)
        return
    pythonw = sys.executable.replace("python.exe", "pythonw.exe")
    exe = pythonw if os.path.exists(pythonw) else sys.executable
    subprocess.Popen([exe, RUN_GUI_PATH], cwd=REPO_DIR)
