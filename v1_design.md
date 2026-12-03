# v1.5 design - an aggressive v1.0
(still no pi server support, or phone app)

## current 1.0 features
- tracks apps and websites, saves their time, user can see them in daily, weekly, monthly times. also catagorizes each item and shows time by category
    - desktop app and browser extension
- blocks unwanted content totally
- paired with a 2nd browser extension in another repo which blocks annoying elements of linkedin, amazon, youtube, facebook, and instagram. this extension also blocks all youtube shorts, all facebook reels, and limits the user to 10 instagram reels every 5 hours.


## v1.5 changes
note that this is windows 11.
first question: could this be listed places under a different name? it seems to be activity tracker, or python, or pythonw.exe judgeing by task manager.

part 1
- make this program nearly impossible to turn off
    - first, how can we make this actually impossible to turn off? right now it has a system tray icon that I can right click for the options "open" or "quit". quit just opens a confirmation menu. open opens the gui. perhaps we can remove the app icon from teh system tray so it can't be closed that way? if so then also remove the confirmation window code and right click options I mentioned. 
    - searching 'activity tracker' in the start menu shows an uninstall button that takes me to the settings, apps, installed apps menu where you can choose to do something to any downloaded app on the computer. on teh misc apps I see options for modify, advanced options, uninstall. oh, insterestingly activity tracker isn't on the list here for some reason even though I'm viewing "all drives" (I have 2 ssd's). is it under a different name?
    - task manager. the user right now can open task manager and end the process. is there any way to make this impossible? how do core windows things do it since I can't end some of those? can we at least make it admin required? or if necessary should we have 'end task' instead open a confirmation menu in app which is impossible to confirm and auto closes in 1 second? I'm just trying to figure out how to make this impossible.
        - gui closed but app open: details has pythonq.exe with the app icon, meaning that's it. startup apps has pythonw.exe but with the normal python symbol. processes has "python" listed with the app icon meaning that's it.
        - gui open: processes has "python" with 2 subprocesses, one is python with the app icon, the other is "activity tracker". startup apps is the same. details has two different pythonw.exe, one is the python symbol the other is the app symbol.

- if we're successful in making it impossible to turn off, then we need a way to restart it for when I code updates to it. this can be done either by litterally having some way to restart it so it has no downtime, or we block every possible way to turn it off except for entering a code that only my friend has so I'd have to ask them.

- can I give this root access or something? I've heard that university anti cheat software like proctorU or something has root access and that's why it gets protested so much. however, does it present a security risk to give a homemade app root access, as in could it act like a highway for hackers to gain root access via my app?

part 2
- new 'Work Mode' feature. work mode is a brutal restriction. it blocks absolutly everything (apps and websites) except windows processes, and a preapproved list of apps and websites. I'll need to slowly add more to that list as I find the random app processes I need for work. an example of this is I can only access teh microsoft suit, google drive, codeing tools, unviersity websites, spotify, notepad, my email - and that's it (obvisouly the list would be much longer than that but this example is just to give an idea). for reference, monitoring_system\Blocked_Content.py blocks websites on a sepearate secret list right now.

- total time spend in work mode for that day is shown on the front page of gui when you open the app. it also tracks how long each work mode session was in a file somewhere. I'm not sure the best place in teh ui to put this info, it's fine to leave it out for now. I suppose after the "monitoring data" dropdown, write "todays work mode time: {time}". on the far right of the gui is the work mode button. clicking this button turns the mode on with no confirmation. clicking it again should turn it off but with friction. 
    - the friction: 1) send a push notification to my phone like we do when I access blocked content. 2) I have to click the confirm button 5 times on the popup confirmation screen. 3) the popup confimation screen shows my total time in work mode for that day, and the session time both as of the popup (so don't bother writing code to keep updating it on this popup screen, just print the time as of the window being made).

part 3
- inactivity tracking. we need a way to track if the user leaves the room while in focus on something for work - vs code for example while they go eat lunch in another room. I have a external camera I'd be willing to turn on - and if we choose to use the camera for this then work mode would require the camera to be on and for the picture to not be blocked (the camera has a cover over the lens).
    - how we know the user is there: 1) swapping websites, browser tabs, apps in focus. 2) if the user is on 1 app or whatever for a while then we'd need to rely on how long it's been since they made made a keystroke, mouse movement, or mouse click. do option 2 I guess after 3 minutes of no activity. we only need to see one of them to confirm the user is still there (so order them by how easy they are to check) 3) if we can't detect anything from option 1 or 2, then we need to screenshot the camera or take a picture with the camera (I'm not sure which option is easier), lower it to like 320x240 or something, and run a tiny face dectector like open cs's yunet, or media pipes short range blazeface. if we can't get those options to work for some reason then we can resort to claude haiku. I don't mean code all those image recognitions so we have fallbacks, I mean let's see which of those options is easiest. the whole goal of the image is jsut to see if a human is sitting in front of the camera, no need to see if its the correct human by face details or anything - just is someone there.
    - if no one's there after we do option 3: pause work mode tracking, subtract the 4 minutes from work time (mentioned in option 2). and make a popup window saying work mode paused, with a resume button and a quit work mode button
        - resume resumes work mode from that time, it does not restore the 4 minutes we subtracted
        - quick work mode opens the high friction quit window mentioned in part 2 when we click the main work mode button in the main gui. only when that friction is passed and work mode actually ends to do we close both open windows.

- we need to assess system resource use of part 3, because I may also deploy this on my very weak laptop using its built in camera. but 95% of my time will on my home pc which has power to spare.

## feasability, notes about my ideas
- the process is pythonw.exe running launcher.py. Startup apps shows pythonw.exe because the shortcut install_startup.ps1 puts in shell:startup points at pythonw.exe. "Activity Tracker" only shows up when the GUI is open because its window has that title. it's not in my uninstall settings page because nothing ever registered it.
    - **action**: I want it's name to be clear. so package it with PyInstaller as ActivityTracker.exe. Then Task Manager, Startup and Details all show that name.

part 1: hard to turn off
- I'm the admin so it's basically impossible. a reframe is make as hard as possible, and has high friction / annoying as possible.
- I can't use protected windows light becauase microsoft hasn't signed my app.
- I can't make it a critical windows process or link it to something critical because that can blue screen my pc.
- for processes, end task kills the process outright, we can't have a confirmation window. best I can do is restart it
- one option would be to downgrade my account to a normal user and give my friend the admin password - but I cant' do that because I need admin persmissions for code work often.

browser extension is killable by the user easily.

root access apps like proctorU use kernel drivers that I can't use - they're microsoft approved.

**main issue** my main idea is that I have a 2nd service as SYSTEM that can restart my program. however any malware i have can hop on that and edit it to get system access for free. that's my onedrive repo and who knows what else. in the age of ai hacking this is a terrible idea. there are ways to minimize the impact of this, but I really think it just presents risk and complicates things such that I wouldn't be able to diagnose any issues.

addition to the work mode idea: the user might take a class on something like kubernetes admin usage or something or need leetcode tutorial videos. so we can approve speific youtube links but default to block all of youtube. similarly, all of linkedin learning should be allowed, but actual linkedin itself should be blocked.

**warning** killing apps could also kill critical processes, this is too risky no matter what the app is. except for a internet browser, that should be fine

**actions**. 
First, important notes: 
    - whenever I say "pausing work mode" what i actually mean if the work mode timer stops. all work mode restrictions are still in effect so the user can't just unplug the camera or something to pause work mode and regain access to everything.
    - my account is an admin account. this can't change as I need admin permissions to do my work.
    - we're not doing anything that presents a security risk. in the age of ai hacking I do not want to expose myself even if it's "safe"

1. REJECTED: if the process is killed or I guess if it ever stops for any reason, restart it asap, notify my phone. maybe a windows service as SYSTEM that acts as a watchdog to restart it. this is a separate process, so 2 processes.
    - too much of a security risk to have 2 processes.
    - what we'll do is one scheduled task, running as you (not SYSTEM, not elevated). It triggers at logon and again every 1 minute, and its only job is "start the tracker if it isn't running." The tracker's existing single-instance lock makes extra starts harmless. There's no second process of ours and no new privileges
    - this should mean that even if we end the process somehow it'll restart by itself quickly.
    - this should also replace the startup shortcut. Today you can disable it with one click in Task Manager > Startup apps. but a scheduled task won't appear there
    - admin can still disable the task though
2. keep the tray icon so I know it's running. but drop the right click menu options. how I can open the gui is likely to search for the app in start, and open it there. I assume that would open the main gui.
3. how to solve killing the browser extension: the tracker already beeps when the extension goes quiet. Upgrade that to "a browser is in front but the extension isn't reporting → treat it as tampering," then kill the browser and send a push. That one rule also covers incognito, Firefox and portable browsers.
    - browsers are the only apps we're allowed to kill. it's too risky to kill more
    - if possible: Ask the app to close first, then force-kill it after a few seconds.
4. I guess we have to assume I'll never push an update that purposly bricks the app or makes it do nothing. I can't give my friend my admin password either. what we could do is have updates apply to the program after x hours, however I think that'll complicate developement too much because deployments will need to be separate folders and then I'll have copies of this everywhere and won't know where my actual program is. let's just see how it goes without a update delay
5. if we're only killing browsers and not other apps how does it block other apps? let's go simple and make a full screen popup that reopens if closed every 10 seconds. oh, this will need to happen on all monitors which means we'll need to check how many monitors I have.
    - but doing a full screen popup then makes that popup the focus. this should be fine, the user will have to do something about the popup and then they'd resume the blocked app so teh popup will appear again. the blocked app not being in focus for a few seconds shouldn't matter.
    - video games are kind of an issue. I won't be able to cause a popup to appear in front of some games, however, the popup should appear on all monitors so it'll be at least a little annoying. to make this issue more annoying, add a flashing light to the popup, then it'll be much more annoying since the popup keeps reappearing.
    - a video game on my other monitor while vs code is in focus isn't an issue. the user would have to go back to teh game at some point which will trigger the popup.
6. I can always just edit the code files to get around this, however I expect that won't be an issue so let's leave it for now
7. in work mode: powershell, command line, git bash, settings are allowed. task manager isn't really possible to block without giving the app admin permission which i don't want to do.
8. a kill during work mode will cause work mode to start on startup. since I assume the scheduler restarts the app, it'll resume work mode
9. question: While the tracker is down, the extension blocks nothing, because it ignores errors. Should it fail closed: remember that work mode was on and block everything until the tracker answers again? Without that, a kill gives you about a minute of free browsing.
    - answer: a minute of unblocked stuff doesn't matter so this isn't an issue.

10. an issue appears because I need to add spcific youtube videos and youtube channels on the allow list but block everything else on youtube. the browser extension only report domain changes right now, so we need to update the extension to report addresses. however, channels and videos don't have specific parts of the url, so it's pretty hard to tell if the user is looking a blocked vs allowed channel. youtube playlists are easy though.
    - we should allowlist both specific videos, entire channels, and linkedin learning but not linkedin the social media
    - let's forget allow listing youtube channels since it's hard. I'll allow list specific videos, and playlists instead. also linkedin learning is an example of an allow list while regular linkedin is blocked.

11. Only allow adding to the allowlist while work mode is off. Otherwise "Allow" becomes the escape hatch
12. Reboot is the real escape. If work mode doesn't survive a restart, the 5 clicks don't matter, since rebooting takes a minute. Work mode should be saved to disk and resume on boot.
13. friction change: 5 clicks takes about 2 seconds. A delay works better, let's make the confirm button only unlock after 60 seconds. Also, a push to your own phone is a log entry rather than a deterrent. Sending it to your friend would actually change behavior. so let's also not send a push to my phone since it's really just a log and I'll know what I'm doing - I don't need a notice. regarding a friend, I'll need a new feature to set my work goal for the day, like 3 hours by the end of the day, then some hours the next day... and if I fail to meet the goals in 2 days in a 7 day period it notifies my friend. that means if I slack 2 days a week, I'll be punished for it. this needs some ui consideration, I need to 1) see the last month of work logs simply summarized to show the date, if I met my work goals, if I failed my work goals, or if I never set a work goal for that day. this can be a scrollable table where each day is 1 row. 2) the 2 days in 7 days rule right now has a vunerability where I can just not set work time goals for a day. this should not count as a failed day. however - I only get 1 per 7 days. so that means the worst I can do is fail my work goal 1 day, and not set a work goal 1 day - anything else in that 7 day period will notify my friend. 3) I'll need to set up email code for my friend as they don't have the notification app that I use for personal apps (and the notification app costs $5). 
    - work mode for a day depends on midnight, so tracking for monday ends at 11:59 pm monday and a rollover will start counting for tuesday. this means I have to hit my work goes my midnight. normal monitoring data likely does this as well, if it doesn't then it should.
    - work mode work goals have an issue then where I can set a 1 minute work goal at 11 pm. so we need some rules. 1) the min work goal is 1 hour. 2) it must be set by 3 pm 3) I'm allowed to set the next days work goal too, but only the next days. the next day can be set up until midnight, then it becomes the current days work goal.
    - the 7 days I was refering to is a rolling window, not a calender week. 
    - the friend gets a message per offense. so they can get multiple a week
    - 2 days where I don't set a goal are also a failure.
    - days when the pc is turned off... i guess that's a failed day, this'll basically never happen.
    - I do have a laptop but I don't use it much. I'll very likely install this software on it too and then link the two or something.
    - we'll use email to message my friend
14. inactivity checks. GetLastInputInfo shows keystrokes, mouse clicks, mouse moves - that's what I want. the reason we want to check this as step 2 of our inactivity check is if the user is editing a word doc for example and not switching apps for step 1 to notice. this is also only for work mode, so there's no need to check game controllers since they're never used for any work.
15. face detection: really we just need human detection and not face detection but whatever works. we'll use open cv's yunet. as for face dection missing me... that's tricky. I suppose let's have it check over 10 frames over 10 seconds or until it gets a "yes". if after the 10 seconds it's all "no" then we confirmed the human is gone. if the human is gone then all 10 of those frames should be exactly the same thing unless the human is walking in the background which is very unlikely. if the frame is black then the lens is on, this should never happen and should be a warning and have a popup happen. we cannot enter work mode with the lens covered. this lens check also should happen at startup, it should also have this popup  if no camera is detected and make work mode impossible to start since the camera is required for work mode.
16. there's no need to ever save a camera image.
17. camera lens covered and unplugged: the camera is only used in step 3 of the invactivity check, and when work mode starts. when work mode starts it needs to check that 1) it's plugged in and the code can reach it, 2) the lens cover isn't on which really means check if the image is totally black. either case failing means work mode can't start.
    - if it's unplugged during work mode (maybe the code detects it was just unplugged or the code fails to reach it at step 3 of the inactivity check), we have a 5 minute countdown timer asking the user to fix the camera and it checks every 30 seconds if the camera is fixed. after 5 minutes it exits work mode. 
    - if the lens cover is on during work mode, we do the same thing. ask the user to fix it, check every 30 seconds for 5 minutes, then exit work mode if it's not fixed.
    - in both cases if work mode is exited as a result of this camera problem then we need to make sure we subtract that time from work mode. this likely means the human left the computer so it is inactivity.
18. for inactivity, if you think it's easy then subtract the actual suspected idle time instead of the fixed 3 or 4 minutes that I said.
19. for making the list of allowed websites/apps while in work mode, let's make a fake work mode to start with where it doesn't actually block anything new, it just saves every unique app and website visited while in work mode in a list, then I'll go through a remove everything I want blocked - the end result will be a list of everything allowed which will include random auth pages and obscure stuff that I actually need access to. then we can change it to actually block things. inactvity checks and camera checks should run as normal. 
20. my camera could be busy with a teams/zoom/slack call, I just won't be in work mode during that as I dont' have a solution to that issue. I'm never on video calls anyway.
21. the work mode allow list is a separate doc in the same folder as the blocked list. it's called "activity_tracker_work_mode_allow_list.json"
22. nothing on my block list will every be on my work mode allow list, the block list has priority if that ever happens.
23. crash loop handing. if it dies 4 times in 10 minutes while in work mode then we have a bug that's crashing it and it should not restart in work mode on the next restart.
24. microsoft store apps slip though. I guess I'll just allow them and see what's allowed and what's blocked. I don't think I use anything from the store but who knows what was originally from there. the issue is store items are under windows/system32 which I need to allow
25. work mode will read the allow list once at start and ignore any changes to it during work mode.
26. since I'll likely port this code to my laptop, we can deal with folder issues later, my laptop will not run this from a onedrive folder, otherwise it might overwrite data or something since onedrive syncs.

clarifications
- a kill resumes work mode
- for blocked apps: do a full screen overlay with some part of it flashing, and it reappears every 10 or so seconds
- the day ends at midnight. so a session from 11pm to 1am is 1 hour on the first day and 1 hour on the second day.
- can a work goal be changed? I wrote that you can add a work time goal up until like 3 pm or something and you can add tomorrows work time goal. you cannot edit todays work time goal, but you can edit the next days work time goal. this should help prevent me from accidently setting 12 hours of work instead of 2 hours of work.
- for the rule of 2 bad days in a rolling window of 7 days: each new bad day sends one message if we reach a trigger point which is 2 days I did not meet my work time goal, or 2 days I did not set a work time goal, or 1 of each. and an additional message each additional day of missing my work goal or not setting a work goal. so send a message on 2 failures, another on 3 failures... in a 7 day window where a failure is not setting work or not working long enough. the pc being turned off for a full day is a day where no goal was set.
- my friends email address, and the subject line of the email will live in the secrets folder. we'll send 1 email, I'll instruct him to whitelist the sending email address so it doesn't go to his spam.
- **changed 2026-12-02:** email is replaced by a Discord bot DM (the bot in our server; token + friend's user id in `activity_tracker_discord_info_SECRETS.txt`). Hard limit of one friend message per day, and no queue: a failed send is dropped, not retried. The tray icon has no right-click menu (no Open/Quit) at all. Secrets live in `../../Secrets` relative to the repo and every file there ends in `_SECRETS`; the repo is out of OneDrive.
- the camera checks are at work mode startup, not on app startup or when my pc wakes up.


### order of things
whatever you want BUT we're not doing part 1 yet, this will very likely require several updates to get it right and I do not want the app to be locked down and make it way harder to update. you can code the skeleton of part 1 but don't actually lock the app down yet.

how I turn it off for updates: I'll need to disable the scheduled task as admin then end it in task manager.

### vunerabilities
- I can still edit the code files
- I can push a breaking update which has no delay
- it doesn't kill apps, just has an annoying popup every 10 seconds.
- I can end the app in ending the scheduled task as admin then ending the process in task manager
- task manager is unblocked in work mode, I can make the popup thing happen with it though, but it's how I recover if something breaks, but the popups only appear every 10 seconds so I'd have enough time between them to close it in task manager
- microsoft store apps slip though. I guess I'll just allow them and see what's allowed and what's blocked. I don't think I use anything from the store but who knows what was originally from there. the issue is store items are under windows/system32 which I need to allow
- unknown browsers aren't affected by these rule, however I won't use unknown browsers

=======================================================================================

# new V1 design. older notes are not priority anymore

1) monitoring_system/  
- Apps: Computer_Tracker.py polls the foreground window every 3s via ctypes
- Websites: browser extension (background.js) posts the active tab URL to a local server; per-browser build step handles Chrome/Brave/Edge.
- Incognito/private: handled by a manual "Allow in Private" toggle per browser (documented in HOW_TO_INSTALL.md step 4) — no code gap, just never verified end-to-end
- Gaps: Firefox unsupported, extension has no store listing (manual "load unpacked" per browser, no auto-update), no auth on the extension→tracker localhost POST, timestamps are naive local time not UTC, write-to-Pi happens on every session-end (noted as needing throttling).

2) remove phone and raspberry pi server parts from production. don't delete them but just make them not run

3) goal system



=======================================================================================

notes-structuring_ideas.md has accurate info
readme.md also has accurate info but is more dated than notes-structuring_ideas

# feature list
- monitoring system
    - always on tracking system that monitors all exe file in focus on the computer and their durations. if it's a web browser then it uses the browser extension to get the website name. this creates a log of exactly how long the user spends on apps and websites and that data can be used throughout the app.

- phone app
    - screens
        - home
            - shows todays todo list
        
        - ai chat
            - a normal chat window that connects to your chosen ai that you provided the api key for. In 1 shot ai conversations, the user can select to move to this chat and the context should carry over (TODO: how does it carry over? do we have the ai summarize the chat and give it to itself, or can the system move the conversation over to this screen?)
        
        - scheduled tasks
            - routines, 1 off todo items. set name, due date, frequenct... I think it's described in the other docs
        
        - long term goals
            - described in other docs


# features not included
- annoyance scaler  
    - we'll do this after everything is setup since it's pretty precise
- email monitoring
- smart plugs
- kanban integration
- github tracking
- leetcode tracking
- ios app blocking
- Pi as sole data store, no backup story. Writing to SQLite on every focus-change event is a lot of small writes — fine for a Pi CPU-wise, but SD cards wear out under sustained write load, and if it dies you lose the whole tracker + tasks + goals history. Worth at least a nightly sqlite3 .backup to another disk/cloud, or using a USB SSD instead of the SD card for the DB file itself.
- browser extension is done and tested. but right now the user has to load it in the browser themselves. I'll investigate this more in a future update
- I've only said 5 rounds of iterations as a random number, I'll improve this over time is what I mean. I'll design the roadmap after I have a working v1 so I can understand that state of things better


# how do the phone app and computer app talk to each other?
- option 1: rest + tailscale + pi
    - Run a lightweight REST API (FastAPI, since your monitoring system is already Python) as a background service on whichever machine holds the SQLite file — a Raspberry Pi/NAS if you want it always-on independent of your daily driver sleeping. Both apps talk only to this API, never the raw file. Put that machine on a Tailscale (or plain WireGuard) network so your phone reaches it from anywhere with zero open ports and zero public attack surface — nothing internet-facing exists for someone to attack, since the API is only reachable from devices you've explicitly joined to your own private mesh. This directly satisfies the "very secure" requirement almost for free, and it's a well-trodden pattern for exactly this kind of personal-data self-hosted project.
    - components and design
        - raspberry pi zero 2 w ($30). runs linux, sqlite, tailscale, doesn't need soldering. you can also look at orange pi zero 2/3, radxa zero, banana pi. or dell wyse 3040/5060, these are made to always run in offices for stuff. or an old phone running termux (android)
        - really I need a always on linux box to host a db, api, tailscale. the phone and computer are clients to it


# database design (v1, sqlite)
NOT BUILT YET - for review only.

Scope = only what's in the v1 feature list above: monitoring system, home/todo, ai chat, scheduled + one-off tasks, long term goals.
Explicitly no tables for: annoyance scaler, email, smart plugs, kanban, github tracking, leetcode, ios app blocking. Those get their own tables when they're actually built, not reserved space now.

Two decisions this design leans on:
1. **Single writer.** Per the "rest + tailscale + pi" architecture above, the phone and computer are both just HTTP clients of one API in front of one sqlite file. No offline multi-writer merge to support, so plain `INTEGER PRIMARY KEY` (sqlite rowid) is enough — no UUIDs.
2. **UTC in, local date out.** Every timestamp column is stored UTC. "Today", "missed yesterday", and the goal checkin cadence all depend on a day boundary, so `settings.timezone` is the one place that gets defined, and the app computes local dates from it at query time. This was called out as a "later feature" in the original README but it's cheap to do now and painful to retrofit.

```sql
-- single-row config. no email/leetcode/github toggles in v1 since those features don't exist yet.
CREATE TABLE settings (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    timezone TEXT NOT NULL DEFAULT 'America/Los_Angeles',
    goal_checkin_interval_days INTEGER NOT NULL DEFAULT 14 CHECK (goal_checkin_interval_days BETWEEN 7 AND 21),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- one row per recurring scheduled task OR one-off task. same soft-delete/justify mechanic applies to both,
-- so they share a table instead of two near-duplicate ones.
CREATE TABLE tasks (
    id INTEGER PRIMARY KEY,
    task_type TEXT NOT NULL CHECK (task_type IN ('recurring', 'one_off')),
    name TEXT NOT NULL,
    importance TEXT NOT NULL CHECK (importance IN ('low', 'mid', 'high')),
    frequency_days INTEGER,      -- recurring only
    due_date TEXT,               -- one_off only
    time_of_day TEXT,            -- optional, for reminders, e.g. '19:00'
    reason TEXT,                 -- optional free text, e.g. "building key project for my resume"
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    -- soft delete: the row never goes away so the ai can reference "you deleted this before".
    -- no conversation is persisted -- deletion_reason is the only trace of that exchange, and
    -- it's enough for the ai to bring it up next time ("you deleted this before, saying: ...").
    deleted_at TEXT,
    deletion_reason TEXT
    -- app-level rule, not enforced by sqlite: recurring rows set frequency_days/null due_date,
    -- one_off rows set due_date/null frequency_days.
);

-- the per-day materialization of a task: "this task appeared on the todo list for this date."
-- this is what the daily todo, "missed yesterday", and streak/miss-frequency queries all read from.
CREATE TABLE task_instances (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    scheduled_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'completed', 'missed', 'excused')),
    completed_at TEXT,
    missed_reason TEXT,          -- user's answer when the ai asks about a missed item
    reminded_at TEXT,            -- set once the time_of_day reminder fires, so it can't double-send
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE (task_id, scheduled_date)
);

-- the 2 action items live directly on the goal, since "exactly 2, not 1, not 3" is already a
-- hardcoded product rule -- normalizing them into their own table would just be preserving
-- history nothing else reads. history of what the items *were* lives in goal_checkins below
-- (snapshotted at each checkin), not here -- these 2 columns are always "current."
CREATE TABLE long_term_goals (
    id INTEGER PRIMARY KEY,
    goal TEXT NOT NULL,
    blocking_reason TEXT,
    action_item_1 TEXT,
    action_item_1_updated_at TEXT,  -- set whenever action_item_1 changes; edits don't wait for a
                                    -- checkin, so the next checkin's ai prompt can say "you changed
                                    -- this recently" instead of treating it as unbroken continuity
    action_item_2 TEXT,
    action_item_2_updated_at TEXT,
    next_checkin_date TEXT NOT NULL,  -- editing an action item does NOT move this
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    deleted_at TEXT,
    deletion_reason TEXT
);

-- one row per 2-week checkin. snapshots the item text as it was *at that checkin* (action_item_1/2
-- on long_term_goals may have since changed) alongside whether the user says they did it. no
-- conversation transcript stored -- just the structured outcome the ai and later checkins need.
CREATE TABLE goal_checkins (
    id INTEGER PRIMARY KEY,
    goal_id INTEGER NOT NULL REFERENCES long_term_goals(id),
    checkin_date TEXT NOT NULL,
    action_item_1_text TEXT,
    action_item_1_done INTEGER CHECK (action_item_1_done IN (0, 1)),
    action_item_2_text TEXT,
    action_item_2_done INTEGER CHECK (action_item_2_done IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- written directly by the computer tracker (via the pi API) instead of monitoring_system's current
-- CSV-then-batch-summarize approach -- one row per (date, app-or-website) bucket, same bucketing
-- as today: native apps key on (app, ''), browser tabs key on ('', hostname). but instead of
-- appending once at day's end, every session-end event (the same app/site-focus-change the tracker
-- already detects every ~3s) does an UPSERT that adds that session's seconds onto the existing
-- bucket for today. this keeps today's totals close to real time, which matters once app/site
-- blocking is built -- that decision needs "how long today," not "how long as of last night."
-- the tracker can keep its local raw per-event log as a crash-recovery/offline-buffer detail;
-- that's internal to the tracker and doesn't change this shared table.
CREATE TABLE activity_daily (
    id INTEGER PRIMARY KEY,
    activity_date TEXT NOT NULL,
    app TEXT NOT NULL DEFAULT '',
    website TEXT NOT NULL DEFAULT '',
    duration_seconds INTEGER NOT NULL,
    url TEXT,
    UNIQUE (activity_date, app, website)
);

CREATE INDEX idx_task_instances_date ON task_instances(scheduled_date);
CREATE INDEX idx_tasks_active ON tasks(deleted_at);
CREATE INDEX idx_activity_daily_date ON activity_daily(activity_date);
```

6 tables total: `settings`, `tasks`, `task_instances`, `long_term_goals`, `goal_checkins`, `activity_daily`. No conversation/message tables — nothing about the ai chat itself is persisted, only the structured outcomes (a reason, a bool, a status) that later prompts and history queries actually need.

## how the pieces answer the v1 features
- **daily todo list**: `task_instances` where `scheduled_date` = local-today (derived from `settings.timezone`). Materialized once per day (cron/first-open) from `tasks`: recurring tasks due by `frequency_days` since their last instance, one-off tasks whose `due_date` is today or past-and-not-done.
- **missed yesterday / "why didn't you"**: `task_instances` where `scheduled_date` = local-yesterday and `status = 'missed'`; the ai asks about it in a 1-shot conversation that is not persisted, but the user's answer gets written straight to `missed_reason` on that instance so future prompts/history queries can still see it.
- **due in next 3 days**: one-off `tasks.due_date` in range; recurring tasks projected from `frequency_days` without materializing instances early (avoids stale rows if the task gets edited before it's actually due).
- **deleting a scheduled task / goal**: the ai asks why, the exchange itself isn't stored, but `tasks.deleted_at`/`deletion_reason` (or the `long_term_goals` equivalent) get set once the ai responds. Nothing is ever hard-deleted, so "have they deleted this exact task before, and why" is just a query.
- **one-off task restore**: clear `deleted_at`, ask the user for a new `due_date`. No justification exchange for one-offs — only recurring tasks and long-term goals require that, per the README.
- **long term goal checkins**: every 2 weeks (interval configurable via `settings.goal_checkin_interval_days`), a `goal_checkins` row snapshots the 2 current action items' text plus whether the user says each was done; changing an item just overwrites `action_item_1`/`action_item_2` (and its `_updated_at`) on `long_term_goals` immediately, doesn't move `next_checkin_date`, and past checkin rows keep the old text. The next checkin's prompt checks `action_item_N_updated_at` against the prior checkin's `created_at` to flag "you changed this recently."
- **ai chat**: stateless — "continue in chat" just hands the same in-memory context to a free-form screen for that session. Nothing new to persist beyond what the 1-shot outcome already wrote to `missed_reason` / `deletion_reason` / `goal_checkins`.
- **monitoring system numbers on home screen**: read straight off `activity_daily`, which is now current to the last session-end event rather than last night.

## decisions (resolved)
1. **Todo generation trigger**: no cron. Either app (phone foreground, or the computer tracker at startup) checks on open whether `task_instances` exist for local-today; if not, it generates them via SQL against `tasks` and runs the ai narration. Midnight rollover while a device is actively in use is handled the same way — detect the local date changed, generate then, or on next open if that's not caught live. Both apps push a "you haven't opened this today" notification, itself just derived from "no task_instances row yet for today" past some time threshold, not a stored flag.
2. **monitoring_system migration**: moves off CSV entirely for the shared data — the tracker writes straight to `activity_daily` on the pi (via the API) on every session-end event, UPSERTing the running total, so blocking decisions later can read "today's total" near-real-time instead of from last night's batch. This finally resolves the "needs to move to a sql database" TODO in `monitoring_system/README.md`.
3. **Action item edits**: allowed anytime, don't move `next_checkin_date`. Tracked via the two `_updated_at` columns above so the next checkin's ai conversation can call out a recent change.



### app designs
- we should assume these phone/computer apps will go through 5 versions of updates. so the tools used to make them need to be picked such that i can improve it 5 times (a high ceiling) instead of simpler but limited tools.

# computer
- windows app that starts at startup and is a background process but has a gui if opened.
    - option: a shortcut in shell:startup (or a Task Scheduler entry set to run at logon) launches a small launcher script that starts the tracker headless and creates a system tray icon via pystray (menu: "Open Dashboard" / "Quit").
    - built (2026-09-27): exactly that, `computer_app/launcher.py` + `install_startup.ps1`. but with the Pi/phone out of scope, the tray opens the local tkinter gui (`gui/app.py`), not the pywebview dashboard below.

- GUI: pywebview — it opens a native window that renders local HTML/CSS/JS (no Electron bloat, no separate runtime), and that HTML just calls the Pi's REST API with fetch/requests. This means the computer GUI, the future phone GUI, and the API are all speaking the exact same contract from day one, and you're writing HTML instead of learning a widget toolkit (Tkinter/Qt) for basic screens like "today's todo.". however, pywebview still needs a bundled webview runtime (uses Edge WebView2 on Windows, which is preinstalled on Win10/11). we can use tailwind css for styling. 
    - can't use tkinter. it can't be made to look nice, you'd need something else. most modern looking apps are just html, css, js running ina  windows shell. css makes the modern look

# ios app
- the real constraint isn't design, it's Apple's code-signing: any native app on a real iPhone must be signed by Xcode, which only runs on macOS. Options without owning a Mac:

- apple is obnoxius with getting apps running on ios. I can't just load the app over usb, it still needs a xcode signature. 
- we'll use this expo workaround and just refresh the signature weekly
    1. Build the app with Expo (React Native) — write it on Windows like any JS project.
    2. Run eas build --platform ios — Expo's cloud service (EAS Build) compiles and signs it on their macOS build farm. You register as a free Apple ID ("personal team"), no paid Developer Program needed.
    3. Install the resulting .ipa with Sideloadly (a Windows app) — plug your iPhone in over USB, point it at the .ipa, it signs with your free Apple ID and installs directly. No App Store, no review process.
    4. The catch: a free Apple ID's signature expires every 7 days, so you'd reconnect via USB and resign weekly (or use AltStore/SideStore, which can auto-refresh over your home wifi without a PC). Paying the $99/year Developer Program removes that expiry entirely and is genuinely worth it if this becomes your daily-driver phone app — it's not "Apple's annoying rules," it's the one legitimate way to make the 7-day nag disappear.


# misc questions
1. Authentication issues
    - If you reused the AI key as the credential for calling your own Pi's REST API, you'd be spreading a billable, provider-side secret across every client (phone + computer) for a job it wasn't meant for — and if any client got compromised or that credential leaked some other way, someone could rack up charges on your AI account, not just poke at your task list.
        - solution: 
            - the AI key should live only on the Pi, never sent to or stored on phone/computer. Since the Pi is already the single backend all clients talk to, have it be the one that calls out to the LLM provider — phone/computer just hit the Pi's /chat endpoint, and the Pi holds the provider key server-side. That also means if you ever swap providers or rotate the key, it's a one-place change.
            - Then, separately, the Pi's REST API itself needs some credential so that anyone who reaches it over the tailnet (or by mistake, if you ever misconfigure Tailscale ACLs or add another device) can't freely read/write your tasks and goals. Lightweight options, roughly in order of effort: Static bearer token — generate one random token yourself, put it in each client's config, check Authorization: Bearer <token> in FastAPI via a dependency. ~10 lines of code, zero moving parts, totally adequate for a single-user personal system.

2. Recurring task anchor ambiguity. frequency_days computes the next instance from "since their last instance" — but if a task is marked missed instead of completed, does the next occurrence count from the missed date or wait for eventual completion? Undefined today, and it'll either double-schedule or silently drift depending on which you pick.
    - ansewr: it computes the next instance from the from the last instance. marking it missed or completed doesn't change when the next occurance is

3. AI chat continuity is still an open TODO, but your "resolved decisions" section treats it as solved by "stateless, hand in-memory context over." That only works if the 1-shot and the chat screen are in the same running session. If the user closes the app and comes back later wanting to continue, there's nothing to continue from since no conversation is persisted. Worth deciding now whether you want short-lived (session-only, not permanent) conversation caching, or if "no carryover after close" is an acceptable v1 limitation.
    - answer: hmm, so we have misc ai 1 shot conversations around teh app (in different screens of the app), and we have a ai chat screen. a major purpose of the chat screen is that the user can push a button and move the conversation to the chat screen for a longer conversation (since 1 shot conversations are always ai -> user -> ai -> ends). if the user closes the app or cuts out of the conversation then consider that conversation done, there's no saving them so we can't load them in the chat screen. as for the user if they exit the 1 shot chat or end it, they must not want to continue it in the chat screen.



