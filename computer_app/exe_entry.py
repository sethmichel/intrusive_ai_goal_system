import os
import runpy
import sys
import traceback

'''
The entry point build_exe.py packages as ActivityTracker.exe, so Task Manager, Startup and Details show
"ActivityTracker.exe" / "Activity Tracker" instead of pythonw.exe / Python.

The exe only carries Python and the libraries. The program itself still runs from the repo's .py files
(the exe finds the repo by walking up from its own folder, computer_app/dist/ActivityTracker/), so
editing code only needs a restart, never a rebuild. Rebuild only after adding an import of a library
or standard-library module the exe doesn't have yet -- `--selftest` checks for that.

    ActivityTracker.exe [--open | --watchdog]   computer_app/launcher.py: tray + tracker
    ActivityTracker.exe --gui                   RUN_GUI.py: the window
    ActivityTracker.exe --selftest <out file>   imports everything, writes "ok" or the error to <out file>
'''

SOURCE_DIRS = ("monitoring_system", "gui", "computer_app")


def find_repo():
    folder = os.path.dirname(os.path.abspath(sys.executable))
    for _ in range(6):
        if os.path.isfile(os.path.join(folder, "computer_app", "launcher.py")):
            return folder
        folder = os.path.dirname(folder)
    return None


def selftest(repo, out_path):
    try:
        sys.path[:0] = [os.path.join(repo, d) for d in SOURCE_DIRS]
        import importlib
        for name in ("Config", "App_Log", "Tracker", "Storage", "Server", "Blocked_Content", "Push_Notifier",
                     "Summary_Reader", "Item_Categories", "Api_Sync", "Camera", "Work_Allow_List", "Work_Mode",
                     "Work_Goals", "Discord_Notifier", "Tracker_UI", "Browser_Guard", "Json_Files", "Violations",
                     "Photos", "Claude_Vision", "Library", "Long_Term_Goals", "Update_Window", "Event_Log",
                     "Run_Guard", "Gui_Launcher", "Accountability", "Computer_Tracker", "app", "launcher"):
            importlib.import_module(name)
        import anthropic  # noqa: F401  (Claude_Vision imports it lazily)
        import pillow_heif  # noqa: F401  (Photos imports it lazily)
        import tkinter
        root = tkinter.Tk()  # proves Tcl/Tk's data files made it into the build
        root.destroy()
        import cv2
        import Config
        cv2.FaceDetectorYN.create(Config.YUNET_MODEL_PATH, "", (320, 240))
        import pystray  # noqa: F401
        from PIL import IcoImagePlugin  # noqa: F401
        result = "ok"
    except BaseException:
        result = traceback.format_exc()
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(result)


def main():
    repo = find_repo()
    if repo is None:
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, "ActivityTracker.exe has to stay inside the activity_tracker repo "
                                               "(computer_app\\dist\\ActivityTracker\\).", "Activity Tracker", 0x10)
        sys.exit(1)
    args = sys.argv[1:]
    if args[:1] == ["--selftest"]:
        selftest(repo, args[1])
        return
    if "--gui" in args:
        target = os.path.join(repo, "RUN_GUI.py")
        args = [a for a in args if a != "--gui"]
    else:
        target = os.path.join(repo, "computer_app", "launcher.py")
    sys.argv = [target] + args
    sys.path.insert(0, os.path.dirname(target))
    runpy.run_path(target, run_name="__main__")


if __name__ == "__main__":
    main()
