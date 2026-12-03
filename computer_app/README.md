# computer_app (Windows)

The always-on piece: a tray app that starts at login, runs the monitoring
tracker in the background, and opens the GUI (`gui/app.py`: long-term goals,
monitoring data, work goals, friend reports) when you click its tray icon. Everything
runs locally; the only outside services are Pushover (phone), Discord (the friend's
report) and Claude (checking library photos and subgoal proof).

## setup

```powershell
pip install -r requirements.txt

python launcher.py          # tray icon appears; tracker starts in the background
```

The icon shows up in the taskbar's `^` overflow area. Drag it onto the taskbar
if you want it always visible.

- **Left-click** the icon to open the GUI. If the GUI is already open, it's
  brought to the front instead of opening a second window.
- There's **no right-click menu and no Quit**. To stop it (e.g. to restart after a code
  change), first open an update window from a terminal at the repo root:
  `python UPDATE_WINDOW.py start` (not during work mode; it goes in your friend's next
  report, so keep them rare). Then end **ActivityTracker.exe** in Task Manager and have it
  running again within the 2 hours. Ending it outside an update window goes in your
  friend's report (crashes, shutdowns and power cuts don't; see
  `monitoring_system/Run_Guard.py`). A running work mode session resumes at the next
  start, credited up to its last save (every 15 seconds).
- **Closing the GUI window** only closes the GUI. Monitoring keeps running.
- **Start menu / Windows search "Activity Tracker"** opens the GUI, and also
  starts monitoring + the tray first if it isn't running.
- Running `launcher.py` again while it's already running just opens the GUI.

The browser extension for website tracking is separate. See
`../monitoring_system/extension/HOW_TO_INSTALL.md`.

## install (startup + Start menu)

```powershell
.\install_startup.ps1               # install
.\install_startup.ps1 -Uninstall    # remove
.\install_startup.ps1 -DryRun       # print what it would do
```

Creates two `Activity Tracker.lnk` shortcuts, both running `ActivityTracker.exe`
if it's been built (below), otherwise `pythonw launcher.py` (no console window either way):
- **shell:startup**: starts monitoring + the tray at every login.
- **Start menu**: runs with `--open`, so it's searchable and works as "open the app".

It also generates `icon.ico` (the tray icon's drawing) for the shortcuts. The
script refuses to install if that Python is missing the tray dependencies. It
isn't a real installed program: there's no entry in Settings > Apps, and moving
the repo folder breaks the shortcuts until you rerun the script.

`-Lockdown` (admin PowerShell, **not used yet**; see `../design_docs/v1.5_how_work_mode_works.md`) replaces the
startup shortcut with a scheduled task that runs `--watchdog` as you, not elevated, at logon
and every minute. `--watchdog` starts the tray if it isn't running and otherwise exits
silently, and leaves the tracker off while an update window is open. Disabling the task
needs admin.

## ActivityTracker.exe (clear name in Task Manager)

```powershell
python build_exe.py
.\install_startup.ps1   # point the shortcuts at the exe
```

PyInstaller one-folder build in `dist/ActivityTracker/` (gitignored, ~175 MB, mostly
OpenCV). Task Manager, Startup and Details then show **Activity Tracker /
ActivityTracker.exe** instead of pythonw / Python. The GUI runs as `ActivityTracker.exe --gui`.

The exe is a thin launcher (`exe_entry.py`). It carries Python and the libraries but runs
the repo's `.py` files, so **code changes only need a restart, never a rebuild**. Rebuild
after adding an import of a library or standard-library module the exe doesn't have.
`build_exe.py` scans the source for imports and self-tests the exe at the end. Open an
update window and end ActivityTracker.exe in Task Manager before rebuilding, since a running
exe can't be overwritten. (v1.6 added `anthropic` and `pillow-heif`, so going from v1.5 to
v1.6 needs a rebuild.)

## crashes

If the tracker or the tray crashes, a popup says so and the app exits when you
click OK. The crash is written to the run record, so it isn't reported to your friend. Nothing restarts it until your next login (with the lockdown task: within
a minute). Tracebacks go to
`activity_tracker.log` at the repo root, the one log file for the tray, tracker,
and GUI (see `monitoring_system/App_Log.py`). Under pythonw all printed output
goes there too; from a terminal, prints stay on screen but logged errors and
warnings still land in the file.

A GUI error doesn't stop monitoring. A failed button click shows an error popup
and the window stays open. If the whole window crashes, you get a popup, and
monitoring keeps going in the tray.

## dev notes

- The tray's menu is pystray's "invisible menu with a default entry": one hidden
  Open item, so left-click opens the GUI and right-click shows nothing. If a menu
  ever comes back: pystray runs menu actions inside the tray window's message
  handler, and a dialog opened from there never gets mouse clicks, so any item that
  shows a dialog has to do it from its own thread.

- `RUN_ME.py` (repo root) runs the tracker in a terminal for testing. The
  tracker holds a single-instance lock, so if the tray is already running it
  exits instead of double-tracking (and vice versa: the tray shows a crash popup
  saying another copy is running).
- `dashboard.py` + `ui/` are the old pywebview dashboard for the Pi server,
  which is out of scope for now. The tray doesn't use them.
