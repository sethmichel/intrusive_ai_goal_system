import subprocess
import time

from App_Log import log
from Tracker import running_process_names

'''
Discord's desktop app on this machine (not the bot: that's Discord_Notifier.py). While the app is open on a computer,
Discord may not make a sound or show a banner on your phone, and a bot can't ask it to. So the wake-up alarm (Alarm.py,
the only user of this) closes the app before it DMs you. The app isn't opened again.
'''

PROCESS = "discord.exe"
CREATE_NO_WINDOW = 0x08000000
TASKKILL_TIMEOUT_SECONDS = 10
GONE_WITHIN_SECONDS = 3  # a killed process can stay in the process list for a moment


def running():
    """Whether Discord is open here; also True if Windows won't say (then closing it is tried anyway)."""
    names = running_process_names()
    return names is None or PROCESS in {name.lower() for name in names}


def close():
    """Close Discord if it's open. Returns whether it was open and is closed now. Never raises: a Discord that won't
    close must not stop the alarm's message."""
    try:
        if not running():
            return False
        # /F right away: asked politely, Discord only hides in the tray. No /T: a browser it opened could be its child
        subprocess.run(["taskkill", "/F", "/IM", PROCESS], capture_output=True, creationflags=CREATE_NO_WINDOW,
                       timeout=TASKKILL_TIMEOUT_SECONDS)
        give_up = time.monotonic() + GONE_WITHIN_SECONDS
        while running():
            if time.monotonic() >= give_up:
                log("Discord couldn't be closed on this computer; your phone may stay silent")
                return False
            time.sleep(0.2)
    except Exception as e:
        log(f"Discord couldn't be closed on this computer ({type(e).__name__}); your phone may stay silent")
        return False
    log("closed Discord on this computer, so your phone makes a sound for the wake-up alarm")
    return True
