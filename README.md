# activity_tracker v1.7

A personal accountability system for Windows (v1.8). It tracks app and website usage,
blocks content, runs a work mode, enforces work and goal rules, and sends a daily
Discord report of any violations to a friend. Everything runs locally.

The real documentation is in `design_docs/` (local only, not in the repo)

You'll need to inspect the code base before using to confirm exactly what does and doesn't cause a vioalation discord message to get sent to your friend. The gui does a good job of warning if something gets included, but it's still a lot of features.

## Features
- **Work mode**: Entering work mode blocks every website and app not on the allowed list. It tracks mouse and keyboard activity and, after a few minutes of inactivity, uses a camera to check if the user left so it can pause or cancel work mode. Work mode auto-resumes if the program is killed in Task Manager (the program restarts itself if the user does that).
- **Lockdown**: Extremely hard to turn off. It will auto-restart within 1 minute and flag that as a violation.
- **Web monitoring**: A browser extension reports all URLs the user visits and categorizes them. It also blocks anything the user has put in the block list.
- **App monitoring**: The program reports all apps the user uses and categorizes them.
- **Web/app limiting**: The user can block apps and websites during certain times of the day or set daily and weekly limits on them.
- **Basic goal system**: Record long-term goals and subgoals. Subgoals have due dates the user must meet. The user submits a photo to an AI to prove the subgoal is done.
- **Work goals**: The user is required to reach a certain number of hours of work mode per day.
- **Photo checks**: Make your own checks for anything you can prove with a photo (go to the library every week, walk on the treadmill, the gym...): just give it a name, frequency, due time, example of a good and bad photo, and a prompt. it'll confirm  you have a good prompt via an ai check, and check your prompt against your test photos - then it's good.
- **alarm system**: link one of the photo checks to an alarm and have its check due time change to be due within 10 minutes of the alarm. send you photo proof to the discord bot (to make it easy). The discord bot will message you starting 7pm asking for your alarm time.
- **Pomodoro timer**: Set times and custom times. It works with work mode by self-pausing and self-resuming.
- **Violation reports**: If the user tries to cheat or does not meet a requirement, the program will create a message to send to someone the user chooses on Discord, such as an accountability friend. The message will say what the violation is. All messages are queued and sent at 9 am to avoid spam.
- **violation report joke or poem**: Optional: an AI is used to make a joke or poem relating to the violations that's also sent. You have to approve this via the discord bot to have it sent. otherwise it's not sent.
- **Phone notifications**: The user will be notified about different things. They will also be told when a violation happens and exactly what the Discord message will say.
- **Multiple-machine sync**: Use the program on multiple computers and they'll sync data.
- **Low compute requirements**: This program never causes spikes in computer usage, even with the human detection system (it just checks whether there's a person in the camera view).
- **Update Window Mode**: Since the program is so hard to turn off, the user can enter 'update mode' which disables the lockdown features for 2 hours. This counts as a violation and sends a Discord message because it's a vulnerability that can be abused.
- **auto wakes up your computer**: the code wakes up the computer around 13 minutes before your violation report goes out, so that it send it on time. then windows itself should put your computer back to sleep unless you start using it. 
- **Optional Secretcy**: The program never reveals any info about goals, checks, photos, or anything unless you approve it in settings. Only reason it'd be annoying to have everything you do sent to your friend with no context. example: the discord message will say like "subgoal #3" or "check #4", or you can set it to say their actual names.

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

## issues
- Windows security smart app control 
    1) The Pillow_heic library dll gets flagged. you can either turn off smart app control or you can't have this program use any heic photos. you have to make your phone take photos as jpgs or pngs. heic is super hard to convert, there are a few windows tools but it's just more overhead and harder than it sounds.
    
    2) it also blocks this apps exe that you build. so you have to run it as pure python. Here are the differences in doing that
        - In Task Manager it shows as pythonw.exe / "Python", not ActivityTracker.exe. For updates, follow the same routine (python UPDATE_WINDOW.py start, then end it), but the process to end is pythonw.exe.
        - Don't run build_exe.py on this laptop. It would create the exe again, and the next run of the install script would switch back to it.
        - If you upgrade Python to a new version (e.g. 3.15), run install_startup.ps1 -Lockdown again. The task points at this Python version's own folder.
        - Code changes still only need a restart, same as with the exe.

- You'll need to set up a few scheduled tasks in windows as the code describes