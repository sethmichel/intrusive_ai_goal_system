# activity_tracker

A personal accountability system for Windows (v1.6). It tracks app and website usage,
blocks content, runs a work mode, enforces work and goal rules, and sends a daily
Discord report of any violations to a friend. Everything runs locally.

The real documentation is in `design_docs/` (local only, not in the repo):
`v1.6_design.md`, `v1.6_how_accountability_works.md`, `v1.5_design.md`,
`v1.5_how_work_mode_works.md`.

## Layout

- `monitoring_system/` — the tracker, blocking, work mode, and accountability rules
- `gui/app.py` — the local GUI (run with `python RUN_GUI.py`)
- `computer_app/` — tray app that runs the tracker at login; builds `ActivityTracker.exe`
- `RUN_ME.py` — runs the tracker in a terminal for testing
- `UPDATE_WINDOW.py` — `start | end | status` for update windows (stopping the tracker outside one is reported)
- `deprecated/` — the paused Pi server, phone app, and old goal list

## Setup

```powershell
pip install -r computer_app/requirements.txt
python computer_app/launcher.py
```

Then load the browser extension (see `monitoring_system/extension/HOW_TO_INSTALL.md`).
Secret files (API keys, goals, block list, allow list) live in a folder outside the repo.
