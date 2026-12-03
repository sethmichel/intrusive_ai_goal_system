# Work mode (v1.5)

Work mode blocks everything except Windows itself and your allow list, and times how long you actually
work: if you leave the computer, the camera notices and the time you were gone isn't counted. Each day
you set a work goal; missing goals messages a friend on Discord.

Everything here runs locally. Lockdown (making the app hard to turn off) is built but **off** for now:
see [Turning on lockdown](#turning-on-lockdown) at the end.

## Setup checklist

1. `pip install -r computer_app/requirements.txt` (adds `opencv-python` for the camera).
2. Rebuild + reload the browser extension: `python monitoring_system/extension/build_extension.py`,
   then the reload icon on its card in each browser. The new version reports full URLs and a 30-second
   heartbeat, and needs the new `alarms` permission.
3. Restart the app: end **ActivityTracker.exe** in Task Manager (the tray icon has no Quit), then open
   it from the Start menu.
4. Optional: `python monitoring_system/Camera.py` while sitting normally, and once with nobody there. It
   prints face scores and motion per frame (nothing is saved). If you're not reliably detected, lower
   `FACE_SCORE_THRESHOLD` or `MOTION_PERCENT` in `monitoring_system/Config.py`.
5. For friend alerts, fill in `activity_tracker_discord_info_SECRETS.txt` in your Secrets folder, one
   `key=value` per line: `bot_token=` (the bot's token) and `friend_snowflake_id=` (your friend's Discord
   user id), plus optionally `message=` (your own words, put at the top of every alert, above the list of
   missed days; one line, write `\n` for a line break). The bot has to be in a server your friend is in,
   and your friend has to allow DMs from that server's members. Then check it with
   `python monitoring_system/Discord_Notifier.py --test`, which DMs them a test message. Until the file is
   filled in, alerts are simply not sent (nothing is saved up).

## Using it

- **Start:** the button on the far right of the GUI's top bar. There's no confirmation, but the camera
  has to be plugged in, free (not in a call), and uncovered, or work mode won't start and a popup says why.
- **Today's work mode time** is in the top bar, next to the Monitoring Data dropdown.
- **End:** click the button again. The tracker opens an "End work mode?" window showing today's and this
  session's time. Its **End work mode** button only unlocks after 60 seconds. "Keep working" closes it.
- **Restarts don't end it.** Work mode is saved to disk: a kill, crash, or reboot resumes it on the next
  start. Only the time the tracker was actually running counts. If the tracker restarts 4 times within
  10 minutes, something is probably crashing it, so it comes back without work mode.

## What's allowed

The blocked-content list always wins. Beyond that, work mode allows:

- anything under `C:\Windows` (cmd, PowerShell 5, Settings, Task Manager, File Explorer...)
- Microsoft Store apps (Clock, Calculator, Sound Recorder, Sticky Notes...): their windows belong to
  `ApplicationFrameHost.exe`, which is under `C:\Windows`
- PowerShell 7, Windows Terminal (where cmd and PowerShell open on Windows 11), and Git Bash

These are always allowed, so learning mode never adds them to the allow list. That's expected:
they don't need to be on it.
- Chrome / Edge / Brave themselves (each website is checked separately), plus their own pages (new tab, settings)
- this app's own windows
- everything on your allow list

A blocked **app** gets a full-screen overlay on every monitor with a flashing band. Closing it works,
but it comes back within about 10 seconds if you're still on that app. Some full-screen games draw over
it on their own monitor, but it still covers the other monitor. A blocked **website** is replaced by a
"Blocked by work mode" page that shows the address, so you can tell what to add to the list.

### The allow list

`activity_tracker_work_mode_allow_list_SECRETS.json` in your Secrets folder:

```json
{
    "Apps": {"code.exe": "", "winword.exe": ""},
    "Websites": {"docs.google.com": "", "example.edu": "", "linkedin.com/learning": "", "pdf file": ""},
    "YouTube Videos": {"<video id, or the video's URL>": "what it is"},
    "YouTube Playlists": {"<playlist id, or the playlist's URL>": "what it is"}
}
```

- **Apps:** process names as the Monitoring screen shows them.
- **Websites:** a host also allows its subdomains (`example.edu` allows `canvas.example.edu`). Add a path
  to allow only part of a site: `linkedin.com/learning` allows LinkedIn Learning but not the rest of LinkedIn.
  Local files opened in the browser are named like `pdf file` / `html file`. **`"pdf file"` allows every
  PDF**, whatever its folder or content, and PDFs on the web too (any address ending in `.pdf`).
- **YouTube:** single videos, or playlists (a playlist also allows any video played from it). Whole
  channels can't be allowed because a video's URL doesn't say which channel it's from. Either paste the
  whole URL or just the id:
  - Video: `https://www.youtube.com/watch?v=VIDEOID`, `https://youtu.be/VIDEOID`, a `/shorts/VIDEOID`
    link, or just `VIDEOID` (the 11 characters after `v=`).
  - Playlist: `https://www.youtube.com/playlist?list=PLAYLISTID`, any watch URL with `&list=PLAYLISTID`,
    or just `PLAYLISTID` (everything after `list=`, usually starting `PL`).
  - Put a URL under the right key: under "YouTube Videos" a `watch?v=...&list=...` URL allows only that
    video; under "YouTube Playlists" it allows the whole playlist.
  - Don't keep `youtube.com` under "Websites" (learning mode adds it): that would allow all of YouTube.
- The values are notes for you; only the keys matter.

Work mode reads the list once, when it starts. Edits during work mode, even after a restart, only apply
to the next session. That way adding to the list can't be used as a way out.

### Learning mode (on now)

`WORK_MODE_ENFORCE = False` in `monitoring_system/Config.py` means work mode doesn't block anything new
yet. Instead, every app and website you use during work mode is **added to the allow list file**, including
odd login pages and helper processes. The camera and inactivity checks run as normal. After a few work
sessions, open the file, delete everything you don't want allowed, then set `WORK_MODE_ENFORCE = True` and
restart the app.

## Leaving the computer

While work mode runs, you count as present if, within the last 3 minutes:
1. the focused app, window or browser address changed, or
2. you pressed a key, moved the mouse, or clicked.

Otherwise the camera checks for a person for up to 10 seconds. It stops at the first face, or at steady
movement, which catches you turned toward the other monitor. Frames are never saved.

- **Nobody there:** the work timer pauses and the time since your last activity isn't counted. A
  "Work mode paused" window offers **Resume** (the timer restarts now; the lost time stays lost) or
  **Quit work mode**, which opens the same 60-second end window. Pausing only stops the timer. Everything
  stays blocked.
- **Camera unplugged, busy, or covered:** a 5-minute countdown asks you to fix it, checking every 30
  seconds. If you fix it, the person check runs again. If you don't, work mode ends and the time since your
  last activity isn't counted.

## Work goals and the friend alert

The **Work Goals** screen in the GUI:

- **Today's goal** must be at least 1 hour, set before 3:00 PM, and can't be changed once it's set.
- **Tomorrow's goal** can be set and changed until midnight, when it becomes today's.
- The table shows the last month, one row per day: **Met**, **Missed**, or **No goal set**.

Days end at midnight. A session from 11 PM to 1 AM counts 1 hour on each day. A missed goal and a day
with no goal are both **bad days**. A day the PC stayed off is bad too. Your friend gets a Discord DM
from the bot for every bad day that makes **2 or more bad days in the last 7** (a rolling window, not
calendar weeks). So you can afford one bad day per 7, and every one beyond that messages them.

**At most one message a day, and nothing is saved up.** Days are judged at midnight (or at the next start
if the PC was off). If several alert-worthy days are judged at once, one message covers the latest. If
sending fails (offline, or the Discord info file isn't filled in), that alert is dropped and logged, not
retried. The Work Goals screen shows the last alert and whether it went out, and every send also pushes
a Pushover notification to your phone saying whether the Discord message went through (and why not, if
it failed), so a bot token that stops working months from now doesn't go unnoticed.

Days count from the first full day after the tracker first ran with this feature, so install day doesn't
count against you. To restart that count (say, once you're done testing the app), delete
`work_goal_alerts.json` (below) while the app is stopped: counting starts again from the next day.

Files in `monitoring_system/data/work_mode/` (gitignored): `work_mode_time.csv` (counted time per day),
`work_mode_sessions.csv` (one row per session: worked time, idle time not counted, how it ended),
`work_goals.json`, `work_goal_alerts.json`, `work_mode_state.json`.

## Resource use

Measured on the home PC with the EMEET C960:

| | |
|---|---|
| Normal running (no work mode, or no checks due) | no change. One `GetLastInputInfo` call per 3s poll. |
| Camera check | ~2–3 s when it finds you on the first frame (mostly opening the camera). ~11 s / ~1.5 CPU-seconds for a full 10-frame "nobody there" check |
| Face detection (YuNet) | 4–8 ms per frame at 320px |
| Memory | +~60 MB once OpenCV is loaded (first camera check), then it stays loaded |
| How often | only in work mode, and only after 3 minutes with no input or focus change. Every ~3 min while you read without touching anything |

A weak laptop should handle this. The camera is only open during a check, and its light shows when it is.

## Turning on lockdown

Not done yet, on purpose: it makes updates harder. When the app is settled:

1. `python computer_app/build_exe.py` (Task Manager then shows **Activity Tracker / ActivityTracker.exe**
   instead of pythonw). Rebuild only after adding a new import; code edits just need a restart.
2. Set `LOCKDOWN_ENABLED = True` in `monitoring_system/Config.py`. A browser in front whose extension is off, removed, not allowed in private windows, or can't run it
   (Firefox and others) gets closed, politely then forcefully, with a push to your phone. Browsers are the
   only programs it ever closes.
3. In each browser's extension details, turn on **Allow in Incognito / InPrivate / Private**. With lockdown,
   a browser without it gets closed.
4. From an **admin** PowerShell: `computer_app\install_startup.ps1 -Lockdown` (try `-DryRun` first). This
   replaces the startup shortcut with a scheduled task that runs as you, not elevated, at logon and every
   minute, and starts the tracker if it isn't running. Task Manager's Startup tab can't disable it.
   Disabling it needs admin. *This script hasn't been run for real yet.*

**Updating while locked down:** in an admin PowerShell run `Disable-ScheduledTask -TaskName "Activity Tracker"`,
end ActivityTracker.exe in Task Manager, update, then run `Enable-ScheduledTask -TaskName "Activity Tracker"`.
It starts within a minute.

### Known gaps (accepted)

- You can edit the code, push a breaking update, or disable the task as admin.
- Apps aren't killed, only covered by the overlay. Task Manager stays usable.
- Microsoft Store apps show up as a Windows process and get through.
- Browsers the tracker doesn't know about aren't checked. With lockdown on, the known non-Chromium
  browsers get closed.
- Killing the tracker 4 times in 10 minutes ends work mode through the crash-loop guard (kept on purpose
  as an escape route). The kills and the lost time show in the session log.
- While the tracker is down, nothing is blocked. That's about a minute with the lockdown task.
