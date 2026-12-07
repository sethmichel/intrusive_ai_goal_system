# activity_tracker v1.7

A personal accountability system for Windows (v1.7). It tracks app and website usage,
blocks content, runs a work mode, enforces work and goal rules, and sends a daily
Discord report of any violations to a friend. Everything runs locally.

The real documentation is in `design_docs/` (local only, not in the repo)

## Features
- **Work mode**: Entering work mode blocks every website and app not on the allowed list. It tracks mouse and keyboard activity and, after a few minutes of inactivity, uses a camera to check if the user left so it can pause or cancel work mode. Work mode auto-resumes if the program is killed in Task Manager (the program restarts itself if the user does that).
- **Lockdown**: Extremely hard to turn off. It will auto-restart within 1 minute and flag that as a violation.
- **Web monitoring**: A browser extension reports all URLs the user visits and categorizes them. It also blocks anything the user has put in the block list.
- **App monitoring**: The program reports all apps the user uses and categorizes them.
- **Web/app limiting**: The user can block apps and websites during certain times of the day or set daily and weekly limits on them.
- (beta) **Basic goal system**: Record long-term goals and subgoals. Subgoals have due dates the user must meet. The user submits a photo to an AI to prove the subgoal is done.
- **Work goals**: The user is required to reach a certain number of hours of work mode per day.
- (Optional) **Go to the library**: The user is required to go to the library once a week as part of their work goals. A photo of the library is sent to an AI as proof.
- (Optional) **Treadmill Use**: (might be removed) The user is required to submit a photo of their treadmill usage to an AI once a week.
- **Pomodoro timer**: Set times and custom times. It works with work mode by self-pausing and self-resuming.
- **Violation reports**: If the user tries to cheat or does not meet a requirement, the program will create a message to send to someone the user chooses on Discord, such as an accountability friend. The message will say what the violation is. Optional: an AI is used to make a joke or poem relating to the violations that's also sent. All messages are queued and sent at 9 am to avoid spam.
- **Phone notifications**: The user will be notified about different things. They will also be told when a violation happens and exactly what the Discord message will say.
- **Multiple-machine sync**: Use the program on multiple computers and they'll sync data.
- **Low compute requirements**: This program never causes spikes in computer usage, even with the human detection system (it just checks whether there's a person in the camera view).
- **Update Window Mode**: Since the program is so hard to turn off, the user can enter 'update mode' which disables the lockdown features for 2 hours. This counts as a violation and sends a Discord message because it's a vulnerability that can be abused.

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
