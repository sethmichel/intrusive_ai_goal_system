import os
import sys

'''
Opens, closes, or shows the update window: 2 hours in which the activity tracker may be stopped and
restarted (to deploy code changes, rebuild ActivityTracker.exe, fix bugs) without it counting against you.
Outside one, ending the tracker goes in your friend's next report. Opening one goes in it too, so they
should be rare. The tracker has to be running to open one, and it refuses during work mode.

    python UPDATE_WINDOW.py start     open one (asks you to confirm; --yes skips that)
    python UPDATE_WINDOW.py end       close it early
    python UPDATE_WINDOW.py status    is one open? the last few

See monitoring_system/Update_Window.py.
'''

REPO_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(REPO_DIR, "monitoring_system"))

from Update_Window import main

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
