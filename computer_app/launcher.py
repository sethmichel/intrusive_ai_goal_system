import ctypes
import os
import sys
import threading
import traceback

'''
The always-on Windows piece: starts at logon (install_startup.ps1 puts a shortcut in shell:startup,
or with -Lockdown a scheduled task; no console window either way), runs the monitoring tracker in a
background thread, and sits in the system tray (the ^ overflow area on the taskbar) via pystray.

Tray: left-click opens the GUI (gui/app.py via RUN_GUI.py). There is no right-click menu and no Quit:
the icon only shows it's running. The GUI is its own process, so closing its window only ends the GUI --
the tracker and tray keep running. The only way to stop monitoring is ending ActivityTracker.exe in
Task Manager (a running work mode session resumes at the next start, credited up to its last save).
Outside an update window (`python UPDATE_WINDOW.py start`) that's a violation for the friend's report;
see monitoring_system/Run_Guard.py. The GUI refuses to open a second window and focuses the existing one instead, so clicking the tray
icon repeatedly never stacks windows.

Start menu: install_startup.ps1 also adds an "Activity Tracker" Start menu shortcut (searchable)
that runs this with --open: starts the tray if it isn't running, and opens the GUI either way.

--watchdog: what the lockdown scheduled task runs every minute. Starts the tray if it isn't running;
if it is, exits silently (no GUI). It also leaves it off while an update window is open, so a rebuild
isn't fought.

Crashes: if the tracker thread or the tray dies, fatal_crash() records the crash in the run record
(crashes are forgiven, see Run_Guard.py), logs the traceback, shows an error popup, and the process
exits once the user clicks OK. Without lockdown nothing restarts it
until next logon; with the lockdown task it's back within a minute.

Packaged as ActivityTracker.exe (build_exe.py), the exe runs this same file from the repo, so code
changes still only need a restart; the GUI is then started as `ActivityTracker.exe --gui`.

Manual run:  python launcher.py [--open | --watchdog]   (running it again while it's up just opens the GUI)
'''

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_DIR = os.path.dirname(BASE_DIR)
MONITORING_DIR = os.path.join(REPO_DIR, "monitoring_system")
APP_NAME = "Activity Tracker"
TRAY_LOCK_NAME = "ActivityTracker_Tray_SingleInstance"

MB_OK = 0x0
MB_ICONERROR = 0x10
MB_SETFOREGROUND = 0x10000
MB_TOPMOST = 0x40000

sys.path.insert(0, MONITORING_DIR)

from App_Log import log, send_output_to_log
from Config import LOG_PATH
from Gui_Launcher import open_gui

# under pythonw.exe stdout/stderr are None and any print() would crash the
# tracker thread -- send everything to the shared log file instead
send_output_to_log()

_crash_lock = threading.Lock()


def message_box(text, flags):
    """Native Windows popup. Blocks the calling thread until dismissed; works from any thread
    and without a GUI toolkit, so it still works when the thing that broke is the tray."""
    return ctypes.windll.user32.MessageBoxW(None, text, APP_NAME, flags | MB_SETFOREGROUND | MB_TOPMOST)


def fatal_crash(what, details="", headline=f"{APP_NAME} crashed and monitoring has stopped."):
    """Last stop for anything that means this process can't keep monitoring: log it, show a popup,
    and exit once the user clicks OK. The lock makes a second failure (e.g. the tray dying while
    the first popup is up) wait here instead of stacking popups; os._exit then takes it down too."""
    with _crash_lock:
        log(f"FATAL: {what}\n{details}")
        try:
            import Run_Guard
            Run_Guard.record_exit(Run_Guard.CRASH, what)  # a no-op unless this process's tracker started a run
        except Exception as e:
            log(f"couldn't record the crash: {type(e).__name__}: {e}")
        if details.strip():
            what += "\n" + details.strip().splitlines()[-1]  # the exception line, e.g. "ValueError: ..."
        message_box(
            f"{headline}\n\n{what}\n\n"
            f"Full details are in:\n{LOG_PATH}\n\n"
            f"Click OK to close it. It starts again at your next login, or open it from the Start menu.",
            MB_OK | MB_ICONERROR,
        )
        os._exit(1)


def run_tracker():
    try:
        from Computer_Tracker import main as tracker_main
        tracker_main()
    except Exception:
        fatal_crash("The monitoring tracker crashed.", traceback.format_exc())
    # tracker_main() only returns on its own when another tracker already holds its single-instance lock
    fatal_crash("Another copy of the tracker is already running (RUN_ME.py in a terminal?), so this one "
                "is closing. Monitoring continues in that copy.", headline=f"{APP_NAME} can't start its tracker.")


def open_tray_gui(icon=None, item=None):
    open_gui()


def make_icon_image(size=64):
    from PIL import Image, ImageDraw
    s = size / 64  # drawn on a 64px grid, scaled so install_startup.ps1 can make a sharp 256px .ico
    img = Image.new("RGB", (size, size), (30, 30, 46))
    d = ImageDraw.Draw(img)
    d.ellipse((8 * s, 8 * s, 56 * s, 56 * s), fill=(137, 180, 250))
    d.line((22 * s, 34 * s, 30 * s, 42 * s), fill=(30, 30, 46), width=round(6 * s))  # checkmark
    d.line((30 * s, 42 * s, 44 * s, 22 * s), fill=(30, 30, 46), width=round(6 * s))
    return img


def write_icon_file(path):
    """The .ico the Start menu / startup shortcuts show (same drawing as the tray icon)."""
    make_icon_image(256).save(path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])


def main(open_on_start=False, watchdog=False):
    from Tracker import acquire_single_instance_lock

    if watchdog:
        from Update_Window import open_window
        if open_window() is not None:
            return  # an update window is open: the tracker may stay off until it ends
    tray_lock = acquire_single_instance_lock(TRAY_LOCK_NAME)
    if tray_lock is None:
        # already running in the tray: treat launching it again as "open the app" -- except from the
        # lockdown task's once-a-minute check, which only makes sure it's running
        if not watchdog:
            open_gui()
        return
    if open_on_start:
        open_gui()

    # any other thread dying uncaught also means something is broken
    threading.excepthook = lambda args: fatal_crash(
        f"Unexpected error in thread {args.thread.name if args.thread else '?'}.",
        "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)),
    )

    import pystray
    # pystray converts the icon to .ico to show it; ICO isn't one of Pillow's preloaded formats, so
    # without this it imports all ~45 image plugins to find it (~2 MB for nothing)
    from PIL import IcoImagePlugin  # noqa: F401

    log("starting tracker + tray")
    threading.Thread(target=run_tracker, name="tracker", daemon=True).start()

    # pystray's "invisible menu with a default entry": left-click runs the default item (open the GUI),
    # and with no visible items there's no right-click menu at all -- so no Quit
    menu = pystray.Menu(pystray.MenuItem("Open", open_tray_gui, default=True, visible=False))
    icon = pystray.Icon("activity_tracker", make_icon_image(), f"{APP_NAME} (monitoring)", menu=menu)
    icon.run()
    # nothing ever stops the tray loop on purpose, so icon.run() returning means it broke
    fatal_crash("The system tray icon stopped unexpectedly.")


if __name__ == "__main__":
    if sys.argv[1:2] == ["--write-icon"]:
        write_icon_file(sys.argv[2])
        sys.exit(0)
    try:
        main(open_on_start="--open" in sys.argv[1:], watchdog="--watchdog" in sys.argv[1:])
    except Exception:
        fatal_crash("Couldn't start.", traceback.format_exc())
